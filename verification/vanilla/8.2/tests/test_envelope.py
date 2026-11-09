"""Envelope parsing, serialization and payload parsing (Req 3.1, 3.9, 3.11, 3.12, 3.13)."""
from __future__ import annotations

import json
import time
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from capme.bridge.envelope import (
    PROTOCOL_VERSION,
    Envelope,
    EnvelopeError,
    PayloadError,
    UnknownType,
    envelope_to_json,
    now_ms,
    parse_envelope,
    parse_payload,
)
from capme.bridge.events import EVENT_MODELS

from helpers import ALL_TYPES, SENTINEL_TS, payload_for, raw_envelope, uid

# --- constants -----------------------------------------------------------------------------


def test_protocol_version_is_one() -> None:
    assert PROTOCOL_VERSION == 1


def test_now_ms_is_an_int() -> None:
    assert isinstance(now_ms(), int)


def test_now_ms_is_epoch_milliseconds() -> None:
    before = time.time() * 1000
    value = now_ms()
    after = time.time() * 1000
    assert before - 5 <= value <= after + 5


def test_now_ms_does_not_go_backwards() -> None:
    readings = [now_ms() for _ in range(50)]
    assert readings == sorted(readings)


# --- parse_envelope: success ----------------------------------------------------------------------


def test_parse_valid_envelope() -> None:
    raw = raw_envelope("text.input")
    env = parse_envelope(json.dumps(raw))
    assert isinstance(env, Envelope)
    assert env.v == 1
    assert env.id == UUID(raw["id"])
    assert env.type == "text.input"
    assert env.ts == SENTINEL_TS
    assert env.payload == raw["payload"]


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_parse_envelope_for_every_catalogue_type(event_type: str) -> None:
    env = parse_envelope(json.dumps(raw_envelope(event_type)))
    assert isinstance(env, Envelope)
    assert env.type == event_type


def test_parse_envelope_does_not_validate_payload_contents() -> None:
    # shape and types only: a known type with a bad payload is still a well formed envelope
    env = parse_envelope(json.dumps(raw_envelope("control", {"action": "dance"})))
    assert isinstance(env, Envelope)


def test_parse_envelope_accepts_unknown_type() -> None:
    env = parse_envelope(json.dumps(raw_envelope("brand.new", {"anything": [1, 2]})))
    assert isinstance(env, Envelope)
    assert env.type == "brand.new"


def test_parse_envelope_accepts_empty_payload_object() -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope("whatever", {}))), Envelope)


@pytest.mark.parametrize("version", [0, 2, 99, -1, 2**40])
def test_parse_envelope_accepts_other_integer_versions(version: int) -> None:
    env = parse_envelope(json.dumps(raw_envelope(v=version)))
    assert isinstance(env, Envelope)
    assert env.v == version


@pytest.mark.parametrize("ts", [0, 1, SENTINEL_TS, 2**53])
def test_parse_envelope_accepts_integer_timestamps(ts: int) -> None:
    env = parse_envelope(json.dumps(raw_envelope(ts=ts)))
    assert isinstance(env, Envelope)
    assert env.ts == ts


@pytest.mark.parametrize("type_name", ["a", "x" * 64, "csp.ready", "weird type ☃", "UPPER", "a.b.c.d"])
def test_parse_envelope_accepts_type_lengths_one_to_sixty_four(type_name: str) -> None:
    env = parse_envelope(json.dumps(raw_envelope(type_name, {})))
    assert isinstance(env, Envelope)
    assert env.type == type_name


def test_parse_envelope_tolerates_surrounding_whitespace() -> None:
    text = "  \n" + json.dumps(raw_envelope()) + "\n\t "
    assert isinstance(parse_envelope(text), Envelope)


def test_parse_envelope_tolerates_key_order() -> None:
    raw = raw_envelope()
    reordered = {k: raw[k] for k in ("payload", "ts", "type", "id", "v")}
    assert isinstance(parse_envelope(json.dumps(reordered)), Envelope)


