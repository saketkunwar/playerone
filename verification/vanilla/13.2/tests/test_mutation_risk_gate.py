"""Conventional tests for task 13.2: Mutation_Risk_Gate (Req 13.1-13.7, 13.9, 13.10, 13.14-13.19, 16.15)."""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import pytest

from capme.csp.models import HitlProposal, RenderCell, RiskTier, Surface
from capme.hitl.executor import ExecutionResult, ExecutorRegistry, RecordOnlyExecutor
from capme.hitl.gate import (
    DeferReason,
    MutationRiskGate,
    ProposalStatus,
    renders_visual,
    route,
)
from capme.hitl.risk import RiskClassification, classify_risk
from capme.hitl.scopes import CriticalScope, intersects


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def proposal(scope: str = "dev/app/config", resource: str = "dev/app") -> HitlProposal:
    return HitlProposal(
        target_resource=resource,
        target_scope=scope,
        state_before={"a": 1},
        state_after={"a": 2},
        human_rationale="because",
    )


def answers(tier: str, rev: float) -> Any:
    return SimpleNamespace(
        risk_tier=SimpleNamespace(top_choice=tier),
        reversible=SimpleNamespace(probability_true=rev),
    )


# ---------- scopes ----------


@pytest.mark.parametrize(
    "pattern,target,expected",
    [
        ("prod/**", "prod/db/users", True),
        ("prod/**", "dev/db", False),
        ("prod/db", "prod/db", True),  # EQ
        ("prod/db", "prod/db/users", True),  # target inside
        ("prod/db/users", "prod/db", True),  # target contains critical region
        ("prod/db", "prod/cache", False),
        ("*/billing/**", "eu/billing/x", True),
        ("*/billing/**", "billing/x", False),
        ("*", "anything", True),
        ("prod", "Prod", False),  # case-sensitive
        ("**", "a/b/c", True),
        ("a/**/z", "a/b/c/z", True),
        ("a/**/z", "a/z", True),
        ("a/**/z", "b/x", False),
    ],
)
def test_intersects(pattern: str, target: str, expected: bool) -> None:
    assert intersects(CriticalScope(pattern), target) is expected


@pytest.mark.parametrize("bad", ["", "a//b", "a/../b", "..", "/a"])
def test_scope_pattern_validation(bad: str) -> None:
    with pytest.raises(ValueError):
        CriticalScope(bad)


@pytest.mark.parametrize("bad", ["", "a//b", "a/../b"])
def test_target_validation(bad: str) -> None:
    with pytest.raises(ValueError):
        intersects(CriticalScope("a"), bad)


# ---------- classify_risk ----------


def test_classify_passes_through_tier_and_reversible() -> None:
    c = classify_risk(proposal(), answers("LOW", 0.99), [])
    assert c.risk_tier == RiskTier.LOW
    assert c.reversible == pytest.approx(0.99)


def test_classify_low_reversibility_raises_to_medium() -> None:
    assert classify_risk(proposal(), answers("NONE", 0.5), []).risk_tier == RiskTier.MEDIUM
    assert classify_risk(proposal(), answers("LOW", 0.9499), []).risk_tier == RiskTier.MEDIUM


def test_classify_reversible_at_threshold_not_raised() -> None:
    assert classify_risk(proposal(), answers("LOW", 0.95), []).risk_tier == RiskTier.LOW


def test_classify_low_reversibility_keeps_higher_tier() -> None:
    assert classify_risk(proposal(), answers("HIGH_CRITICAL", 0.1), []).risk_tier == RiskTier.HIGH_CRITICAL


def test_classify_critical_scope_forces_high() -> None:
    c = classify_risk(proposal("prod/db"), answers("NONE", 1.0), [CriticalScope("prod/**")])
    assert c.risk_tier == RiskTier.HIGH_CRITICAL


def test_classify_non_intersecting_scope_unchanged() -> None:
    c = classify_risk(proposal("dev/db"), answers("NONE", 1.0), [CriticalScope("prod/**")])
    assert c.risk_tier == RiskTier.NONE


def test_classify_unavailable_is_high_critical() -> None:
    c = classify_risk(proposal(), None, [])
    assert c.risk_tier == RiskTier.HIGH_CRITICAL
    assert c.reversible == 0.0


