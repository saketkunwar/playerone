"""Backend Mode_Detector and the Render_Cell table (design component 5; Req 5.1-5.4, 5.9-5.13, 6.1-6.3).

Scope. The Android rules (Req 5.5-5.8) read the screen, headphones and Activity Recognition
on the phone and run in the Android_App, so no automatic rule applies to an Android client here
and its mode is retained (Req 5.9, 5.10). The desktop focus rule (Req 5.4) is implemented here
as an input (``set_desktop_focus``) because the Wire_Protocol ``mode.state`` payload carries no
focus field; nothing in this task feeds it from the wire.

State per client is a :class:`ModeRecord` held by the client's session. The live
``ClientConnection`` is a view that this class keeps in step with the record.

``send`` is the bridge's journaled send. Every change is announced with ``mode.state`` before
the call returns, which is inside the 500 ms budget of Req 5.11 and 5.13. Time comes from the
session manager's injected clock; ``tick`` runs the deferred re-evaluations of Req 5.12.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Final
from uuid import UUID

from capme.bridge.events import (
    ActivityState,
    CognitiveMode,
    DeviceClass,
    ModeState,
    Notice,
)
from capme.csp.models import RenderCell
from capme.sessions import ModeRecord, SessionManager

if TYPE_CHECKING:
    from capme.bridge.server import ClientConnection

log = logging.getLogger(__name__)

MIN_AUTO_SPACING_S: Final = 10.0  # Req 5.12

RENDER_CELL: Final[dict[tuple[CognitiveMode, DeviceClass], RenderCell]] = {
    (CognitiveMode.MODE_1_KINETIC, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.KINETIC_MOBILE,
    (CognitiveMode.MODE_1_KINETIC, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.KINETIC_DESKTOP,
    (CognitiveMode.MODE_2_GLANCEABLE, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.GLANCEABLE_MOBILE,
    (CognitiveMode.MODE_2_GLANCEABLE, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.GLANCEABLE_DESKTOP,
    (CognitiveMode.MODE_3_DEEP_AUDIT, DeviceClass.MOBILE_PORTRAIT_TOUCH): RenderCell.DEEP_AUDIT_MOBILE,
    (CognitiveMode.MODE_3_DEEP_AUDIT, DeviceClass.DESKTOP_LANDSCAPE): RenderCell.DEEP_AUDIT_DESKTOP,
}


def render_cell_for(mode: CognitiveMode, device: DeviceClass) -> RenderCell:
    """Constant-time lookup of the one Render_Cell for a pair (Req 6.1)."""
    return RENDER_CELL[(mode, device)]


def device_class_for(client_type: str) -> DeviceClass:
    """Req 5.10: the Device_Class follows the client type."""
    if client_type == "desktop":
        return DeviceClass.DESKTOP_LANDSCAPE
    if client_type == "android":
        return DeviceClass.MOBILE_PORTRAIT_TOUCH
    raise ValueError(f"unknown client_type {client_type!r}")


def default_mode_for(client_type: str) -> CognitiveMode:
    """Req 5.11: MODE_3_DEEP_AUDIT on the desktop, MODE_2_GLANCEABLE on Android."""
    return (
        CognitiveMode.MODE_3_DEEP_AUDIT
        if device_class_for(client_type) is DeviceClass.DESKTOP_LANDSCAPE
        else CognitiveMode.MODE_2_GLANCEABLE
    )


Send = Callable[..., Awaitable[UUID]]


class ModeDetector:
    def __init__(self, sessions: SessionManager, send: Send) -> None:
        self._sessions = sessions
        self._send = send

    # --- records -------------------------------------------------------------------------

    def record_for(self, conn: ClientConnection) -> ModeRecord | None:
        session = self._sessions.get(conn.session_id)
        return None if session is None else session.modes.get(conn.client_id)

    def attach(self, client_id: UUID, session_id: UUID, client_type: str) -> ModeRecord:
        """Return the client's record, creating it with the Req 5.11 defaults on first connect.

        A client that reconnects inside the same session keeps its mode and override.
        """
        session = self._sessions.get(session_id)
        if session is None:
            raise KeyError("unknown session")
        rec = session.modes.get(client_id)
        if rec is None:
            rec = ModeRecord(cognitive_mode=default_mode_for(client_type))
            session.modes[client_id] = rec
            self._evaluate(rec, client_type, exempt=True)  # Req 5.11: evaluate the applicable rules
        return rec

    @staticmethod
    def sync(conn: ClientConnection, rec: ModeRecord) -> None:
        conn.cognitive_mode = rec.cognitive_mode
        conn.manual_override = rec.manual_override
        conn.activity_state = rec.activity_state

    # --- rules ---------------------------------------------------------------------------

    @staticmethod
    def _rules(rec: ModeRecord, client_type: str) -> CognitiveMode | None:
        """The mode an automatic rule asks for, or None when no rule applies (Req 5.9).

        Req 5.4 applies only to the desktop (Req 5.10). Android rules run on the phone.
        """
        if client_type == "desktop" and rec.desktop_focused is True:
            return CognitiveMode.MODE_3_DEEP_AUDIT
        return None

    def _evaluate(self, rec: ModeRecord, client_type: str, *, exempt: bool) -> bool:
        """Apply the automatic rules to ``rec``. True when the mode changed.

        ``exempt`` skips the 10 s spacing (Req 5.3, 5.12). Otherwise a change inside the
        spacing window is deferred to ``last_auto_change_at + 10 s``.
        """
        if rec.manual_override:  # Req 5.2
            rec.pending_reeval_at = None
            return False
        target = self._rules(rec, client_type)
        if target is None or target == rec.cognitive_mode:
            rec.pending_reeval_at = None
            return False
        now = self._sessions.now()
        if not exempt and rec.last_auto_change_at is not None:
            due = rec.last_auto_change_at + MIN_AUTO_SPACING_S
            if now < due:
                rec.pending_reeval_at = due
                return False
        rec.cognitive_mode = target
        rec.last_auto_change_at = now
        rec.pending_reeval_at = None
        return True

    # --- announcements -------------------------------------------------------------------

    async def announce(self, conn: ClientConnection) -> None:
        """Send the client's current state as ``mode.state`` (Req 5.11, 5.13)."""
        rec = self.record_for(conn)
        if rec is None:
            return
        payload = ModeState(
            cognitive_mode=rec.cognitive_mode,
            device_class=conn.device_class,
            manual_override=rec.manual_override,
            affect=None,
            activity_state=rec.activity_state,
        )
        await self._send(conn, "mode.state", payload)

    # --- inputs --------------------------------------------------------------------------

    async def set_desktop_focus(self, conn: ClientConnection, focused: bool) -> None:
        """Desktop focus rule (Req 5.4). Ignored for Android clients (Req 5.10)."""
        rec = self.record_for(conn)
        if rec is None or conn.client_type != "desktop":
            return
        rec.desktop_focused = focused
        if self._evaluate(rec, conn.client_type, exempt=False):
            self.sync(conn, rec)
            await self.announce(conn)

    async def select_mode(self, conn: ClientConnection, mode: CognitiveMode, *, voice: bool = False) -> None:
        """Manual selection (Req 5.1): set the mode, set ``manual_override``, exempt from spacing.

        ``voice`` is for a mode command resolved by the Voice_Intent_Resolver: the client is also
        sent ``notice(SET_MODE, <mode>)`` so its own Mode_Detector adopts it (design component 5).
        """
        rec = self.record_for(conn)
        if rec is None:
            return
        rec.cognitive_mode = mode
        rec.manual_override = True
        rec.pending_reeval_at = None
        self.sync(conn, rec)
        await self.announce(conn)
        if voice:
            await self._send(conn, "notice", Notice(code="SET_MODE", text=mode.value))

    async def clear_override(self, conn: ClientConnection) -> None:
        """Req 5.3: clear the override and evaluate the rules at once, exempt from spacing."""
        rec = self.record_for(conn)
        if rec is None:
            return
        rec.manual_override = False
        self._evaluate(rec, conn.client_type, exempt=True)
        self.sync(conn, rec)
        await self.announce(conn)

    async def on_client_report(self, conn: ClientConnection, report: ModeState) -> None:
        """Mirror a client's own ``mode.state`` (UI toggle, client-side rules, design routing table).

        The Device_Class stays the one derived from the client type (Req 5.10); a different
        reported value is ignored. A report is not echoed back to its sender.
        """
        rec = self.record_for(conn)
        if rec is None:
            return
        if report.device_class != conn.device_class:
            log.warning("client %s reported device_class %s; keeping %s",
                        conn.client_id, report.device_class, conn.device_class)
        was_override = rec.manual_override
        mode_changed = report.cognitive_mode != rec.cognitive_mode
        rec.cognitive_mode = report.cognitive_mode
        rec.manual_override = report.manual_override
        rec.activity_state = report.activity_state or ActivityState.UNKNOWN
        if mode_changed and not report.manual_override:
            rec.last_auto_change_at = self._sessions.now()  # an automatic change by the client
        cleared = was_override and not report.manual_override
        if report.manual_override:
            rec.pending_reeval_at = None
        changed = self._evaluate(rec, conn.client_type, exempt=cleared)  # Req 5.3 when cleared
        self.sync(conn, rec)
        if changed:
            await self.announce(conn)

    # --- deferred work -------------------------------------------------------------------

    async def tick(self, conns: Iterable[ClientConnection]) -> None:
        """Re-evaluate the rules for every client whose 10 s spacing interval has ended (Req 5.12)."""
        now = self._sessions.now()
        for conn in list(conns):
            rec = self.record_for(conn)
            if rec is None or rec.pending_reeval_at is None or rec.pending_reeval_at > now:
                continue
            if self._evaluate(rec, conn.client_type, exempt=False):
                self.sync(conn, rec)
                await self.announce(conn)


__all__ = [
    "MIN_AUTO_SPACING_S",
    "RENDER_CELL",
    "ModeDetector",
    "default_mode_for",
    "device_class_for",
    "render_cell_for",
]
