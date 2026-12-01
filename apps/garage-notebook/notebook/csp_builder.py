"""Build CSPs from narration using the CAPME engine models and reasoning.

The builder states facts as spans (what was said, where, over what time). The engine then does the
reasoning: it pairs spans, classifies them with Allen intervals, joins their values with Belnap
logic and chooses the earcon (see reasoning.py). The builder adds only what is specific to a
notebook: the profile's domain checks, the spoken sentences and the views.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from capme.csp.glance import glance_select
from capme.csp.headline import MAX_HEADLINE_WORDS
from capme.csp.models import (
    CSP,
    AuditClaim,
    ComparativeMatrix,
    Earcon,
    EpistemicDerivation,
    EpistemicSummary,
    GlossaryEntry,
    GrammarTrigger,
    MatrixAttribute,
    MatrixCell,
    MatrixEntity,
    NodeStatus,
    ProvenanceSpan,
    SpokenProjection,
    TopologyKind,
    TopologyNode,
    VisualTopology,
)
from capme.epistemic.allen import PairClass
from capme.epistemic.conflicts import classified_pairs

from . import checker, clock, notes, parse, reasoning, units
from .profiles import DEFAULT_PROFILE_ID, Profile, registry
from .state import CONTEXT_PREFIX, RunState, context_id, entity_of, run_of_id, span_kind, span_run_number

if TYPE_CHECKING:
    from .llm.fallback import LLMOutcome, Proposer

CSP_VERSION = "1.0.0"
MIN_HEADLINE_WORDS = 12  # the engine's validator rejects shorter spoken headlines
PADDING_SENTENCE = "Ask which change caused it to trace the cause."
NOTE_PADDING = "It is saved in the project notebook."
TICK = timedelta(milliseconds=1)

# Node weights. The engine's glance selection keeps conflicts, then the heaviest nodes.
WEIGHT_CHANGE = 0.8
WEIGHT_MEASUREMENT = 0.7
WEIGHT_EVIDENCE = 0.5
WEIGHT_NOTE = 0.6
WEIGHT_CONTEXT = 0.3


def build_csp_from_narration(
    text: str,
    profile: Profile | None = None,
    previous: RunState | None = None,
) -> CSP:
    """Build a validated, engine-enriched CSP from a voice narration (rules only).

    ``build_csp_with_llm`` is the same with an optional model fallback.
    """
    return build_csp_with_llm(text, profile, previous, None)[0]


def build_csp_with_llm(
    text: str,
    profile: Profile | None = None,
    previous: RunState | None = None,
    proposer: Proposer | None = None,
) -> tuple[CSP, LLMOutcome | None]:
    """Build a validated, engine-enriched CSP from a voice narration.

    With a ``proposer``, text the rules did not understand is offered to the model, and the items
    its answer gets past the verifier are added as ordinary changes and measurements. Without one,
    the result is exactly what the rules read. The second value says what the model did, if asked.

    ``profile`` supplies the domain (electronics by default). ``previous`` is what the earlier runs
    established. The new run is placed after them in time, carries their latest values as context
    spans, and is compared with them by the engine and by the profile's fit rules.

    Raises ValueError with the engine's reason if the CSP does not validate.
    """
    profile = profile or registry.get(DEFAULT_PROFILE_ID)
    previous = previous or RunState()

    narration = parse.parse_narration(text, profile, _after(previous.last_time))
    if narration is None:
        raise ValueError("Could not parse narration")
    outcome = proposer(profile, narration) if proposer is not None else None
    own = parse.narration_to_span(narration)
    stated_old = {
        (change.entity_key, change.predicate): change.old_value
        for change in narration.changes
        if change.old_value is not None
    }
    check = checker.run_all_checkers(
        own, text, narration.timestamp, profile, previous, stated_old, narration.run_number
    )
    # A clause the checkers already quote (an ambiguous "it's better now") is not also a note.
    quoted = [(s.byte_start, s.byte_end) for s in check.evidence_spans]
    kept = [
        note for note in narration.notes
        if not any(_overlaps(parse.clause_bytes(narration, note.clause), r) for r in quoted)
    ]
    if len(kept) != len(narration.notes):
        narration.notes = kept
        own = parse.narration_to_span(narration)
    context = _context_spans(own, previous, narration.timestamp)
    spans = [*own, *check.evidence_spans, *context]

    # The engine finds contradictions between spans. Each gets a claim that cites both spans, which
    # the engine then marks CONFLICT_DETECTED.
    engine_claims = _engine_conflict_claims(spans)
    claims = [*check.audit_claims, *engine_claims]
    conflict_messages = [c.message for c in check.conflicts] + [c.statement for c in engine_claims]
    has_conflict = bool(conflict_messages)
    conflict_ids = {sid for c in claims for sid in c.cited_span_ids} if has_conflict else set()

    topology = _build_topology(spans, conflict_ids, profile)
    matrix = _build_comparative_matrix(own, narration.run_number, profile)

    csp = CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.ALERT_CONFLICT if has_conflict else Earcon.CHIME_VERIFIED,
            dominant_derivation=(
                EpistemicDerivation.CONFLICT_DETECTED if has_conflict else EpistemicDerivation.DIRECT_EXTRACTION
            ),
            has_unresolved_conflict=has_conflict,
        ),
        spoken_projection=SpokenProjection(
            bluf_headline=_build_bluf_headline(narration, conflict_messages, profile),
            voice_options_prompt=_build_voice_options(text, topology, previous),
            grammar_triggers=_grammar_triggers(previous),
        ),
        csp_version=CSP_VERSION,
        message_id=clock.new_uuid(),
        provenance_ledger=spans,
        audit_claims=claims,
        visual_topology=topology,
        comparative_matrix=matrix,
        glossary=_glossary(profile),
    )
    return reasoning.finalize(csp, text, narration.run_number, previous.texts), outcome


def _overlaps(a: tuple[int, int], b: tuple[int, int]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def _after(moment: datetime | None) -> datetime:
    """Now, or just after ``moment`` when the earlier runs already reach past now.

    Runs must be strictly ordered in time, or the engine could not tell a change from a
    contradiction.
    """
    # The engine keeps times to the millisecond, so the run's time must be whole milliseconds.
    current = clock.now()
    now = current.replace(microsecond=current.microsecond // 1000 * 1000)
    if moment is not None and now <= moment:
        return moment + 2 * TICK
    return now


def _context_spans(
    own: list[ProvenanceSpan], previous: RunState, moment: datetime
) -> list[ProvenanceSpan]:
    """Copies of the earlier runs' latest spans for every key this run touches.

    A parameter holds until something changes it, so its earlier span is closed at the moment of
    this run. The engine then sees the old value meeting the new one. A copy cites the earlier
    run's own words, which the validator checks, so it is only carried when those words are known.
    """
    carried: list[ProvenanceSpan] = []
    seen: set[tuple[str, str]] = set()
    for span in own:
        key = (entity_of(span), span.claim_predicate or "")
        if key in seen or span_kind(span) not in ("change", "prior", "meas"):
            continue
        seen.add(key)
        earlier = previous.latest.get(key)
        if earlier is None or run_of_id(earlier.span_id) not in previous.texts:
            continue
        carried.append(earlier.model_copy(update={
            "span_id": context_id(earlier),
            "valid_to": moment if earlier.valid_to is None else earlier.valid_to,
        }))
    return carried


def _engine_conflict_claims(spans: list[ProvenanceSpan]) -> list[AuditClaim]:
    """A claim for each pair of spans the engine classifies as CONFLICT_DETECTED."""
    claims: list[AuditClaim] = []
    for first, second, pair_class in classified_pairs(spans):
        if pair_class is not PairClass.CONFLICT_DETECTED:
            continue
        claims.append(AuditClaim(
            statement=_describe_pair(first, second),
            derivation=EpistemicDerivation.DIRECT_EXTRACTION,  # the engine marks it a conflict
            cited_span_ids=[first.span_id, second.span_id],
        ))
    return claims


def _describe_pair(first: ProvenanceSpan, second: ProvenanceSpan) -> str:
    entity = entity_of(first).replace("_", " ")
    carried = [s for s in (first, second) if s.span_id.startswith(CONTEXT_PREFIX)]
    prior = [s for s in (first, second) if span_kind(s) == "prior"]
    if carried and prior:
        earlier_run = run_of_id(carried[0].span_id)
        this_run = run_of_id(prior[0].span_id)
        return (
            f"{entity} was {_num(carried[0].value)} after run {earlier_run}, but run {this_run} "
            f"says it was {_num(prior[0].value)} before the change."
        )
    return (
        f"{entity} is stated as both {_num(first.value)} and {_num(second.value)} "
        f"in run {run_of_id(first.span_id) or run_of_id(second.span_id)}."
    )


def _value_text(value: float | str) -> str:
    """A number as "4.7", a choice as its word."""
    return value if isinstance(value, str) else f"{value:g}"


def _spoken_name(name: str) -> str:
    """"oven_temperature" is spoken as "Oven temperature"."""
    words = name.replace("_", " ")
    return words[:1].upper() + words[1:]


def _num(value: str | None) -> str:
    try:
        return f"{float(value):g}" if value is not None else "unknown"
    except ValueError:
        return value or "unknown"


def _glossary(profile: Profile) -> list[GlossaryEntry]:
    return [
        GlossaryEntry(concept_key=item.key, definition=item.definition) for item in profile.glossary
    ] or [
        GlossaryEntry(concept_key="run", definition="One entry with changes and measurements"),
        GlossaryEntry(concept_key="variable", definition="Something you change or measure"),
    ]


def _grammar_triggers(previous: RunState) -> list[GrammarTrigger]:
    """Follow-up commands. "compare to run N" names the run before this one."""
    triggers = []
    if previous.last_run:
        triggers.append(GrammarTrigger(
            phrase=f"compare to run {previous.last_run}", mapped_action_id=f"compare_run_{previous.last_run}"
        ))
    triggers.append(GrammarTrigger(phrase="which change caused it", mapped_action_id="causal_trace"))
    triggers.append(GrammarTrigger(phrase="rerun one variable", mapped_action_id="rerun_single"))
    return triggers


def _build_bluf_headline(
    narration: parse.Narration,
    conflict_messages: list[str],
    profile: Profile,
) -> str:
    """Build the spoken confirmation headline from the profile's sentences."""
    if conflict_messages:
        return f"Run {narration.run_number}: CONFLICT - {conflict_messages[0]}"

    sentences = [profile.headline.intro.format(run=narration.run_number)]

    for change in narration.changes:
        name = change.entity_key
        variable = profile.variable(change.predicate)
        if change.new_value is None:
            sentences.append(profile.headline.change_unknown.format(entity=name))
        elif variable is None:  # a name the profile built from the narration
            sentences.append(f"{_spoken_name(name)} set to {_value_text(change.new_value)}.")
        elif variable.spoken_change:
            sentences.append(variable.spoken_change.format(entity=name, value=change.new_value))
        else:
            sentences.append(f"{name} {variable.label} set to {_value_text(change.new_value)} {variable.unit}.".replace(" .", "."))

    for measurement in narration.measurements:
        variable = profile.variable(measurement.predicate)
        if variable is None:
            shown = units.show(measurement.value, measurement.unit) if measurement.unit else f"{measurement.value:g}"
            sentences.append(f"{_spoken_name(measurement.predicate)} reads {shown}.")
            continue
        if variable.spoken:
            sentences.append(variable.spoken.format(value=measurement.value))
        else:
            sentences.append(f"{variable.label} reads {measurement.value:g} {variable.unit}.".replace(" .", "."))

    closing = profile.headline.closing
    # The engine accepts a spoken headline of 12 to 32 words. Notes are said in full when they fit,
    # else only counted. They are never cut off mid-sentence; the screen shows the owner's own words.
    candidates = [
        [*sentences, *_note_sentences(narration.notes), closing],
        [*sentences, *_note_sentences(narration.notes)],
        [*sentences, _notes_counted(narration.notes), closing],
        [*sentences, _notes_counted(narration.notes)],
    ]
    headline = " ".join(sentences)
    for candidate in candidates:
        text = " ".join(part for part in candidate if part)
        if len(text.split()) <= MAX_HEADLINE_WORDS:
            headline = text
            break
    if len(headline.split()) < MIN_HEADLINE_WORDS:
        headline = f"{headline} {NOTE_PADDING if narration.notes and not narration.changes else PADDING_SENTENCE}"
    return headline


