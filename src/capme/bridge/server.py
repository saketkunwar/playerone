"""CAPME_Bridge core: receive algorithm, journaled send, replay (design component 3).

This is the transport-independent part of the bridge: it needs only an object with
``async send_text(str)`` (a FastAPI ``WebSocket`` qualifies). Inbound handlers are registered
per payload model with :meth:`CapmeBridge.register`; ``dispatch`` is the seam the receive
algorithm calls for every new, valid inbound payload.

Task 9.2 adds sessions and the backend Mode_Detector. They are optional: a bridge built with
``CapmeBridge(journal=...)`` behaves as before (fresh ``session_id`` per connection, no
built-in handling). With ``sessions=...`` the bridge joins each client to the active session,
mirrors ``mode.state`` reports into the Mode_Detector, applies ``control`` capme_enable and
capme_disable to the session (Req 2.13-2.15) and stamps ``render_cell`` on ``csp.ready``
(Req 6.2, 6.3). The FastAPI app and REST routes live in ``capme.app`` and ``capme.rest``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, ValidationError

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
    Control,
    CspReady,
    DeviceClass,
    ModeState,
    Notice,
)
from capme.bridge.journal import Journal
from capme.bridge.mode_detector import ModeDetector, device_class_for, render_cell_for
from capme.csp.models import CSP
from capme.sessions import SessionManager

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
    def __init__(self, *, journal: Journal, sessions: SessionManager | None = None) -> None:
        self.journal = journal
        self.sessions = sessions
        self.modes: ModeDetector | None = (
            ModeDetector(sessions, self.send) if sessions is not None else None
        )
        self._connections: dict[UUID, ClientConnection] = {}
        self._locks: dict[UUID, asyncio.Lock] = {}
        self._failed: dict[UUID, ClientConnection] = {}
        self._handlers: dict[type[Any], Handler] = {}
        self._extra_models: dict[str, type[Any]] = {}
        #: Awaited after a connection was forgotten (for example to drop its subscriptions).
        self.disconnect_hooks: list[Callable[[ClientConnection], Awaitable[None]]] = []
        #: Awaited after a client has connected and its journal replay (for example ledger hydration).
        self.connect_hooks: list[Callable[[ClientConnection], Awaitable[None]]] = []

    def register(
        self, payload_type: type[Any], handler: Handler, event_type: str | None = None
    ) -> None:
        """Register the handler for ``payload_type``.

        With ``event_type`` the bridge also accepts that envelope type as inbound and parses its
        payload with ``payload_type``. ``EVENT_MODELS`` and ``INBOUND_TYPES`` stay unchanged;
        agent types are added this way because ``events`` cannot import ``agent_events``.
        """
        self._handlers[payload_type] = handler
        if event_type is not None:
            self._extra_models[event_type] = payload_type

    def _lock(self, client_id: UUID) -> asyncio.Lock:
        return self._locks.setdefault(client_id, asyncio.Lock())

    async def _write(self, conn: ClientConnection, text: str) -> None:
        """Write a frame. A dead socket is not an error: journaled frames replay on reconnect."""
        try:
            await conn.ws.send_text(text)
        except Exception:
            # Log the first failure of a socket with its traceback, later ones without: a closed
            # socket that is still registered fails on every frame.
            if self._failed.get(conn.client_id) is conn:
                return
            self._failed[conn.client_id] = conn
            log.warning("send to client %s failed; later failures on this socket are not logged", conn.client_id, exc_info=True)

    def connection(self, client_id: UUID) -> ClientConnection | None:
        return self._connections.get(client_id)

    def connections(self) -> list[ClientConnection]:
        return list(self._connections.values())

    def _new_connection(
        self, ws: WebSocketLike, client_id: UUID, client_type: str
    ) -> ClientConnection:
        """Build the connection; with sessions, join the active session and restore its mode."""
        if self.sessions is None or self.modes is None:
            desktop = client_type == "desktop"
            return ClientConnection(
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
        device = device_class_for(client_type)  # ValueError for an unknown client_type
        session = self.sessions.join(client_id)
        rec = self.modes.attach(client_id, session.session_id, client_type)
        return ClientConnection(
            client_id=client_id,
            client_type=client_type,  # type: ignore[arg-type]  # validated by device_class_for
            session_id=session.session_id,
            cognitive_mode=rec.cognitive_mode,
            device_class=device,
            manual_override=rec.manual_override,
            activity_state=rec.activity_state,
            ws=ws,
        )

    async def on_connect(
        self, ws: WebSocketLike, client_id: UUID, client_type: str
    ) -> ClientConnection:
        """Register the client and replay its unacknowledged envelopes in send order (Req 3.6).

        With sessions configured the client then receives ``mode.state`` (Req 5.11).
        """
        conn = self._new_connection(ws, client_id, client_type)
        self._connections[client_id] = conn  # no await between joining the session and here
        try:
            async with self._lock(client_id):
                await self.journal.purge_processed()
                for row in await self.journal.pending(client_id):
                    await self._write(conn, row.envelope_json)
            if self.modes is not None:
                await self.modes.announce(conn)
            for hook in self.connect_hooks:
                await hook(conn)
        except BaseException:
            # Cancelled or failed half way (for example a socket closed during connect): do not
            # leave a registered connection or a session member behind.
            await self.on_disconnect(conn)
            raise
        return conn

    async def on_disconnect(self, conn: ClientConnection) -> None:
        """Forget the connection. A stale socket replaced by a reconnect is ignored."""
        if self._connections.get(conn.client_id) is not conn:
            return
        del self._connections[conn.client_id]
        self._failed.pop(conn.client_id, None)
        if self.sessions is not None:
            self.sessions.leave(conn.session_id, conn.client_id)
        for hook in self.disconnect_hooks:
            try:
                await hook(conn)
            except Exception:
                log.exception("disconnect hook failed for client %s", conn.client_id)

    async def tick(self) -> None:
        """Maintenance: end idle sessions, run deferred Mode_Detector re-evaluations (Req 5.12)."""
        if self.sessions is None or self.modes is None:
            return
        self.sessions.sweep()
        await self.modes.tick(self._connections.values())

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

    async def send_csp_ready(self, session_id: UUID, csp: CSP) -> bool:
        """Send ``csp.ready`` to every client of the session with that client's Render_Cell.

        Each client's cell is captured once, before any frame is written, so a ``mode.state``
        change during the send does not affect this CSP (Req 6.2, 6.3). Returns False, sending
        nothing, when CSP generation is disabled for the session (Req 2.14).
        """
        if self.sessions is not None and not self.sessions.csp_enabled(session_id):
            return False
        targets = [
            (conn, render_cell_for(conn.cognitive_mode, conn.device_class))
            for conn in self._connections.values()
            if conn.session_id == session_id
        ]
        for conn, cell in targets:
            await self.send(
                conn, "csp.ready", CspReady(message_id=csp.message_id, csp=csp, render_cell=cell)
            )
        return True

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

    async def on_binary_frame(self, conn: ClientConnection) -> None:
        """A binary frame is not an envelope (Req 3.12): notice, no ack."""
        await self._notice(conn, "INVALID_ENVELOPE")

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
        extra = self._extra_models.get(env.type)
        if extra is not None:
            try:
                await self.dispatch(conn, extra.model_validate(env.payload))
            except ValidationError:
                await self._notice(conn, "INVALID_PAYLOAD")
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
        """Built-in session handling, then the handler registered for the payload's model."""
        if self.sessions is not None and self.modes is not None:
            if isinstance(payload, ModeState):
                await self.modes.on_client_report(conn, payload)
            elif isinstance(payload, Control) and payload.action in ("capme_enable", "capme_disable"):
                self.sessions.set_csp_enabled(conn.session_id, payload.action == "capme_enable")
        handler = self._handlers.get(type(payload))
        if handler is not None:
            await handler(conn, payload)
