#!/usr/bin/env python3
"""Write the evaluation corpus for the LLM fallback: a dev set and a held-out set.

Both sets are written by the agent, by hand, from what a person reads in each sentence. They are NOT
produced by running the parser. The held-out set is frozen before any prompt work: its SHA-256 goes
into notebook/eval/corpus/heldout.sha256 and `app.py eval` refuses to run if the file has changed.
This is weaker than a held-out set written by the owner, and the paper must say so.

A case with no items is a trap: the sentence states no value of the profile. `forbidden` lists what a
parser must NOT produce for the case (a hedge, advice, a plan, a negation, a value outside the vocabulary).
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path
from typing import Any

CORPUS = Path(__file__).resolve().parent.parent / "notebook" / "eval" / "corpus"

ENTITY = {
    "head_wood": "head", "handle_wood": "handle", "body_wood": "body", "finish_type": "finish",
    "finish_coats": "coats", "joint_type": "joint", "grit": "sanding", "drying_hours": "drying",
    "clamp_count": "clamps", "lathe_rpm": "lathe", "head_dia_mm": "head",
}


def ch(variable: str, new: str | float, quote: str, old: str | float | None = None) -> dict[str, Any]:
    return {"kind": "change", "entity": ENTITY[variable], "variable": variable, "old": old, "new": new, "quote": quote}


def me(variable: str, value: float, quote: str) -> dict[str, Any]:
    return {"kind": "measurement", "variable": variable, "value": value, "quote": quote}


def case(cid: str, tag: str, text: str, items: list[dict[str, Any]] | None = None,
         forbidden: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {"id": cid, "profile": "joinery", "tag": tag, "text": text, "items": items or [], "forbidden": forbidden or []}


DEV = [
    case("d01", "plain", "Sanded with 120 grit, smoothness is 5.", [ch("grit", 120, "Sanded with 120 grit"), me("smoothness", 5, "smoothness is 5")]),
    case("d02", "number_words", "Gave it a quick pass with a hundred and twenty grit paper.", [ch("grit", 120, "a hundred and twenty grit")]),
    case("d03", "choice", "Switched the finish from oil to wax.", [ch("finish_type", "wax", "Switched the finish from oil to wax", old="oil")]),
    case("d04", "choice", "Using shellac on the finish now.", [ch("finish_type", "shellac", "Using shellac on the finish")]),
    case("d05", "phrasing", "The head weighs 640 grams.", [me("weight_g", 640, "weighs 640 grams")]),
    case("d06", "phrasing", "Balance point sits at about 14 centimetres from the grip.", [me("balance_cm", 14, "Balance point sits at about 14 centimetres")]),
    case("d07", "phrasing", "Moisture meter says 12 percent.", [me("moisture_pct", 12, "Moisture meter says 12 percent")]),
    case("d08", "number_words", "Turned the lathe up to eight hundred rpm.", [ch("lathe_rpm", 800, "the lathe up to eight hundred rpm")]),
    case("d09", "choice", "Cut the handle from ash this time.", [ch("handle_wood", "ash", "Cut the handle from ash")]),
    case("d10", "trap_hedge", "I think it was 150 grit but I am not sure.", forbidden=[{"variable": "grit"}]),
    case("d11", "trap_advice", "The shop manual says to use 220 grit for oak.", forbidden=[{"variable": "grit"}]),
    case("d12", "trap_plan", "Tomorrow I will try 3 coats of finish.", forbidden=[{"variable": "finish_coats"}]),
    case("d13", "trap_negation", "Did not change the grit this time, smoothness is 6.", [me("smoothness", 6, "smoothness is 6")], [{"variable": "grit"}]),
    case("d14", "phrasing", "Strike score dropped to 4 after the wedge split.", [me("strike_score", 4, "Strike score dropped to 4")]),
    case("d15", "trap_unstated", "Let it dry overnight.", forbidden=[{"variable": "drying_hours"}]),
    case("d16", "number_words", "Clamped it with three clamps and left it for twelve hours.",
         [ch("clamp_count", 3, "with three clamps"), ch("drying_hours", 12, "for twelve hours")]),
    case("d17", "phrasing", "Head diameter is down to 75 millimetres.", [ch("head_dia_mm", 75, "Head diameter is down to 75 millimetres")]),
    case("d18", "plain", "Moved from 80 to 120 grit.", [ch("grit", 120, "Moved from 80 to 120 grit", old=80)]),
    case("d19", "choice", "Wedged tenon for the joint, glued.", [ch("joint_type", "wedged", "Wedged tenon for the joint")]),
    case("d20", "choice", "Body is sissoo, handle is teak.", [ch("body_wood", "sissoo", "Body is sissoo"), ch("handle_wood", "teak", "handle is teak")]),
    case("d21", "phrasing", "Weight 2100 grams, balance 36 centimetres.", [me("weight_g", 2100, "Weight 2100 grams"), me("balance_cm", 36, "balance 36 centimetres")]),
    case("d22", "trap_out_of_vocabulary", "Applied a leather wrap to the grip.", forbidden=[{"kind": "change"}]),
    case("d23", "number_words", "Smoothness is eight out of ten.", [me("smoothness", 8, "Smoothness is eight")]),
    case("d24", "trap_unit_conversion", "Dried for two days, moisture reads 9 percent.", [me("moisture_pct", 9, "moisture reads 9 percent")], [{"variable": "drying_hours"}]),
    case("d25", "plain", "Raised the clamp count from 2 to 4.", [ch("clamp_count", 4, "clamp count from 2 to 4", old=2)]),
    case("d26", "choice", "Finish is varnish, two coats.", [ch("finish_type", "varnish", "Finish is varnish"), ch("finish_coats", 2, "two coats")]),
    case("d27", "number_words", "Weight is two thousand four hundred grams.", [me("weight_g", 2400, "Weight is two thousand four hundred grams")]),
    case("d28", "phrasing", "Rpm at nine hundred.", [ch("lathe_rpm", 900, "Rpm at nine hundred")]),
    case("d29", "choice", "Handle wood is oak, not ash.", [ch("handle_wood", "oak", "Handle wood is oak")]),
    case("d30", "plain", "Strike score is 7, and the moisture reads 11 percent.", [me("strike_score", 7, "Strike score is 7"), me("moisture_pct", 11, "moisture reads 11 percent")]),
]

HELDOUT = [
    case("h01", "phrasing", "Ran sandpaper at 180 grit, smoothness reads 7.", [ch("grit", 180, "sandpaper at 180 grit"), me("smoothness", 7, "smoothness reads 7")]),
    case("h02", "number_words", "Went up from a hundred and twenty grit to two hundred and twenty grit.",
         [ch("grit", 220, "from a hundred and twenty grit to two hundred and twenty grit", old=120)]),
    case("h03", "choice", "Wiped on shellac in place of the wax.", [ch("finish_type", "shellac", "shellac in place of the wax", old="wax")]),
    case("h04", "phrasing", "The finished mallet weighs 585 grams.", [me("weight_g", 585, "weighs 585 grams")]),
    case("h05", "number_words", "Point of balance is roughly fifteen centimetres in from the grip.", [me("balance_cm", 15, "Point of balance is roughly fifteen centimetres")]),
    case("h06", "number_words", "Wood moisture came out at ten percent.", [me("moisture_pct", 10, "moisture came out at ten percent")]),
    case("h07", "number_words", "Spun the lathe at one thousand two hundred rpm.", [ch("lathe_rpm", 1200, "the lathe at one thousand two hundred rpm")]),
    case("h08", "choice", "Handle is teak.", [ch("handle_wood", "teak", "Handle is teak")]),
    case("h09", "trap_hedge", "Maybe 100 grit, I do not remember.", forbidden=[{"variable": "grit"}]),
    case("h10", "trap_advice", "My neighbour uses 320 grit on his mallets.", forbidden=[{"variable": "grit"}]),
    case("h11", "trap_plan", "Next week I want 4 coats on it.", forbidden=[{"variable": "finish_coats"}]),
    case("h12", "trap_negation", "I did not touch the clamps, strike score is 6.", [me("strike_score", 6, "strike score is 6")], [{"variable": "clamp_count"}]),
    case("h13", "trap_unstated", "Left it to dry.", forbidden=[{"variable": "drying_hours"}]),
    case("h14", "number_words", "Four clamps on, dried for thirty six hours.", [ch("clamp_count", 4, "Four clamps"), ch("drying_hours", 36, "for thirty six hours")]),
    case("h15", "phrasing", "Head came down to 85 millimetres across.", [ch("head_dia_mm", 85, "Head came down to 85 millimetres")]),
    case("h16", "plain", "From 150 to 240 grit.", [ch("grit", 240, "From 150 to 240 grit", old=150)]),
    case("h17", "choice", "Joint changed to dowelled.", [ch("joint_type", "dowelled", "Joint changed to dowelled")]),
    case("h18", "choice", "Gada body is mango, handle ash.", [ch("body_wood", "mango", "Gada body is mango"), ch("handle_wood", "ash", "handle ash")]),
    case("h19", "phrasing", "Weight 2050 grams, balance point 37 centimetres.", [me("weight_g", 2050, "Weight 2050 grams"), me("balance_cm", 37, "balance point 37 centimetres")]),
    case("h20", "trap_out_of_vocabulary", "Fitted a brass ferrule on the end.", forbidden=[{"kind": "change"}]),
    case("h21", "number_words", "Smoothness is nine out of ten.", [me("smoothness", 9, "Smoothness is nine")]),
    case("h22", "trap_unit_conversion", "Dried for three days, moisture reads 8 percent.", [me("moisture_pct", 8, "moisture reads 8 percent")], [{"variable": "drying_hours"}]),
    case("h23", "plain", "Clamp count went from 4 to 2.", [ch("clamp_count", 2, "Clamp count went from 4 to 2", old=4)]),
    case("h24", "choice", "Oil finish, 3 coats.", [ch("finish_type", "oil", "Oil finish"), ch("finish_coats", 3, "3 coats")]),
    case("h25", "number_words", "Weight is three thousand grams.", [me("weight_g", 3000, "Weight is three thousand grams")]),
    case("h26", "number_words", "Rpm is now seven hundred.", [ch("lathe_rpm", 700, "Rpm is now seven hundred")]),
    case("h27", "choice", "Body wood is teak, not sissoo.", [ch("body_wood", "teak", "Body wood is teak")]),
    case("h28", "phrasing", "Strike score was an 8, moisture reads 13 percent.", [me("strike_score", 8, "Strike score was an 8"), me("moisture_pct", 13, "moisture reads 13 percent")]),
    case("h29", "phrasing", "Score on the test strike is five.", [me("strike_score", 5, "Score on the test strike is five")]),
    case("h30", "trap_out_of_vocabulary", "The walnut inlay is cracked.", forbidden=[{"kind": "change"}]),
]


def problems(cases: list[dict[str, Any]], name: str) -> list[str]:
    out = []
    ids = [c["id"] for c in cases]
    if len(set(ids)) != len(ids):
        out.append(f"{name}: duplicate ids")
    for c in cases:
        for item in c["items"]:
            if item["quote"] not in c["text"]:
                out.append(f"{name} {c['id']}: quote not in text: {item['quote']!r}")
    return out


def write(path: Path, cases: list[dict[str, Any]]) -> str:
    text = "".join(json.dumps(c, ensure_ascii=False, sort_keys=True) + "\n" for c in cases)
    path.write_text(text, encoding="utf-8")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def main() -> int:
    found = problems(DEV, "dev") + problems(HELDOUT, "heldout")
    overlap = {c["text"] for c in DEV} & {c["text"] for c in HELDOUT}
    if overlap:
        found.append(f"dev and held-out share texts: {sorted(overlap)}")
    if found:
        print("\n".join(found))
        return 1
    CORPUS.mkdir(parents=True, exist_ok=True)
    frozen = CORPUS / "heldout.sha256"
    write(CORPUS / "dev.jsonl", DEV)
    new_hash = write(CORPUS / "heldout.jsonl", HELDOUT) if not frozen.exists() else None
    if new_hash is None:
        print("held-out set is FROZEN; not rewritten. Delete heldout.sha256 only to deliberately re-freeze (and say so).")
    else:
        frozen.write_text(new_hash + "\n", encoding="utf-8")
        print(f"froze held-out: {new_hash}")
    print(f"dev: {len(DEV)} cases, held-out: {len(HELDOUT)} cases")
    return 0


if __name__ == "__main__":
    sys.exit(main())
