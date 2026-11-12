"""Locked properties for task 12.2 (Turn_Record).

# Feature: capme-agent-frontend, Property A6: Turn_Record hash chain detects tampering
# Feature: capme-agent-frontend, Property A25: Redaction in records and bundles

The implementation-facing adapter deliberately accepts only the small public
contract described by component A5.  It does not reimplement hashing or
redaction in the harness.
"""

from __future__ import annotations

import hashlib
import importlib
import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Callable

import pytest
from hypothesis import assume, given, settings, strategies as st


_ZERO_HASH = "0" * 64
_MAX_EVENT_BYTES = 1 << 20


@dataclass(frozen=True)
class _BuiltRecord:
    record: Any
    canonical: bytes
    digest: str


def _module() -> Any:
    """Load the task module at test execution time, not collection time."""
    try:
        return importlib.import_module("capme.agent.turn_record")
    except ModuleNotFoundError as exc:  # pragma: no cover - builder-facing failure
        pytest.fail("task 12.2 must provide capme.agent.turn_record", pytrace=False)
        raise AssertionError from exc


def _lookup(obj: Any, *names: str) -> Any:
    for name in names:
        value = getattr(obj, name, None)
        if value is not None:
            return value
    return None


def _canonical_bytes(record: Any) -> bytes:
    value = _lookup(record, "canonical_bytes", "serialize", "to_jsonl", "canonical_jsonl")
    if value is None:
        value = _lookup(_module(), "canonical_bytes", "serialize_turn_record", "canonical_jsonl")
        if value is None:
            pytest.fail(
                "Turn_Record must expose canonical_bytes()/serialize()/to_jsonl()"
            )
        value = value(record)
    elif callable(value):
        value = value()
    if isinstance(value, str):
        value = value.encode("utf-8")
    assert isinstance(value, bytes), "canonical serialization must be UTF-8 bytes or text"
    return value


def _digest(record: Any, canonical: bytes) -> str:
    value = _lookup(record, "record_sha256", "sha256", "record_hash")
    if callable(value):
        value = value()
    if value is None:
        value = _lookup(_module(), "record_sha256", "hash_record")
        if value is not None:
            value = value(record)
    assert isinstance(value, str), "a closed Turn_Record must expose record_sha256"
    assert value == hashlib.sha256(canonical).hexdigest()
    return value


def _append_event(record: Any, seq: int, payload: Mapping[str, Any]) -> None:
    method = _lookup(record, "append_event", "add_event")
    if method is None:
        pytest.fail("Turn_Record must expose append_event()")
    attempts = (
        ((seq, "MESSAGE_CHUNK", "2026-01-01T00:00:00Z", dict(payload)), {}),
        ((), {"seq": seq, "kind": "MESSAGE_CHUNK", "received_at": "2026-01-01T00:00:00Z", "payload": dict(payload)}),
        (({"seq": seq, "kind": "MESSAGE_CHUNK", "received_at": "2026-01-01T00:00:00Z", "payload": dict(payload)},), {}),
    )
    _invoke_variants(method, attempts)


def _append_raw(record: Any, message: Mapping[str, Any]) -> None:
    method = _lookup(record, "append_raw", "add_raw")
    if method is None:
        return
    attempts = (
        (("2026-01-01T00:00:00Z", dict(message)), {}),
        ((), {"received_at": "2026-01-01T00:00:00Z", "message": dict(message)}),
        ((dict(message),), {}),
    )
    _invoke_variants(method, attempts)


def _invoke_variants(method: Callable[..., Any], attempts: Iterable[tuple[tuple[Any, ...], dict[str, Any]]]) -> Any:
    last: TypeError | None = None
    for args, kwargs in attempts:
        try:
            return method(*args, **kwargs)
        except TypeError as exc:
            last = exc
    if last is not None:
        raise last
    raise AssertionError("no invocation variants supplied")