def test_classify_is_deterministic() -> None:
    p = proposal()
    a = classify_risk(p, answers("LOW", 0.97), [])
    b = classify_risk(p, answers("LOW", 0.97), [])
    assert a == b


def test_classify_signature_has_no_affect_input() -> None:
    names = set(inspect.signature(classify_risk).parameters)
    assert names == {"p", "ans", "scopes"}
    assert set(inspect.signature(route).parameters) == {"p", "c", "origin_cell"}


def test_classification_rejects_out_of_range_reversible() -> None:
    with pytest.raises(ValueError):
        RiskClassification(risk_tier=RiskTier.LOW, reversible=1.5)


# ---------- route ----------


def cls(tier: RiskTier) -> RiskClassification:
    return RiskClassification(risk_tier=tier, reversible=1.0)


def test_route_none_executes_now_without_surfaces() -> None:
    d = route(proposal(), cls(RiskTier.NONE), RenderCell.KINETIC_MOBILE)
    assert d.action == "EXECUTE_NOW"
    assert d.allowed_surfaces == []


@pytest.mark.parametrize("tier", [RiskTier.LOW, RiskTier.MEDIUM])
def test_route_low_medium_surfaces(tier: RiskTier) -> None:
    d = route(proposal(), cls(tier), RenderCell.DEEP_AUDIT_DESKTOP)
    assert d.action == "REQUEST_APPROVAL"
    assert d.allowed_surfaces == [Surface.VOICE, Surface.TAP, Surface.DESKTOP_DIFF]
    assert d.double_confirm_on_voice is (tier == RiskTier.MEDIUM)


@pytest.mark.parametrize(
    "cell",
    [
        RenderCell.KINETIC_MOBILE,
        RenderCell.KINETIC_DESKTOP,
        RenderCell.GLANCEABLE_MOBILE,
        RenderCell.GLANCEABLE_DESKTOP,
    ],
)
def test_route_high_from_heads_down_cell_defers(cell: RenderCell) -> None:
    d = route(proposal(), cls(RiskTier.HIGH_CRITICAL), cell)
    assert d.action == "DEFER"
    assert d.defer_reason == DeferReason.HIGH_CRITICAL_DEFERRED
    assert d.allowed_surfaces == [Surface.DESKTOP_DIFF]
    assert d.speak


@pytest.mark.parametrize("cell", [RenderCell.DEEP_AUDIT_MOBILE, RenderCell.DEEP_AUDIT_DESKTOP])
def test_route_high_from_deep_audit_requests_approval(cell: RenderCell) -> None:
    d = route(proposal(), cls(RiskTier.HIGH_CRITICAL), cell)
    assert d.action == "REQUEST_APPROVAL"
    assert d.allowed_surfaces == [Surface.DESKTOP_DIFF]
    assert d.double_confirm_on_voice is False


def test_route_same_tier_same_result_for_repeated_calls() -> None:
    p = proposal()
    c = cls(RiskTier.MEDIUM)
    assert route(p, c, RenderCell.KINETIC_MOBILE) == route(p, c, RenderCell.KINETIC_MOBILE)


def test_renders_visual() -> None:
    assert not renders_visual(RenderCell.KINETIC_MOBILE)
    assert not renders_visual(RenderCell.KINETIC_DESKTOP)
    assert renders_visual(RenderCell.GLANCEABLE_MOBILE)
    assert renders_visual(RenderCell.DEEP_AUDIT_DESKTOP)


# ---------- gate on_answer ----------


class Proposals(dict):  # type: ignore[type-arg]
    pass


class Ledger:
    def __init__(self) -> None:
        self.declined: list[Any] = []
        self.deferred: list[tuple[Any, Any]] = []

    def decline_or_create(self, p: Any) -> None:
        self.declined.append(p)

    def defer(self, p: Any, reason: Any) -> None:
        self.deferred.append((p, reason))


class Exec:
    def __init__(self) -> None:
        self.calls: list[Any] = []

    async def execute(self, p: Any) -> ExecutionResult:
        self.calls.append(p)
        return ExecutionResult(ok=True)


@dataclass
class Env:
    gate: MutationRiskGate
    ledger: Ledger
    exec: Exec
    notices: list[str]
    record: Any


