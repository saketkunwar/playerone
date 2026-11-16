"""Per-turn metrics read side (design A22; Req 22.1, 22.2).

``TurnRecorder`` writes ``turn_metrics`` and ``permission_waits`` when a turn closes; the
Presenter latency is added by ``store_presenter_latency``. ``project_metrics`` returns p50 and
p95 of each metric over the last 100 turns of a Project, per backend, by the nearest-rank
method.
"""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from capme.memory.l3 import L3Store

WINDOW_TURNS = 100

#: metric name -> turn_metrics column. ``permission_wait_ms`` comes from permission_waits.
TURN_METRICS: dict[str, str] = {
    "first_event_ms": "first_event_ms",
    "first_text_ms": "first_text_ms",
    "duration_ms": "duration_ms",
    "presenter_ms": "presenter_ms",
    "credits": "credits",
    "input_tokens": "input_tokens",
    "output_tokens": "output_tokens",
}
METRIC_NAMES: tuple[str, ...] = (*TURN_METRICS, "permission_wait_ms")


def nearest_rank(values: Sequence[float], percent: float) -> float | None:
    """Nearest-rank percentile: the value at rank ``ceil(p/100 * n)`` of the sorted values."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percent / 100 * len(ordered)))
    return float(ordered[min(rank, len(ordered)) - 1])


def _summary(values: list[float]) -> dict[str, Any]:
    return {"count": len(values), "p50": nearest_rank(values, 50), "p95": nearest_rank(values, 95)}


def store_presenter_latency(l3: L3Store) -> Callable[[str, int, int], Awaitable[None]]:
    async def store(agent_session_id: str, turn_index: int, ms: int) -> None:
        await l3.execute(
            "UPDATE turn_metrics SET presenter_ms = ? WHERE agent_session_id = ? AND turn_index = ?",
            (ms, agent_session_id, turn_index),
        )

    return store


async def project_metrics(l3: L3Store, project_id: str) -> dict[str, Any]:
    """``{"window": 100, "backends": {backend: {metric: {count, p50, p95}}}}``."""
    backends = [
        str(r[0])
        for r in await l3.fetchall(
            "SELECT DISTINCT backend FROM agent_sessions WHERE project_id = ? ORDER BY backend",
            (project_id,),
        )
    ]
    columns = ", ".join(f"m.{c}" for c in TURN_METRICS.values())
    out: dict[str, Any] = {}
    for backend in backends:
        rows = await l3.fetchall(
            f"SELECT {columns} FROM turn_metrics m JOIN agent_sessions s"
            " ON s.agent_session_id = m.agent_session_id"
            " WHERE s.project_id = ? AND s.backend = ? ORDER BY m.rowid DESC LIMIT ?",
            (project_id, backend, WINDOW_TURNS),
        )
        per: dict[str, Any] = {}
        for i, name in enumerate(TURN_METRICS):
            per[name] = _summary([float(r[i]) for r in rows if r[i] is not None])
        waits = await l3.fetchall(
            "SELECT w.wait_ms FROM permission_waits w JOIN agent_sessions s"
            " ON substr(w.request_key, 1, length(s.agent_session_id) + 1) = s.agent_session_id || ':'"
            " WHERE s.project_id = ? AND s.backend = ? ORDER BY w.rowid DESC LIMIT ?",
            (project_id, backend, WINDOW_TURNS),
        )
        per["permission_wait_ms"] = _summary([float(r[0]) for r in waits])
        out[backend] = {"turns": len(rows), "metrics": per}
    return {"window": WINDOW_TURNS, "backends": out}
