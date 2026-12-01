#!/usr/bin/env python3
"""Write notebook/profiles/builtin/joinery.json: the profile for the mallet and gada demos.

Written from the demo narrations (the dev material). It must not be tuned against the held-out set.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

OUT = Path(__file__).resolve().parent.parent / "notebook" / "profiles" / "builtin" / "joinery.json"

WOODS = ["sissoo", "oak", "ash", "teak", "mango"]
START = r"(?:switch(?:ed|ing)|chang(?:ed|ing)|swap(?:ped|ping)|went)"
DIAMETER_UNITS = r"(?:mm|millimet(?:re|er)s?)"


def choice(vid: str, label: str, allowed: list[str], spoken: str) -> dict[str, Any]:
    return {"id": vid, "label": label, "kind": "choice", "allowed": allowed, "spoken_change": spoken}


def param(vid: str, label: str, unit: str, spoken: str, **extra: object) -> dict[str, Any]:
    return {"id": vid, "label": label, "kind": "parameter", "unit": unit, "spoken_change": spoken, **extra}


def measure(vid: str, label: str, unit: str, spoken: str, **extra: object) -> dict[str, Any]:
    return {"id": vid, "label": label, "kind": "measurement", "unit": unit, "spoken": spoken, **extra}


def rule(rid: str, variable: str, entity: str, pattern: str) -> dict[str, Any]:
    return {"id": rid, "variable": variable, "entity": entity, "pattern": pattern}


profile = {
    "id": "joinery",
    "name": "Joinery (mallet and gada)",
    "version": 1,
    "description": "Wood, joints, sanding, finish and drying for turned and hand-cut pieces, with weight, balance and strike tests.",
    "variables": [
        choice("head_wood", "Head wood", WOODS, "Head wood is {value}."),
        choice("handle_wood", "Handle wood", WOODS, "Handle wood is {value}."),
        choice("body_wood", "Body wood", WOODS, "Body wood is {value}."),
        choice("finish_type", "Finish", ["oil", "wax", "shellac", "varnish"], "Finish is {value}."),
        choice("joint_type", "Joint", ["wedged", "dowelled", "glued"], "Joint is {value}."),
        param("grit", "Sanding grit", "grit", "Sanding with {value:g} grit.", aliases=["grit", "sandpaper"]),
        param("finish_coats", "Finish coats", "coats", "{value:g} coats of finish.", unit_words=["coat", "coats"]),
        param("drying_hours", "Drying time", "h", "Dried for {value:g} hours.", unit_words=["hour", "hours"]),
        param("clamp_count", "Clamp count", "", "Clamp count is {value:g}.", unit_words=["clamp", "clamps"]),
        param("lathe_rpm", "Lathe speed", "rpm", "Lathe at {value:g} rpm.", aliases=["revs", "revolutions"]),
        param("head_dia_mm", "Head diameter", "mm", "Head diameter is {value:g} millimetres.",
              unit_words=["millimetre", "millimetres", "millimeter", "millimeters"]),
        measure("weight_g", "Weight", "g", "Weight is {value:g} grams.", unit_words=["gram", "grams"]),
        measure("balance_cm", "Balance point", "cm", "Balance point is {value:g} centimetres from the grip.",
                unit_words=["centimetre", "centimetres", "centimeter", "centimeters"]),
        measure("moisture_pct", "Moisture", "%", "Moisture reads {value:g} percent.", unit_words=["percent"]),
        measure("smoothness", "Smoothness", "/10", "Smoothness is {value:g} out of ten.", aliases=["smoothness"], better="higher"),
        measure("strike_score", "Strike score", "/10", "Strike test scores {value:g} out of ten.", better="higher"),
    ],
    "change_rules": [
        rule("head_wood_for", "head_wood", "head", r"(?:pick(?:ed|ing)|chose|choose|us(?:ed|ing))\s+<<new_choice>>\s+for\s+the\s+(?:mallet\s+)?head"),
        rule("handle_wood_from", "handle_wood", "handle", START + r"\s+the\s+handle\s+from\s+<<old_choice>>\s+to\s+<<new_choice>>"),
        rule("handle_wood_for", "handle_wood", "handle", r"(?:pick(?:ed|ing)|chose|choose|us(?:ed|ing))\s+<<new_choice>>\s+for\s+the\s+handle"),
        rule("handle_wood_is", "handle_wood", "handle", r"handle(?:\s+wood)?\s+is\s+<<new_choice>>"),
        rule("body_wood_from", "body_wood", "body", START + r"\s+the\s+body\s+wood\s+from\s+<<old_choice>>\s+to\s+<<new_choice>>"),
        rule("body_wood_for", "body_wood", "body", r"(?:pick(?:ed|ing)|chose|choose|us(?:ed|ing))\s+<<new_choice>>\s+for\s+the\s+(?:gada\s+)?body"),
        rule("finish_from", "finish_type", "finish", START + r"\s+the\s+finish\s+from\s+<<old_choice>>\s+to\s+<<new_choice>>"),
        rule("finish_applied", "finish_type", "finish", r"appl(?:ied|ying)\s+<<new_choice>>"),
        rule("joint_tenon", "joint_type", "joint", r"(?:fit(?:ted|ting)|cut)\s+a\s+<<new_choice>>\s+tenon"),
        rule("joint_with", "joint_type", "joint", r"with\s+a\s+<<new_choice>>\s+joint"),
        rule("grit_from", "grit", "sanding",
             r"(?:sand(?:ed|ing)|switch(?:ed|ing)|chang(?:ed|ing)|went|moved)\s+(?:\w+\s+)?from\s+<<old>>\s*(?:grit\s+)?to\s+<<new>>\s*grit"),
        rule("grit_to", "grit", "sanding",
             r"(?:sand(?:ed|ing)|switch(?:ed|ing)|chang(?:ed|ing)|went|moved)\s+(?:\w+\s+)?(?:\w+\s+)?(?:with|to)\s+(?:about\s+)?<<new>>\s*grit"),
        rule("coats", "finish_coats", "coats", r"(?:appl(?:ied|ying)|add(?:ed|ing)|did|put on)\s+<<new>>\s*coats?"),
        rule("drying", "drying_hours", "drying", r"(?:let it dry|dried|drying|waited)\s+(?:for\s+)?<<new>>\s*hours?"),
        rule("clamps_from_to", "clamp_count", "clamps", r"from\s+<<old>>\s*clamps?\s+to\s+<<new>>\s*clamps?"),
        rule("clamp_count_from", "clamp_count", "clamps", r"clamps?(?:\s+count)?\s+(?:went\s+)?from\s+<<old>>\s+to\s+<<new>>"),
        rule("clamps_with", "clamp_count", "clamps", r"(?:with|using|used)\s+<<new>>\s*clamps?"),
        rule("lathe", "lathe_rpm", "lathe", r"(?:at|to|up to)\s+<<new>>\s*rpm"),
        rule("diameter_from", "head_dia_mm", "head", r"diameter\s+from\s+<<old>>\s+to\s+<<new>>\s*" + DIAMETER_UNITS),
        rule("diameter_to", "head_dia_mm", "head", r"diameter\s+(?:(?:is|now|was)\s+)?(?:(?:down\s+)?to\s+)?<<new>>\s*" + DIAMETER_UNITS),
    ],
    "measurement_rules": [
        {"id": "weight", "variable": "weight_g", "pattern": r"(?:weight|weighs)\s*<<filler>><<value>>"},
        {"id": "balance", "variable": "balance_cm", "pattern": r"balance(?:\s+point)?\s*<<filler>><<value>>"},
        {"id": "moisture", "variable": "moisture_pct", "pattern": r"moisture\s*<<filler>><<value>>"},
        {"id": "smooth", "variable": "smoothness", "pattern": r"smooth(?:ness)?\s*(?:score\s*)?<<filler>><<value>>"},
        {"id": "strike", "variable": "strike_score", "pattern": r"strike\s+score\s*<<filler>><<value>>"},
    ],
    "fit_rules": [
        {
            "id": "finer_grit_is_smoother",
            "when": {"variable": "grit", "direction": "increase"},
            "expect": {"variable": "smoothness", "direction": "increase"},
            "message": "{entity} went from {when_old:g} to {when_new:g} grit but smoothness fell from {expect_old:g} to {expect_new:g}. Check the surface.",
        }
    ],
    "ambiguity_phrases": [r"\bfeels?\s+(?:a lot\s+|much\s+)?smoother\b(?!\s+than)", r"\bnicer\b(?!\s+than)"],
    "speech_fixes": [{"from": "grid", "to": "grit"}],
    "glossary": [
        {"key": "run", "definition": "One work session on the piece, with what you changed and what you measured"},
        {"key": "grit", "definition": "The number on sandpaper. A higher number is finer paper"},
        {"key": "tenon", "definition": "The end of the handle that fits into the mortise in the head"},
        {"key": "gada", "definition": "A club turned from one block of wood, with a heavy head and a thin grip"},
    ],
    "metric": "smoothness",
    "number_units": ["grit"],
}

OUT.write_text(json.dumps(profile, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"wrote {OUT}")
