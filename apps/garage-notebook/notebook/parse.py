"""Parse narration into changes and measurements, map to ProvenanceSpan."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from capme.csp.models import ProvenanceSpan

from . import clock
from .notes import Note, extract_notes
from .profiles import DEFAULT_PROFILE_ID, Profile, registry
from .profiles.model import ChangeRule, MeasurementRule, Variable, expand


class Change(NamedTuple):
    """A change in one experiment run."""
    entity_key: str  # the component, e.g. "R1". It is the same in every run, so the engine can pair spans.
    predicate: str   # e.g., "resistance_ohms"
    old_value: float | str | None  # None when unknown. A word for a choice variable ("oil").
    new_value: float | str | None  # None when unknown. A word for a choice variable ("wax").
    clause: int = 0  # which clause of the narration said it (see _clauses)


class Measurement(NamedTuple):
    """A measurement recorded in one experiment run."""
    entity_key: str  # the measured variable, e.g. "voltage_v". Same in every run.
    predicate: str   # e.g., "voltage_v"
    value: float
    clause: int = 0
    unit: str = ""  # the unit the speaker used ("in", "kg"), when the value came from an open field


@dataclass
class Narration:
    """Parsed narration with changes and measurements."""
    run_number: int
    timestamp: datetime
    changes: list[Change]
    measurements: list[Measurement]
    raw_text: str
    # Character ranges of the clauses of raw_text. A span cites the clause that said it.
    clauses: list[tuple[int, int]] = field(default_factory=list)
    # What was said besides changes and measurements: goals, problems, plans (see notebook/notes).
    notes: list[Note] = field(default_factory=list)


# ---- Speech clean-up -------------------------------------------------------------------------
# Speech recognizers write "R 1", "4.7 kilo ohms", "five point four" and "3,300". The parser
# works on text cleaned up to the forms it knows. The original text is kept as the source.

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
}
_WHOLE_WORDS = {
    **_DIGIT_WORDS, "ten": "10", "eleven": "11", "twelve": "12", "thirteen": "13",
    "fourteen": "14", "fifteen": "15", "sixteen": "16", "seventeen": "17",
    "eighteen": "18", "nineteen": "19", "twenty": "20", "thirty": "30",
}
_UNIT_WORDS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19,
}
_TENS_WORDS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_NUMBER_TOKEN = "|".join([*_TENS_WORDS, *_UNIT_WORDS, "hundred", "thousand"])
# A run of number words ("forty seven", "two thousand two hundred"), used only when one of the
# profile's unit words follows or the word "run" precedes, so "one change" and "oh well" are left alone.
_NUMBER_PHRASE = (
    rf"(?:(?:{_NUMBER_TOKEN})(?:[\s-]+(?:and\s+)?(?:{_NUMBER_TOKEN}))*)"
)
# A number word after a verb of stating a value ("smoothness is six", "now seven"). Phrases such as
# "is one change" or "was one of those" are not numbers, so they are skipped.
_VALUE_VERBS = r"(?:is|was|now|reads?|reading|at|to|equals?|about|around)"
_NUMBER_AFTER_VERB = re.compile(
    rf"\b({_VALUE_VERBS}\s+)({_NUMBER_PHRASE})\b(?!\s+(?:change|changes|thing|things|of|more|other|time|times\b|at a time))",
    re.IGNORECASE,
)
_RUN_NUMBER_WORDS = re.compile(rf"\b(run\s+)({_NUMBER_PHRASE})\b", re.IGNORECASE)
_DIGIT_ALT = "|".join(_DIGIT_WORDS)
_WHOLE_ALT = "|".join(_WHOLE_WORDS)
_POINT_NUMBER = re.compile(
    rf"\b(\d+|{_WHOLE_ALT})\s+point\s+((?:\d|{_DIGIT_ALT})(?:\s+(?:\d|{_DIGIT_ALT}))*)\b",
    re.IGNORECASE,
)
_COMPONENT_INDEX = re.compile(
    rf"\b(resistor|capacitor|inductor|r|c|l)\s*(\d|{_DIGIT_ALT})\b"
    r"(?!\s*(?:k\b|m\b|ohm|kilo|mega|volt|v\b|\.\d|\d))",
    re.IGNORECASE,
)
_KILO = re.compile(r"(\d+(?:\.\d+)?)\s*(?:kilo[\s-]*ohms?|kilohms?|k[\s-]*ohms?|k\b)", re.IGNORECASE)
_MEGA = re.compile(r"(\d+(?:\.\d+)?)\s*(?:mega[\s-]*ohms?|megohms?)", re.IGNORECASE)
_THOUSANDS_COMMA = re.compile(r"(?<=\d),(?=\d{3}\b)")
_COMPONENT_LETTER = {"resistor": "R", "capacitor": "C", "inductor": "L"}


def words_to_int(phrase: str) -> int | None:
    """"forty seven" -> 47, "two thousand two hundred" -> 2200. None if it is not a number."""
    total = current = 0
    seen = False
    for word in re.split(r"[\s-]+", phrase.lower()):
        if word == "and":
            continue
        if word in _UNIT_WORDS:
            current += _UNIT_WORDS[word]
        elif word in _TENS_WORDS:
            current += _TENS_WORDS[word]
        elif word == "hundred":
            current = max(current, 1) * 100
        elif word == "thousand":
            total += max(current, 1) * 1000
            current = 0
        else:
            return None
        seen = True
    return total + current if seen else None


def _number_words(match: re.Match[str]) -> str:
    value = words_to_int(match.group(1))
    return str(value) if value is not None else match.group(0)


def _value_number_words(match: re.Match[str]) -> str:
    value = words_to_int(match.group(2))
    return f"{match.group(1)}{value}" if value is not None else match.group(0)


def _run_number_words(match: re.Match[str]) -> str:
    value = words_to_int(match.group(2))
    return f"{match.group(1)}{value}" if value is not None else match.group(0)


def _point_number(match: re.Match[str]) -> str:
    whole = match.group(1)
    whole = _WHOLE_WORDS.get(whole.lower(), whole)
    fraction = "".join(_DIGIT_WORDS.get(w.lower(), w) for w in match.group(2).split())
    return f"{whole}.{fraction}"


def _component_index(match: re.Match[str]) -> str:
    prefix = match.group(1).lower()
    letter = _COMPONENT_LETTER.get(prefix, prefix.upper())
    index = match.group(2)
    return f"{letter}{_DIGIT_WORDS.get(index.lower(), index)}"


def normalize_speech(text: str, profile: Profile | None = None) -> str:
    """Rewrite common speech-recognizer forms into the forms the parser knows.

    The profile's speech fixes run first (for example "register" becomes "resistor"). The
    number-word clean-up that follows is shared by every profile.
    """
    compiled = _compiled(profile or _default_profile())
    for pattern, target in compiled.fixes:
        text = pattern.sub(target, text)
    text = _THOUSANDS_COMMA.sub("", text)
    text = _POINT_NUMBER.sub(_point_number, text)
    if compiled.number_unit is not None:
        text = compiled.number_unit.sub(_number_words, text)
    text = _RUN_NUMBER_WORDS.sub(_run_number_words, text)
    text = _NUMBER_AFTER_VERB.sub(_value_number_words, text)
    text = _COMPONENT_INDEX.sub(_component_index, text)
    text = _MEGA.sub(lambda m: f"{m.group(1)}M", text)
    text = _KILO.sub(lambda m: f"{m.group(1)}k", text)
    return text


def find_run_number(text: str) -> int | None:
    """The run number named in the text (for example "Run 7: ..."), or None."""
    run_match = re.search(r'run\s*(\d+)', text, re.IGNORECASE)
    return int(run_match.group(1)) if run_match else None


def parse_narration(
    text: str, profile: Profile | None = None, timestamp: datetime | None = None
) -> Narration | None:
    """Parse a voice narration into structured data.

    Examples:
        "Swapped the 10k resistor for 4.7k, output voltage now reads 3.1."
        "Changed R1 from 10000 to 4700 ohms, voltage now 5.6V."
    """
    profile = profile or _default_profile()
    cleaned = normalize_speech(text, profile)
    found_run = find_run_number(cleaned)
    run_number = found_run if found_run is not None else 1

    timestamp = timestamp or clock.now()

    changes = _extract_changes(cleaned, run_number, profile)
    measurements = _extract_measurements(cleaned, run_number, profile)

    # The clauses of the cleaned text line up with those of the original words unless the clean-up
    # changed the punctuation. If they do not line up, a span cites the whole narration.
    raw_clauses = _clauses(text)
    if len(raw_clauses) != len(_clauses(cleaned)):
        raw_clauses = []
    used = {change.clause for change in changes} | {measurement.clause for measurement in measurements}
    notes = extract_notes(text, raw_clauses, used, profile)

    return Narration(
        run_number=run_number,
        timestamp=timestamp,
        changes=changes,
        measurements=measurements,
        raw_text=text,
        clauses=raw_clauses,
        notes=notes,
    )


# ---- Clauses: what a span cites -------------------------------------------------------------
# "Changed R1 to 1000 ohms, voltage now 4.2" has two clauses. A span cites the clause that said it,
# so the engine's validator can splice exactly those words back in as evidence. Clauses end at
# , . ; ! ? (not inside a number such as 5.2 or 3,300) and at the words "and", "then", "but",
# "because", "although" and "however", so a remark after "but" is not lost inside a change's clause.

_CLAUSE_BREAK = re.compile(r"(?:(?<!\d)[.,;!?]|[.,;!?](?!\d)|\s+(?:and|then|but|because|although|however)\s+)")


def _clauses(text: str) -> list[tuple[int, int]]:
    """Character ranges of the non-empty clauses of ``text``, whitespace trimmed."""
    ranges: list[tuple[int, int]] = []
    start = 0
    for match in [*_CLAUSE_BREAK.finditer(text), None]:
        end = match.start() if match else len(text)
        segment = text[start:end]
        lead = len(segment) - len(segment.lstrip())
        trimmed = segment.strip()
        if trimmed:
            ranges.append((start + lead, start + lead + len(trimmed)))
        start = match.end() if match else len(text)
    return ranges


def _clause_index(clauses: list[tuple[int, int]], offset: int) -> int:
    for index, (start, end) in enumerate(clauses):
        if start <= offset < end:
            return index
    for index, (start, _) in enumerate(clauses):
        if offset < start:
            return max(index - 1, 0)
    return max(len(clauses) - 1, 0)


# ---- Profile-driven extraction ---------------------------------------------------------------
# What counts as a change or a measurement comes from the profile (notebook/profiles). The rules
# below only apply them. Rules are compiled once per profile content.


@dataclass(frozen=True)
class _CompiledChange:
    rule: ChangeRule
    regex: re.Pattern[str]
    variable: Variable | None


@dataclass(frozen=True)
class _CompiledMeasurement:
    rule: MeasurementRule
    regex: re.Pattern[str]


@dataclass(frozen=True)
class _Compiled:
    changes: list[_CompiledChange]
    measurements: list[_CompiledMeasurement]
    fixes: list[tuple[re.Pattern[str], str]]
    number_unit: re.Pattern[str] | None  # a spoken number followed by one of the profile's unit words


_COMPILED: dict[str, _Compiled] = {}


def _default_profile() -> Profile:
    return registry.get(DEFAULT_PROFILE_ID)


def _compiled(profile: Profile) -> _Compiled:
    key = profile.content_hash()
    found = _COMPILED.get(key)
    if found is not None:
        return found
    changes = []
    for rule in profile.change_rules:
        variable = profile.variable(rule.variable) if rule.variable else None
        prefixes = variable.prefixes if variable is not None else ""
        words = tuple(variable.allowed) if variable is not None else ()
        changes.append(_CompiledChange(rule, re.compile(expand(rule.pattern, prefixes, words), re.IGNORECASE), variable))
    measurements = [
        _CompiledMeasurement(rule, re.compile(expand(rule.pattern), re.IGNORECASE))
        for rule in profile.measurement_rules
    ]
    fixes = [(re.compile(rf"\b{re.escape(f.source)}\b", re.IGNORECASE), f.target) for f in profile.speech_fixes]
    tokens = profile.unit_tokens()
    number_unit = (
        re.compile(rf"\b({_NUMBER_PHRASE})\b(?=\s*(?:{'|'.join(tokens)}))", re.IGNORECASE) if tokens else None
    )
    found = _Compiled(changes, measurements, fixes, number_unit)
    if len(_COMPILED) > 64:
        _COMPILED.clear()
    _COMPILED[key] = found
    return found


_NAME_STOP_WORDS = {"the", "a", "an", "my", "our", "its", "this", "that", "it", "and", "then", "but", "also", "now", "so"}


def _slug(text: str) -> str:
    """"The oven temperature" becomes "oven_temperature": a stable name to pair spans across runs."""
    words = re.findall(r"[a-z0-9]+", text.lower())
    while words and words[0] in _NAME_STOP_WORDS:
        words.pop(0)
    return "_".join(words)[:30]


def _entity_name(raw: str, profile: Profile | None = None) -> str:
    """"r1" and "R1" become "R1". Words like "resistor" and "it" mean the profile's default entity."""
    profile = profile or _default_profile()
    if profile.default_entity and raw.lower() in {w.lower() for w in profile.default_entity_words}:
        return profile.default_entity
    if re.fullmatch(profile.entity_pattern, raw):
        return raw.upper()
    return raw