def _note_sentences(found: list[notes.Note]) -> list[str]:
    sentences = []
    for note in found:
        text = note.text
        label = notes.LABELS[note.category]
        lead = label if note.category == "observation" else f"{label} noted"
        sentences.append(f"{lead}: {text.rstrip('.!?')}.")
    return sentences


def _notes_counted(found: list[notes.Note]) -> str:
    if not found:
        return ""
    counts: dict[str, int] = {}
    for note in found:
        counts[note.category] = counts.get(note.category, 0) + 1
    names = {**notes.LABELS, "observation": "note", "todo": "to do item"}
    parts = [f"{n} {names[c].lower()}{'s' if n > 1 else ''}" for c, n in counts.items()]
    return f"Noted {', '.join(parts)}."


def _build_voice_options(text: str, topology: VisualTopology | None, previous: RunState) -> str:
    """The follow-up prompt. The engine's glance selection picks what is worth naming first."""
    ask = "'better than which run?'" if _asks_for_reference(text) else (
        f"'compare to run {previous.last_run}'" if previous.last_run else "'which change caused it?'"
    )
    focus = ""
    if topology is not None and topology.nodes:
        top = glance_select(topology, k=1)
        if top and top[0].label:
            focus = f"Most important: {top[0].label}. "
    return f"{focus}You can ask {ask} or 'which change caused it?'"


