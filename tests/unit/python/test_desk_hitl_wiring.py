"""Desk HITL approval, desk pin and "mark resolved" through the live app (Req 13.9, 14.5, 14.10, 14.15).

Fake LLM provider, in-process app, no network. The risk classifier is replaced by its
"classifier unavailable" result, which Req 13.4 maps to HIGH_CRITICAL.
"""
from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import Settings
from capme.llm.provider import LLMRequest

TOKEN = "deskhitl-test-token-" + "x" * 32
HEADLINE = " ".join(["word"] * 14)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PROPOSAL = {
    "target_resource": "prod/db",
    "target_scope": "prod/db",
    "state_before": {"a": 1},
    "state_after": {"a": 2},
    "human_rationale": "change a",
}


class FakeProvider:
    """Emits a proposal when the user text starts with ``propose``."""

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        match = UUID_RE.search(req.system)
        assert match is not None
        doc: dict[str, Any] = {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {
                "bluf_headline": HEADLINE,
                "voice_options_prompt": "",
                "grammar_triggers": [],
            },
            "csp_version": "1.0.0",
            "message_id": match.group(0),
            "provenance_ledger": [],
            "audit_claims": [],
        }
        if req.messages[-1].content.startswith("propose"):
            doc["hitl_proposal"] = PROPOSAL
        text = json.dumps(doc)
        yield text[:40]
        yield text[40:]

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


@pytest.fixture(autouse=True)
def _classifier_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(_p: Any) -> None:
        return None

    monkeypatch.setattr("capme.csp.enrich.risk_answers", none)


def frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(
        Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload)
    )


class Desk:
    """A Desktop_Client socket that acknowledges what it reads."""

    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def recv(self) -> dict[str, Any]:
        msg: dict[str, Any] = json.loads(self.ws.receive_text())
        if msg["type"] != "ack":
            self.ws.send_text(frame("ack", {"id": msg["id"]}))
        return msg

    def until(self, type_: str) -> dict[str, Any]:
        for _ in range(30):
            msg = self.recv()
            if msg["type"] == type_:
                return msg
        raise AssertionError(f"no {type_}")

    def send(self, type_: str, payload: dict[str, Any]) -> None:
        self.ws.send_text(frame(type_, payload))

    def answer(self, pid: str, surface: str, step: int, decision: str = "APPROVE") -> None:
        self.send(
            "hitl.answer",
            {"proposal_id": pid, "decision": decision, "surface": surface, "confirmation_step": step},
        )

    def turn(self, text: str) -> dict[str, Any]:
        self.send("text.input", {"text": text})
        return self.until("csp.ready")


def make(tmp_path: Path) -> AppParts:
    return build_app(
        Settings(bearer_token=SecretStr(TOKEN)),
        l3_path=tmp_path / "l3.db",
        tick_interval_s=None,
        provider=FakeProvider(),  # type: ignore[arg-type]
        static_dir=tmp_path / "nostatic",
    )


@contextmanager
def connect(client: TestClient, cid: UUID) -> Iterator[Desk]:
    with client.websocket_connect(
        f"/ws?client_id={cid}&client_type=desktop", subprotocols=[f"capme.bearer.{TOKEN}"]
    ) as ws:
        desk = Desk(ws)
        desk.until("mode.state")
        yield desk


def executed(parts: AppParts) -> list[Any]:
    assert parts.text_slice is not None and parts.text_slice.desk is not None
    records: list[Any] = parts.text_slice.desk.executor.records  # type: ignore[attr-defined]
    return records


def request_proposal(desk: Desk) -> str:
    desk.send("text.input", {"text": "propose a change"})
    req = desk.until("hitl.request")
    return str(req["payload"]["proposal_id"])


def test_high_critical_proposal_produces_hitl_request(tmp_path: Path) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        desk.send("text.input", {"text": "propose a change"})
        ready = desk.until("csp.ready")
        req = desk.until("hitl.request")
        p = req["payload"]
        assert p["message_id"] == ready["payload"]["message_id"]
        assert p["risk_tier"] == "HIGH_CRITICAL"
        assert p["allowed_surfaces"] == ["DESKTOP_DIFF"]
        assert p["summary"] == "change a"
        assert executed(parts) == []


def test_desktop_diff_step_2_executes_once_and_duplicate_does_not(tmp_path: Path) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        pid = request_proposal(desk)
        desk.answer(pid, "DESKTOP_DIFF", 2)
        desk.answer(pid, "DESKTOP_DIFF", 2)
        assert desk.until("notice")["payload"]["code"] == "HITL_ALREADY_DECIDED"
        assert len(executed(parts)) == 1


