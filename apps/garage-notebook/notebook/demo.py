"""Demo script for the Garage Lab Notebook."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from capme.csp.earcon_rule import verified_cue
from capme.csp.models import CSP
from capme.epistemic.allen import interval_of, relation
from capme.epistemic.belnap import dominant, node_value
from capme.epistemic.conflicts import classified_pairs

from typing import TYPE_CHECKING

from notebook import csp_builder, service, tracer
from notebook.csp_validator import validate_csp_wrapper
from notebook.profiles import DEFAULT_PROFILE_ID, Profile, registry
from notebook.state import RunState, state_from_spans

if TYPE_CHECKING:
    from notebook.llm.fallback import LLMOutcome, Proposer


# What each seeded run must produce, per profile: (earcon, text the spoken headline must contain, asks a question).
EXPECTED: dict[str, dict[int, tuple[str, str, bool]]] = {
    "electronics": {
        1: ("CHIME_VERIFIED", "Run 1 recorded", False),
        2: ("CHIME_VERIFIED", "R1 set to 4700 ohms", False),
        3: ("CHIME_VERIFIED", "R1 set to 2200 ohms", False),
        4: ("CHIME_VERIFIED", "R1 set to 1000 ohms", False),
        5: ("CHIME_VERIFIED", "R1 set to 2200 ohms", False),
        6: ("CHIME_VERIFIED", "R1 set to 4700 ohms", False),
        7: ("ALERT_CONFLICT", "Multiple changes in run 7: C1, R1", False),
        8: ("ALERT_CONFLICT", "better than which run?", True),
        9: ("CHIME_VERIFIED", "R1 set to 4700 ohms", False),
        10: ("ALERT_CONFLICT", "R1 went from 4700 to 1000 ohms but output voltage also fell from 5.3 to 4.2 volts", False),
        # Found by the engine's Allen interval check, not by a domain rule.
        11: ("ALERT_CONFLICT", "R1 was 1000 after run 10, but run 11 says it was 10000 before the change", False),
    },
    "woodworking": {
        1: ("CHIME_VERIFIED", "Sanding with 120 grit. Smoothness is 4 out of ten", False),
        2: ("CHIME_VERIFIED", "Sanding with 220 grit", False),
        3: ("CHIME_VERIFIED", "2 coats of finish", False),
        4: ("ALERT_CONFLICT", "Multiple changes in run 4: finish, sanding", False),
        5: ("CHIME_VERIFIED", "Dried for 24 hours. Moisture reads 9 percent", False),
        6: ("ALERT_CONFLICT", "better than which run?", True),
        # Found by the engine: run 7 says the sanding was at 220 before, but run 6 left it at 400.
        7: ("ALERT_CONFLICT", "sanding was 400 after run 6, but run 7 says it was 220 before the change", False),
        8: ("ALERT_CONFLICT", "sanding went from 400 to 600 grit but smoothness fell from 9 to 5", False),
    },
    "generic": {
        1: ("CHIME_VERIFIED", "Oven temperature reads 180. Crumb score reads 5", False),
        2: ("CHIME_VERIFIED", "Oven temperature set to 200", False),
        3: ("CHIME_VERIFIED", "Oven temperature set to 220", False),
        4: ("ALERT_CONFLICT", "Multiple changes in run 4: flour, proofing time", False),
        5: ("ALERT_CONFLICT", "better than which run?", True),
        6: ("ALERT_CONFLICT", "oven temperature was 220 after run 3, but run 6 says it was 150 before the change", False),
    },
}


def key_path(demo_id: str) -> Path:
    """The hand-written answer key of a demo that has one (the joinery demos)."""
    return service.DEMO_DIR / f"{demo_id}.expected.json"


def profile_id_of(demo_id: str) -> str:
    """A demo id is a profile id (the original demos) or the id of a demo with an answer key."""
    path = key_path(demo_id)
    if path.is_file():
        return str(json.loads(path.read_text(encoding="utf-8"))["profile"])
    return demo_id


def expected_for(demo_id: str) -> dict[int, tuple[str, str, bool]]:
    """What each run of a demo must produce: from its answer key, else the table above."""
    path = key_path(demo_id)
    if path.is_file():
        runs = json.loads(path.read_text(encoding="utf-8"))["runs"]
        return {
            r["run"]: (r["expect"]["earcon"], r["expect"]["headline_contains"], bool(r["expect"]["asks_question"]))
            for r in runs
        }
    return EXPECTED.get(demo_id, {})


def describe_engine_reasoning(csp: CSP) -> list[str]:
    """What the engine concluded about a run: Allen relations between span pairs, Belnap values."""
    lines: list[str] = []
    for first, second, pair_class in classified_pairs(csp.provenance_ledger):
        relation_name = relation(interval_of(first), interval_of(second)).name
        lines.append(f"  Allen: {first.span_id} / {second.span_id} = {relation_name} -> {pair_class.name}")
    nodes = csp.visual_topology.nodes if csp.visual_topology else []
    if nodes:
        values = ", ".join(f"{n.id}={node_value(n).value}" for n in nodes)
        lines.append(f"  Belnap node values: {values}")
    cue = verified_cue(csp)
    lines.append(f"  Belnap dominant: {dominant(csp).name}; earcon rule: {cue.name if cue else None}")
    return lines


def check_expected(run: int, csp: CSP, profile_id: str = DEFAULT_PROFILE_ID) -> list[str]:
    """Differences between a run's CSP and EXPECTED. An empty list means it matches."""
    earcon, phrase, asks = expected_for(profile_id)[run]
    problems: list[str] = []
    cue = csp.epistemic_summary.earcon_cue
    actual = cue.name if cue is not None else "NONE"
    if actual != earcon:
        problems.append(f"run {run}: earcon {actual}, expected {earcon}")
    if phrase not in csp.spoken_projection.bluf_headline:
        problems.append(f"run {run}: headline lacks {phrase!r}")
    if service.needs_clarification(csp) != asks:
        problems.append(f"run {run}: clarifying question expected {asks}")
    return problems


