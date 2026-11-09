"""Wire_Protocol envelope (design component 3; Req 3.1, 3.9, 3.11, 3.12, 3.13).

``parse_envelope`` checks shape and types only. ``parse_payload`` validates the payload of a
known type. ``envelope_to_json`` is the inverse of ``parse_envelope`` (Req 3.13).
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import UUID4, BaseModel, ConfigDict, StrictInt, StringConstraints, ValidationError

from capme.bridge.events import EVENT_MODELS, EventPayload

PROTOCOL_VERSION = 1


class Envelope(BaseModel):
    """``{v, id, type, ts, payload}`` (Req 3.1)."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    v: StrictInt
    id: UUID4
    type: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    ts: StrictInt
    payload: dict[str, Any]


@dataclass(frozen=True)
class EnvelopeError:
    """The text is not a valid envelope (Req 3.12)."""

    reason: str


@dataclass(frozen=True)
class PayloadError:
    """A known event type whose payload fails its schema (Req 3.11)."""

    type: str
    reason: str


@dataclass(frozen=True)
class UnknownType:
    """An event type outside the catalogue (Req 3.9)."""

    type: str


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _reject_constant(name: str) -> Any:
    raise ValueError(f"non-finite JSON number {name}")


def parse_envelope(text: str) -> Envelope | EnvelopeError:
    try:
        raw = json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:  # JSONDecodeError is a ValueError
        return EnvelopeError(f"not valid JSON: {exc}")
    except RecursionError:
        return EnvelopeError("JSON nesting too deep")
    if not isinstance(raw, dict):
        return EnvelopeError("message is not a JSON object")
    try:
        return Envelope.model_validate(raw)
    except ValidationError as exc:
        return EnvelopeError(f"invalid envelope: {exc.error_count()} error(s)")


def parse_payload(env: Envelope) -> EventPayload | PayloadError | UnknownType:
    model = EVENT_MODELS.get(env.type)
    if model is None:
        return UnknownType(env.type)
    try:
        return model.model_validate(env.payload)  # type: ignore[return-value]
    except ValidationError as exc:
        return PayloadError(env.type, f"invalid {env.type} payload: {exc.error_count()} error(s)")


def envelope_to_json(env: Envelope) -> str:
    wire = {"v": env.v, "id": str(env.id), "type": env.type, "ts": env.ts, "payload": env.payload}
    return json.dumps(wire, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
