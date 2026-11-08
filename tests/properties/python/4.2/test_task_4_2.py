"""Locked CAPME task 4.2 property harness.

Property IR
-----------
44 (PBT_INVARIANT): for generated configured secrets, including nested and
    adjacent values, and generated payload text, ``redact`` leaves neither a
    configured value nor a configured credential-pattern match.
45 (PBT_INVARIANT): for generated append sequences, invalid and duplicate
    requests leave the JSONL byte-for-byte unchanged, valid appends preserve
    the prior byte prefix, and concurrent appends produce complete JSONL
    records.
46 (METAMORPHIC/INVERTIVE): for every Verification_Log oracle type,
    ``parse_event(json.loads(to_line(event))) == event``.
Supplemental gate contract: write_json_atomic/read_gate_status round-trip
valid Gate_Status_File-shaped values and replace state without leaving a temp
file.  Supplemental scope contract: out_of_scope follows the documented
Builder path allow-list and task tags.

Assumed signatures where the design gives only a module-level contract:

* ``configure_secrets(values: Sequence[str]) -> None`` configures the values
  used by ``capme.security.redact.redact``.
* ``VerificationLogWriter(path: Path).append(raw: dict)`` appends one raw
  event and returns an event identifier on success or an error object on
  rejection.
* ``write_json_atomic(path: Path, value: object) -> None`` and
  ``read_gate_status(path: Path) -> object`` write/read one JSON state file.
* ``out_of_scope(paths: Sequence[str], tags: Sequence[str]) -> Sequence[str]``
  returns the offending paths.

The writer class is used because the design's module-level ``append``
function receives its log path from the writer/configuration context, while
this harness must isolate each generated log in a fresh per-example temporary
directory.
"""

from __future__ import annotations

import json
import multiprocessing
import re
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given, settings, strategies as st

from capme.security.redact import configure_secrets, redact
from capme_verification.gate_status import read_gate_status, write_json_atomic
from capme_verification.log.schema import parse_event, to_line
from capme_verification.log.writer import VerificationLogWriter
from capme_verification.scope import out_of_scope


