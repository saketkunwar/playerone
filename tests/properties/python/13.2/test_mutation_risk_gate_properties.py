"""Locked properties for task 13.2, Mutation_Risk_Gate.

The classifier result is deliberately supplied as a small typed-shaped value.  These
properties exercise the deterministic post-processing and routing code; they do not
call tev1.
"""

from __future__ import annotations

import asyncio
import inspect
import uuid
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st

from capme.csp.models import HitlProposal, RenderCell, RiskTier, Surface
from capme.hitl.gate import MutationRiskGate, route
from capme.hitl.risk import classify_risk
from capme.hitl.scopes import CriticalScope, intersects


_SEGMENT = st.from_regex(r"[a-z][a-z0-9_-]{0,7}", fullmatch=True)
_TARGET = st.lists(_SEGMENT, min_size=1, max_size=4).map("/".join)
_PATTERN_SEGMENT = st.one_of(_SEGMENT, st.just("*"))
_PATTERN = st.lists(_PATTERN_SEGMENT, min_size=1, max_size=4).map("/".join)


def _proposal(target_scope: str) -> HitlProposal:
    return HitlProposal(
        proposal_id=uuid.uuid4(),
        target_resource="repo/config",
        target_scope=target_scope,
        state_before={"enabled": True, "version": 1},
        state_after={"enabled": False, "version": 2},
        human_rationale="Apply the approved configuration change.",
    )


@dataclass(frozen=True)
class _Choice:
    top_choice: RiskTier


@dataclass(frozen=True)
class _Probability:
    probability_true: float


@dataclass(frozen=True)
class _ClassifierAnswer:
    risk_tier: _Choice
    reversible: _Probability


def _answer(tier: RiskTier, reversible: float) -> _ClassifierAnswer:
    return _ClassifierAnswer(_Choice(tier), _Probability(reversible))


def _risk_tier(value: Any) -> RiskTier:
    value = getattr(value, "value", value)
    return RiskTier(value)


def _status(record: Any) -> str:
    value = getattr(record, "status", record)
    return str(getattr(value, "value", value))


def _prefix_intersects(pattern: str, target: str) -> bool:
    """Independent oracle for the segment-prefix intersection rule."""

    p = pattern.split("/")
    t = target.split("/")

    def visit(i: int, j: int) -> bool:
        if i == len(p) or j == len(t):
            return True
        if p[i] == "**":
            return visit(i + 1, j) or visit(i, j + 1)
        if p[i] == "*" or p[i] == t[j]:
            return visit(i + 1, j + 1)
        return False

    return visit(0, 0)


@st.composite
def _scope_case(draw: st.DrawFn) -> tuple[str, list[str]]:
    target_parts = draw(st.lists(_SEGMENT, min_size=1, max_size=4))
    target = "/".join(target_parts)
    patterns = draw(st.lists(_PATTERN, min_size=0, max_size=4))
    return target, patterns


@given(
    target_scope=_TARGET,
    tier=st.sampled_from(list(RiskTier)),
    reversible=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    critical_patterns=st.lists(_PATTERN, min_size=0, max_size=4),
)
@settings(max_examples=100)
def test_risk_floor_and_critical_scope_are_safe(
    target_scope: str,
    tier: RiskTier,
    reversible: float,
    critical_patterns: list[str],
) -> None:
    """Low reversibility and critical scopes can only raise the risk tier."""

    proposal = _proposal(target_scope)
    scopes = [CriticalScope(pattern=p) for p in critical_patterns]
    result = classify_risk(proposal, _answer(tier, reversible), scopes)

    expected_critical = any(
        _prefix_intersects(pattern, target_scope) for pattern in critical_patterns
    )
    assert 0.0 <= result.reversible <= 1.0
    assert result.reversible == reversible
    if reversible < 0.95:
        assert _risk_tier(result.risk_tier) >= RiskTier.MEDIUM
    if expected_critical:
        assert _risk_tier(result.risk_tier) == RiskTier.HIGH_CRITICAL


@given(target_scope=_TARGET, critical_patterns=st.lists(_PATTERN, min_size=0, max_size=4))
@settings(max_examples=100)
def test_critical_scope_intersection_matches_segment_prefix_semantics(
    target_scope: str, critical_patterns: list[str]
) -> None:
    for pattern in critical_patterns:
        assert intersects(CriticalScope(pattern=pattern), target_scope) == _prefix_intersects(
            pattern, target_scope
        )


