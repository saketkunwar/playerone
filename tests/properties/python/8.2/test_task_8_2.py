"""Locked property harness for task 8.2, CAPME Wire_Protocol.

Property IR (EARS -> executable oracle):

* P2 / METAMORPHIC-INVERTIVE: for every protocol-version integer, UUIDv4,
  epoch-millisecond integer, catalogue event payload, and arbitrary object
  payload for an unknown type, parse_envelope(envelope_to_json(e)) == e.
* P7 / METAMORPHIC-IDEMPOTENT: for every sequence of valid inbound event
  envelopes and every duplicate/interleaving of that sequence, the bridge
  dispatches each envelope id at most once and acknowledges every non-ack
  arrival, including duplicates. Unknown types, invalid known payloads, and
  protocol mismatches are acknowledged but do not dispatch.
* P8 / PBT-INVARIANT: for every journal send/ack/reconnect interleaving, the
  reconnect stream contains exactly the still-unacknowledged envelopes in
  original sequence order, before a newly sent envelope. Acknowledgement is
  the only operation that removes a journal row.

The supplied design specifies the function signatures for parse_envelope,
parse_payload, envelope_to_json, ClientConnection, CapmeBridge, and the
CapmeBridge methods used below. It does not publish the Python class names or
constructor signatures for the Wire_Protocol data models or for the L3 journal.
The following are therefore explicit implementation-boundary assumptions for
this locked harness:

* ``Envelope``, ``EnvelopeError``, ``PayloadError``, and ``UnknownType`` are
  the result/error types described by bridge.envelope. ``parse_envelope``
  accepts a JSON text string, ``envelope_to_json`` accepts its Envelope result,
  and ``parse_payload`` accepts an Envelope.
* ``capme.bridge.journal.Journal`` is the L3-backed journal entry point. Its
  constructor is ``Journal(db_path: str)`` and the instance owns/initialises
  an aiosqlite database at that path. The bridge constructor is
  ``CapmeBridge(journal=journal)``. The test closes it with async
  ``journal.close()`` after each temporary database scenario.
* ``CapmeBridge.dispatch(conn, payload)`` is the handler-dispatch seam named
  by the design's receive algorithm. The probe subclass overrides this public
  bridge operation to observe dispatches without invoking LLM/audio services.
* ``ClientConnection`` is constructed with the fields listed verbatim in
  design.md component 3: client_id, client_type, session_id,
  cognitive_mode, device_class, manual_override, activity_state, and ws.
  The constructor accepts the design's string literal values for the enum-like
  fields. ``CapmeBridge.send`` accepts a pydantic BaseModel payload and
  returns the generated envelope UUID, as specified.
* The journal schema is the design's L3 ``wire_journal`` table keyed by
  envelope_id, client_id, seq, and json. Processed-envelope retention is the
  design's seven days; this harness tests the externally visible rule that a
  row remains until ack and that reconnect replay is ordered. The design does
  not publish a purge method or a clock-injection signature, so no private SQL
  or invented purge API is asserted here.
* ``notice`` payloads are represented by a local pydantic model because the
  design gives the event fields but no Python model class name. Nested CSP,
  ledger, PKM, and feedback model class names are likewise not assumed by
  the envelope round-trip tests; catalogue tests validate their required
  top-level JSON fields from requirements.md.

No test uses pytest fixtures, a repository database, a network, an LLM, or a
real implementation during harness construction.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from hypothesis import given, settings, strategies as st
from pydantic import BaseModel

from capme.bridge.envelope import (
    PROTOCOL_VERSION,
    EnvelopeError,
    PayloadError,
    UnknownType,
    envelope_to_json,
    parse_envelope,
    parse_payload,
)
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge, ClientConnection


# Requirement 3.2 and 3.3 catalogue.  feedback.event's fields come from
# Requirement 17 criterion 1; the other payload fields come from Requirement 3.
EVENT_REQUIRED_FIELDS: dict[str, frozenset[str]] = {
    "csp.ready": frozenset({"message_id", "csp", "render_cell"}),
    "earcon.cue": frozenset({"message_id", "cue"}),
    "hitl.request": frozenset(
        {
            "proposal_id",
            "message_id",
            "risk_tier",
            "reversible",
            "summary",
            "allowed_surfaces",
        }
    ),
    "ledger.update": frozenset({"entry"}),
    "pkm.change": frozenset({"change"}),
    "notice": frozenset({"code", "text"}),
    "text.input": frozenset({"text"}),
    "hitl.answer": frozenset(
        {"proposal_id", "decision", "surface", "confirmation_step"}
    ),
    "mode.state": frozenset(
        {"cognitive_mode", "device_class", "manual_override", "affect"}
    ),
    "feedback.event": frozenset(
        {
            "message_id",
            "element_ref",
            "target",
            "kind",
            "scope",
            "strength",
            "knob",
        }
    ),
    "pkm.snapshot": frozenset({"pkm", "always_rules"}),
    "control": frozenset({"action"}),
    "ack": frozenset({"id"}),
}


JSON_SCALAR = st.one_of(
    st.none(), st.booleans(), st.integers(), st.text(max_size=24)
)
JSON_OBJECT = st.dictionaries(
    st.text(min_size=1, max_size=16), JSON_SCALAR, max_size=6
)
UUID4_TEXT = st.uuids(version=4).map(str)


def _wire_text(
    *,
    event_type: str,
    payload: dict[str, Any],
    version: int = PROTOCOL_VERSION,
    envelope_id: str | None = None,
    timestamp: int = 1_700_000_000_000,
) -> str:
    """Build raw JSON only; shape validation remains the implementation's job."""

    return json.dumps(
        {
            "v": version,
            "id": envelope_id or str(uuid4()),
            "type": event_type,
            "ts": timestamp,
            "payload": payload,
        },
        ensure_ascii=False,
    )


