"""Locked Hypothesis harness for task 14.2, Continuity_Ledger.

Property IR (derived from Requirements 14.2, 14.5-14.7, 14.12-14.15,
14.17 and design Properties 28-30):

* P28, terminal-state invariant.  An entry starts PINNED_UNRESOLVED, accepts
  exactly one transition to RESOLVED, SUPERSEDED, or DECLINED, and rejects
  every later or otherwise invalid transition without changing the terminal
  entry.
* P29, idempotent pinning.  Repeating creation for a message_id with any
  deferral reason returns the original entry and leaves one open entry.  The
  entry remains available after a ledger object is recreated for the same L3
  database.
* P30, hydration order.  Hydration contains only PINNED_UNRESOLVED entries,
  puts HIGH_CRITICAL_DEFERRED entries first, and orders each group by creation
  order (the API does not expose created_at as an input, so creation order is
  the generated monotonic proxy).  Entry IDs are unique and are used as the
  documented final tie-breaker by the implementation.

The harness uses only the public ContinuityLedger API from design.md.  It does
not invoke a classifier or a live implementation while being authored.
"""

from __future__ import annotations

import asyncio
import inspect
import tempfile
from collections.abc import Awaitable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from hypothesis import given, settings, strategies as st


# The task's public component is the only implementation import used here.
from capme.ledger.ledger import ContinuityLedger


DEFER_REASONS = (
    "USER_PIN",
    "HIGH_CRITICAL_DEFERRED",
    "APPROVAL_TIMEOUT",
    "GATE_UNAVAILABLE",
)
TERMINAL_STATUSES = ("RESOLVED", "SUPERSEDED", "DECLINED")
INVALID_STATUSES = ("PINNED_UNRESOLVED", "NOT_A_LEDGER_STATUS", "")


@st.composite
def _headlines(draw: st.DrawFn) -> str:
    return draw(
        st.text(
            alphabet=st.characters(
                whitelist_categories=("Lu", "Ll", "Nd"),
                whitelist_characters=" .,:;!?-_",
            ),
            min_size=1,
            max_size=80,
        )
    )


@st.composite
def _defer_reasons(draw: st.DrawFn) -> str:
    return draw(st.sampled_from(DEFER_REASONS))


_TEST_LOOP: asyncio.AbstractEventLoop | None = None


def _run(awaitable: Awaitable[Any]) -> Any:
    """Run one public async ledger operation on the harness session loop."""

    global _TEST_LOOP
    if _TEST_LOOP is None:
        _TEST_LOOP = asyncio.new_event_loop()
    return _TEST_LOOP.run_until_complete(awaitable)


def _normalise(value: Any) -> Any:
    """Make enum, UUID, and datetime values comparable across model types."""

    if hasattr(value, "value"):
        value = value.value
    if isinstance(value, UUID):
        return str(value)
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return value


def _entry_object(value: Any) -> Any:
    """Unwrap the documented ExistingEntry result when an implementation wraps it."""

    if value is None:
        return value
    fields = ("entry_id", "message_id", "proposal_id", "bluf_headline", "status")
    if any(hasattr(value, field) or (isinstance(value, Mapping) and field in value) for field in fields):
        return value
    for name in ("entry", "value", "existing"):
        nested = getattr(value, name, None)
        if nested is not None:
            return nested
    return value


def _field(entry: Any, name: str) -> Any:
    entry = _entry_object(entry)
    if isinstance(entry, Mapping):
        return entry[name]
    return getattr(entry, name)


def _entry_snapshot(entry: Any) -> tuple[tuple[str, Any], ...]:
    """Snapshot all Requirement 14.1 fields for byte-identity comparisons."""

    return tuple(
        (name, _normalise(_field(entry, name)))
        for name in (
            "entry_id",
            "message_id",
            "proposal_id",
            "bluf_headline",
            "csp_ref",
            "status",
            "defer_reason",
            "voice_note_transcript",
            "created_at",
            "resolved_at",
        )
    )


def _is_rejected(result: Any) -> bool:
    return type(result).__name__ == "TransitionRejected"