def _scaled(value: str, prefix: str | None, variable: Variable | None) -> float:
    number = float(value)
    return number * variable.scale_for(prefix) if variable is not None and prefix else number


def _extract_changes(text: str, run_number: int, profile: Profile | None = None) -> list[Change]:
    """Extract changes from text using the profile's change rules."""
    profile = profile or _default_profile()
    changes: list[Change] = []
    used: list[tuple[int, int]] = []

    clauses = _clauses(text)

    for compiled in _compiled(profile).changes:
        rule = compiled.rule
        for m in compiled.regex.finditer(text):
            if any(start < m.end() and m.start() < end for start, end in used):
                continue
            groups = m.groupdict()
            if rule.predicate_template is not None:
                raw_entity = groups.get("entity") or groups.get("component") or ""
                component = groups.get("component") or raw_entity
                if component.lower() in {w.lower() for w in rule.exclude_words}:
                    continue
                entity = _entity_name(raw_entity, profile) if rule.normalize_entity else raw_entity
                if not re.fullmatch(r"[A-Za-z0-9_]+", entity):
                    entity = _slug(entity)
                predicate = rule.predicate_template.format(component=_slug(component), entity=_slug(raw_entity or component))
                if not entity or not predicate.strip("_"):
                    continue
                try:
                    new_stated = float(groups["new"]) if groups.get("new") else None
                    old_stated = float(groups["old"]) if groups.get("old") else None
                except ValueError:
                    continue  # "1.2.3" and similar are not numbers
                used.append((m.start(), m.end()))
                where = m.start("new") if groups.get("new") else m.start("entity") if groups.get("entity") else m.start()
                changes.append(Change(entity, predicate, old_stated, new_stated, _clause_index(clauses, where)))
                continue
            new_value: float | str
            old_value: float | str | None
            if compiled.variable is not None and compiled.variable.kind == "choice":
                # A choice is a word the profile allows, kept in the profile's lower case spelling.
                new_value = groups["new"].lower()
                old_value = groups["old"].lower() if groups.get("old") else None
            else:
                try:
                    new_value = _scaled(groups["new"], groups.get("new_prefix"), compiled.variable)
                    old_value = (
                        _scaled(groups["old"], groups.get("old_prefix"), compiled.variable)
                        if groups.get("old") else None
                    )
                except ValueError:
                    continue  # "1.2.3" and similar are not numbers
            used.append((m.start(), m.end()))
            raw_entity = rule.entity or groups.get("entity") or profile.default_entity or ""
            entity = _entity_name(raw_entity, profile) if rule.normalize_entity and not rule.entity else raw_entity
            assert rule.variable is not None
            changes.append(Change(
                entity, rule.variable, old_value, new_value, _clause_index(clauses, m.start("new"))
            ))

    return changes