def test_parse_envelope_keeps_nested_payload() -> None:
    nested = {"a": {"b": [1, 2, {"c": None}]}, "d": "é"}
    env = parse_envelope(json.dumps(raw_envelope("x.y", nested)))
    assert isinstance(env, Envelope)
    assert env.payload == nested


def test_parse_envelope_accepts_non_ascii_payload_text() -> None:
    text = json.dumps(raw_envelope("text.input", {"text": "héllo ✓ 世界"}), ensure_ascii=False)
    env = parse_envelope(text)
    assert isinstance(env, Envelope)
    assert env.payload["text"] == "héllo ✓ 世界"


# --- parse_envelope: not JSON / not an object -------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    ["", " ", "{", "}", "not json", "{'v': 1}", '{"v": 1,}', "{v: 1}", "\x00", "<xml/>", '{"v":1',
     "undefined"],
)
def test_parse_envelope_rejects_malformed_json(text: str) -> None:
    result = parse_envelope(text)
    assert isinstance(result, EnvelopeError)
    assert "JSON" in result.reason


@pytest.mark.parametrize("text", ["null", "[]", "[1,2,3]", '"string"', "42", "1.5", "true", "false"])
def test_parse_envelope_rejects_non_object_json(text: str) -> None:
    result = parse_envelope(text)
    assert isinstance(result, EnvelopeError)
    assert "object" in result.reason


def test_parse_envelope_rejects_array_of_envelopes() -> None:
    assert isinstance(parse_envelope(json.dumps([raw_envelope()])), EnvelopeError)


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_parse_envelope_rejects_non_finite_numbers(constant: str) -> None:
    text = (
        '{"v":1,"id":"%s","type":"x","ts":1,"payload":{"n":%s}}' % (uid(), constant)
    )
    assert isinstance(parse_envelope(text), EnvelopeError)


def test_parse_envelope_rejects_absurdly_deep_nesting() -> None:
    assert isinstance(parse_envelope("[" * 200_000), EnvelopeError)


def test_parse_envelope_rejects_deeply_nested_payload_gracefully() -> None:
    depth = 100_000
    text = (
        '{"v":1,"id":"%s","type":"x","ts":1,"payload":{"a":%s%s}}'
        % (uid(), "[" * depth, "]" * depth)
    )
    assert isinstance(parse_envelope(text), EnvelopeError)


def test_parse_envelope_never_raises_on_binary_noise() -> None:
    for text in ["\ufffd\ufffd", "\x01\x02\x03", "🙂", "\\", '"\\u00"']:
        assert isinstance(parse_envelope(text), EnvelopeError)


# --- parse_envelope: missing fields ----------------------------------------------------------------------------------


@pytest.mark.parametrize("field", ["v", "id", "type", "ts", "payload"])
def test_parse_envelope_rejects_missing_field(field: str) -> None:
    raw = raw_envelope()
    del raw[field]
    assert isinstance(parse_envelope(json.dumps(raw)), EnvelopeError)


@pytest.mark.parametrize("field", ["v", "id", "type", "ts", "payload"])
def test_parse_envelope_rejects_null_field(field: str) -> None:
    raw = raw_envelope()
    raw[field] = None
    assert isinstance(parse_envelope(json.dumps(raw)), EnvelopeError)


def test_parse_envelope_rejects_empty_object() -> None:
    assert isinstance(parse_envelope("{}"), EnvelopeError)


@pytest.mark.parametrize("extra", ["extra", "version", "sig", "trace"])
def test_parse_envelope_rejects_extra_field(extra: str) -> None:
    raw = raw_envelope()
    raw[extra] = 1
    assert isinstance(parse_envelope(json.dumps(raw)), EnvelopeError)


# --- parse_envelope: wrong field types -----------------------------------------------------------------------------------


@pytest.mark.parametrize("v", ["1", 1.0, 1.5, True, False, [], {}, "one"])
def test_parse_envelope_rejects_bad_v(v: Any) -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope(v=v))), EnvelopeError)


