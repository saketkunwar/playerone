"""Store Budget_Guard warnings in L3 so the catch-up report can show them (Req 28.3)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

from capme.memory.l3 import L3Store

log = logging.getLogger(__name__)

__all__ = ["l3_warning_sink"]


def l3_warning_sink(l3: L3Store, tasks: set[asyncio.Task[None]]) -> Callable[[str, str, str], None]:
    """A ``BudgetGuard`` warning sink. The guard is synchronous, so each write is scheduled as a task.

    The task is kept in ``tasks`` (the agent stack cancels them on close). ``INSERT OR IGNORE`` makes a
    repeated warning for the same project, day and budget key a no-op.
    """

    async def write(project_id: str, local_date: str, budget_key: str) -> None:
        try:
            await l3.execute(
                "INSERT OR IGNORE INTO budget_warnings (project_id, local_date, metric) VALUES (?,?,?)",
                (project_id, local_date, budget_key),
            )
        except Exception:
            log.exception("could not store a budget warning")

    def sink(project_id: str, local_date: str, budget_key: str) -> None:
        task = asyncio.get_running_loop().create_task(write(project_id, local_date, budget_key))
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    return sink
