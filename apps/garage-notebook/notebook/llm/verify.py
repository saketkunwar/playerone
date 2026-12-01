"""The deterministic verifier: decides which proposed items are stored.

An item is accepted only if every check holds. The checks use no model and no network:

1. the variable is one the profile declares, and the item's kind fits the variable's kind;
2. the quote is in the narration exactly, and says something the speaker states (not a doubt,
   a negation, a plan or someone else's advice);
3. a number is read again from the quote with the rule parser's own reader, and equals the proposed one;
4. a choice word is one the profile allows, and is a whole word of the quote;
5. the variable has an entity the profile gives it;
6. the per-run cap holds and the same item is not proposed twice.

A rejected item is returned with the reason, so it can be logged.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .. import parse, repair
from ..profiles import Profile
from ..profiles.model import Variable
from .proposal import MAX_ITEMS, Proposal, ProposedItem

# Words in the clause of a quote that mean it is not an assertion of what happened in this run.
# The list is short and errs towards rejecting. It is a guard, not a language model.
_NOT_ASSERTED = re.compile(
    r"\b(?:not|never|no change|didn'?t|don'?t|doesn'?t|isn'?t|wasn'?t|without"  # negation
    r"|maybe|perhaps|might|probably|possibly|i think|i guess|unsure|can'?t remember|do not remember"  # doubt
    r"|will|going to|gonna|tomorrow|next week|next time|plan(?:ning)? to|want(?:s)? to|should|ought to|if"  # not yet done
    r"|manual|recommend\w*|advice|supposed to)\b",  # someone else's rule
    re.IGNORECASE,
)

Reason = str  # a short code such as "quote_not_verbatim"


@dataclass(frozen=True)
class AcceptedItem:
    """A proposed item that passed every check, with what the builder needs to store it."""

    item: ProposedItem
    entity: str  # the entity the profile gives the variable
    start: int  # character offsets of the quote in the narration
    end: int
    old: float | str | None
    new: float | str
    repair: tuple[str, str] | None = None  # (heard, meant) when the name rests on a repaired word


@dataclass(frozen=True)
class RejectedItem:
    item: ProposedItem
    reason: Reason


@dataclass
class Verdict:
    accepted: list[AcceptedItem] = field(default_factory=list)
    rejected: list[RejectedItem] = field(default_factory=list)


def entity_for(profile: Profile, variable_id: str) -> str | None:
    """The entity a change to this variable is recorded under: the one its change rules name."""
    for rule in profile.change_rules:
        if rule.variable == variable_id and rule.entity:
            return rule.entity
    return profile.default_entity


def numbers_in(quote: str, profile: Profile, variable: Variable) -> list[float]:
    """Every number the quote states, read with the rule parser's own reader.

    The quote is cleaned the way a narration is ("fourteen point five" is 14.5, "4.7 k" is scaled by
    the variable's prefixes), and number words that stand alone ("nine hundred") are read as well.
    """
    cleaned = parse.normalize_speech(quote, profile)
    found: list[float] = []
    prefixes = variable.prefixes
    pattern = rf"(?<![\w.])(\d+(?:\.\d+)?)\s*([{re.escape(prefixes)}](?!\w))?(?!\d)" if prefixes else r"(?<![\w.])(\d+(?:\.\d+)?)()(?!\d)"
    for match in re.finditer(pattern, cleaned):
        number = float(match.group(1))
        prefix = match.group(2)
        found.append(number * variable.scale_for(prefix) if prefix else number)
    for phrase in re.finditer(rf"\b{parse._NUMBER_PHRASE}\b", cleaned, re.IGNORECASE):
        value = parse.words_to_int(phrase.group(0))
        if value is not None:
            found.append(float(value))
    return found


def _same(a: float, b: float) -> bool:
    return math.isclose(a, b, rel_tol=0.0, abs_tol=1e-9)


def _states(quote: str, profile: Profile, variable: Variable, number: float) -> bool:
    return any(_same(candidate, number) for candidate in numbers_in(quote, profile, variable))


def _cues(variable: Variable) -> list[str]:
    """Words that tie a quote to a variable: its label, aliases, unit words and a letter unit such as rpm."""
    words = [w for text in (variable.label, *variable.aliases, *variable.unit_words) for w in re.findall(r"[A-Za-z]+", text)]
    if re.fullmatch(r"[A-Za-z]{2,5}", variable.unit):
        words.append(variable.unit)
    return sorted({w.lower() for w in words if len(w) >= 2})


def _mentions(variable: Variable, quote: str) -> bool:
    for cue in _cues(variable):
        pattern = rf"(?<![A-Za-z]){re.escape(cue)}" + (r"[A-Za-z]*" if len(cue) >= 4 else r"(?![A-Za-z])")
        if re.search(pattern, quote, re.IGNORECASE):
            return True
    return False


def _whole_word(word: str, text: str) -> bool:
    return re.search(rf"(?<![A-Za-z]){re.escape(word)}(?![A-Za-z])", text, re.IGNORECASE) is not None


def _clause_of(text: str, start: int) -> str:
    clauses = parse._clauses(text)
    for begin, end in clauses:
        if begin <= start < end:
            return text[begin:end]
    return text


def _number_of(value: float | str | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(float(value)) else None


MAX_OPEN_FIELDS = 6
_OPEN_NAME = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")
_FILLER_NAME_WORDS = {"value", "number", "thing", "item", "amount", "level", "reading", "it", "this", "that", "the"}


def _stem_match(name_word: str, quote_word: str) -> bool:
    name_word, quote_word = name_word.lower(), quote_word.lower()
    if name_word == quote_word:
        return True
    shared = min(len(name_word), len(quote_word))
    return shared >= 4 and name_word[:4] == quote_word[:4] and (
        name_word.startswith(quote_word) or quote_word.startswith(name_word) or name_word[:5] == quote_word[:5]
    )


# Generic words for what is measured. A speaker says "wide" and the field is named "width", so these
# may be part of a name without being in the quote. The thing measured ("head") must still be.
DESCRIPTORS = frozenset({
    "width", "length", "height", "depth", "thickness", "diameter", "radius", "weight", "size", "count",
    "speed", "temperature", "time", "angle", "area", "volume", "distance", "gap", "offset", "taper",
})


def _name_in_quote(name: str, quote: str) -> bool:
    """Every word of the name is in the quote or is a generic descriptor, and at least one is in the quote."""
    quote_words = re.findall(r"[A-Za-z]+", quote)
    words = [w for w in name.split("_") if not w.isdigit()]
    in_quote = [any(_stem_match(w, q) for q in quote_words) for w in words]
    return any(in_quote) and all(found or w in DESCRIPTORS for w, found in zip(words, in_quote, strict=True))


def check_open_item(profile: Profile, text: str, item: ProposedItem) -> AcceptedItem | Reason:
    """A measurement the profile does not declare, accepted only when the profile allows open fields.

    Everything the declared path checks is checked here too. The name must be made of the quote's own
    words, so the model cannot file a number under a meaning the speaker did not say.
    """
    name = item.variable
    if not profile.open_fields:
        return "unknown_variable"
    if item.kind != "measurement":
        return "open_field_must_be_a_measurement"
    if len(name) < 2 or len(name) > 40 or not _OPEN_NAME.match(name):
        return "bad_open_name"
    words = name.split("_")
    if all(w in _FILLER_NAME_WORDS for w in words):
        return "bad_open_name"
    start = text.find(item.quote)
    if start < 0:
        return "quote_not_verbatim"
    if _NOT_ASSERTED.search(_clause_of(text, start)):
        return "not_an_assertion"
    number = _number_of(item.new)
    if number is None or item.old is not None:
        return "value_not_a_number"
    shape = Variable(id=name, label=" ".join(words), kind="measurement")
    stated = numbers_in(item.quote, profile, shape)
    if not any(_same(c, number) for c in stated):
        return "value_not_in_quote"
    if any(not _same(c, number) for c in stated):
        return "quote_has_other_numbers"
    quote_words, repaired = item.quote, None
    if item.misheard or item.meant:
        if not (item.misheard and item.meant and repair.plausible_repair(item.quote, item.misheard, item.meant)):
            return "bad_repair"
        quote_words = repair.apply_to_words(item.quote, item.misheard, item.meant)
        repaired = (item.misheard, item.meant)
    if not _name_in_quote(name, quote_words):
        return "variable_not_in_quote"
    return AcceptedItem(item, name, start, start + len(item.quote), None, number, repaired)


def check_item(profile: Profile, text: str, item: ProposedItem) -> AcceptedItem | Reason:
    """Accept one item, or return the reason it is refused."""
    variable = profile.variable(item.variable)
    if variable is None:
        return check_open_item(profile, text, item)
    if (item.kind == "measurement") != (variable.kind == "measurement"):
        return "kind_mismatch"
    start = text.find(item.quote)
    if start < 0:
        return "quote_not_verbatim"
    clause = _clause_of(text, start)
    if _NOT_ASSERTED.search(clause):
        return "not_an_assertion"
    entity = item.variable if item.kind == "measurement" else entity_for(profile, item.variable)
    if entity is None:
        return "no_entity"

    new: float | str
    old: float | str | None
    if variable.kind == "choice":
        if not isinstance(item.new, str) or item.new.lower() not in variable.allowed:
            return "word_not_allowed"
        if not _whole_word(item.new, item.quote):
            return "word_not_in_quote"
        new = item.new.lower()
        old = None
        if item.old is not None:
            if not isinstance(item.old, str) or item.old.lower() not in variable.allowed:
                return "word_not_allowed"
            if not _whole_word(item.old, item.quote):
                return "word_not_in_quote"
            old = item.old.lower()
    else:
        number = _number_of(item.new)
        if number is None:
            return "value_not_a_number"
        if not _states(item.quote, profile, variable, number):
            return "value_not_in_quote"
        new = number
        old = None
        stated = [number]
        if item.old is not None:
            old_number = _number_of(item.old)
            if old_number is None:
                return "value_not_a_number"
            if not _states(item.quote, profile, variable, old_number):
                return "value_not_in_quote"
            old = old_number
            stated.append(old_number)
        # The quote may state only the proposed numbers. A second number could belong to another variable.
        if any(not any(_same(c, n) for n in stated) for c in numbers_in(item.quote, profile, variable)):
            return "quote_has_other_numbers"
        if not _mentions(variable, item.quote):
            return "variable_not_in_quote"
    return AcceptedItem(item, entity, start, start + len(item.quote), old, new)


def verify(profile: Profile, text: str, proposal: Proposal, max_items: int = MAX_ITEMS) -> Verdict:
    """Check every proposed item. The same variable and value is accepted once."""
    verdict = Verdict()
    seen: set[tuple[str, str, float | str]] = set()
    for item in proposal.items:
        if len(verdict.accepted) >= max_items:
            verdict.rejected.append(RejectedItem(item, "too_many_items"))
            continue
        result = check_item(profile, text, item)
        if isinstance(result, str):
            verdict.rejected.append(RejectedItem(item, result))
            continue
        if profile.variable(item.variable) is None and sum(
            1 for a in verdict.accepted if profile.variable(a.item.variable) is None
        ) >= MAX_OPEN_FIELDS:
            verdict.rejected.append(RejectedItem(item, "too_many_open_fields"))
            continue
        key = (result.item.kind, result.item.variable, result.new)
        if key in seen:
            verdict.rejected.append(RejectedItem(item, "duplicate"))
            continue
        seen.add(key)
        verdict.accepted.append(result)
    return verdict