@pytest.mark.parametrize(
    "ident",
    [
        "",
        "not-a-uuid",
        "123",
        123,
        1.5,
        True,
        [],
        {},
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",  # v1
        "6fa459ea-ee8a-3ca4-894e-db77e160355e",  # v3
        "886313e1-3b8a-5372-9b90-0c9aee199e5d",  # v5
        "00000000-0000-0000-0000-000000000000",  # nil
        "550e8400-e29b-41d4-a716-44665544000",  # one hex digit short
        "550e8400-e29b-41d4-a716-4466554400000",  # one hex digit long
        "gggggggg-gggg-4ggg-gggg-gggggggggggg",
    ],
)
def test_parse_envelope_rejects_bad_id(ident: Any) -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope(id=ident))), EnvelopeError)


@pytest.mark.parametrize("type_name", ["", "x" * 65, "y" * 1000, 5, 1.5, True, [], {}])
def test_parse_envelope_rejects_bad_type(type_name: Any) -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope(type_name, {}))), EnvelopeError)


@pytest.mark.parametrize("ts", ["123", "", 1.5, 0.1, True, False, [], {}, "1700000000000"])
def test_parse_envelope_rejects_bad_ts(ts: Any) -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope(ts=ts))), EnvelopeError)


@pytest.mark.parametrize("payload", [[], [1], "text", 5, 1.5, True, False])
def test_parse_envelope_rejects_non_object_payload(payload: Any) -> None:
    assert isinstance(parse_envelope(json.dumps(raw_envelope("x", payload))), EnvelopeError)


def test_envelope_error_reason_is_a_non_empty_string() -> None:
    result = parse_envelope("{}")
    assert isinstance(result, EnvelopeError)
    assert isinstance(result.reason, str)
    assert result.reason


def test_envelope_error_does_not_echo_payload_contents() -> None:
    secret_marker = "TOP-SECRET-MARKER-123"
    raw = raw_envelope("x", {"leak": secret_marker})
    raw["v"] = "bad"
    result = parse_envelope(json.dumps(raw))
    assert isinstance(result, EnvelopeError)
    assert secret_marker not in result.reason


# --- Envelope model ----------------------------------------------------------------------------------------------------------


def test_envelope_is_frozen() -> None:
    env = parse_envelope(json.dumps(raw_envelope()))
    assert isinstance(env, Envelope)
    with pytest.raises(ValidationError):
        env.v = 2  # type: ignore[misc]


def test_envelope_equality_is_by_value() -> None:
    text = json.dumps(raw_envelope())
    assert parse_envelope(text) == parse_envelope(text)


def test_envelopes_with_different_ids_differ() -> None:
    assert parse_envelope(json.dumps(raw_envelope())) != parse_envelope(json.dumps(raw_envelope()))


def test_envelope_constructor_validates() -> None:
    with pytest.raises(ValidationError):
        Envelope(v=1, id="nope", type="x", ts=1, payload={})  # type: ignore[arg-type]


def test_envelope_constructor_rejects_extra_field() -> None:
    with pytest.raises(ValidationError):
        Envelope(v=1, id=UUID(uid()), type="x", ts=1, payload={}, extra=1)  # type: ignore[call-arg]


def test_envelope_constructor_accepts_valid_values() -> None:
    ident = UUID(uid())
    env = Envelope(v=1, id=ident, type="x", ts=5, payload={"k": "v"})
    assert (env.v, env.id, env.type, env.ts, env.payload) == (1, ident, "x", 5, {"k": "v"})


# --- envelope_to_json --------------------------------------------------------------------------------------------------------------


def _env(event_type: str = "text.input", payload: dict[str, Any] | None = None) -> Envelope:
    result = parse_envelope(json.dumps(raw_envelope(event_type, payload)))
    assert isinstance(result, Envelope)
    return result


def test_to_json_has_exactly_the_five_envelope_keys() -> None:
    assert set(json.loads(envelope_to_json(_env()))) == {"v", "id", "type", "ts", "payload"}


