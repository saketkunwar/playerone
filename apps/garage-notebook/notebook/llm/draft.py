"""Drafting new profile vocabulary with the model, for the owner to approve.

The model proposes only *variables*: an id, a label, a kind, words people say, and for a choice its
allowed words. It never writes a rule. The rules are made here from fixed templates, the result is
validated as a whole profile, and nothing is saved until the owner approves the draft. A draft is
a new user profile built from a base profile; a built-in profile is never changed.

The draft, its diff and the diff's SHA-256 are written to the hash-chained event log when it is made,
and again with the owner's decision.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, ValidationError

from ..profiles import Profile, ProfileError, parse_profile
from ..profiles.model import ID_PATTERN
from .client import Reply

DRAFT_PROMPT_VERSION = "draft-v1"
MAX_NEW_VARIABLES = 8
MAX_DESCRIPTION_CHARS = 1000
_LABEL = re.compile(r"[A-Za-z][A-Za-z0-9 \-]{0,39}")


class DraftError(ValueError):
    """The draft cannot be used. The message says why and is safe to show."""


class DraftedVariable(BaseModel):
    """What the model may say about one new variable. Nothing else is read from its answer."""

    model_config = ConfigDict(extra="forbid")

    id: StrictStr = Field(pattern=ID_PATTERN)
    label: StrictStr
    kind: Literal["parameter", "measurement", "choice"]
    unit: StrictStr = Field(default="", max_length=10)
    aliases: list[StrictStr] = Field(default_factory=list, max_length=6)
    unit_words: list[StrictStr] = Field(default_factory=list, max_length=6)
    allowed: list[StrictStr] = Field(default_factory=list, max_length=12)
    better: Literal["higher", "lower", "neutral"] = "neutral"


class DraftReply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variables: list[DraftedVariable] = Field(max_length=MAX_NEW_VARIABLES)


_INSTRUCTIONS = """You help extend the vocabulary of a workshop notebook. The owner describes what they want to record.
List the new variables to add. Answer with one JSON object and nothing else:
{"variables": [{"id": "...", "label": "...", "kind": "choice" | "parameter" | "measurement", ...}]}

For each variable:
  "id"         lower case letters, digits and underscores, starting with a letter, such as grain_type
  "label"      a short name, letters, digits, spaces and hyphens only
  "kind"       "choice" for one of a few words (a wood, a finish); "parameter" for a number the owner sets;
               "measurement" for a number the owner reads off
  "allowed"    for a choice only: 2 to 12 lower case words, letters and hyphens only
  "unit"       for a number: a short unit such as mm or rpm (optional)
  "unit_words" for a number: words that follow it when spoken, such as "millimetres" (a parameter needs at least one)
  "aliases"    other words people say for the variable (at least one)
  "better"     "higher" or "lower" for a measurement where that is clear, else "neutral"

Do not repeat a variable that already exists. Do not write rules or patterns. Add at most %d variables.
If the description asks for nothing you can express this way, answer {"variables": []}."""


def system_prompt(base: Profile) -> str:
    existing = ", ".join(v.id for v in base.variables) or "none"
    return "\n".join([_INSTRUCTIONS % MAX_NEW_VARIABLES, "", f"Project type: {base.name}. {base.description}".strip(), f"Existing variable ids: {existing}"])


def user_prompt(description: str) -> str:
    return "Description from the owner:\n" + description.strip()


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


def _words(items: list[str]) -> list[str]:
    return sorted({w.strip().lower() for w in items if w.strip()})


def _alternatives(words: list[str]) -> str:
    return "|".join(re.escape(w) for w in sorted(words, key=lambda w: (-len(w), w)))


def _name_words(variable: DraftedVariable) -> list[str]:
    """The words a sentence uses to name the variable: its label, aliases and id."""
    words = [variable.label.lower(), *[a.lower() for a in variable.aliases], variable.id.replace("_", " ")]
    return list(dict.fromkeys(w.strip() for w in words if w.strip()))


def rules_for(variable: DraftedVariable) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Change rules and measurement rules for a variable, from fixed templates. The model writes no pattern."""
    names = _alternatives(_name_words(variable))
    entity = _slug(variable.id)
    if variable.kind == "choice":
        return [
            {"id": f"{variable.id}_from", "variable": variable.id, "entity": entity,
             "pattern": rf"(?:{names})\s+(?:went\s+|changed\s+|moved\s+|switched\s+)?from\s+<<old_choice>>\s+to\s+<<new_choice>>"},
            {"id": f"{variable.id}_is", "variable": variable.id, "entity": entity,
             "pattern": rf"(?:{names})\s+(?:is\s+|was\s+|now\s+|to\s+)?<<new_choice>>"},
        ], []
    units = _alternatives(_words([*variable.unit_words, *([variable.unit] if re.fullmatch(r"[A-Za-z]{1,6}", variable.unit) else [])]))
    if variable.kind == "parameter":
        return [
            {"id": f"{variable.id}_is", "variable": variable.id, "entity": entity,
             "pattern": rf"(?:{names})\s+(?:is\s+|was\s+|now\s+|to\s+|at\s+)?<<new>>\s*(?:{units})"},
        ], []
    return [], [{"id": f"{variable.id}_reading", "variable": variable.id, "pattern": rf"(?:{names})\s*<<filler>><<value>>"}]


