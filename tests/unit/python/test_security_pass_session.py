"""Task 34.4 (1): secret scan of a real backend session (capme-agent-frontend Req 20.1, 20.6; engine Req 23.8, 23.9).

A real backend process (``security_backend.py``: ``prepare_startup``, ``build_app``, uvicorn over TLS, fake ACP
agent) runs one agent turn. Three configured secrets and two unconfigured secret-shaped values are planted:

* the bearer token, a Muse-shaped key (read through the Muse auth file by ``prepare_startup``) and an extra
  configured secret (``ANTHROPIC_API_KEY``): each appears in the agent's message, the tool call arguments, the
  tool output, the file the agent writes, the user's prompt and the agent's stderr;
* an Anthropic-shaped key and a ``capme.bearer.`` shaped string, which no configuration names. Only the redactor's
  patterns can catch them (engine Req 23.9).

After the turn the test scans, for a hit of any planted value: every log line of the process (stdout and stderr,
with the ``capme`` loggers at DEBUG, uvicorn at INFO with the access log on, and planted secrets in the query string
and a header of two requests), every row of every table of every SQLite file under ``data/`` and the raw bytes
of those files, every file of the exported Audit_Bundle and its zip, the audit REST answers, and the turn records.
Reports name the place and the label of the secret, never a value.

What is not asserted: the wire frames to the authenticated desk carry the agent text as the agent wrote it.
Engine Req 23.9 applies to log lines, the Verification_Log and Langfuse payloads, not to the authenticated wire; see
the findings of task 34.4.
"""
from __future__ import annotations

import json
import re
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import ClientConnection, connect

from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json

HERE = Path(__file__).resolve().parent
BACKEND_SCRIPT = HERE / "security_backend.py"

# Built at run time so no secret-shaped literal is in the source.
TOKEN = "sec34-token-" + uuid4().hex + uuid4().hex
MUSE_KEY = "sec34-muse-" + uuid4().hex
EXTRA = "sec34-extra-" + uuid4().hex
ANTHROPIC_SHAPED = "sk-" + "ant-" + "api03-" + uuid4().hex
BEARER_SHAPED = "capme.bearer." + uuid4().hex
CONFIGURED = {"bearer token": TOKEN, "muse key": MUSE_KEY, "extra secret": EXTRA}
PATTERNED = {"anthropic-shaped": ANTHROPIC_SHAPED, "bearer-shaped": BEARER_SHAPED}
ALL_SECRETS = {**CONFIGURED, **PATTERNED}
PLANT = f"{TOKEN} {MUSE_KEY} {EXTRA} {ANTHROPIC_SHAPED} {BEARER_SHAPED}"
PROMPT = f"Update a.txt. Context: {PLANT}"
# The Presenter model repeats a configured secret in its headline (an LLM can echo what it was shown).
HEADLINE = f"The agent changed file a.txt only after the operator approved the write on the desk {EXTRA}"
NEW_TEXT = f"new line\nvalues: {PLANT}\n"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _available_kib() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    return 0


def hits_in(data: bytes, secrets: dict[str, str]) -> list[str]:
    """Labels of the planted secrets found in ``data``. Never returns a value."""
    return [label for label, value in secrets.items() if value.encode() in data]


def _scenario(target: Path) -> dict[str, Any]:
    raw_input = {"path": str(target), "text": NEW_TEXT, "note": PLANT}
    return {"prompts": [{"steps": [
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f"I will update a.txt. Keys seen: {PLANT}"}}},
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": f"Write a.txt {PLANT}",
                    "kind": "edit", "status": "pending", "rawInput": raw_input,
                    "locations": [{"path": str(target)}]}},
        {"permission": {
            "sessionId": "fake-session-1",
            "toolCall": {"toolCallId": "tc-1", "kind": "edit", "status": "pending",
                         "rawInput": raw_input, "locations": [{"path": str(target)}]},
            "options": [
                {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
                {"optionId": "reject", "name": "No", "kind": "reject_once"},
            ],
            "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": str(target)}}},
        }, "expect": {"outcome": "selected", "optionId": "accept"}},
        {"write_file": {"path": str(target), "text": NEW_TEXT, "if_selected": "accept"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed",
                    "content": [{"type": "content", "content": {"type": "text", "text": f"output: {PLANT}"}}]}},
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": f" The file is written. {PLANT}"}}},
    ], "stop_reason": "end_turn"}]}


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(
        Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=int(time.time() * 1000), payload=payload)
    )


