"""Task 22.1: app lifespan, process recording and the desk-only autonomy route.

Covers: the agent stack built and swept at startup and shut down in the lifespan; the recorder
that gives ``agent_processes`` rows a session id; Req 25.1 at the Projects route.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme import app as app_module
from capme.agent.backends.kiro import backend as kiro_backend
from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.backends.kiro.process import KiroProcess, ProcessRow
from capme.agent.projects import (
    CLIENT_ID_HEADER,
    ProjectCreate,
    ProjectService,
    ProjectStore,
    build_projects_router,
)
from capme.agent.recovery import RecoveryService
from capme.agent.stack import AgentStack
from capme.app import build_app, create_app
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.config import Settings
from capme.memory.l3 import L3Store

TOKEN = "wiring-test-token-" + "x" * 32
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def settings() -> Settings:
    return Settings(bearer_token=SecretStr(TOKEN))


# ------------------------------------------------------------------- app lifespan


def test_create_app_builds_the_agent_stack_sweeps_at_start_and_shuts_down(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    events: list[str] = []
    real_sweep = RecoveryService.startup_sweep
    real_shutdown = app_module.graceful_shutdown

    async def sweep(self: RecoveryService) -> Any:
        events.append("sweep")
        return await real_sweep(self)

    async def shutdown(gateway: Any, service: Any = None, grace_s: float = 10.0) -> None:
        events.append("shutdown")
        await real_shutdown(gateway, service, grace_s)

    monkeypatch.setattr(RecoveryService, "startup_sweep", sweep)
    monkeypatch.setattr(app_module, "graceful_shutdown", shutdown)
    parts = build_app(
        settings(), l3_path=tmp_path / "data" / "l3.db", tick_interval_s=None, agent_enabled=True
    )
    with TestClient(parts.asgi) as client:
        assert client.get("/api/status", headers=AUTH).status_code == 200
        assert events == ["sweep"]  # before any request is served
        stack = parts.fastapi.state.agent_stack
        assert isinstance(stack, AgentStack)
        assert stack.gateway._orch is stack.orchestrator
        assert stack.orchestrator.bridge is stack.permission_bridge
    assert events == ["sweep", "shutdown"]


def test_create_app_turns_the_agent_stack_on_by_default(tmp_path: Path) -> None:
    sig = __import__("inspect").signature(create_app)
    assert sig.parameters["agent_enabled"].default is True


def test_build_app_leaves_the_agent_stack_off_unless_asked(tmp_path: Path) -> None:
    parts = build_app(settings(), l3_path=tmp_path / "l3.db", tick_interval_s=None)
    with TestClient(parts.asgi) as client:
        assert client.get("/api/status", headers=AUTH).status_code == 200
        assert not hasattr(parts.fastapi.state, "agent_stack")


def test_startup_sweep_interrupts_sessions_of_a_previous_run(tmp_path: Path) -> None:
    path = tmp_path / "data" / "l3.db"

    async def seed() -> UUID:
        store = ProjectStore(path)
        project = await store.create(ProjectCreate(name="p", root=str(tmp_path)))
        await store.close()
        l3 = await L3Store.open(path)
        await l3.execute(
            "INSERT INTO agent_sessions (agent_session_id, backend_session_id, project_id, backend,"
            " title, status, created_at, last_activity_at) VALUES (?, 'b', ?, 'KIRO_ACP', 't', 'RUNNING', 1, 1)",
            ("s1", str(project.project_id)),
        )
        await l3.close()
        return project.project_id

    asyncio.run(seed())
    with TestClient(create_app(settings(), l3_path=path, tick_interval_s=None)):
        pass

    async def status() -> str:
        l3 = await L3Store.open(path)
        row = await l3.fetchone("SELECT status FROM agent_sessions WHERE agent_session_id = 's1'")
        await l3.close()
        assert row is not None
        return str(row[0])

    assert asyncio.run(status()) == "INTERRUPTED"


# ------------------------------------------------------------------- process recording


@pytest.mark.asyncio
async def test_spawn_hands_the_session_id_to_the_recorder(tmp_path: Path) -> None:
    rows: list[ProcessRow] = []

    async def recorder(row: ProcessRow) -> None:
        rows.append(row)

    proc = await KiroProcess.spawn(
        ["sleep", "30"], cwd=str(tmp_path), env={}, unit="u1", recorder=recorder, agent_session_id="sess-1"
    )
    try:
        assert [(r.agent_session_id, r.unit) for r in rows] == [("sess-1", "u1")]
        assert rows[0].pid == proc.proc.pid
    finally:
        await proc.terminate()


@pytest.mark.asyncio
async def test_backend_open_passes_its_session_id_to_spawn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    class Stop(Exception): ...

    async def fake_spawn(cls: Any, argv: list[str], **kw: Any) -> Any:
        seen.update(kw)
        raise Stop

    monkeypatch.setattr(kiro_backend.KiroProcess, "spawn", classmethod(fake_spawn))
    project = ProjectCreate(name="p", root=str(tmp_path))
    store = ProjectStore(tmp_path / "l3.db")
    created = await store.create(project)
    backend = KiroAcpBackend(kiro_bin="sh", recorder=lambda row: asyncio.sleep(0), scope_available=False)
    sid = uuid4()

    class Sink:
        async def emit(self, *a: Any) -> None: ...

    with pytest.raises(Stop):
        await backend.start_session(created, Sink(), agent_session_id=sid)  # type: ignore[arg-type]
    await store.close()
    assert seen["agent_session_id"] == str(sid) and seen["recorder"] is not None


@pytest.mark.asyncio
async def test_record_process_stores_the_row_session_id(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    service = RecoveryService(l3, clock=lambda: 5000)
    await service.record_process(ProcessRow(pid=4242, pgid=4242, unit="u", agent_session_id="sess-9"))
    await service.record_process(ProcessRow(pid=4343, pgid=4343, unit="u"), "explicit")
    rows = await l3.fetchall("SELECT agent_session_id, pid FROM agent_processes ORDER BY pid")
    await l3.close()
    assert [tuple(r) for r in rows] == [("sess-9", 4242), ("explicit", 4343)]


# ------------------------------------------------------------------- Req 25.1 at the route


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))


def test_autonomy_fields_change_only_from_a_desktop_connection(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()

    async def go() -> None:
        journal = Journal(tmp_path / "l3.db")
        bridge = CapmeBridge(journal=journal)
        store = ProjectStore(tmp_path / "l3.db")
        app = FastAPI()
        app.include_router(build_projects_router(ProjectService(store, bridge)))
        desk, andr = uuid4(), uuid4()
        await bridge.on_connect(FakeWs(), desk, "desktop")
        await bridge.on_connect(FakeWs(), andr, "android")
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")
        try:
            fields = {
                "autonomy": "YOLO",
                "routine_commands": ["pytest*"],
                "hard_stop_commands": ["make deploy"],
                "unlisted_action": "ALLOW",
                "max_turn_min": 30,
            }
            created = await client.post(
                "/api/projects", json={"name": "p", "root": str(root)}, headers={CLIENT_ID_HEADER: str(desk)}
            )
            pid = created.json()["project_id"]
            for headers in ({}, {CLIENT_ID_HEADER: str(andr)}, {CLIENT_ID_HEADER: str(uuid4())}):
                for key, value in fields.items():
                    r = await client.patch(f"/api/projects/{pid}", json={key: value}, headers=headers)
                    assert r.status_code == 403, (key, headers)
                r = await client.post(
                    "/api/projects", json={"name": "q", "root": str(root), **fields}, headers=headers
                )
                assert r.status_code == 403
            project = await store.get(UUID(pid))
            assert project.autonomy == "ASK" and project.routine_commands == ()
            assert len(await store.list()) == 1
            ok = await client.patch(f"/api/projects/{pid}", json=fields, headers={CLIENT_ID_HEADER: str(desk)})
            assert ok.status_code == 200 and ok.json()["autonomy"] == "YOLO"
            # The next turn reads the Project again, so the change applies from then (Req 25.1).
            assert (await store.get(UUID(pid))).max_turn_min == 30
        finally:
            await client.aclose()
            await store.close()
            await journal.close()

    asyncio.run(go())
