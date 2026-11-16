"""Task 34.3 finding: Kiro reports a turn's credits as ``promptTurnSummaries`` in ``turn_completion``.

The mapping read ``usage.credits`` and so never saw them; the Budget_Guard got no Kiro credits and BUDGET_WARNING
could not fire (Req 18.1, 18.2). The shapes below are the ones recorded from ``kiro-cli acp --agent-engine v3``
(acp-spike.md; the live module ``test_live_kiro_muse_session.py`` checks the same against a real child).
"""
from __future__ import annotations

from typing import Any

from capme.agent.backends.kiro import mapping
from capme.agent.budget import KIRO_CREDITS, BudgetGuard
from capme.agent.models import AgentEventKind


def update(meta: dict[str, Any]) -> dict[str, Any]:
    return {"sessionUpdate": "session_info_update", "_meta": {"kiro": meta}}


TURN_COMPLETION = {
    "promptTurnSummaries": [{"unit": "credit", "unitPlural": "credits", "usage": 0.0775730991708126}],
    "elapsedTime": 5253, "status": "success", "kind": "turn_completion",
}
SESSION_USAGE = {"kind": "session_usage", "credits": [{"usage": 0.18, "unit": "credit", "unitPlural": "credits"}]}


def test_turn_completion_gives_the_credits_of_the_turn() -> None:
    kind, payload = mapping.map_update(update(TURN_COMPLETION))
    assert kind is AgentEventKind.USAGE and payload["credits"] == 0.0775730991708126


def test_several_credit_summaries_are_added_and_other_units_ignored() -> None:
    meta = {"kind": "turn_completion", "promptTurnSummaries": [
        {"unit": "credit", "usage": 0.25}, {"unit": "credit", "usage": 0.5}, {"unit": "token", "usage": 99}, "junk",
    ]}
    assert mapping.map_update(update(meta))[1]["credits"] == 0.75


def test_session_usage_is_a_session_total_and_gives_no_turn_credits() -> None:
    kind, payload = mapping.map_update(update(SESSION_USAGE))
    assert kind is AgentEventKind.USAGE and payload["credits"] is None


def test_an_update_without_credits_gives_none() -> None:
    assert mapping.map_update(update({"kind": "turn_completion"}))[1]["credits"] is None
    assert mapping.map_update(update({"kind": "turn_completion", "promptTurnSummaries": [{"unit": "credit"}]}))[1]["credits"] is None


def test_the_mapped_credits_cross_80_percent_of_a_low_budget_once(tmp_path: Any) -> None:
    guard = BudgetGuard(tmp_path / "b.db", {"kiro_credits_per_day": 0.1})
    credits = mapping.map_update(update(TURN_COMPLETION))[1]["credits"]
    assert isinstance(credits, float)
    notice = guard.record_usage("p", KIRO_CREDITS, credits)  # 0.0776 of 0.1 is 77.6%
    assert notice is None
    notice = guard.record_usage("p", KIRO_CREDITS, credits)
    assert notice is not None and notice["code"] == "BUDGET_WARNING"
    assert guard.record_usage("p", KIRO_CREDITS, credits) is None  # once per day
    guard.close()