@pytest.mark.parametrize(
    ("surface", "step"), [("VOICE", 2), ("TAP", 1), ("TAP", 2), ("DESKTOP_DIFF", 1)]
)
def test_high_critical_approval_from_other_surface_or_step_is_rejected(
    tmp_path: Path, surface: str, step: int
) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        pid = request_proposal(desk)
        desk.answer(pid, surface, step)
        assert desk.until("notice")["payload"]["code"] == "HITL_APPROVAL_REJECTED"
        assert executed(parts) == []
        # the proposal stays open: the correct approval still works afterwards
        desk.answer(pid, "DESKTOP_DIFF", 2)
        desk.answer(pid, "DESKTOP_DIFF", 2)  # a duplicate marks the point where the first is done
        while desk.until("notice")["payload"]["code"] != "HITL_ALREADY_DECIDED":
            pass
        assert len(executed(parts)) == 1


def test_rejected_approval_keeps_proposal_deferred_in_ledger(tmp_path: Path) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        pid = request_proposal(desk)
        desk.answer(pid, "VOICE", 2)
        entry = desk.until("ledger.update")["payload"]["entry"]
        assert entry["status"] == "PINNED_UNRESOLVED"
        assert entry["defer_reason"] == "HIGH_CRITICAL_DEFERRED"
        assert entry["proposal_id"] == pid


def test_decline_creates_declined_entry_without_executing(tmp_path: Path) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        pid = request_proposal(desk)
        desk.answer(pid, "DESKTOP_DIFF", 1, decision="DECLINE")
        assert desk.until("ledger.update")["payload"]["entry"]["status"] == "DECLINED"
        assert executed(parts) == []


def test_pin_is_hydrated_in_order_on_reconnect_and_resolve_sends_update(tmp_path: Path) -> None:
    parts = make(tmp_path)
    cid = uuid4()
    with TestClient(parts.asgi) as client:
        with connect(client, cid) as desk:
            first = desk.turn("hello one")["payload"]["message_id"]
            second = desk.turn("hello two")["payload"]["message_id"]
            for mid in (second, first):  # pin order decides created_at order
                desk.send("ledger.pin", {"message_id": mid})
                entry = desk.until("ledger.update")["payload"]["entry"]
                assert entry["status"] == "PINNED_UNRESOLVED"
                assert entry["defer_reason"] == "USER_PIN"
                assert entry["message_id"] == mid
                assert entry["proposal_id"] is None
        with connect(client, cid) as desk:
            hydrated = [desk.until("ledger.update")["payload"]["entry"] for _ in range(2)]
            assert [e["message_id"] for e in hydrated] == [second, first]
            desk.send("ledger.resolve", {"entry_id": hydrated[0]["entry_id"]})
            done = desk.until("ledger.update")["payload"]["entry"]
            assert done["entry_id"] == hydrated[0]["entry_id"]
            assert done["status"] == "RESOLVED" and done["resolved_at"] is not None
            desk.send("ledger.resolve", {"entry_id": hydrated[0]["entry_id"]})
            assert desk.until("notice")["payload"]["code"] == "LEDGER_TRANSITION_REJECTED"
        with connect(client, cid) as desk:
            only = desk.until("ledger.update")["payload"]["entry"]
            assert only["message_id"] == first and only["status"] == "PINNED_UNRESOLVED"


def test_pin_of_awaiting_proposal_links_it_and_approval_resolves_the_entry(tmp_path: Path) -> None:
    parts = make(tmp_path)
    with TestClient(parts.asgi) as client, connect(client, uuid4()) as desk:
        desk.send("text.input", {"text": "propose a change"})
        ready_mid = desk.until("csp.ready")["payload"]["message_id"]
        pid = str(desk.until("hitl.request")["payload"]["proposal_id"])
        desk.send("ledger.pin", {"message_id": ready_mid})
        entry = desk.until("ledger.update")["payload"]["entry"]
        assert entry["proposal_id"] == pid and entry["defer_reason"] == "USER_PIN"
        desk.answer(pid, "DESKTOP_DIFF", 2)
        resolved = desk.until("ledger.update")["payload"]["entry"]
        assert resolved["entry_id"] == entry["entry_id"] and resolved["status"] == "RESOLVED"
        assert len(executed(parts)) == 1


def test_pin_of_unknown_message_sends_notice_and_creates_nothing(tmp_path: Path) -> None:
    parts = make(tmp_path)
    cid = uuid4()
    with TestClient(parts.asgi) as client:
        with connect(client, cid) as desk:
            desk.send("ledger.pin", {"message_id": str(uuid4())})
            assert desk.until("notice")["payload"]["code"] == "PIN_TARGET_UNKNOWN"
        with connect(client, cid) as desk:
            desk.send("ledger.resolve", {"entry_id": str(uuid4())})
            assert desk.until("notice")["payload"]["code"] == "LEDGER_TRANSITION_REJECTED"