def test_to_json_key_order_is_v_id_type_ts_payload() -> None:
    assert list(json.loads(envelope_to_json(_env()))) == ["v", "id", "type", "ts", "payload"]


def test_to_json_is_compact() -> None:
    text = envelope_to_json(_env("text.input", {"text": "a b"}))
    assert ", " not in text
    assert '": ' not in text.replace("a b", "")


def test_to_json_id_is_string_form_of_uuid() -> None:
    env = _env()
    assert json.loads(envelope_to_json(env))["id"] == str(env.id)


def test_to_json_id_is_lowercase_hyphenated() -> None:
    wire_id = json.loads(envelope_to_json(_env()))["id"]
    assert wire_id == wire_id.lower()
    assert wire_id.count("-") == 4
    assert len(wire_id) == 36


def test_to_json_numbers_stay_integers() -> None:
    data = json.loads(envelope_to_json(_env()))
    assert isinstance(data["v"], int)
    assert isinstance(data["ts"], int)


def test_to_json_does_not_escape_non_ascii() -> None:
    text = envelope_to_json(_env("text.input", {"text": "héllo ✓ 世界"}))
    assert "héllo ✓ 世界" in text
    assert "\\u" not in text


def test_to_json_is_deterministic() -> None:
    env = _env()
    assert envelope_to_json(env) == envelope_to_json(env)


def test_to_json_rejects_non_finite_payload_numbers() -> None:
    env = Envelope(v=1, id=UUID(uid()), type="x", ts=1, payload={"n": float("nan")})
    with pytest.raises(ValueError):
        envelope_to_json(env)


@pytest.mark.parametrize("value", [float("inf"), float("-inf")])
def test_to_json_rejects_infinite_payload_numbers(value: float) -> None:
    env = Envelope(v=1, id=UUID(uid()), type="x", ts=1, payload={"n": value})
    with pytest.raises(ValueError):
        envelope_to_json(env)


def test_to_json_preserves_payload_key_order() -> None:
    env = Envelope(v=1, id=UUID(uid()), type="x", ts=1, payload={"z": 1, "a": 2, "m": 3})
    assert list(json.loads(envelope_to_json(env))["payload"]) == ["z", "a", "m"]


# --- round trip (Req 3.13) -------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_round_trip_for_every_catalogue_type(event_type: str) -> None:
    env = _env(event_type)
    assert parse_envelope(envelope_to_json(env)) == env


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_json_text_is_stable_after_round_trip(event_type: str) -> None:
    text = envelope_to_json(_env(event_type))
    again = parse_envelope(text)
    assert isinstance(again, Envelope)
    assert envelope_to_json(again) == text


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"a": 1},
        {"a": None},
        {"a": True, "b": False},
        {"a": 1.5, "b": -2.25, "c": 0.0},
        {"a": "text"},
        {"a": "quote\" backslash\\ newline\n tab\t"},
        {"a": "ünïcödé 世界 🙂"},
        {"a": []},
        {"a": [1, "two", None, {"three": 3}]},
        {"a": {"b": {"c": {"d": {}}}}},
        {"": "empty key"},
        {"big": 2**53},
        {"neg": -(2**53)},
        {"exp": 1e300, "tiny": 1e-300},
    ],
)
@pytest.mark.parametrize("type_name", ["totally.unknown", "x", "a" * 64])
def test_round_trip_unknown_types_with_arbitrary_payloads(
    type_name: str, payload: dict[str, Any]
) -> None:
    env = _env(type_name, payload)
    assert parse_envelope(envelope_to_json(env)) == env


@pytest.mark.parametrize("ts", [0, 1, SENTINEL_TS, 2**53])
@pytest.mark.parametrize("version", [0, 1, 2, 12345])
def test_round_trip_keeps_v_and_ts(version: int, ts: int) -> None:
    env = parse_envelope(json.dumps(raw_envelope(v=version, ts=ts)))
    assert isinstance(env, Envelope)
    again = parse_envelope(envelope_to_json(env))
    assert isinstance(again, Envelope)
    assert (again.v, again.ts) == (version, ts)


