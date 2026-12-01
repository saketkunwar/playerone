"""Agent_Gateway (component A3; Req 4, 16.2, 18.4 to 18.6, 19.6).

Owns session records, the status machine, the FIFO prompt queue, the turn loop, idle
suspension, resume, close and delete. One turn and one child per session; at most
``max_agent_processes`` children overall (refused, never queued).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from capme.agent.backend import AgentBackend
from capme.agent.models import (
    AgentEvent,
    AgentEventKind,
    Cancelled,
    PermissionOutcome,
    SessionStatus,
)
from capme.agent.sessions import (
    MAX_QUEUED_PROMPTS,
    TITLE_MAX_CHARS,
    GatewayNotice,
    QueuedPrompt,
    SessionRecord,
    SessionRuntime,
    SessionStore,
    Subscriber,
    clamp_idle_minutes,
)
from capme.agent.span_tool.sink import SpanReport, SpanSink, span_tool_server_entry
from capme.agent.tool_table import validate_trusted_tools
from capme.agent.turns import TurnRecorder, emit_guard
from capme.memory.l3 import L3Store
from capme.sources.store import LocalFileSourceStore

log = logging.getLogger(__name__)

DEFAULT_MAX_PROCESSES = 2
DEFAULT_MEMORY_FLOOR = 2 * 1024**3
SHUTDOWN_GRACE_S = 10.0  # Req 19.4

#: ``(agent_session_id, pending request ids)``: settles the permission requests of a dead child.
CrashHandler = Callable[[str, list[Any]], Awaitable[None]]

_TERMINAL = (SessionStatus.CLOSED, SessionStatus.FAILED)

#: Longest Unix socket path the kernel accepts is 107 bytes; a sink name is 16 hex + ".sock".
_SINK_NAME_LEN = 21
_MAX_SOCKET_PATH = 104


def _now_ms() -> int:
    return int(time.time() * 1000)


def available_memory_bytes() -> int:
    """MemAvailable from /proc/meminfo; a large value where it cannot be read."""
    try:
        with open("/proc/meminfo", encoding="ascii") as handle:
            for line in handle:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 1 << 62


class _FanoutSink:
    """Default sink: assigns ``seq`` and delivers to the session's subscribers."""

    def __init__(
        self,
        runtime: SessionRuntime,
        persist: Callable[[AgentEvent], Awaitable[None]] | None = None,
    ) -> None:
        self._runtime = runtime
        self._persist = persist

    async def emit(
        self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int
    ) -> AgentEvent:
        rt = self._runtime
        rt.seq += 1
        event = AgentEvent(
            agent_session_id=uuid.UUID(rt.record.agent_session_id),
            turn_index=turn_index,
            seq=rt.seq,
            received_at=received_at,
            kind=kind,
            payload=payload,
        )
        if self._persist is not None:  # stored before delivery, so a replay never misses a live event
            try:
                await self._persist(event)
            except Exception:
                log.exception("could not store agent event %s of %s", event.seq, event.agent_session_id)
        for subscriber in list(rt.subscribers):
            with contextlib.suppress(Exception):
                await subscriber(event)
        return event


