"""CSP validation, SYSTEM_ERROR construction, and canonical serialization.

Implements design component 1 (validation order steps 1 to 8; Req 1.1-1.22, 2.5, 10.1-10.3, 12.3).
"""

from __future__ import annotations

import json
import re
from typing import Any, NoReturn
from uuid import UUID, uuid4

from pydantic import TypeAdapter, ValidationError

from capme.csp.errors import (
    HEADLINES,
    CspRejection,
    Step,
    ValidationFailure,
    clean_reason,
)
from capme.csp.models import (
    CSP,
    EpistemicSummary,
    ProvenanceSpan,
    SpokenProjection,
    SystemError,
    SystemErrorKind,
    optional_fields,
)
from capme.csp.sources import SourceReader

SUPPORTED_CSP_VERSION = "1.1.0"
BASE_CSP_VERSION = "1.0.0"  # SYSTEM_ERROR CSPs carry no 1.1.0 field, so they stay 1.0.0
SUPPORTED_MAJOR = 1
SUPPORTED_MIN_MINOR = 0
KOKORO_WPM = 165
MIN_HEADLINE_WORDS = 12
MAX_SPEECH_SECONDS = 15
MAX_DISTINCT_ACTIONS = 3
FENCE = "```json"

_VERSION = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")
_FIELD_ADAPTERS: dict[str, TypeAdapter[Any]] = {
    name: TypeAdapter(info.rebuild_annotation())
    for name, info in CSP.model_fields.items()
    if name != "system_error"  # reserved for pipeline-built SYSTEM_ERROR CSPs
}


def _reject(step: Step, reason: str) -> NoReturn:
    raise CspRejection(SystemErrorKind.SCHEMA_FAILURE, step, reason)


def _require(ok: bool, step: Step, reason: str) -> None:
    if not ok:
        _reject(step, reason)


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not valid JSON")


def _loads(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_constant)


def _first_error(exc: ValidationError) -> str:
    err = exc.errors(include_url=False, include_input=False, include_context=False)[0]
    return f"{'.'.join(map(str, err['loc']))}: {err['msg']}"


def _strip_fence(raw: str) -> str:
    text = raw.strip()
    if not text.startswith(FENCE):
        return text
    return text[len(FENCE) :].strip().removesuffix("```")


def _parse(raw: str) -> Any:
    """Step 1."""
    try:
        return _loads(_strip_fence(raw))
    except ValueError as exc:
        raise CspRejection(SystemErrorKind.PARSE_FAILURE, Step.PARSE, str(exc)) from None


def _version_ok(version: object) -> bool:
    match = _VERSION.fullmatch(version) if isinstance(version, str) else None
    return match is not None and int(match[1]) == SUPPORTED_MAJOR and int(match[2]) >= SUPPORTED_MIN_MINOR


def _check_version(data: Any) -> None:
    """Step 2. A missing ``csp_version`` is a schema failure (step 3), not a mismatch."""
    if isinstance(data, dict) and "csp_version" in data and not _version_ok(data["csp_version"]):
        raise CspRejection(SystemErrorKind.VERSION_MISMATCH, Step.VERSION, "unsupported csp_version")


def _structure(data: Any, expected_message_id: UUID) -> CSP:
    """Step 3."""
    try:
        csp = CSP.model_validate(data)
    except ValidationError as exc:
        _reject(Step.STRUCTURE, _first_error(exc))
    _require(csp.system_error is None, Step.STRUCTURE, "system_error is reserved for the pipeline")
    _require(csp.message_id == expected_message_id, Step.STRUCTURE, "message_id is not the turn's id")
    return csp


def _check_references(csp: CSP) -> None:
    """Step 4."""
    step = Step.REFERENCES
    spans = [s.span_id for s in csp.provenance_ledger]
    _require(len(set(spans)) == len(spans), step, "duplicate span_id")
    triggers = csp.spoken_projection.grammar_triggers
    _require(len({t.mapped_action_id for t in triggers}) <= MAX_DISTINCT_ACTIONS, step, "too many actions")
    _require(
        all(set(c.cited_span_ids) <= set(spans) for c in csp.audit_claims), step, "claim cites unknown span"
    )
    topology = csp.visual_topology
    if topology is not None:
        nodes = [n.id for n in topology.nodes]
        _require(len(set(nodes)) == len(nodes), step, "duplicate node id")
        _require(
            all(set(n.provenance_span_ids) <= set(spans) for n in topology.nodes), step, "node cites unknown span"
        )
        _require(all({e.source, e.target} <= set(nodes) for e in topology.edges), step, "edge has unknown node")
    matrix = csp.comparative_matrix
    if matrix is not None:
        ranks = [a.priority_rank for a in matrix.attributes]
        _require(len(set(ranks)) == len(ranks), step, "duplicate priority_rank")