def _asks_for_reference(text: str) -> bool:
    lowered = text.lower()
    return "better" in lowered or "improvement" in lowered


def _node_label(span: ProvenanceSpan, profile: Profile) -> str:
    if span_kind(span) == "note":
        category = (span.claim_predicate or "").removeprefix(parse.NOTE_PREFIX)
        return f"{notes.LABELS.get(category, 'Noted')}: {span.value or ''}"
    variable = profile.variable(span.claim_predicate or "")
    name = variable.label if variable and variable.kind == "measurement" else entity_of(span)
    unit = f" {variable.unit}" if variable and variable.unit else ""
    value = _num(span.value) if span.claim_predicate != "ambiguous_comparison" else f'"{span.value}"'
    if span.span_id.startswith(CONTEXT_PREFIX):
        return f"{name} {value}{unit} (run {run_of_id(span.span_id)})"
    kind = span_kind(span)
    prefix = {"prior": "was ", "phrase": ""}.get(kind or "", "")
    return f"{name}: {prefix}{value}{unit}"


def _node_weight(span: ProvenanceSpan) -> float:
    if span.span_id.startswith(CONTEXT_PREFIX):
        return WEIGHT_CONTEXT
    return {
        "change": WEIGHT_CHANGE,
        "meas": WEIGHT_MEASUREMENT,
        "note": WEIGHT_NOTE,
    }.get(span_kind(span) or "", WEIGHT_EVIDENCE)


