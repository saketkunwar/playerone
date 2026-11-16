"""Unit tests for the Wire_Protocol (task 8.2; Req 3.1-3.13, 17.1).

Covers behaviour beyond the locked harness: every event kind, error paths, journal
retention and scoping, the bridge's handling of dead sockets and misuse.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from capme.bridge.envelope import (
    PROTOCOL_VERSION,
    Envelope,
    EnvelopeError,
    PayloadError,
    UnknownType,
    envelope_to_json,
    parse_envelope,
    parse_payload,
)
from capme.bridge.events import (
    LedgerPin,
    LedgerResolve,
    EVENT_MODELS,
    INBOUND_TYPES,
    Ack,
    Control,
    CspReady,
    EarconCue,
    FeedbackEvent,
    HitlAnswer,
    HitlRequest,
    LedgerUpdate,
    ModeState,
    Notice,
    PkmChangeEvent,
    PkmSnapshot,
    TextInput,
)
from capme.bridge.journal import PROCESSED_RETENTION_MS, Journal
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.memory.l3 import L3Store

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


class FakeWs:
    def __init__(self, *, fail: bool = False) -> None:
        self.sent: list[str] = []
        self.fail = fail

    async def send_text(self, data: str) -> None:
        if self.fail:
            raise RuntimeError("socket closed")
        self.sent.append(data)

    def frames(self) -> list[dict[str, Any]]:
        return [json.loads(f) for f in self.sent]


def conn_for(ws: FakeWs, client_id: UUID | None = None) -> ClientConnection:
    return ClientConnection(
        client_id=client_id or uuid4(),
        client_type="desktop",
        session_id=uuid4(),
        cognitive_mode="MODE_3_DEEP_AUDIT",  # type: ignore[arg-type]
        device_class="DESKTOP_LANDSCAPE",  # type: ignore[arg-type]
        manual_override=False,
        activity_state="UNKNOWN",  # type: ignore[arg-type]
        ws=ws,
    )


def wire(
    type_: str,
    payload: Any,
    *,
    v: Any = PROTOCOL_VERSION,
    id_: Any = None,
    ts: Any = 1_700_000_000_000,
) -> str:
    return json.dumps({"v": v, "id": id_ or str(uuid4()), "type": type_, "ts": ts, "payload": payload})


def parsed(type_: str, payload: Any) -> Envelope:
    env = parse_envelope(wire(type_, payload))
    assert isinstance(env, Envelope)
    return env


# --- envelope shape ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{",
        '{"v":1,"id":"00000000-0000-4000-8000-000000000000","type":"notice","ts":1,"payload":{}} x',
        wire("notice", {}, v=1.5),
        wire("notice", {}, v="1"),
        wire("notice", {}, ts=1.5),
        wire("notice", {}, ts=None),
        wire("", {}),
        wire("x" * 65, {}),
        wire(None, {}),  # type: ignore[arg-type]
        wire("notice", None),
        wire("notice", "text"),
        wire("notice", {}, id_="00000000-0000-1000-8000-000000000000"),
        wire("notice", {}, id_=12345),
        '{"v":NaN,"id":"%s"}' % uuid4(),
        wire("notice", {}).replace("{}", '{"n": NaN}'),
        wire("notice", {}).replace("{}", '{"n": Infinity}'),
        "[" * 100000,
    ],
)
def test_malformed_envelopes_are_envelope_errors(raw: str) -> None:
    result = parse_envelope(raw)
    assert isinstance(result, EnvelopeError)
    assert result.reason


def test_type_length_boundaries_are_accepted() -> None:
    assert isinstance(parse_envelope(wire("x", {})), Envelope)
    assert isinstance(parse_envelope(wire("x" * 64, {})), Envelope)


def test_envelope_fields_and_json_round_trip() -> None:
    env = parsed("notice", {"code": "SET_MODE", "text": "héllo ✓"})
    assert env.v == PROTOCOL_VERSION
    assert env.type == "notice"
    assert env.ts == 1_700_000_000_000
    text = envelope_to_json(env)
    assert "héllo ✓" in text
    assert json.loads(text) == {
        "v": 1,
        "id": str(env.id),
        "type": "notice",
        "ts": 1_700_000_000_000,
        "payload": {"code": "SET_MODE", "text": "héllo ✓"},
    }
    assert parse_envelope(text) == env


def test_envelope_is_immutable_and_rejects_extra_fields() -> None:
    env = parsed("notice", {})
    with pytest.raises(ValidationError):
        env.ts = 2  # type: ignore[misc]
    with pytest.raises(ValidationError):
        Envelope.model_validate({**env.model_dump(), "extra": 1})


def test_envelope_to_json_rejects_non_finite_numbers() -> None:
    env = Envelope(v=1, id=uuid4(), type="x", ts=1, payload={"n": float("nan")})
    with pytest.raises(ValueError):
        envelope_to_json(env)


# --- payload models: every event kind --------------------------------------------------------


def csp_payload() -> dict[str, Any]:
    mid = str(uuid4())
    return {
        "epistemic_summary": {
            "earcon_cue": "CHIME_VERIFIED",
            "dominant_derivation": "DIRECT_EXTRACTION",
            "has_unresolved_conflict": False,
        },
        "spoken_projection": {"bluf_headline": "Done", "voice_options_prompt": "", "grammar_triggers": []},
        "csp_version": "1",
        "message_id": mid,
        "provenance_ledger": [],
        "audit_claims": [],
    }


def valid_payloads() -> dict[str, dict[str, Any]]:
    csp = csp_payload()
    return {
        "csp.ready": {"message_id": csp["message_id"], "csp": csp, "render_cell": "KINETIC_MOBILE"},
        "earcon.cue": {"message_id": str(uuid4()), "cue": "ALERT_CONFLICT"},
        "hitl.request": {
            "proposal_id": str(uuid4()),
            "message_id": str(uuid4()),
            "risk_tier": "HIGH_CRITICAL",
            "reversible": 0.25,
            "summary": "Delete it",
            "allowed_surfaces": ["TAP", "DESKTOP_DIFF"],
        },
        "ledger.update": {"entry": {"entry_id": str(uuid4())}},
        "pkm.change": {"change": {"op": "TOUCH_ITEM"}},
        "notice": {"code": "SPEECH_STARTED", "text": str(uuid4())},
        "text.input": {"text": "hello"},
        "hitl.answer": {
            "proposal_id": str(uuid4()),
            "decision": "DECLINE",
            "surface": "VOICE",
            "confirmation_step": 1,
        },
        "mode.state": {
            "cognitive_mode": "MODE_1_KINETIC",
            "device_class": "MOBILE_PORTRAIT_TOUCH",
            "manual_override": True,
            "affect": {
                "arousal_phys": 0.1,
                "frustration_ui": 0.2,
                "urgency_task": 0.3,
                "fatigue_cog": 0.4,
                "confidence": 0.5,
                "updated_at": 1_700_000_000_000,
            },
            "activity_state": "RUNNING",
        },
        "feedback.event": {
            "message_id": str(uuid4()),
            "element_ref": {"element_kind": "CLAIM", "element_key": 0},
            "target": "CORRECTNESS",
            "kind": "WRONG",
            "scope": "ALWAYS",
            "strength": "STRONG",
            "knob": None,
        },
        "pkm.snapshot": {"pkm": {"items": []}, "always_rules": []},
        "ledger.pin": {"message_id": str(uuid4())},
        "ledger.resolve": {"entry_id": str(uuid4())},
        "control": {"action": "capme_disable"},
        "ack": {"id": str(uuid4())},
    }


EXPECTED_MODEL = {
    "csp.ready": CspReady,
    "earcon.cue": EarconCue,
    "hitl.request": HitlRequest,
    "ledger.update": LedgerUpdate,
    "pkm.change": PkmChangeEvent,
    "notice": Notice,
    "text.input": TextInput,
    "hitl.answer": HitlAnswer,
    "ledger.pin": LedgerPin,  # CAPME extension beyond Req 3.3 (desk pin)
    "ledger.resolve": LedgerResolve,  # CAPME extension (Req 14.10, mark resolved)
    "mode.state": ModeState,
    "feedback.event": FeedbackEvent,
    "pkm.snapshot": PkmSnapshot,
    "control": Control,
    "ack": Ack,
}


def test_catalogue_is_exactly_the_requirement_3_events() -> None:
    assert dict(EVENT_MODELS) == EXPECTED_MODEL
    assert INBOUND_TYPES == {
        "text.input",
        "hitl.answer",
        "ledger.pin",
        "ledger.resolve",
        "mode.state",
        "feedback.event",
        "pkm.snapshot",
        "control",
        "ack",
    }


@pytest.mark.parametrize("type_", sorted(EXPECTED_MODEL))
def test_every_event_kind_parses_to_its_model(type_: str) -> None:
    result = parse_payload(parsed(type_, valid_payloads()[type_]))
    assert type(result) is EXPECTED_MODEL[type_]


@pytest.mark.parametrize("type_", sorted(EXPECTED_MODEL))
def test_every_event_kind_rejects_an_extra_field(type_: str) -> None:
    payload = {**valid_payloads()[type_], "surprise": 1}
    assert isinstance(parse_payload(parsed(type_, payload)), PayloadError)


def test_payload_error_names_the_type() -> None:
    result = parse_payload(parsed("text.input", {}))
    assert isinstance(result, PayloadError)
    assert result.type == "text.input"
    assert "text.input" in result.reason


def test_unknown_type_result_names_the_type() -> None:
    result = parse_payload(parsed("future.thing", {"a": 1}))
    assert result == UnknownType("future.thing")


@pytest.mark.parametrize(
    ("type_", "field", "bad"),
    [
        ("text.input", "text", ""),
        ("text.input", "text", "x" * 8001),
        ("text.input", "text", 5),
        ("hitl.answer", "decision", "MAYBE"),
        ("hitl.answer", "surface", "SMOKE_SIGNAL"),
        ("hitl.answer", "confirmation_step", 3),
        ("hitl.answer", "confirmation_step", 0),
        ("hitl.answer", "confirmation_step", "1"),
        ("hitl.answer", "confirmation_step", True),
        ("hitl.answer", "proposal_id", "nope"),
        ("mode.state", "manual_override", "yes"),
        ("mode.state", "cognitive_mode", "MODE_9"),
        ("mode.state", "device_class", "WATCH"),
        ("mode.state", "activity_state", "FLYING"),
        ("mode.state", "affect", {"confidence": 2}),
        ("control", "action", "reboot"),
        ("ack", "id", "nope"),
        ("notice", "code", "lower_case"),
        ("notice", "code", ""),
        ("notice", "text", None),
        ("hitl.request", "reversible", 1.5),
        ("hitl.request", "reversible", -0.1),
        ("hitl.request", "risk_tier", "EXTREME"),
        ("hitl.request", "allowed_surfaces", ["CARRIER_PIGEON"]),
        ("csp.ready", "render_cell", "HOLOGRAM"),
        ("earcon.cue", "cue", "KLAXON"),
        ("pkm.snapshot", "always_rules", [{"bad": 1}]),
    ],
)
def test_bad_field_values_are_payload_errors(type_: str, field: str, bad: Any) -> None:
    payload = {**valid_payloads()[type_], field: bad}
    assert isinstance(parse_payload(parsed(type_, payload)), PayloadError)


def test_text_input_length_boundaries() -> None:
    assert isinstance(parse_payload(parsed("text.input", {"text": "x"})), TextInput)
    assert isinstance(parse_payload(parsed("text.input", {"text": "x" * 8000})), TextInput)


def test_mode_state_activity_state_is_optional_and_affect_nullable() -> None:
    payload = valid_payloads()["mode.state"]
    payload["affect"] = None
    del payload["activity_state"]
    result = parse_payload(parsed("mode.state", payload))
    assert isinstance(result, ModeState)
    assert result.affect is None
    assert result.activity_state is None


def test_hitl_request_reversible_bounds_are_inclusive() -> None:
    for value in (0, 1, 0.0, 1.0):
        payload = {**valid_payloads()["hitl.request"], "reversible": value}
        assert isinstance(parse_payload(parsed("hitl.request", payload)), HitlRequest)


def feedback(**update: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "message_id": str(uuid4()),
        "element_ref": None,
        "target": "SELECTION",
        "kind": "MISSED_ITEM",
        "scope": "THIS_ONCE",
        "strength": "MILD",
        "knob": None,
    }
    return {**base, **update}


def test_feedback_knob_required_iff_presentation() -> None:
    ok = feedback(target="PRESENTATION", kind="TOO_LONG", knob="headline_words")
    assert isinstance(parse_payload(parsed("feedback.event", ok)), FeedbackEvent)
    assert isinstance(parse_payload(parsed("feedback.event", feedback(target="PRESENTATION"))), PayloadError)
    assert isinstance(parse_payload(parsed("feedback.event", feedback(knob="pacing"))), PayloadError)
    for target in ("SELECTION", "KNOWLEDGE"):
        assert isinstance(parse_payload(parsed("feedback.event", feedback(target=target))), FeedbackEvent)
    bad_knob = feedback(target="PRESENTATION", knob="volume")
    assert isinstance(parse_payload(parsed("feedback.event", bad_knob)), PayloadError)


def test_feedback_correctness_needs_claim_or_node_element_ref() -> None:
    def check(ref: Any) -> object:
        return parse_payload(parsed("feedback.event", feedback(target="CORRECTNESS", kind="WRONG", element_ref=ref)))

    assert isinstance(check({"element_kind": "CLAIM", "element_key": 2}), FeedbackEvent)
    assert isinstance(check({"element_kind": "NODE", "element_key": "n1"}), FeedbackEvent)
    assert isinstance(check(None), PayloadError)
    assert isinstance(check({"element_kind": "MATRIX_ATTRIBUTE", "element_key": 1}), PayloadError)


def test_feedback_element_ref_shapes() -> None:
    def check(ref: Any) -> object:
        return parse_payload(parsed("feedback.event", feedback(element_ref=ref)))

    assert isinstance(check({"element_kind": "MATRIX_ATTRIBUTE", "element_key": 3}), FeedbackEvent)
    assert isinstance(check({"element_kind": "NODE", "element_key": "a.b:c-1"}), FeedbackEvent)
    assert isinstance(check({"element_kind": "NODE", "element_key": True}), PayloadError)
    assert isinstance(check({"element_kind": "NODE", "element_key": "has space"}), PayloadError)
    assert isinstance(check({"element_kind": "ROW", "element_key": 1}), PayloadError)
    assert isinstance(check({"element_kind": "NODE"}), PayloadError)


@pytest.mark.parametrize(
    ("field", "bad"),
    [
        ("target", "EVERYTHING"),
        ("kind", "BORING"),
        ("scope", "FOREVER"),
        ("strength", "MEDIUM"),
        ("message_id", "nope"),
    ],
)
def test_feedback_enum_fields_are_checked(field: str, bad: str) -> None:
    assert isinstance(parse_payload(parsed("feedback.event", feedback(**{field: bad}))), PayloadError)


# --- journal ---------------------------------------------------------------------------------


def with_journal(tmp_path: Path, body: Callable[[Journal], Awaitable[T]], **kw: Any) -> T:
    async def go() -> T:
        journal = Journal(tmp_path / "l3.db", **kw)
        try:
            return await body(journal)
        finally:
            await journal.close()

    return run(go())


def test_journal_uses_the_l3_tables_without_new_migrations(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        await journal.append(uuid4(), uuid4(), "{}")

    with_journal(tmp_path, body)
    con = sqlite3.connect(tmp_path / "l3.db")
    try:
        versions = [r[0] for r in con.execute("SELECT version FROM schema_migrations")]
        shipped = sorted(
            int(f.name.split("_", 1)[0])
            for f in (Path(__file__).parents[3] / "src/capme/memory/migrations/l3").glob("*.sql")
        )
        assert shipped[:3] == [1, 2, 3]
        # the journal adds no migration of its own: only the shipped L3 migrations are applied
        assert versions == shipped
        assert con.execute("SELECT count(*) FROM wire_journal").fetchone() == (1,)
    finally:
        con.close()


def test_journal_is_lazy_and_creates_parent_directory(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "dir" / "l3.db"

    async def go() -> None:
        journal = Journal(str(path))
        assert not path.exists()
        await journal.close()  # closing an unused journal is fine
        await journal.append(uuid4(), uuid4(), "{}")
        assert path.exists()
        await journal.close()
        await journal.close()

    run(go())


def test_append_assigns_increasing_seq_per_client_and_pending_is_ordered(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        a, b = uuid4(), uuid4()
        ids = [uuid4() for _ in range(4)]
        assert await journal.append(a, ids[0], "a0") == 1
        assert await journal.append(a, ids[1], "a1") == 2
        assert await journal.append(b, ids[2], "b0") == 1
        assert await journal.append(a, ids[3], "a2") == 3
        rows = await journal.pending(a)
        assert [(r.envelope_id, r.seq, r.envelope_json) for r in rows] == [
            (ids[0], 1, "a0"),
            (ids[1], 2, "a1"),
            (ids[3], 3, "a2"),
        ]
        assert [r.envelope_json for r in await journal.pending(b)] == ["b0"]
        assert await journal.pending(uuid4()) == []

    with_journal(tmp_path, body)


def test_new_rows_sort_after_pending_rows_even_after_later_rows_were_acked(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        c = uuid4()
        i0, i1, i2 = uuid4(), uuid4(), uuid4()
        await journal.append(c, i0, "0")
        await journal.append(c, i1, "1")
        assert await journal.ack(c, i1)
        await journal.append(c, i2, "2")
        assert [r.envelope_id for r in await journal.pending(c)] == [i0, i2]

    with_journal(tmp_path, body)


def test_ack_removes_only_that_clients_row(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        a, b, env = uuid4(), uuid4(), uuid4()
        await journal.append(a, env, "x")
        assert not await journal.ack(b, env)  # another client cannot ack it
        assert len(await journal.pending(a)) == 1
        assert await journal.ack(a, env)
        assert not await journal.ack(a, env)  # already gone
        assert await journal.pending(a) == []
        assert not await journal.ack(a, uuid4())  # unknown id

    with_journal(tmp_path, body)


def test_pending_rows_survive_reopening_the_database(tmp_path: Path) -> None:
    client, env = uuid4(), uuid4()

    async def first(journal: Journal) -> None:
        await journal.append(client, env, "kept")

    async def second(journal: Journal) -> None:
        assert [(r.envelope_id, r.envelope_json) for r in await journal.pending(client)] == [(env, "kept")]

    with_journal(tmp_path, first)
    with_journal(tmp_path, second)


def test_mark_processed_reports_new_vs_known_ids(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        env, client = uuid4(), uuid4()
        assert not await journal.seen(env)
        assert await journal.mark_processed(env, client)
        assert await journal.seen(env)
        assert not await journal.mark_processed(env, uuid4())
        assert not await journal.seen(uuid4())

    with_journal(tmp_path, body)


def test_processed_ids_are_purged_after_seven_days_exactly(tmp_path: Path) -> None:
    assert PROCESSED_RETENTION_MS == 7 * 24 * 3600 * 1000
    now = [1_000_000_000_000]

    async def body(journal: Journal) -> None:
        old, boundary, fresh = uuid4(), uuid4(), uuid4()
        client = uuid4()
        now[0] = 1_000_000_000_000
        await journal.mark_processed(old, client)
        now[0] += 1
        await journal.mark_processed(boundary, client)
        now[0] += PROCESSED_RETENTION_MS - 1  # old is exactly 7 days + 0 ms; boundary is 7 days - 1
        await journal.mark_processed(fresh, client)
        now[0] = 1_000_000_000_000 + PROCESSED_RETENTION_MS
        assert await journal.purge_processed() == 0  # nothing is older than 7 days yet
        now[0] += 1
        assert await journal.purge_processed() == 1
        assert not await journal.seen(old)
        assert await journal.seen(boundary)
        assert await journal.seen(fresh)
        assert await journal.purge_processed() == 0

    with_journal(tmp_path, body, clock=lambda: now[0])


def test_purge_never_touches_the_wire_journal(tmp_path: Path) -> None:
    now = [0]

    async def body(journal: Journal) -> None:
        client = uuid4()
        await journal.append(client, uuid4(), "keep")
        now[0] = 100 * PROCESSED_RETENTION_MS
        await journal.purge_processed()
        assert len(await journal.pending(client)) == 1

    with_journal(tmp_path, body, clock=lambda: now[0])


def test_journal_created_at_uses_the_clock(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        await journal.append(uuid4(), uuid4(), "x")

    with_journal(tmp_path, body, clock=lambda: 4242)
    con = sqlite3.connect(tmp_path / "l3.db")
    try:
        assert con.execute("SELECT created_at FROM wire_journal").fetchone() == (4242,)
    finally:
        con.close()


def test_journal_from_store_shares_the_store_and_does_not_close_it(tmp_path: Path) -> None:
    async def go() -> None:
        store = await L3Store.open(tmp_path / "l3.db")
        try:
            journal = Journal.from_store(store)
            client, env = uuid4(), uuid4()
            await journal.append(client, env, "shared")
            await journal.close()
            rows = await store.fetchall("SELECT envelope_id FROM wire_journal")
            assert rows == [(str(env),)]
            # The store still works because the journal did not close it.
            await store.execute("DELETE FROM wire_journal")
        finally:
            await store.close()

    run(go())


def test_concurrent_appends_get_distinct_seq(tmp_path: Path) -> None:
    async def body(journal: Journal) -> None:
        client = uuid4()
        seqs = await asyncio.gather(*(journal.append(client, uuid4(), str(i)) for i in range(10)))
        assert sorted(seqs) == list(range(1, 11))

    with_journal(tmp_path, body)


# --- bridge ----------------------------------------------------------------------------------


def with_bridge(
    tmp_path: Path, body: Callable[[CapmeBridge, Journal], Awaitable[T]], **kw: Any
) -> T:
    async def go() -> T:
        journal = Journal(tmp_path / "l3.db", **kw)
        try:
            return await body(CapmeBridge(journal=journal), journal)
        finally:
            await journal.close()

    return run(go())


def types(ws: FakeWs) -> list[str]:
    return [f["type"] for f in ws.frames()]


def test_client_connection_coerces_strings_and_validates() -> None:
    conn = conn_for(FakeWs())
    assert conn.cognitive_mode.value == "MODE_3_DEEP_AUDIT"
    assert conn.device_class.value == "DESKTOP_LANDSCAPE"
    assert conn.activity_state.value == "UNKNOWN"
    with pytest.raises(ValidationError):
        ClientConnection(
            client_id=uuid4(),
            client_type="toaster",  # type: ignore[arg-type]
            session_id=uuid4(),
            cognitive_mode="MODE_3_DEEP_AUDIT",  # type: ignore[arg-type]
            device_class="DESKTOP_LANDSCAPE",  # type: ignore[arg-type]
            manual_override=False,
            activity_state="UNKNOWN",  # type: ignore[arg-type]
            ws=FakeWs(),
        )
    with pytest.raises(ValidationError):
        ClientConnection(
            client_id=uuid4(),
            client_type="desktop",
            session_id=uuid4(),
            cognitive_mode="MODE_3_DEEP_AUDIT",  # type: ignore[arg-type]
            device_class="DESKTOP_LANDSCAPE",  # type: ignore[arg-type]
            manual_override=False,
            activity_state="UNKNOWN",  # type: ignore[arg-type]
            ws=object(),  # type: ignore[arg-type]
        )


def test_send_journals_before_writing_and_returns_the_envelope_id(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        seen_in_journal: list[int] = []
        original = ws.send_text

        async def spy(data: str) -> None:
            seen_in_journal.append(len(await journal.pending(conn.client_id)))
            await original(data)

        ws.send_text = spy  # type: ignore[method-assign]
        env_id = await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text=""))
        assert seen_in_journal == [1]
        frame = ws.frames()[0]
        assert frame["id"] == str(env_id)
        assert frame["v"] == PROTOCOL_VERSION
        assert frame["type"] == "notice"
        assert isinstance(frame["ts"], int) and frame["ts"] > 1_600_000_000_000
        assert frame["payload"] == {"code": "CLARIFICATION", "text": ""}
        assert UUID(frame["id"]).version == 4
        pending = await journal.pending(conn.client_id)
        assert [r.envelope_id for r in pending] == [env_id]
        assert pending[0].envelope_json == ws.sent[0]

    with_bridge(tmp_path, body)


def test_send_serialises_nested_models_as_json(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        request = HitlRequest.model_validate(valid_payloads()["hitl.request"])
        await bridge.send(conn, "hitl.request", request)
        payload = ws.frames()[0]["payload"]
        assert payload["risk_tier"] == "HIGH_CRITICAL"
        assert payload["allowed_surfaces"] == ["TAP", "DESKTOP_DIFF"]
        csp = CspReady.model_validate(valid_payloads()["csp.ready"])
        await bridge.send(conn, "csp.ready", csp)
        assert isinstance(parse_payload(parsed("csp.ready", ws.frames()[1]["payload"])), CspReady)

    with_bridge(tmp_path, body)


def test_send_never_journals_an_ack(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        conn = conn_for(FakeWs())
        with pytest.raises(ValueError):
            await bridge.send(conn, "ack", Ack(id=uuid4()))
        assert await journal.pending(conn.client_id) == []

    with_bridge(tmp_path, body)


def test_send_to_a_dead_socket_keeps_the_journal_row_for_replay(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        dead = FakeWs(fail=True)
        conn = conn_for(dead)
        env_id = await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text="1"))
        assert [r.envelope_id for r in await journal.pending(conn.client_id)] == [env_id]
        live = FakeWs()
        await bridge.on_connect(live, conn.client_id, "desktop")
        assert [f["id"] for f in live.frames()] == [str(env_id)]

    with_bridge(tmp_path, body)


def test_ack_to_a_dead_socket_does_not_raise_and_dedupe_still_records(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        conn = conn_for(FakeWs(fail=True))
        raw = wire("control", {"action": "stop"})
        await bridge.on_text_frame(conn, raw)
        env_id = UUID(json.loads(raw)["id"])
        assert await journal.seen(env_id)

    with_bridge(tmp_path, body)


def test_on_ack_removes_the_row_and_ignores_unknown_ids(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        conn = conn_for(FakeWs())
        env_id = await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text=""))
        await bridge.on_ack(conn, uuid4())
        assert len(await journal.pending(conn.client_id)) == 1
        await bridge.on_ack(conn, env_id)
        assert await journal.pending(conn.client_id) == []

    with_bridge(tmp_path, body)


def test_inbound_ack_frame_removes_the_row_and_sends_nothing(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        env_id = await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text=""))
        ws.sent.clear()
        await bridge.on_text_frame(conn, wire("ack", {"id": str(env_id)}))
        assert ws.sent == []
        assert await journal.pending(conn.client_id) == []

    with_bridge(tmp_path, body)


def test_ack_frame_from_another_client_does_not_remove_the_row(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        owner = conn_for(FakeWs())
        other = conn_for(FakeWs())
        env_id = await bridge.send(owner, "notice", Notice(code="CLARIFICATION", text=""))
        await bridge.on_text_frame(other, wire("ack", {"id": str(env_id)}))
        assert len(await journal.pending(owner.client_id)) == 1

    with_bridge(tmp_path, body)


def test_ack_frame_with_invalid_payload_gets_notice_and_no_ack(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        await bridge.on_text_frame(conn, wire("ack", {"id": "nope"}))
        assert types(ws) == ["notice"]
        assert ws.frames()[0]["payload"]["code"] == "INVALID_PAYLOAD"

    with_bridge(tmp_path, body)


def test_acks_are_not_journaled_and_carry_the_acked_id(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        raw = wire("control", {"action": "pause"})
        await bridge.on_text_frame(conn, raw)
        assert types(ws) == ["ack"]
        frame = ws.frames()[0]
        assert frame["payload"] == {"id": json.loads(raw)["id"]}
        assert frame["v"] == PROTOCOL_VERSION
        assert UUID(frame["id"]).version == 4
        assert await journal.pending(conn.client_id) == []

    with_bridge(tmp_path, body)


def test_every_inbound_event_kind_is_dispatched_to_its_registered_handler(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        got: list[Any] = []

        async def handler(conn: ClientConnection, payload: Any) -> None:
            got.append((conn, payload))

        inbound = [t for t in EXPECTED_MODEL if t in INBOUND_TYPES and t != "ack"]
        for t in inbound:
            bridge.register(EXPECTED_MODEL[t], handler)
        ws = FakeWs()
        conn = conn_for(ws)
        for t in inbound:
            await bridge.on_text_frame(conn, wire(t, valid_payloads()[t]))
        assert [type(p) for _, p in got] == [EXPECTED_MODEL[t] for t in inbound]
        assert all(c is conn for c, _ in got)
        assert types(ws) == ["ack"] * len(inbound)

    with_bridge(tmp_path, body)


def test_dispatch_without_a_handler_is_a_no_op(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        await bridge.on_text_frame(conn_for(ws), wire("control", {"action": "resume"}))
        assert types(ws) == ["ack"]

    with_bridge(tmp_path, body)


def test_duplicate_is_acked_but_handler_runs_once(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        calls: list[Any] = []

        async def handler(conn: ClientConnection, payload: Any) -> None:
            calls.append(payload)

        bridge.register(TextInput, handler)
        ws = FakeWs()
        conn = conn_for(ws)
        raw = wire("text.input", {"text": "once"})
        for _ in range(3):
            await bridge.on_text_frame(conn, raw)
        assert len(calls) == 1
        assert types(ws) == ["ack"] * 3

    with_bridge(tmp_path, body)


def test_dedupe_survives_a_restart(tmp_path: Path) -> None:
    raw = wire("control", {"action": "stop"})
    calls: list[Any] = []

    async def handler(conn: ClientConnection, payload: Any) -> None:
        calls.append(payload)

    async def one_run(bridge: CapmeBridge, journal: Journal) -> None:
        bridge.register(Control, handler)
        await bridge.on_text_frame(conn_for(FakeWs()), raw)

    with_bridge(tmp_path, one_run)
    with_bridge(tmp_path, one_run)
    assert len(calls) == 1


def test_backend_only_event_types_sent_by_a_client_are_acked_and_ignored(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        calls: list[Any] = []

        async def handler(conn: ClientConnection, payload: Any) -> None:
            calls.append(payload)

        bridge.register(Notice, handler)
        bridge.register(CspReady, handler)
        ws = FakeWs()
        await bridge.on_text_frame(conn_for(ws), wire("notice", {"code": "X", "text": ""}))
        await bridge.on_text_frame(conn_for(ws), wire("csp.ready", {"bogus": 1}))
        assert calls == []
        assert types(ws) == ["ack", "ack"]

    with_bridge(tmp_path, body)


def test_invalid_payload_is_marked_processed_so_a_replay_is_not_reported_again(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        raw = wire("hitl.answer", {"proposal_id": "nope"})
        await bridge.on_text_frame(conn, raw)
        await bridge.on_text_frame(conn, raw)
        assert types(ws) == ["ack", "notice", "ack"]
        assert await journal.seen(UUID(json.loads(raw)["id"]))

    with_bridge(tmp_path, body)


def test_notice_for_invalid_envelope_is_journaled_and_has_empty_text(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        conn = conn_for(ws)
        await bridge.on_text_frame(conn, "garbage")
        assert ws.frames()[0]["payload"] == {"code": "INVALID_ENVELOPE", "text": ""}
        assert len(await journal.pending(conn.client_id)) == 1

    with_bridge(tmp_path, body)


def test_invalid_envelope_id_is_not_acked_and_not_recorded(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws = FakeWs()
        await bridge.on_text_frame(conn_for(ws), wire("control", {"action": "stop"}, id_="1234"))
        assert types(ws) == ["notice"]
        assert ws.frames()[0]["payload"]["code"] == "INVALID_ENVELOPE"

    with_bridge(tmp_path, body)


def test_version_mismatch_for_unknown_and_known_types_never_validates_payload(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        for older in (0, PROTOCOL_VERSION + 1, -1):
            ws = FakeWs()
            await bridge.on_text_frame(conn_for(ws), wire("text.input", {"bad": 1}, v=older))
            assert types(ws) == ["ack", "notice"]
            assert ws.frames()[1]["payload"]["code"] == "PROTOCOL_VERSION_MISMATCH"

    with_bridge(tmp_path, body)


def test_ack_envelope_with_a_mismatched_version_still_clears_the_journal(tmp_path: Path) -> None:
    # Design step 2 handles ``ack`` before the version check.
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        conn = conn_for(FakeWs())
        env_id = await bridge.send(conn, "notice", Notice(code="CLARIFICATION", text=""))
        await bridge.on_text_frame(conn, wire("ack", {"id": str(env_id)}, v=99))
        assert await journal.pending(conn.client_id) == []

    with_bridge(tmp_path, body)


def test_on_connect_replays_in_order_and_registers_defaults(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        client = uuid4()
        first = conn_for(FakeWs(), client)
        ids = [await bridge.send(first, "notice", Notice(code="CLARIFICATION", text=str(i))) for i in range(3)]
        ws = FakeWs()
        await bridge.on_connect(ws, client, "android")
        assert [f["id"] for f in ws.frames()] == [str(i) for i in ids]
        assert ws.sent == [r.envelope_json for r in await journal.pending(client)]
        registered = bridge._connections[client]
        assert registered.client_type == "android"
        assert registered.device_class.value == "MOBILE_PORTRAIT_TOUCH"
        assert registered.cognitive_mode.value == "MODE_2_GLANCEABLE"
        assert registered.manual_override is False
        assert registered.activity_state.value == "UNKNOWN"
        assert registered.ws is ws

        desktop = uuid4()
        await bridge.on_connect(FakeWs(), desktop, "desktop")
        assert bridge._connections[desktop].cognitive_mode.value == "MODE_3_DEEP_AUDIT"
        assert bridge._connections[desktop].device_class.value == "DESKTOP_LANDSCAPE"

    with_bridge(tmp_path, body)


def test_on_connect_rejects_unknown_client_type(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        with pytest.raises(ValidationError):
            await bridge.on_connect(FakeWs(), uuid4(), "toaster")

    with_bridge(tmp_path, body)


def test_on_connect_does_not_replay_other_clients_rows(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        other = conn_for(FakeWs())
        await bridge.send(other, "notice", Notice(code="CLARIFICATION", text=""))
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        assert ws.sent == []

    with_bridge(tmp_path, body)


def test_on_connect_purges_expired_processed_ids(tmp_path: Path) -> None:
    now = [0]

    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        old = uuid4()
        await journal.mark_processed(old, uuid4())
        now[0] = PROCESSED_RETENTION_MS + 1
        await bridge.on_connect(FakeWs(), uuid4(), "desktop")
        assert not await journal.seen(old)

    with_bridge(tmp_path, body, clock=lambda: now[0])


def test_send_during_replay_waits_until_replay_finishes(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        client = uuid4()
        old = await bridge.send(conn_for(FakeWs(), client), "notice", Notice(code="CLARIFICATION", text="old"))
        ws = FakeWs()
        gate = asyncio.Event()
        original = ws.send_text

        async def slow(data: str) -> None:
            await gate.wait()
            await original(data)

        ws.send_text = slow  # type: ignore[method-assign]
        connect = asyncio.create_task(bridge.on_connect(ws, client, "desktop"))
        await asyncio.sleep(0.05)
        conn = bridge._connections[client]
        new_task = asyncio.create_task(bridge.send(conn, "notice", Notice(code="CLARIFICATION", text="new")))
        await asyncio.sleep(0.05)
        assert not new_task.done()
        gate.set()
        await connect
        new = await new_task
        assert [f["id"] for f in ws.frames()] == [str(old), str(new)]

    with_bridge(tmp_path, body)


def test_broadcast_reaches_only_the_session(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        ws_a, ws_b = FakeWs(), FakeWs()
        a, b = uuid4(), uuid4()
        await bridge.on_connect(ws_a, a, "desktop")
        await bridge.on_connect(ws_b, b, "android")
        session = bridge._connections[a].session_id
        await bridge.broadcast(session, "notice", Notice(code="SET_MODE", text="MODE_1_KINETIC"))
        assert types(ws_a) == ["notice"]
        assert ws_b.sent == []
        assert len(await journal.pending(a)) == 1
        assert await journal.pending(b) == []

    with_bridge(tmp_path, body)


def test_bridge_makes_no_writes_outside_its_database(tmp_path: Path) -> None:
    async def body(bridge: CapmeBridge, journal: Journal) -> None:
        await bridge.send(conn_for(FakeWs()), "notice", Notice(code="CLARIFICATION", text=""))

    with_bridge(tmp_path, body)
    assert {p.name for p in tmp_path.iterdir()} <= {"l3.db", "l3.db-wal", "l3.db-shm"}
    assert not (Path.cwd() / "data").exists()
