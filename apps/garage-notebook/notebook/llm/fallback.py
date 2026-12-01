"""The fallback: ask the model about text the rules did not understand, keep only what verifies.

``Proposer`` is handed a parsed ``Narration``. It finds the parts of the narration no rule used,
sends only those parts to the model, checks the answer with ``verify`` and adds the accepted items to
the narration as ordinary changes and measurements. Rule results are never changed or removed.
Any failure leaves the narration as the rules read it.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any

from .. import intent, parse, units
from ..profiles import Profile
from . import prompt
from .client import CachedCompleter, LLMUnavailable, Reply, Settings, make_completer, run_sync
from .verify import AcceptedItem, Verdict, verify

_RUN_PREFIX = re.compile(r"^\s*run\s*\d+\s*[:.\-]?\s*", re.IGNORECASE)


@dataclass
class LLMOutcome:
    """What happened when the model was asked about one narration. Becomes part of the run's event."""

    model: str
    prompt_version: str = prompt.PROMPT_VERSION
    asked: list[str] = field(default_factory=list)  # the text sent to the model
    reply: Reply | None = None
    error: str | None = None  # why the rules-only result stands: a client code, "bad_reply", or "nothing_to_ask"
    accepted: list[AcceptedItem] = field(default_factory=list)
    rejected: list[tuple[str, str, str, str]] = field(default_factory=list)  # (variable, new, quote, reason)
    span_ids: list[str] = field(default_factory=list)  # ids of the spans that came from the model
    cost: float | None = None

    def record(self) -> dict[str, Any]:
        """The JSON-ready form stored in the run's event."""
        reply = self.reply
        return {
            "model": reply.model if reply else self.model,
            "prompt_version": self.prompt_version,
            "asked": self.asked,
            "cached": reply.cached if reply else None,
            "input_tokens": reply.input_tokens if reply else None,
            "output_tokens": reply.output_tokens if reply else None,
            "latency_s": round(reply.latency_s, 3) if reply else None,
            "cost": self.cost,
            "error": self.error,
            "accepted": [
                {"span_id": sid, "variable": a.item.variable, "old": a.old, "new": a.new, "quote": a.item.quote,
                 **({"repair": list(a.repair)} if a.repair else {})}
                for sid, a in zip(self.span_ids, self.accepted, strict=True)
            ],
            "rejected": [{"variable": v, "new": n, "quote": q, "reason": r} for v, n, q, r in self.rejected],
        }


def gap_ranges(narration: parse.Narration) -> list[tuple[int, int]]:
    """Character ranges of the clauses no change or measurement rule used."""
    used = {c.clause for c in narration.changes} | {m.clause for m in narration.measurements}
    if not narration.clauses:
        return [] if used else [(0, len(narration.raw_text))]
    return [span for index, span in enumerate(narration.clauses) if index not in used]


def worth_asking(text: str, profile: Profile) -> bool:
    """Only text with a digit, a number word or an allowed choice word can hold a value.

    A reference to another run ("nicer than run 17") is not a value.
    """
    text = re.sub(r"\brun\s*\d+\b", "", text, flags=re.IGNORECASE)
    if re.search(r"\d", text) or re.search(rf"\b{parse._NUMBER_PHRASE}\b", text, re.IGNORECASE):
        return True
    words = {w for v in profile.variables for w in v.allowed}
    return any(re.search(rf"(?<![A-Za-z]){re.escape(w)}(?![A-Za-z])", text, re.IGNORECASE) for w in words)


