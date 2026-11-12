"""Conventional tests for the Span_Tool (task 16.3; Req 13.2, 13.3, plus sink 13.5)."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
from pathlib import Path
from typing import Any

import pytest
from mcp.server.fastmcp.exceptions import ToolError

from capme.agent.span_tool import SpanSink, span_tool_server_entry
from capme.agent.span_tool.__main__ import SpanStore, build_server
from capme.agent.span_tool.sink import MAX_SPAN_BYTES, SpanReport, parse_report
from capme.sources.store import LocalFileSourceStore

MIB_TEXT = ("alpha beta gamma\n" * 6000)  # about 96 KB, over 64 KiB
UNI = "héllo wörld naïve café\n"


def _populate(data_dir: Path, project: str, docs: dict[str, tuple[str, str]]) -> dict[str, str]:
    async def go() -> dict[str, str]:
        store = LocalFileSourceStore(project, data_dir / "sources", data_dir / "capme_l4.db")
        ids: dict[str, str] = {}
        for title, (text, kind) in docs.items():
            rec = await store.register(title, text, kind=kind)
            ids[title] = rec.source_id
        return ids

    return asyncio.run(go())


@pytest.fixture()
def env():
    with tempfile.TemporaryDirectory() as d:
        data = Path(d)
        a = _populate(
            data,
            "projA",
            {
                "notes.md": ("The quick brown fox jumps over the lazy dog.\nSecond line about zebras.\n", "TEXT"),
                "uni.txt": (UNI, "TEXT"),
                "big.txt": (MIB_TEXT, "TEXT"),
                "turn-1": ("user asked about pandas\nagent answered\n", "TURN_RECORD"),
            },
        )
        b = _populate(data, "projB", {"secret.md": ("confidential walrus plans\n", "TEXT")})
        yield data, a, b


def store_for(data: Path, project: str = "projA", sink: Path | None = None) -> SpanStore:
    return SpanStore(project, data, sink)


# --- list_sources (13.2) -------------------------------------------------------------


def test_list_sources_has_title_id_and_size(env):
    data, ids, _ = env
    rows = store_for(data).list_sources()
    by_title = {r["source_title"]: r for r in rows}
    assert set(by_title) == {"notes.md", "uni.txt", "big.txt", "turn-1"}
    assert by_title["notes.md"]["source_id"] == ids["notes.md"]
    assert by_title["uni.txt"]["bytes"] == len(UNI.encode("utf-8"))


def test_list_sources_excludes_other_projects(env):
    data, _, _ = env
    assert "secret.md" not in {r["source_title"] for r in store_for(data).list_sources()}


def test_list_sources_for_other_project(env):
    data, _, ids_b = env
    rows = store_for(data, "projB").list_sources()
    assert [r["source_title"] for r in rows] == ["secret.md"]


def test_list_sources_empty_project(env):
    data, _, _ = env
    assert store_for(data, "nobody").list_sources() == []


# --- read_span (13.2, 13.3) ----------------------------------------------------------


def test_read_span_returns_exact_bytes(env):
    data, _, _ = env
    assert store_for(data).read_span("notes.md", 4, 9) == {"text": "quick"}


def test_read_span_whole_source(env):
    data, _, _ = env
    n = len(UNI.encode())
    assert store_for(data).read_span("uni.txt", 0, n)["text"] == UNI


def test_read_span_multibyte_boundaries(env):
    data, _, _ = env
    # "h" is 1 byte, "é" is bytes 1..3
    assert store_for(data).read_span("uni.txt", 1, 3)["text"] == "é"


def test_read_span_splitting_a_character_is_refused(env):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span("uni.txt", 2, 5)


def test_read_span_exactly_64kib_allowed(env):
    data, _, _ = env
    text = store_for(data).read_span("big.txt", 0, MAX_SPAN_BYTES)["text"]
    assert len(text.encode()) == MAX_SPAN_BYTES


def test_read_span_over_64kib_refused(env):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span("big.txt", 0, MAX_SPAN_BYTES + 1)


@pytest.mark.parametrize("start,end", [(-1, 5), (5, 5), (9, 4)])
def test_read_span_bad_range_refused(env, start, end):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span("notes.md", start, end)


def test_read_span_past_end_refused(env):
    data, _, _ = env
    n = len(UNI.encode())
    with pytest.raises(ToolError):
        store_for(data).read_span("uni.txt", 0, n + 1)


def test_read_span_unknown_title_refused(env):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span("missing.md", 0, 3)


def test_read_span_other_project_title_refused(env):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span("secret.md", 0, 5)


def test_read_span_by_source_id_is_not_a_title(env):
    data, ids, _ = env
    with pytest.raises(ToolError):
        store_for(data).read_span(ids["notes.md"], 0, 5)


def test_read_span_serves_turn_record(env):
    data, _, _ = env
    assert store_for(data).read_span("turn-1", 0, 4)["text"] == "user"


# --- search_sources (13.2, 13.3) -----------------------------------------------------


def test_search_returns_span_fields(env):
    data, ids, _ = env
    hits = store_for(data).search("zebras", 5)
    assert hits
    h = hits[0]
    assert set(h) == {"source_title", "source_id", "byte_start", "byte_end", "text"}
    assert h["source_title"] == "notes.md"
    assert h["source_id"] == ids["notes.md"]
    assert "zebras" in h["text"]


def test_search_coordinates_match_read_span(env):
    data, _, _ = env
    s = store_for(data)
    h = s.search("zebras", 5)[0]
    assert s.read_span(h["source_title"], h["byte_start"], h["byte_end"])["text"] == h["text"]


def test_search_limit_respected(env):
    data, _, _ = env
    assert len(store_for(data).search("alpha", 3)) <= 3


@pytest.mark.parametrize("limit", [0, -1, 21, 1000])
def test_search_limit_out_of_range_refused(env, limit):
    data, _, _ = env
    with pytest.raises(ToolError):
        store_for(data).search("alpha", limit)


def test_search_limit_20_allowed(env):
    data, _, _ = env
    assert len(store_for(data).search("alpha", 20)) <= 20


def test_search_does_not_leak_other_project(env):
    data, _, _ = env
    assert store_for(data).search("walrus", 10) == []


def test_search_other_project_finds_own(env):
    data, _, _ = env
    hits = store_for(data, "projB").search("walrus", 10)
    assert hits and hits[0]["source_title"] == "secret.md"


def test_search_no_match(env):
    data, _, _ = env
    assert store_for(data).search("nonexistentword", 5) == []


def test_search_punctuation_only_query(env):
    data, _, _ = env
    assert store_for(data).search("!!! ???", 5) == []


def test_search_fts_syntax_is_neutralised(env):
    data, _, _ = env
    store_for(data).search('fox" OR "dog', 5)  # must not raise a SQL error
    store_for(data).search("fox AND NOT *", 5)


def test_search_span_never_over_64kib(env):
    data, _, _ = env
    for h in store_for(data).search("alpha", 20):
        assert h["byte_end"] - h["byte_start"] <= MAX_SPAN_BYTES


def test_search_turn_record_hit(env):
    data, _, _ = env
    hits = store_for(data).search("pandas", 5)
    assert [h["source_title"] for h in hits] == ["turn-1"]


# --- read-only (server never writes) --------------------------------------------------


def test_database_is_read_only(env):
    data, _, _ = env
    s = store_for(data)
    import sqlite3

    with pytest.raises(sqlite3.OperationalError):
        s.db.execute("DELETE FROM source_titles")


def test_missing_database_fails_to_open():
    with tempfile.TemporaryDirectory() as d:
        import sqlite3

        with pytest.raises(sqlite3.OperationalError):
            SpanStore("p", Path(d), None)


# --- MCP tool registration -----------------------------------------------------------


@pytest.mark.asyncio
async def test_server_registers_three_tools(env):
    data, _, _ = env
    server = build_server(store_for(data))
    tools = await server.list_tools()
    assert {t.name for t in tools} == {"list_sources", "search_sources", "read_span"}


@pytest.mark.asyncio
async def test_server_read_span_tool_end_to_end(env):
    data, _, _ = env
    server = build_server(store_for(data))
    res = await server.call_tool("read_span", {"source_title": "notes.md", "byte_start": 4, "byte_end": 9})
    text = _text_of(res)
    assert json.loads(text) == {"text": "quick"}


@pytest.mark.asyncio
async def test_server_list_sources_tool(env):
    data, _, _ = env
    server = build_server(store_for(data))
    rows = json.loads(_text_of(await server.call_tool("list_sources", {})))
    assert len(rows) == 4


@pytest.mark.asyncio
async def test_server_search_default_limit(env):
    data, _, _ = env
    server = build_server(store_for(data))
    rows = json.loads(_text_of(await server.call_tool("search_sources", {"query": "zebras"})))
    assert rows and rows[0]["source_title"] == "notes.md"


@pytest.mark.asyncio
async def test_server_refuses_oversize_read(env):
    data, _, _ = env
    server = build_server(store_for(data))
    with pytest.raises(Exception):
        await server.call_tool("read_span", {"source_title": "big.txt", "byte_start": 0, "byte_end": MAX_SPAN_BYTES + 1})


def _text_of(res: Any) -> str:
    if isinstance(res, tuple):
        res = res[0]
    if isinstance(res, list):
        return str(res[0].text)
    return str(res.content[0].text)


# --- reporting to the sink (13.5) -----------------------------------------------------


@pytest.mark.asyncio
async def test_returned_spans_are_reported_to_sink(env):
    data, ids, _ = env
    with tempfile.TemporaryDirectory() as d:
        got: list[SpanReport] = []
        sink = SpanSink(Path(d) / "s" / "sink.sock", got.append)
        await sink.start()
        try:
            def work() -> None:  # the sqlite handle must stay in one thread
                store_for(data, sink=sink.path).read_span("notes.md", 4, 9)

            await asyncio.to_thread(work)
            for _ in range(50):
                if got:
                    break
                await asyncio.sleep(0.05)
        finally:
            await sink.close()
        assert got == [SpanReport("notes.md", ids["notes.md"], 4, 9)]


def test_unreachable_sink_does_not_break_reads(env):
    data, _, _ = env
    s = store_for(data, sink=Path("/nonexistent/sink.sock"))
    assert s.read_span("notes.md", 4, 9) == {"text": "quick"}


# --- sink: parse and permissions ------------------------------------------------------

SID = "a" * 64


def line(**kw: Any) -> bytes:
    rec = {"source_title": "t", "source_id": SID, "byte_start": 0, "byte_end": 5}
    rec.update(kw)
    return json.dumps(rec).encode() + b"\n"


def test_parse_report_ok():
    assert parse_report(line()) == SpanReport("t", SID, 0, 5)


@pytest.mark.parametrize(
    "bad",
    [
        b"not json\n",
        b"\xff\xfe\n",
        b"[]\n",
        line(source_title=""),
        line(source_id="xyz"),
        line(source_id="A" * 64),
        line(byte_start=-1),
        line(byte_start=5, byte_end=5),
        line(byte_start=True),
        line(byte_start="0"),
        line(byte_end=MAX_SPAN_BYTES + 1),
        json.dumps({"source_title": "t"}).encode() + b"\n",
        json.dumps({"source_title": "t", "source_id": SID, "byte_start": 0, "byte_end": 5, "x": 1}).encode(),
    ],
)
def test_parse_report_rejects(bad):
    assert parse_report(bad) is None


def test_parse_report_accepts_exactly_64kib():
    assert parse_report(line(byte_end=MAX_SPAN_BYTES)) is not None


async def _send(path: Path, payload: bytes) -> None:
    _, w = await asyncio.open_unix_connection(str(path))
    w.write(payload)
    await w.drain()
    w.close()
    await w.wait_closed()


async def _wait(cond, n: int = 60) -> None:
    for _ in range(n):
        if cond():
            return
        await asyncio.sleep(0.05)


@pytest.mark.asyncio
async def test_sink_socket_and_dir_permissions():
    with tempfile.TemporaryDirectory() as d:
        sink = SpanSink(Path(d) / "sub" / "x.sock", lambda r: None)
        await sink.start()
        try:
            assert stat.S_IMODE(os.stat(sink.path).st_mode) == 0o600
            assert stat.S_IMODE(os.stat(sink.path.parent).st_mode) == 0o700
        finally:
            await sink.close()
        assert not sink.path.exists()


@pytest.mark.asyncio
async def test_sink_drops_bad_and_scope_violating_lines():
    with tempfile.TemporaryDirectory() as d:
        got: list[SpanReport] = []
        sink = SpanSink(Path(d) / "x.sock", got.append, is_known=lambda t, s: t == "t")
        await sink.start()
        try:
            await _send(sink.path, b"garbage\n" + line(source_title="other") + line())
            await _wait(lambda: got)
        finally:
            await sink.close()
        assert got == [SpanReport("t", SID, 0, 5)]
        assert sink.rejected == 2


@pytest.mark.asyncio
async def test_sink_drops_oversize_line():
    with tempfile.TemporaryDirectory() as d:
        got: list[SpanReport] = []
        sink = SpanSink(Path(d) / "x.sock", got.append)
        await sink.start()
        try:
            big = line(source_title="x" * 9000)
            await _send(sink.path, big + line())
            await _wait(lambda: got)
        finally:
            await sink.close()
        assert len(got) == 1


# --- mcpServers entry (13.1) ----------------------------------------------------------


def test_server_entry_shape():
    e = span_tool_server_entry("projA", Path("/d"), Path("/s/sock"))
    assert e["name"] == "capme-sources"
    assert e["args"][:2] == ["-m", "capme.agent.span_tool"]
    assert e["args"][e["args"].index("--project") + 1] == "projA"
    assert e["args"][e["args"].index("--data-dir") + 1] == "/d"
    assert e["args"][e["args"].index("--sink") + 1] == "/s/sock"
    assert e["env"] == []
