from __future__ import annotations

import asyncio
import time
from typing import Any
from uuid import uuid4

from capme.bridge.agent_events import HitlRequestEvent, withdraw_hitl_request


class _C:
    def __init__(self, kind: str) -> None:
        self.client_type = kind
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_event(self, type_: str, payload: dict[str, Any]) -> None:
        self.sent.append((type_, payload))


def test_hitl_request_optional_action_roundtrip() -> None:
    action = {"kind": "write", "target_resource": "r", "target_scope": "s", "view": "v"}
    ev = HitlRequestEvent.model_validate({
        "proposal_id": str(uuid4()), "message_id": None, "risk_tier": "LOW", "reversible": 0.5,
        "summary": "s", "allowed_surfaces": [], "agent_session_id": str(uuid4()), "action": action})
    assert ev.action == action
    plain = HitlRequestEvent.model_validate({
        "proposal_id": str(uuid4()), "message_id": str(uuid4()), "risk_tier": "LOW",
        "reversible": 0.5, "summary": "s", "allowed_surfaces": []})
    assert plain.action is None


def test_withdraw_completes_within_one_second_and_excludes_answerer() -> None:
    answerer, other = _C("ANDROID"), _C("DESKTOP")

    async def run() -> int:
        return await withdraw_hitl_request([answerer, other], answered_by=answerer,
                                           proposal_id=uuid4(), agent_session_id=uuid4())

    t0 = time.monotonic()
    assert asyncio.run(run()) == 1
    assert time.monotonic() - t0 < 1.0
    assert answerer.sent == [] and other.sent[0][0] == "hitl.request.withdrawn"
