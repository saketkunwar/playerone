"""Permission request rows in L3 (capme-agent-frontend Req 28.1, design A28).

One row per permission request, keyed ``<agent_session_id>:<turn_index>:<json-rpc id>`` (the key
``permission_waits`` already uses). The row is inserted RECEIVED when the request arrives and
moves to a terminal state in the write that precedes the answer. A terminal state always carries
``answered_at`` (the table CHECK requires it). Times are epoch milliseconds from the wall clock.

``received``, ``proposed`` and ``held`` are bookkeeping: a failure is logged and the request goes on.
``answered`` is the fail-closed write: it raises, and the caller must not send ``allow_once``.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from capme.memory.l3 import L3Store

log = logging.getLogger(__name__)

__all__ = ["L3PermissionLog", "PermissionLog", "TERMINAL_STATES", "state_of_option"]

TERMINAL_STATES = ("ALLOWED", "REJECTED", "EXPIRED", "CANCELLED")


def state_of_option(option_kind: str | None) -> str:
    """The terminal state an answer leads to; only ``allow_once`` allows."""
    return "ALLOWED" if option_kind == "allow_once" else "REJECTED"


class PermissionLog(Protocol):
    async def received(self, session_id: str, request_id: Any, turn_index: int, tool_call_id: str | None) -> None: ...
    async def proposed(self, session_id: str, request_id: Any, proposal_id: str) -> None: ...
    async def held(self, session_id: str, request_id: Any) -> None: ...
    async def answered(
        self, session_id: str, request_id: Any, state: str, option_kind: str | None, *, overwrite: bool = False
    ) -> None: ...
    def finish(self, session_id: str, request_id: Any) -> None: ...


@dataclass(frozen=True)
class _Open:
    request_key: str
    session_id: str
    turn_index: int
    tool_call_id: str | None
    received_at: int


class L3PermissionLog:
    def __init__(self, l3: L3Store, clock_ms: Callable[[], int] | None = None) -> None:
        self._l3 = l3
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._open: dict[tuple[str, str], _Open] = {}

    async def received(self, session_id: str, request_id: Any, turn_index: int, tool_call_id: str | None) -> None:
        key = f"{session_id}:{turn_index}:{request_id}"
        info = _Open(key, session_id, int(turn_index), tool_call_id, self._clock_ms())
        self._open[(session_id, str(request_id))] = info  # kept even if the insert fails, so ``answered`` can upsert
        try:
            await self._l3.execute(
                "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, tool_call_id,"
                " state, received_at) VALUES (?,?,?,?,'RECEIVED',?)"
                " ON CONFLICT(request_key) DO UPDATE SET state='RECEIVED', tool_call_id=excluded.tool_call_id,"
                " proposal_id=NULL, option_sent=NULL, received_at=excluded.received_at, answered_at=NULL",
                (key, session_id, info.turn_index, tool_call_id, info.received_at),
            )
        except Exception:
            log.exception("could not store permission request %s", key)

    async def _step(self, session_id: str, request_id: Any, sql: str, *params: Any) -> None:
        info = self._open.get((session_id, str(request_id)))
        if info is None:
            return
        try:
            await self._l3.execute(sql, (*params, info.request_key))
        except Exception:
            log.exception("could not update permission request %s", info.request_key)

    async def proposed(self, session_id: str, request_id: Any, proposal_id: str) -> None:
        await self._step(
            session_id, request_id,
            "UPDATE permission_requests SET state='PROPOSED', proposal_id=? WHERE answered_at IS NULL AND request_key=?",
            proposal_id,
        )

    async def held(self, session_id: str, request_id: Any) -> None:
        await self._step(
            session_id, request_id,
            "UPDATE permission_requests SET state='HELD' WHERE answered_at IS NULL AND request_key=?",
        )

    async def answered(
        self, session_id: str, request_id: Any, state: str, option_kind: str | None, *, overwrite: bool = False
    ) -> None:
        """Write the terminal state. Raises when the write fails. ``overwrite`` replaces an earlier terminal state."""
        if state not in TERMINAL_STATES:
            raise ValueError(f"not a terminal state: {state}")
        info = self._open.get((session_id, str(request_id)))
        if info is None:
            return  # the request was never recorded (no turn context); nothing to move
        guard = "" if overwrite else " WHERE permission_requests.answered_at IS NULL"
        await self._l3.execute(
            "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, tool_call_id,"
            " state, option_sent, received_at, answered_at) VALUES (?,?,?,?,?,?,?,?)"
            " ON CONFLICT(request_key) DO UPDATE SET state=excluded.state, option_sent=excluded.option_sent,"
            f" answered_at=excluded.answered_at{guard}",
            (info.request_key, info.session_id, info.turn_index, info.tool_call_id, state, option_kind,
             info.received_at, max(self._clock_ms(), info.received_at)),
        )

    def finish(self, session_id: str, request_id: Any) -> None:
        self._open.pop((session_id, str(request_id)), None)