def _build_topology(
    spans: list[ProvenanceSpan],
    conflict_ids: set[str],
    profile: Profile,
) -> VisualTopology | None:
    """One node per span. The engine adds the PRECEDES edges between a value and its successor.

    A node is in conflict when a claim that cites it is. Every other node is nominal, so the
    conflict stands out instead of the whole run being marked.
    """
    if not spans:
        return None
    nodes = []
    for span in spans:
        in_conflict = span.span_id in conflict_ids
        nodes.append(TopologyNode(
            id=span.span_id,
            label=_node_label(span, profile),
            status=NodeStatus.CONFLICT if in_conflict else NodeStatus.NOMINAL,
            criticality_weight=0.95 if in_conflict else _node_weight(span),
            epistemic_type=(
                EpistemicDerivation.CONFLICT_DETECTED if in_conflict else EpistemicDerivation.DIRECT_EXTRACTION
            ),
            provenance_span_ids=[span.span_id],
            concept_key=span.claim_predicate,
            valid_from=span.valid_from,
            valid_to=span.valid_to,
        ))
    return VisualTopology(topology_kind=TopologyKind.TEMPORAL_TIMELINE, nodes=nodes, edges=[])


def _build_comparative_matrix(
    own: list[ProvenanceSpan],
    run_number: int,
    profile: Profile,
) -> ComparativeMatrix | None:
    """This run's values. A comparison across runs is built from the stored runs (see views)."""
    attributes: dict[str, MatrixAttribute] = {}
    cells: list[MatrixCell] = []

    for span in own:
        if span_kind(span) not in ("change", "meas") or not span.claim_predicate:
            continue
        if span.claim_predicate not in attributes:
            variable = profile.variable(span.claim_predicate)
            attributes[span.claim_predicate] = MatrixAttribute(
                attribute_id=span.claim_predicate,
                label=variable.label if variable else span.claim_predicate,
                priority_rank=len(attributes) + 1,
                unit=variable.unit if variable and variable.unit else None,
                concept_key=span.claim_predicate,
            )
        value: float | str | None
        try:
            value = float(span.value) if span.value is not None else None
        except ValueError:
            value = span.value  # a choice: the word
        cells.append(MatrixCell(
            entity_id=f"run:{run_number}",
            attribute_id=span.claim_predicate,
            value=value,
            provenance_span_ids=[span.span_id],
        ))

    if not attributes or not cells:
        return None
    return ComparativeMatrix(
        entities=[MatrixEntity(entity_id=f"run:{run_number}", label=f"Run {run_number}")],
        attributes=list(attributes.values()),
        cells=cells,
    )
