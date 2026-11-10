from __future__ import annotations

import asyncio
from typing import Any

from capme.affect.combine import (
    TextAffect,
    classify_text_affect,
    effective_affect,
    text_affect_questions,
    text_affect_state,
)
from capme.csp.models import AffectEstimate
from capme.jev import callsites
from capme.jev.client import JevBoolResult, JevChoiceResult, JevQuestion, JevResult


def _ok(reask: float, stance: str) -> dict[str, JevResult]:
    return {
        "is_semantic_reask": JevBoolResult(probability_true=reask, confidence=0.9, model_version="fake"),
        "message_stance": JevChoiceResult(
            top_choice=stance,
            probabilities={stance: 1.0},
            confidence=0.9,
            model_version="fake",
        ),
    }


def _run(results: dict[str, JevResult], seen: list[Any] | None = None, **kw: Any) -> TextAffect | None:
    async def fake(site: str, state: Any, questions: dict[str, JevQuestion]) -> dict[str, JevResult]:
        if seen is not None:
            seen.append((site, state, questions))
        return results

    return asyncio.run(classify_text_affect("new", kw.get("prev", []), call=fake))


def test_batched_call_uses_one_site_two_questions_and_last_three_inputs() -> None:
    seen: list[Any] = []
    out = _run(_ok(0.8, "VENTING"), seen, prev=["a", "b", "c", "d"])
    assert out == TextAffect(0.8, "VENTING")
    assert len(seen) == 1
    site, state, questions = seen[0]
    assert site == "text_affect"
    assert state == {"text": "new", "previous_user_inputs": ["b", "c", "d"]}
    assert set(questions) == {"is_semantic_reask", "message_stance"}
    assert state == text_affect_state("new", ["a", "b", "c", "d"])
    assert set(text_affect_questions()) == set(questions)


def test_safe_default_results_give_none() -> None:
    defaults = {n: callsites.site_definition("text_affect").default_for(n) for n in text_affect_questions()}
    assert _run(defaults) is None


def test_unknown_stance_gives_none() -> None:
    assert _run(_ok(0.1, "BOGUS")) is None


def test_missing_result_gives_none() -> None:
    assert _run({}) is None


def test_reask_threshold_and_cap() -> None:
    phone = AffectEstimate(
        arousal_phys=0.2, frustration_ui=0.9, urgency_task=0.9, fatigue_cog=0.3, confidence=0.7, updated_at=10
    )
    got = effective_affect(phone, TextAffect(0.75, "DECIDING"), 99)
    assert got is not None
    assert got.frustration_ui == 1.0 and got.urgency_task == 1.0 and got.updated_at == 10
    below = effective_affect(phone, TextAffect(0.7499, "ASKING"), 99)
    assert below == phone