def _variable_json(variable: DraftedVariable) -> dict[str, Any]:
    label = variable.label.strip()
    spoken = {"spoken_change": f"{label} is {{value}}."} if variable.kind == "choice" else {}
    if variable.kind == "parameter":
        spoken = {"spoken_change": f"{label} set to {{value:g}} {variable.unit}.".replace(" .", ".")}
    if variable.kind == "measurement":
        spoken = {"spoken": f"{label} reads {{value:g}} {variable.unit}.".replace(" .", ".")}
    data: dict[str, Any] = {"id": variable.id, "label": label, "kind": variable.kind, **spoken}
    if variable.kind == "choice":
        data["allowed"] = _words(variable.allowed)
        data["aliases"] = _words(variable.aliases)
        return data
    data["unit"] = variable.unit
    data["aliases"] = _words(variable.aliases)
    data["unit_words"] = _words(variable.unit_words)
    if variable.kind == "measurement":
        data["better"] = variable.better
    return data


def check_variables(base: Profile, drafted: list[DraftedVariable]) -> None:
    """Refuse anything the templates cannot turn into safe rules. Raises DraftError."""
    existing = {v.id for v in base.variables}
    seen: set[str] = set()
    for v in drafted:
        if v.id in existing or v.id in seen:
            raise DraftError(f"The variable id {v.id!r} is already used.")
        seen.add(v.id)
        if not _LABEL.fullmatch(v.label.strip()):
            raise DraftError(f"{v.id}: the label {v.label!r} must be letters, digits, spaces and hyphens.")
        for word in [*v.aliases, *v.unit_words]:
            if not re.fullmatch(r"[A-Za-z][A-Za-z \-]{0,29}", word):
                raise DraftError(f"{v.id}: {word!r} must be letters, spaces and hyphens only.")
        if not v.aliases:
            raise DraftError(f"{v.id}: give at least one word people say for it.")
        if v.kind == "choice":
            if not 2 <= len(_words(v.allowed)) <= 12:
                raise DraftError(f"{v.id}: a choice needs 2 to 12 allowed words.")
            if v.unit or v.unit_words:
                raise DraftError(f"{v.id}: a choice has no unit.")
        else:
            if v.allowed:
                raise DraftError(f"{v.id}: only a choice has allowed words.")
            if v.kind == "parameter" and not (v.unit_words or re.fullmatch(r"[A-Za-z]{1,6}", v.unit)):
                raise DraftError(f"{v.id}: a number the owner sets needs a unit word, so a sentence can be told apart.")


def apply_diff(base: Profile, new_id: str, diff: dict[str, Any]) -> Profile:
    """The new profile: the base with the diff's variables and rules added. Deterministic."""
    data = base.model_dump(mode="json", by_alias=True)
    data["id"] = new_id
    data["name"] = f"{base.name} (extended)"[:60]
    data["version"] = 1
    data["variables"] = [*data["variables"], *diff["variables"]]
    data["change_rules"] = [*data["change_rules"], *diff["change_rules"]]
    data["measurement_rules"] = [*data["measurement_rules"], *diff["measurement_rules"]]
    return parse_profile(data, source="the draft")


def diff_hash(diff: dict[str, Any]) -> str:
    canonical = json.dumps(diff, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass
class Draft:
    """A drafted profile, ready to show and to approve."""

    base_id: str
    new_id: str
    description: str
    diff: dict[str, Any]
    diff_sha256: str
    profile_sha256: str
    model: dict[str, Any] = field(default_factory=dict)

    def payload(self) -> dict[str, Any]:
        return {"base": self.base_id, "new_id": self.new_id, "description": self.description, "diff": self.diff,
                "diff_sha256": self.diff_sha256, "profile_sha256": self.profile_sha256, "model": self.model}


def parse_reply(text: str) -> DraftReply:
    body = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL)
    if fenced:
        body = fenced.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise DraftError("The model did not answer with the requested JSON.")
    try:
        return DraftReply.model_validate(json.loads(body[start : end + 1]))
    except (ValueError, ValidationError):
        raise DraftError("The model's answer is not in the requested form.") from None


def build_draft(base: Profile, new_id: str, description: str, drafted: list[DraftedVariable], model: dict[str, Any] | None = None) -> Draft:
    """Turn the model's variables into a validated draft. Raises DraftError (or ProfileError) when it cannot."""
    if not drafted:
        raise DraftError("The model proposed no new variables for that description.")
    check_variables(base, drafted)
    changes: list[dict[str, Any]] = []
    measures: list[dict[str, Any]] = []
    for variable in drafted:
        c, m = rules_for(variable)
        changes += c
        measures += m
    diff = {"variables": [_variable_json(v) for v in drafted], "change_rules": changes, "measurement_rules": measures}
    try:
        profile = apply_diff(base, new_id, diff)
    except ProfileError as exc:
        raise DraftError(str(exc)) from None
    return Draft(base.id, new_id, description, diff, diff_hash(diff), profile.content_hash(), model or {})


def draft_profile(
    base: Profile, new_id: str, description: str, ask: Callable[[str, str], Reply],
) -> Draft:
    """Ask the model for new variables and build the draft. ``ask(system, user)`` makes the model call."""
    description = description.strip()
    if not description:
        raise DraftError("Describe what you want to record.")
    if len(description) > MAX_DESCRIPTION_CHARS:
        raise DraftError(f"The description is longer than {MAX_DESCRIPTION_CHARS} characters.")
    if not re.fullmatch(ID_PATTERN, new_id):
        raise DraftError("The new profile id must be lower case letters, digits and underscores, starting with a letter.")
    reply = ask(system_prompt(base), user_prompt(description))
    parsed = parse_reply(reply.text)
    record = {"model": reply.model, "prompt_version": DRAFT_PROMPT_VERSION, "cached": reply.cached, "input_tokens": reply.input_tokens,
              "output_tokens": reply.output_tokens, "latency_s": round(reply.latency_s, 3)}
    return build_draft(base, new_id, description, parsed.variables, record)