class Proposer:
    """Callable used by the CSP builder. Without a working model it changes nothing."""

    def __init__(self, settings: Settings, completer: CachedCompleter | None = None) -> None:
        self.settings = settings
        self.completer = completer or make_completer(settings, prompt.PROMPT_VERSION)

    @classmethod
    def from_env(cls, force: bool = False) -> Proposer | None:
        """A proposer when ``NOTEBOOK_LLM=on`` (or ``force``), else None, which means the rules alone."""
        settings = Settings.from_env()
        if force and not settings.enabled:
            settings = Settings(**{**settings.__dict__, "enabled": True})
        return cls(settings) if settings.enabled else None

    def ask(self, system: str, user: str) -> Reply:
        """One question to the model through the same cache, caps and timeout. Raises ``LLMUnavailable``."""
        return run_sync(lambda: self.completer.complete(system, user))

    def __call__(self, profile: Profile, narration: parse.Narration) -> LLMOutcome:
        outcome = LLMOutcome(model=self.settings.model, prompt_version=prompt.version_for(profile))
        ranges = gap_ranges(narration)
        pieces = [(a, b, _RUN_PREFIX.sub("", narration.raw_text[a:b]).strip()) for a, b in ranges]
        # The model reads values from what is stated. A question in the clause is answered elsewhere.
        pieces = [(a, b, intent.statement_part(t)) for a, b, t in pieces]
        pieces = [(a, b, t) for a, b, t in pieces if t and worth_asking(t, profile)]
        if not pieces:
            outcome.error = "nothing_to_ask"
            return outcome
        outcome.asked = [t for _, _, t in pieces]
        system, user = prompt.system_prompt(profile), prompt.user_prompt(outcome.asked)
        try:
            reply = run_sync(lambda: self.completer.complete(system, user))
        except LLMUnavailable as exc:
            outcome.error = exc.code
            return outcome
        outcome.reply = reply
        outcome.cost = self.settings.cost(reply.input_tokens, reply.output_tokens)
        proposal = prompt.parse_reply(reply.text)
        if proposal is None:
            outcome.error = "bad_reply"
            forget = getattr(self.completer, "forget", None)
            if forget is not None:  # a reply that is not the requested JSON is not worth keeping
                forget(system, user)
            return outcome
        verdict = verify(profile, narration.raw_text, proposal)
        self._keep(narration, profile, verdict, [(a, b) for a, b, _ in pieces], outcome)
        return outcome

    @staticmethod
    def _keep(
        narration: parse.Narration, profile: Profile, verdict: Verdict, gaps: list[tuple[int, int]], outcome: LLMOutcome
    ) -> None:
        """Merge the accepted items into the narration, after the checks that need the rules' result."""
        read_by_rules = {("change", c.predicate) for c in narration.changes} | {("measurement", m.predicate) for m in narration.measurements}
        for rejected in verdict.rejected:
            item = rejected.item
            outcome.rejected.append((item.variable, str(item.new), item.quote, rejected.reason))
        for accepted in verdict.accepted:
            item = accepted.item
            key = (item.kind, item.variable)
            reason = None
            if key in read_by_rules:
                reason = "already_read_by_rules"
            elif not any(a <= accepted.start and accepted.end <= b for a, b in gaps):
                reason = "outside_unparsed_text"
            if reason is not None:
                outcome.rejected.append((item.variable, str(item.new), item.quote, reason))
                continue
            clause = parse._clause_index(narration.clauses, accepted.start) if narration.clauses else 0
            if item.kind == "change":
                narration.changes.append(parse.Change(accepted.entity, item.variable, accepted.old, accepted.new, clause))
            else:
                assert isinstance(accepted.new, float) and math.isfinite(accepted.new)
                unit = next((q.unit for q in units.find_quantities(item.quote) if q.value == accepted.new), "")
                narration.measurements.append(
                    parse.Measurement(item.variable, item.variable, accepted.new, clause, unit)
                )
            read_by_rules.add(key)
            outcome.accepted.append(accepted)
        if not outcome.accepted:
            return
        covered = {parse._clause_index(narration.clauses, a.start) for a in outcome.accepted} if narration.clauses else set()
        narration.notes = [n for n in narration.notes if n.clause not in covered]
        outcome.span_ids = _span_ids(narration, outcome.accepted)


def _span_ids(narration: parse.Narration, accepted: list[AcceptedItem]) -> list[str]:
    """The ids ``narration_to_span`` gives the accepted items, in the order they were accepted.

    The accepted items were appended last, so they are the final changes and the final measurements.
    A change that states an old value also gets a ``prior`` span; it is not listed here.
    """
    run = narration.run_number
    changes = sum(1 for a in accepted if a.item.kind == "change")
    next_change = len(narration.changes) - changes
    next_measurement = len(narration.measurements) - (len(accepted) - changes)
    ids = []
    for a in accepted:
        if a.item.kind == "change":
            ids.append(f"run:{run}:change:{next_change}")
            next_change += 1
        else:
            ids.append(f"run:{run}:meas:{next_measurement}")
            next_measurement += 1
    return ids
