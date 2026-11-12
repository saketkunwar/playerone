"""Locked property harness for task 14.2, backend wire events.

Property IR
-----------
A2  For every registered Req 6.2/6.3 payload, JSON serialization followed by
    parsing returns an equal validated value.  Agent-control action-dependent
    fields reject invalid combinations.
A3  For every stored sequence and every legal ``from_seq``, server replay is
    the exact suffix in sequence order and contains each event once.
A4  For every event sequence, chunk coalescing preserves MESSAGE_CHUNK and
    THOUGHT_CHUNK text order, leaves other kinds unmerged, and never merges
    across a non-chunk event.

The harness discovers the registry and the public replay/coalescer ports from
``capme.bridge.agent_events`` so that it checks the implementation's public
contracts rather than duplicating its internal storage.
"""

from __future__ import annotations

import asyncio
import inspect
import types
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any
from uuid import UUID, uuid4

import pytest
from hypothesis import given, strategies as st
from pydantic import BaseModel, TypeAdapter, ValidationError

from capme.bridge import agent_events


BACKEND_EVENTS = {
    "project.list",
    "agent.session",
    "agent.event",
    "agent.facts",
    "desk.open",
}
CLIENT_EVENTS = {
    "agent.prompt",
    "agent.control",
    "agent.subscribe",
    "desk.open.request",
}
BRIDGE_EVENTS = {"hitl.request", "hitl.request.withdrawn"}
ALL_EVENTS = BACKEND_EVENTS | CLIENT_EVENTS | BRIDGE_EVENTS
CHUNK_KINDS = {"MESSAGE_CHUNK", "THOUGHT_CHUNK"}
NON_CHUNK_KINDS = {
    "PLAN",
    "TOOL_CALL",
    "TOOL_CALL_UPDATE",
    "PERMISSION_REQUEST",
    "STATUS",
    "USAGE",
    "TURN_END",
    "BACKEND_ERROR",
    "RAW",
}


_REGISTRY_NAMES = (
    "EVENT_REGISTRY",
    "WIRE_EVENT_REGISTRY",
    "EVENT_PAYLOADS",
    "WIRE_EVENT_PAYLOADS",
    "event_registry",
    "event_payloads",
)


def _event_registry() -> Mapping[Any, Any]:
    for name in _REGISTRY_NAMES:
        value = getattr(agent_events, name, None)
        if isinstance(value, Mapping):
            normalized = {_event_name(key): item for key, item in value.items()}
            if ALL_EVENTS <= set(normalized):
                return normalized
    candidates: list[Mapping[Any, Any]] = []
    for _, value in vars(agent_events).items():
        if isinstance(value, Mapping):
            normalized = {_event_name(key): item for key, item in value.items()}
            if len(ALL_EVENTS & set(normalized)) >= len(BACKEND_EVENTS):
                candidates.append(normalized)
    if candidates:
        return max(candidates, key=lambda item: len(ALL_EVENTS & set(item)))
    raise AssertionError(
        "agent_events must expose a registry containing all Req 6.2/6.3 "
        "events and the HITL event extensions"
    )


def _event_name(value: Any) -> str:
    if isinstance(value, Enum):
        return str(value.value)
    return str(value)


def _registered_type(event_name: str) -> Any:
    value = _event_registry()[event_name]
    # Registries sometimes store (payload_type, metadata) pairs.  Keep the
    # payload type as the value under test while accepting a TypeAdapter too.
    if isinstance(value, tuple) and value and _is_model_type(value[0]):
        return value[0]
    return value


def _is_model_type(value: Any) -> bool:
    return isinstance(value, type) and issubclass(value, BaseModel) or isinstance(
        value, TypeAdapter
    )


def _json_schema(value: Any) -> dict[str, Any]:
    if isinstance(value, TypeAdapter):
        return value.json_schema()
    if isinstance(value, type) and issubclass(value, BaseModel):
        return value.model_json_schema()
    if hasattr(value, "json_schema"):
        return value.json_schema()
    raise AssertionError(f"event registry value {value!r} is not a Pydantic model")


