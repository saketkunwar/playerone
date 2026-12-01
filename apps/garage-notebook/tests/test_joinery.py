"""The joinery profile and the rules-only reading of the mallet and gada demos."""

from __future__ import annotations

import pytest

from notebook import demo, parse
from notebook.eval import metrics, run
from notebook.profiles import Profile, registry


@pytest.fixture(scope="module")
def profile() -> Profile:
    return registry.get("joinery")


def test_the_profile_is_built_in_and_has_choice_variables(profile: Profile) -> None:
    assert registry.is_built_in("joinery")
    kinds = {v.id: v.kind for v in profile.variables}
    assert kinds["finish_type"] == kinds["head_wood"] == kinds["joint_type"] == "choice"
    assert kinds["grit"] == "parameter" and kinds["weight_g"] == "measurement"


def test_woodworking_changed_only_by_the_version_and_open_fields() -> None:
    """Version 2 turned open_fields on. Undo those two things and the original hash comes back."""
    current = registry.get("woodworking")
    assert current.version == 2 and current.open_fields is True
    original = current.model_copy(update={"version": 1, "open_fields": False})
    assert original.content_hash() == "b2680e48fa1cd1cca7c5a48c54b2cf8bcb46fcbee02d2a749f807933e2d4be86"


@pytest.mark.parametrize(
    "text,changes,measurements",
    [
        ("Run 1: Picked sissoo for the mallet head, moisture reads 14 percent.",
         [("head_wood", None, "sissoo")], [("moisture_pct", 14.0)]),
        ("Run 6: Sanded from 120 to 220 grit, smoothness now 8, weight is 590 grams.",
         [("grit", 120.0, 220.0)], [("smoothness", 8.0), ("weight_g", 590.0)]),
        ("Run 11: Went from 2 clamps to 1 clamp, moisture reads 12 percent.",
         [("clamp_count", 2.0, 1.0)], [("moisture_pct", 12.0)]),
        ("Run 14: Put on two coats, smoothness reads 9.", [("finish_coats", None, 2.0)], [("smoothness", 9.0)]),
        ("Run 23: Weight is 580 grams, balance point is fourteen point five centimetres from the grip, strike score is nine.",
         [], [("weight_g", 580.0), ("balance_cm", 14.5), ("strike_score", 9.0)]),
        ("Run 2: Rough turned at 600 rpm, weight is 2400 grams.", [("lathe_rpm", None, 600.0)], [("weight_g", 2400.0)]),
    ],
)
def test_rules_read_the_plain_phrasings(profile: Profile, text: str, changes: list[tuple[str, float | None, float | None]], measurements: list[tuple[str, float]]) -> None:
    narration = parse.parse_narration(text, profile)
    assert narration is not None
    assert [(c.predicate, c.old_value, c.new_value) for c in narration.changes] == changes
    assert sorted((m.predicate, m.value) for m in narration.measurements) == sorted(measurements)


@pytest.mark.parametrize(
    "text",
    [
        "Run 9: Went back to the wedged tenon, strike score is 6.",
        "Run 20: Strike score fell to 4 because the wedge split the tenon.",
        "Run 10: Checked again, smoothness is actually 8, I misread it.",
        "Run 19: Went back to sissoo for the body.",
    ],
)
def test_rules_do_not_invent_what_they_cannot_read(profile: Profile, text: str) -> None:
    narration = parse.parse_narration(text, profile)
    assert narration is not None
    assert not [c for c in narration.changes if c.predicate in ("joint_type", "body_wood")]


def test_the_rules_only_baseline_never_gets_a_value_wrong() -> None:
    for name in ("dev", "heldout"):
        totals = metrics.total(run.score_corpus(run.load_cases(name), registry.get("joinery"), run.rules_extractor))
        assert totals.wrong == 0 and totals.spurious == 0, name
    for demo_id in run.DEMO_IDS:
        result = run.score_demo(demo_id, registry.get("joinery"))
        assert result.items.wrong == 0 and result.items.spurious == 0
        assert result.earcons.false_conflicts == []
        assert result.rejected_runs == []


def test_the_engine_agrees_with_the_hand_written_conflicts_except_one_gap() -> None:
    mallet = run.score_demo("joinery-mallet", registry.get("joinery"))
    assert mallet.earcons.matched == mallet.earcons.runs == 24
    gada = run.score_demo("joinery-gada", registry.get("joinery"))
    # Gada run 11 says "Applied oil, 2 coats". The rules miss "2 coats", so they see one change, not two.
    assert gada.earcons.missed_conflicts == [11]


def test_a_real_choice_conflict_and_a_fit_conflict_are_found_by_the_engine() -> None:
    import asyncio

    from capme.csp.models import CSP

    from notebook import csp_builder, service
    from notebook.state import state_from_spans

    async def headlines(demo_id: str) -> dict[int, str]:
        profile = registry.get("joinery")
        out: dict[int, str] = {}
        csps: list[CSP] = []
        texts: dict[int, str] = {}
        for i, text in enumerate(service.load_demo_narrations(demo_id), 1):
            spans = [s for c in csps for s in c.provenance_ledger]
            csp = csp_builder.build_csp_from_narration(text, profile, state_from_spans(spans, profile, texts))
            csps.append(csp)
            texts[i] = text
            out[i] = csp.spoken_projection.bluf_headline
        return out

    mallet = asyncio.run(headlines("joinery-mallet"))
    assert "handle was oak after run 18, but run 19 says it was sissoo before the change" in mallet[19]
    gada = asyncio.run(headlines("joinery-gada"))
    assert "sanding went from 150 to 220 grit but smoothness fell from 6 to 5" in gada[9]
    assert demo.key_path("joinery-gada").is_file()