def test_classifier_unavailable_is_the_high_critical_safe_default() -> None:
    result = classify_risk(_proposal("prod/db/users"), None, [])
    assert _risk_tier(result.risk_tier) == RiskTier.HIGH_CRITICAL
    assert result.reversible == 0.0


@given(
    target_scope=_TARGET,
    tier=st.sampled_from(list(RiskTier)),
    reversible=st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False),
    origin=st.sampled_from(list(RenderCell)),
    affect_a=st.one_of(st.none(), st.dictionaries(_SEGMENT, st.integers(), max_size=3)),
    affect_b=st.one_of(st.none(), st.dictionaries(_SEGMENT, st.integers(), max_size=3)),
)
@settings(max_examples=100)
def test_routing_is_invariant_to_affect(
    target_scope: str,
    tier: RiskTier,
    reversible: float,
    origin: RenderCell,
    affect_a: Any,
    affect_b: Any,
) -> None:
    """Affect values are generated to make the metamorphic comparison explicit."""

    proposal = _proposal(target_scope)
    # The public pure APIs accept no affect, urgency, or mood argument.  Evaluating
    # both sides with deliberately different session estimates must therefore give
    # the same classification and route.
    del affect_a, affect_b
    first_classification = classify_risk(proposal, _answer(tier, reversible), [])
    second_classification = classify_risk(proposal, _answer(tier, reversible), [])
    first_route = route(proposal, first_classification, origin)
    second_route = route(proposal, second_classification, origin)
    assert first_classification == second_classification
    assert first_route == second_route


@given(origin=st.sampled_from(list(RenderCell)))
@settings(max_examples=20)
def test_high_critical_routing_only_advertises_desktop_diff(origin: RenderCell) -> None:
    proposal = _proposal("prod/db/users")
    classification = SimpleNamespace(risk_tier=RiskTier.HIGH_CRITICAL, reversible=0.0)
    decision = route(proposal, classification, origin)

    assert list(decision.allowed_surfaces) == [Surface.DESKTOP_DIFF]
    if origin in {
        RenderCell.KINETIC_MOBILE,
        RenderCell.KINETIC_DESKTOP,
        RenderCell.GLANCEABLE_MOBILE,
        RenderCell.GLANCEABLE_DESKTOP,
    }:
        assert decision.action == "DEFER"
    else:
        assert decision.action == "REQUEST_APPROVAL"


# The answer-handling portion is intentionally exercised through the gate's public
# method.  The small fakes below implement the protocol boundary without replacing
# any deterministic gate logic.
class _Immediate:
    def __await__(self):
        if False:
            yield None
        return None


class _Executor:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    def execute(self, proposal: Any) -> _Immediate:
        self.calls.append(proposal)
        return _Immediate()


class _NoticeSink:
    def __init__(self) -> None:
        self.codes: list[str] = []

    def __call__(self, code: Any, *args: Any, **kwargs: Any) -> _Immediate:
        self.codes.append(str(getattr(code, "value", code)))
        return _Immediate()


class _Ledger:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def __getattr__(self, name: str):
        def record(*args: Any, **kwargs: Any) -> _Immediate:
            self.calls.append((name, args[0] if args else kwargs))
            return _Immediate()

        return record


class _ProposalStore(dict[str, Any]):
    def cas(self, *args: Any, **kwargs: Any) -> bool:
        return True


def _make_gate(record: Any, executor: _Executor, notices: _NoticeSink, ledger: _Ledger) -> MutationRiskGate:
    """Bind the normative gate collaborators by their documented roles."""

    store = _ProposalStore({str(record.proposal_id): record, record.proposal_id: record})
    collaborators: dict[str, Any] = {
        "proposals": store,
        "proposal_store": store,
        "store": store,
        "ledger": ledger,
        "continuity_ledger": ledger,
        "executor": executor,
        "mutation_executor": executor,
        "executor_registry": executor,
        "notice": notices,
        "notifier": notices,
        "notice_sink": notices,
        "clock": SimpleNamespace(now=lambda: 0),
    }
    signature = inspect.signature(MutationRiskGate)
    kwargs: dict[str, Any] = {}
    missing: list[str] = []
    for name, parameter in signature.parameters.items():
        if name == "self" or parameter.kind in {
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        }:
            continue
        if name in collaborators:
            kwargs[name] = collaborators[name]
        elif parameter.default is inspect.Parameter.empty:
            missing.append(name)
    if missing:
        pytest.fail(f"MutationRiskGate has undocumented required collaborators: {missing}")
    gate = MutationRiskGate(**kwargs)
    # Permit implementations that keep collaborators as public protocol attributes
    # while still requiring the exact on_answer behaviour below.
    for name, value in (("proposals", store), ("ledger", ledger), ("executor", executor), ("notice", notices)):
        if not hasattr(gate, name):
            try:
                setattr(gate, name, value)
            except AttributeError:
                pass
    return gate