def _schema_strategy(schema: Mapping[str, Any], root: Mapping[str, Any], depth: int = 0) -> st.SearchStrategy[Any]:
    """Build small valid JSON values from a Pydantic JSON schema."""
    if depth > 12:
        return st.just({})
    if "$ref" in schema:
        ref = str(schema["$ref"])
        name = ref.rsplit("/", 1)[-1]
        target = root.get("$defs", {}).get(name) or root.get("definitions", {}).get(name)
        if target is None:
            return st.just({})
        return _schema_strategy(target, root, depth + 1)
    if "const" in schema:
        return st.just(schema["const"])
    if "enum" in schema:
        return st.sampled_from(list(schema["enum"]))
    for union_key in ("anyOf", "oneOf"):
        if union_key in schema:
            branches = [branch for branch in schema[union_key] if branch.get("type") != "null"]
            if not branches:
                return st.none()
            return st.one_of(
                *(_schema_strategy(branch, root, depth + 1) for branch in branches)
            )
    if "allOf" in schema:
        merged: dict[str, Any] = {}
        for branch in schema["allOf"]:
            if isinstance(branch, Mapping):
                merged.update(branch)
                if "properties" in branch:
                    merged.setdefault("properties", {}).update(branch["properties"])
                if "required" in branch:
                    merged.setdefault("required", [])
                    merged["required"] = list(
                        dict.fromkeys(merged["required"] + list(branch["required"]))
                    )
        return _schema_strategy(merged, root, depth + 1)

    schema_type = schema.get("type")
    if isinstance(schema_type, list):
        non_null = [item for item in schema_type if item != "null"]
        if not non_null:
            return st.none()
        schema = dict(schema)
        schema["type"] = non_null[0]
        schema_type = non_null[0]
    if schema_type == "object" or "properties" in schema:
        properties = schema.get("properties", {})
        required = set(schema.get("required", []))
        required_strategies = {
            name: _schema_strategy(prop, root, depth + 1)
            for name, prop in properties.items()
            if name in required
        }
        optional_strategies = {
            name: _schema_strategy(prop, root, depth + 1)
            for name, prop in properties.items()
            if name not in required and "default" not in prop
        }
        return st.fixed_dictionaries(required_strategies, optional=optional_strategies)
    if schema_type == "array":
        item = _schema_strategy(schema.get("items", {}), root, depth + 1)
        minimum = int(schema.get("minItems", 0))
        maximum = min(int(schema.get("maxItems", minimum + 3)), minimum + 3)
        return st.lists(item, min_size=minimum, max_size=maximum)
    if schema_type == "string":
        if schema.get("format") == "uuid":
            return st.uuids().map(str)
        minimum = int(schema.get("minLength", 0))
        maximum = min(int(schema.get("maxLength", max(minimum + 8, 8))), minimum + 16)
        return st.text(min_size=minimum, max_size=maximum)
    if schema_type == "integer":
        lower = int(schema.get("minimum", schema.get("exclusiveMinimum", 0)))
        upper = int(schema.get("maximum", schema.get("exclusiveMaximum", lower + 100)))
        return st.integers(min_value=lower, max_value=max(lower, upper))
    if schema_type == "number":
        lower = float(schema.get("minimum", 0))
        upper = float(schema.get("maximum", lower + 100))
        return st.floats(min_value=lower, max_value=max(lower, upper), allow_nan=False)
    if schema_type == "boolean":
        return st.booleans()
    if schema_type == "null":
        return st.none()
    # A free-form JsonValue can be represented by an empty object without
    # introducing keys that an extra="forbid" model might reject.
    return st.just({})


def _validate(model_type: Any, value: Any) -> Any:
    if isinstance(model_type, TypeAdapter):
        return model_type.validate_python(value)
    if isinstance(model_type, type) and issubclass(model_type, BaseModel):
        return model_type.model_validate(value)
    if hasattr(model_type, "validate_python"):
        return model_type.validate_python(value)
    raise AssertionError(f"unsupported registered payload type: {model_type!r}")


def _dump_and_parse(model_type: Any, instance: Any) -> Any:
    if isinstance(model_type, TypeAdapter):
        encoded = model_type.dump_json(instance)
        return model_type.validate_json(encoded)
    encoded = instance.model_dump_json()
    return model_type.model_validate_json(encoded)


def _as_mapping(value: Any) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    raise AssertionError(f"expected a mapping-like event, got {value!r}")