def _close(record: Any, stop_reason: str = "completed") -> None:
    method = _lookup(record, "close", "finish", "finalize")
    if method is None:
        pytest.fail("Turn_Record must expose close()/finish()/finalize()")
    attempts = (
        ((stop_reason, "2026-01-01T00:00:01Z", {"input_tokens": 1, "output_tokens": 1}), {}),
        ((), {"stop_reason": stop_reason, "ended_at": "2026-01-01T00:00:01Z", "usage": {"input_tokens": 1, "output_tokens": 1}}),
        ((), {"ended_at": "2026-01-01T00:00:01Z", "usage": {"input_tokens": 1, "output_tokens": 1}}),
        ((), {}),
    )
    _invoke_variants(method, attempts)


def _new_record(
    session_id: str,
    turn_index: int,
    prev_hash: str,
    *,
    prompt: str = "prompt",
    secret_values: tuple[str, ...] = (),
) -> Any:
    module = _module()
    factory = _lookup(module, "TurnRecord", "Turn_Record", "create_turn_record")
    if factory is None:
        pytest.fail("task 12.2 must expose TurnRecord (or create_turn_record)")
    kwargs = {
        "agent_session_id": session_id,
        "turn_index": turn_index,
        "prompt": prompt,
        "input": "text",
        "input_kind": "text",
        "device_class": "DESKTOP_LANDSCAPE",
        "started_at": "2026-01-01T00:00:00Z",
        "prev_record_sha256": prev_hash,
    }
    if secret_values:
        kwargs["secret_values"] = secret_values
        kwargs["secrets"] = secret_values

    base_variants: list[dict[str, Any]] = [
        kwargs,
        {k: v for k, v in kwargs.items() if k != "input"},
        {k: v for k, v in kwargs.items() if k != "input_kind"},
        {k: v for k, v in kwargs.items() if k not in {"input", "input_kind"}},
    ]
    attempts: list[dict[str, Any]] = []
    for base in base_variants:
        if secret_values:
            attempts.extend(
                [
                    {**base, "secret_values": secret_values, "secrets": secret_values},
                    {k: v for k, v in base.items() if k != "secrets"},
                    {k: v for k, v in base.items() if k != "secret_values"},
                ]
            )
        else:
            attempts.append(base)

    last: TypeError | None = None
    for candidate in attempts:
        try:
            return factory(**candidate)
        except TypeError as exc:
            last = exc
    if last is not None:
        raise last
    raise AssertionError("could not construct Turn_Record")


def _build_chain(session_id: str, prompts: list[str]) -> list[_BuiltRecord]:
    chain: list[_BuiltRecord] = []
    previous = _ZERO_HASH
    for index, prompt in enumerate(prompts, start=1):
        record = _new_record(session_id, index, previous, prompt=prompt)
        _append_event(record, 1, {"text": prompt})
        _close(record)
        canonical = _canonical_bytes(record)
        digest = _digest(record, canonical)
        chain.append(_BuiltRecord(record, canonical, digest))
        previous = digest
    return chain


def _verify_chain(candidate: Any) -> bool:
    module = _module()
    verifier = _lookup(module, "verify_hash_chain", "verify_chain", "check_hash_chain")
    if verifier is None:
        record_type = _lookup(module, "TurnRecord", "Turn_Record")
        verifier = _lookup(record_type, "verify_hash_chain", "verify_chain") if record_type else None
    if verifier is None:
        pytest.fail("Turn_Record must expose verify_hash_chain()/verify_chain()")

    canonical_candidate = (
        [item.canonical for item in candidate]
        if candidate and isinstance(candidate[0], _BuiltRecord)
        else candidate
    )
    record_candidate = (
        [item.record for item in candidate]
        if candidate and isinstance(candidate[0], _BuiltRecord)
        else candidate
    )
    variants = (canonical_candidate, record_candidate, candidate)
    last: TypeError | None = None
    for value in variants:
        try:
            result = verifier(value)
            return bool(result)
        except TypeError as exc:
            last = exc
    if last is not None:
        raise last
    raise AssertionError("could not invoke hash-chain verifier")


