"""Shared rig for the Wave 4 wiring tests: bridge, desk, stack on a scripted backend, fake clients."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest_asyncio

from capme.agent.models import Capabilities
from capme.agent.projects import Host, Project, ProjectCreate, ProjectStore
from capme.agent.stack import AgentStack, build_agent_stack
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.ledger.ledger import ContinuityLedger
from capme.memory.l3 import L3Store

from test_agent_wiring_orchestrator_unit import FakeBackend


class CapsBackend(FakeBackend):
    """``FakeBackend`` that advertises real capabilities (Req 2.8)."""

    def __init__(self, modes: bool = True) -> None:
        super().__init__()
        self.modes = modes
        self.mode_calls: list[str] = []

    async def capabilities(self) -> Any:
        return Capabilities(
            tools=True,
            permissions=True,
            resume=True,
            modes=self.modes,
            usage=False,
            available_modes=["vibe", "spec"] if self.modes else [],
        )

    async def set_mode(self, session: Any, mode: str) -> None:
        self.mode_calls.append(mode)


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))


@dataclass
class Client:
    conn: ClientConnection
    ws: FakeWs

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [f["payload"] for f in self.ws.frames if f["type"] == kind]


def frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


@dataclass
class Rig:
    stack: AgentStack
    bridge: CapmeBridge
    desk: DeskHitl
    ledger: ContinuityLedger
    l3: L3Store
    store: ProjectStore
    backend: CapsBackend
    project: Project
    root: Path
    clients: list[Client] = field(default_factory=list)

    async def connect(self, kind: str = "desktop") -> Client:
        ws = FakeWs()
        conn = await self.bridge.on_connect(ws, uuid4(), kind)
        client = Client(conn, ws)
        self.clients.append(client)
        return client

    async def send(self, client: Client, type_: str, payload: dict[str, Any]) -> None:
        await self.bridge.on_text_frame(client.conn, frame(type_, payload))

    async def start(self, client: Client, project: Project | None = None) -> str:
        p = project or self.project
        await self.send(
            client,
            "agent.control",
            {"action": "start", "agent_session_id": None, "project_id": str(p.project_id), "backend": None, "mode": None},
        )
        sessions = client.of("agent.session")
        assert sessions, [f["type"] for f in client.ws.frames]
        return str(sessions[-1]["session"]["agent_session_id"])

    async def until(self, predicate: Any, tries: int = 500) -> None:
        for _ in range(tries):
            if predicate():
                return
            await asyncio.sleep(0.01)
        raise AssertionError("condition not reached")

    async def idle(self, sid: str) -> None:
        await self.until(lambda: not self.stack.gateway._runtimes[sid].running)
        await self.stack.wire.idle()


async def make_rig(tmp_path: Path, presenter_provider: Any = None, modes: bool = True) -> tuple[Rig, Any]:
    data = tmp_path / "data"
    l3 = await L3Store.open(data / "capme_l3.db")
    journal = Journal(data / "capme_l3.db")
    bridge = CapmeBridge(journal=journal)
    ledger = ContinuityLedger(store=l3)
    desk = attach_desk_hitl(bridge, ledger)
    store = ProjectStore(data / "capme_l3.db")
    root = tmp_path / "root"
    root.mkdir()
    project = await store.create(ProjectCreate(name="p", root=str(root)))
    backend = CapsBackend(modes)
    stack = await build_agent_stack(
        l3=l3,
        bridge=bridge,
        ledger=ledger,
        desk=desk,
        projects=store,
        host=Host(
            home=tmp_path / "home",
            data_dir=data,
            config_file=tmp_path / "config" / "capme.toml",
            secrets_file=tmp_path / "config" / "secrets.env",
        ),
        data_dir=data,
        backend=backend,
        presenter_provider=presenter_provider,
    )
    rig = Rig(stack, bridge, desk, ledger, l3, store, backend, project, root)

    async def close() -> None:
        await stack.gateway.shutdown(grace_s=1)
        await stack.aclose()
        await store.close()
        await journal.close()
        await l3.close()

    return rig, close


@pytest_asyncio.fixture
async def rig(tmp_path: Path) -> AsyncIterator[Rig]:
    r, close = await make_rig(tmp_path)
    yield r
    await close()


_ = (SimpleNamespace, UUID)
