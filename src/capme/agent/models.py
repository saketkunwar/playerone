"""Agent models (capme-agent-frontend component A1; Req 2.2 to 2.5).

pydantic v2, ``extra="forbid"``. ``seq`` is assigned when the event is stored (DA-12).
"""

from __future__ import annotations

from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    UUID4,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    model_validator,
)

JsonRpcId = int | str


class AgentEventKind(StrEnum):
    MESSAGE_CHUNK = "MESSAGE_CHUNK"
    THOUGHT_CHUNK = "THOUGHT_CHUNK"
    PLAN = "PLAN"
    TOOL_CALL = "TOOL_CALL"
    TOOL_CALL_UPDATE = "TOOL_CALL_UPDATE"
    PERMISSION_REQUEST = "PERMISSION_REQUEST"
    STATUS = "STATUS"
    USAGE = "USAGE"
    TURN_END = "TURN_END"
    BACKEND_ERROR = "BACKEND_ERROR"
    RAW = "RAW"


class SessionStatus(StrEnum):
    STARTING = "STARTING"
    IDLE = "IDLE"
    RUNNING = "RUNNING"
    WAITING_ON_USER = "WAITING_ON_USER"
    STALLED = "STALLED"
    SUSPENDED = "SUSPENDED"
    INTERRUPTED = "INTERRUPTED"
    FAILED = "FAILED"
    CLOSED = "CLOSED"


class StopReason(StrEnum):
    END_TURN = "END_TURN"
    CANCELLED = "CANCELLED"
    MAX_TOKENS = "MAX_TOKENS"
    REFUSAL = "REFUSAL"
    BACKEND_CRASHED = "BACKEND_CRASHED"
    BACKEND_ERROR = "BACKEND_ERROR"


_USAGE_FIELDS: dict[str, tuple[type, ...]] = {
    "credits": (int, float),
    "input_tokens": (int,),
    "output_tokens": (int,),
    "context_percent": (int, float),
}


def _check_payload(kind: AgentEventKind, payload: dict[str, JsonValue]) -> None:
    if kind is AgentEventKind.STATUS:
        if set(payload) != {"status"}:
            raise ValueError("STATUS payload must hold exactly 'status'")
        SessionStatus(str(payload["status"]))  # raises ValueError when unknown
    elif kind is AgentEventKind.TURN_END:
        if set(payload) != {"stop_reason"}:
            raise ValueError("TURN_END payload must hold exactly 'stop_reason'")
        StopReason(str(payload["stop_reason"]))
    elif kind is AgentEventKind.USAGE:
        if set(payload) != set(_USAGE_FIELDS):
            raise ValueError("USAGE payload must hold exactly " + ", ".join(_USAGE_FIELDS))
        for name, types in _USAGE_FIELDS.items():
            value = payload[name]
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, types):
                raise ValueError(f"USAGE {name} must be a number or null")


class AgentEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    agent_session_id: UUID4
    turn_index: Annotated[int, Field(ge=0)]  # 0 for events outside a turn
    seq: Annotated[int, Field(ge=1)]
    received_at: Annotated[int, Field(ge=0)]  # epoch ms
    kind: AgentEventKind
    payload: dict[str, JsonValue]

    @model_validator(mode="after")
    def _payload_matches_kind(self) -> AgentEvent:
        _check_payload(self.kind, self.payload)
        return self


class Capabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tools: bool
    permissions: bool
    resume: bool
    modes: bool
    usage: bool
    available_modes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _modes_listed_only_when_supported(self) -> Capabilities:
        if not self.modes and self.available_modes:
            raise ValueError("available_modes must be empty when modes is false")
        return self


class Selected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Literal["selected"] = "selected"
    option_kind: str


class Cancelled(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Literal["cancelled"] = "cancelled"


PermissionOutcome = Selected | Cancelled


class StartedSession(BaseModel):
    """Handle for one Agent_Session; the backend is fixed for its lifetime (Req 2.7)."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    agent_session_id: UUID4
    backend_session_id: str
    backend: str  # backend name, fixed at start (Req 2.7)
    available_modes: list[str] = Field(default_factory=list)
    extra: dict[str, Any] = Field(default_factory=dict)


class ActionKind(StrEnum):
    """Agent_Action kinds (design A6)."""

    FILE_WRITE = "FILE_WRITE"
    FILE_DELETE = "FILE_DELETE"
    FILE_MOVE = "FILE_MOVE"
    COMMAND_EXEC = "COMMAND_EXEC"
    NETWORK = "NETWORK"
    MCP_TOOL = "MCP_TOOL"
    OTHER = "OTHER"


class AgentAction(BaseModel):
    """What the agent wants to do, as the Autonomy_Policy and the Permission_Bridge see it."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    action_kind: ActionKind
    target_resource: str
    target_scope: str
    state_before: JsonValue = None
    state_after: JsonValue = None
