"""L4 decision log for Jev_Classifier calls, written off the hot path.

Implements Requirements 21.18 and 21.19 (design component 18). ``record`` only
builds a row and puts it on a bounded queue; a single background task writes
batches to the ``jev_decisions`` table of the L4 store. ``record`` never blocks,
never raises, and a full queue or a failed write drops the entry with a logged
warning, so a logging problem cannot change or delay a classification.
``close`` flushes what is queued (bounded by a timeout) and stops the task.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol

from pydantic import BaseModel

from capme.memory.sqlite import SqlParams

__all__ = [
    "DEFAULT_BATCH_SIZE",
    "DEFAULT_QUEUE_SIZE",
    "INSERT_DECISION_SQL",
    "DecisionRecord",
    "DecisionSink",
    "JevDecisionLog",
    "build_decision_record",
    "inputs_sha256",
]

_log = logging.getLogger(__name__)

DEFAULT_QUEUE_SIZE = 1024
DEFAULT_BATCH_SIZE = 64
DEFAULT_CLOSE_TIMEOUT_S = 5.0

INSERT_DECISION_SQL = (
    "INSERT INTO jev_decisions (decision_id, call_site, inputs_sha256, outputs_json, "
    "model_version, latency_ms, safe_default_applied, created_at) VALUES (?,?,?,?,?,?,?,?)"
)


class DecisionSink(Protocol):
    """The part of ``L4Store`` the log needs."""

    async def executemany(self, sql: str, rows: Iterable[SqlParams]) -> None: ...


@dataclass(frozen=True)
class DecisionRecord:
    decision_id: str
    call_site: str
    inputs_sha256: str
    outputs_json: str
    model_version: str
    latency_ms: float
    safe_default_applied: bool
    created_at_ms: int

    def as_row(self) -> tuple[str, str, str, str, str, float, int, int]:
        return (
            self.decision_id,
            self.call_site,
            self.inputs_sha256,
            self.outputs_json,
            self.model_version,
            self.latency_ms,
            1 if self.safe_default_applied else 0,
            self.created_at_ms,
        )


def _canonical(value: object, *, sort_keys: bool) -> str:
    return json.dumps(
        value,
        sort_keys=sort_keys,
        ensure_ascii=True,
        separators=(",", ":"),
        default=str,
    )


def inputs_sha256(state: object, questions: Mapping[str, BaseModel]) -> str:
    """SHA-256 of the canonical JSON of the call's state and questions (Req 21.18)."""

    payload = {
        "state": state,
        "questions": {name: q.model_dump(mode="json") for name, q in questions.items()},
    }
    return hashlib.sha256(_canonical(payload, sort_keys=True).encode("ascii")).hexdigest()


def build_decision_record(
    *,
    call_site: str,
    state: object,
    questions: Mapping[str, BaseModel],
    results: Mapping[str, BaseModel],
    model_version: str,
    latency_ms: float,
    safe_default_applied: bool,
    now_ms: Callable[[], int] | None = None,
) -> DecisionRecord:
    """Build one row. Pure apart from the id and time; raises on unserialisable input."""

    outputs = {name: result.model_dump(mode="json") for name, result in results.items()}
    stamp = int(time.time() * 1000) if now_ms is None else now_ms()
    return DecisionRecord(
        decision_id=uuid.uuid4().hex,
        call_site=call_site,
        inputs_sha256=inputs_sha256(state, questions),
        outputs_json=_canonical(outputs, sort_keys=False),
        model_version=model_version,
        latency_ms=float(latency_ms),
        safe_default_applied=safe_default_applied,
        created_at_ms=stamp,
    )


class JevDecisionLog:
    """Bounded fire-and-forget writer for the L4 ``jev_decisions`` table."""

    def __init__(
        self,
        sink: DecisionSink,
        *,
        max_queue: int = DEFAULT_QUEUE_SIZE,
        batch_size: int = DEFAULT_BATCH_SIZE,
    ) -> None:
        if max_queue < 1 or batch_size < 1:
            raise ValueError("max_queue and batch_size must be positive")
        self._sink = sink
        self._batch_size = batch_size
        self._queue: asyncio.Queue[DecisionRecord] = asyncio.Queue(maxsize=max_queue)
        self._task: asyncio.Task[None] | None = None
        self._closed = False
        self.written = 0
        self.dropped = 0  # queue full or closed
        self.failed = 0  # rows lost to a failed write

    @property
    def pending(self) -> int:
        return self._queue.qsize()

    def record(self, record: DecisionRecord) -> bool:
        """Queue ``record`` for writing. Returns False when it was dropped. Never raises."""

        if self._closed:
            self.dropped += 1
            return False
        try:
            self._ensure_writer()
            self._queue.put_nowait(record)
        except asyncio.QueueFull:
            self.dropped += 1
            if self.dropped == 1 or self.dropped % 1000 == 0:
                _log.warning("jev decision log queue is full; %d entries dropped", self.dropped)
            return False
        except RuntimeError:  # no running event loop
            self.dropped += 1
            _log.warning("jev decision log has no running event loop; entry dropped")
            return False
        return True

    def _ensure_writer(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(
                self._run(), name="jev-decision-log"
            )

    async def _run(self) -> None:
        while True:
            batch = [await self._queue.get()]
            while len(batch) < self._batch_size:
                try:
                    batch.append(self._queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            try:
                await self._sink.executemany(INSERT_DECISION_SQL, [r.as_row() for r in batch])
                self.written += len(batch)
            except asyncio.CancelledError:
                raise
            except Exception as error:  # noqa: BLE001 - a log failure never reaches a caller
                self.failed += len(batch)
                _log.warning(
                    "jev decision log write failed (%s); %d entries lost",
                    type(error).__name__,
                    len(batch),
                )
            finally:
                for _ in batch:
                    self._queue.task_done()

    async def flush(self, timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S) -> bool:
        """Wait until the queue is written. False if ``timeout_s`` passed first."""

        if self._task is None or self._task.done():
            return self._queue.empty()
        try:
            await asyncio.wait_for(self._queue.join(), timeout=timeout_s)
        except TimeoutError:
            return False
        return True

    async def close(self, timeout_s: float = DEFAULT_CLOSE_TIMEOUT_S) -> None:
        """Stop accepting entries, flush what is queued, stop the writer. Safe to repeat."""

        self._closed = True
        if not await self.flush(timeout_s):
            _log.warning("jev decision log closed with %d entries unwritten", self.pending)
        task = self._task
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            self._task = None
