"""Backend sessions (design "Session" and "Client" definitions; Req 2.15, 5.11, 20.1).

A session starts when a client connects and no session is active. It stays active while at
least one client is connected and ends ``idle_s`` seconds after the last client disconnects
(``CAPME_SESSION_IDLE_S``, default 1800). A client that reconnects inside that window rejoins
the same session and keeps the Cognitive_Mode it had (Req 5.11). Ending a session clears the
backend L1 tables for that ``session_id`` (Req 20.1).

Time comes from an injected clock (seconds, monotonic) so expiry is testable without sleeping.
Nothing here runs a timer: ``SessionManager.sweep`` is called by the bridge's maintenance tick
and by ``join``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from capme.bridge.events import ActivityState, CognitiveMode
from capme.memory.l1 import SessionMemory

Clock = Callable[[], float]


@dataclass
class ModeRecord:
    """Per-client Mode_Detector state kept for the life of the session (design component 5).

    ``cognitive_mode``, ``manual_override`` and ``activity_state`` are the truth; the live
    ``ClientConnection`` is a view of them.
    """

    cognitive_mode: CognitiveMode
    manual_override: bool = False
    activity_state: ActivityState = ActivityState.UNKNOWN
    last_auto_change_at: float | None = None
    pending_reeval_at: float | None = None
    desktop_focused: bool | None = None  # None = no focus signal received yet


@dataclass
class Session:
    session_id: UUID
    started_at: float
    csp_enabled: bool = True  # Req 2.15: enabled when the session starts
    clients: set[UUID] = field(default_factory=set)  # currently connected client ids
    idle_since: float | None = None  # when the last client left; None while any is connected
    modes: dict[UUID, ModeRecord] = field(default_factory=dict)


class SessionManager:
    def __init__(
        self,
        *,
        idle_s: float,
        clock: Clock = time.monotonic,
        memory: SessionMemory | None = None,
    ) -> None:
        if idle_s <= 0:
            raise ValueError("idle_s must be positive")
        self.idle_s = idle_s
        self._clock = clock
        self.memory = memory if memory is not None else SessionMemory()
        self._sessions: dict[UUID, Session] = {}
        self._current: UUID | None = None

    def now(self) -> float:
        return self._clock()

    def get(self, session_id: UUID) -> Session | None:
        return self._sessions.get(session_id)

    def session_ids(self) -> set[UUID]:
        return set(self._sessions)

    def _is_expired(self, session: Session) -> bool:
        return session.idle_since is not None and self._clock() - session.idle_since >= self.idle_s

    def sweep(self) -> list[UUID]:
        """End every session that has had no connected client for ``idle_s`` seconds."""
        expired = [s.session_id for s in self._sessions.values() if self._is_expired(s)]
        for sid in expired:
            self.end(sid)
        return expired

    def end(self, session_id: UUID) -> None:
        """End a session and clear its backend L1 state (Req 20.1). Unknown ids are ignored."""
        if self._sessions.pop(session_id, None) is None:
            return
        self.memory.end_session(str(session_id))
        if self._current == session_id:
            self._current = None

    def join(self, client_id: UUID) -> Session:
        """Attach a connecting client to the active session, or start a new one."""
        self.sweep()
        session = self._sessions.get(self._current) if self._current is not None else None
        if session is None:
            session = Session(session_id=uuid4(), started_at=self._clock())
            self._sessions[session.session_id] = session
            self._current = session.session_id
        session.clients.add(client_id)
        session.idle_since = None
        return session

    def leave(self, session_id: UUID, client_id: UUID) -> None:
        """Record a disconnect. The idle window starts when the last client leaves."""
        session = self._sessions.get(session_id)
        if session is None:
            return
        session.clients.discard(client_id)
        if not session.clients:
            session.idle_since = self._clock()

    def set_csp_enabled(self, session_id: UUID, enabled: bool) -> bool:
        """Req 2.13, 2.14. False when the session does not exist."""
        session = self._sessions.get(session_id)
        if session is None:
            return False
        session.csp_enabled = enabled
        return True

    def csp_enabled(self, session_id: UUID) -> bool:
        session = self._sessions.get(session_id)
        return session.csp_enabled if session is not None else True
