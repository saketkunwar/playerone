"""A starting point for a new domain: a small profile that already works."""

from __future__ import annotations

import re
from typing import Any

from .model import ID_PATTERN

NOTES = [
    "This file is a profile: the vocabulary and rules of one kind of project. It holds no code.",
    "Edit it, then check it with: python app.py profile validate data/profiles/<id>.json",
    "Try a sentence with: python app.py profile test <id> \"set the setting to 5, result is 7\"",
    "variables: what you change (kind parameter) and what you measure (kind measurement).",
    "change_rules: how a change is said. Patterns are regular expressions. <<new>> is the new number, "
    "<<old>> an old number you state (\"from 3 to 5\"). \"entity\" names the thing that changed.",
    "measurement_rules: how a reading is said. <<value>> is the number, <<filler>> allows words like 'now reads'.",
    "better: higher or lower says which direction is an improvement, for 'which change caused it'.",
    "fit_rules: optional. 'When X goes up, Y should go up.' A run that moves the other way is flagged.",
    "speech_fixes: words the phone mishears, for example {\"from\": \"grid\", \"to\": \"grit\"}.",
    "ambiguity_phrases: extra regular expressions for vague comparisons such as 'feels nicer'.",
    "Delete these notes when you no longer need them.",
]


def new_profile(profile_id: str, name: str | None = None) -> dict[str, Any]:
    """A minimal profile for ``profile_id`` that parses 'set the setting to N, result is M'."""
    if not re.fullmatch(ID_PATTERN, profile_id):
        raise ValueError(
            f"{profile_id!r} is not a valid id: use lowercase letters, digits and underscores, "
            "starting with a letter (max 40)"
        )
    return {
        "id": profile_id,
        "name": name or profile_id.replace("_", " ").capitalize(),
        "version": 1,
        "description": "Describe what you track here.",
        "notes": NOTES,
        "variables": [
            {
                "id": "setting", "label": "Setting", "kind": "parameter", "unit": "",
                "spoken_change": "Setting set to {value:g}.",
            },
            {
                "id": "result", "label": "Result", "kind": "measurement", "unit": "",
                "better": "higher", "spoken": "Result is {value:g}.",
            },
        ],
        "change_rules": [
            {"id": "set_setting", "variable": "setting", "entity": "setting",
             "pattern": "set (?:the )?setting (?:from <<old>> )?to <<new>>"},
        ],
        "measurement_rules": [
            {"id": "result", "variable": "result", "pattern": "result\\s*<<filler>><<value>>"},
        ],
        "metric": "result",
    }