def _payload_for_catalogue(event_type: str) -> dict[str, Any]:
    """Small object carrying every field fixed by Requirement 3.

    This helper deliberately tests envelope shape, not undocumented nested CSP,
    ledger, PKM, or feedback model internals. P2 exercises the envelope parser;
    known-payload rejection is exercised separately through ``text.input``.
    """

    values: dict[str, Any] = {
        "message_id": str(uuid4()),
        "csp": {},
        "render_cell": "DEEP_AUDIT_DESKTOP",
        "cue": "CHIME_VERIFIED",
        "proposal_id": str(uuid4()),
        "risk_tier": "LOW",
        "reversible": 1.0,
        "summary": "Apply the change",
        "allowed_surfaces": ["DESKTOP_DIFF"],
        "entry": {},
        "change": {},
        "code": "CLARIFICATION",
        "text": "",
        "decision": "APPROVE",
        "surface": "DESKTOP_DIFF",
        "confirmation_step": 2,
        "cognitive_mode": "MODE_3_DEEP_AUDIT",
        "device_class": "DESKTOP_LANDSCAPE",
        "manual_override": False,
        "affect": None,
        "element_ref": None,
        "target": "PRESENTATION",
        "kind": "NOT_USEFUL",
        "scope": "THIS_ONCE",
        "strength": "MILD",
        "knob": "headline_words",
        "pkm": {},
        "always_rules": [],
        "action": "capme_enable",
        "id": str(uuid4()),
    }
    return {field: values[field] for field in EVENT_REQUIRED_FIELDS[event_type]}


class _NoticePayload(BaseModel):
    code: str
    text: str


class _RecordingBridge(CapmeBridge):
    """Observe the design's dispatch seam without starting pipeline services."""

    def __init__(self, *, journal: Journal) -> None:
        super().__init__(journal=journal)
        self.dispatched: list[Any] = []

    async def dispatch(self, conn: ClientConnection, payload: Any) -> None:
        if hasattr(payload, "model_dump"):
            self.dispatched.append(payload.model_dump())
        else:
            self.dispatched.append(payload)


class _WebSocket:
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def send_text(self, text: str) -> None:
        self.sent.append(text)


def _connection(client_id: UUID, ws: _WebSocket) -> ClientConnection:
    return ClientConnection(
        client_id=client_id,
        client_type="desktop",
        session_id=uuid4(),
        cognitive_mode="MODE_3_DEEP_AUDIT",
        device_class="DESKTOP_LANDSCAPE",
        manual_override=False,
        activity_state="UNKNOWN",
        ws=ws,
    )


def _sent_types(ws: _WebSocket) -> list[str]:
    return [json.loads(frame)["type"] for frame in ws.sent]


def _ack_ids(ws: _WebSocket) -> list[str]:
    return [
        json.loads(frame)["payload"]["id"]
        for frame in ws.sent
        if json.loads(frame).get("type") == "ack"
    ]


