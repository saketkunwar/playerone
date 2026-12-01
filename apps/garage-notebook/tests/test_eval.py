"""The evaluation corpus, the demo answer keys and the scoring functions."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from pathlib import Path

import pytest

from notebook import parse, service
from notebook.eval import metrics, run
from notebook.eval.metrics import Item
from notebook.profiles import registry

CORPUS = run.CORPUS_DIR
DEMOS = run.DEMOS_DIR


def _cases(name: str) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (CORPUS / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("name", ["dev", "heldout"])
def test_corpus_cases_are_well_formed(name: str) -> None:
    cases = _cases(name)
    assert len(cases) == 30
    assert len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        assert case["profile"] == "joinery"
        for item in case["items"]:
            assert item["quote"] in case["text"], (case["id"], item["quote"])
            assert item["kind"] in ("change", "measurement")


def test_dev_and_heldout_do_not_share_sentences() -> None:
    assert {c["text"] for c in _cases("dev")}.isdisjoint({c["text"] for c in _cases("heldout")})


def test_heldout_matches_its_frozen_hash() -> None:
    actual = hashlib.sha256((CORPUS / "heldout.jsonl").read_bytes()).hexdigest()
    assert actual == (CORPUS / "heldout.sha256").read_text(encoding="utf-8").strip()
    assert run.check_frozen() == actual


def test_a_changed_heldout_set_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    copy = tmp_path / "corpus"
    copy.mkdir()
    for name in ("dev.jsonl", "heldout.jsonl", "heldout.sha256"):
        (copy / name).write_bytes((CORPUS / name).read_bytes())
    (copy / "heldout.jsonl").write_text((copy / "heldout.jsonl").read_text(encoding="utf-8") + "\n", encoding="utf-8")
    monkeypatch.setattr(run, "CORPUS_DIR", copy)
    with pytest.raises(run.EvalError, match="changed since it was frozen"):
        run.load_cases("heldout")


@pytest.mark.parametrize("demo_id,count", [("joinery-mallet", 24), ("joinery-gada", 20)])
def test_demo_answer_key_matches_its_narrations(demo_id: str, count: int) -> None:
    key = json.loads((DEMOS / f"{demo_id}.expected.json").read_text(encoding="utf-8"))
    lines = service.narration_lines((DEMOS / f"{demo_id}.txt").read_text(encoding="utf-8"))
    assert [r["text"] for r in key["runs"]] == lines
    assert len(lines) == count
    assert [r["run"] for r in key["runs"]] == list(range(1, count + 1))
    for entry in key["runs"]:
        for item in entry["items"]:
            assert item["quote"] in entry["text"], (demo_id, entry["run"], item["quote"])
        assert entry["expect"]["earcon"] in ("CHIME_VERIFIED", "ALERT_CONFLICT")


def test_demos_say_their_numbers_are_illustrative() -> None:
    for demo_id in run.DEMO_IDS:
        assert "illustrative" in (DEMOS / f"{demo_id}.txt").read_text(encoding="utf-8").splitlines()[0].lower()
        assert "illustrative" in json.loads((DEMOS / f"{demo_id}.expected.json").read_text(encoding="utf-8"))["label"].lower()


# ---- scoring ------------------------------------------------------------------------------------


def test_covered_wrong_and_spurious_are_told_apart() -> None:
    expected = [Item("change", "grit", None, 120), Item("measurement", "smoothness", None, 5)]
    produced = [Item("change", "grit", None, 150), Item("measurement", "smoothness", None, 5), Item("measurement", "weight_g", None, 9)]
    score = metrics.score_case("c", expected, [], produced)
    assert score.covered == 1
    assert [i.variable for i in score.wrong] == ["grit"]
    assert [i.variable for i in score.spurious] == ["weight_g"]
    assert [i.variable for i in score.missing] == ["grit"]


def test_a_forbidden_item_counts_as_wrong() -> None:
    score = metrics.score_case("c", [], [{"variable": "grit"}], [Item("change", "grit", None, 150)])
    assert len(score.wrong) == 1 and not score.spurious
    by_kind = metrics.score_case("c", [], [{"kind": "change"}], [Item("change", "anything", None, "x")])
    assert len(by_kind.wrong) == 1


def test_an_old_value_is_compared_only_when_both_state_one() -> None:
    expected = [Item("change", "grit", 80, 120)]
    assert metrics.score_case("c", expected, [], [Item("change", "grit", None, 120)]).covered == 1
    assert metrics.score_case("c", expected, [], [Item("change", "grit", 100, 120)]).wrong


def test_choice_values_compare_without_case_and_numbers_by_value() -> None:
    assert metrics.same_value("Oak", "oak")
    assert metrics.same_value(120, 120.0)
    assert not metrics.same_value("oak", 120)
    assert not metrics.same_value(None, 0)


def test_totals_and_rates() -> None:
    scores = [
        metrics.score_case("a", [Item("change", "grit", None, 1)], [], [Item("change", "grit", None, 1)]),
        metrics.score_case("b", [Item("change", "grit", None, 1)], [], []),
    ]
    totals = metrics.total(scores)
    assert (totals.expected, totals.covered, totals.produced, totals.wrong) == (2, 1, 1, 0)
    assert totals.coverage == 0.5 and totals.wrong_value_rate == 0.0


def test_regressions_lists_lost_or_changed_rule_items() -> None:
    rules = [Item("change", "grit", None, 120), Item("measurement", "smoothness", None, 5)]
    assert metrics.regressions(rules, list(rules)) == []
    assert metrics.regressions(rules, [rules[0]]) == [rules[1]]
    assert metrics.regressions(rules, [Item("change", "grit", None, 150), rules[1]]) == [rules[0]]


def test_earcon_scoring_separates_false_and_missed_conflicts() -> None:
    score = metrics.EarconScore()
    metrics.score_earcon(1, "CHIME_VERIFIED", "CHIME_VERIFIED", score)
    metrics.score_earcon(2, "CHIME_VERIFIED", "ALERT_CONFLICT", score)
    metrics.score_earcon(3, "ALERT_CONFLICT", "CHIME_VERIFIED", score)
    assert (score.runs, score.matched, score.false_conflicts, score.missed_conflicts) == (3, 1, [2], [3])
    assert score.false_conflict_rate == pytest.approx(1 / 3)


def test_the_rules_extractor_is_deterministic() -> None:
    profile = registry.get("woodworking")
    text = "Sanded with 120 grit, smoothness is 4."
    first = run.rules_extractor(text, profile)
    assert first == run.rules_extractor(text, profile)
    assert Item("change", "grit", None, 120.0) in first
    assert Item("measurement", "smoothness", None, 4.0) in first


def test_the_parser_still_reads_the_woodworking_demo_the_same_way() -> None:
    profile = registry.get("woodworking")
    narration = parse.parse_narration("Run 4: Sanded with 320 grit and applied one coat of oil, smoothness now 8.", profile)
    assert narration is not None
    assert {c.predicate for c in narration.changes} == {"grit", "finish_coats"}


def test_eval_says_why_when_the_profile_is_missing() -> None:
    if any(info.id == "joinery" for info in registry.list()):
        pytest.skip("the joinery profile exists; the baseline runs instead")
    with pytest.raises(run.EvalError, match="joinery"):
        run.report("joinery")


# ---- the model gates ------------------------------------------------------------------------------------


class _Scripted:
    """A model that answers from a table of (text in the prompt -> items), and nothing otherwise."""

    def __init__(self, table: dict[str, list[dict[str, Any]]]) -> None:
        self.table = table

    async def complete(self, system: str, user: str):  # type: ignore[no-untyped-def]
        from notebook.llm.client import Reply

        for needle, items in self.table.items():
            if needle in user:
                return Reply(json.dumps({"items": items}), 500, 50, 1.0, False, "scripted")
        return Reply('{"items": []}', 500, 50, 1.0, False, "scripted")


def _proposer(table: dict[str, list[dict[str, Any]]]):  # type: ignore[no-untyped-def]
    from notebook.llm.client import Settings
    from notebook.llm.fallback import Proposer

    return Proposer(Settings(enabled=True, price_in=1.0, price_out=1.0), _Scripted(table))  # type: ignore[arg-type]


def test_the_gate_fails_when_the_model_gets_a_value_the_answer_key_forbids(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """'My neighbour uses 320 grit' is someone else's value. A model that proposes it is wrong, and verification alone cannot tell."""
    monkeypatch.setattr(run, "HELDOUT_LOG", tmp_path / "log.jsonl")
    bad = _proposer({"neighbour": [{"kind": "change", "variable": "grit", "new": 320, "quote": "320 grit"}]})
    text, ok = run.report("joinery", ("heldout",), bad)
    assert not ok and "wrong value(s) with the model" in text and "FAIL" in text


