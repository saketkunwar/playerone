"""Wave 4 wiring, 1.6: the Presenter runs after the turn's record is stored."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from capme.agent.projects import ProjectPatch
from capme.llm.provider import LLMProviderError, LLMRequest

from agent_wire_env import make_rig
from test_agent_wiring_orchestrator_unit import FakeBackend, emit, end
from capme.agent.models import AgentEventKind

pytestmark = pytest.mark.asyncio

UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
HEADLINE = " ".join(["word"] * 14)


class FakeProvider:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.requests: list[LLMRequest] = []

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        self.requests.append(req)
        if self.fail:
            raise LLMProviderError("fake outage")
        match = UUID_RE.search(req.system)
        assert match is not None
        doc: dict[str, Any] = {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.0.0",
            "message_id": match.group(0),
            "provenance_ledger": [],
            "audit_claims": [],
        }
        text = json.dumps(doc)
        yield text[:40]
        yield text[40:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


async def say(be: FakeBackend, sink: Any, text: str) -> None:
    await emit(sink, AgentEventKind.MESSAGE_CHUNK, {"text": "Done."})
    await end(sink)


async def one_turn(r: Any) -> tuple[Any, str]:
    c = await r.connect()
    sid = await r.start(c)
    r.backend.behaviours.append(say)
    await r.send(c, "agent.prompt", {"agent_session_id": sid, "text": "go", "input": "TEXT"})
    await r.idle(sid)
    return c, sid


async def stored_status(r: Any, sid: str) -> tuple[Any, Any]:
    row = await r.l3.fetchone(
        "SELECT presenter_status, presenter_message_id FROM turn_records WHERE agent_session_id=? AND turn_index=1",
        (sid,),
    )
    assert row is not None
    return row[0], row[1]


async def test_released_presenter_stores_status_and_sends_csp_ready(tmp_path: Path) -> None:
    provider = FakeProvider()
    r, close = await make_rig(tmp_path, presenter_provider=provider)
    try:
        c, sid = await one_turn(r)
        ready = c.of("csp.ready")
        assert len(ready) == 1
        status, message_id = await stored_status(r, sid)
        assert status == "RELEASED" and message_id == ready[0]["message_id"]
        facts = c.of("agent.facts")
        assert [f["facts"]["presenter_status"] for f in facts] == ["PENDING", "RELEASED"]
        assert facts[-1]["facts"]["presenter_message_id"] == message_id
        # the prompt carries the facts as data
        assert "The turn ended with stop reason END_TURN" in provider.requests[0].messages[-1].content
    finally:
        await close()


async def test_provider_failure_gives_failed_and_the_facts_are_still_sent(tmp_path: Path) -> None:
    r, close = await make_rig(tmp_path, presenter_provider=FakeProvider(fail=True))
    try:
        c, sid = await one_turn(r)
        assert (await stored_status(r, sid))[0] == "FAILED"
        assert c.of("csp.ready") == []
        facts = c.of("agent.facts")
        assert facts[0]["facts"]["rows"] and facts[-1]["facts"]["presenter_status"] == "FAILED"
    finally:
        await close()


async def test_exhausted_budget_gives_budget_blocked_and_no_model_call(tmp_path: Path) -> None:
    provider = FakeProvider()
    r, close = await make_rig(tmp_path, presenter_provider=provider)
    try:
        project = await r.store.edit(r.project.project_id, ProjectPatch(budgets={"muse_tokens_per_day": 5}))
        r.stack.budget.record_usage(str(project.project_id), "MUSE_INPUT_TOKENS", 9, project=project)
        c, sid = await one_turn(r)
        assert (await stored_status(r, sid))[0] == "BUDGET_BLOCKED"
        assert provider.requests == []
        assert c.of("agent.facts")[-1]["facts"]["presenter_status"] == "BUDGET_BLOCKED"
    finally:
        await close()


async def test_released_csp_is_kept_in_csp_history_and_a_failed_one_is_not(tmp_path: Path) -> None:
    """Req 17.1, 17.5: the Audit_Bundle and hydration read the released CSP from ``csp_history``."""
    from capme.audit.session import stored_csp

    r, close = await make_rig(tmp_path, presenter_provider=FakeProvider())
    try:
        c, sid = await one_turn(r)
        message_id = (await stored_status(r, sid))[1]
        row = await r.l3.fetchone(
            "SELECT session_id, origin_render_cell, csp_json FROM csp_history WHERE message_id = ?", (message_id,)
        )
        assert row is not None and row[0] and row[1] in {
            "GLANCEABLE_MOBILE", "GLANCEABLE_DESKTOP", "DEEP_AUDIT_MOBILE", "DEEP_AUDIT_DESKTOP"
        }
        stored = await stored_csp(r.l3, message_id)
        assert stored is not None and stored["message_id"] == message_id
        assert stored["spoken_projection"]["bluf_headline"] == HEADLINE
    finally:
        await close()
    r2, close2 = await make_rig(tmp_path / "failed", presenter_provider=FakeProvider(fail=True))
    try:
        await one_turn(r2)
        assert await r2.l3.fetchone("SELECT 1 FROM csp_history") is None
    finally:
        await close2()
