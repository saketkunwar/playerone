"""Turn_Record wiring for the Agent_Gateway (components A3, A5; Req 7.1 to 7.8, 13.5).

``TurnRecorder`` opens a ``TurnRecord`` when an Agent_Turn starts, appends the turn's events,
raw upstream messages, permission decisions and Span_Tool spans while it runs (flushing lines to
L3 as it goes), and closes and stores it when the turn ends. The record is kept on the session
runtime as ``runtime.turn``; between turns it is ``None``, so anything that arrives then
(replay from ``session/load``, late events, span reports) is dropped.

``turn_index`` is derived from the stored ``turn_records`` rows, so it continues across suspend,
resume and gateway restarts. Non-final lines left by a turn that never closed are deleted and
the index is used again, which keeps the hash chain contiguous.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from capme.agent.models import AgentEventKind
from capme.agent.span_tool.sink import SpanReport, record_span_report
from capme.agent.turn_record import (
    MAX_EVENT_BYTES,
    ZERO_HASH,
    TurnRecord,
    _truncate_payload,
    flush_turn_record_lines,
    store_turn_record,
)
from capme.memory.l3 import L3Store
from capme.sources.store import LocalFileSourceStore

log = logging.getLogger(__name__)

UNKNOWN_DEVICE_CLASS = "UNKNOWN"
DEFAULT_INPUT_KIND = "text"
FLUSH_EVERY_LINES = 16
FLUSH_EVERY_SECONDS = 1.0
_USAGE_KEYS = ("credits", "input_tokens", "output_tokens", "context_percent")


def iso_from_ms(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, UTC).isoformat(timespec="milliseconds")


@dataclass
class TurnContext:
    """The open Turn_Record of one running turn, with the bookkeeping the gateway needs."""

    record: TurnRecord
    stop_reason: str | None = None  # from the TURN_END event
    usage: dict[str, Any] = field(default_factory=dict)  # last non-null value of each USAGE field
    last_seq: int = 0
    unflushed: int = 0
    last_flush: float = 0.0
    flush_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    started_ms: int = 0  # Req 22.1 metrics: prompt time and the first events after it
    first_event_ms: int | None = None
    first_text_ms: int | None = None
    permission_open: dict[str, int] = field(default_factory=dict)  # request id -> received_at
    permission_waits: dict[str, int] = field(default_factory=dict)  # request id -> wait in ms


@asynccontextmanager
async def emit_guard(runtime: Any) -> AsyncIterator[None]:
    """Serialize emit-and-append so lines land in ``seq`` order. Re-entrant per task."""
    task = asyncio.current_task()
    if runtime.emit_owner is not None and runtime.emit_owner is task:
        yield
        return
    async with runtime.emit_lock:
        runtime.emit_owner = task
        try:
            yield
        finally:
            runtime.emit_owner = None


def _is_replay(payload: dict[str, Any]) -> bool:
    """True for a RAW payload that holds a ``session/update`` marked ``_meta.kiro.replay``."""
    message = payload.get("message")
    params = message.get("params") if isinstance(message, dict) else None
    update = params.get("update") if isinstance(params, dict) else None
    meta = update.get("_meta") if isinstance(update, dict) else None
    kiro = meta.get("kiro") if isinstance(meta, dict) else None
    return isinstance(kiro, dict) and kiro.get("replay") is True


def _bounded_raw(message: dict[str, Any]) -> dict[str, Any]:
    """Keep a raw message under 1 MiB; a larger one becomes a truncated text form."""
    text = json.dumps(message, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    if len(text.encode("utf-8")) <= MAX_EVENT_BYTES:
        return message
    return _truncate_payload({"text": text})


class TurnRecorder:
    def __init__(
        self,
        l3: L3Store,
        sources_for: Callable[[Any], LocalFileSourceStore],
        *,
        clock_ms: Callable[[], int] | None = None,
        flush_every_lines: int = FLUSH_EVERY_LINES,
        flush_every_seconds: float = FLUSH_EVERY_SECONDS,
    ) -> None:
        self._l3 = l3
        self._sources_for = sources_for
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._flush_lines = flush_every_lines
        self._flush_seconds = flush_every_seconds

    # ----- open -----

    async def next_position(self, agent_session_id: str) -> tuple[int, str]:
        """``(turn_index, prev_record_sha256)`` for the next turn, from the stored records."""
        row = await self._l3.fetchone(
            "SELECT turn_index, record_sha256 FROM turn_records WHERE agent_session_id = ?"
            " ORDER BY turn_index DESC LIMIT 1",
            (agent_session_id,),
        )
        index, prev = (int(row[0]) + 1, str(row[1])) if row is not None else (1, ZERO_HASH)
        # Lines of a turn that never closed are not final; drop them and use the index again.
        await self._l3.execute(
            "DELETE FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ?"
            " AND final = 0",
            (agent_session_id, index),
        )
        return index, prev

    async def open_turn(
        self,
        runtime: Any,
        prompt: str,
        input_kind: str | None,
        device_class: str | None,
    ) -> TurnContext:
        """Open the Turn_Record of a starting turn (Req 7.1) and write its header to L3."""
        sid = runtime.record.agent_session_id
        index, prev = await self.next_position(sid)
        record = TurnRecord(
            sid,
            index,
            prompt,
            device_class or UNKNOWN_DEVICE_CLASS,
            iso_from_ms(self._clock_ms()),
            prev,
            input=input_kind or DEFAULT_INPUT_KIND,
        )
        turn = TurnContext(
            record=record, unflushed=1, last_flush=time.monotonic(), started_ms=self._clock_ms()
        )
        async with emit_guard(runtime):
            runtime.turn = turn
            await self._flush(turn)
        return turn

    # ----- appends -----

    async def record_event(
        self, runtime: Any, result: Any, kind: AgentEventKind, payload: dict[str, Any], received_at: int
    ) -> None:
        """Append one Agent_Event (Req 7.2). Call inside ``emit_guard``, after the sink assigned ``seq``."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            return
        if kind is AgentEventKind.RAW and _is_replay(payload):
            return  # replayed history is never part of a turn (Req 4.7)
        seq = getattr(result, "seq", None)
        if isinstance(seq, bool) or not isinstance(seq, int):
            seq = turn.last_seq + 1
        turn.last_seq = seq
        if kind is not AgentEventKind.RAW:
            if turn.first_event_ms is None:
                turn.first_event_ms = max(0, received_at - turn.started_ms)
            if kind is AgentEventKind.MESSAGE_CHUNK and turn.first_text_ms is None:
                turn.first_text_ms = max(0, received_at - turn.started_ms)
            if kind is AgentEventKind.PERMISSION_REQUEST and "request_id" in payload:
                turn.permission_open.setdefault(str(payload["request_id"]), received_at)
        turn.record.append_event(seq, kind.value, iso_from_ms(received_at), payload)
        turn.unflushed += 1
        if kind is AgentEventKind.TURN_END:
            reason = payload.get("stop_reason")
            if isinstance(reason, str):
                turn.stop_reason = reason
        elif kind is AgentEventKind.USAGE:
            for key in _USAGE_KEYS:
                if payload.get(key) is not None:
                    turn.usage[key] = payload[key]
        important = kind in (AgentEventKind.PERMISSION_REQUEST, AgentEventKind.TURN_END)
        await self._maybe_flush(turn, force=important)

    def record_raw(self, runtime: Any, message: dict[str, Any]) -> None:
        """Append one raw upstream message (Req 7.2). Dropped when no turn is open."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            return
        turn.record.append_raw(iso_from_ms(self._clock_ms()), _bounded_raw(message))
        turn.unflushed += 1

    async def record_decision(
        self,
        runtime: Any,
        request_id: Any,
        proposal_id: str | None,
        surface: str,
        option_kind: str,
    ) -> None:
        """Append one permission decision and flush it at once (Req 7.2)."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            return
        turn.record.append_decision(
            str(request_id), proposal_id, surface, option_kind, iso_from_ms(self._clock_ms())
        )
        opened = turn.permission_open.pop(str(request_id), None)
        if opened is not None:
            turn.permission_waits[str(request_id)] = max(0, self._clock_ms() - opened)
        turn.unflushed += 1
        await self._maybe_flush(turn, force=True)

    async def record_autonomy(
        self, runtime: Any, request_id: Any, info: dict[str, str]
    ) -> None:
        """Append one Autonomy_Policy decision and flush it at once (Req 25.7)."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            return
        turn.record.append_autonomy(
            str(request_id),
            str(info.get("autonomy", "")),
            str(info.get("profile_sha256", "")),
            str(info.get("decision", "")),
            str(info.get("rule", "")),
            iso_from_ms(self._clock_ms()),
        )
        turn.unflushed += 1
        await self._maybe_flush(turn, force=True)

    def record_classifications(self, runtime: Any, items: list[tuple[str, str]]) -> None:
        """Append the end-of-turn classification of each completed tool call (Req 25.8)."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            return
        for tool_call_id, label in items:
            turn.record.append_classification(
                tool_call_id, label, iso_from_ms(self._clock_ms())
            )
            turn.unflushed += 1

    def record_span(self, runtime: Any, report: SpanReport) -> bool:
        """Record a span the Span_Tool returned (Req 13.5). False when no turn is open."""
        turn: TurnContext | None = runtime.turn
        if turn is None or turn.record.closed:
            log.info(
                "dropped a span report for %s: no open turn (%s)",
                runtime.record.agent_session_id,
                report.source_title,
            )
            return False
        record_span_report(turn.record, report)
        turn.unflushed += 1
        return True

    # ----- flush and close -----

    async def _maybe_flush(self, turn: TurnContext, *, force: bool = False) -> None:
        due = (
            turn.unflushed >= self._flush_lines
            or time.monotonic() - turn.last_flush >= self._flush_seconds
        )
        if force or due:
            await self._flush(turn)

    async def _flush(self, turn: TurnContext) -> None:
        """Write pending lines to L3. A storage error is logged; the turn goes on."""
        async with turn.flush_lock:
            try:
                await flush_turn_record_lines(turn.record, self._l3)
            except Exception:
                log.exception("could not flush turn record lines for %s", turn.record.title)
                return
            turn.unflushed = 0
            turn.last_flush = time.monotonic()

    async def finish(self, runtime: Any, default_stop: str) -> None:
        """Close and store the open record: footer, hash, L3 row, SourceStore, L4 (Req 7.3, 7.5, 7.8).

        The stop reason is the one in the turn's TURN_END event, else ``default_stop``.
        """
        if runtime.turn is None:
            return
        async with emit_guard(runtime):
            turn: TurnContext | None = runtime.turn
            if turn is None:
                return
            runtime.turn = None  # nothing else is appended from here on
            record = turn.record
            if record.closed:
                return
            record.close(
                turn.stop_reason or default_stop,
                iso_from_ms(self._clock_ms()),
                turn.usage,
            )
            try:
                async with turn.flush_lock:
                    await store_turn_record(
                        record, self._l3, self._sources_for(runtime.project), clock_ms=self._clock_ms()
                    )
                await self._store_metrics(runtime, turn)
            except Exception:
                # The non-final lines stay in L3; the next turn reuses this index (next_position).
                log.exception("could not store turn record %s", record.title)

    async def _store_metrics(self, runtime: Any, turn: TurnContext) -> None:
        """Req 22.1: one ``turn_metrics`` row and one ``permission_waits`` row per answered request.

        A failure here is logged and never fails the turn.
        """
        try:
            sid = runtime.record.agent_session_id
            index = turn.record.turn_index
            backend = getattr(runtime.record.backend, "value", runtime.record.backend)
            usage = turn.usage
            await self._l3.execute(
                "INSERT OR REPLACE INTO turn_metrics (agent_session_id, turn_index, backend, first_event_ms,"
                " first_text_ms, duration_ms, presenter_ms, credits, input_tokens, output_tokens)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)",
                (
                    str(sid), index, str(backend), turn.first_event_ms, turn.first_text_ms,
                    max(0, self._clock_ms() - turn.started_ms),
                    usage.get("credits"), usage.get("input_tokens"), usage.get("output_tokens"),
                ),
            )
            for request_id, wait in turn.permission_waits.items():
                await self._l3.execute(
                    "INSERT OR REPLACE INTO permission_waits (request_key, wait_ms) VALUES (?, ?)",
                    (f"{sid}:{index}:{request_id}", wait),
                )
        except Exception:
            log.exception("could not store the metrics of turn %s", turn.record.title)