def _check_intervals(csp: CSP) -> None:
    """Step 5 (Req 12.3)."""
    for span in csp.provenance_ledger:
        if span.valid_from is not None and span.valid_to is not None:
            _require(span.valid_from < span.valid_to, Step.INTERVALS, "valid_from is not before valid_to")


def _check_headline(csp: CSP, ceiling: int) -> None:
    """Step 6 (Req 1.7, 10.1-10.3)."""
    words = len(csp.spoken_projection.bluf_headline.split())
    _require(MIN_HEADLINE_WORDS <= words <= ceiling, Step.HEADLINE, f"headline has {words} words")
    _require(words * 60 / KOKORO_WPM < MAX_SPEECH_SECONDS, Step.HEADLINE, "headline is too long to speak")


def _source_bytes(span: ProvenanceSpan, sources: SourceReader) -> bytes | None:
    """The cited bytes, or None if the source cannot be retrieved or the range is invalid.

    Req 1.10 requires 0 <= byte_start < byte_end <= source length. The model enforces the
    lower bound; the rest needs the source length, so it is checked here. A store that raises
    counts as unable to retrieve the source (Req 1.12).
    """
    try:
        ref = sources.resolve(span.source_title)
        if ref is None or not span.byte_start < span.byte_end <= sources.length(ref.source_id):
            return None
        return sources.read_bytes(ref.source_id, span.byte_start, span.byte_end)
    except Exception:
        return None


def _splice(csp: CSP, sources: SourceReader) -> None:
    """Step 7: replace each span's text with the source bytes (Req 1.11, 1.12)."""
    for span in csp.provenance_ledger:
        data = _source_bytes(span, sources)
        if data is None:
            _reject(Step.PROVENANCE, "source bytes are not available")
        try:
            span.text = data.decode("utf-8")
        except UnicodeDecodeError:
            _reject(Step.PROVENANCE, "span is not UTF-8")


def _discard_llm_values(csp: CSP) -> None:
    """Step 8 (Req 1.15): risk and confidence are computed later, never taken from the LLM."""
    for claim in csp.audit_claims:
        claim.confidence = None
    proposal = csp.hitl_proposal
    if proposal is not None:
        proposal.risk_tier = None
        proposal.reversible = None
        proposal.proposal_id = uuid4()


def validate_csp(
    raw: str, *, expected_message_id: UUID, headline_ceiling: int, sources: SourceReader
) -> CSP | ValidationFailure:
    """Run validation steps 1 to 8 and stop at the first failure."""
    try:
        data = _parse(raw)
        _check_version(data)
        csp = _structure(data, expected_message_id)
        _check_references(csp)
        _check_intervals(csp)
        _check_headline(csp, headline_ceiling)
        _splice(csp, sources)
    except CspRejection as rejection:
        return rejection.failure
    _discard_llm_values(csp)
    return csp


def _check_field(name: str, raw_value: str) -> None:
    adapter = _FIELD_ADAPTERS.get(name)
    if adapter is None:
        _reject(Step.STRUCTURE, "unknown top-level field")
    try:
        adapter.validate_python(_loads(raw_value))
    except ValidationError as exc:
        _reject(Step.STRUCTURE, _first_error(exc))
    except ValueError as exc:
        raise CspRejection(SystemErrorKind.PARSE_FAILURE, Step.PARSE, str(exc)) from None


def validate_field(name: str, raw_value: str) -> None | ValidationFailure:
    """Validate one completed top-level field against the CSP schema (Req 2.5)."""
    try:
        _check_field(name, raw_value)
    except CspRejection as rejection:
        return rejection.failure
    return None


def make_system_error(kind: SystemErrorKind, reason: str) -> CSP:
    """SYSTEM_ERROR CSP for ``kind`` (Req 1.20)."""
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=None, dominant_derivation=None, has_unresolved_conflict=False
        ),
        spoken_projection=SpokenProjection(
            bluf_headline=HEADLINES[kind], voice_options_prompt="", grammar_triggers=[]
        ),
        csp_version=BASE_CSP_VERSION,
        message_id=uuid4(),
        provenance_ledger=[],
        audit_claims=[],
        system_error=SystemError(kind=kind, reason=clean_reason(reason)),
    )


def csp_to_json(csp: CSP) -> bytes:
    """Canonical JSON: declaration order, compact separators, absent optional fields omitted."""
    absent = {name for name in optional_fields() if getattr(csp, name) is None}
    document = csp.model_dump(mode="json", exclude=absent)
    return json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def csp_from_json(data: bytes) -> CSP:
    return CSP.model_validate_json(data)