def test_round_trip_keeps_id() -> None:
    env = _env()
    again = parse_envelope(envelope_to_json(env))
    assert isinstance(again, Envelope)
    assert again.id == env.id


# --- parse_payload ----------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_parse_payload_returns_model_instance(event_type: str) -> None:
    result = parse_payload(_env(event_type))
    assert isinstance(result, EVENT_MODELS[event_type])


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_parse_payload_rejects_empty_object_for_known_types(event_type: str) -> None:
    result = parse_payload(_env(event_type, {}))
    assert isinstance(result, PayloadError)
    assert result.type == event_type


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_parse_payload_rejects_extra_field_for_known_types(event_type: str) -> None:
    data = payload_for(event_type)
    data["unexpected"] = True
    result = parse_payload(_env(event_type, data))
    assert isinstance(result, PayloadError)


@pytest.mark.parametrize("event_type", ALL_TYPES)
def test_payload_error_reason_names_the_type(event_type: str) -> None:
    result = parse_payload(_env(event_type, {}))
    assert isinstance(result, PayloadError)
    assert event_type in result.reason


@pytest.mark.parametrize(
    "type_name",
    ["unknown", "csp.readyy", "CSP.READY", "Text.Input", "text_input", "ack ", " ack", "hitl", "x.y.z"],
)
def test_parse_payload_reports_unknown_type(type_name: str) -> None:
    result = parse_payload(_env(type_name, {"a": 1}))
    assert result == UnknownType(type_name)


def test_parse_payload_unknown_type_ignores_payload_contents() -> None:
    assert isinstance(parse_payload(_env("mystery", {"nested": [1, {"x": None}]})), UnknownType)


def test_parse_payload_unknown_type_with_empty_payload() -> None:
    assert isinstance(parse_payload(_env("mystery", {})), UnknownType)


def test_parse_payload_text_input_values() -> None:
    result = parse_payload(_env("text.input", {"text": "hello"}))
    assert result.text == "hello"  # type: ignore[union-attr]


def test_parse_payload_control_values() -> None:
    result = parse_payload(_env("control", {"action": "capme_disable"}))
    assert result.action == "capme_disable"  # type: ignore[union-attr]


def test_parse_payload_ack_values() -> None:
    ident = uid()
    result = parse_payload(_env("ack", {"id": ident}))
    assert str(result.id) == ident  # type: ignore[union-attr]


def test_parse_payload_invalid_text_input_is_payload_error() -> None:
    assert isinstance(parse_payload(_env("text.input", {"text": ""})), PayloadError)


def test_parse_payload_invalid_control_is_payload_error() -> None:
    assert isinstance(parse_payload(_env("control", {"action": "reboot"})), PayloadError)


def test_parse_payload_invalid_ack_is_payload_error() -> None:
    assert isinstance(parse_payload(_env("ack", {"id": "nope"})), PayloadError)


def test_parse_payload_error_does_not_echo_payload_values() -> None:
    marker = "LEAK-CHECK-VALUE"
    result = parse_payload(_env("control", {"action": marker}))
    assert isinstance(result, PayloadError)
    assert marker not in result.reason


def test_parse_payload_does_not_mutate_envelope_payload() -> None:
    env = _env("hitl.answer")
    before = json.dumps(env.payload, sort_keys=True)
    parse_payload(env)
    assert json.dumps(env.payload, sort_keys=True) == before


def test_result_dataclasses_are_frozen() -> None:
    err = EnvelopeError("x")
    with pytest.raises(AttributeError):
        err.reason = "y"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        UnknownType("a").type = "b"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        PayloadError("a", "b").type = "c"  # type: ignore[misc]


def test_result_dataclasses_compare_by_value() -> None:
    assert EnvelopeError("a") == EnvelopeError("a")
    assert UnknownType("a") == UnknownType("a")
    assert PayloadError("a", "b") == PayloadError("a", "b")
    assert UnknownType("a") != UnknownType("b")