def _construct_ledger(db_path: Path) -> Any:
    """Construct the ledger using its documented path/db constructor variant.

    The design specifies the class methods but intentionally leaves dependency
    injection to the implementation.  This small adapter keeps the locked
    assertions independent of whether the builder names the path argument
    ``db_path`` or ``path``.
    """

    signature = inspect.signature(ContinuityLedger)
    parameters = signature.parameters
    path_value = str(db_path)

    for name in ("db_path", "database_path", "path", "filename"):
        parameter = parameters.get(name)
        if parameter is not None:
            return ContinuityLedger(**{name: path_value})

    if not parameters or all(
        parameter.kind
        in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        or parameter.default is not inspect.Parameter.empty
        for parameter in parameters.values()
    ):
        return ContinuityLedger()

    # The positional form is the natural equivalent of the documented L3
    # database path and gives a useful failure if a builder chose another
    # required dependency.
    return ContinuityLedger(path_value)


def _make_ledger(db_path: Path) -> Any:
    ledger = _construct_ledger(db_path)
    for name in ("initialize", "init", "create_schema", "ensure_schema"):
        method = getattr(ledger, name, None)
        if method is not None:
            result = method()
            if inspect.isawaitable(result):
                _run(result)
            break
    return ledger


def _close_ledger(ledger: Any) -> None:
    for name in ("close", "shutdown"):
        method = getattr(ledger, name, None)
        if method is not None:
            result = method()
            if inspect.isawaitable(result):
                _run(result)
            return


@contextmanager
def _fresh_db_path() -> Iterator[Path]:
    """Yield an L3 database path in a new directory for one Hypothesis example.

    pytest's function-scoped ``tmp_path`` is shared by every example of a
    ``@given`` test (and Hypothesis rejects it with the function_scoped_fixture
    health check), so each example creates and removes its own directory.
    """

    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory) / "capme_l3.db"


def _create(ledger: Any, *, message_id: UUID, headline: str, reason: str, **overrides: Any) -> Any:
    arguments: dict[str, Any] = {
        "message_id": message_id,
        "proposal_id": None,
        "bluf_headline": headline,
        "csp_ref": "csp:test",
        "defer_reason": reason,
    }
    arguments.update(overrides)
    return _run(ledger.create(**arguments))


@pytest.mark.property
@settings(max_examples=30, deadline=None)
@given(
    later_requests=st.lists(
        st.one_of(st.sampled_from(TERMINAL_STATUSES), st.sampled_from(INVALID_STATUSES)),
        min_size=1,
        max_size=10,
    ),
    headline=_headlines(),
    reason=_defer_reasons(),
)
def test_property_28_terminal_state_invariant(
    later_requests: list[str],
    headline: str,
    reason: str,
) -> None:
    """P28: only one valid transition is possible, and terminal states stick."""

    with _fresh_db_path() as db_path:
        ledger = _make_ledger(db_path)
        try:
            _check_property_28(ledger, later_requests, headline, reason)
        finally:
            _close_ledger(ledger)


def _check_property_28(
    ledger: Any,
    later_requests: list[str],
    headline: str,
    reason: str,
) -> None:
    message_id = UUID("00000000-0000-4000-8000-000000000001")
    created = _entry_object(
        _create(ledger, message_id=message_id, headline=headline, reason=reason)
    )

    # A request that names the open state is never a transition.  The valid
    # transition immediately after it proves the entry remained open.
    invalid_open = _run(ledger.transition(_field(created, "entry_id"), "PINNED_UNRESOLVED"))
    assert _is_rejected(invalid_open)
    first = _entry_object(ledger.transition(_field(created, "entry_id"), "RESOLVED"))
    first = _run(first) if inspect.isawaitable(first) else first
    first_snapshot = _entry_snapshot(first)
    assert _normalise(_field(first, "status")) == "RESOLVED"
    assert _field(first, "resolved_at") is not None

    # All requests after the first terminal transition must be rejected.  The
    # returned terminal result is retained as the public byte-identity oracle.
    for requested_status in later_requests:
        result = _run(ledger.transition(_field(created, "entry_id"), requested_status))
        assert _is_rejected(result)

    # A terminal entry is no longer returned as an unresolved hydration row.
    hydrated = _run(ledger.unresolved_for_hydration())
    assert all(_field(entry, "entry_id") != _field(created, "entry_id") for entry in hydrated)
    assert first_snapshot[5] == ("status", "RESOLVED")
    assert first_snapshot[9][0] == "resolved_at"


