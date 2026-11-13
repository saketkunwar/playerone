"""CSP data models (design "Data Models" and component 1; Req 1.1-1.17, 1.20-1.22).

Field order inside each model is the serialization and streaming order (Req 2.4). Only ``CSP``
is frozen, as in the design; the pipeline replaces values on freshly validated nested objects.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import IntEnum, StrEnum, auto
from typing import Annotated

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    JsonValue,
    PlainSerializer,
    PositiveInt,
    StrictFloat,
    StrictInt,
    StrictStr,
    StringConstraints,
    model_validator,
)
from pydantic import UUID4


class _NameEnum(StrEnum):
    """String enum whose values equal the member names."""

    @staticmethod
    def _generate_next_value_(name: str, start: int, count: int, last_values: list[str]) -> str:
        return name


class EpistemicDerivation(_NameEnum):
    DIRECT_EXTRACTION = auto()
    MULTI_HOP_INFERENCE = auto()
    CONFLICT_DETECTED = auto()
    SPECULATIVE_EXTRAPOLATION = auto()


class Earcon(_NameEnum):
    CHIME_VERIFIED = auto()
    TONE_INFERRED = auto()
    TONE_SPECULATIVE = auto()
    ALERT_CONFLICT = auto()
    PROMPT_HITL = auto()
    AGENT_DONE = auto()
    AGENT_FAILED = auto()


class NodeStatus(_NameEnum):
    NOMINAL = auto()
    WARNING = auto()
    CRITICAL = auto()
    CONFLICT = auto()


class TopologyKind(_NameEnum):
    CAUSAL_CHAIN = auto()
    SYSTEM_ARCHITECTURE = auto()
    STATE_DIFF = auto()
    DEPENDENCY_GRAPH = auto()
    TEMPORAL_TIMELINE = auto()


class EdgeKind(_NameEnum):
    DEFAULT = auto()
    PRECEDES = auto()


class SystemErrorKind(_NameEnum):
    PARSE_FAILURE = auto()
    SCHEMA_FAILURE = auto()
    VERSION_MISMATCH = auto()


class RiskTier(IntEnum):
    NONE = 0
    LOW = auto()
    MEDIUM = auto()
    HIGH_CRITICAL = auto()


class Surface(StrEnum):
    VOICE = "VOICE"
    TAP = "TAP"
    DESKTOP_DIFF = "DESKTOP_DIFF"


class RenderCell(StrEnum):
    KINETIC_MOBILE = "KINETIC_MOBILE"
    KINETIC_DESKTOP = "KINETIC_DESKTOP"
    GLANCEABLE_MOBILE = "GLANCEABLE_MOBILE"
    GLANCEABLE_DESKTOP = "GLANCEABLE_DESKTOP"
    DEEP_AUDIT_MOBILE = "DEEP_AUDIT_MOBILE"
    DEEP_AUDIT_DESKTOP = "DEEP_AUDIT_DESKTOP"


def _risk_from_name(value: object) -> object:
    """RiskTier is serialized by name; map a known name back to the member."""
    return RiskTier.__members__.get(value, value) if isinstance(value, str) else value


def _risk_name(tier: RiskTier) -> str:
    return tier.name


def _utc_ms(moment: datetime) -> datetime:
    """Normalise to UTC with millisecond precision so that serialization is byte-stable."""
    return moment.astimezone(UTC).replace(microsecond=moment.microsecond // 1000 * 1000)


def _iso_z(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


Id = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,64}$")]
Unit = Annotated[float, Field(ge=0, le=1)]
UtcInstant = Annotated[AwareDatetime, AfterValidator(_utc_ms), PlainSerializer(_iso_z, return_type=str)]
RiskTierName = Annotated[RiskTier, BeforeValidator(_risk_from_name), PlainSerializer(_risk_name)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AffectEstimate(_Model):
    arousal_phys: Unit
    frustration_ui: Unit
    urgency_task: Unit
    fatigue_cog: Unit
    confidence: Unit
    updated_at: StrictInt  # epoch ms


class EpistemicSummary(_Model):
    earcon_cue: Earcon | None  # null only in SYSTEM_ERROR
    dominant_derivation: EpistemicDerivation | None  # null only in SYSTEM_ERROR
    has_unresolved_conflict: bool


class GrammarTrigger(_Model):
    phrase: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    mapped_action_id: Id


class SpokenProjection(_Model):
    bluf_headline: str
    voice_options_prompt: str
    grammar_triggers: list[GrammarTrigger]


class ProvenanceSpan(_Model):
    span_id: Id
    source_title: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    byte_start: Annotated[int, Field(ge=0)]
    byte_end: Annotated[int, Field(gt=0)]
    text: str | None = None  # set by splicing; any LLM value is discarded (Req 1.11)
    entity_key: str | None = None
    claim_predicate: str | None = None
    value: str | None = None
    valid_from: UtcInstant | None = None
    valid_to: UtcInstant | None = None
    recorded_at: UtcInstant | None = None


class FactKind(StrEnum):
    FILE_CHANGED = "FILE_CHANGED"
    FILE_UNCHANGED = "FILE_UNCHANGED"
    COMMAND_RAN = "COMMAND_RAN"
    COMMAND_SUCCEEDED = "COMMAND_SUCCEEDED"
    COMMAND_FAILED = "COMMAND_FAILED"
    CHECK_PASSED = "CHECK_PASSED"
    CHECK_FAILED = "CHECK_FAILED"
    ACTION_APPROVED = "ACTION_APPROVED"
    ACTION_DECLINED = "ACTION_DECLINED"


class FactAssertion(_Model):
    """What a Presenter claim says happened (CSP 1.1.0, DA-5)."""

    kind: FactKind
    subject: str  # path relative to the root, command line, check name, or proposal summary


class AuditClaim(_Model):
    statement: Annotated[str, StringConstraints(min_length=1, max_length=1000)]
    derivation: EpistemicDerivation
    cited_span_ids: list[Id]
    confidence: Unit | None = None  # computed; any LLM value is discarded
    fact_assertion: FactAssertion | None = None  # CSP 1.1.0; checked against Turn_Facts


class TopologyNode(_Model):
    id: Id
    label: str | None = None
    status: NodeStatus
    criticality_weight: Unit
    epistemic_type: EpistemicDerivation
    provenance_span_ids: list[Id]
    concept_key: str | None = None
    valid_from: UtcInstant | None = None
    valid_to: UtcInstant | None = None


class TopologyEdge(_Model):
    source: Id
    target: Id
    weight: Unit = 1.0
    kind: EdgeKind = EdgeKind.DEFAULT
    label: str | None = None


class VisualTopology(_Model):
    topology_kind: TopologyKind
    nodes: list[TopologyNode]
    edges: list[TopologyEdge]


class MatrixEntity(_Model):
    entity_id: Id
    label: str
    is_anomalous: bool = False


class MatrixAttribute(_Model):
    attribute_id: Id
    label: str
    priority_rank: PositiveInt
    unit: str | None = None
    concept_key: str | None = None


class MatrixCell(_Model):
    entity_id: Id
    attribute_id: Id
    value: StrictStr | StrictInt | StrictFloat | None
    provenance_span_ids: list[Id] = []


class ComparativeMatrix(_Model):
    entities: list[MatrixEntity]
    attributes: list[MatrixAttribute]
    cells: list[MatrixCell]


class HitlProposal(_Model):
    # The scope pattern uses a lookahead, which the default Rust regex engine lacks.
    model_config = ConfigDict(extra="forbid", regex_engine="python-re")

    proposal_id: UUID4 | None = None  # assigned by the validator
    target_resource: Annotated[str, StringConstraints(min_length=1, max_length=300)]
    target_scope: Annotated[str, StringConstraints(pattern=r"^(?!.*(^|/)\.\.(/|$))[^/]+(/[^/]+)*$")]
    state_before: JsonValue
    state_after: JsonValue
    human_rationale: Annotated[str, StringConstraints(min_length=1, max_length=2000)]
    risk_tier: RiskTierName | None = None  # LLM value discarded
    reversible: Unit | None = None  # LLM value discarded


class GlossaryEntry(_Model):
    concept_key: str
    definition: str


class SystemError(_Model):  # noqa: A001 - name fixed by the design
    kind: SystemErrorKind
    reason: Annotated[str, StringConstraints(max_length=500)]


class CSP(_Model):
    model_config = ConfigDict(extra="forbid", frozen=True)

    epistemic_summary: EpistemicSummary
    spoken_projection: SpokenProjection
    csp_version: str
    message_id: UUID4
    provenance_ledger: list[ProvenanceSpan]
    audit_claims: list[AuditClaim]
    visual_topology: VisualTopology | None = None
    comparative_matrix: ComparativeMatrix | None = None
    hitl_proposal: HitlProposal | None = None
    glossary: list[GlossaryEntry] | None = None
    system_error: SystemError | None = None

    @model_validator(mode="after")
    def _summary_complete_unless_system_error(self) -> CSP:
        """Req 1.6 applies to every CSP except a SYSTEM_ERROR (Req 1.20)."""
        summary = self.epistemic_summary
        if self.system_error is None and None in (summary.earcon_cue, summary.dominant_derivation):
            raise ValueError("epistemic_summary needs earcon_cue and dominant_derivation")
        return self


def optional_fields() -> tuple[str, ...]:
    """Top-level fields that canonical serialization omits when absent."""
    return tuple(name for name, info in CSP.model_fields.items() if not info.is_required())
