"""Budget_Guard (component A17; Req 18.1, 18.2, 18.3). Deterministic, no LLM calls.

Usage is summed per project, metric and local calendar day in SQLite. Kiro credits are
governed by `kiro_credits_per_day`; Muse input and output tokens share `muse_tokens_per_day`.
"""

from __future__ import annotations

import datetime as dt
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

log = logging.getLogger(__name__)

KIRO_CREDITS = "KIRO_CREDITS"
MUSE_INPUT_TOKENS = "MUSE_INPUT_TOKENS"
MUSE_OUTPUT_TOKENS = "MUSE_OUTPUT_TOKENS"

BUDGET_WARNING = "BUDGET_WARNING"
BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"

# metric -> governing budget key
_BUDGET_OF = {
    KIRO_CREDITS: "kiro_credits_per_day",
    MUSE_INPUT_TOKENS: "muse_tokens_per_day",
    MUSE_OUTPUT_TOKENS: "muse_tokens_per_day",
}
# backend -> (budget key, metrics summed)
_GOVERNED = {
    "kiro": ("kiro_credits_per_day", (KIRO_CREDITS,)),
    "muse": ("muse_tokens_per_day", (MUSE_INPUT_TOKENS, MUSE_OUTPUT_TOKENS)),
    "presenter": ("muse_tokens_per_day", (MUSE_INPUT_TOKENS, MUSE_OUTPUT_TOKENS)),
    "direct": ("muse_tokens_per_day", (MUSE_INPUT_TOKENS, MUSE_OUTPUT_TOKENS)),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS budget_usage (
    project_id TEXT NOT NULL, local_date TEXT NOT NULL, metric TEXT NOT NULL,
    amount INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS budget_usage_key ON budget_usage (project_id, local_date);
CREATE TABLE IF NOT EXISTS budget_warned (
    project_id TEXT NOT NULL, local_date TEXT NOT NULL, budget_key TEXT NOT NULL,
    PRIMARY KEY (project_id, local_date, budget_key)
);
"""


@dataclass(frozen=True)
class PromptDecision:
    allowed: bool
    code: str | None = None
    message: str = ""

    def __bool__(self) -> bool:
        return self.allowed


def _stored(amount: int | float) -> int | float:
    return int(amount) if float(amount).is_integer() else float(amount)


def _notice(code: str, message: str) -> dict[str, str]:
    return {"type": "notice", "code": code, "message": message}


class BudgetGuard:
    def __init__(
        self,
        db_path: str | Path,
        budgets: Mapping[str, float] | None = None,
        notice_sink: Callable[[Any], Any] | None = None,
        clock: Callable[[], dt.date] | None = None,
        warning_sink: Callable[[str, str, str], Any] | None = None,
    ) -> None:
        self._budgets: Mapping[str, float] = dict(budgets or {})
        self._sink = notice_sink
        #: Called with ``(project_id, local_date, budget_key)`` once per new warning (Req 28.3). It must
        #: not block: the guard is synchronous and runs on the event loop.
        self._warning_sink = warning_sink
        self._clock = clock or dt.date.today
        self._db = sqlite3.connect(str(db_path))
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def _limit(self, budget_key: str, project: Any = None) -> float | None:
        source = getattr(project, "budgets", None)
        if not isinstance(source, Mapping) or budget_key not in source:
            source = self._budgets
        value = source.get(budget_key)
        return float(value) if value is not None else None

    def _emit(self, notice: dict[str, str]) -> None:
        if self._sink is not None:
            self._sink(notice)

    def _record_warning(self, project_id: str, local_date: str, budget_key: str) -> None:
        if self._warning_sink is None:
            return
        try:
            self._warning_sink(project_id, local_date, budget_key)
        except Exception:  # noqa: BLE001 - a report row must never stop usage from being counted
            log.exception("could not hand a budget warning to its sink")

    def usage(
        self, project_id: str, local_date: dt.date, metrics: tuple[str, ...]
    ) -> int | float:
        marks = ",".join("?" for _ in metrics)
        row = self._db.execute(
            f"SELECT COALESCE(SUM(amount), 0) FROM budget_usage "
            f"WHERE project_id=? AND local_date=? AND metric IN ({marks})",
            (project_id, local_date.isoformat(), *metrics),
        ).fetchone()
        total = row[0]
        # Whole numbers stay ints; fractional Kiro credits (for example 0.078) are kept.
        return int(total) if float(total).is_integer() else float(total)

    def usage_today(self, project_id: str, budget_key: str) -> int | float:
        """Usage of one budget key (for example ``kiro_credits_per_day``) for the local date."""
        metrics = tuple(m for m, k in _BUDGET_OF.items() if k == budget_key)
        return self.usage(project_id, self._clock(), metrics) if metrics else 0

    def limit_for(self, budget_key: str, project: Any = None) -> float | None:
        """The configured limit of a budget key, or None when none is set."""
        return self._limit(budget_key, project)

    def record_usage(
        self,
        project_id: str,
        metric: str,
        amount: int | float,
        local_date: dt.date | None = None,
        project: Any = None,
    ) -> dict[str, str] | None:
        """Add one usage event. Returns the BUDGET_WARNING notice if this event crossed 80%."""
        day = local_date or self._clock()
        self._db.execute(
            "INSERT INTO budget_usage (project_id, local_date, metric, amount) VALUES (?,?,?,?)",
            (project_id, day.isoformat(), metric, _stored(amount)),
        )
        notice = None
        budget_key = _BUDGET_OF.get(metric)
        limit = self._limit(budget_key, project) if budget_key else None
        if budget_key and limit is not None:
            metrics = tuple(m for m, k in _BUDGET_OF.items() if k == budget_key)
            total = self.usage(project_id, day, metrics)
            if total * 5 >= limit * 4:
                cur = self._db.execute(
                    "INSERT OR IGNORE INTO budget_warned VALUES (?,?,?)",
                    (project_id, day.isoformat(), budget_key),
                )
                if cur.rowcount:
                    notice = _notice(BUDGET_WARNING, f"{budget_key} reached 80% ({total} of {limit:g})")
                    self._emit(notice)
                    self._record_warning(project_id, day.isoformat(), budget_key)
        self._db.commit()
        return notice

    async def record_muse_usage(
        self,
        project_id: Any,
        input_tokens: int,
        output_tokens: int,
        local_date: dt.date | None = None,
    ) -> None:
        """``DirectBackend(budget=...)`` target: Muse tokens of one call (Req 18.1)."""
        pid = str(project_id)
        if input_tokens > 0:
            self.record_usage(pid, MUSE_INPUT_TOKENS, input_tokens, local_date)
        if output_tokens > 0:
            self.record_usage(pid, MUSE_OUTPUT_TOKENS, output_tokens, local_date)

    def exhausted(self, project: Any, backend: str, local_date: dt.date | None = None) -> bool:
        """True at or above the governing budget. Sends no notice (use ``may_prompt`` for that)."""
        day = local_date or self._clock()
        governed = _GOVERNED.get(backend.lower())
        if governed is None:
            return False
        budget_key, metrics = governed
        limit = self._limit(budget_key, project)
        if limit is None:
            return False
        project_id = str(getattr(project, "id", None) or getattr(project, "project_id", project))
        return self.usage(project_id, day, metrics) >= limit

    def may_prompt(self, project: Any, backend: str, local_date: dt.date | None = None) -> PromptDecision:
        """Block a new prompt at or above the governing budget (Req 18.3)."""
        day = local_date or self._clock()
        governed = _GOVERNED.get(backend.lower())
        if governed is None:
            return PromptDecision(True)
        budget_key, metrics = governed
        limit = self._limit(budget_key, project)
        if limit is None:
            return PromptDecision(True)
        project_id = str(getattr(project, "id", None) or getattr(project, "project_id", project))
        total = self.usage(project_id, day, metrics)
        if total < limit:
            return PromptDecision(True)
        message = f"{budget_key} exhausted ({total} of {limit:g})"
        self._emit(_notice(BUDGET_EXHAUSTED, message))
        return PromptDecision(False, BUDGET_EXHAUSTED, message)