def _extract_measurements(text: str, run_number: int, profile: Profile | None = None) -> list[Measurement]:
    """Extract measurements from text using the profile's measurement rules.

    A number is recorded once, even when several rules match it (for example "voltage 5.4V").
    Fallback rules apply only to a variable that no other rule found.
    """
    profile = profile or _default_profile()
    measurements: list[Measurement] = []
    seen_positions: set[int] = set()
    clauses = _clauses(text)

    def record(m: re.Match[str], variable_id: str | None, template: str | None = None) -> None:
        if m.start("value") in seen_positions:
            return
        if variable_id is None:
            name = _slug(m.group("name")) if template else ""
            if not name:
                return
            variable_id = template.format(name=name) if template else name
        seen_positions.add(m.start("value"))
        measurements.append(Measurement(
            entity_key=variable_id,
            predicate=variable_id,
            value=float(m.group("value")),
            clause=_clause_index(clauses, m.start("value")),
        ))

    compiled = _compiled(profile).measurements
    for item in compiled:
        if not item.rule.fallback:
            for m in item.regex.finditer(text):
                record(m, item.rule.variable, item.rule.predicate_template)
    for item in compiled:
        if item.rule.fallback and not any(m.predicate == item.rule.variable for m in measurements):
            for m in item.regex.finditer(text):
                record(m, item.rule.variable)

    return measurements


