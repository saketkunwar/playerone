"""CAPME_Bridge core: receive algorithm, journaled send, replay (design component 3).

This is the transport-independent part of the bridge: it needs only an object with
``async send_text(str)`` (a FastAPI ``WebSocket`` qualifies). The FastAPI app, sessions,
REST handlers, auth and the Mode_Detector are added by task 9.2. Inbound handlers are
registered per payload model with :meth:`CapmeBridge.register`; ``dispatch`` is the seam the
receive algorithm calls for every new, valid inbound payload.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict

from capme.bridge.envelope import (
    PROTOCOL_VERSION,
    Envelope,
    EnvelopeError,
    PayloadError,
    UnknownType,
    envelope_to_json,
    now_ms,
    parse_envelope,
    parse_payload,
)
from capme.bridge.events import (
    INBOUND_TYPES,
    ActivityState,
    Ack,
    CognitiveMode,
    DeviceClass,
    Notice,
)
from capme.bridge.journal import Journal

log = logging.getLogger(__name__)

Handler = Callable[["ClientConnection", Any], Awaitable[None]]


@runtime_checkable
class WebSocketLike(Protocol):
    async def send_text(self, data: str) -> None: ...


class ClientConnection(BaseModel):
    """One connected client (design component 3)."""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True, validate_assignment=True)

    client_id: UUID
    client_type: Literal["android", "desktop"]
    session_id: UUID
    cognitive_mode: CognitiveMode
    device_class: DeviceClass
    manual_override: bool
    activity_state: ActivityState
    ws: WebSocketLike


class CapmeBridge:
    def __init__(self, *, journal: Journal) -> None:
        self.journal = journal
        self._connections: dict[UUID, ClientConnection] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._handlers: dict[type[Any], Handler] = {}

    def register(self, payload_type: type[Any], handler: Handler) -> None:
        self._handlers[payload_type] = handler

    def _lock(self, client_id: UUID) -> asyncio.Lock:
        return self._locks.setdefault(client_id, asyncio.Lock())

    async def _write(self, conn: ClientConnection, text: str) -> None:
        """Write a frame. A dead socket is not an error: journaled frames replay on reconnect."""
        try:
            await conn.ws.send_text(text)
        except Exception:
            log.warning("send to client %s failed", conn.client_id, exc_info=True)

    async def on_connect(self, ws: WebSocketLike, client_id: UUID, client_type: str) -> None:
        """Register the client and replay its unacknowledged envelopes in send order (Req 3.6)."""
        desktop = client_type == "desktop"
        conn = ClientConnection(
            client_id=client_id,
            client_type=client_type,  # type: ignore[arg-type]  # validated by the model
            session_id=uuid4(),
            cognitive_mode=CognitiveMode.MODE_3_DEEP_AUDIT
            if desktop
            else CognitiveMode.MODE_2_GLANCEABLE,
            device_class=DeviceClass.DESKTOP_LANDSCAPE
            if desktop
            else DeviceClass.MOBILE_PORTRAIT_TOUCH,
            manual_override=False,
            activity_state=ActivityState.UNKNOWN,
            ws=ws,
        )
        async with self._lock(client_id):
            self._connections[client_id] = conn
            await self.journal.purge_processed()
            for row in await self.journal.pending(client_id):
                await self._write(conn, row.envelope_json)

    async def send(self, conn: ClientConnection, type: str, payload: BaseModel) -> UUID:
        """Journal first, then write the frame (Req 3.5). Returns the envelope id."""
        if type == "ack":
            raise ValueError("ack envelopes are never journaled; they are sent by the receiver")
        env = Envelope(
            v=PROTOCOL_VERSION,
            id=uuid4(),
            type=type,
            ts=now_ms(),
            payload=payload.model_dump(mode="json"),
        )
        text = envelope_to_json(env)
        async with self._lock(conn.client_id):
            await self.journal.append(conn.client_id, env.id, text)
            await self._write(conn, text)
        return env.id

    async def broadcast(self, session_id: UUID, type: str, payload: BaseModel) -> None:
        for conn in list(self._connections.values()):
            if conn.session_id == session_id:
                await self.send(conn, type, payload)

    async def on_ack(self, conn: ClientConnection, acked_id: UUID) -> None:
        await self.journal.ack(conn.client_id, acked_id)

    async def _ack(self, conn: ClientConnection, envelope_id: UUID) -> None:
        env = Envelope(
            v=PROTOCOL_VERSION,
            id=uuid4(),
            type="ack",
            ts=now_ms(),
            payload=Ack(id=envelope_id).model_dump(mode="json"),
        )
        await self._write(conn, envelope_to_json(env))

    async def _notice(self, conn: ClientConnection, code: str) -> None:
        await self.send(conn, "notice", Notice(code=code, text=""))

    async def on_text_frame(self, conn: ClientConnection, text: str) -> None:
        """The receive algorithm for one text frame (Req 3.4, 3.8-3.12)."""
        env = parse_envelope(text)
        if isinstance(env, EnvelopeError):
            await self._notice(conn, "INVALID_ENVELOPE")
            return
        if env.type == "ack":
            ack = parse_payload(env)
            if isinstance(ack, Ack):
                await self.on_ack(conn, ack.id)
            else:
                await self._notice(conn, "INVALID_PAYLOAD")
            return
        await self._ack(conn, env.id)
        if await self.journal.seen(env.id):
            return
        await self.journal.mark_processed(env.id, conn.client_id)
        if env.v != PROTOCOL_VERSION:
            await self._notice(conn, "PROTOCOL_VERSION_MISMATCH")
            return
        if env.type not in INBOUND_TYPES:
            return
        payload = parse_payload(env)
        if isinstance(payload, UnknownType):
            return
        if isinstance(payload, PayloadError):
            await self._notice(conn, "INVALID_PAYLOAD")
            return
        await self.dispatch(conn, payload)

    async def dispatch(self, conn: ClientConnection, payload: Any) -> None:
        """Hand a validated inbound payload to the handler registered for its model."""
        handler = self._handlers.get(type(payload))
        if handler is not None:
            await handler(conn, payload)