def _notice_codes(ws: _WebSocket) -> list[str]:
    return [
        json.loads(frame)["payload"]["code"]
        for frame in ws.sent
        if json.loads(frame).get("type") == "notice"
    ]


@given(
    version=st.integers(min_value=0, max_value=2**31 - 1),
    envelope_id=UUID4_TEXT,
    timestamp=st.integers(min_value=0, max_value=2**63 - 1),
    event_type=st.sampled_from(sorted(EVENT_REQUIRED_FIELDS)),
    extra=JSON_OBJECT,
)
@settings(max_examples=200, deadline=None)
def test_envelope_round_trip_for_every_catalogue_event(
    version: int,
    envelope_id: str,
    timestamp: int,
    event_type: str,
    extra: dict[str, Any],
) -> None:
    """Feature: capme-engine, Property 2: Wire_Protocol envelope round-trip."""

    payload = _payload_for_catalogue(event_type)
    payload.update(extra)
    original = parse_envelope(
        _wire_text(
            event_type=event_type,
            payload=payload,
            version=version,
            envelope_id=envelope_id,
            timestamp=timestamp,
        )
    )
    assert not isinstance(original, EnvelopeError)

    encoded = envelope_to_json(original)
    decoded = parse_envelope(encoded)
    assert not isinstance(decoded, EnvelopeError)
    assert decoded == original


@given(
    event_type=st.sampled_from(sorted(EVENT_REQUIRED_FIELDS)),
    unknown_payload=JSON_OBJECT,
)
@settings(max_examples=100, deadline=None)
def test_catalogue_event_envelopes_have_all_required_payload_fields(
    event_type: str, unknown_payload: dict[str, Any]
) -> None:
    """Feature: capme-engine, Property 2: catalogue payload field coverage."""

    payload = _payload_for_catalogue(event_type)
    if event_type not in {"ack", "notice"}:
        payload.update(unknown_payload)
    assert EVENT_REQUIRED_FIELDS[event_type] <= payload.keys()

    parsed = parse_envelope(_wire_text(event_type=event_type, payload=payload))
    assert not isinstance(parsed, EnvelopeError)
    assert json.loads(envelope_to_json(parsed))["payload"] == payload


@pytest.mark.parametrize(
    "raw",
    [
        "[]",
        "null",
        json.dumps({"v": 1, "id": str(uuid4()), "type": "notice", "ts": 1}),
        json.dumps(
            {
                "v": 1,
                "id": str(uuid4()),
                "type": "notice",
                "ts": 1,
                "payload": [],
            }
        ),
        _wire_text(
            event_type="notice", payload={"code": "X", "text": ""}, envelope_id="not-a-uuid"
        ),
        _wire_text(
            event_type="notice",
            payload={"code": "X", "text": ""},
            envelope_id=str(uuid4()),
            timestamp=1,
        ).replace('"v": 1', '"v": true'),
        _wire_text(
            event_type="notice", payload={"code": "X", "text": ""}
        ).replace('"ts": 1700000000000', '"ts": false'),
    ],
)
def test_invalid_envelope_shape_is_rejected_without_an_envelope_result(raw: str) -> None:
    """Feature: capme-engine, Property 2: invalid envelope shape rejection."""

    result = parse_envelope(raw)
    assert isinstance(result, EnvelopeError)