def test_the_gate_passes_for_a_model_that_proposes_only_what_the_key_expects(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(run, "HELDOUT_LOG", tmp_path / "log.jsonl")
    good = _proposer({"Handle is teak": [{"kind": "change", "variable": "handle_wood", "new": "teak", "quote": "Handle is teak"}]})
    text, ok = run.report("joinery", ("heldout",), good)
    assert ok and "PASS" in text and "heldout (+ model)" in text
    assert "NOT YET MEASURED" not in text.split("cost")[1].split("\n")[0], "a price was set, so the cost is computed"


def test_every_model_run_on_the_heldout_set_is_logged(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    monkeypatch.setattr(run, "HELDOUT_LOG", log)
    run.report("joinery", ("heldout",), _proposer({}))
    run.report("joinery", ("dev",), _proposer({}))
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 1, "only held-out runs are logged"
    assert lines[0]["prompt_version"] == "v1" and lines[0]["frozen_sha256"] == run.check_frozen()


def test_the_cost_is_not_computed_without_a_price(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from notebook.llm.client import Settings
    from notebook.llm.fallback import Proposer

    monkeypatch.setattr(run, "HELDOUT_LOG", tmp_path / "log.jsonl")
    unpriced = Proposer(Settings(enabled=True), _Scripted({"Handle is teak": [{"kind": "change", "variable": "handle_wood", "new": "teak", "quote": "Handle is teak"}]}))  # type: ignore[arg-type]
    text, _ = run.report("joinery", ("heldout",), unpriced)
    assert "cost NOT YET MEASURED" in text


def test_comparison_gates() -> None:
    zero = metrics.Totals()
    assert run.Comparison("x", zero, zero, 0).problems() == []
    assert any("lost or changed" in p for p in run.Comparison("x", zero, zero, 2).problems())
    assert any("false conflicts rose" in p for p in run.Comparison("x", zero, zero, 0, 1, 2).problems())
    assert run.Comparison("x", zero, zero, 0, 2, 1).problems() == []
    assert any("wrong value" in p for p in run.Comparison("x", zero, metrics.Totals(wrong=1), 0).problems())


def test_model_stats_percentiles_and_cost() -> None:
    from notebook.llm.fallback import LLMOutcome

    stats = run.ModelStats()
    for latency in (1.0, 2.0, 3.0, 4.0, 10.0):
        outcome = LLMOutcome(model="m")
        outcome.reply = __import__("notebook.llm.client", fromlist=["Reply"]).Reply("{}", 10, 20, latency, False, "m")
        outcome.cost = 0.5
        stats.add(outcome)
    assert (stats.asked, stats.live, stats.input_tokens, stats.output_tokens) == (5, 5, 50, 100)
    assert stats.percentile(0.5) == 3.0 and stats.percentile(0.95) == 10.0 and stats.cost == pytest.approx(2.5)
    unpriced = LLMOutcome(model="m")
    unpriced.reply = outcome.reply
    stats.add(unpriced)
    assert stats.cost is None
