"""Agent_Gateway (component A3; Req 4, 16.2, 18.4 to 18.6, 19.6).

Owns session records, the status machine, the FIFO prompt queue, the turn loop, idle
suspension, resume, close and delete. One turn and one child per session; at most
``max_agent_processes`` children overall (refused, never queued).
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import uuid
from collections.abc import Awaitable, Callable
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
    SessionRecord,
    SessionRuntime,
    SessionStore,
    Subscriber,
    clamp_idle_minutes,
)
from capme.agent.tool_table import validate_trusted_tools

DEFAULT_MAX_PROCESSES = 2
DEFAULT_MEMORY_FLOOR = 2 * 1024**3

_TERMINAL = (SessionStatus.CLOSED, SessionStatus.FAILED)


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

    def __init__(self, runtime: SessionRuntime) -> None:
        self._runtime = runtime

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
        for subscriber in list(rt.subscribers):
            with contextlib.suppress(Exception):
                await subscriber(event)
        return event


class _PermissionTrackingSink:
    """Wraps a sink and records the ids of PERMISSION_REQUEST events (Req 4.6, 9.9)."""

    def __init__(self, runtime: SessionRuntime, inner: Any) -> None:
        self._runtime = runtime
        self._inner = inner

    async def emit(
        self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int
    ) -> Any:
        if kind is AgentEventKind.PERMISSION_REQUEST and "request_id" in payload:
            self._runtime.pending_permissions.add(payload["request_id"])
        return await self._inner.emit(turn_index, kind, payload, received_at)


class AgentGateway:
    def __init__(
        self,
        backend: AgentBackend,
        store: SessionStore | None = None,
        max_agent_processes: int = DEFAULT_MAX_PROCESSES,
        memory_floor: int = DEFAULT_MEMORY_FLOOR,
        available_bytes_fn: Callable[[], int] = available_memory_bytes,
        kiro_delete: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._backend = backend
        self._store = store
        self._max = max(1, min(4, max_agent_processes))
        self._floor = memory_floor
        self._available = available_bytes_fn
        self._kiro_delete = kiro_delete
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
        runtime.pending_permissions.clear()  # the child is gone; nothing can be answered (Req 9.9)
        try:
            if started is not None:
                with contextlib.suppress(Exception):
                    await self._backend.close_session(started)
        finally:
            self._release_slot(runtime)

    async def _cancel_drain(self, runtime: SessionRuntime) -> None:
        task, runtime.drain = runtime.drain, None
        if task is not None and not task.done() and task is not asyncio.current_task():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    # ----- start / resume -----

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
        runtime.sink = _PermissionTrackingSink(
            runtime, sink if sink is not None else _FanoutSink(runtime)
        )
        try:
            started = await self._backend.start_session(project, runtime.sink)
        except BaseException:
            self._release_slot(runtime)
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
                runtime.sink = _PermissionTrackingSink(runtime, sink)
            try:
                runtime.started = await self._backend.load_session(
                    runtime.project, runtime.record.backend_session_id, runtime.sink
                )
            except BaseException:
                self._release_slot(runtime)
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
    ) -> SessionRecord:
        runtime = self._runtime(session_id)
        if runtime.record.status in _TERMINAL:
            raise GatewayNotice("SESSION_CLOSED", runtime.record.agent_session_id)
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
            while text is not None:
                started = runtime.started
                if started is None:
                    break
                await self._set_status(runtime, SessionStatus.RUNNING)
                try:
                    await self._backend.prompt(started, text)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await self._set_status(runtime, SessionStatus.FAILED)
                    return
                text = runtime.queue.popleft() if runtime.queue else None
            if runtime.started is not None:
                await self._set_status(runtime, SessionStatus.IDLE)
        finally:
            if runtime.drain is asyncio.current_task():
                runtime.drain = None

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
        pending, runtime.pending_permissions = runtime.pending_permissions, set()
        if started is None:
            return
        for request_id in sorted(pending, key=str):
            with contextlib.suppress(Exception):
                await self._backend.answer_permission(started, request_id, Cancelled())

    async def answer_permission(
        self, session_id: str, request_id: Any, outcome: PermissionOutcome
    ) -> None:
        runtime = self._runtime(session_id)
        if runtime.started is None:
            raise GatewayNotice("SESSION_NOT_RUNNING", runtime.record.agent_session_id)
        await self._backend.answer_permission(runtime.started, request_id, outcome)
        runtime.pending_permissions.discard(request_id)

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
        await self._cancel_drain(runtime)
        await self._stop_child(runtime)
        await self._set_status(runtime, SessionStatus.CLOSED)
        return runtime.record

    async def child_exit(self, session_id: str, returncode: int | None = None) -> None:
        """The child died on its own: free its slot; the session can be resumed."""
        runtime = self._runtime(session_id)
        if runtime.record.status in _TERMINAL or runtime.started is None:
            return
        await self._cancel_drain(runtime)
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
