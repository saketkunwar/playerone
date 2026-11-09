"""Shared builders for the vanilla 8.2 (Wire_Protocol) suite.

Everything here is plain data: valid payload dicts for each event kind, envelope builders and a
fake WebSocket. No test writes outside pytest's ``tmp_path``.
"""
from __future__ import annotations

import copy
import json
from typing import Any
from uuid import UUID, uuid4

from capme.bridge.envelope import PROTOCOL_VERSION

SENTINEL_TS = 1_700_000_000_000


def uid() -> str:
    return str(uuid4())


def valid_csp(message_id: str | None = None) -> dict[str, Any]:
    """A minimal valid CSP as a JSON object."""
    return {
        "epistemic_summary": {
            "earcon_cue": "CHIME_VERIFIED",
            "dominant_derivation": "DIRECT_EXTRACTION",
            "has_unresolved_conflict": False,
        },
        "spoken_projection": {
            "bluf_headline": "All good.",
            "voice_options_prompt": "Say next.",
            "grammar_triggers": [],
        },
        "csp_version": "1.0",
        "message_id": message_id or uid(),
        "provenance_ledger": [],
        "audit_claims": [],
    }


def valid_affect() -> dict[str, Any]:
    return {
        "arousal_phys": 0.1,
        "frustration_ui": 0.2,
        "urgency_task": 0.3,
        "fatigue_cog": 0.4,
        "confidence": 0.5,
        "updated_at": SENTINEL_TS,
    }


def valid_pkm() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "items": [
            {
                "concept_key": "kubernetes",
                "aliases": ["k8s"],
                "volatility_class": "ARCH",
                "f0": 0.7,
                "t0_ms": SENTINEL_TS,
            }
        ],
    }


def valid_always_rule() -> dict[str, Any]:
    return {
        "rule_id": uid(),
        "knob": "headline_words",
        "value": 12,
        "created_at": SENTINEL_TS,
        "source": {"feedback_id": uid()},
    }


def valid_feedback() -> dict[str, Any]:
    return {
        "message_id": uid(),
        "element_ref": None,
        "target": "SELECTION",
        "kind": "NOT_USEFUL",
        "scope": "THIS_ONCE",
        "strength": "MILD",
        "knob": None,
    }


# One valid payload factory per catalogue event type (Req 3.2, 3.3).
PAYLOAD_FACTORIES: dict[str, Any] = {
    "csp.ready": lambda: {
        "message_id": (m := uid()),
        "csp": valid_csp(m),
        "render_cell": "GLANCEABLE_MOBILE",
    },
    "earcon.cue": lambda: {"message_id": uid(), "cue": "TONE_INFERRED"},
    "hitl.request": lambda: {
        "proposal_id": uid(),
        "message_id": uid(),
        "risk_tier": "HIGH_CRITICAL",
        "reversible": 0.25,
        "summary": "Delete the staging table",
        "allowed_surfaces": ["TAP", "VOICE"],
    },
    "ledger.update": lambda: {"entry": {"entry_id": uid(), "status": "OPEN"}},
    "pkm.change": lambda: {"change": {"kind": "ADD", "concept_key": "kubernetes"}},
    "notice": lambda: {"code": "LLM_UNAVAILABLE", "text": "try again later"},
    "text.input": lambda: {"text": "what changed since Friday?"},
    "hitl.answer": lambda: {
        "proposal_id": uid(),
        "decision": "APPROVE",
        "surface": "TAP",
        "confirmation_step": 1,
    },
    "mode.state": lambda: {
        "cognitive_mode": "MODE_2_GLANCEABLE",
        "device_class": "MOBILE_PORTRAIT_TOUCH",
        "manual_override": False,
        "affect": None,
    },
    "feedback.event": valid_feedback,
    "pkm.snapshot": lambda: {"pkm": valid_pkm(), "always_rules": [valid_always_rule()]},
    "control": lambda: {"action": "pause"},
    "ack": lambda: {"id": uid()},
}

OUTBOUND_TYPES = ["csp.ready", "earcon.cue", "hitl.request", "ledger.update", "pkm.change", "notice"]
INBOUND_NON_ACK = [
    "text.input",
    "hitl.answer",
    "mode.state",
    "feedback.event",
    "pkm.snapshot",
    "control",
]
ALL_TYPES = OUTBOUND_TYPES + INBOUND_NON_ACK + ["ack"]


def payload_for(event_type: str) -> dict[str, Any]:
    return copy.deepcopy(PAYLOAD_FACTORIES[event_type]())


def raw_envelope(
    event_type: str = "text.input",
    payload: dict[str, Any] | None = None,
    *,
    v: Any = PROTOCOL_VERSION,
    id: Any = None,
    ts: Any = SENTINEL_TS,
) -> dict[str, Any]:
    return {
        "v": v,
        "id": uid() if id is None else id,
        "type": event_type,
        "ts": ts,
        "payload": payload_for(event_type) if payload is None else payload,
    }


def frame(event_type: str = "text.input", payload: dict[str, Any] | None = None, **kw: Any) -> str:
    """A text frame (JSON string) carrying one envelope."""
    return json.dumps(raw_envelope(event_type, payload, **kw))


class Clock:
    """A settable millisecond clock injected into the Journal."""

    def __init__(self, now: int = SENTINEL_TS) -> None:
        self.now = now

    def __call__(self) -> int:
        return self.now


class FakeWS:
    """Records every frame written; can be told to fail."""

    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[str] = []
        self.fail = fail
        self.attempts = 0

    async def send_text(self, data: str) -> None:
        self.attempts += 1
        if self.fail:
            raise ConnectionError("socket closed")
        self.sent.append(data)

    # convenience views ---------------------------------------------------------------
    def envelopes(self) -> list[dict[str, Any]]:
        return [json.loads(s) for s in self.sent]

    def of_type(self, event_type: str) -> list[dict[str, Any]]:
        return [e for e in self.envelopes() if e["type"] == event_type]

    def notices(self) -> list[dict[str, Any]]:
        return self.of_type("notice")

    def acks(self) -> list[dict[str, Any]]:
        return self.of_type("ack")

    def acked_ids(self) -> list[str]:
        return [e["payload"]["id"] for e in self.acks()]

    def notice_codes(self) -> list[str]:
        return [e["payload"]["code"] for e in self.notices()]


def as_uuid(value: str) -> UUID:
    return UUID(value)


def ack_frame(envelope_id: str) -> str:
    return frame("ack", {"id": envelope_id})


def frame_id(text: str) -> str:
    return str(json.loads(text)["id"])


class HandlerLog:
    """Collects ``(conn, payload)`` pairs passed to a registered handler."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, Any]] = []

    async def __call__(self, conn: Any, payload: Any) -> None:
        self.calls.append((conn, payload))

    @property
    def payloads(self) -> list[Any]:
        return [p for _, p in self.calls]
