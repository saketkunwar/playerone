from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from pydantic import ValidationError

from capme.bridge.agent_events import (
    AgentControl,
    ChunkCoalescer,
    DeskOpenRequest,
    HitlRequestEvent,
    coalesce_agent_events,
    open_on_desk,
    replay_agent_events,
    withdraw_hitl_request,
)

SID = "00000000-0000-4000-8000-000000000001"


def _ev(seq: int, kind: str, text: str = "") -> dict[str, Any]:
    payload = {"text": text} if "CHUNK" in kind else {"status": "IDLE"}
    return {"agent_session_id": SID, "turn_index": 1, "seq": seq, "received_at": 0,
            "kind": kind, "payload": payload}


def test_coalesce_merges_runs_only() -> None:
    out = coalesce_agent_events([
        _ev(1, "MESSAGE_CHUNK", "a"), _ev(2, "MESSAGE_CHUNK", "b"),
        _ev(3, "THOUGHT_CHUNK", "c"), _ev(4, "STATUS"), _ev(5, "MESSAGE_CHUNK", "d"),
    ])
    assert [(e["seq"], e["payload"].get("text")) for e in out] == [
        (1, "ab"), (3, "c"), (4, None), (5, "d")]
    assert out[0]["payload"]["merged_seq_to"] == 2


def test_replay_suffix_deduplicates() -> None:
    out = replay_agent_events([_ev(3, "STATUS"), _ev(1, "STATUS"), _ev(3, "STATUS")], 2)
    assert [e["seq"] for e in out] == [3]


def test_control_rules() -> None:
    with pytest.raises(ValidationError):
        AgentControl(action="set_mode", agent_session_id=uuid4(), mode=None)
    with pytest.raises(ValidationError):
        AgentControl(action="cancel", agent_session_id=uuid4(), project_id="p", mode=None)
    with pytest.raises(ValueError):
        AgentControl(action="start", mode=None).require_complete()
    AgentControl(action="start", project_id="p", mode=None).require_complete()


def test_hitl_null_message_needs_agent_session() -> None:
    base: dict[str, Any] = {"proposal_id": str(uuid4()), "message_id": None, "risk_tier": "LOW",
                            "reversible": 1.0, "summary": "s", "allowed_surfaces": []}
    with pytest.raises(ValidationError):
        HitlRequestEvent.model_validate(base)
    HitlRequestEvent.model_validate({**base, "agent_session_id": SID})


class _Client:
    def __init__(self, kind: str) -> None:
        self.client_type = kind
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_event(self, type_: str, payload: dict[str, Any]) -> None:
        self.sent.append((type_, payload))


def test_withdraw_and_desk_open() -> None:
    phone, desk1, desk2 = _Client("ANDROID"), _Client("DESKTOP"), _Client("DESKTOP")

    async def run() -> None:
        n = await withdraw_hitl_request([phone, desk1, desk2], answered_by=phone,
                                        proposal_id=uuid4(), agent_session_id=SID)
        assert n == 2
        m = await open_on_desk([phone, desk1, desk2],
                               DeskOpenRequest(agent_session_id=SID, turn_index=2))  # type: ignore[arg-type]
        assert m == 2

    asyncio.run(run())
    assert phone.sent == []
    assert desk1.sent[0][0] == "hitl.request.withdrawn" and desk1.sent[1][0] == "desk.open"


def test_live_coalescer_merges_within_interval() -> None:
    got: list[Any] = []

    async def send(e: Any) -> None:
        got.append(e)

    async def run() -> None:
        c = ChunkCoalescer(send, interval=0.05)
        await c.push(_ev(1, "MESSAGE_CHUNK", "a"))
        await c.push(_ev(2, "MESSAGE_CHUNK", "b"))
        await c.push(_ev(3, "MESSAGE_CHUNK", "c"))
        await asyncio.sleep(0.12)
        await c.push(_ev(4, "STATUS"))

    asyncio.run(run())
    assert [e["payload"].get("text") for e in got[:2]] == ["a", "bc"]
    assert got[-1]["seq"] == 4