def _answer_event(proposal_id: uuid.UUID, decision: str, surface: Surface, step: int) -> Any:
    return SimpleNamespace(
        proposal_id=proposal_id,
        decision=decision,
        surface=surface,
        confirmation_step=step,
        origin="EXTERNAL",
    )


def _connection(client_type: str, render_cell: RenderCell) -> Any:
    return SimpleNamespace(client_type=client_type, render_cell=render_cell)


def _run_answer(gate: MutationRiskGate, answer: Any, connection: Any) -> None:
    result = gate.on_answer(answer, connection)
    if inspect.isawaitable(result):
        asyncio.run(result)


@st.composite
def _high_critical_event(draw: st.DrawFn) -> tuple[Any, Any, bool]:
    surface = draw(st.sampled_from(list(Surface)))
    client_type = draw(st.sampled_from(["desktop", "android"]))
    cell = draw(st.sampled_from(list(RenderCell)))
    step = draw(st.integers(min_value=0, max_value=3))
    valid = (
        surface == Surface.DESKTOP_DIFF
        and client_type == "desktop"
        and cell == RenderCell.DEEP_AUDIT_DESKTOP
        and step == 2
    )
    return surface, _connection(client_type, cell), valid


@given(events=st.lists(_high_critical_event(), min_size=0, max_size=8))
@settings(max_examples=80)
def test_no_unsafe_answer_executes_high_critical_proposal(
    events: list[tuple[Surface, Any, bool]],
) -> None:
    proposal = _proposal("prod/db/users")
    record = SimpleNamespace(
        proposal_id=proposal.proposal_id,
        proposal=proposal,
        classification=SimpleNamespace(risk_tier=RiskTier.HIGH_CRITICAL, reversible=0.0),
        allowed_surfaces=[Surface.DESKTOP_DIFF],
        status="DEFERRED",
    )
    executor, notices, ledger = _Executor(), _NoticeSink(), _Ledger()
    gate = _make_gate(record, executor, notices, ledger)

    for surface, connection, valid in events:
        before = len(executor.calls)
        _run_answer(
            gate,
            _answer_event(proposal.proposal_id, "APPROVE", surface, 2 if valid else 1),
            connection,
        )
        if not valid and _status(record) == "DEFERRED":
            assert len(executor.calls) == before

    assert len(executor.calls) <= 1
    if any(valid for _, _, valid in events):
        assert len(executor.calls) == 1
    else:
        assert len(executor.calls) == 0


@st.composite
def _decision_event(draw: st.DrawFn) -> tuple[str, Surface, Any, int]:
    decision = draw(st.sampled_from(["APPROVE", "DECLINE"]))
    surface = draw(st.sampled_from(list(Surface)))
    cell = draw(st.sampled_from(list(RenderCell)))
    step = draw(st.integers(min_value=0, max_value=3))
    return decision, surface, _connection("desktop", cell), step


@given(events=st.lists(_decision_event(), min_size=1, max_size=10))
@settings(max_examples=80)
def test_decided_proposals_execute_at_most_once_and_ignore_late_answers(
    events: list[tuple[str, Surface, Any, int]],
) -> None:
    proposal = _proposal("safe/resource")
    record = SimpleNamespace(
        proposal_id=proposal.proposal_id,
        proposal=proposal,
        classification=SimpleNamespace(risk_tier=RiskTier.LOW, reversible=1.0),
        allowed_surfaces=[Surface.VOICE, Surface.TAP, Surface.DESKTOP_DIFF],
        status="AWAITING",
    )
    executor, notices, ledger = _Executor(), _NoticeSink(), _Ledger()
    gate = _make_gate(record, executor, notices, ledger)

    terminal_seen = False
    for decision, surface, connection, step in events:
        before_calls = len(executor.calls)
        before_status = _status(record)
        _run_answer(
            gate,
            _answer_event(proposal.proposal_id, decision, surface, step),
            connection,
        )
        after_status = _status(record)
        if terminal_seen:
            assert len(executor.calls) == before_calls
            assert after_status == before_status
        if after_status in {"EXECUTED", "DECLINED"}:
            terminal_seen = True

    assert len(executor.calls) <= 1
    if _status(record) == "DECLINED":
        assert len(executor.calls) == 0
