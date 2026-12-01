#!/usr/bin/env python3
"""Write the joinery demo narrations and their hand-written expected results.

The data below is authored by hand. Every number is an illustrative placeholder, not a measurement.
The script checks that each quote is a verbatim substring of its narration, then writes:

  notebook/demos/<demo id>.txt              one "Run N: ..." line per run (what `app.py demo` reads)
  notebook/demos/<demo id>.expected.json    the expected items, earcon, headline phrase and question

The expected results are the answer key. They are written from what a person reads in each sentence,
not from the parser's output. Do not regenerate them from the engine.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

DEMOS = Path(__file__).resolve().parent.parent / "notebook" / "demos"
OK = "CHIME_VERIFIED"
ALERT = "ALERT_CONFLICT"


def ch(entity: str, variable: str, new: str | float, quote: str, old: str | float | None = None) -> dict[str, Any]:
    return {"kind": "change", "entity": entity, "variable": variable, "old": old, "new": new, "quote": quote}


def me(variable: str, value: float, quote: str) -> dict[str, Any]:
    return {"kind": "measurement", "variable": variable, "value": value, "quote": quote}


def run(
    n: int, phase: str, body: str, items: list[dict[str, Any]], headline: str, earcon: str = OK,
    asks: bool = False, note: str | None = None, forbidden: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "run": n, "phase": phase, "text": f"Run {n}: {body}", "items": items,
        "expect": {"earcon": earcon, "headline_contains": headline, "asks_question": asks},
    }
    if note:
        out["note"] = note
    if forbidden:
        out["forbidden"] = forbidden
    return out


MALLET = [
    run(1, "Stock", "Went with sissoo for the mallet head, moisture meter says 14 percent.",
        [ch("head", "head_wood", "sissoo", "Went with sissoo for the mallet head"), me("moisture_pct", 14, "moisture meter says 14 percent")],
        "Head wood is sissoo"),
    run(2, "Stock", "Chose ash for the handle.",
        [ch("handle", "handle_wood", "ash", "Chose ash for the handle")], "Handle wood is ash"),
    run(3, "Stock", "Rough cut the head block and it came out at 640 grams.",
        [me("weight_g", 640, "came out at 640 grams")], "Weight is 640 grams"),
    run(4, "Shaping and sanding", "Sanded with 80 grit, smoothness is 3.",
        [ch("sanding", "grit", 80, "Sanded with 80 grit"), me("smoothness", 3, "smoothness is 3")], "Sanding with 80 grit"),
    run(5, "Shaping and sanding", "Switched to 120 grit, smoothness now 5.",
        [ch("sanding", "grit", 120, "Switched to 120 grit"), me("smoothness", 5, "smoothness now 5")], "Sanding with 120 grit"),
    run(6, "Shaping and sanding", "Sanded from 120 to 220 grit, smoothness now 8, weight is 590 grams.",
        [ch("sanding", "grit", 220, "Sanded from 120 to 220 grit", old=120), me("smoothness", 8, "smoothness now 8"),
         me("weight_g", 590, "weight is 590 grams")], "Sanding with 220 grit"),
    run(7, "Handle joint", "Cut the mortise and put in a wedged tenon, the joint feels tight.",
        [ch("joint", "joint_type", "wedged", "put in a wedged tenon")], "Joint is wedged"),
    run(8, "Handle joint", "Test fit with a dowelled joint instead, it wobbles.",
        [ch("joint", "joint_type", "dowelled", "a dowelled joint instead")], "Joint is dowelled"),
    run(9, "Handle joint", "Went back to the wedged tenon, strike score is 6.",
        [ch("joint", "joint_type", "wedged", "Went back to the wedged tenon"), me("strike_score", 6, "strike score is 6")],
        "Joint is wedged"),
    run(10, "Glue-up", "Glued up with 2 clamps, let it dry for 12 hours.",
        [ch("clamps", "clamp_count", 2, "with 2 clamps"), ch("drying", "drying_hours", 12, "dry for 12 hours")],
        "Multiple changes in run 10: clamps, drying", ALERT,
        note="Two things changed in one run. A true conflict by the notebook's one-change-per-run rule."),
    run(11, "Glue-up", "Went from 2 clamps to 1 clamp, moisture reads 12 percent.",
        [ch("clamps", "clamp_count", 1, "from 2 clamps to 1 clamp", old=2), me("moisture_pct", 12, "moisture reads 12 percent")],
        "Clamp count is 1",
        note="The old value 2 equals run 10's value, so this is consistent and not a conflict."),
    run(12, "Glue-up", "Dried the same time as last time, moisture reads 9 percent.",
        [me("moisture_pct", 9, "moisture reads 9 percent")], "Moisture reads 9 percent",
        note="'The same time as last time' states no value. It must NOT become a drying_hours item.",
        forbidden=[{"variable": "drying_hours"}]),
    run(13, "Finishing", "Applied oil to the head and handle.",
        [ch("finish", "finish_type", "oil", "Applied oil")], "Finish is oil"),
    run(14, "Finishing", "Put on two coats, smoothness reads 9.",
        [ch("coats", "finish_coats", 2, "Put on two coats"), me("smoothness", 9, "smoothness reads 9")], "2 coats of finish"),
    run(15, "Finishing", "Switched the finish from oil to wax, it feels nicer.",
        [ch("finish", "finish_type", "wax", "Switched the finish from oil to wax", old="oil")],
        "better than which run?", ALERT, asks=True,
        note="'Nicer' without a run to compare with: the notebook asks which run."),
    run(16, "Finishing", "Buffed it out, it weighs 585 grams and the balance point sits about 14 centimetres from the grip.",
        [me("weight_g", 585, "weighs 585 grams"), me("balance_cm", 14, "balance point sits about 14 centimetres")],
        "Weight is 585 grams"),
    run(17, "Test strikes and fixes", "First test strikes on scrap, the strike test scored 7.",
        [me("strike_score", 7, "strike test scored 7")], "Strike test scores 7 out of ten"),
    run(18, "Test strikes and fixes", "Swapped the handle from ash to oak, strike score now 5.",
        [ch("handle", "handle_wood", "oak", "Swapped the handle from ash to oak", old="ash"), me("strike_score", 5, "strike score now 5")],
        "Handle wood is oak"),
    run(19, "Test strikes and fixes", "Swapped the handle from sissoo to ash, strike score now 8.",
        [ch("handle", "handle_wood", "ash", "Swapped the handle from sissoo to ash", old="sissoo"), me("strike_score", 8, "strike score now 8")],
        "handle was oak after run 18, but run 19 says it was sissoo before the change", ALERT,
        note="Run 18 left the handle as oak. Saying it was sissoo before the change is a real conflict."),
    run(20, "Test strikes and fixes", "Strike score fell to 4 because the wedge split the tenon.",
        [me("strike_score", 4, "Strike score fell to 4")], "Strike test scores 4 out of ten"),
    run(21, "Test strikes and fixes", "Re-cut a thinner wedge and glued it up with 2 clamps, strike score is 8.",
        [ch("clamps", "clamp_count", 2, "with 2 clamps"), me("strike_score", 8, "strike score is 8")], "Clamp count is 2"),
    run(22, "Test strikes and fixes", "Left it to dry for 48 hours, moisture reads 8 percent.",
        [ch("drying", "drying_hours", 48, "dry for 48 hours"), me("moisture_pct", 8, "moisture reads 8 percent")], "Dried for 48 hours"),
    run(23, "Test strikes and fixes", "Weight is 580 grams, balance point is fourteen point five centimetres from the grip, strike score is nine.",
        [me("weight_g", 580, "Weight is 580 grams"), me("balance_cm", 14.5, "balance point is fourteen point five centimetres"),
         me("strike_score", 9, "strike score is nine")], "Weight is 580 grams"),
    run(24, "Test strikes and fixes", "Strike score is 9, nicer than run 17.",
        [me("strike_score", 9, "Strike score is 9")], "Strike test scores 9 out of ten",
        note="'Nicer than run 17' names its comparison run, so it is not ambiguous."),
]

GADA = [
    run(1, "Stock and turning", "Chose sissoo for the gada body, moisture reads 16 percent.",
        [ch("body", "body_wood", "sissoo", "Chose sissoo for the gada body"), me("moisture_pct", 16, "moisture reads 16 percent")],
        "Body wood is sissoo"),
    run(2, "Stock and turning", "Rough turned at 600 rpm, weight is 2400 grams.",
        [ch("lathe", "lathe_rpm", 600, "at 600 rpm"), me("weight_g", 2400, "weight is 2400 grams")], "Lathe at 600 rpm"),
    run(3, "Stock and turning", "Ran it at nine hundred revs, no more chatter.",
        [ch("lathe", "lathe_rpm", 900, "at nine hundred revs")], "Lathe at 900 rpm"),
    run(4, "Drying and shaping", "Dried for 72 hours, moisture reads 12 percent.",
        [ch("drying", "drying_hours", 72, "Dried for 72 hours"), me("moisture_pct", 12, "moisture reads 12 percent")], "Dried for 72 hours"),
    run(5, "Drying and shaping", "Turned the head diameter from 90 to 80 millimetres, weight is 2100 grams.",
        [ch("head", "head_dia_mm", 80, "head diameter from 90 to 80 millimetres", old=90), me("weight_g", 2100, "weight is 2100 grams")],
        "Head diameter is 80 millimetres"),
    run(6, "Drying and shaping", "Took the head down to roughly 70 millimetres across, balance point is 38 centimetres from the grip.",
        [ch("head", "head_dia_mm", 70, "head down to roughly 70 millimetres"), me("balance_cm", 38, "balance point is 38 centimetres")],
        "Head diameter is 70 millimetres"),
    run(7, "Sanding", "Sanded with 80 grit, smoothness is 3.",
        [ch("sanding", "grit", 80, "Sanded with 80 grit"), me("smoothness", 3, "smoothness is 3")], "Sanding with 80 grit"),
    run(8, "Sanding", "Sanded from 80 to 150 grit, smoothness now 6, weight is 2050 grams.",
        [ch("sanding", "grit", 150, "Sanded from 80 to 150 grit", old=80), me("smoothness", 6, "smoothness now 6"),
         me("weight_g", 2050, "weight is 2050 grams")], "Sanding with 150 grit"),
    run(9, "Sanding", "Went to 220 grit, smoothness is 5.",
        [ch("sanding", "grit", 220, "Went to 220 grit"), me("smoothness", 5, "smoothness is 5")],
        "sanding went from 150 to 220 grit but smoothness fell from 6 to 5", ALERT,
        note="Finer grit should give a smoother surface. Smoothness fell, so the fit rule flags it."),
    run(10, "Sanding", "Checked again, smoothness is actually 8, I misread it.",
        [me("smoothness", 8, "smoothness is actually 8")], "Smoothness is 8 out of ten",
        note="A correction of run 9's reading. Words such as 'actually' sit outside the rule patterns."),
    run(11, "Finishing", "Applied oil, 2 coats.",
        [ch("finish", "finish_type", "oil", "Applied oil"), ch("coats", "finish_coats", 2, "2 coats")],
        "Multiple changes in run 11: coats, finish", ALERT),
    run(12, "Finishing", "Let it dry for 24 hours, moisture reads 10 percent.",
        [ch("drying", "drying_hours", 24, "dry for 24 hours"), me("moisture_pct", 10, "moisture reads 10 percent")], "Dried for 24 hours"),
    run(13, "Finishing", "Moved the finish over from oil to shellac, weight is 2040 grams.",
        [ch("finish", "finish_type", "shellac", "finish over from oil to shellac", old="oil"), me("weight_g", 2040, "weight is 2040 grams")],
        "Finish is shellac"),
    run(14, "Balance and fitting", "Balance point is 36 centimetres from the grip.",
        [me("balance_cm", 36, "Balance point is 36 centimetres")], "Balance point is 36 centimetres from the grip"),
    run(15, "Balance and fitting", "Drilled the grip and fitted a leather wrap, weight is 2120 grams.",
        [me("weight_g", 2120, "weight is 2120 grams")], "Weight is 2120 grams",
        note="A leather wrap is not a variable of the profile. It must NOT become a change item.",
        forbidden=[{"kind": "change"}]),
    run(16, "Balance and fitting", "Swung it against the post five times, no cracks, balance point is 36.5 centimetres from the grip.",
        [me("balance_cm", 36.5, "balance point is 36.5 centimetres")], "Balance point is 36.5 centimetres from the grip"),
    run(17, "Balance and fitting", "Weight is 2120 grams and it feels nicer.",
        [me("weight_g", 2120, "Weight is 2120 grams")], "better than which run?", ALERT, asks=True),
    run(18, "Wood test and final", "Changed the body wood from sissoo to oak for a test piece.",
        [ch("body", "body_wood", "oak", "body wood from sissoo to oak", old="sissoo")], "Body wood is oak"),
    run(19, "Wood test and final", "Went back to sissoo for the body.",
        [ch("body", "body_wood", "sissoo", "back to sissoo for the body")], "Body wood is sissoo"),
    run(20, "Wood test and final", "Final weight is 2110 grams, balance point is 36.5 centimetres from the grip, strike score is 9.",
        [me("weight_g", 2110, "weight is 2110 grams"), me("balance_cm", 36.5, "balance point is 36.5 centimetres"),
         me("strike_score", 9, "strike score is 9")], "Weight is 2110 grams"),
]

DEMO_SET = {
    "joinery-mallet": ("Mallet", MALLET),
    "joinery-gada": ("Gada", GADA),
}


def check(demo_id: str, runs: list[dict[str, Any]]) -> list[str]:
    problems = []
    for i, entry in enumerate(runs, 1):
        if entry["run"] != i:
            problems.append(f"{demo_id}: run {entry['run']} is out of order (expected {i})")
        for item in entry["items"]:
            if item["quote"] not in entry["text"]:
                problems.append(f"{demo_id} run {entry['run']}: quote not in text: {item['quote']!r}")
    return problems


def main() -> int:
    problems = [p for demo_id, (_, runs) in DEMO_SET.items() for p in check(demo_id, runs)]
    if problems:
        print("\n".join(problems))
        return 1
    for demo_id, (title, runs) in DEMO_SET.items():
        header = (f"# Joinery demo: {title} ({len(runs)} runs). Numbers are illustrative placeholders, not measurements.\n"
                  f"# Generated from scripts/build_joinery_demos.py. Expected results: {demo_id}.expected.json\n")
        (DEMOS / f"{demo_id}.txt").write_text(header + "\n".join(r["text"] for r in runs) + "\n", encoding="utf-8")
        document = {
            "demo_id": demo_id, "profile": "joinery", "title": title,
            "label": "Illustrative placeholder numbers. Not measurements.",
            "authored_by": "hand-written; the owner reviews the expected results",
            "runs": runs,
        }
        (DEMOS / f"{demo_id}.expected.json").write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"wrote {demo_id}: {len(runs)} runs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
