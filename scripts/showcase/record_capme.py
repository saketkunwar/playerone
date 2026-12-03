#!/usr/bin/env python3
"""Record one CAPME project for the static showcase: every answer the real backend gives about it.

    .venv/bin/python scripts/showcase/record_capme.py --data ~/capme-run/data --project GarageNote

1. Copies the live data folder read-only into a temporary folder and deletes every other project from the copy.
   The live databases are opened with ``mode=ro`` and are never written.
2. Starts a throwaway CAPME backend on the copy: a random token, a self-signed certificate on 127.0.0.1, no model
   (any Presenter or Arranger call fails), no agent (``kiro`` is a stub that exits), no classifier.
3. Talks to it the way the desk does: the WebSocket (connect, then ``agent.subscribe`` for each session) and every
   GET the desk can make for this project.
4. Writes ``showcase/capme/public/recording/``: ``ws.json`` (envelopes), ``rest.json`` (GET answers), one file per
   session (``session-<id>.json``) and ``sources/<id>.txt`` (the source snapshots the spans point into).

The recording holds the project's prompts, the agent's output and file paths. Tailscale addresses and user names
are replaced by ``redact.py`` (same length, so source byte offsets stay right). Run ``scan_recording.py`` before
publishing it.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import secrets
import shutil
import socket
import sqlite3
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
OUT = REPO / "showcase" / "capme" / "public" / "recording"
TEMPLATES = ("session_brief", "session_summary", "what_changed", "failures_and_fixes", "cost")
QUIET_S = 2.5


# ---------------------------------------------------------------- 1. the copy
def copy_project(live: Path, name: str, dest: Path) -> str:
    """Copy the data folder and keep only project ``name``. Returns its project id."""
    (dest / "sources").mkdir(parents=True)
    for db_name in ("capme_l3.db", "capme_l4.db", "capme_budget.db"):
        if not (live / db_name).exists():
            continue
        src = sqlite3.connect(f"file:{live / db_name}?mode=ro", uri=True)
        dst = sqlite3.connect(dest / db_name)
        src.backup(dst)
        src.close()
        dst.close()
    db = sqlite3.connect(dest / "capme_l3.db")
    row = db.execute("select project_id from projects where name = ?", (name,)).fetchone()
    if row is None:
        sys.exit(f"no project named {name!r}")
    pid = str(row[0])
    if (live / "sources" / pid).is_dir():
        shutil.copytree(live / "sources" / pid, dest / "sources" / pid)
    # The turn record triggers forbid deletes; this copy is thrown away, so lift them, prune, and put them back.
    triggers = db.execute("select name, sql from sqlite_master where type = 'trigger'").fetchall()
    for tname, _ in triggers:
        db.execute(f'drop trigger "{tname}"')
    s = "(select agent_session_id from agent_sessions where project_id = ?)"
    for t in ("agent_events", "agent_processes", "ledger_entries", "permission_requests", "turn_metrics",
              "turn_record_lines", "turn_record_spans", "ungated_actions", "work_diffs", "hitl_proposals",
              "check_runs", "deletion_marker", "turn_records"):
        db.execute(f"delete from {t} where agent_session_id not in {s}", (pid,))
    keep = {r[0] for r in db.execute("select presenter_message_id from turn_records where presenter_message_id is not null")}
    keep |= {r[0] for r in db.execute("select message_id from ledger_entries where message_id is not null")}
    reports = " ".join(r[0] for r in db.execute(
        "select coalesce(spec_json,'') || coalesce(arrangement_json,'') || coalesce(data_json,'') from project_reports where project_id = ?",
        (pid,)))
    for (mid,) in db.execute("select message_id from csp_history").fetchall():
        if mid not in keep and mid not in reports:
            db.execute("delete from csp_history where message_id = ?", (mid,))
    db.execute("delete from csp_citations where message_id not in (select message_id from csp_history)")
    db.execute("delete from permission_waits where request_key not in (select request_key from permission_requests)")
    for t in ("project_reports", "budget_ledger", "budget_warnings", "view_markers"):
        db.execute(f"delete from {t} where project_id != ?", (pid,))
    db.execute("delete from agent_sessions where project_id != ?", (pid,))
    db.execute("delete from projects where project_id != ?", (pid,))
    db.execute("delete from wire_journal")
    db.execute("delete from processed_envelopes")
    for _, sql in triggers:
        db.execute(sql)
    db.commit()
    db.close()
    if (dest / "capme_l4.db").exists():
        l4 = sqlite3.connect(dest / "capme_l4.db")
        mine = {p.name for p in (dest / "sources" / pid).iterdir()} if (dest / "sources" / pid).is_dir() else set()
        l4.execute("delete from source_titles where project_id != ?", (pid,))
        for (sid,) in l4.execute("select source_id from source_snapshots").fetchall():
            if sid not in mine:
                l4.execute("delete from source_snapshots where source_id = ?", (sid,))
        l4.commit()
        l4.close()
    return pid


# ---------------------------------------------------------------- 2. the backend
class NoModel:
    """Stands in for the Presenter's provider: the recording reads stored answers and never asks a model."""

    async def stream(self, req: Any):  # noqa: ANN201
        raise RuntimeError("no model while recording the showcase")
        yield ""  # pragma: no cover

    async def complete_text(self, req: Any) -> str:
        raise RuntimeError("no model while recording the showcase")