class Wire:
    """A desk-like wire client that records every frame it receives."""

    def __init__(self, base: str, cert: Path) -> None:
        self.frames: list[dict[str, Any]] = []
        self.raw: list[str] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.error: BaseException | None = None
        ctx = ssl.create_default_context(cafile=str(cert))
        self.client_id = str(uuid4())
        url = base.replace("https://", "wss://") + f"/ws?client_id={self.client_id}&client_type=desktop"
        self.ws: ClientConnection = connect(url, subprotocols=[f"capme.bearer.{TOKEN}"], ssl=ctx)  # type: ignore[list-item]
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        subscribed: set[str] = set()
        try:
            while not self._stop.is_set():
                try:
                    text = self.ws.recv(timeout=0.5)
                except TimeoutError:
                    continue
                msg = json.loads(text)
                with self._lock:
                    self.raw.append(str(text))
                    self.frames.append(msg)
                if msg["type"] != "ack":
                    self.ws.send(_frame("ack", {"id": msg["id"]}))
                if msg["type"] == "agent.session":
                    sid = msg["payload"]["session"]["agent_session_id"]
                    if sid not in subscribed:
                        subscribed.add(sid)
                        self.ws.send(_frame("agent.subscribe", {"agent_session_id": sid, "from_seq": 1}))
        except Exception as exc:  # noqa: BLE001 - the connection ended; the test reads what was recorded
            if not self._stop.is_set():
                self.error = exc

    def send(self, type_: str, payload: dict[str, Any]) -> None:
        self.ws.send(_frame(type_, payload))

    def of_type(self, type_: str) -> list[dict[str, Any]]:
        with self._lock:
            return [m for m in self.frames if m["type"] == type_]

    def wait(self, what: str, found: Any, timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = found()
            if result:
                return result
            time.sleep(0.1)
        raise AssertionError(f"never saw {what} within {timeout} s (wire error: {self.error!r})")

    def close(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)
        self.ws.close()


@dataclass
class Run:
    work: Path
    log_path: Path
    exit_code: int
    sid: str
    export: dict[str, Any]
    api_answers: dict[str, bytes] = field(default_factory=dict)
    wire_raw: list[str] = field(default_factory=list)

    @property
    def data(self) -> Path:
        return self.work / "data"


def _tls_pair(tmp: Path) -> tuple[Path, Path]:
    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    return cert, key


@pytest.fixture(scope="module")
def run(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Run]:
    if _available_kib() < 1_500_000:
        pytest.skip("less than 1.5 GiB of memory available for the backend process")
    work = tmp_path_factory.mktemp("security_backend")
    cert, key = _tls_pair(work)
    root = work / "root"
    root.mkdir()
    target = root / "a.txt"
    target.write_text("old line\n")
    scenario = work / "scenario.json"
    scenario.write_text(json.dumps(_scenario(target)))
    muse_auth = work / "muse_auth.json"
    muse_auth.write_text(json.dumps({"access_token": "unused", "providers": {"meta": {"api_key": MUSE_KEY}}}))
    muse_auth.chmod(0o600)
    port = _free_port()
    base = f"https://127.0.0.1:{port}"
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "PYTHONPATH": str(HERE.parents[2] / "src"),
        "CAPME_BEARER_TOKEN": TOKEN,
        "ANTHROPIC_API_KEY": EXTRA,
        "CAPME_LLM_PROVIDER": "muse",
        "CAPME_LLM_MODEL": "muse-test-model",
        "CAPME_MUSE_AUTH_FILE": str(muse_auth),
        "CAPME_BIND_ADDRESS": "127.0.0.1",
        "CAPME_TLS_CERT": str(cert),
        "CAPME_TLS_KEY": str(key),
        "CAPME_SECRETS_FILE": str(work / "none.env"),
        "CAPME_ENV": "test",
    }
    log_path = work / "backend.log"
    log = log_path.open("wb")
    proc = subprocess.Popen(
        [sys.executable, str(BACKEND_SCRIPT), "--workdir", str(work), "--port", str(port),
         "--scenario", str(scenario), "--stderr-secret", PLANT, "--headline", HEADLINE, "--verbose-logs"],
        cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    headers = {"Authorization": f"Bearer {TOKEN}"}
    wire: Wire | None = None
    api: dict[str, bytes] = {}
    try:
        with httpx.Client(base_url=base, verify=str(cert), timeout=30, headers=headers) as http:
            deadline = time.monotonic() + 90
            last: object = None
            while True:
                assert proc.poll() is None, f"backend exited with {proc.returncode}: {log_path.read_bytes()[-600:]!r}"
                try:
                    last = http.get("/api/status").status_code
                    if last == 200:
                        break
                except httpx.HTTPError as exc:
                    last = type(exc).__name__ + ": " + str(exc)[:200]
                assert time.monotonic() < deadline, f"backend did not answer in 90 s: {last}; log {log_path.read_bytes()[-500:]!r}"
                time.sleep(0.5)
            # Production logging writes an access line per request, with the request target. Plant a secret in
            # the query string and in a header, with a valid token (200) and without one (401).
            planted_query = {"token": TOKEN, "k": EXTRA, "m": MUSE_KEY, "b": BEARER_SHAPED, "a": ANTHROPIC_SHAPED}
            assert http.get("/api/status", params=planted_query, headers={"X-Planted": PLANT}).status_code == 200
            rejected = httpx.get(
                base + "/api/status", params=planted_query, verify=str(cert), timeout=30,
                headers={"Authorization": f"Bearer {ANTHROPIC_SHAPED}", "X-Planted": PLANT},
            )
            assert rejected.status_code == 401, rejected.status_code
            wire = Wire(base, cert)
            created = http.post(
                "/api/projects", json={"name": "sec34", "root": str(root)},
                headers={"X-Capme-Client-Id": wire.client_id},
            )
            assert created.status_code == 201, created.text
            project_id = created.json()["project_id"]
            wire.send("agent.control", {"action": "start", "agent_session_id": None, "project_id": project_id,
                                        "backend": "KIRO_ACP", "mode": None})
            sid = wire.wait("agent.session", lambda: wire.of_type("agent.session"))[0]["payload"]["session"][
                "agent_session_id"]
            # Frames the backend must reject without leaking: a broken frame and an unknown type, both holding secrets.
            wire.ws.send('{"v": 1, "type": "x", "payload": "' + PLANT + '"')
            wire.send("secret.probe." + MUSE_KEY, {"note": PLANT})
            wire.send("agent.prompt", {"agent_session_id": sid, "text": PROMPT, "input": "TEXT"})
            request = wire.wait("hitl.request", lambda: wire.of_type("hitl.request"))[0]["payload"]
            wire.send("hitl.answer", {"proposal_id": request["proposal_id"], "decision": "APPROVE",
                                      "surface": "TAP", "confirmation_step": 1})
            ends = wire.wait("TURN_END", lambda: [
                m for m in wire.of_type("agent.event") if m["payload"]["event"]["kind"] == "TURN_END"])
            turn = ends[0]["payload"]["event"]["turn_index"]
            try:
                wire.wait("csp.ready", lambda: wire.of_type("csp.ready"), timeout=45)
            except AssertionError as exc:
                kinds = [m["type"] for m in wire.frames]
                raise AssertionError(f"{exc}; frames {kinds}; log {log_path.read_bytes()[-1500:]!r}") from None
            time.sleep(1.0)  # let the Turn_Record finish writing
            for name, path in (("audit", f"/api/agent/sessions/{sid}/audit"),
                               ("turn", f"/api/agent/sessions/{sid}/turns/{turn}")):
                answer = http.get(path)
                assert answer.status_code == 200, (path, answer.status_code)
                api[name] = answer.content
            export = http.post(f"/api/agent/sessions/{sid}/export")
            assert export.status_code == 200, export.text
            export_json = export.json()
            assert export_json["verified"] is True, export_json["failures"]
            api["export_response"] = export.content
            api["download"] = http.get(export_json["download"]).content
        wire.close()
        wire_raw = list(wire.raw)
        wire = None
        proc.terminate()  # SIGTERM: uvicorn shuts down and the databases are closed
        code = proc.wait(timeout=60)
        log.close()
        yield Run(work, log_path, code, sid, export_json, api, wire_raw)
    finally:
        if wire is not None:
            wire.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
        log.close()


def test_run_planted_every_secret_where_it_was_meant_to_be_seen(run: Run) -> None:
    """The scan below means something only if the secrets really went through the system."""
    assert (run.work / "root" / "a.txt").read_text() == NEW_TEXT  # the approved write happened
    assert run.exit_code in (0, -15), run.exit_code
    # The event store keeps what the agent said as it came, so every planted value is in it.
    con = sqlite3.connect(f"file:{run.data / 'capme_l3.db'}?mode=ro", uri=True)
    try:
        stored = "\n".join(str(r[0]) for r in con.execute("SELECT payload_json FROM agent_events"))
    finally:
        con.close()
    assert sorted(hits_in(stored.encode(), ALL_SECRETS)) == sorted(ALL_SECRETS)


def test_logs_contain_no_planted_secret(run: Run) -> None:
    lines = run.log_path.read_bytes().splitlines()
    assert any(b"kiro-cli stderr" in line for line in lines), "the agent stderr line was not logged: the scan is vacuous"
    assert any(b"[REDACTED]" in line for line in lines), "no line was redacted: the scan is vacuous"
    found = [(no, label) for no, line in enumerate(lines, start=1) for label in hits_in(line, ALL_SECRETS)]
    assert not found, f"secret in log lines (line number, label): {found}"


def test_access_log_lines_are_written_in_production_and_redacted(run: Run) -> None:
    """uvicorn's access handler has ``propagate=False``: the root handler never sees its lines (Req 23.9)."""
    lines = run.log_path.read_bytes().splitlines()
    access = [line for line in lines if b"GET /api/status?" in line]
    assert len(access) >= 2, "no access line with the planted query: the production log level is not in use"
    assert all(b"[REDACTED]" in line for line in access)
    assert not [line for line in access for _ in hits_in(line, ALL_SECRETS)]


# Tables that keep what the authenticated wire carried: the agent's text as the agent wrote it
# (``agent_events``, the replay source of ``agent.subscribe``) and the CSP as the Presenter released it
# (``csp_history``). They are not redacted at rest. Neither Req 20.1 nor engine Req 23.8 names a database, so
# this is reported as a finding of task 34.4 and tracked by ``test_event_store_and_csp_history_hold_no_secret``.
RAW_STORES = {("capme_l3.db", "agent_events"), ("capme_l3.db", "csp_history")}


def _tables(con: sqlite3.Connection) -> list[str]:
    rows = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
    return [str(r[0]) for r in rows]


def _sqlite_files(data: Path) -> list[Path]:
    return sorted(p for p in data.rglob("*") if p.is_file() and p.suffix == ".db")


def _scan_cells(path: Path, *, only_raw: bool) -> tuple[int, list[tuple[str, str, str, str]]]:
    found: list[tuple[str, str, str, str]] = []
    cells = 0
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        for table in _tables(con):
            if ((path.name, table) in RAW_STORES) != only_raw:
                continue
            cur = con.execute(f'SELECT * FROM "{table}"')  # noqa: S608 - table names come from sqlite_master
            columns = [d[0] for d in cur.description]
            for row in cur:
                for column, value in zip(columns, row):
                    if isinstance(value, str):
                        data = value.encode()
                    elif isinstance(value, bytes):
                        data = value
                    else:
                        continue
                    cells += 1
                    found.extend((path.name, table, column, label) for label in hits_in(data, ALL_SECRETS))
    finally:
        con.close()
    return cells, found


def test_sqlite_rows_contain_no_planted_secret(run: Run) -> None:
    """Every text and blob cell of every table of every database, except the two raw stores above."""
    files = _sqlite_files(run.data)
    assert {p.name for p in files} >= {"capme_l3.db", "capme_l4.db"}
    found: list[tuple[str, str, str, str]] = []
    cells = 0
    for path in files:
        n, hits = _scan_cells(path, only_raw=False)
        cells += n
        found += hits
    assert cells > 0
    assert not found, f"secret in SQLite cells (file, table, column, label): {sorted(set(found))}"


def test_sqlite_files_contain_no_planted_secret_in_raw_bytes(run: Run) -> None:
    """Raw bytes cover deleted pages and the write-ahead log, which a row scan does not.

    ``capme_l3.db`` is covered by ``test_event_store_and_csp_history_hold_no_secret``: its raw bytes hold the two raw stores.
    """
    found = [
        (p.name, label)
        for p in sorted(run.data.rglob("capme_*.db*"))
        if p.is_file() and not p.name.startswith("capme_l3.db")
        for label in hits_in(p.read_bytes(), ALL_SECRETS)
    ]
    assert not found, f"secret in database file bytes (file, label): {found}"


@pytest.mark.xfail(
    strict=True,
    reason="finding of task 34.4, design question not decided by Req 20.1 or engine Req 23: agent_events and "
    "csp_history keep the agent text and the Presenter headline unredacted at rest",
)
def test_event_store_and_csp_history_hold_no_secret(run: Run) -> None:
    found: list[tuple[str, str, str, str]] = []
    for path in _sqlite_files(run.data):
        found += _scan_cells(path, only_raw=True)[1]
    found += [("capme_l3.db (raw bytes)", "", "", label)
              for p in sorted(run.data.rglob("capme_l3.db*")) if p.is_file()
              for label in hits_in(p.read_bytes(), ALL_SECRETS)]
    assert not found, f"secret in the raw stores (file, table, column, label): {sorted(set(found))}"


def test_exported_audit_bundle_contains_no_planted_secret(run: Run) -> None:
    exports = run.data / "exports"
    bundle = exports / run.export["bundle"]
    files = [p for p in sorted(bundle.rglob("*")) if p.is_file()]
    assert files, f"empty bundle {bundle.name}"
    found = [(p.relative_to(bundle).as_posix(), label) for p in files for label in hits_in(p.read_bytes(), ALL_SECRETS)]
    found += [(p.relative_to(bundle).as_posix() + " (name)", label)
              for p in files for label in hits_in(p.name.encode(), ALL_SECRETS)]
    archive = exports / run.export["zip"]
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            found += [(f"zip:{info.filename}", label) for label in hits_in(zf.read(info), ALL_SECRETS)]
            found += [(f"zip:{info.filename} (name)", label) for label in hits_in(info.filename.encode(), ALL_SECRETS)]
    found += [("download", label) for label in hits_in(run.api_answers["download"], ALL_SECRETS)]
    found += [("export response", label) for label in hits_in(run.api_answers["export_response"], ALL_SECRETS)]
    assert not found, f"secret in the Audit_Bundle (file, label): {found}"


def test_turn_records_and_audit_answers_contain_no_planted_secret(run: Run) -> None:
    for name in ("audit", "turn"):
        assert hits_in(run.api_answers[name], ALL_SECRETS) == [], f"secret in the {name} answer"
    con = sqlite3.connect(f"file:{run.data / 'capme_l3.db'}?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT * FROM turn_records").fetchall()
    finally:
        con.close()
    assert rows, "no turn record was written"
    assert hits_in(json.dumps(rows, default=repr).encode(), ALL_SECRETS) == []


def test_no_other_file_under_data_contains_a_planted_secret(run: Run) -> None:
    """Every file under the data directory that is not a database or the export (scanned above)."""
    found = []
    for p in sorted(run.data.rglob("*")):
        if not p.is_file() or p.suffix == ".db" or "exports" in p.relative_to(run.data).parts:
            continue
        if p.name.endswith(("-wal", "-shm")):
            continue
        found += [(p.relative_to(run.data).as_posix(), label) for label in hits_in(p.read_bytes(), ALL_SECRETS)]
    assert not found, f"secret in data files (file, label): {found}"