class _PermissionTrackingSink:
    """Wraps a sink: records PERMISSION_REQUEST ids (Req 4.6, 9.9) and feeds the open Turn_Record.

    Delivery and the Turn_Record append happen under one lock, so lines land in ``seq`` order
    (Req 7.2). ``raw_message`` is the raw-message tap the Kiro backend looks for.
    """

    def __init__(
        self,
        runtime: SessionRuntime,
        inner: Any,
        recorder: TurnRecorder | None = None,
        orchestrator: Any = None,
        on_permission: Callable[[SessionRuntime, dict[str, Any]], None] | None = None,
    ) -> None:
        self._runtime = runtime
        self._inner = inner
        self._recorder = recorder
        self._orch = orchestrator
        self._on_permission = on_permission

    async def emit(
        self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int
    ) -> Any:
        if kind is AgentEventKind.PERMISSION_REQUEST and "request_id" in payload:
            self._runtime.pending_permissions.add(payload["request_id"])
        if kind is AgentEventKind.TURN_END and payload.get("stop_reason") == "BACKEND_CRASHED":
            self._runtime.crashed = True
        if self._recorder is None:
            result = await self._inner.emit(turn_index, kind, payload, received_at)
        else:
            async with emit_guard(self._runtime):
                result = await self._inner.emit(turn_index, kind, payload, received_at)
                try:
                    await self._recorder.record_event(self._runtime, result, kind, payload, received_at)
                except Exception:
                    log.exception("could not record an event in the turn record")
        self._after_emit(kind, payload)
        return result

    def _after_emit(self, kind: AgentEventKind, payload: dict[str, Any]) -> None:
        """Feed the orchestrator; a PERMISSION_REQUEST is handled on its own task (Req 9)."""
        if self._orch is None:
            return
        try:
            self._orch.observe(self._runtime, kind, payload)
            if (
                kind is AgentEventKind.PERMISSION_REQUEST
                and "request_id" in payload
                and self._on_permission is not None
            ):
                self._on_permission(self._runtime, payload)
        except Exception:
            log.exception("orchestrator could not process an event")

    def raw_message(self, message: dict[str, Any]) -> None:
        if self._recorder is not None:
            try:
                self._recorder.record_raw(self._runtime, message)
            except Exception:
                log.exception("could not record a raw message in the turn record")