def _parse_resistance(value: str, unit: str) -> float:
    """Parse a resistance value with an optional k or M prefix (electronics profile)."""
    variable = _default_profile().variable("resistance_ohms")
    return _scaled(value, unit or None, variable)


MEASUREMENT_DURATION = timedelta(milliseconds=1)
NOTE_PREFIX = "note_"


def _byte_range(narration: Narration, clause: int) -> tuple[int, int]:
    """Byte range of one clause of the narration. The whole narration when clauses are unknown."""
    total = len(narration.raw_text.encode("utf-8"))
    if not narration.clauses or clause >= len(narration.clauses):
        return 0, total
    start, end = narration.clauses[clause]
    low = len(narration.raw_text[:start].encode("utf-8"))
    high = len(narration.raw_text[:end].encode("utf-8"))
    return (low, high) if high > low else (0, total)


def clause_bytes(narration: Narration, clause: int) -> tuple[int, int]:
    """Byte range a span about this clause cites."""
    return _byte_range(narration, clause)


def narration_to_span(narration: Narration, span_index: int = 0) -> list[ProvenanceSpan]:
    """Convert a Narration to ProvenanceSpans the engine can reason over.

    - ``entity_key`` is the component or variable itself ("R1", "voltage_v"), the same in every
      run, so the engine's conflict check can pair a span with the one from an earlier run.
    - A parameter holds from this run until a later run changes it, so its interval is open.
    - A measurement is an observation, so it is valid only for an instant.
    - A change that states its old value ("from 4700 to 2200") also gets a ``prior`` span: the old
      value, valid until this run. If an earlier run said something different, the engine flags it.
    - Each span cites the clause that said it, so the validator splices exactly those words back.
    """
    spans: list[ProvenanceSpan] = []
    source = f"voice:narration:{narration.run_number}"
    moment = narration.timestamp

    for i, change in enumerate(narration.changes):
        start, end = _byte_range(narration, change.clause)
        spans.append(ProvenanceSpan(
            span_id=f"run:{narration.run_number}:change:{i}",
            source_title=source,
            byte_start=start,
            byte_end=end,
            entity_key=change.entity_key,
            claim_predicate=change.predicate,
            value=None if change.new_value is None else str(change.new_value),
            valid_from=moment,
            valid_to=None,
            recorded_at=moment,
        ))

    prior = 0
    for change in narration.changes:
        if change.old_value is None:
            continue
        start, end = _byte_range(narration, change.clause)
        spans.append(ProvenanceSpan(
            span_id=f"run:{narration.run_number}:prior:{prior}",
            source_title=source,
            byte_start=start,
            byte_end=end,
            entity_key=change.entity_key,
            claim_predicate=change.predicate,
            value=str(change.old_value),
            valid_from=None,
            valid_to=moment,
            recorded_at=moment,
        ))
        prior += 1

    for i, measurement in enumerate(narration.measurements):
        start, end = _byte_range(narration, measurement.clause)
        spans.append(ProvenanceSpan(
            span_id=f"run:{narration.run_number}:meas:{i}",
            source_title=source,
            byte_start=start,
            byte_end=end,
            entity_key=measurement.entity_key,
            claim_predicate=measurement.predicate,
            value=str(measurement.value),
            valid_from=moment,
            valid_to=moment + MEASUREMENT_DURATION,
            recorded_at=moment,
        ))

    # A note is the speaker's own words, so it is valid for the instant it was said. Each note has
    # its own entity key, so the engine never pairs two notes as a contradiction.
    for i, note in enumerate(narration.notes):
        start, end = _byte_range(narration, note.clause)
        spans.append(ProvenanceSpan(
            span_id=f"run:{narration.run_number}:note:{i}",
            source_title=source,
            byte_start=start,
            byte_end=end,
            entity_key=f"note-{narration.run_number}-{i}",
            claim_predicate=f"{NOTE_PREFIX}{note.category}",
            value=note.text,
            valid_from=moment,
            valid_to=moment + MEASUREMENT_DURATION,
            recorded_at=moment,
        ))

    return spans