def describe_model(outcome: LLMOutcome) -> str:
    """One line about what the model did for a run."""
    if outcome.error == "nothing_to_ask":
        return "Model: not asked (no value left unparsed)"
    if outcome.reply is None:
        return f"Model: not used ({outcome.error})"
    reply = outcome.reply
    source = "cache" if reply.cached else "live"
    line = (f"Model: {len(outcome.accepted)} accepted, {len(outcome.rejected)} refused "
            f"({source}, {reply.input_tokens} in / {reply.output_tokens} out tokens, {reply.latency_s:.1f}s)")
    if outcome.error:
        line += f", {outcome.error}"
    return line


async def process_narration(
    text: str, previous: RunState | None = None, profile: Profile | None = None, proposer: Proposer | None = None,
) -> tuple[CSP | None, bool]:
    """Build a CSP for one narration and validate it with the engine's validator."""
    try:
        csp, outcome = csp_builder.build_csp_with_llm(text, profile, previous, proposer)
    except Exception as e:
        print(f"Error processing narration: {e}")
        return None, False
    if outcome is not None:
        print(describe_model(outcome))
        for variable, new, quote, reason in outcome.rejected:
            print(f"  refused {variable} = {new} ({quote!r}): {reason}")
    try:
        validate_csp_wrapper(csp, text, None, previous.texts if previous else None)
    except ValueError as e:
        print(f"Validation error: {e}")
        return csp, False
    return csp, True


async def main(profile_id: str = DEFAULT_PROFILE_ID, proposer: Proposer | None = None) -> int:
    """Run the demo. ``profile_id`` may also be the id of a demo with an answer key (``joinery-mallet``)."""
    demo_id = profile_id
    profile = registry.get(profile_id_of(demo_id))
    print("=" * 60)
    print(f"Garage Lab Notebook - Demo ({profile.name})")
    print("=" * 60)

    narrations = service.load_demo_narrations(demo_id)
    csps: list[CSP] = []
    texts: dict[int, str] = {}
    problems: list[str] = []

    for i, narration in enumerate(narrations, 1):
        print(f"\n--- Processing Narration {i} ---")
        print(f"Text: {narration}")

        earlier = [span for built in csps for span in built.provenance_ledger]
        csp, is_valid = await process_narration(narration, state_from_spans(earlier, profile, texts), profile, proposer)
        if csp is None:
            print("Failed to build CSP")
            continue
        csps.append(csp)
        texts[i] = narration
        if not is_valid:
            problems.append(f"run {i}: failed engine validation")
        if i in expected_for(demo_id):
            problems.extend(check_expected(i, csp, demo_id))
        else:
            problems.append(f"run {i}: no expected result defined")

        print(f"Earcon: {csp.epistemic_summary.earcon_cue}")
        print(f"Has conflicts: {csp.epistemic_summary.has_unresolved_conflict}")
        print(f"Bluf headline: {csp.spoken_projection.bluf_headline}")
        if service.needs_clarification(csp):
            print(f"Question: {service.CLARIFYING_QUESTION}")
        if csp.audit_claims:
            print(f"Audit claims ({len(csp.audit_claims)}):")
            for claim in csp.audit_claims:
                print(f"  - {claim.derivation}: {claim.statement}")
        print("Engine reasoning:")
        for line in describe_engine_reasoning(csp):
            print(line)
        print(f"Valid (engine validator): {is_valid}")

    print("\n" + "=" * 60)
    print("Testing Causal Tracer")
    print("=" * 60)

    all_spans = [span for csp in csps for span in csp.provenance_ledger]
    contradicted = {n for n, built in enumerate(csps, 1) if built.epistemic_summary.has_unresolved_conflict}
    result = service.causal_response_from_spans("demo", all_spans, None, profile, contradicted)

    print(f"Question: {result.get('question', 'which change actually caused the improvement?')}")
    print(f"Answer: {result['answer']}")
    if result["found"]:
        for trace in result["traces"]:
            print(f"  Run {trace['run_numbers'][1]}: {result['metric']} moved by {trace['delta']:.2f}")
            print(f"    Span IDs: {trace['span_ids']}")
    else:
        problems.append("causal tracer found no improvement")

    print("\n" + "=" * 60)
    if problems:
        print("DEMO CHECK FAILED")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print(f"DEMO CHECK PASSED: all {len(csps)} runs matched their expected earcon and spoken text")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_PROFILE_ID)))