def start_backend(tmp: Path, token: str) -> tuple[Any, int]:
    import uvicorn
    from pydantic import SecretStr

    from capme.app import build_app
    from capme.config import AgentSection, FrontendConfig, Settings

    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
                    "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
                   check=True, capture_output=True)
    kiro = tmp / "kiro"
    kiro.write_text("#!/bin/sh\necho 'no agent while recording the showcase' >&2\nexit 1\n")
    kiro.chmod(0o755)
    (tmp / "static").mkdir()
    (tmp / "static" / "index.html").write_text("<!doctype html><title>recording</title>")
    parts = build_app(Settings(bearer_token=SecretStr(token)), l3_path=tmp / "data" / "capme_l3.db",
                      tick_interval_s=None, provider=NoModel(), static_dir=tmp / "static",  # type: ignore[arg-type]
                      agent_enabled=True, jev_enabled=False,
                      frontend=FrontendConfig(agent=AgentSection(kiro_bin=str(kiro))))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    server = uvicorn.Server(uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                                           ssl_keyfile=str(key), log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(400):
        if server.started:
            return server, port
        time.sleep(0.05)
    raise RuntimeError("backend did not start")


# ---------------------------------------------------------------- 3. the recording
def envelope(kind: str, payload: dict[str, Any]) -> str:
    return json.dumps({"v": 1, "id": str(uuid.uuid4()), "type": kind, "ts": int(time.time() * 1000), "payload": payload})


async def record_ws(port: int, token: str, sessions: list[str]) -> dict[str, Any]:
    import websockets

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    url = f"wss://127.0.0.1:{port}/ws?client_id={uuid.uuid4()}&client_type=desktop"
    async with websockets.connect(url, ssl=ctx, subprotocols=[f"capme.bearer.{token}"], max_size=None) as ws:  # type: ignore[list-item]

        async def drain() -> list[dict[str, Any]]:
            got: list[dict[str, Any]] = []
            while True:
                try:
                    raw = await asyncio.wait_for(ws.recv(), QUIET_S)
                except TimeoutError:
                    return got
                env = json.loads(raw)
                if env.get("type") != "ack":
                    await ws.send(envelope("ack", {"id": env["id"]}))
                got.append(env)

        connect = await drain()
        per_session: dict[str, list[dict[str, Any]]] = {}
        for sid in sessions:
            await ws.send(envelope("agent.subscribe", {"agent_session_id": sid, "from_seq": 1}))
            per_session[sid] = [e for e in await drain() if e.get("type") != "ack"]
            print(f"  session {sid[:8]}: {len(per_session[sid])} envelopes")
    return {"connect": [e for e in connect if e.get("type") != "ack"], "sessions": per_session}


def record_rest(port: int, token: str, pid: str, sessions: list[str], tmp: Path) -> dict[str, Any]:
    import httpx

    rest: dict[str, Any] = {}
    c = httpx.Client(base_url=f"https://127.0.0.1:{port}", verify=False, timeout=60,
                     headers={"Authorization": f"Bearer {token}", "X-Capme-Client-Id": "showcase"})

    def get(path: str) -> Any:
        r = c.get(path)
        ctype = r.headers.get("content-type", "")
        body: Any = r.json() if "json" in ctype else r.text
        rest[f"GET {path}"] = {"status": r.status_code, "body": body}
        return body if r.status_code == 200 else None

    for tail in ("sources", "budgets", "metrics", "inspect", "reports"):
        get(f"/api/projects/{pid}{tail and '/' + tail}")
    get(f"/api/projects/{pid}/unseen?client_id={uuid.uuid4()}")
    rest[f"GET /api/projects/{pid}/unseen"] = rest.pop(next(k for k in rest if "/unseen?" in k))
    get("/api/doctor")
    get("/api/agent/capabilities")
    reports = rest.get(f"GET /api/projects/{pid}/reports", {}).get("body") or []
    for rep in reports if isinstance(reports, list) else reports.get("reports", []):
        rid = rep.get("report_id") if isinstance(rep, dict) else None
        if rid:
            get(f"/api/reports/{rid}")
    csp_ids: set[str] = set()
    for sid in sessions:
        for t in TEMPLATES:
            get(f"/api/agent/sessions/{sid}/views/{t}")
        index = get(f"/api/agent/sessions/{sid}/audit") or {}
        for turn in index.get("turns", []):
            n = turn.get("turn_index")
            if turn.get("csp_message_id"):
                csp_ids.add(turn["csp_message_id"])
            body = get(f"/api/agent/sessions/{sid}/turns/{n}") or {}
            if isinstance(body, dict) and body.get("csp_message_id"):
                csp_ids.add(body["csp_message_id"])
        for check in index.get("checks", []) or []:
            cid = check.get("check_run_id") if isinstance(check, dict) else None
            if cid:
                get(f"/api/agent/sessions/{sid}/checks/{cid}")
    for led in (tmp / "data").glob("capme_l3.db"):
        db = sqlite3.connect(led)
        csp_ids |= {r[0] for r in db.execute("select message_id from csp_history")}
        db.close()
    for mid in sorted(csp_ids):
        get(f"/api/csp/{mid}")
    print(f"  {len(rest)} GET answers, {len(csp_ids)} CSPs")
    return rest


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--data", type=Path, default=Path.home() / "capme-run" / "data")
    ap.add_argument("--project", default="GarageNote")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="capme-showcase-"))
    try:
        print("copying", a.data, "read-only ...")
        pid = copy_project(a.data.expanduser(), a.project, tmp / "data")
        db = sqlite3.connect(tmp / "data" / "capme_l3.db")
        sessions = [r[0] for r in db.execute("select agent_session_id from agent_sessions order by created_at")]
        db.close()
        os.environ["HOME"] = str(tmp / "home")  # the backend writes agent profiles under HOME
        (tmp / "home").mkdir()
        token = secrets.token_hex(24)
        server, port = start_backend(tmp, token)
        print("recording the WebSocket ...")
        ws = asyncio.run(record_ws(port, token, sessions))
        print("recording REST ...")
        rest = record_rest(port, token, pid, sessions, tmp)
        server.should_exit = True
        shutil.rmtree(OUT, ignore_errors=True)
        (OUT / "sources").mkdir(parents=True)
        (OUT / "ws.json").write_text(json.dumps({"connect": ws["connect"], "project_id": pid, "sessions": sessions}))
        for sid, envs in ws["sessions"].items():
            (OUT / f"session-{sid}.json").write_text(json.dumps(envs))
        # One file per answer, so the page fetches only what a visitor opens. index.json maps "GET <path>" to a file.
        (OUT / "rest").mkdir()
        index: dict[str, str] = {}
        for i, (key, answer) in enumerate(sorted(rest.items())):
            name = f"{i:04d}.json"
            (OUT / "rest" / name).write_text(json.dumps(answer))
            index[key] = name
        (OUT / "rest" / "index.json").write_text(json.dumps(index, indent=0))
        src = tmp / "data" / "sources" / pid
        if src.is_dir():
            for f in src.iterdir():
                shutil.copyfile(f, OUT / "sources" / f"{f.name}.txt")
        sys.path.insert(0, str(Path(__file__).parent))
        from redact import redact_dir  # noqa: PLC0415

        print("redacted:", redact_dir(OUT))
        size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
        print(f"wrote {OUT.relative_to(REPO)} ({size / 1e6:.1f} MB)")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