@pytest.mark.property
@settings(max_examples=30, deadline=None)
@given(
    repeated_reasons=st.lists(_defer_reasons(), min_size=1, max_size=8),
    first_headline=_headlines(),
    repeated_headlines=st.lists(_headlines(), min_size=1, max_size=8),
)
def test_property_29_pinning_is_idempotent_per_message_id(
    repeated_reasons: list[str],
    first_headline: str,
    repeated_headlines: list[str],
) -> None:
    """P29: repeated pin/deferral requests return one unchanged open entry."""

    with _fresh_db_path() as ledger_path:
        message_id = UUID("00000000-0000-4000-8000-000000000002")
        ledger = _make_ledger(ledger_path)
        try:
            expected = _check_property_29(
                ledger, message_id, repeated_reasons, first_headline, repeated_headlines
            )
        finally:
            _close_ledger(ledger)

        # Req 14.12: the open entry survives a backend/ledger object restart.
        restarted = _make_ledger(ledger_path)
        try:
            restored = _run(restarted.find_open_by_message(message_id))
            assert restored is not None
            assert _entry_snapshot(restored) == expected
        finally:
            _close_ledger(restarted)


def _check_property_29(
    ledger: Any,
    message_id: UUID,
    repeated_reasons: list[str],
    first_headline: str,
    repeated_headlines: list[str],
) -> tuple[tuple[str, Any], ...]:
    first = _entry_object(
        _create(
            ledger,
            message_id=message_id,
            headline=first_headline,
            reason=repeated_reasons[0],
        )
    )
    expected = _entry_snapshot(first)

    for index, reason in enumerate(repeated_reasons):
        repeated = _entry_object(
            _create(
                ledger,
                message_id=message_id,
                headline=repeated_headlines[index % len(repeated_headlines)],
                reason=reason,
                proposal_id=UUID("00000000-0000-4000-8000-000000000003"),
                csp_ref="a-different-csp",
                voice_note_transcript="a different memo",
            )
        )
        assert _entry_snapshot(repeated) == expected

    found = _run(ledger.find_open_by_message(message_id))
    assert found is not None
    assert _entry_snapshot(found) == expected
    assert _normalise(_field(found, "status")) == "PINNED_UNRESOLVED"
    return expected


@pytest.mark.property
@settings(max_examples=25, deadline=None)
@given(
    records=st.lists(
        st.tuples(_defer_reasons(), st.booleans(), _headlines()),
        min_size=1,
        max_size=18,
        unique_by=lambda item: (item[0], item[1], item[2]),
    )
)
def test_property_30_hydration_filters_and_orders_entries(
    records: list[tuple[str, bool, str]],
) -> None:
    """P30: hydration returns unresolved entries in the required priority order."""

    with _fresh_db_path() as db_path:
        ledger = _make_ledger(db_path)
        try:
            _check_property_30(ledger, records)
        finally:
            _close_ledger(ledger)


def _check_property_30(ledger: Any, records: list[tuple[str, bool, str]]) -> None:
    created: list[tuple[Any, str, bool, int]] = []

    for index, (reason, should_resolve, headline) in enumerate(records):
        message_id = UUID(int=index + 100, version=4)
        entry = _entry_object(
            _create(ledger, message_id=message_id, headline=headline, reason=reason)
        )
        if should_resolve:
            transition = _run(
                ledger.transition(_field(entry, "entry_id"), TERMINAL_STATUSES[index % len(TERMINAL_STATUSES)])
            )
            assert not _is_rejected(transition)
        else:
            created.append((entry, reason, should_resolve, index))

    hydrated = _run(ledger.unresolved_for_hydration())
    expected = sorted(
        created,
        key=lambda item: (
            item[1] != "HIGH_CRITICAL_DEFERRED",
            item[3],
            str(_field(item[0], "entry_id")),
        ),
    )

    assert [
        str(_field(entry, "entry_id")) for entry in hydrated
    ] == [str(_field(item[0], "entry_id")) for item in expected]
    assert all(
        _normalise(_field(entry, "status")) == "PINNED_UNRESOLVED"
        for entry in hydrated
    )
    assert all(
        _normalise(_field(entry, "defer_reason")) == "HIGH_CRITICAL_DEFERRED"
        for entry in hydrated[: sum(item[1] == "HIGH_CRITICAL_DEFERRED" for item in expected)]
    )