class AgentGateway:
    def __init__(
        self,
        backend: AgentBackend,
        store: SessionStore | None = None,
        max_agent_processes: int = DEFAULT_MAX_PROCESSES,
        memory_floor: int = DEFAULT_MEMORY_FLOOR,
        available_bytes_fn: Callable[[], int] = available_memory_bytes,
        kiro_delete: Callable[[str], Awaitable[None]] | None = None,
        *,
        turn_db: L3Store | None = None,
        turn_sources: Callable[[Any], LocalFileSourceStore] | None = None,
        span_socket_dir: Path | None = None,
        data_dir: Path | None = None,
        crash_handler: CrashHandler | None = None,
        orchestrator: Any = None,
    ) -> None:
        """Without ``turn_db`` and ``turn_sources`` no Turn_Record is kept; without ``span_socket_dir``
        no Span_Tool sink runs. ``turn_sources(project)`` returns the Project's SourceStore.
        ``span_socket_dir`` should be short: a socket path is limited to about 104 bytes.
        """
        if (turn_db is None) != (turn_sources is None):
            raise ValueError("turn_db and turn_sources are given together or not at all")
        if span_socket_dir is not None and len(str(span_socket_dir)) + 1 + _SINK_NAME_LEN > _MAX_SOCKET_PATH:
            raise ValueError("span_socket_dir is too long for a Unix socket path")
        self._recorder = TurnRecorder(turn_db, turn_sources) if turn_db is not None and turn_sources is not None else None
        self._span_dir = Path(span_socket_dir) if span_socket_dir is not None else None
        self._data_dir = Path(data_dir) if data_dir is not None else None
        self._backend = backend
        self._store = store
        self._max = max(1, min(5, max_agent_processes))
        self._floor = memory_floor
        self._available = available_bytes_fn
        self._kiro_delete = kiro_delete
        self._crash_handler = crash_handler
        self._orch = orchestrator
        if orchestrator is not None:
            orchestrator.gateway = self
        #: Stores each event before it is delivered (``agent_events``); set by the stack.
        self.event_persist: Callable[[AgentEvent], Awaitable[None]] | None = None
        self._perm_tasks: dict[str, set[asyncio.Task[None]]] = {}
        self._live = 0
        self._runtimes: dict[str, SessionRuntime] = {}

    # ----- helpers -----

    def _runtime(self, session_id: str) -> SessionRuntime:
        runtime = self._runtimes.get(str(session_id))
        if runtime is None:
            raise GatewayNotice("SESSION_NOT_FOUND", str(session_id))
        return runtime

    @staticmethod
    def _check_trusted_tools(project: Any) -> None:
        """Refuse a session whose Project trusts a tool outside the read-only table (Req 3.4)."""
        try:
            validate_trusted_tools(list(getattr(project, "trusted_tools", None) or ()))
        except ValueError as exc:
            raise GatewayNotice("TRUSTED_TOOL_REJECTED", str(exc)) from exc

    def _id_kwargs(self, agent_id: str) -> dict[str, Any]:
        """Name the session to the backend when a Span_Tool sink path depends on the name."""
        return {"agent_session_id": uuid.UUID(agent_id)} if self._span_dir is not None else {}

    async def _persist_event(self, event: AgentEvent) -> None:
        if self.event_persist is not None:
            await self.event_persist(event)

    def _wrap_sink(self, runtime: SessionRuntime, inner: Any) -> _PermissionTrackingSink:
        return _PermissionTrackingSink(
            runtime, inner, self._recorder, self._orch, self._spawn_permission
        )

    # ----- permission requests (Req 9, 25.6) -----

    def _spawn_permission(self, runtime: SessionRuntime, payload: dict[str, Any]) -> None:
        """Handle one PERMISSION_REQUEST on its own task: the ACP reader must not wait for it."""
        sid = runtime.record.agent_session_id
        task = asyncio.get_running_loop().create_task(
            self._orch.handle_permission_request(runtime, payload)
        )
        tasks = self._perm_tasks.setdefault(sid, set())
        tasks.add(task)
        task.add_done_callback(tasks.discard)

    async def _stop_permission_tasks(self, runtime: SessionRuntime) -> None:
        tasks = [
            t
            for t in self._perm_tasks.pop(runtime.record.agent_session_id, ())
            if t is not asyncio.current_task()
        ]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def set_crash_handler(self, handler: CrashHandler | None) -> None:
        """Set the handler that settles a dead child's permission requests (Req 19.1)."""
        self._crash_handler = handler

    async def record_autonomy(self, session_id: str, request_id: Any, info: dict[str, str]) -> None:
        """Append an Autonomy_Policy decision to the open Turn_Record (Req 25.7). No-op between turns."""
        runtime = self._runtime(session_id)
        if self._recorder is not None:
            await self._recorder.record_autonomy(runtime, request_id, info)

    # ----- Span_Tool sink (Req 13.1, 13.5) -----

    def span_sink_path(self, agent_session_id: str) -> Path:
        """Socket path of one session's Span_Tool sink."""
        if self._span_dir is None:
            raise ValueError("no span_socket_dir is configured")
        return self._span_dir / (str(agent_session_id).replace("-", "")[:16] + ".sock")

    def span_tool_entry(self, project: Any, agent_session_id: Any) -> dict[str, Any]:
        """``mcpServers`` entry for a session; give it to ``KiroAcpBackend(session_span_tool_server=...)``."""
        if self._data_dir is None:
            raise ValueError("no data_dir is configured")
        project_id = str(getattr(project, "project_id", None) or getattr(project, "id", ""))
        return span_tool_server_entry(
            project_id, self._data_dir, self.span_sink_path(str(agent_session_id))
        )

    async def _start_span_sink(self, runtime: SessionRuntime) -> None:
        if self._span_dir is None or runtime.span_sink is not None:
            return
        sink = SpanSink(
            self.span_sink_path(runtime.record.agent_session_id),
            lambda report: self._on_span(runtime, report),
        )
        try:
            await sink.start()
        except OSError:
            log.exception("could not start the span sink for %s", runtime.record.agent_session_id)
            return
        runtime.span_sink = sink

    async def _stop_span_sink(self, runtime: SessionRuntime) -> None:
        sink, runtime.span_sink = runtime.span_sink, None
        if sink is not None:
            with contextlib.suppress(Exception):
                await sink.close()

    def _on_span(self, runtime: SessionRuntime, report: SpanReport) -> None:
        """A span the Span_Tool returned goes into the open Turn_Record (Req 13.5)."""
        if self._recorder is None:
            return
        self._recorder.record_span(runtime, report)

    # ----- Turn_Record (Req 7) -----

    async def _open_turn(self, runtime: SessionRuntime, text: str) -> None:
        if self._recorder is None:
            return
        try:
            await self._recorder.open_turn(
                runtime,
                str(text),
                getattr(text, "input_kind", None),
                getattr(text, "device_class", None),
            )
        except Exception:
            log.exception("could not open a turn record for %s", runtime.record.agent_session_id)
            runtime.turn = None

    async def _finish_turn(self, runtime: SessionRuntime, default_stop: str) -> None:
        if self._recorder is None or runtime.turn is None:
            return
        index = runtime.turn.record.turn_index
        try:
            await self._recorder.finish(runtime, default_stop)
            if self._orch is not None and hasattr(self._orch, "turn_stored"):
                await self._orch.turn_stored(runtime, index)
        except Exception:
            log.exception("could not close the turn record for %s", runtime.record.agent_session_id)
            runtime.turn = None

    async def record_decision(
        self,
        session_id: str,
        request_id: Any,
        option_kind: str,
        proposal_id: str | None = None,
        surface: str = "gateway",
    ) -> None:
        """Append a permission decision to the open Turn_Record (Req 7.2).

        The Permission_Bridge calls this before it answers the agent. No-op between turns.
        """
        runtime = self._runtime(session_id)
        if self._recorder is not None:
            await self._recorder.record_decision(runtime, request_id, proposal_id, surface, option_kind)

    def _reserve_slot(self) -> None:
        if self._live >= self._max:
            raise GatewayNotice("AGENT_LIMIT_REACHED", f"at most {self._max} agent processes")
        available = self._available()
        if available < self._floor:
            raise GatewayNotice("LOW_MEMORY", f"available memory {available} bytes")
        self._live += 1

    def _release_slot(self, runtime: SessionRuntime) -> None:
        if runtime.has_slot:
            runtime.has_slot = False
            self._live -= 1

    async def _persist(self, runtime: SessionRuntime) -> None:
        if self._store is not None:
            await self._store.save_session(runtime.record)

    async def _set_status(self, runtime: SessionRuntime, status: SessionStatus) -> None:
        if runtime.record.status in _TERMINAL and status is not runtime.record.status:
            return
        changed = runtime.record.status is not status
        runtime.record.status = status
        runtime.record.last_activity_at = _now_ms()
        self._cancel_idle(runtime)
        if status is SessionStatus.IDLE:
            self._arm_idle(runtime)
        await self._persist(runtime)
        if changed:
            with contextlib.suppress(Exception):
                await runtime.sink.emit(
                    0, AgentEventKind.STATUS, {"status": status.value}, _now_ms()
                )

    def _cancel_idle(self, runtime: SessionRuntime) -> None:
        if runtime.idle_handle is not None:
            runtime.idle_handle.cancel()
            runtime.idle_handle = None

    def _arm_idle(self, runtime: SessionRuntime) -> None:
        minutes = clamp_idle_minutes(getattr(runtime.project, "idle_timeout_minutes", None))
        loop = asyncio.get_running_loop()
        sid = runtime.record.agent_session_id

        def fire() -> None:
            runtime.idle_handle = None
            loop.create_task(self.suspend(sid, "idle-timeout"))

        runtime.idle_handle = loop.call_later(minutes * 60, fire)

    async def _stop_child(self, runtime: SessionRuntime) -> None:
        started, runtime.started = runtime.started, None
        gone, runtime.pending_permissions = runtime.pending_permissions, set()
        # The child is gone; nothing can be answered. The bridge sets the ledger entries
        # SUPERSEDED and executes nothing (Req 9.9).
        await self._stop_permission_tasks(runtime)
        if self._orch is not None:
            for request_id in sorted(gone, key=str):
                with contextlib.suppress(Exception):
                    await self._orch.cancel_request(runtime, request_id, process_alive=False)
            with contextlib.suppress(Exception):
                await self._orch.forget_session(runtime)
        try:
            if started is not None:
                with contextlib.suppress(Exception):
                    await self._backend.close_session(started)
        finally:
            self._release_slot(runtime)
            await self._stop_span_sink(runtime)

    async def _cancel_drain(self, runtime: SessionRuntime) -> None:
        task, runtime.drain = runtime.drain, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ----- start / resume -----

    def knows(self, session_id: str) -> bool:
        return str(session_id) in self._runtimes

    async def adopt_stored(self, record: SessionRecord, project: Any, last_seq: int = 0) -> SessionRecord:
        """Make a session stored by an earlier backend process usable: prompt it, resume it, subscribe to it.

        The runtime has no child process and holds no slot; ``resume_session`` starts the child with
        ``session/load`` (Req 4.7). A live status is stored as SUSPENDED, because no child is running.
        New events continue after ``last_seq`` so that they never reuse a stored ``seq``. A closed or
        failed session is adopted as it is, so that it can still be opened and read.
        """
        sid = record.agent_session_id
        existing = self._runtimes.get(sid)
        if existing is not None:
            return existing.record
        if record.status not in (SessionStatus.CLOSED, SessionStatus.FAILED, SessionStatus.SUSPENDED, SessionStatus.INTERRUPTED):
            record = record.model_copy(update={"status": SessionStatus.SUSPENDED})
        runtime = SessionRuntime(record=record, project=project, sink=None, has_slot=False)
        runtime.seq = max(0, int(last_seq))
        runtime.sink = self._wrap_sink(runtime, _FanoutSink(runtime, self._persist_event))
        self._runtimes[sid] = runtime
        return record

    async def start_session(
        self,
        project: Any,
        sink: Any = None,
        mode: str | None = None,
    ) -> SessionRecord:
        self._check_trusted_tools(project)
        self._reserve_slot()
        agent_id = str(uuid.uuid4())
        now = _now_ms()
        placeholder = SessionRecord(
            agent_session_id=agent_id,
            backend_session_id="",
            project_id=str(getattr(project, "project_id", None) or getattr(project, "id", "")),
            backend=type(self._backend).__name__,
            mode=mode,
            created_at=now,
            last_activity_at=now,
        )
        runtime = SessionRuntime(record=placeholder, project=project, sink=None, has_slot=True)
        runtime.sink = self._wrap_sink(runtime, sink if sink is not None else _FanoutSink(runtime, self._persist_event))
        await self._start_span_sink(runtime)
        try:
            started = await self._backend.start_session(project, runtime.sink, **self._id_kwargs(agent_id))
        except BaseException:
            self._release_slot(runtime)
            await self._stop_span_sink(runtime)
            raise
        runtime.started = started
        placeholder.backend_session_id = started.backend_session_id
        placeholder.backend = getattr(started, "backend", None) or placeholder.backend
        self._runtimes[agent_id] = runtime
        await self._persist(runtime)  # stored before the first prompt (Req 4.1)
        await self._set_status(runtime, SessionStatus.IDLE)
        return placeholder

    async def resume_session(
        self, session_id: str, project: Any = None, sink: Any = None
    ) -> SessionRecord:
        runtime = self._runtime(session_id)
        async with runtime.lock:
            if runtime.record.status is SessionStatus.CLOSED:
                raise GatewayNotice("SESSION_CLOSED", runtime.record.agent_session_id)
            if runtime.started is not None or runtime.has_slot:
                return runtime.record
            caps = await self._backend.capabilities()
            if not caps.resume:
                raise GatewayNotice("RESUME_UNSUPPORTED", runtime.record.backend)
            self._reserve_slot()
            runtime.has_slot = True
            if project is not None:
                runtime.project = project
            if sink is not None:
                runtime.sink = self._wrap_sink(runtime, sink)
            await self._start_span_sink(runtime)
            try:
                runtime.started = await self._backend.load_session(
                    runtime.project,
                    runtime.record.backend_session_id,
                    runtime.sink,
                    **self._id_kwargs(runtime.record.agent_session_id),
                )
            except BaseException:
                self._release_slot(runtime)
                await self._stop_span_sink(runtime)
                raise
            await self._set_status(runtime, SessionStatus.IDLE)
            if runtime.queue:
                self._start_drain(runtime, runtime.queue.popleft())
            return runtime.record

    # ----- prompts and turns -----

    async def submit_prompt(
        self,
        session_id: str,
        prompt: str,
        client_id: str | None = None,
        input_kind: str | None = None,
        device_class: str | None = None,
        origin: Any = None,
    ) -> SessionRecord:
        runtime = self._runtime(session_id)
        if runtime.record.status in _TERMINAL:
            raise GatewayNotice("SESSION_CLOSED", runtime.record.agent_session_id)
        # The origin travels with the prompt; it becomes the session's origin only when the turn starts.
        prompt = QueuedPrompt(prompt, input_kind, device_class, origin)
        if self._orch is not None:
            await self._orch.check_prompt(runtime)  # Budget_Guard and ungated hold (Req 18.3, 10.4)
        if runtime.running or runtime.started is None:
            if len(runtime.queue) >= MAX_QUEUED_PROMPTS:
                raise GatewayNotice("PROMPT_QUEUE_FULL", f"{MAX_QUEUED_PROMPTS} prompts queued")
            runtime.queue.append(prompt)
            self._title_from_prompt(runtime, prompt)
            if runtime.started is None and not runtime.running:
                await self.resume_session(runtime.record.agent_session_id)
            return runtime.record
        self._title_from_prompt(runtime, prompt)
        self._start_drain(runtime, prompt)
        return runtime.record

    @staticmethod
    def _title_from_prompt(runtime: SessionRuntime, prompt: str) -> None:
        if not runtime.record.title:
            runtime.record.title = prompt[:TITLE_MAX_CHARS]

    def set_backend_title(self, session_id: str, title: str) -> None:
        """A backend-reported title wins over the prompt-derived one (Req 4.2)."""
        if title:
            self._runtime(session_id).record.title = title

    def _start_drain(self, runtime: SessionRuntime, first: str) -> None:
        # Marks the turn as running synchronously so a second prompt queues behind it.
        runtime.cancelled = False
        runtime.drain = asyncio.get_running_loop().create_task(self._drain(runtime, first))

    async def _drain(self, runtime: SessionRuntime, text: str | None) -> None:
        self._cancel_idle(runtime)
        try:
            while True:
                while text is not None:
                    started = runtime.started
                    if started is None:
                        break
                    if not await self._prepare_turn(runtime):
                        break
                    runtime.origin = getattr(text, "origin", None)  # this turn's requests route from it
                    try:
                        runtime.crashed = False
                        await self._begin_guard(runtime)
                        await self._open_turn(runtime, text)
                        await self._set_status(runtime, SessionStatus.RUNNING)
                        await self._backend.prompt(started, text)
                    except asyncio.CancelledError:
                        await self._abandon_guard(runtime)
                        await self._finish_turn(runtime, runtime.abort_reason or "CANCELLED")
                        raise
                    except Exception:
                        await self._set_status(runtime, SessionStatus.FAILED)
                        await self._end_guard(runtime, "BACKEND_ERROR")
                        await self._finish_turn(runtime, "BACKEND_ERROR")
                        return
                    if runtime.crashed:
                        await self._end_guard(runtime, "BACKEND_CRASHED")
                        await self._finish_turn(runtime, "BACKEND_CRASHED")
                        await self._fail_after_crash(runtime)
                        return
                    await self._end_guard(runtime, "END_TURN")
                    await self._finish_turn(runtime, "END_TURN")
                    text = runtime.queue.popleft() if runtime.queue else None
                if runtime.started is not None:
                    await self._set_status(runtime, SessionStatus.IDLE)
                # A prompt queued while the IDLE status was being sent would be stranded: run it now.
                if runtime.started is None or not runtime.queue or runtime.record.status in _TERMINAL:
                    break
                text = runtime.queue.popleft()
        finally:
            if runtime.turn is not None:  # no open record is left behind
                await self._finish_turn(runtime, runtime.abort_reason or "BACKEND_ERROR")
            if runtime.drain is asyncio.current_task():
                runtime.drain = None
                runtime.origin = None

    def origin_of(self, session_id: str) -> Any:
        """Origin of the prompt whose turn is running in the session, or None."""
        runtime = self._runtimes.get(session_id)
        return None if runtime is None else runtime.origin

    async def _prepare_turn(self, runtime: SessionRuntime) -> bool:
        """Before a turn: current Project, then Budget_Guard and ungated hold (design A3).

        False when the prompt is refused: a notice goes out, the queue is dropped and nothing is
        sent to the backend.
        """
        if self._orch is None:
            return True
        try:
            await self._orch.refresh_project(runtime)
            await self._orch.check_prompt(runtime)
        except GatewayNotice as notice:
            runtime.queue.clear()
            await self._orch.notice(runtime, notice.code, notice.message or notice.code)
            return False
        return True

    async def _begin_guard(self, runtime: SessionRuntime) -> None:
        if self._orch is None:
            return
        try:
            await self._orch.begin_turn(runtime)
        except Exception:
            log.exception("could not start the turn guard for %s", runtime.record.agent_session_id)
            runtime.guard = None

    async def _end_guard(self, runtime: SessionRuntime, default_stop: str) -> None:
        """Work_Diff, ungated detection, usage and the end-of-run notice, before the record closes."""
        if self._orch is None:
            return
        try:
            await self._orch.end_turn(runtime, default_stop)
        except Exception:
            log.exception("turn end processing failed for %s", runtime.record.agent_session_id)

    async def _abandon_guard(self, runtime: SessionRuntime) -> None:
        """The drain was cancelled: stop the turn watcher; detection does not run."""
        guard, runtime.guard = runtime.guard, None
        watcher = getattr(guard, "watcher", None)
        if watcher is not None and watcher is not asyncio.current_task():
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watcher

    async def _fail_after_crash(self, runtime: SessionRuntime) -> None:
        """The child died inside a turn (Req 19.1, 19.2).

        The session becomes FAILED, its pending permission requests are settled for a dead
        process, and queued prompts are dropped: nothing is resent automatically.
        """
        pending = sorted(runtime.pending_permissions, key=str)
        runtime.queue.clear()
        if self._crash_handler is not None:
            try:
                await self._crash_handler(runtime.record.agent_session_id, pending)
            except Exception:
                log.exception("crash handler failed for %s", runtime.record.agent_session_id)
        await self._stop_child(runtime)
        await self._set_status(runtime, SessionStatus.FAILED)

    async def shutdown(self, grace_s: float = SHUTDOWN_GRACE_S, kill_groups: Callable[[], Awaitable[None]] | None = None) -> None:
        """Graceful stop (Req 19.4).

        Cancel running turns, answer pending permission requests as cancelled, give the children
        ``grace_s`` seconds to exit, then call ``kill_groups`` (kills the recorded process groups).
        """
        live = [rt for rt in self._runtimes.values() if rt.started is not None or rt.running]
        for rt in live:
            with contextlib.suppress(Exception):
                await self.cancel(rt.record.agent_session_id, clear=True)
            rt.abort_reason = "CANCELLED"
            await self._cancel_drain(rt)
            rt.abort_reason = None

        async def stop(rt: SessionRuntime) -> None:
            await self._stop_child(rt)
            if rt.record.status not in _TERMINAL:
                await self._set_status(rt, SessionStatus.SUSPENDED)

        tasks = [asyncio.ensure_future(stop(rt)) for rt in live]
        if not tasks:
            return
        _, still = await asyncio.wait(tasks, timeout=grace_s)
        if still:
            if kill_groups is not None:
                with contextlib.suppress(Exception):
                    await kill_groups()
            for task in still:
                task.cancel()
            await asyncio.gather(*still, return_exceptions=True)

    async def cancel(self, session_id: str, clear: bool = False, reason: str | None = None) -> None:
        runtime = self._runtime(session_id)
        if clear:
            runtime.queue.clear()
        started = runtime.started
        if started is not None and runtime.running:
            await self._backend.cancel(started)
        await self._cancel_pending_permissions(runtime)

    async def _cancel_pending_permissions(self, runtime: SessionRuntime) -> None:
        """Answer every pending permission request of the session as cancelled (Req 4.6)."""
        started = runtime.started
        pending = set(runtime.pending_permissions)
        if started is None:
            runtime.pending_permissions = set()
            return
        for request_id in sorted(pending, key=str):
            if self._orch is not None:
                # The bridge answers `cancelled` and sets the ledger entry SUPERSEDED (Req 9.9).
                with contextlib.suppress(Exception):
                    if await self._orch.cancel_request(runtime, request_id):
                        runtime.pending_permissions.discard(request_id)
                        continue
            runtime.pending_permissions.discard(request_id)
            with contextlib.suppress(Exception):
                await self.record_decision(
                    runtime.record.agent_session_id, request_id, "cancelled"
                )
            with contextlib.suppress(Exception):
                await self._backend.answer_permission(started, request_id, Cancelled())

    async def answer_permission(
        self,
        session_id: str,
        request_id: Any,
        outcome: PermissionOutcome,
        *,
        proposal_id: str | None = None,
        surface: str = "gateway",
    ) -> None:
        runtime = self._runtime(session_id)
        if runtime.started is None:
            raise GatewayNotice("SESSION_NOT_RUNNING", runtime.record.agent_session_id)
        if request_id in runtime.pending_permissions:
            # The decision is recorded and flushed before the answer is sent (design A6).
            option_kind = getattr(outcome, "option_kind", None) or "cancelled"
            await self.record_decision(
                session_id, request_id, option_kind, proposal_id=proposal_id, surface=surface
            )
        await self._backend.answer_permission(runtime.started, request_id, outcome)
        runtime.pending_permissions.discard(request_id)
        if self._orch is not None:
            self._orch.on_answered(runtime, request_id, outcome, surface)

    async def set_mode(self, session_id: str, mode: str) -> SessionRecord:
        """Switch the backend's mode (Req 2.8: refused unless the backend advertises modes)."""
        runtime = self._runtime(session_id)
        caps = await self._backend.capabilities()
        if not getattr(caps, "modes", False):
            raise GatewayNotice("MODES_UNSUPPORTED", runtime.record.backend)
        available = list(getattr(caps, "available_modes", None) or ())
        if available and mode not in available:
            raise GatewayNotice("MODE_UNKNOWN", mode)
        if runtime.started is None:
            raise GatewayNotice("SESSION_NOT_RUNNING", runtime.record.agent_session_id)
        await self._backend.set_mode(runtime.started, mode)
        runtime.record.mode = mode
        await self._persist(runtime)
        return runtime.record

    # ----- lifecycle -----

    async def suspend(self, session_id: str, reason: str | None = None) -> bool:
        """Stop an IDLE session's child and mark it SUSPENDED (Req 4.8)."""
        runtime = self._runtime(session_id)
        async with runtime.lock:
            if (
                runtime.record.status is not SessionStatus.IDLE
                or runtime.running
                or runtime.queue
                or runtime.started is None
            ):
                return False
            await self._stop_child(runtime)
            await self._set_status(runtime, SessionStatus.SUSPENDED)
            return True

    async def close_session(
        self, session_id: str, clear: bool = True, reason: str | None = None
    ) -> SessionRecord:
        runtime = self._runtime(session_id)
        runtime.queue.clear()
        await self.cancel(session_id, clear=True)
        runtime.abort_reason = "CANCELLED"
        await self._cancel_drain(runtime)
        runtime.abort_reason = None
        await self._stop_child(runtime)
        runtime.origin = None
        await self._set_status(runtime, SessionStatus.CLOSED)
        return runtime.record

    async def child_exit(self, session_id: str, returncode: int | None = None) -> None:
        """The child died on its own: free its slot; the session can be resumed."""
        runtime = self._runtime(session_id)
        if runtime.record.status in _TERMINAL or runtime.started is None:
            return
        runtime.abort_reason = "BACKEND_CRASHED"
        await self._cancel_drain(runtime)
        runtime.abort_reason = None
        await self._stop_child(runtime)
        await self._set_status(runtime, SessionStatus.INTERRUPTED)

    async def delete_session(self, session_id: str, delete_in_kiro: bool = False) -> None:
        runtime = self._runtime(session_id)
        if runtime.record.status is not SessionStatus.CLOSED:
            await self.close_session(session_id)
        del self._runtimes[runtime.record.agent_session_id]
        if self._store is not None:
            await self._store.delete_session(runtime.record.agent_session_id)
        if delete_in_kiro and self._kiro_delete is not None:
            await self._kiro_delete(runtime.record.backend_session_id)

    # ----- queries and subscribers -----

    def get(self, session_id: str) -> SessionRecord:
        return self._runtime(session_id).record

    def list_sessions(self, project_id: str) -> list[SessionRecord]:
        records = [
            r.record for r in self._runtimes.values() if r.record.project_id == str(project_id)
        ]
        return sorted(records, key=lambda rec: rec.last_activity_at, reverse=True)

    def subscribe(self, session_id: str, subscriber: Subscriber) -> Callable[[], None]:
        runtime = self._runtime(session_id)
        runtime.subscribers.add(subscriber)
        return lambda: runtime.subscribers.discard(subscriber)