@pytest.mark.parametrize("event_name", sorted(ALL_EVENTS))
@given(data=st.data())
def test_registered_agent_wire_payloads_round_trip(event_name: str, data: st.DataObject) -> None:
    """Property A2 and Req 6.8: every registered payload round-trips."""
    model_type = _registered_type(event_name)
    schema = _json_schema(model_type)
    raw = data.draw(_schema_strategy(schema, schema), label=event_name)
    instance = _validate(model_type, raw)
    parsed = _dump_and_parse(model_type, instance)
    assert parsed == instance


def _control_model() -> Any:
    return _registered_type("agent.control")


def _control_fields() -> set[str]:
    model = _control_model()
    schema = _json_schema(model)
    return set(schema.get("properties", {}))


def _control_value(action: str, base: Mapping[str, Any]) -> dict[str, Any]:
    fields = _control_fields()
    value = {key: item for key, item in base.items() if key in fields}
    value["action"] = action
    if "agent_session_id" in fields:
        value["agent_session_id"] = None if action == "start" else str(uuid4())
    if action == "set_mode" and "mode" in fields:
        value["mode"] = value.get("mode") or "MODE_1_KINETIC"
    if action != "set_mode" and "mode" in fields:
        value["mode"] = None
    if action != "start":
        for key in ("project_id", "backend"):
            if key in fields:
                value[key] = None
    return value


@given(data=st.data())
def test_agent_control_valid_action_shapes_and_invalid_combinations(
    data: st.DataObject,
) -> None:
    """Property A2: control fields are constrained by the selected action."""
    model_type = _control_model()
    schema = _json_schema(model_type)
    base = data.draw(_schema_strategy(schema, schema), label="control-base")
    valid_actions = (
        "start",
        "cancel",
        "cancel_and_clear",
        "set_mode",
        "resume",
        "close",
    )
    for action in valid_actions:
        candidate = _control_value(action, base)
        _validate(model_type, candidate)

    fields = _control_fields()
    if "agent_session_id" in fields and "project_id" in fields:
        bad_start = _control_value("start", base)
        bad_start["agent_session_id"] = str(uuid4())
        with pytest.raises((ValidationError, ValueError)):
            _validate(model_type, bad_start)
    if "project_id" in fields:
        bad_cancel = _control_value("cancel", base)
        bad_cancel["project_id"] = base.get("project_id") or "unexpected-project"
        with pytest.raises((ValidationError, ValueError)):
            _validate(model_type, bad_cancel)
    if "mode" in fields:
        bad_mode = _control_value("set_mode", base)
        bad_mode["mode"] = None
        with pytest.raises((ValidationError, ValueError)):
            _validate(model_type, bad_mode)


def _callable_named(*names: str) -> Any:
    for name in names:
        value = getattr(agent_events, name, None)
        if callable(value):
            return value
    raise AssertionError(f"agent_events must expose one of: {', '.join(names)}")


def _invoke_with_events(function: Any, events: list[Any], from_seq: int | None = None) -> Any:
    """Call a sync or async public port using its declared parameter names."""
    signature = inspect.signature(function)
    positional: list[Any] = []
    keyword: dict[str, Any] = {}
    event_names = {"events", "stored_events", "agent_events", "rows", "records"}
    seq_names = {"from_seq", "start_seq", "since", "after_seq"}
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        if parameter.name in event_names or "event" in parameter.name or parameter.name in {"items", "values"}:
            value = events
        elif from_seq is not None and (parameter.name in seq_names or "seq" in parameter.name):
            value = from_seq
        elif parameter.default is not inspect.Parameter.empty:
            continue
        else:
            raise AssertionError(f"cannot supply required parameter {parameter.name!r}")
        if parameter.kind == parameter.POSITIONAL_ONLY:
            positional.append(value)
        else:
            keyword[parameter.name] = value
    result = function(*positional, **keyword)
    if inspect.isawaitable(result):
        return asyncio.run(result)
    return result


def _seq(value: Any) -> int:
    if isinstance(value, Mapping):
        return int(value["seq"])
    return int(getattr(value, "seq"))


