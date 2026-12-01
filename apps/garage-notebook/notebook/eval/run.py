"""Run the evaluation: load the corpus, check the held-out freeze, score a parser, print the report.

The parser under test is a function from (text, profile) to items. The rules-only extractor is the
baseline. The LLM extractor is added later and is scored the same way.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from capme.csp.models import CSP

from .. import csp_builder, parse
from ..llm.prompt import PROMPT_VERSION
from ..profiles import Profile, UnknownProfile, registry
from ..state import RunState, entity_of, span_kind, state_from_spans
from . import metrics
from .metrics import CaseScore, EarconScore, Item, Totals

if TYPE_CHECKING:
    from ..llm.fallback import LLMOutcome, Proposer

EVAL_DIR = Path(__file__).resolve().parent
CORPUS_DIR = EVAL_DIR / "corpus"
HELDOUT_LOG = EVAL_DIR / "heldout_runs.jsonl"  # one line per run of the model on the held-out set
DEMOS_DIR = EVAL_DIR.parent / "demos"
DEMO_IDS = ("joinery-mallet", "joinery-gada")

Extractor = Callable[[str, Profile], list[Item]]


class EvalError(Exception):
    """The evaluation cannot run, and the message says why."""


def rules_extractor(text: str, profile: Profile) -> list[Item]:
    """What the rule parser alone finds in a sentence."""
    narration = parse.parse_narration(text, profile)
    if narration is None:
        return []
    items = [Item("change", c.predicate, c.old_value, c.new_value) for c in narration.changes]
    items += [Item("measurement", m.predicate, None, m.value) for m in narration.measurements]
    return items


def load_cases(name: str) -> list[dict[str, Any]]:
    path = CORPUS_DIR / f"{name}.jsonl"
    if not path.is_file():
        raise EvalError(f"Corpus file missing: {path}")
    if name == "heldout":
        check_frozen()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def check_frozen() -> str:
    """The held-out set must still hash to the value recorded when it was frozen."""
    recorded_path = CORPUS_DIR / "heldout.sha256"
    if not recorded_path.is_file():
        raise EvalError("heldout.sha256 is missing: the held-out set has not been frozen.")
    actual = hashlib.sha256((CORPUS_DIR / "heldout.jsonl").read_bytes()).hexdigest()
    recorded = recorded_path.read_text(encoding="utf-8").strip()
    if actual != recorded:
        raise EvalError(
            f"The held-out set changed since it was frozen (recorded {recorded[:12]}, now {actual[:12]}). "
            "Results on it are no longer held-out. Restore the file."
        )
    return actual


@dataclass
class ModelStats:
    """What asking the model cost, summed over a set. Latency is that of the call that made each answer."""

    asked: int = 0  # narrations the model was asked about
    live: int = 0
    cached: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    latencies: list[float] = field(default_factory=list)
    cost: float | None = 0.0
    errors: dict[str, int] = field(default_factory=dict)
    accepted: int = 0
    refused: int = 0
    refusals: dict[str, int] = field(default_factory=dict)

    def add(self, outcome: LLMOutcome) -> None:
        reply = outcome.reply
        if reply is not None:
            self.asked += 1
            self.cached += 1 if reply.cached else 0
            self.live += 0 if reply.cached else 1
            self.input_tokens += reply.input_tokens
            self.output_tokens += reply.output_tokens
            self.latencies.append(reply.latency_s)
            self.cost = None if self.cost is None or outcome.cost is None else self.cost + outcome.cost
        if outcome.error and outcome.error != "nothing_to_ask":
            self.errors[outcome.error] = self.errors.get(outcome.error, 0) + 1
        self.accepted += len(outcome.accepted)
        self.refused += len(outcome.rejected)
        for *_rest, reason in outcome.rejected:
            self.refusals[reason] = self.refusals.get(reason, 0) + 1

    def percentile(self, q: float) -> float | None:
        if not self.latencies:
            return None
        ordered = sorted(self.latencies)
        return ordered[min(len(ordered) - 1, max(0, math.ceil(q * len(ordered)) - 1))]


def items_from_narration(narration: parse.Narration) -> list[Item]:
    """The changes and measurements a parsed narration holds, rule-read and model-read alike."""
    items = [Item("change", c.predicate, c.old_value, c.new_value) for c in narration.changes]
    return items + [Item("measurement", m.predicate, None, m.value) for m in narration.measurements]


def llm_extractor(proposer: Proposer, stats: ModelStats) -> Extractor:
    """Rules first, then the model on the text the rules left, exactly as ``build_entry`` does."""

    def extract(text: str, profile: Profile) -> list[Item]:
        narration = parse.parse_narration(text, profile)
        if narration is None:
            return []
        stats.add(proposer(profile, narration))
        return items_from_narration(narration)

    return extract


def items_from_csp(csp: CSP, profile: Profile) -> list[Item]:
    """The items a stored CSP holds: its own change, prior and measurement spans."""
    spans = [s for s in csp.provenance_ledger if s.span_id.startswith("run:")]
    priors = {(entity_of(s), s.claim_predicate): s.value for s in spans if span_kind(s) == "prior"}

    def value(predicate: str | None, raw: str | None) -> float | str | None:
        variable = profile.variable(predicate or "")
        if raw is None:
            return None
        if variable is not None and variable.kind == "choice":
            return raw
        try:
            return float(raw)
        except ValueError:
            return raw

    items = []
    for span in spans:
        kind = span_kind(span)
        if kind == "change" and span.claim_predicate:
            items.append(Item("change", span.claim_predicate, value(span.claim_predicate, priors.get((entity_of(span), span.claim_predicate))),
                              value(span.claim_predicate, span.value)))
        elif kind == "meas" and span.claim_predicate:
            items.append(Item("measurement", span.claim_predicate, None, value(span.claim_predicate, span.value)))
    return items


def score_corpus(cases: list[dict[str, Any]], profile: Profile, extractor: Extractor) -> list[CaseScore]:
    scores = []
    for case in cases:
        expected = [Item.from_expected(raw) for raw in case["items"]]
        produced = extractor(case["text"], profile)
        scores.append(metrics.score_case(case["id"], expected, case["forbidden"], produced))
    return scores


def load_demo(demo_id: str) -> dict[str, Any]:
    path = DEMOS_DIR / f"{demo_id}.expected.json"
    if not path.is_file():
        raise EvalError(f"Demo answer key missing: {path}")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


@dataclass
class DemoResult:
    demo_id: str
    items: Totals
    earcons: EarconScore
    rejected_runs: list[int]
    headline_misses: list[int]
    question_misses: list[int]
    produced: dict[int, list[Item]] = field(default_factory=dict)


def score_demo(demo_id: str, profile: Profile, proposer: Proposer | None = None, stats: ModelStats | None = None) -> DemoResult:
    """Build every run of a demo in order, then compare with its answer key.

    Items are read from the stored CSP, so what is scored is what would be stored. With a ``proposer`` the
    model is asked about text the rules left, as in ``build_entry``.
    """
    from .. import service

    data = load_demo(demo_id)
    run_scores: list[CaseScore] = []
    earcons = EarconScore()
    rejected: list[int] = []
    headline_misses: list[int] = []
    question_misses: list[int] = []
    produced: dict[int, list[Item]] = {}
    csps: list[CSP] = []
    texts: dict[int, str] = {}
    for entry in data["runs"]:
        run = entry["run"]
        text = entry["text"]
        expected = [Item.from_expected(raw) for raw in entry["items"]]
        spans = [s for c in csps for s in c.provenance_ledger]
        try:
            csp, outcome = csp_builder.build_csp_with_llm(text, profile, state_from_spans(spans, profile, texts) if csps else RunState(), proposer)
        except ValueError:
            rejected.append(run)
            run_scores.append(metrics.score_case(f"run {run}", expected, entry.get("forbidden", []), []))
            continue
        if outcome is not None and stats is not None:
            stats.add(outcome)
        csps.append(csp)
        texts[run] = text
        produced[run] = items_from_csp(csp, profile)
        run_scores.append(metrics.score_case(f"run {run}", expected, entry.get("forbidden", []), produced[run]))
        cue = csp.epistemic_summary.earcon_cue
        metrics.score_earcon(run, entry["expect"]["earcon"], cue.name if cue is not None else "NONE", earcons)
        if entry["expect"]["headline_contains"] not in csp.spoken_projection.bluf_headline:
            headline_misses.append(run)
        if service.needs_clarification(csp) != entry["expect"]["asks_question"]:
            question_misses.append(run)
    return DemoResult(demo_id, metrics.total(run_scores), earcons, rejected, headline_misses, question_misses, produced)


def _profile(profile_id: str) -> Profile:
    try:
        return registry.get(profile_id)
    except UnknownProfile as exc:
        raise EvalError(
            f"The profile {profile_id!r} does not exist yet. The baseline needs it (Task 3 builds the joinery profile)."
        ) from exc


def format_totals(label: str, totals: Totals) -> str:
    return (
        f"{label:<22} cases {totals.cases:>3}   expected {totals.expected:>3}   produced {totals.produced:>3}   "
        f"covered {totals.covered:>3} ({totals.coverage:6.1%})   wrong {totals.wrong:>2}   spurious {totals.spurious:>2}"
    )


def format_demo(result: DemoResult) -> list[str]:
    earcons = result.earcons
    return [
        format_totals(result.demo_id, result.items),
        f"{'':<22} earcon matched {earcons.matched}/{earcons.runs}   false conflicts {len(earcons.false_conflicts)}"
        f" {earcons.false_conflicts}   missed conflicts {len(earcons.missed_conflicts)} {earcons.missed_conflicts}",
        f"{'':<22} headline misses {result.headline_misses}   question misses {result.question_misses}"
        f"   rejected runs {result.rejected_runs}",
    ]


def format_stats(label: str, stats: ModelStats, asked_of: int | None = None) -> list[str]:
    p50, p95 = stats.percentile(0.5), stats.percentile(0.95)
    if stats.asked == 0:
        cost = "n/a (no answers)"
    elif stats.cost is None:
        cost = "NOT YET MEASURED (no price set in NOTEBOOK_LLM_PRICE_IN / NOTEBOOK_LLM_PRICE_OUT)"
    else:
        cost = f"${stats.cost:.4f}"
    per = f"{stats.asked / asked_of:.2f} calls per narration" if asked_of else ""
    latency = f"{p50:.1f}s / {p95:.1f}s" if p50 is not None and p95 is not None else "n/a"
    lines = [
        f"{label:<22} model asked {stats.asked} ({stats.live} live, {stats.cached} from cache) {per}   accepted {stats.accepted}   refused {stats.refused}",
        f"{'':<22} tokens {stats.input_tokens} in / {stats.output_tokens} out   latency p50/p95 {latency} (of the calls that made the answers)   cost {cost}",
    ]
    if stats.refusals:
        lines.append(f"{'':<22} refusals by reason: {dict(sorted(stats.refusals.items()))}")
    if stats.errors:
        lines.append(f"{'':<22} model not used: {dict(sorted(stats.errors.items()))}")
    return lines


@dataclass
class Comparison:
    """Rules-only and with-model results for one set, and the gate checks that compare them."""

    label: str
    base: Totals
    llm: Totals
    regressions: int
    false_conflicts_base: int | None = None
    false_conflicts_llm: int | None = None

    def problems(self) -> list[str]:
        found = []
        if self.llm.wrong:
            found.append(f"{self.label}: {self.llm.wrong} wrong value(s) with the model")
        if self.regressions:
            found.append(f"{self.label}: {self.regressions} item(s) the rules read were lost or changed with the model")
        if self.false_conflicts_base is not None and self.false_conflicts_llm is not None and self.false_conflicts_llm > self.false_conflicts_base:
            found.append(f"{self.label}: false conflicts rose from {self.false_conflicts_base} to {self.false_conflicts_llm}")
        return found


def _regressions(cases: list[dict[str, Any]], profile: Profile, proposer: Proposer, stats: ModelStats) -> tuple[list[CaseScore], int]:
    """Score the model extractor and count the rule-read items it lost."""
    extractor = llm_extractor(proposer, stats)
    scores = []
    lost = 0
    for case in cases:
        expected = [Item.from_expected(raw) for raw in case["items"]]
        base_items = rules_extractor(case["text"], profile)
        with_model = extractor(case["text"], profile)
        lost += len(metrics.regressions(base_items, with_model))
        scores.append(metrics.score_case(case["id"], expected, case["forbidden"], with_model))
    return scores, lost


def report(
    profile_id: str = "joinery",
    sets: tuple[str, ...] = ("dev", "heldout", "demos"),
    proposer: Proposer | None = None,
) -> tuple[str, bool]:
    """The evaluation report, and whether every gate holds.

    Without a ``proposer`` the report is the rules-only baseline. With one it also scores the model and
    compares it with the baseline on every set. Gates: no wrong value, no rule-read item lost, no rise
    in false conflicts.
    """
    profile = _profile(profile_id)
    with_model = proposer is not None
    lines = [f"Evaluation of the parser, profile {profile_id}", f"Parser under test: rules only{' and then the model' if with_model else ' (no model)'}", ""]
    problems: list[str] = []
    comparisons: list[Comparison] = []
    for name in ("dev", "heldout"):
        if name not in sets:
            continue
        cases = load_cases(name)
        base = metrics.total(score_corpus(cases, profile, rules_extractor))
        lines.append(format_totals(f"{name} (rules)", base))
        if proposer is None:
            problems += [f"{name}: {base.wrong} wrong value(s)"] if base.wrong else []
            continue
        stats = ModelStats()
        scores, lost = _regressions(cases, profile, proposer, stats)
        model_totals = metrics.total(scores)
        lines.append(format_totals(f"{name} (+ model)", model_totals))
        lines += format_stats(name, stats, len(cases))
        comparisons.append(Comparison(name, base, model_totals, lost))
        if name == "heldout":
            _log_heldout(proposer, model_totals, base, stats)
    if "demos" in sets:
        for demo_id in DEMO_IDS:
            base_demo = score_demo(demo_id, profile)
            lines += [x.replace(demo_id, f"{demo_id} (rules)", 1) if i == 0 else x for i, x in enumerate(format_demo(base_demo))]
            if proposer is None:
                problems += [f"{demo_id}: {base_demo.items.wrong} wrong value(s)"] if base_demo.items.wrong else []
                continue
            stats = ModelStats()
            model_demo = score_demo(demo_id, profile, proposer, stats)
            lines += [x.replace(demo_id, f"{demo_id} (+ model)", 1) if i == 0 else x for i, x in enumerate(format_demo(model_demo))]
            lines += format_stats(demo_id, stats, len(base_demo.produced))
            lost = sum(len(metrics.regressions(base_demo.produced.get(r, []), model_demo.produced.get(r, []))) for r in base_demo.produced)
            comparisons.append(Comparison(demo_id, base_demo.items, model_demo.items, lost,
                                          len(base_demo.earcons.false_conflicts), len(model_demo.earcons.false_conflicts)))
    for comparison in comparisons:
        problems += comparison.problems()
    lines.append("")
    if not with_model:
        lines.append("Calls per run, tokens, cost, p50/p95 latency: NOT YET MEASURED (no model in this run).")
    lines.append(f"Held-out set frozen at sha256 {check_frozen()[:16]} (written by the agent, not the owner).")
    ok = not problems
    lines.append("Gates (no wrong value, no rule-read item lost, no rise in false conflicts): " + ("PASS" if ok else "FAIL"))
    lines += [f"  - {p}" for p in problems]
    return "\n".join(lines), ok


def _log_heldout(proposer: Proposer, model: Totals, base: Totals, stats: ModelStats) -> None:
    """Every live run of the model on the held-out set is recorded, so the number of looks is on the record.

    A run answered entirely from the saved cache repeats an earlier result and adds no new look.
    """
    if stats.live == 0:
        return
    entry = {
        "at": datetime.now(UTC).isoformat(timespec="seconds"),
        "prompt_version": PROMPT_VERSION,
        "model": proposer.settings.model,
        "frozen_sha256": check_frozen(),
        "rules_coverage": round(base.coverage, 4),
        "model_coverage": round(model.coverage, 4),
        "wrong": model.wrong,
        "spurious": model.spurious,
        "live_calls": stats.live,
    }
    with HELDOUT_LOG.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