@pytest.fixture(autouse=True)
def _verification_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide the non-secret project namespace required by the writer."""

    monkeypatch.setenv("VERIFICATION_PROJECT_ID", "property-tests")


# The locked runner invokes pytest with --hypothesis-profile=capme-gate.  The
# local registration keeps this directory independently runnable and matches
# the design's locked profile (200 examples, no example database).
settings.register_profile(
    "capme-gate",
    max_examples=200,
    deadline=None,
    database=None,
    print_blob=True,
)
settings.load_profile("capme-gate")


_REDACTION_PATTERNS = (
    re.compile(r"sk-ant-[A-Za-z0-9_\-]{10,}"),
    re.compile(r"pk-lf-[A-Za-z0-9\-]{10,}"),
    re.compile(r"sk-lf-[A-Za-z0-9\-]{10,}"),
    re.compile(r"Bearer\s+\S+"),
    re.compile(r"capme\.bearer\.\S+"),
)
_SECRET_ALPHABET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


@st.composite
def configured_secret_sets(draw: st.DrawFn) -> list[str]:
    """Generate at least one nested pair and one adjacent secret pair."""

    root = draw(
        st.text(
            alphabet=_SECRET_ALPHABET,
            min_size=8,
            max_size=32,
        )
    )
    sibling = draw(
        st.text(
            alphabet=_SECRET_ALPHABET,
            min_size=8,
            max_size=32,
        ).filter(lambda value: value != root)
    )
    nested = root + draw(
        st.text(alphabet=_SECRET_ALPHABET, min_size=1, max_size=8)
    )
    # The alphabet prevents accidental marker text and keeps generated
    # credentials independent of the built-in credential-shaped patterns.
    return [root, nested, sibling]


@st.composite
def redaction_payloads(draw: st.DrawFn) -> tuple[list[str], str]:
    secrets = draw(configured_secret_sets())
    filler = draw(st.text(max_size=80))
    pattern_values = (
        "sk-ant-" + draw(st.text(alphabet=_SECRET_ALPHABET, min_size=10, max_size=20)),
        "pk-lf-" + draw(st.text(alphabet=_SECRET_ALPHABET, min_size=10, max_size=20)),
        "sk-lf-" + draw(st.text(alphabet=_SECRET_ALPHABET, min_size=10, max_size=20)),
        "Bearer " + draw(st.text(alphabet=_SECRET_ALPHABET, min_size=10, max_size=20)),
        "capme.bearer."
        + draw(st.text(alphabet=_SECRET_ALPHABET, min_size=10, max_size=20)),
    )
    payload = "|".join((filler, *secrets, *pattern_values, *secrets, filler))
    return secrets, payload


@given(redaction_payloads())
def test_property_44_redaction_removes_values_and_patterns(
    generated: tuple[list[str], str],
) -> None:
    """Feature: capme-engine, Property 44: Redaction removes every configured secret."""

    secrets, payload = generated
    configure_secrets(secrets)
    redacted = redact(payload)

    assert not any(secret in redacted for secret in secrets)
    assert not any(pattern.search(redacted) for pattern in _REDACTION_PATTERNS)


ORACLE_TYPES = (
    "PBT_INVARIANT",
    "METAMORPHIC",
    "ALLEN_TEMPORAL",
    "RECTANGLE_ALGEBRA",
    "SET_CONTAINMENT",
    "BELNAP_BILATTICE",
    "BOTTLENECK_SEMIRING",
    "MUTATION_GATE",
    "STAGE0_CONTRADICTION",
    "ARBITER_DISPUTE",
    "VANILLA_BASELINE",
    "JEV_EVAL",
)
_COUNTEREXAMPLE_ORACLES = {
    "PBT_INVARIANT",
    "METAMORPHIC",
    "ALLEN_TEMPORAL",
    "RECTANGLE_ALGEBRA",
    "SET_CONTAINMENT",
    "BELNAP_BILATTICE",
    "BOTTLENECK_SEMIRING",
}
_OUTCOMES = (
    "CAUGHT_BUG",
    "PASSED",
    "FALSE_POSITIVE",
    "ARBITER_INVOKED",
    "SPEC_DISPUTE",
)


def _raw_event(
    *,
    event_id: UUID,
    oracle_type: str,
    outcome: str = "PASSED",
    with_counterexample: bool = False,
) -> dict[str, Any]:
    """Return a complete raw event, including every nullable field."""

    counterexample = "shrunk-example" if with_counterexample else None
    tried = 3 if with_counterexample else None
    shrinks = 1 if with_counterexample else None
    event: dict[str, Any] = {
        "event_id": str(event_id),
        "ts_utc": "2024-01-01T00:00:00Z",
        "project_id": "caller-project",
        "task_id": "4.2",
        "task_title": "verification core",
        "tier": 2,
        "stage": 3,
        "oracle_type": oracle_type,
        "mr_class": "INVERTIVE" if oracle_type == "METAMORPHIC" else None,
        "requirement_ids": ["25.1", "25.11"],
        "oracle_name": "P44.redaction" if oracle_type != "VANILLA_BASELINE" else "vanilla",
        "outcome": outcome,
        "counterexample": counterexample,
        "hypothesis_examples_tried": tried,
        "hypothesis_shrink_steps": shrinks,
        "stage_wall_clock_ms": 7,
        "mutation_kill_rate": None,
        "surviving_mutants": None,
        "vanilla_shadow_missed": None,
        "false_positive_reason": None,
        "arbiter_resolution": None,
        "token_cost_usd": None,
        "langfuse_trace_id": None,
        "notes": '{"reason":"generated"}' if oracle_type in {"VANILLA_BASELINE", "JEV_EVAL"} else None,
    }
    if oracle_type == "VANILLA_BASELINE":
        event.update(
            {
                "vanilla_test_count": 2,
                "vanilla_tests_passed": 2,
                "vanilla_tests_failed": 0,
                "vanilla_line_coverage_pct": 80.0,
                "vanilla_branch_coverage_pct": 75.0,
                "vanilla_mutation_kill_rate": 0.9,
                "vanilla_execution_time_ms": 12,
                "vanilla_test_type_breakdown": {
                    "unit": 1,
                    "integration": 1,
                    "example_based": 0,
                },
                "vanilla_cost_usd": None,
                "hardened_pbt_examples_tried": 200,
                "hardened_mutation_kill_rate": 0.95,
                "hardened_execution_time_ms": 20,
                "hardened_cost_usd": None,
                "pre_fix_snapshot": "abc123",
            }
        )
    return event


@st.composite
def valid_event_dicts(draw: st.DrawFn) -> dict[str, Any]:
    oracle_type = draw(st.sampled_from(ORACLE_TYPES))
    outcome = draw(st.sampled_from(_OUTCOMES))
    caught_bug_requires_data = oracle_type in _COUNTEREXAMPLE_ORACLES and outcome == "CAUGHT_BUG"
    return _raw_event(
        event_id=draw(st.uuids(version=4)),
        oracle_type=oracle_type,
        outcome=outcome,
        with_counterexample=caught_bug_requires_data,
    )


def _writer(path: Path) -> VerificationLogWriter:
    return VerificationLogWriter(path)


def _line_events(path: Path) -> list[dict[str, Any]]:
    data = path.read_bytes() if path.exists() else b""
    assert data == b"" or data.endswith(b"\n")
    lines = data.splitlines(keepends=True)
    assert all(line.endswith(b"\n") for line in lines)
    return [json.loads(line.decode("utf-8")) for line in lines]


@given(st.lists(valid_event_dicts(), min_size=1, max_size=8, unique_by=lambda item: item["event_id"]))
def test_property_45_valid_appends_preserve_prefix_and_parse_as_events(
    events: list[dict[str, Any]],
) -> None:
    """Feature: capme-engine, Property 45: Verification_Log append discipline."""

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "verification_log.jsonl"
        writer = _writer(path)
        for event in events:
            before = path.read_bytes() if path.exists() else b""
            result = writer.append(event)
            after = path.read_bytes()
            assert after.startswith(before)
            assert result is not None

        for raw in _line_events(path):
            parse_event(raw)


@given(valid_event_dicts())
def test_property_45_invalid_or_duplicate_append_adds_zero_bytes(
    valid: dict[str, Any],
) -> None:
    """Invalid schema and duplicate identifiers are transactional no-ops."""

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "verification_log.jsonl"
        writer = _writer(path)
        first_result = writer.append(valid)
        assert isinstance(first_result, UUID)
        original = path.read_bytes()

        invalid = dict(valid)
        invalid.pop("oracle_name")
        invalid_result = writer.append(invalid)
        assert not isinstance(invalid_result, UUID)
        assert path.read_bytes() == original

        duplicate_result = writer.append(valid)
        assert not isinstance(duplicate_result, UUID)
        assert path.read_bytes() == original



def _append_in_worker(args: tuple[str, dict[str, Any]]) -> Any:
    path, raw = args
    return _writer(Path(path)).append(raw)


@given(st.lists(valid_event_dicts(), min_size=2, max_size=8, unique_by=lambda item: item["event_id"]))
def test_property_45_concurrent_appends_are_complete_jsonl_records(
    events: list[dict[str, Any]],
) -> None:
    """Concurrent writers append whole records without corrupting existing lines."""

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "verification_log.jsonl"
        context = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(
            max_workers=min(8, len(events)), mp_context=context
        ) as pool:
            results = list(
                pool.map(
                    _append_in_worker,
                    ((str(path), event) for event in events),
                )
            )
        assert all(isinstance(result, UUID) for result in results)
        parsed = _line_events(path)
        assert len(parsed) == len(events)
        for raw in parsed:
            parse_event(raw)


@given(valid_event_dicts())
def test_property_46_verification_event_round_trip(event: dict[str, Any]) -> None:
    """Feature: capme-engine, Property 46: Verification event round-trip."""

    parsed = parse_event(event)
    encoded = to_line(parsed)
    assert encoded.endswith("\n")
    assert parse_event(json.loads(encoded)) == parsed


@st.composite
def gate_status_values(draw: st.DrawFn) -> dict[str, Any]:
    task_ids = draw(
        st.lists(
            st.from_regex(r"[0-9]+\.[0-9]+", fullmatch=True),
            min_size=0,
            max_size=5,
            unique=True,
        )
    )
    statuses = draw(
        st.dictionaries(
            st.sampled_from(task_ids) if task_ids else st.just("4.2"),
            st.fixed_dictionaries(
                {
                    "status": st.sampled_from(
                        ["PASSED", "FAILED", "ARBITRATING", "RERUN", "WAIVED"]
                    ),
                    "ts_utc": st.just("2024-01-01T00:00:00Z"),
                    "failing_oracles": st.lists(st.text(min_size=1, max_size=20), max_size=3),
                    "consecutive_failures": st.integers(min_value=0, max_value=3),
                    "reason": st.one_of(st.none(), st.text(max_size=40)),
                }
            ),
            max_size=5,
        )
    )
    return {"version": 1, "tasks": statuses}


@given(gate_status_values())
def test_gate_status_atomic_json_round_trip_and_replacement(
    value: dict[str, Any],
) -> None:
    """The Gate_Status_File is valid JSON after each atomic replacement."""

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "gate_status.json"
        write_json_atomic(path, value)
        assert read_gate_status(path) == value
        assert json.loads(path.read_text(encoding="utf-8")) == value
        assert not path.with_suffix(path.suffix + ".tmp").exists()

        replacement = {"version": 1, "tasks": {}}
        write_json_atomic(path, replacement)
        assert read_gate_status(path) == replacement
        assert json.loads(path.read_text(encoding="utf-8")) == replacement
        assert not path.with_suffix(path.suffix + ".tmp").exists()


@given(st.sampled_from(["src/capme/foo.py", "tests/unit/test_foo.py"]))
def test_scope_allows_builder_paths(path: str) -> None:
    assert path not in out_of_scope([path], [])


def test_scope_allows_transport_only_with_transport_layer_tag() -> None:
    assert "transport/audio.py" not in out_of_scope(["transport/audio.py"], ["transport-layer"])
    assert "transport/audio.py" in out_of_scope(["transport/audio.py"], [])


@given(
    st.sampled_from(
        [
            "tests/properties/python/4.2/test_task_4_2.py",
            "verification/gate_status.json",
            ".kiro/specs/capme-engine/design.md",
            "src/capme_verification/scope.py",
        ]
    )
)
def test_scope_rejects_locked_or_pipeline_paths_without_exception_tag(path: str) -> None:
    assert path in out_of_scope([path], [])


def test_scope_allows_verification_source_only_with_verification_layer_tag() -> None:
    path = "src/capme_verification/scope.py"
    assert path not in out_of_scope([path], ["verification-layer"])