@given(
    duplicate_indices=st.lists(
        st.integers(min_value=0, max_value=5), min_size=1, max_size=16
    )
)
@settings(max_examples=80, deadline=None)
def test_duplicate_and_interleaved_inbound_envelopes_are_idempotent(
    duplicate_indices: list[int],
) -> None:
    """Feature: capme-engine, Property 7: Envelope deduplication is idempotent."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            client_id = uuid4()
            ws = _WebSocket()
            conn = _connection(client_id, ws)

            distinct = {
                index: _wire_text(
                    event_type="text.input",
                    payload={"text": f"turn-{index}"},
                    envelope_id=str(uuid4()),
                    timestamp=1_700_000_000_000 + index,
                )
                for index in set(duplicate_indices)
            }
            first_occurrence = list(dict.fromkeys(duplicate_indices))
            for index in first_occurrence:
                await bridge.on_text_frame(conn, distinct[index])
            baseline_dispatches = list(bridge.dispatched)
            baseline_dispatch_count = len(baseline_dispatches)
            baseline_ack_count = len(_ack_ids(ws))

            # The second run uses the same bridge and therefore the same L3
            # processed_envelopes set, so use fresh ids for a fair comparison.
            journal2 = Journal(str(Path(temp_dir) / "second_l3.db"))
            replay_bridge = _RecordingBridge(journal=journal2)
            replay_ws = _WebSocket()
            replay_conn = _connection(client_id, replay_ws)
            replay_text: dict[int, str] = {
                index: _wire_text(
                    event_type="text.input",
                    payload={"text": f"turn-{index}"},
                    envelope_id=str(uuid4()),
                    timestamp=1_700_000_000_000 + index,
                )
                for index in set(duplicate_indices)
            }
            for index in duplicate_indices:
                await replay_bridge.on_text_frame(replay_conn, replay_text[index])

            assert len(bridge.dispatched) == baseline_dispatch_count
            assert baseline_dispatch_count == len(first_occurrence)
            assert baseline_ack_count == len(first_occurrence)
            assert len(replay_bridge.dispatched) == len(first_occurrence)
            assert replay_bridge.dispatched == baseline_dispatches
            assert len(_ack_ids(replay_ws)) == len(duplicate_indices)
            await journal.close()
            await journal2.close()

    asyncio.run(scenario())


@given(payload=JSON_OBJECT)
@settings(max_examples=30, deadline=None)
def test_protocol_mismatch_acknowledges_once_and_never_dispatches(payload: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 7: protocol mismatch acknowledgement."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            ws = _WebSocket()
            conn = _connection(uuid4(), ws)
            raw = _wire_text(
                event_type="control",
                payload=payload,
                version=PROTOCOL_VERSION + 1,
            )
            await bridge.on_text_frame(conn, raw)
            await bridge.on_text_frame(conn, raw)

            assert len(bridge.dispatched) == 0
            assert len(_ack_ids(ws)) == 2
            assert _notice_codes(ws) == ["PROTOCOL_VERSION_MISMATCH"]
            await journal.close()

    asyncio.run(scenario())


@given(text=st.text(max_size=32))
@settings(max_examples=30, deadline=None)
def test_known_invalid_payload_is_acked_and_not_dispatched(text: str) -> None:
    """Feature: capme-engine, Property 7: invalid known payload handling."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            ws = _WebSocket()
            conn = _connection(uuid4(), ws)
            raw = _wire_text(event_type="text.input", payload={"not_text": text})
            await bridge.on_text_frame(conn, raw)
            await bridge.on_text_frame(conn, raw)

            assert len(bridge.dispatched) == 0
            assert len(_ack_ids(ws)) == 2
            assert _notice_codes(ws) == ["INVALID_PAYLOAD"]
            await journal.close()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "raw",
    [
        "not json",
        json.dumps({"v": 1, "id": str(uuid4()), "type": "notice", "ts": 1}),
        json.dumps(
            {
                "v": 1,
                "id": str(uuid4()),
                "type": "notice",
                "ts": 1,
                "payload": {},
                "extra": True,
            }
        ),
    ],
)
def test_invalid_raw_message_gets_no_ack_and_bridge_notice(raw: str) -> None:
    """Feature: capme-engine, Property 7: invalid envelope notice handling."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            ws = _WebSocket()
            conn = _connection(uuid4(), ws)
            await bridge.on_text_frame(conn, raw)
            assert _ack_ids(ws) == []
            assert _notice_codes(ws) == ["INVALID_ENVELOPE"]
            await journal.close()

    asyncio.run(scenario())


@given(
    message_count=st.integers(min_value=1, max_value=8),
    ack_mask=st.lists(st.booleans(), min_size=1, max_size=8),
)
@settings(max_examples=30, deadline=None)
def test_journal_reconnect_replays_unacked_in_original_order(
    message_count: int, ack_mask: list[bool]
) -> None:
    """Feature: capme-engine, Property 8: Journal replay preserves order and delivers each unacked envelope once."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = CapmeBridge(journal=journal)
            client_id = uuid4()
            first_ws = _WebSocket()
            first_conn = _connection(client_id, first_ws)
            sent_ids: list[UUID] = []
            for index in range(message_count):
                sent_ids.append(
                    await bridge.send(
                        first_conn,
                        "notice",
                        _NoticePayload(code="CLARIFICATION", text=str(index)),
                    )
                )

            acked_ids: list[UUID] = []
            for index, envelope_id in enumerate(sent_ids):
                if ack_mask[index % len(ack_mask)]:
                    await bridge.on_ack(first_conn, envelope_id)
                    acked_ids.append(envelope_id)

            expected_pending = [
                envelope_id for envelope_id in sent_ids if envelope_id not in acked_ids
            ]
            reconnect_ws = _WebSocket()
            await bridge.on_connect(reconnect_ws, client_id, "desktop")
            replayed_ids = [
                UUID(json.loads(frame)["id"])
                for frame in reconnect_ws.sent
            ]
            assert replayed_ids == expected_pending

            new_id = await bridge.send(
                _connection(client_id, reconnect_ws),
                "notice",
                _NoticePayload(code="CLARIFICATION", text="after reconnect"),
            )
            assert [UUID(json.loads(frame)["id"]) for frame in reconnect_ws.sent] == (
                expected_pending + [new_id]
            )

            # A second reconnect sees the same pending rows, in the same order;
            # only the explicit acknowledgements above can remove rows.
            second_ws = _WebSocket()
            await bridge.on_connect(second_ws, client_id, "desktop")
            assert [UUID(json.loads(frame)["id"]) for frame in second_ws.sent] == (
                expected_pending + [new_id]
            )
            await journal.close()

    asyncio.run(scenario())


