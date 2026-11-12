"""Task 17 checkpoint (marker ``kiro``): Agent_Gateway start, prompt, suspend, resume, prompt.

Uses a real ``kiro-cli acp --agent-engine v3`` child through ``KiroAcpBackend``, so it uses credits.
Run it alone:
    CAPME_KIRO_TEST_MODEL=claude-haiku-5.5 pytest \
        tests/unit/python/test_capme_kiro_gateway_resume_checkpoint.py -m kiro
The model comes from CAPME_KIRO_TEST_MODEL (default claude-haiku-5.5) and is set by the backend
through ``session/set_config_option``. Skipped when ``kiro-cli`` is not on PATH.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from uuid import uuid4

import pytest

import kiro_acp_probe as probe
from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.gateway import AgentGateway
from capme.agent.models import AgentEvent, AgentEventKind, SessionStatus
from capme.agent.projects import Project

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.asyncio,
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
]

MODEL = os.environ.get("CAPME_KIRO_TEST_MODEL", "claude-haiku-5.5")


async def _wait_idle(gateway: AgentGateway, sid: str, timeout: float = 180) -> None:
    async def poll() -> None:
        await asyncio.sleep(0.2)
        while gateway.get(sid).status is not SessionStatus.IDLE:
            if gateway.get(sid).status in (SessionStatus.FAILED, SessionStatus.CLOSED):
                raise AssertionError(f"session ended as {gateway.get(sid).status}")
            await asyncio.sleep(0.2)

    await asyncio.wait_for(poll(), timeout)


async def test_gateway_session_resumes_and_stays_usable(tmp_path: Path) -> None:
    repo = probe.make_repo(tmp_path / "repo")
    project = Project(
        project_id=uuid4(), name="resume-checkpoint", root=str(repo),
        kiro_model=MODEL, created_at=1, updated_at=1,
    )
    gateway = AgentGateway(KiroAcpBackend(stall_timeout_s=170.0))
    events: list[AgentEvent] = []

    async def collect(event: AgentEvent) -> None:
        events.append(event)

    record = await gateway.start_session(project)
    sid = record.agent_session_id
    gateway.subscribe(sid, collect)
    try:
        assert record.backend_session_id
        await gateway.submit_prompt(
            sid, "Remember this code word: pineapple. Reply with exactly the word: noted. No tools.")
        await _wait_idle(gateway, sid)
        assert any(e.kind is AgentEventKind.TURN_END for e in events)

        assert await gateway.suspend(sid) is True
        assert gateway.get(sid).status is SessionStatus.SUSPENDED

        resumed = await gateway.resume_session(sid)
        assert resumed.backend_session_id == record.backend_session_id
        assert gateway.get(sid).status is SessionStatus.IDLE

        n0 = len(events)
        await gateway.submit_prompt(
            sid, "What was the code word I asked you to remember? Reply with the word only. No tools.")
        await _wait_idle(gateway, sid)
        later = events[n0:]
        assert any(e.kind is AgentEventKind.TURN_END for e in later)
        text = " ".join(
            json.dumps(e.payload).lower() for e in later if e.kind is AgentEventKind.MESSAGE_CHUNK)
        assert "pineapple" in text, text[:300]
    finally:
        await gateway.close_session(sid)
