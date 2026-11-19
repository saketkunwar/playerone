"""Wire_Protocol event payload models (design "Wire_Protocol (Req 3)"; Req 3.2, 3.3, 17.1).

One pydantic model per event type; ``EVENT_MODELS`` maps the ``type`` string to its model.
``INBOUND_TYPES`` are the client-to-backend events the bridge dispatches or consumes.

``entry`` (``ledger.update``) and ``change`` (``pkm.change``) are plain JSON objects here
because the Continuity_Ledger and PkmChange models belong to later tasks; they only travel
backend to client, so the bridge never has to read them back.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)

from capme.csp.models import (
    CSP,
    AffectEstimate,
    Earcon,
    RenderCell,
    RiskTierName,
    Surface,
)
from capme.memory.l1 import AlwaysRule, PkmDocument


class CognitiveMode(StrEnum):
    MODE_1_KINETIC = "MODE_1_KINETIC"
    MODE_2_GLANCEABLE = "MODE_2_GLANCEABLE"
    MODE_3_DEEP_AUDIT = "MODE_3_DEEP_AUDIT"


class DeviceClass(StrEnum):
    MOBILE_PORTRAIT_TOUCH = "MOBILE_PORTRAIT_TOUCH"
    DESKTOP_LANDSCAPE = "DESKTOP_LANDSCAPE"


class ActivityState(StrEnum):
    STILL = "STILL"
    WALKING = "WALKING"
    RUNNING = "RUNNING"
    ON_BICYCLE = "ON_BICYCLE"
    IN_VEHICLE = "IN_VEHICLE"
    UNKNOWN = "UNKNOWN"


Knob = Literal["headline_words", "option_count", "detail_depth", "pacing"]
ElementKey = StrictInt | Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:\-]{1,64}$")]


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- backend to client (Req 3.2) ---------------------------------------------------------


class CspReady(_Payload):
    message_id: UUID4
    csp: CSP
    render_cell: RenderCell


class EarconCue(_Payload):
    message_id: UUID4
    cue: Earcon


class HitlRequest(_Payload):
    proposal_id: UUID4
    message_id: UUID4 | None = None  # null exactly when agent_session_id is present
    risk_tier: RiskTierName
    reversible: Annotated[float, Field(ge=0, le=1)]
    summary: str
    allowed_surfaces: list[Surface]
    agent_session_id: str | None = None
    action: dict[str, Any] | None = None  # {kind, target_resource, target_scope, view}

    @model_validator(mode="after")
    def _message_id_null_iff_agent(self) -> Self:
        if (self.message_id is None) == (self.agent_session_id is None):
            raise ValueError("message_id is null exactly when agent_session_id is present")
        return self


class LedgerUpdate(_Payload):
    entry: dict[str, Any]


class PkmChangeEvent(_Payload):
    change: dict[str, Any]


class Notice(_Payload):
    code: Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)*$")]
    text: str


# --- client to backend (Req 3.3, 17.1) ---------------------------------------------------


class TextInput(_Payload):
    text: Annotated[str, StringConstraints(min_length=1, max_length=8000)]


class HitlAnswer(_Payload):
    proposal_id: UUID4
    decision: Literal["APPROVE", "DECLINE"]
    surface: Surface
    confirmation_step: Annotated[StrictInt, Field(ge=1, le=2)]


class LedgerPin(_Payload):
    """``ledger.pin``: the "Pin for Desk" control (Req 14.5, 22.10).

    Not in the Req 3.3 list; the name is a CAPME extension. ``message_id`` is the displayed CSP.
    """

    message_id: UUID4


class LedgerResolve(_Payload):
    """``ledger.resolve``: the user marks a ledger entry resolved (Req 14.10). CAPME extension."""

    entry_id: UUID4


class ModeState(_Payload):
    cognitive_mode: CognitiveMode
    device_class: DeviceClass
    manual_override: StrictBool
    affect: AffectEstimate | None
    activity_state: ActivityState | None = None


class ElementRef(_Payload):
    element_kind: Literal["CLAIM", "NODE", "MATRIX_ATTRIBUTE"]
    element_key: ElementKey


class FeedbackEvent(_Payload):
    message_id: UUID4
    element_ref: ElementRef | None
    target: Literal["PRESENTATION", "SELECTION", "KNOWLEDGE", "CORRECTNESS"]
    kind: Literal[
        "TOO_LONG",
        "TOO_SHORT",
        "WRONG_TIME",
        "WRONG_MODE",
        "NOT_USEFUL",
        "MISSED_ITEM",
        "ALREADY_KNEW",
        "WRONG",
    ]
    scope: Literal["THIS_ONCE", "THIS_CONTEXT", "ALWAYS"]
    strength: Literal["MILD", "STRONG"]
    knob: Knob | None

    @model_validator(mode="after")
    def _knob_and_correctness_rules(self) -> Self:
        if (self.target == "PRESENTATION") != (self.knob is not None):
            raise ValueError("knob is required exactly when target is PRESENTATION")
        if self.target == "CORRECTNESS" and (
            self.element_ref is None or self.element_ref.element_kind not in ("CLAIM", "NODE")
        ):
            raise ValueError("CORRECTNESS needs an element_ref of kind CLAIM or NODE")
        return self


class PkmSnapshot(_Payload):
    pkm: PkmDocument
    always_rules: list[AlwaysRule]


class Control(_Payload):
    action: Literal["stop", "pause", "resume", "capme_enable", "capme_disable"]


class VoiceTranscript(_Payload):
    """``voice.transcript``: what the person said, recognised on the phone.

    The client's speech-to-text stands in for the audio call's Whisper: the text goes to the same
    Voice_Intent_Resolver, which decides what it means. The client decides nothing.
    """

    text: Annotated[str, StringConstraints(min_length=1, max_length=1000)]


class Ack(_Payload):
    id: UUID4


EventPayload = (
    CspReady
    | EarconCue
    | HitlRequest
    | LedgerUpdate
    | PkmChangeEvent
    | Notice
    | TextInput
    | HitlAnswer
    | LedgerPin
    | LedgerResolve
    | ModeState
    | FeedbackEvent
    | PkmSnapshot
    | Control
    | Ack
)

EVENT_MODELS: dict[str, type[_Payload]] = {
    "csp.ready": CspReady,
    "earcon.cue": EarconCue,
    "hitl.request": HitlRequest,
    "ledger.update": LedgerUpdate,
    "pkm.change": PkmChangeEvent,
    "notice": Notice,
    "text.input": TextInput,
    "hitl.answer": HitlAnswer,
    "ledger.pin": LedgerPin,
    "ledger.resolve": LedgerResolve,
    "mode.state": ModeState,
    "feedback.event": FeedbackEvent,
    "pkm.snapshot": PkmSnapshot,
    "control": Control,
    "ack": Ack,
}

INBOUND_TYPES: frozenset[str] = frozenset(
    {
        "text.input",
        "hitl.answer",
        "ledger.pin",
        "ledger.resolve",
        "mode.state",
        "feedback.event",
        "pkm.snapshot",
        "control",
        "ack",
    }
)
