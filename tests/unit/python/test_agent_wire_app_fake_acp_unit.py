"""Wave 4 wiring: both clients drive the fake ACP agent through the real app (projects, start, prompt)."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import AgentSection, FrontendConfig, Settings

from test_presenter_run_unit import FakeProvider

TOKEN = "wire-app-test-token-" + "x" * 32
FAKE = Path(__file__).resolve().parents[1] / "fixtures" / "acp" / "fake_agent.py"


def frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


def read_until(ws: Any, type_: str, pred: Any = None) -> dict[str, Any]:
    for _ in range(80):
        msg = json.loads(ws.receive_text())
        if msg["type"] == type_ and (pred is None or pred(msg["payload"])):
            return dict(msg)
    raise AssertionError(f"no {type_}")


def test_desktop_and_phone_list_projects_start_and_prompt_the_fake_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    sc = tmp_path / "sc.json"
    sc.write_text(
        json.dumps(
            {
                "prompts": [
                    {
                        "steps": [
                            {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": "Hello from the fake agent."}}}
                        ],
                        "stop_reason": "end_turn",
                    }
                ]
            }
        )
    )
    script = tmp_path / "kiro"
    script.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {sc}\n")
    script.chmod(0o755)
    root = tmp_path / "root"
    root.mkdir()
    parts = build_app(
        Settings(bearer_token=SecretStr(TOKEN)),
        l3_path=tmp_path / "data" / "capme_l3.db",
        tick_interval_s=None,
        provider=FakeProvider(),  # type: ignore[arg-type]
        static_dir=tmp_path / "nostatic",
        agent_enabled=True,
        frontend=FrontendConfig(agent=AgentSection(kiro_bin=str(script))),
    )
    desktop_id, phone_id = uuid4(), uuid4()
    auth = {"Authorization": f"Bearer {TOKEN}"}
    protocols = [f"capme.bearer.{TOKEN}"]
    with TestClient(parts.asgi) as client:
        with client.websocket_connect(f"/ws?client_id={desktop_id}&client_type=desktop", subprotocols=protocols) as desk:
            read_until(desk, "project.list")
            r = client.post(
                "/api/projects",
                json={"name": "demo", "root": str(root), "diff_ignore": ["*.log"]},
                headers={**auth, "X-Capme-Client-Id": str(desktop_id)},
            )
            assert r.status_code == 201, r.text
            project = r.json()
            assert project["diff_ignore"] == ["*.log"]
            with client.websocket_connect(f"/ws?client_id={phone_id}&client_type=android", subprotocols=protocols) as phone:
                listed = read_until(phone, "project.list")["payload"]["projects"]
                assert [p["name"] for p in listed] == ["demo"]
                phone.send_text(frame("agent.control", {"action": "start", "agent_session_id": None, "project_id": project["project_id"], "backend": None, "mode": None}))
                session = read_until(phone, "agent.session")["payload"]["session"]
                sid = session["agent_session_id"]
                assert session["capabilities"] is not None and "modes" in session["capabilities"]
                phone.send_text(frame("agent.prompt", {"agent_session_id": sid, "text": "hi", "input": "TEXT"}))
                chunk = read_until(phone, "agent.event", lambda p: p["event"]["kind"] == "MESSAGE_CHUNK")
                assert chunk["payload"]["event"]["payload"]["text"] == "Hello from the fake agent."
                facts = read_until(phone, "agent.facts")["payload"]
                assert facts["agent_session_id"] == sid and facts["facts"]["stop_reason"] == "END_TURN"
                # the desktop sees the session too, and can subscribe to it
                seen = read_until(desk, "agent.session", lambda p: p["session"]["agent_session_id"] == sid)
                assert seen["payload"]["session"]["project_id"] == project["project_id"]
                desk.send_text(frame("agent.subscribe", {"agent_session_id": sid, "from_seq": 1}))
                read_until(desk, "agent.event", lambda p: p["seq"] == 1)
            r2 = client.get(f"/api/agent/sessions/{sid}/views/session_summary", headers=auth)
            assert r2.status_code == 200
            assert client.get(f"/api/projects/{project['project_id']}/budgets", headers=auth).status_code == 200
            assert client.get(f"/api/projects/{project['project_id']}/sources", headers=auth).status_code == 200