def make(tier: RiskTier, status: ProposalStatus = ProposalStatus.AWAITING) -> Env:
    p = proposal()
    surfaces = route(p, cls(tier), RenderCell.DEEP_AUDIT_DESKTOP).allowed_surfaces
    record = SimpleNamespace(
        proposal=p, classification=cls(tier), allowed_surfaces=surfaces, status=status
    )
    proposals = Proposals({p.proposal_id: record})
    ledger, ex, notices = Ledger(), Exec(), []
    gate = MutationRiskGate(proposals, ledger, ex, lambda code, text: notices.append(code))
    return Env(gate, ledger, ex, notices, record)


def answer(env: Env, surface: Surface, decision: str = "APPROVE", step: int | None = None,
           origin: str | None = None) -> Any:
    return SimpleNamespace(
        proposal_id=env.record.proposal.proposal_id,
        decision=decision,
        surface=surface,
        confirmation_step=step,
        origin=origin,
    )


def conn(cell: RenderCell, client: str = "desktop") -> Any:
    return SimpleNamespace(client_type=client, render_cell=cell)


DESK = conn(RenderCell.DEEP_AUDIT_DESKTOP)


def test_high_approve_valid_executes() -> None:
    env = make(RiskTier.HIGH_CRITICAL, ProposalStatus.DEFERRED)
    run(env.gate.on_answer(answer(env, Surface.DESKTOP_DIFF, step=2), DESK))
    assert len(env.exec.calls) == 1
    assert env.record.status == ProposalStatus.EXECUTED


@pytest.mark.parametrize(
    "surface,c,step",
    [
        (Surface.DESKTOP_DIFF, DESK, 1),  # missing second confirmation
        (Surface.DESKTOP_DIFF, DESK, None),
        (Surface.DESKTOP_DIFF, conn(RenderCell.KINETIC_DESKTOP), 2),  # wrong cell
        (Surface.DESKTOP_DIFF, conn(RenderCell.DEEP_AUDIT_MOBILE, "android"), 2),  # wrong client
        (Surface.DESKTOP_DIFF, conn(RenderCell.DEEP_AUDIT_DESKTOP, "android"), 2),
        (Surface.TAP, DESK, 2),
        (Surface.VOICE, DESK, 2),
    ],
)
def test_high_invalid_approval_rejected_and_stays_deferred(surface: Surface, c: Any, step: Any) -> None:
    env = make(RiskTier.HIGH_CRITICAL, ProposalStatus.DEFERRED)
    run(env.gate.on_answer(answer(env, surface, step=step), c))
    assert env.exec.calls == []
    assert "HITL_APPROVAL_REJECTED" in env.notices
    assert env.record.status == ProposalStatus.DEFERRED
    assert env.ledger.deferred  # kept in the ledger


def test_high_repeated_voice_and_tap_never_execute() -> None:
    env = make(RiskTier.HIGH_CRITICAL, ProposalStatus.DEFERRED)
    for _ in range(5):
        run(env.gate.on_answer(answer(env, Surface.VOICE, origin="INTERNAL_VOICE"), DESK))
        run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert env.exec.calls == []
    assert env.record.status == ProposalStatus.DEFERRED


def test_none_surfaces_empty_so_answer_rejected() -> None:
    env = make(RiskTier.NONE)
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert env.exec.calls == []


@pytest.mark.parametrize("tier", [RiskTier.LOW, RiskTier.MEDIUM])
@pytest.mark.parametrize("surface", [Surface.TAP, Surface.DESKTOP_DIFF])
def test_low_medium_tap_or_diff_from_visual_cell_executes(tier: RiskTier, surface: Surface) -> None:
    env = make(tier)
    run(env.gate.on_answer(answer(env, surface), conn(RenderCell.GLANCEABLE_MOBILE, "android")))
    assert len(env.exec.calls) == 1
    assert env.record.status == ProposalStatus.EXECUTED


def test_low_tap_from_kinetic_cell_not_executed() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.TAP), conn(RenderCell.KINETIC_MOBILE, "android")))
    assert env.exec.calls == []


def test_low_voice_from_backend_executes() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.VOICE, origin="INTERNAL_VOICE"), DESK))
    assert len(env.exec.calls) == 1


def test_voice_from_client_rejected() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.VOICE, origin="CLIENT"), DESK))
    assert env.exec.calls == []
    assert "HITL_APPROVAL_REJECTED" in env.notices


