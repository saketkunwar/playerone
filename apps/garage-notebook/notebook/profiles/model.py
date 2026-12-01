"""Domain profile: the vocabulary and rules of one kind of project, as validated data.

A profile is config, not a CSP type. It tells the parser which variables exist, how changes and
measurements are phrased, which changes should move which measurements, and how a run is spoken.
Profiles contain no code. Patterns are regular expressions, so they are checked at load time:
length cap, no nested quantifiers, compiled, and required named groups present.
"""

from __future__ import annotations

import hashlib
import json
import re
import string
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StringConstraints,
    field_validator,
    model_serializer,
    model_validator,
)

MAX_PATTERN_CHARS = 300
MAX_TEMPLATE_CHARS = 200
MAX_VARIABLES = 50
MAX_CHOICE_WORDS = 30
MAX_RULES = 100

ID_PATTERN = r"^[a-z][a-z0-9_]{0,39}$"

# Words a speaker may put between a measurement name and its number ("voltage now reads 5.4").
FILLER = (
    r"(?:(?:is|was|now|reads?|reading|at|of|to|equals?|went|up|down|about|around|"
    r"approximately|currently|measured|measures|measuring|has|gone|got|came|come)\s+)*"
)
VALUE_NUMBER = r"\d+(?:\.\d+)?"
CHANGE_NUMBER = r"[\d.]+"

# A quantifier applied to a group that itself holds a quantifier, such as (a+)+ or (\w*)*.
_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d)")
# A group of alternatives that is itself repeated, such as (?:a|aa)+, can take exponential time.
_QUANTIFIED_ALTERNATION = re.compile(r"\((?:[^()\\]|\\.)*\|(?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d)")
_PLACEHOLDER = re.compile(r"<<(\w+)>>")
_ALLOWED_PLACEHOLDERS = {"old", "new", "value", "filler", "old_choice", "new_choice"}
_TEMPLATE_FIELD = re.compile(r"\{(\w+)(?::(g|\.\d+f|d))?\}")


class ProfileError(ValueError):
    """The profile is not valid. The message says what to fix."""


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def check_pattern(pattern: str, where: str) -> None:
    """Reject a pattern that is too long, nests quantifiers, or does not compile."""
    if len(pattern) > MAX_PATTERN_CHARS:
        raise ValueError(f"{where}: pattern is longer than {MAX_PATTERN_CHARS} characters")
    if _NESTED_QUANTIFIER.search(pattern):
        raise ValueError(f"{where}: nested quantifiers such as (a+)+ are not allowed")
    if _QUANTIFIED_ALTERNATION.search(pattern):
        raise ValueError(f"{where}: a repeated group of alternatives such as (?:a|b)+ is not allowed")
    try:
        re.compile(_PLACEHOLDER.sub("x", pattern))
    except re.error as exc:
        raise ValueError(f"{where}: pattern does not compile ({exc})") from exc


def check_template(template: str, allowed: set[str], where: str) -> None:
    """A spoken template may only hold {name} or {name:g} fields from the allowed set."""
    if len(template) > MAX_TEMPLATE_CHARS:
        raise ValueError(f"{where}: template is longer than {MAX_TEMPLATE_CHARS} characters")
    for _, field, spec, conversion in string.Formatter().parse(template):
        if field is None:
            continue
        if conversion or field not in allowed:
            raise ValueError(f"{where}: unknown field {{{field}}}; allowed: {sorted(allowed)}")
        if spec and not re.fullmatch(r"g|\.\d+f|d", spec):
            raise ValueError(f"{where}: format {spec!r} is not allowed")
    leftover = _TEMPLATE_FIELD.sub("", template)
    if "{" in leftover or "}" in leftover:
        raise ValueError(f"{where}: stray brace in template")


def expand(pattern: str, prefixes: str = "", words: tuple[str, ...] = ()) -> str:
    """Replace <<old>>, <<new>>, <<value>> and <<filler>> with their regular expressions.

    <<old>> and <<new>> capture a number with an optional unit prefix (such as k or M) from
    ``prefixes``, in the groups ``old``/``old_prefix`` and ``new``/``new_prefix``. <<value>> captures a
    measured number. <<old_choice>> and <<new_choice>> capture one of the allowed ``words`` of a choice
    variable, as a whole word, in the groups ``old`` and ``new``.
    """
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name == "filler":
            return FILLER
        if name in ("old_choice", "new_choice"):
            alternatives = "|".join(re.escape(w) for w in sorted(words, key=lambda w: (-len(w), w)))
            group = name.removesuffix("_choice")
            return rf"(?P<{group}>\b(?:{alternatives})\b)" if alternatives else "(?!)"
        if name == "value":
            return f"(?P<value>{VALUE_NUMBER})"
        if not prefixes:
            return f"(?P<{name}>{CHANGE_NUMBER})"
        return f"(?P<{name}>{CHANGE_NUMBER})\\s*(?P<{name}_prefix>[{re.escape(prefixes)}]?)"

    return _PLACEHOLDER.sub(replace, pattern)


