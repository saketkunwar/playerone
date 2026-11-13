"""Recovery (component A21; Req 19).

* Crash inside a turn (19.1, 19.2): ``AgentGateway`` ends the turn BACKEND_CRASHED, sets the
  session FAILED and drops queued prompts; ``crash_handler_for`` settles the pending permission
  requests of the dead child. No prompt is ever resent.
* Startup sweep (19.3): ``RecoveryService.startup_sweep`` marks RUNNING, WAITING_ON_USER and
  STALLED sessions INTERRUPTED, closes unanswered permission requests and their proposals and
  ledger entries as CANCELLED, DECLINED and SUPERSEDED, and stops every kiro-cli process group
  that ``agent_processes`` records as started by CAPME and that still runs.
* Shutdown (19.4): ``graceful_shutdown`` wraps ``AgentGateway.shutdown``; the FastAPI lifespan
  calls it.

No model is called here.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import signal
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from capme.agent.backends.kiro.process import ProcessRow
from capme.memory.l3 import L3Store

log = logging.getLogger(__name__)

INTERRUPTIBLE = ("RUNNING", "WAITING_ON_USER", "STALLED")
UNANSWERED_REQUESTS = ("RECEIVED", "PROPOSED", "AWAITING", "HELD")
OPEN_PROPOSALS = ("AWAITING", "DEFERRED", "EXECUTING")
KILL_GRACE_S = 3.0
SHUTDOWN_GRACE_S = 10.0
_START_SLACK_MS = 2000


def _marks(values: Sequence[object]) -> str:
    return ",".join("?" for _ in values)


def _now_ms() -> int:
    return int(time.time() * 1000)


class _Cancellable(Protocol):
    async def cancel(self, session_id: str, request_id: Any, *, process_alive: bool = ...) -> None: ...


def crash_handler_for(bridge: _Cancellable) -> Callable[[str, list[Any]], Awaitable[None]]:
    """Gateway ``crash_handler``: each pending request is cancelled for a dead process (Req 9.9)."""

    async def handle(session_id: str, pending: list[Any]) -> None:
        for request_id in pending:
            with contextlib.suppress(Exception):
                await bridge.cancel(session_id, request_id, process_alive=False)

    return handle


# ----- process identity -----


def _process_start_ms(pid: int) -> int | None:
    """Start time of ``pid`` in epoch milliseconds from /proc, or None when it cannot be read."""
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as handle:
            stat = handle.read()
        ticks = int(stat.rsplit(")", 1)[1].split()[19])
        with open("/proc/stat", encoding="ascii") as handle:
            btime = next(int(line.split()[1]) for line in handle if line.startswith("btime "))
    except (OSError, ValueError, IndexError, StopIteration):
        return None
    return int(btime * 1000 + ticks * 1000 / os.sysconf("SC_CLK_TCK"))


def is_recorded_process(pid: int, pgid: int, started_at: int) -> bool:
    """True when ``pid`` is alive and is the process CAPME recorded, not a reused pid.

    The recorded process group must match, and the process must have started no later than
    the row was written. When this cannot be verified the answer is False (nothing is killed).
    """
    try:
        if os.getpgid(pid) != pgid:
            return False
    except (ProcessLookupError, PermissionError):
        return False
    started = _process_start_ms(pid)
    return started is not None and started <= started_at + _START_SLACK_MS


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


async def kill_group(pgid: int, grace_s: float = KILL_GRACE_S) -> None:
    """SIGTERM the group, wait up to ``grace_s``, then SIGKILL."""
    if pgid <= 1 or pgid == os.getpgrp():
        return
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(pgid, signal.SIGTERM)
    deadline = time.monotonic() + grace_s
    while time.monotonic() < deadline and _group_alive(pgid):
        await asyncio.sleep(0.05)
    if _group_alive(pgid):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pgid, signal.SIGKILL)


@dataclass
class SweepReport:
    sessions_interrupted: list[str] = field(default_factory=list)
    requests_cancelled: int = 0
    proposals_declined: int = 0
    ledger_superseded: int = 0
    processes_killed: list[int] = field(default_factory=list)
    processes_gone: int = 0


class RecoveryService:
    """Startup sweep and process table upkeep over L3."""

    def __init__(
        self,
        db: L3Store,
        *,
        clock: Callable[[], int] = _now_ms,
        identity: Callable[[int, int, int], bool] = is_recorded_process,
        killer: Callable[[int], Awaitable[None]] = kill_group,
    ) -> None:
        self._db = db
        self._clock = clock
        self._identity = identity
        self._killer = killer

    # ----- process table (Req 19.3) -----

    async def record_process(self, row: ProcessRow, agent_session_id: str = "") -> None:
        """``KiroAcpBackend(recorder=...)`` target: written before the first stdin write.

        The session id comes from ``row.agent_session_id`` unless the caller gives one.
        """
        agent_session_id = agent_session_id or row.agent_session_id
        await self._db.execute(
            "INSERT OR REPLACE INTO agent_processes (agent_session_id, pid, pgid, unit, started_at, ended_at)"
            " VALUES (?, ?, ?, ?, ?, NULL)",
            (agent_session_id, row.pid, row.pgid, row.unit, self._clock()),
        )

    async def mark_process_ended(self, pid: int) -> None:
        await self._db.execute(
            "UPDATE agent_processes SET ended_at = ? WHERE pid = ? AND ended_at IS NULL",
            (self._clock(), pid),
        )

    async def kill_recorded(self, report: SweepReport | None = None) -> list[int]:
        """Stop every recorded kiro-cli group that still runs; return the pids stopped."""
        rows = await self._db.fetchall(
            "SELECT pid, pgid, started_at FROM agent_processes WHERE ended_at IS NULL"
        )
        killed: list[int] = []
        for pid, pgid, started_at in rows:
            if self._identity(int(pid), int(pgid), int(started_at)):
                try:
                    await self._killer(int(pgid))
                    killed.append(int(pid))
                except Exception:
                    log.exception("could not stop recorded process %s", pid)
                    continue
            elif report is not None:
                report.processes_gone += 1
            await self._db.execute(
                "UPDATE agent_processes SET ended_at = ? WHERE pid = ? AND started_at = ?",
                (self._clock(), pid, started_at),
            )
        if report is not None:
            report.processes_killed.extend(killed)
        return killed

    # ----- startup sweep (Req 19.3) -----

    async def startup_sweep(self) -> SweepReport:
        """Run once at start, before any session is served. Nothing is resent or approved."""
        report = SweepReport()
        now = self._clock()
        marks = _marks
        async with self._db.write() as conn:
            async with conn.execute(
                f"SELECT agent_session_id FROM agent_sessions WHERE status IN ({marks(INTERRUPTIBLE)})",
                INTERRUPTIBLE,
            ) as cur:
                report.sessions_interrupted = [str(r[0]) for r in await cur.fetchall()]
            await conn.execute(
                f"UPDATE agent_sessions SET status = 'INTERRUPTED', last_activity_at = ?"
                f" WHERE status IN ({marks(INTERRUPTIBLE)})",
                (now, *INTERRUPTIBLE),
            )
            # Proposals tied to a dead request: the unanswered requests' own, and any open agent proposal.
            async with conn.execute(
                f"SELECT proposal_id FROM permission_requests WHERE proposal_id IS NOT NULL"
                f" AND state IN ({marks(UNANSWERED_REQUESTS)})",
                UNANSWERED_REQUESTS,
            ) as cur:
                request_proposals = {str(r[0]) for r in await cur.fetchall()}
            async with conn.execute(
                f"SELECT proposal_id FROM hitl_proposals WHERE agent_session_id IS NOT NULL"
                f" AND status IN ({marks(OPEN_PROPOSALS)})",
                OPEN_PROPOSALS,
            ) as cur:
                open_proposals = {str(r[0]) for r in await cur.fetchall()}
            proposals = sorted(request_proposals | open_proposals)
            cur2 = await conn.execute(
                f"UPDATE permission_requests SET state = 'CANCELLED', answered_at = ?"
                f" WHERE state IN ({marks(UNANSWERED_REQUESTS)})",
                (now, *UNANSWERED_REQUESTS),
            )
            report.requests_cancelled = cur2.rowcount
            if proposals:
                ids = marks(proposals)
                cur3 = await conn.execute(
                    f"UPDATE hitl_proposals SET status = 'DECLINED', decided_at = ?"
                    f" WHERE proposal_id IN ({ids}) AND status IN ({marks(OPEN_PROPOSALS)})",
                    (now, *proposals, *OPEN_PROPOSALS),
                )
                report.proposals_declined = cur3.rowcount
                cur4 = await conn.execute(
                    f"UPDATE ledger_entries SET status = 'SUPERSEDED', resolved_at = ?"
                    f" WHERE status = 'PINNED_UNRESOLVED' AND proposal_id IN ({ids})",
                    (now, *proposals),
                )
                report.ledger_superseded = cur4.rowcount
        await self.kill_recorded(report)
        return report


async def graceful_shutdown(
    gateway: Any, service: RecoveryService | None = None, grace_s: float = SHUTDOWN_GRACE_S
) -> None:
    """Req 19.4: cancel turns, answer pending requests as cancelled, wait, then kill the groups."""
    await gateway.shutdown(grace_s, service.kill_recorded if service is not None else None)