def test_medium_voice_without_dialogue_not_executed() -> None:
    env = make(RiskTier.MEDIUM)
    run(env.gate.on_answer(answer(env, Surface.VOICE, origin="INTERNAL_VOICE"), DESK))
    assert env.exec.calls == []


def test_decline_cancels_and_writes_ledger() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.TAP, decision="DECLINE"), DESK))
    assert env.record.status == ProposalStatus.DECLINED
    assert env.ledger.declined == [env.record.proposal]
    assert env.exec.calls == []


@pytest.mark.parametrize("status", [ProposalStatus.EXECUTED, ProposalStatus.DECLINED])
def test_answer_after_decided_discarded_with_notice(status: ProposalStatus) -> None:
    env = make(RiskTier.LOW, status)
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert env.exec.calls == []
    assert env.notices == ["HITL_ALREADY_DECIDED"]
    assert env.record.status == status


def test_double_approve_executes_once() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert len(env.exec.calls) == 1
    assert env.notices == ["HITL_ALREADY_DECIDED"]


def test_decline_after_execute_noticed() -> None:
    env = make(RiskTier.LOW)
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    run(env.gate.on_answer(answer(env, Surface.TAP, decision="DECLINE"), DESK))
    assert env.record.status == ProposalStatus.EXECUTED
    assert env.ledger.declined == []


def test_concurrent_approvals_execute_once() -> None:
    env = make(RiskTier.LOW)

    async def both() -> None:
        await asyncio.gather(
            env.gate.on_answer(answer(env, Surface.TAP), DESK),
            env.gate.on_answer(answer(env, Surface.TAP), DESK),
        )

    run(both())
    assert len(env.exec.calls) == 1


def test_executor_failure_returns_to_deferred() -> None:
    env = make(RiskTier.LOW)

    async def boom(p: Any) -> None:
        raise RuntimeError("x")

    env.gate.executor = SimpleNamespace(execute=boom)
    with pytest.raises(RuntimeError):
        run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert env.record.status == ProposalStatus.DEFERRED


def test_unknown_proposal_ignored() -> None:
    env = make(RiskTier.LOW)
    env.gate.proposals.clear()
    run(env.gate.on_answer(answer(env, Surface.TAP), DESK))
    assert env.exec.calls == []


# ---------- deadline ----------


def test_deadline_defers_awaiting_with_timeout_reason() -> None:
    env = make(RiskTier.MEDIUM)
    run(env.gate.on_deadline(env.record.proposal.proposal_id))
    assert env.record.status == ProposalStatus.DEFERRED
    assert env.ledger.deferred == [(env.record.proposal, DeferReason.APPROVAL_TIMEOUT)]
    assert env.exec.calls == []


@pytest.mark.parametrize(
    "status", [ProposalStatus.EXECUTED, ProposalStatus.DECLINED, ProposalStatus.DEFERRED]
)
def test_deadline_noop_when_not_awaiting(status: ProposalStatus) -> None:
    env = make(RiskTier.MEDIUM, status)
    run(env.gate.on_deadline(env.record.proposal.proposal_id))
    assert env.record.status == status
    assert env.ledger.deferred == []


def test_deadline_unknown_proposal_noop() -> None:
    env = make(RiskTier.MEDIUM)
    run(env.gate.on_deadline("missing"))


# ---------- executor ----------


class Tag:
    def __init__(self, name: str) -> None:
        self.name = name

    async def execute(self, p: HitlProposal) -> ExecutionResult:
        return ExecutionResult(ok=True, detail=self.name)


def test_registry_longest_prefix_wins() -> None:
    reg = ExecutorRegistry()
    reg.register("prod", Tag("short"))
    reg.register("prod/db", Tag("long"))
    result = run(reg.execute(proposal(resource="prod/db/users")))
    assert result.detail == "long"
    assert run(reg.execute(proposal(resource="prod/cache"))).detail == "short"


def test_registry_no_match_not_ok() -> None:
    reg = ExecutorRegistry()
    reg.register("prod", Tag("x"))
    assert run(reg.execute(proposal(resource="dev/x"))).ok is False


def test_record_only_executor_records() -> None:
    sunk: list[HitlProposal] = []
    ex = RecordOnlyExecutor(sink=sunk.append)
    p = proposal()
    assert run(ex.execute(p)).ok is True
    assert ex.records == [p]
    assert sunk == [p]