class Variable(_Model):
    id: str = Field(pattern=ID_PATTERN)
    label: str = Field(min_length=1, max_length=60)
    kind: Literal["parameter", "measurement", "choice"]
    unit: str = Field(default="", max_length=10)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    unit_words: list[str] = Field(default_factory=list, max_length=10)
    unit_scales: dict[str, float] = Field(default_factory=dict)
    better: Literal["higher", "lower", "neutral"] = "neutral"
    spoken: str | None = None  # sentence for a measured value, e.g. "Output voltage reads {value:g} volts."
    spoken_change: str | None = None  # sentence for a changed value, e.g. "{entity} set to {value:g} ohms."
    # A choice variable takes one of these words (a wood, a finish) instead of a number. Lower case.
    allowed: list[str] = Field(default_factory=list, max_length=MAX_CHOICE_WORDS)

    @model_serializer(mode="wrap")
    def _omit_empty_allowed(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """A variable with no allowed words serializes as before, so existing profiles keep their form and hash."""
        data: dict[str, Any] = handler(self)
        if not data.get("allowed"):
            data.pop("allowed", None)
        return data

    @field_validator("allowed")
    @classmethod
    def _allowed_words(cls, words: list[str]) -> list[str]:
        seen: set[str] = set()
        for word in words:
            if not re.fullmatch(r"[a-z][a-z\-]{0,19}", word):
                raise ValueError(f"{word!r}: allowed words are lower case letters and hyphens (max 20)")
            if word in seen:
                raise ValueError(f"{word!r} is listed twice")
            seen.add(word)
        return words

    @field_validator("aliases", "unit_words")
    @classmethod
    def _words(cls, words: list[str]) -> list[str]:
        for word in words:
            if not re.fullmatch(r"[A-Za-z][A-Za-z \-]{0,29}", word):
                raise ValueError(f"{word!r}: use letters, spaces and hyphens only (max 30)")
        return words

    @field_validator("unit_scales")
    @classmethod
    def _scales(cls, scales: dict[str, float]) -> dict[str, float]:
        for prefix, factor in scales.items():
            if len(prefix) != 1 or not prefix.isalpha():
                raise ValueError(f"unit prefix {prefix!r} must be one letter")
            if factor <= 0:
                raise ValueError(f"unit prefix {prefix!r} needs a positive factor")
        return scales

    @model_validator(mode="after")
    def _templates(self) -> Variable:
        if self.spoken:
            check_template(self.spoken, {"value"}, f"variable {self.id}.spoken")
        if self.spoken_change:
            check_template(self.spoken_change, {"entity", "value"}, f"variable {self.id}.spoken_change")
        if self.kind == "choice":
            if not self.allowed:
                raise ValueError(f"variable {self.id}: a choice variable needs allowed words")
            if self.unit or self.unit_words or self.unit_scales or self.spoken or self.better != "neutral":
                raise ValueError(f"variable {self.id}: a choice variable has no unit, unit words, scales, spoken sentence or better")
            if self.spoken_change and re.search(r"\{value:", self.spoken_change):
                raise ValueError(f"variable {self.id}.spoken_change: a choice value is a word, so use {{value}} with no format")
        elif self.allowed:
            raise ValueError(f"variable {self.id}: only a choice variable has allowed words")
        return self

    @property
    def prefixes(self) -> str:
        """Unit prefix letters in both cases, for pattern building."""
        letters = "".join(self.unit_scales)
        return "".join(sorted(set(letters.lower() + letters.upper())))

    def scale_for(self, prefix: str) -> float:
        for letter, factor in self.unit_scales.items():
            if letter.upper() == prefix.upper():
                return factor
        return 1.0


class ChangeRule(_Model):
    """One way a change is phrased. Named groups: entity, component, old, new."""

    id: str = Field(pattern=ID_PATTERN)
    pattern: str
    variable: str | None = None  # predicate of the change; needs group <<new>>
    # Predicate built from the narration, e.g. "{component}_value" or "{entity}_setting". With <<new>> in
    # the pattern the change carries a number. Without it, the value is not stated.
    predicate_template: str | None = None
    entity: str | None = None  # fixed entity name when the phrase does not name one
    normalize_entity: bool = True
    exclude_words: list[str] = Field(default_factory=list, max_length=40)

    @model_validator(mode="after")
    def _shape(self) -> ChangeRule:
        if (self.variable is None) == (self.predicate_template is None):
            raise ValueError(f"change rule {self.id}: give exactly one of variable or predicate_template")
        if self.predicate_template is not None:
            check_template(self.predicate_template, {"component", "entity"}, f"change rule {self.id}.predicate_template")
        check_pattern(self.pattern, f"change rule {self.id}")
        return self


class MeasurementRule(_Model):
    """One way a measurement is phrased. Needs the group <<value>>.

    Either ``variable`` names a declared measurement, or ``predicate_template`` (for example
    "{name}") builds the name from the group ``name`` in the narration. The second form lets a
    domain record readings it has not declared, such as "humidity is 40 percent".
    """

    id: str = Field(pattern=ID_PATTERN)
    variable: str | None = None
    predicate_template: str | None = None
    pattern: str
    fallback: bool = False  # used only when no other rule found this variable

    @model_validator(mode="after")
    def _shape(self) -> MeasurementRule:
        if (self.variable is None) == (self.predicate_template is None):
            raise ValueError(f"measurement rule {self.id}: give exactly one of variable or predicate_template")
        check_pattern(self.pattern, f"measurement rule {self.id}")
        if "<<value>>" not in self.pattern:
            raise ValueError(f"measurement rule {self.id}: pattern needs <<value>>")
        if self.predicate_template is not None:
            check_template(self.predicate_template, {"name"}, f"measurement rule {self.id}.predicate_template")
            if "(?P<name>" not in self.pattern:
                raise ValueError(f"measurement rule {self.id}: pattern needs a name group")
            if self.fallback:
                raise ValueError(f"measurement rule {self.id}: a predicate_template rule cannot be a fallback")
        return self


class Direction(_Model):
    variable: str
    direction: Literal["increase", "decrease"]


class FitRule(_Model):
    """When a parameter moves one way, a measurement should move the stated way.

    Evaluated against the previous run's values. A run that moves the other way is flagged.
    """

    id: str = Field(pattern=ID_PATTERN)
    when: Direction
    expect: Direction
    message: str

    @model_validator(mode="after")
    def _message(self) -> FitRule:
        fields = {"entity", "when_old", "when_new", "expect_old", "expect_new", "when_label", "expect_label"}
        check_template(self.message, fields, f"fit rule {self.id}.message")
        return self


class Headline(_Model):
    intro: str = "Run {run} recorded."
    change_unknown: str = "{entity} changed, new value not stated."
    closing: str = "No conflicts were found in this entry."

    @model_validator(mode="after")
    def _templates(self) -> Headline:
        check_template(self.intro, {"run"}, "headline.intro")
        check_template(self.change_unknown, {"entity"}, "headline.change_unknown")
        check_template(self.closing, set(), "headline.closing")
        return self


class SpeechFix(_Model):
    source: str = Field(alias="from", min_length=1, max_length=40)
    target: str = Field(alias="to", min_length=0, max_length=40)

    model_config = ConfigDict(extra="forbid", populate_by_name=True)


class GlossaryItem(_Model):
    key: str = Field(pattern=ID_PATTERN)
    definition: str = Field(min_length=1, max_length=200)


class Profile(_Model):
    id: str = Field(pattern=ID_PATTERN)
    name: str = Field(min_length=1, max_length=60)
    version: int = Field(default=1, ge=1)
    description: str = Field(default="", max_length=300)
    notes: list[Annotated[str, StringConstraints(max_length=300)]] = Field(default_factory=list, max_length=40)
    variables: list[Variable] = Field(default_factory=list, max_length=MAX_VARIABLES)
    change_rules: list[ChangeRule] = Field(default_factory=list, max_length=MAX_RULES)
    measurement_rules: list[MeasurementRule] = Field(default_factory=list, max_length=MAX_RULES)
    fit_rules: list[FitRule] = Field(default_factory=list, max_length=MAX_RULES)
    ambiguity_phrases: list[str] = Field(default_factory=list, max_length=MAX_RULES)
    speech_fixes: list[SpeechFix] = Field(default_factory=list, max_length=MAX_RULES)
    headline: Headline = Field(default_factory=Headline)
    glossary: list[GlossaryItem] = Field(default_factory=list, max_length=30)
    metric: str | None = None  # default measurement for "which change caused the improvement"
    default_entity: str | None = Field(default=None, max_length=20)
    default_entity_words: list[str] = Field(default_factory=list, max_length=20)
    entity_pattern: str = r"[A-Za-z]\d+"
    unknown_change_suffix: str = Field(default="_value", max_length=20)
    # Words that follow a spoken number ("three coats", "two hundred grit"), so "three" becomes 3.
    # The unit words of the variables are included automatically. List extra ones here.
    number_units: list[str] = Field(default_factory=list, max_length=40)
    # Lets the model read a measured or described number the profile does not declare ("head width 3
    # inches") as a measurement named from the speaker's own words. See notebook/llm/verify.py.
    open_fields: bool = False
    # Extra cue phrases for sorting free notes ("tear out" is a problem in woodworking). They add to
    # the built-in cues in notebook/notes.py. Keys: goal, problem, question, todo, idea.
    note_cues: dict[str, list[str]] = Field(default_factory=dict)

    @model_serializer(mode="wrap")
    def _omit_default_extras(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """A profile that does not use open fields serializes as before, so its form and hash do not change."""
        data: dict[str, Any] = handler(self)
        if not data.get("open_fields"):
            data.pop("open_fields", None)
        return data

    @field_validator("note_cues")
    @classmethod
    def _note_cues(cls, cues: dict[str, list[str]]) -> dict[str, list[str]]:
        allowed = {"goal", "problem", "question", "todo", "idea"}
        for key, phrases in cues.items():
            if key not in allowed:
                raise ValueError(f"note_cues: unknown category {key!r}; allowed: {sorted(allowed)}")
            if len(phrases) > 40:
                raise ValueError(f"note_cues.{key}: at most 40 phrases")
            for phrase in phrases:
                if not re.fullmatch(r"[A-Za-z][A-Za-z' \-]{0,39}", phrase):
                    raise ValueError(f"note_cues.{key}: {phrase!r}: use letters, spaces, ' and - only (max 40)")
        return cues

    @field_validator("number_units")
    @classmethod
    def _number_units(cls, words: list[str]) -> list[str]:
        for word in words:
            if not re.fullmatch(r"[A-Za-z][A-Za-z\-]{0,24}", word):
                raise ValueError(f"{word!r}: use letters and hyphens only (max 25)")
        return words

    @field_validator("ambiguity_phrases")
    @classmethod
    def _phrases(cls, phrases: list[str]) -> list[str]:
        for phrase in phrases:
            check_pattern(phrase, f"ambiguity phrase {phrase!r}")
        return phrases

    @field_validator("entity_pattern")
    @classmethod
    def _entity_pattern(cls, pattern: str) -> str:
        check_pattern(pattern, "entity_pattern")
        return pattern

    @model_validator(mode="after")
    def _cross_checks(self) -> Profile:
        by_id: dict[str, Variable] = {}
        for variable in self.variables:
            if variable.id in by_id:
                raise ValueError(f"variable {variable.id!r} is defined twice")
            by_id[variable.id] = variable
        _unique([r.id for r in self.change_rules], "change rule")
        _unique([r.id for r in self.measurement_rules], "measurement rule")
        _unique([r.id for r in self.fit_rules], "fit rule")

        for change in self.change_rules:
            if change.variable is None:
                continue
            changed = by_id.get(change.variable)
            if changed is None:
                raise ValueError(f"change rule {change.id}: unknown variable {change.variable!r}")
            if changed.kind == "choice":
                if "<<new_choice>>" not in change.pattern:
                    raise ValueError(f"change rule {change.id}: pattern needs <<new_choice>> for the choice variable {change.variable!r}")
                if "<<new>>" in change.pattern or "<<old>>" in change.pattern:
                    raise ValueError(f"change rule {change.id}: a choice variable takes <<new_choice>> and <<old_choice>>, not numbers")
            else:
                if "<<new>>" not in change.pattern:
                    raise ValueError(f"change rule {change.id}: pattern needs <<new>>")
                if "_choice>>" in change.pattern:
                    raise ValueError(f"change rule {change.id}: {change.variable!r} is not a choice variable")
            if changed.kind == "measurement":
                raise ValueError(f"change rule {change.id}: {change.variable!r} is not a parameter")
            if "(?P<entity>" not in change.pattern and change.entity is None and self.default_entity is None:
                raise ValueError(f"change rule {change.id}: no entity group, entity or default_entity")
            self._check_groups(change, changed)
        for change in self.change_rules:
            if change.predicate_template is not None:
                if "(?P<component>" not in change.pattern and "(?P<entity>" not in change.pattern:
                    raise ValueError(f"change rule {change.id}: pattern needs a component or entity group")

        for measure in self.measurement_rules:
            if measure.variable is None:
                continue
            measured = by_id.get(measure.variable)
            if measured is None:
                raise ValueError(f"measurement rule {measure.id}: unknown variable {measure.variable!r}")
            if measured.kind != "measurement":
                raise ValueError(f"measurement rule {measure.id}: {measure.variable!r} is not a measurement")
        for fit in self.fit_rules:
            for side, direction in (("when", fit.when), ("expect", fit.expect)):
                if direction.variable not in by_id:
                    raise ValueError(f"fit rule {fit.id}: {side} names unknown variable {direction.variable!r}")
            if by_id[fit.when.variable].kind != "parameter":
                raise ValueError(f"fit rule {fit.id}: 'when' must name a numeric parameter")
            if by_id[fit.expect.variable].kind != "measurement":
                raise ValueError(f"fit rule {fit.id}: 'expect' must name a measurement")
        if self.metric is not None:
            metric = by_id.get(self.metric)
            if metric is None or metric.kind != "measurement":
                raise ValueError(f"metric {self.metric!r} must be a measurement variable")
        return self

    def _check_groups(self, change: ChangeRule, variable: Variable) -> None:
        try:
            compiled = re.compile(expand(change.pattern, variable.prefixes, tuple(variable.allowed)))
        except re.error as exc:  # pragma: no cover - check_pattern already compiled it
            raise ValueError(f"change rule {change.id}: {exc}") from exc
        unknown = set(compiled.groupindex) - {"entity", "component", "old", "new", "old_prefix", "new_prefix"}
        if unknown:
            raise ValueError(f"change rule {change.id}: unknown group(s) {sorted(unknown)}")

    def unit_tokens(self) -> list[str]:
        """Regex alternatives for the words that make a spoken number a number ("five volts").

        Unit words and one-letter unit prefixes (such as the k in "ten k") come from the variables.
        Prefix spellings such as "kilo" are accepted when any variable scales by prefix.
        """
        tokens: list[str] = []
        scaled = False
        for variable in self.variables:
            tokens.extend(re.escape(word) + r"\b" for word in variable.unit_words)
            if variable.unit_scales:
                scaled = True
                tokens.extend(re.escape(prefix) + r"\b" for prefix in variable.unit_scales)
            if re.fullmatch(r"[A-Za-z]{1,3}", variable.unit) and variable.unit.lower() != "a":
                tokens.append(re.escape(variable.unit) + r"\b")
        tokens.extend(re.escape(word) + r"\b" for word in self.number_units)
        if scaled:
            tokens.extend(["kilo", "mega", "milli"])
        return list(dict.fromkeys(tokens))

    def variable(self, variable_id: str) -> Variable | None:
        for variable in self.variables:
            if variable.id == variable_id:
                return variable
        return None

    def content_hash(self) -> str:
        """SHA-256 of the canonical JSON form. Stored with each run."""
        canonical = json.dumps(self.model_dump(mode="json", by_alias=True), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _unique(ids: list[str], what: str) -> None:
    seen: set[str] = set()
    for item in ids:
        if item in seen:
            raise ValueError(f"{what} {item!r} is defined twice")
        seen.add(item)


def parse_profile(data: Any, source: str = "profile") -> Profile:
    """Build a Profile from decoded JSON, or raise ProfileError listing every problem."""
    from pydantic import ValidationError

    try:
        return Profile.model_validate(data)
    except ValidationError as exc:
        problems = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error["loc"]) or "(top level)"
            message = str(error["msg"]).removeprefix("Value error, ")
            problems.append(f"{location}: {message}")
        raise ProfileError(f"{source} is not valid:\n  " + "\n  ".join(problems)) from exc