@st.composite
def _replay_cases(draw: st.DrawFn) -> tuple[list[dict[str, Any]], int]:
    count = draw(st.integers(min_value=0, max_value=30))
    from_seq = draw(st.integers(min_value=1, max_value=count + 1))
    events = [
        {
            "agent_session_id": str(uuid4()),
            "turn_index": 1,
            "seq": sequence,
            "received_at": sequence,
            "kind": "STATUS",
            "payload": {"status": "IDLE"},
        }
        for sequence in range(1, count + 1)
    ]
    return events, from_seq


@given(case=_replay_cases())
def test_subscribe_replay_is_the_exact_ordered_suffix(
    case: tuple[list[dict[str, Any]], int],
) -> None:
    """Property A3 and Req 6.5: replay returns each stored suffix event once."""
    events, from_seq = case
    replay = _callable_named(
        "replay_agent_events",
        "replay_events",
        "replay_from",
        "events_since",
    )
    result = _invoke_with_events(replay, events, from_seq)
    if isinstance(result, tuple):
        result = result[0]
    assert isinstance(result, Sequence)
    assert [_seq(item) for item in result] == list(range(from_seq, len(events) + 1))
    assert len({_seq(item) for item in result}) == len(result)


def _wire_event(seq: int, kind: str, text: str = "") -> dict[str, Any]:
    return {
        "agent_session_id": str(UUID("00000000-0000-4000-8000-000000000001")),
        "turn_index": 1,
        "seq": seq,
        "received_at": seq,
        "kind": kind,
        "payload": {"text": text} if kind in CHUNK_KINDS else {"status": "IDLE"},
    }


def _kind(value: Any) -> str:
    if isinstance(value, Mapping):
        raw = value.get("kind")
    else:
        raw = getattr(value, "kind")
    return str(raw.value if isinstance(raw, Enum) else raw)


def _text(value: Any) -> str:
    payload = value.get("payload") if isinstance(value, Mapping) else getattr(value, "payload")
    if isinstance(payload, BaseModel):
        payload = payload.model_dump(mode="json")
    return str(payload.get("text", ""))


def _coalesce_result(events: list[dict[str, Any]]) -> Any:
    coalescer = _callable_named(
        "coalesce_agent_events",
        "coalesce_events",
        "merge_agent_events",
        "merge_chunks",
    )
    return _invoke_with_events(coalescer, events)


@st.composite
def _event_sequences(draw: st.DrawFn) -> list[dict[str, Any]]:
    kinds = draw(st.lists(st.sampled_from(sorted(CHUNK_KINDS | NON_CHUNK_KINDS)), min_size=0, max_size=40))
    chunks = draw(st.lists(st.text(max_size=20), min_size=len(kinds), max_size=len(kinds)))
    return [
        _wire_event(index, kind, chunks[index - 1])
        for index, kind in enumerate(kinds, start=1)
    ]


@given(events=_event_sequences())
def test_chunk_coalescing_preserves_text_kind_and_barriers(
    events: list[dict[str, Any]],
) -> None:
    """Property A4 and Req 6.7: only consecutive same-kind chunks coalesce."""
    delivered = _coalesce_result(events)
    assert isinstance(delivered, Sequence)

    for kind in CHUNK_KINDS:
        expected_text = "".join(_text(item) for item in events if _kind(item) == kind)
        actual_text = "".join(_text(item) for item in delivered if _kind(item) == kind)
        assert actual_text == expected_text

    input_non_chunks = [(_seq(item), _kind(item)) for item in events if _kind(item) not in CHUNK_KINDS]
    output_non_chunks = [(_seq(item), _kind(item)) for item in delivered if _kind(item) not in CHUNK_KINDS]
    assert output_non_chunks == input_non_chunks

    for index, item in enumerate(delivered):
        if _kind(item) in CHUNK_KINDS:
            merged_to = _as_mapping(item).get("payload", {}).get("merged_seq_to")
            if merged_to is not None:
                covered = [
                    source
                    for source in events
                    if _kind(source) == _kind(item)
                    and _seq(item) <= _seq(source) <= int(merged_to)
                ]
                assert covered
                assert all(
                    _kind(source) == _kind(item)
                    for source in events
                    if _seq(item) <= _seq(source) <= int(merged_to)
                )
        if index + 1 < len(delivered) and _kind(item) in CHUNK_KINDS:
            next_item = delivered[index + 1]
            if _kind(next_item) == _kind(item):
                assert _seq(item) <= _seq(next_item)
