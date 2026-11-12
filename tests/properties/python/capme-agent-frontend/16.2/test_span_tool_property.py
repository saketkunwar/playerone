"""Locked properties for the read-only Span_Tool.

The server is exercised through its stdio MCP boundary.  The fixture database is
constructed from the A9 schema described by the agent-front-end design so these
tests do not depend on a writable CAPME store or on an implementation helper.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from hypothesis import given, settings, strategies as st


PROJECT_ID = "00000000-0000-4000-8000-000000000016"
OTHER_PROJECT_ID = "00000000-0000-4000-8000-000000000017"


# Keep generated text varied in byte width while avoiding control characters
# that would make an FTS query or a JSON-line sink message ambiguous.
TEXT = st.text(
    alphabet=st.sampled_from(tuple("abcXYZ  é中🙂—π")),
    min_size=1,
    max_size=120,
)


def _source_id(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _make_database(data_dir: Path, entries: list[tuple[str, str, str]]) -> dict[str, str]:
    """Create the read-only L4 shape and immutable snapshot files.

    ``entries`` contains ``(project_id, source_title, text)``.  Each source is
    one segment so the search result can be checked byte-for-byte as well as
    through read_span.
    """

    sources_dir = data_dir / "sources"
    sources_dir.mkdir(parents=True)
    db_path = data_dir / "capme_l4.db"
    source_ids: dict[str, str] = {}

    with sqlite3.connect(db_path) as db:
        db.executescript(
            """
            CREATE TABLE source_snapshots (
                source_id TEXT PRIMARY KEY,
                byte_length INTEGER NOT NULL,
                kind TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE source_titles (
                project_id TEXT NOT NULL,
                title TEXT NOT NULL,
                source_id TEXT NOT NULL,
                origin_path TEXT,
                from_ms INTEGER NOT NULL,
                to_ms INTEGER
            );
            CREATE VIRTUAL TABLE source_segments USING fts5(
                text,
                source_id UNINDEXED,
                byte_start UNINDEXED,
                byte_end UNINDEXED
            );
            """
        )

        # Snapshots are content-addressed (design A9: an existing snapshot is
        # reused), so two titles with equal text share one snapshot row, one
        # snapshot file and one segment set.
        stored: set[str] = set()
        for ordinal, (project_id, title, text) in enumerate(entries, start=1):
            content = text.encode("utf-8")
            source_id = _source_id(content)
            source_ids[title] = source_id
            if source_id not in stored:
                stored.add(source_id)
                (sources_dir / source_id).write_bytes(content)
                db.execute(
                    "INSERT INTO source_snapshots(source_id, byte_length, kind, created_at) "
                    "VALUES (?, ?, ?, ?)",
                    (source_id, len(content), "text", ordinal),
                )
                db.execute(
                    "INSERT INTO source_segments(text, source_id, byte_start, byte_end) "
                    "VALUES (?, ?, ?, ?)",
                    (text, source_id, 0, len(content)),
                )
            db.execute(
                "INSERT INTO source_titles(project_id, title, source_id, origin_path, from_ms, to_ms) "
                "VALUES (?, ?, ?, ?, ?, NULL)",
                (project_id, title, source_id, None, ordinal),
            )

        db.commit()
    return source_ids


def _write_request(proc: subprocess.Popen[bytes], message: dict[str, Any]) -> None:
    assert proc.stdin is not None
    proc.stdin.write((json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8"))
    proc.stdin.flush()


def _read_message(proc: subprocess.Popen[bytes]) -> dict[str, Any]:
    assert proc.stdout is not None
    first = proc.stdout.readline()
    if not first:
        stderr = b""
        if proc.stderr is not None:
            stderr = proc.stderr.read(4096)
        raise AssertionError(
            "Span_Tool closed its stdio before replying"
            + (f": {stderr.decode('utf-8', 'replace')}" if stderr else "")
        )

    # The MCP Python stdio transport is newline-delimited.  Accept the older
    # Content-Length framing as well so the contract test remains transport-
    # focused rather than tied to one mcp SDK release.
    if first.lower().startswith(b"content-length:"):
        length = int(first.split(b":", 1)[1].strip())
        separator = proc.stdout.readline()
        assert separator in (b"\n", b"\r\n")
        payload = proc.stdout.read(length)
        assert len(payload) == length
        return json.loads(payload.decode("utf-8"))

    return json.loads(first.decode("utf-8"))


def _request(proc: subprocess.Popen[bytes], request_id: int, method: str, params: dict[str, Any]) -> dict[str, Any]:
    _write_request(
        proc,
        {"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
    )
    while True:
        message = _read_message(proc)
        if message.get("id") == request_id:
            return message


def _tool_call(
    proc: subprocess.Popen[bytes],
    request_id: int,
    name: str,
    arguments: dict[str, Any],
) -> tuple[bool, Any]:
    response = _request(
        proc,
        request_id,
        "tools/call",
        {"name": name, "arguments": arguments},
    )
    if "error" in response:
        return False, response["error"]

    result = response.get("result", {})
    if result.get("isError"):
        return False, result
    if "structuredContent" in result:
        return True, result["structuredContent"]

    content = result.get("content", [])
    text_parts = [item["text"] for item in content if item.get("type") == "text"]
    if len(text_parts) == 1:
        try:
            return True, json.loads(text_parts[0])
        except json.JSONDecodeError:
            return True, text_parts[0]
    return True, content


def _sink_record(listener: socket.socket) -> dict[str, Any]:
    listener.settimeout(2.0)
    connection, _ = listener.accept()
    with connection:
        connection.settimeout(2.0)
        line = b""
        while not line.endswith(b"\n"):
            chunk = connection.recv(4096)
            if not chunk:
                break
            line += chunk
    assert line, "Span_Tool did not report the returned span to the sink"
    return json.loads(line.decode("utf-8"))


@contextmanager
def _span_server(entries: list[tuple[str, str, str]]) -> Iterator[tuple[subprocess.Popen[bytes], dict[str, str], socket.socket]]:
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        data_dir = root / "data"
        data_dir.mkdir()
        source_ids = _make_database(data_dir, entries)
        # The server must be able to operate with both the L4 database and
        # immutable snapshots opened read-only.  A write-capable implementation
        # therefore fails this fixture before it can return a span.
        os.chmod(data_dir / "capme_l4.db", 0o444)
        for snapshot in (data_dir / "sources").iterdir():
            os.chmod(snapshot, 0o444)

        sink_path = root / "span-sink.sock"
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        listener.bind(str(sink_path))
        os.chmod(sink_path, 0o600)
        listener.listen(4)

        environment = os.environ.copy()
        workspace = str(Path(__file__).resolve().parents[5])
        environment["PYTHONPATH"] = os.pathsep.join(
            part for part in (workspace, environment.get("PYTHONPATH", "")) if part
        )
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "capme.agent.span_tool",
                "--project",
                PROJECT_ID,
                "--data-dir",
                str(data_dir),
                "--sink",
                str(sink_path),
            ],
            cwd=workspace,
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            initialized = _request(
                process,
                1,
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "capme-locked-property", "version": "1"},
                },
            )
            assert "error" not in initialized, initialized
            _write_request(
                process,
                {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            )
            yield process, source_ids, listener
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            listener.close()


def _assert_fidelity(result: dict[str, Any], expected: bytes) -> None:
    start = int(result["byte_start"])
    end = int(result["byte_end"])
    returned = result["text"]
    assert isinstance(returned, str)
    assert expected[start:end].decode("utf-8") == returned
    assert returned.encode("utf-8") == expected[start:end]


@given(TEXT)
@settings(max_examples=25, deadline=None)
def test_span_tool_read_span_is_utf8_faithful_and_reports_coordinates(text: str) -> None:
    content = f"{text} — needle — π"
    entries = [(PROJECT_ID, "notes/readme.md", content)]
    with _span_server(entries) as (process, source_ids, listener):
        tool_listing = _request(process, 10, "tools/list", {})
        assert "error" not in tool_listing
        tool_names = {item["name"] for item in tool_listing["result"]["tools"]}
        assert {"list_sources", "search_sources", "read_span"} <= tool_names

        ok, listed = _tool_call(process, 2, "list_sources", {})
        assert ok
        source = next(item for item in listed if item["source_title"] == "notes/readme.md")
        assert source["source_id"] == source_ids["notes/readme.md"]
        assert source["bytes"] == len(content.encode("utf-8"))

        expected = content.encode("utf-8")
        ok, result = _tool_call(
            process,
            3,
            "read_span",
            {
                "source_title": "notes/readme.md",
                "byte_start": 0,
                "byte_end": len(expected),
            },
        )
        assert ok
        assert result == {"text": content}
        report = _sink_record(listener)
        assert report["source_title"] == "notes/readme.md"
        assert report["source_id"] == source_ids["notes/readme.md"]
        assert report["byte_start"] == 0
        assert report["byte_end"] == len(expected)

        # The generated text contains multibyte characters, so the same
        # property also covers a non-ASCII prefix/suffix boundary.
        ok, partial = _tool_call(
            process,
            4,
            "read_span",
            {
                "source_title": "notes/readme.md",
                "byte_start": len(text.encode("utf-8")),
                "byte_end": len(text.encode("utf-8")) + len(" — needle".encode("utf-8")),
            },
        )
        assert ok
        assert partial["text"] == " — needle"
        _sink_record(listener)


@given(TEXT)
@settings(max_examples=25, deadline=None)
def test_span_tool_scope_and_search_are_bound_to_the_project(text: str) -> None:
    bound = f"bound {text} needle"
    foreign = f"foreign {text} needle"
    entries = [
        (PROJECT_ID, "project.md", bound),
        (PROJECT_ID, "turn/session-1/1", "turn record"),
        (PROJECT_ID, "workdiff/session-1/1", "work diff"),
        (PROJECT_ID, "check/session-1/run-1", "check output"),
        (PROJECT_ID, "facts/session-1/1", "facts"),
        (OTHER_PROJECT_ID, "other.md", foreign),
        (OTHER_PROJECT_ID, "turn/other/1", foreign),
    ]
    with _span_server(entries) as (process, source_ids, listener):
        ok, listed = _tool_call(process, 2, "list_sources", {})
        assert ok
        titles = {item["source_title"] for item in listed}
        assert "project.md" in titles
        assert {"turn/session-1/1", "workdiff/session-1/1", "check/session-1/run-1", "facts/session-1/1"} <= titles
        assert "other.md" not in titles
        assert "turn/other/1" not in titles

        ok, results = _tool_call(
            process,
            3,
            "search_sources",
            {"query": "needle", "limit": 20},
        )
        assert ok
        assert results
        for result in results:
            assert result["source_title"] == "project.md"
            assert result["source_id"] == source_ids["project.md"]
            _assert_fidelity(result, bound.encode("utf-8"))

        ok, error = _tool_call(
            process,
            4,
            "read_span",
            {"source_title": "other.md", "byte_start": 0, "byte_end": 1},
        )
        assert not ok, error
        ok, error = _tool_call(
            process,
            5,
            "read_span",
            {"source_title": "not-a-title", "byte_start": 0, "byte_end": 1},
        )
        assert not ok, error

        # A project record is allowed even though it is not a source-folder
        # file, while a record belonging to another project is not.
        ok, record = _tool_call(
            process,
            6,
            "read_span",
            {"source_title": "turn/session-1/1", "byte_start": 0, "byte_end": 4},
        )
        assert ok and record == {"text": "turn"}
        _sink_record(listener)
        ok, error = _tool_call(
            process,
            7,
            "read_span",
            {"source_title": "turn/other/1", "byte_start": 0, "byte_end": 1},
        )
        assert not ok, error


def test_span_tool_rejects_ranges_over_64_kib_and_search_limits() -> None:
    content = "x" * 65537
    with _span_server([(PROJECT_ID, "large.txt", content)]) as (process, _source_ids, _listener):
        ok, error = _tool_call(
            process,
            2,
            "read_span",
            {"source_title": "large.txt", "byte_start": 0, "byte_end": 65537},
        )
        assert not ok, error

        ok, error = _tool_call(
            process,
            3,
            "search_sources",
            {"query": "x", "limit": 21},
        )
        assert not ok, error


def test_span_tool_rejects_non_utf8_boundaries() -> None:
    content = "é中🙂"
    with _span_server([(PROJECT_ID, "unicode.txt", content)]) as (process, _source_ids, _listener):
        # 1 is inside the two-byte encoding of é; 2 is inside the three-byte
        # encoding of 中 when used as the start of a span.
        for start, end in ((1, 2), (2, 3)):
            ok, error = _tool_call(
                process,
                2 + start,
                "read_span",
                {"source_title": "unicode.txt", "byte_start": start, "byte_end": end},
            )
            assert not ok, error