text = st.text(alphabet=st.characters(blacklist_categories=("Cs",)), min_size=1, max_size=40)
secret = st.text(alphabet=st.characters(whitelist_categories=("Ll", "Lu", "Nd")), min_size=3, max_size=24)


@settings(max_examples=40, deadline=None)
@given(
    prompts=st.lists(text, min_size=1, max_size=5),
    mutation=st.integers(min_value=0, max_value=3),
)
def test_property_a6_turn_record_hash_chain_detects_tampering(
    prompts: list[str], mutation: int
) -> None:
    """A6: an unchanged chain verifies; every supported single mutation fails."""
    chain = _build_chain("session-a6", prompts)
    assert _verify_chain(chain)

    if mutation == 0:
        # Edit one byte of one stored record.  Keep the replacement UTF-8-safe.
        edited = list(chain)
        original = edited[0].canonical
        replacement = bytes([original[0] ^ 1]) + original[1:]
        edited[0] = _BuiltRecord(edited[0].record, replacement, edited[0].digest)
        tampered: Any = edited
    elif mutation == 1:
        # Removing a JSONL line breaks the record's own canonical hash.
        edited = list(chain)
        lines = edited[0].canonical.splitlines(keepends=True)
        assume(len(lines) >= 2)
        edited[0] = _BuiltRecord(edited[0].record, b"".join(lines[:-1]), edited[0].digest)
        tampered = edited
    elif mutation == 2:
        # Removing a complete record breaks the following record's prev hash.
        assume(len(chain) >= 2)
        tampered = chain[1:]
    else:
        # Reordering records breaks both adjacent links.  A one-record chain
        # cannot be swapped, so use a byte edit for that generated case.
        if len(chain) < 2:
            edited = list(chain)
            original = edited[0].canonical
            replacement = bytes([original[0] ^ 1]) + original[1:]
            edited[0] = _BuiltRecord(edited[0].record, replacement, edited[0].digest)
            tampered = edited
        else:
            tampered = list(reversed(chain))

    assert not _verify_chain(tampered)


@settings(max_examples=40, deadline=None)
@given(secret_value=secret, extra_text=text)
def test_property_a25_redaction_in_records_and_bundles(secret_value: str, extra_text: str) -> None:
    """A25: configured secret values never occur in stored canonical lines."""
    assume(secret_value not in extra_text)
    record = _new_record(
        "session-a25",
        1,
        _ZERO_HASH,
        prompt=f"before {secret_value} after",
        secret_values=(secret_value,),
    )
    _append_event(record, 1, {"text": f"event {secret_value} {extra_text}", "nested": {"secret": secret_value}})
    _append_raw(record, {"message": f"raw {secret_value}"})
    _close(record)
    canonical = _canonical_bytes(record)
    assert secret_value.encode("utf-8") not in canonical
    assert secret_value not in canonical.decode("utf-8")


def test_turn_record_truncates_oversized_event_payload() -> None:
    """Req 7.7: oversized event payloads retain the prefix and byte length."""
    record = _new_record("session-truncation", 1, _ZERO_HASH)
    payload = {"text": "x" * (_MAX_EVENT_BYTES + 17)}
    _append_event(record, 1, payload)
    _close(record)
    document = json.loads(_canonical_bytes(record).splitlines()[1])
    stored_payload = document["payload"]
    assert stored_payload.get("truncated") is True
    assert stored_payload.get("full_bytes") == len(payload["text"].encode("utf-8"))
    assert len(json.dumps(stored_payload["text"], ensure_ascii=False).encode("utf-8")) <= _MAX_EVENT_BYTES + 2


def test_closed_turn_record_rejects_changes() -> None:
    """Req 7.4: closing a record makes later mutations fail."""
    record = _new_record("session-immutable", 1, _ZERO_HASH)
    _close(record)
    method = _lookup(record, "append_event", "add_event")
    assert method is not None
    with pytest.raises(Exception):
        _append_event(record, 2, {"text": "late mutation"})
