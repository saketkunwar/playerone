"""Task 21.1: KineticRenderer, glance_select and the live voice wiring (Req 4.6, 4.7, 4.9, 6.4,
13.8, 14.5, 15.9, 15.12 to 15.14).

Renderer and ``glance_select`` tests are pure. The wiring tests drive the real app (in-process,
fake LLM provider, risk classifier stubbed to "unavailable" which Req 13.4 maps to HIGH_CRITICAL)
with a fake VoiceGateway that records what would be spoken; the resolver's classifier is a
scripted double (Req 24.43: deterministic code that consumes classifier results).
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.bridge.kinetic_renderer import (
    NO_SOURCE_TEXT,
    KineticRenderer,
    source_speech,
    verbal_causal_summary,
    verbal_matrix_summary,
)
from capme.config import Settings
from capme.csp.glance import glance_select
from capme.csp.models import CSP
from capme.llm.provider import LLMRequest

TOKEN = "kinetic-wiring-token-" + "x" * 32
HEADLINE = " ".join(["word"] * 14)
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")
PINNED = "Pinned for desk — high-risk change queued"
PROPOSAL = {
    "target_resource": "prod/db",
    "target_scope": "prod/db",
    "state_before": {"a": 1},
    "state_after": {"a": 2},
    "human_rationale": "change a",
}


# --- CSP builders ---------------------------------------------------------------------------


def node(id_: str, status: str = "NOMINAL", weight: float = 0.1, label: str | None = None,
         etype: str = "DIRECT_EXTRACTION") -> dict[str, Any]:
    return {"id": id_, "label": label, "status": status, "criticality_weight": weight,
            "epistemic_type": etype, "provenance_span_ids": []}


def make_csp(*, nodes: list[dict[str, Any]] | None = None, matrix: dict[str, Any] | None = None,
             spans: list[dict[str, Any]] | None = None, headline: str = "Revenue is up") -> CSP:
    doc: dict[str, Any] = {
        "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                              "has_unresolved_conflict": False},
        "spoken_projection": {"bluf_headline": headline, "voice_options_prompt": "", "grammar_triggers": []},
        "csp_version": "1", "message_id": str(uuid4()),
        "provenance_ledger": spans or [], "audit_claims": [],
    }
    if nodes is not None:
        doc["visual_topology"] = {"topology_kind": "CAUSAL_CHAIN", "nodes": nodes, "edges": []}
    if matrix is not None:
        doc["comparative_matrix"] = matrix
    return CSP.model_validate(doc)


def span(title: str = "Q3 report", recorded_at: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"span_id": "s1", "source_title": title, "byte_start": 0, "byte_end": 5}
    if recorded_at is not None:
        out["recorded_at"] = recorded_at
    return out


MATRIX = {
    "entities": [{"entity_id": "e1", "label": "Plant A"},
                 {"entity_id": "e2", "label": "Plant B", "is_anomalous": True}],
    "attributes": [{"attribute_id": "a2", "label": "Yield", "priority_rank": 2, "unit": "%"},
                   {"attribute_id": "a1", "label": "Downtime", "priority_rank": 1, "unit": "h"}],
    "cells": [{"entity_id": "e2", "attribute_id": "a1", "value": 4.5},
              {"entity_id": "e2", "attribute_id": "a2", "value": 80},
              {"entity_id": "e1", "attribute_id": "a1", "value": 1}],
}


# --- glance_select (Req 7.1 to 7.5, steps 1 to 3) ---------------------------------------------


def glance(nodes: list[dict[str, Any]], k: int = 3) -> list[str]:
    csp = make_csp(nodes=nodes)
    assert csp.visual_topology is not None
    return [n.id for n in glance_select(csp.visual_topology, k)]


def test_glance_keeps_conflicts_first_then_weight_then_id() -> None:
    nodes = [node("d", "WARNING", 0.3), node("c", "CRITICAL", 0.9), node("b", "CONFLICT", 0.2),
             node("a", "CRITICAL", 0.9), node("z", "NOMINAL", 0.1)]
    assert glance(nodes, 3) == ["b", "a", "c"]


def test_glance_keeps_only_conflicts_when_they_exceed_the_cap() -> None:  # Req 7.4
    nodes = [node(f"c{i}", "CONFLICT", 0.1) for i in range(5)] + [node("w", "CRITICAL", 1.0)]
    assert glance(nodes, 3) == [f"c{i}" for i in range(5)]


def test_glance_retains_by_weight_and_conflict_derivation_and_falls_back_to_top_node() -> None:
    assert glance([node("a", "NOMINAL", 0.75), node("b", "NOMINAL", 0.74)]) == ["a"]  # Req 7.1
    assert glance([node("a", "NOMINAL", 0.1, etype="CONFLICT_DETECTED"), node("b")]) == ["a"]
    assert glance([node("b", "NOMINAL", 0.5), node("a", "NOMINAL", 0.5), node("c", "NOMINAL", 0.2)]) == ["a"]  # 7.5
    assert glance([]) == []


# --- verbal summaries (design "KineticRenderer") ------------------------------------------------


def test_causal_summary_template() -> None:
    one = make_csp(nodes=[node("n1", "CRITICAL", 0.9, "Pump")])
    assert verbal_causal_summary(one) == "Pump is critical."
    two = make_csp(nodes=[node("n1", "CRITICAL", 0.9, "Pump"), node("n2", "WARNING", 0.5, "Valve")])
    assert verbal_causal_summary(two) == "Pump is critical. It connects to Valve."
    three = make_csp(nodes=[node("n1", "CONFLICT", 0.9), node("n2", "WARNING", 0.5, "Valve"),
                            node("n3", "WARNING", 0.4, "Gauge"), node("n4", "WARNING", 0.3, "Dial")])
    assert verbal_causal_summary(three) == "n1 is conflict. It connects to Valve and Gauge."  # label falls back to id
    assert verbal_causal_summary(make_csp()) is None
    assert verbal_causal_summary(make_csp(nodes=[])) is None


def test_matrix_summary_uses_the_anomalous_row_and_rank_1_attribute() -> None:
    assert verbal_matrix_summary(make_csp(matrix=MATRIX)) == "Plant B: Downtime is 4.5h."
    no_anomaly = {**MATRIX, "entities": [{"entity_id": "e1", "label": "Plant A"}]}
    assert verbal_matrix_summary(make_csp(matrix=no_anomaly)) is None
    no_cell = {**MATRIX, "cells": []}
    assert verbal_matrix_summary(make_csp(matrix=no_cell)) is None
    assert verbal_matrix_summary(make_csp()) is None


def test_source_speech_date_rules() -> None:
    dated = make_csp(spans=[span(recorded_at="2026-03-05T10:00:00Z")])
    assert source_speech(dated) == "Source: Q3 report, 2026-03-05."
    undated = make_csp(spans=[span()])
    assert source_speech(undated, lambda title: datetime(2025, 1, 2, tzinfo=UTC).date()) == "Source: Q3 report, 2025-01-02."
    assert source_speech(undated) == "Source: Q3 report."
    assert source_speech(make_csp()) == NO_SOURCE_TEXT


def test_speech_for_dispatch() -> None:
    renderer = KineticRenderer()
    csp = make_csp(nodes=[node("n1", "CRITICAL", 0.9, "Pump")], matrix=MATRIX, spans=[span()])

    async def go() -> None:
        assert await renderer.speech_for(csp, "EXPAND_WHY") == "Pump is critical. Plant B: Downtime is 4.5h."
        assert await renderer.speech_for(csp, "READ_SOURCE") == "Source: Q3 report."
        assert await renderer.speech_for(csp, "PIN_FOR_DESK") is None
        assert await renderer.speech_for(make_csp(), "EXPAND_WHY") is None
        assert await renderer.speech_for(None, "EXPAND_WHY") is None
        await renderer.on_release(csp)
        assert renderer.active_csp is csp

    asyncio.run(go())


# --- live wiring --------------------------------------------------------------------------------


class SlowOrFastProvider:
    """Emits a CSP; text starting with ``propose`` carries a HITL proposal and ``slow`` waits."""

    def __init__(self) -> None:
        self.finished = 0

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        text = req.messages[-1].content
        if text.startswith("slow"):
            await asyncio.sleep(5)
        match = UUID_RE.search(req.system)
        assert match is not None
        doc: dict[str, Any] = {
            "epistemic_summary": {"earcon_cue": "CHIME_VERIFIED", "dominant_derivation": "DIRECT_EXTRACTION",
                                  "has_unresolved_conflict": False},
            "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.0.0", "message_id": match.group(0), "provenance_ledger": [], "audit_claims": [],
        }
        if text.startswith("propose"):
            doc["hitl_proposal"] = PROPOSAL
        out = json.dumps(doc)
        yield out[:40]
        yield out[40:]
        self.finished += 1

    async def complete_text(self, req: LLMRequest) -> str:
        return "plain"


class FakeGateway:
    """What the adapter needs from a VoiceGateway; records speech instead of making audio."""

    def __init__(self) -> None:
        self.connected = True
        self.turn_seq = 0
        self.queue = SimpleNamespace(bot_speaking=False)
        self.said: list[tuple[str, str | None]] = []
        self.interrupts = 0
        self.on_transcript: Any = None

    def say(self, text: str, key: str | None = None) -> Any:
        self.said.append((text, key))
        return SimpleNamespace(done=lambda: True)

    async def interrupt(self) -> None:
        self.interrupts += 1

    def user_started(self) -> None: ...
    def bot_started(self) -> None: ...
    def bot_stopped(self) -> None: ...


def scripted(table: dict[str, tuple[str, dict[str, Any]]]) -> Callable[..., Any]:
    """A classifier double: the utterance picks the intent (Req 24.43)."""

    async def classify(site: str, state: dict[str, Any], questions: Any) -> dict[str, Any]:
        intent, extra = table.get(state["text"], ("UNRECOGNIZED_NOISE", {}))
        out: dict[str, Any] = {
            "kinetic_voice_intent": SimpleNamespace(
                probabilities={"UNRECOGNIZED_NOISE": 0.05, intent: 0.95}, model_version="test"),
            "is_new_request": SimpleNamespace(probability_true=0.0),
            "contains_pin_memo": SimpleNamespace(value=0.0),
        }
        out.update(extra)
        return out

    return classify


@pytest.fixture(autouse=True)
def _classifier_unavailable(monkeypatch: pytest.MonkeyPatch) -> None:
    async def none(_p: Any) -> None:
        return None

    monkeypatch.setattr("capme.csp.enrich.risk_answers", none)


def frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=1, payload=payload))


class Phone:
    def __init__(self, ws: Any) -> None:
        self.ws = ws

    def until(self, type_: str, code: str | None = None) -> dict[str, Any]:
        for _ in range(40):
            msg: dict[str, Any] = json.loads(self.ws.receive_text())
            if msg["type"] != "ack":
                self.ws.send_text(frame("ack", {"id": msg["id"]}))
            if msg["type"] == type_ and (code is None or msg["payload"].get("code") == code):
                return msg
        raise AssertionError(f"no {type_} {code}")

    def send(self, type_: str, payload: dict[str, Any]) -> None:
        self.ws.send_text(frame(type_, payload))


class Rig:
    def __init__(self, parts: AppParts, client: TestClient, phone: Phone, gw: FakeGateway | None) -> None:
        self.parts, self.client, self.phone, self.gw = parts, client, phone, gw
        assert parts.voice is not None and parts.text_slice is not None
        self.voice, self.slice = parts.voice, parts.text_slice

    def call(self, fn: Callable[..., Any], *args: Any) -> Any:
        return self.client.portal.call(fn, *args)  # type: ignore[union-attr]

    def transcript(self, text: str, during_bot: bool = False) -> None:
        assert self.gw is not None and self.gw.on_transcript is not None
        t = SimpleNamespace(text=text, turn_seq=1, during_bot=during_bot)
        self.call(self.gw.on_transcript, t)

    def turn(self, text: str) -> dict[str, Any]:
        self.phone.send("text.input", {"text": text})
        return self.phone.until("csp.ready")

    def wait(self, cond: Callable[[], bool], what: str) -> None:
        for _ in range(100):
            if cond():
                return
            time.sleep(0.03)
        raise AssertionError(what)

    def ledger(self) -> list[Any]:
        assert self.parts.text_slice is not None and self.parts.text_slice.desk is not None
        return list(self.call(self.parts.text_slice.desk.ledger.unresolved_for_hydration))


@contextmanager
def rig(tmp_path: Path, classifier: Callable[..., Any] | None = None, *, audio: bool = True) -> Iterator[Rig]:
    parts = build_app(Settings(bearer_token=SecretStr(TOKEN)), l3_path=tmp_path / "l3.db", tick_interval_s=None,
                      provider=SlowOrFastProvider(),  # type: ignore[arg-type]
                      static_dir=tmp_path / "nostatic")
    assert parts.voice is not None
    if classifier is not None:
        parts.voice.classifier = classifier
    with TestClient(parts.asgi) as client, client.websocket_connect(
        f"/ws?client_id={uuid4()}&client_type=android", subprotocols=[f"capme.bearer.{TOKEN}"]
    ) as ws:
        phone = Phone(ws)
        phone.until("mode.state")
        gw = FakeGateway() if audio else None
        r = Rig(parts, client, phone, gw)
        if gw is not None:
            r.call(parts.voice.shim.attach_voice, gw)
        yield r


def test_headline_is_spoken_on_release_with_the_message_id_key(tmp_path: Path) -> None:  # Req 4.1, 6.4
    with rig(tmp_path) as r:
        assert r.gw is not None
        mid = r.turn("hello")["payload"]["message_id"]
        r.wait(lambda: r.gw is not None and len(r.gw.said) >= 1, "headline not spoken")
        assert r.gw.said[0] == (HEADLINE, mid)


def test_high_critical_proposal_on_the_phone_is_deferred_and_pinned_speech_is_spoken(tmp_path: Path) -> None:  # Req 13.8
    with rig(tmp_path) as r:
        assert r.gw is not None
        r.turn("propose a change")
        r.wait(lambda: r.gw is not None and any(t == PINNED for t, _k in r.gw.said), "no pinned-for-desk speech")
        entries = r.ledger()
        assert [(str(e.defer_reason), str(e.status)) for e in entries] == [
            ("HIGH_CRITICAL_DEFERRED", "PINNED_UNRESOLVED")
        ]
        keys = [k for t, k in r.gw.said if t == PINNED]
        assert len(keys) == 1 and keys[0] is not None and keys[0].startswith("pinned_for_desk:")


def test_no_audio_session_still_sends_csp_ready_and_audio_unavailable(tmp_path: Path) -> None:  # Req 4.9
    with rig(tmp_path, audio=False) as r:
        r.phone.send("text.input", {"text": "hello"})
        ready = r.phone.until("csp.ready")
        assert ready["payload"]["render_cell"] == "GLANCEABLE_MOBILE"
        assert r.phone.until("notice", "AUDIO_UNAVAILABLE")["payload"]["code"] == "AUDIO_UNAVAILABLE"


def test_voice_pin_creates_a_user_pin_entry_for_the_latest_csp(tmp_path: Path) -> None:  # Req 14.5
    with rig(tmp_path, scripted({"pin that": ("PIN_FOR_DESK", {})})) as r:
        mid = r.turn("hello")["payload"]["message_id"]
        r.wait(lambda: r.gw is not None and bool(r.gw.said), "not spoken")
        r.transcript("pin that")
        entries = r.ledger()
        assert len(entries) == 1
        assert str(entries[0].defer_reason) == "USER_PIN" and str(entries[0].message_id) == mid
        assert entries[0].proposal_id is None


def test_voice_pin_links_the_awaiting_proposal(tmp_path: Path) -> None:  # Req 14.5, 15.12
    with rig(tmp_path, scripted({"pin that": ("PIN_FOR_DESK", {})})) as r:
        assert r.slice.desk is not None
        # raised from a phone in MODE_2 it would be deferred, so raise it on the desk path instead:
        r.phone.send("mode.state", {"cognitive_mode": "MODE_3_DEEP_AUDIT", "device_class": "MOBILE_PORTRAIT_TOUCH",
                                    "manual_override": True, "affect": None})
        r.phone.send("text.input", {"text": "propose a change"})
        r.phone.until("csp.ready")
        req = r.phone.until("hitl.request")
        r.transcript("pin that")
        entries = r.ledger()
        assert len(entries) == 1 and str(entries[0].proposal_id) == req["payload"]["proposal_id"]


def test_nothing_pending_is_spoken_when_no_csp_or_proposal(tmp_path: Path) -> None:  # Req 15.12
    table = {"why": ("EXPAND_WHY", {}), "approve it": ("APPROVE_PROPOSAL", {})}
    with rig(tmp_path, scripted(table)) as r:
        assert r.gw is not None
        r.transcript("why")
        spoken = [t for t, _k in r.gw.said]
        assert len(spoken) == 1 and len(spoken[0].split()) <= 8
        r.turn("hello")
        r.wait(lambda: r.gw is not None and len(r.gw.said) >= 2, "headline")
        r.transcript("approve it")
        assert len([t for t, _k in r.gw.said if len(t.split()) <= 8 and t != HEADLINE]) == 2
        assert r.slice.desk is not None and r.slice.desk.executor.records == []  # type: ignore[attr-defined]


def test_expand_why_speaks_the_renderer_summary_of_the_latest_csp(tmp_path: Path) -> None:  # Req 6.4
    with rig(tmp_path, scripted({"why": ("EXPAND_WHY", {})})) as r:
        assert r.gw is not None
        csp = make_csp(nodes=[node("n1", "CRITICAL", 0.9, "Pump")], matrix=MATRIX)
        session = r.voice.resolver.session_id  # type: ignore[union-attr]
        r.call(r.voice.on_release, csp, session)
        r.transcript("why")
        assert r.gw.said[-1][0] == "Pump is critical. Plant B: Downtime is 4.5h."


def test_set_mode_intent_reaches_the_mode_detector_as_a_voice_selection(tmp_path: Path) -> None:  # Req 15.13
    table = {"go deep": ("SET_MODE", {"requested_mode": SimpleNamespace(top_choice="MODE_3_DEEP_AUDIT")})}
    with rig(tmp_path, scripted(table)) as r:
        r.transcript("go deep")
        state = r.phone.until("mode.state")  # announce() comes first, then the SET_MODE notice
        assert state["payload"]["cognitive_mode"] == "MODE_3_DEEP_AUDIT" and state["payload"]["manual_override"] is True
        assert r.phone.until("notice", "SET_MODE")["payload"]["text"] == "MODE_3_DEEP_AUDIT"


def test_inline_feedback_intent_reaches_the_feedback_router(tmp_path: Path) -> None:  # Req 15.14
    with rig(tmp_path, scripted({"too long": ("INLINE_FEEDBACK", {})})) as r:
        r.transcript("too long")
        assert r.voice.feedback.received == ["too long"]  # type: ignore[attr-defined]


def test_noise_and_bot_time_transcripts_are_discarded_silently(tmp_path: Path) -> None:  # Req 15.8, 15.9
    with rig(tmp_path, scripted({})) as r:
        assert r.gw is not None
        r.transcript("hmm")
        r.transcript("why", during_bot=True)
        assert r.gw.said == [] and r.ledger() == []


def test_stop_phrase_interrupts_and_cancels_the_running_turn(tmp_path: Path) -> None:  # Req 4.6
    with rig(tmp_path) as r:
        assert r.gw is not None
        r.phone.send("text.input", {"text": "slow answer"})
        r.wait(lambda: bool(r.slice._tasks), "turn did not start")  # noqa: SLF001
        r.transcript("stop")
        r.wait(lambda: not r.slice._tasks, "turn not cancelled")  # noqa: SLF001
        assert r.gw.interrupts == 1 and r.gw.said == []


def test_control_stop_cancels_turns_and_pause_resume_gate_speech(tmp_path: Path) -> None:  # Req 4.6, 4.7
    with rig(tmp_path) as r:
        assert r.gw is not None
        r.phone.send("text.input", {"text": "slow answer"})
        r.wait(lambda: bool(r.slice._tasks), "turn did not start")  # noqa: SLF001
        r.phone.send("control", {"action": "stop"})
        r.wait(lambda: not r.slice._tasks, "turn not cancelled")  # noqa: SLF001
        assert r.gw.interrupts == 1

        r.phone.send("control", {"action": "pause"})
        r.wait(lambda: r.gw is not None and r.gw.interrupts == 2, "pause did not interrupt")
        r.turn("hello while paused")
        time.sleep(0.3)
        assert r.gw.said == []  # csp.ready arrived, nothing was said
        r.phone.send("control", {"action": "resume"})
        time.sleep(0.2)
        r.turn("hello again")
        r.wait(lambda: r.gw is not None and len(r.gw.said) == 1, "no speech after resume")
        assert r.gw.interrupts == 2


def test_other_text_starts_a_new_turn(tmp_path: Path) -> None:  # Req 15.4
    table = {"what is revenue": ("UNRECOGNIZED_NOISE", {"is_new_request": SimpleNamespace(probability_true=0.95)})}

    async def classify(site: str, state: Any, questions: Any) -> Any:
        out = await scripted(table)(site, state, questions)
        out["kinetic_voice_intent"] = SimpleNamespace(probabilities={"EXPAND_WHY": 0.3, "UNRECOGNIZED_NOISE": 0.2},
                                                      model_version="test")
        return out

    with rig(tmp_path, classify) as r:
        assert r.gw is not None
        r.transcript("what is revenue")
        ready = r.phone.until("csp.ready")
        assert UUID(ready["payload"]["message_id"])
        r.wait(lambda: r.gw is not None and len(r.gw.said) == 1, "new turn not spoken")