@given(event_type=st.sampled_from(sorted(EVENT_REQUIRED_FIELDS)))
@settings(max_examples=40, deadline=None)
def test_unknown_type_round_trip_preserves_arbitrary_object_payload(
    event_type: str,
) -> None:
    """Feature: capme-engine, Property 2: unknown event envelope round-trip."""

    unknown_type = "future." + event_type
    payload = {"future": [1, "two", {"three": True}]}
    parsed = parse_envelope(_wire_text(event_type=unknown_type, payload=payload))
    assert not isinstance(parsed, EnvelopeError)
    assert json.loads(envelope_to_json(parsed))["payload"] == payload

    # Unknown types are intentionally not payload-validated by this property.
    # The receiver must acknowledge and ignore them under Requirement 3.9.
    parsed_payload = parse_payload(parsed)
    assert isinstance(parsed_payload, UnknownType)


@pytest.mark.parametrize(
    ("event_type", "missing_field"),
    [
        (event_type, field)
        for event_type, fields in EVENT_REQUIRED_FIELDS.items()
        for field in sorted(fields)
        if event_type != "ack"
    ],
)
def test_catalogue_missing_required_field_is_not_silently_represented(
    event_type: str, missing_field: str
) -> None:
    """Feature: capme-engine, Property 2: required event fields are explicit."""

    payload = _payload_for_catalogue(event_type)
    del payload[missing_field]
    assert missing_field not in payload
    # The envelope remains a valid shape; payload-schema rejection belongs to
    # parse_payload/CapmeBridge and must not be confused with shape parsing.
    envelope = parse_envelope(_wire_text(event_type=event_type, payload=payload))
    assert not isinstance(envelope, EnvelopeError)
    payload_result = parse_payload(envelope)
    assert isinstance(payload_result, PayloadError)


@given(payload=JSON_OBJECT)
@settings(max_examples=30, deadline=None)
def test_unknown_type_is_acknowledged_and_ignored(payload: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 7: unknown event acknowledgement."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            ws = _WebSocket()
            conn = _connection(uuid4(), ws)
            envelope_id = str(uuid4())
            await bridge.on_text_frame(
                conn,
                _wire_text(
                    event_type="future.event",
                    payload=payload,
                    envelope_id=envelope_id,
                ),
            )
            assert bridge.dispatched == []
            assert _ack_ids(ws) == [envelope_id]
            assert _notice_codes(ws) == []
            await journal.close()

    asyncio.run(scenario())


def test_ack_envelope_is_never_acknowledged_or_dispatched() -> None:
    """Feature: capme-engine, Property 7: ack envelopes are terminal inputs."""

    async def scenario() -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            journal = Journal(str(Path(temp_dir) / "capme_l3.db"))
            bridge = _RecordingBridge(journal=journal)
            ws = _WebSocket()
            conn = _connection(uuid4(), ws)
            await bridge.on_text_frame(
                conn,
                _wire_text(
                    event_type="ack",
                    payload={"id": str(uuid4())},
                ),
            )
            assert ws.sent == []
            assert bridge.dispatched == []
            await journal.close()

    asyncio.run(scenario())
