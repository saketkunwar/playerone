"""Unit tests for the Agent_Gateway lifecycle (task 13.2)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from capme.agent.gateway import AgentGateway
from capme.agent.sessions import GatewayNotice


class _Backend:
    def __init__(self) -> None:
        self.n = 0
        self.prompts: list[str] = []

    async def capabilities(self) -> Any:
        return SimpleNamespace(resume=True)

    async def start_session(self, project: Any, sink: Any) -> Any:
        self.n += 1
        return SimpleNamespace(backend_session_id=f"b{self.n}", backend="fake")

    async def load_session(self, project: Any, bsid: str, sink: Any) -> Any:
        return SimpleNamespace(backend_session_id=bsid, backend="fake")

    async def prompt(self, session: Any, text: str) -> None:
        self.prompts.append(text)

    async def cancel(self, session: Any) -> None: ...

    async def close_session(self, session: Any) -> None: ...


def _project(n: int = 1) -> Any:
    return SimpleNamespace(project_id=f"p{n}", root=Path.cwd(), idle_timeout_minutes=15)


@pytest.mark.asyncio
async def test_title_suspend_resume_and_limit() -> None:
    gw = AgentGateway(_Backend(), max_agent_processes=1, memory_floor=0)
    rec = await gw.start_session(_project())
    with pytest.raises(GatewayNotice) as err:
        await gw.start_session(_project(2))
    assert err.value.code == "AGENT_LIMIT_REACHED"
    await gw.submit_prompt(rec.agent_session_id, "x" * 100)
    await asyncio.sleep(0.01)
    assert len(rec.title) == 80
    assert await gw.suspend(rec.agent_session_id)
    assert rec.status == "SUSPENDED"
    await gw.resume_session(rec.agent_session_id)
    assert rec.status == "IDLE"
    await gw.close_session(rec.agent_session_id)
    assert rec.status == "CLOSED"
    assert gw.list_sessions("p1") == [rec]


@pytest.mark.asyncio
async def test_low_memory_refused() -> None:
    gw = AgentGateway(_Backend(), memory_floor=10, available_bytes_fn=lambda: 5)
    with pytest.raises(GatewayNotice) as err:
        await gw.start_session(_project())
    assert err.value.code == "LOW_MEMORY"
