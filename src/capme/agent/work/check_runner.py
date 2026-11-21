"""Run a Project's Check_Commands after a turn and store each run (capme-agent-frontend Req 28.2).

``CheckRunner.after_turn`` returns at once: the runs happen in a background task, so the end of the
turn never waits for a check. Each run is one ``check_runs`` row, inserted when the run starts
(``ended_at`` empty) and completed when it ends. A run that times out, runs out of memory or is
refused still gets its row. Nothing here raises into a turn: a failure is logged.
"""

from __future__ import annotations

import asyncio
import json
import logging
import shlex
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from capme.agent.work.checks import CheckError, CheckResult, check_title, run_check
from capme.memory.l3 import L3Store
from capme.security.redact import redact_with, secret_values_in_use

log = logging.getLogger(__name__)

__all__ = ["CheckRunner", "result_row"]

#: A run that did not finish before the process stopped keeps ``ended_at`` empty and is not shown.
_ENDED_WITHOUT_RUN = frozenset({"TIMEOUT", "OUT_OF_MEMORY", "REFUSED"})
_STOPS_WITHOUT_CHECKS = frozenset({"BACKEND_CRASHED", "BACKEND_ERROR"})

Runner = Callable[..., Awaitable[CheckResult]]


def result_row(result: CheckResult) -> tuple[str, int | None]:
    """The ``check_runs`` columns ``(result, exit_code)`` of a finished run."""
    if result.status in _ENDED_WITHOUT_RUN:
        return result.status, result.exit_code
    return "EXITED", result.exit_code


def _now_ms() -> int:
    return int(time.time() * 1000)


def _text_of(command: str, result: CheckResult) -> str:
    """The stored output of one run. Every value the process is known to hold secret is redacted."""
    values = secret_values_in_use()
    out = redact_with(result.stdout.decode("utf-8", errors="replace"), values)
    err = redact_with(result.stderr.decode("utf-8", errors="replace"), values)
    head = f"$ {redact_with(command, values)}\nstatus {result.status} exit {result.exit_code} code {result.code or '-'}\n"
    return f"{head}--- stdout ---\n{out}\n--- stderr ---\n{err}\n"


class CheckRunner:
    def __init__(
        self,
        l3: L3Store,
        tasks: set[asyncio.Task[None]],
        sources_for: Callable[[Any], Any] | None = None,
        runner: Runner = run_check,
    ) -> None:
        self._l3 = l3
        self._tasks = tasks
        self._sources_for = sources_for
        self._run = runner
        self._active: set[str] = set()
        self._again: set[str] = set()

    def after_turn(self, runtime: Any, guard: Any, stop: str) -> None:
        """Start the Project's checks in the background. Never blocks and never raises."""
        try:
            if stop in _STOPS_WITHOUT_CHECKS:
                return
            project = guard.project
            commands = tuple(getattr(project, "check_commands", ()) or ())
            if not commands:
                return
            sid = str(runtime.record.agent_session_id)
            if sid in self._active:
                self._again.add(sid)  # one more pass after the running one, so the last turn is checked
                return
            self._active.add(sid)
            task = asyncio.get_running_loop().create_task(self._loop(project, sid, commands))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        except Exception:
            log.exception("could not start the checks of a turn")

    async def _loop(self, project: Any, sid: str, commands: tuple[str, ...]) -> None:
        try:
            while True:
                self._again.discard(sid)
                for command in commands:
                    await self.run_one(project, sid, command)
                if sid not in self._again:
                    return
        finally:
            self._active.discard(sid)
            self._again.discard(sid)

    async def run_one(self, project: Any, sid: str, command: str) -> str:
        """Run one Check_Command and store it. Returns the ``check_run_id``."""
        check_run_id = str(uuid4())
        project_id = str(project.project_id)
        try:
            argv = shlex.split(command)
        except ValueError:
            argv = []
        started = _now_ms()
        try:
            await self._l3.execute(
                "INSERT INTO check_runs (check_run_id, agent_session_id, project_id, name, argv_json, started_at)"
                " VALUES (?,?,?,?,?,?)",
                (check_run_id, sid, project_id, command[:300], json.dumps(argv), started),
            )
        except Exception:
            log.exception("could not store the start of check %r", command)
            return check_run_id
        try:
            if not argv:
                raise CheckError("the command is empty or cannot be split into arguments")
            result = await self._run(
                argv, root=Path(project.root), allow_uncapped=bool(getattr(project, "allow_uncapped_checks", False))
            )
        except asyncio.CancelledError:
            raise
        except CheckError as exc:
            log.warning("check %r was refused: %s", command, exc)
            result = CheckResult("REFUSED", None, 0.0, code="CHECK_REFUSED", started_at=time.time())
        except Exception:
            log.exception("check %r failed to run", command)
            result = CheckResult("REFUSED", None, 0.0, code="CHECK_FAILED_TO_RUN", started_at=time.time())
        await self._finish(project, sid, check_run_id, command, result, started)
        return check_run_id

    async def _finish(
        self, project: Any, sid: str, check_run_id: str, command: str, result: CheckResult, started: int
    ) -> None:
        source_id = await self._register(project, sid, check_run_id, command, result)
        outcome, code = result_row(result)
        try:
            await self._l3.execute(
                "UPDATE check_runs SET ended_at=?, result=?, exit_code=?, source_id=? WHERE check_run_id=?",
                (max(_now_ms(), started), outcome, code, source_id, check_run_id),
            )
        except Exception:
            log.exception("could not store the end of check %r", command)

    async def _register(self, project: Any, sid: str, check_run_id: str, command: str, result: CheckResult) -> str | None:
        if self._sources_for is None:
            return None
        try:
            record = await self._sources_for(project).register(
                check_title(sid, check_run_id), _text_of(command, result), kind="CHECK_RUN"
            )
            return str(record.source_id)
        except Exception:
            log.exception("could not keep the output of check %r", command)
            return None
