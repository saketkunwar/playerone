"""Locked Property A5 harness for task 13.2, Agent_Gateway.

Property IR (derived from Requirements 4.4, 4.5, 4.12 and 18.4):

* For every generated operation sequence of start, prompt, cancel, idle-timeout,
  resume, close, and child-exit, one session has at most one active turn and
  one live child, and the gateway never exceeds ``max_agent_processes`` live
  children.
* A sixth queued prompt is rejected with ``PROMPT_QUEUE_FULL`` while one turn
  is running and five prompts are already queued. Accepted prompts retain FIFO
  order.
* Starting or resuming beyond the configured process semaphore is rejected
  with ``AGENT_LIMIT_REACHED``.

The backend double deliberately blocks turns. This makes overlap observable
without relying on timing races or a real kiro-cli process.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Awaitable, Callable

import pytest
from hypothesis import example, given, settings, strategies as st


@dataclass
class _Started:
    """Small StartedSession-shaped value accepted by the gateway protocol."""

    backend_session_id: str
    session_id: str
    pid: int
    process: object
    child: object


class _BlockingBackend:
    """Fake AgentBackend with observable turn and child exclusivity."""

    def __init__(self, release: asyncio.Event) -> None:
        self.release = release
        self.turn_started = asyncio.Event()
        self.prompt_calls: list[str] = []
        self.cancel_calls = 0
        self.close_calls = 0
        self.start_calls = 0
        self.load_calls = 0
        self.active_turns = 0
        self.max_active_turns = 0
        self.live_children = 0
        self.max_live_children = 0
        # Live children keyed on backend_session_id, the id that identifies a
        # child for close_session. session/load reuses the original id (Req 4.7),
        # so a count per id lets a double load show up as a leak.
        self._children: dict[str, int] = {}

    async def capabilities(self) -> Any:
        return SimpleNamespace(
            tools=False,
            permissions=False,
            resume=True,
            modes=False,
            usage=False,
            available_modes=[],
        )

    async def start_session(self, project: Any, sink: Any) -> _Started:
        self.start_calls += 1
        sid = f"backend-{self.start_calls}"
        self._children[sid] = self._children.get(sid, 0) + 1
        self.live_children += 1
        self.max_live_children = max(self.max_live_children, self.live_children)
        return _Started(sid, sid, self.start_calls, object(), object())

    async def load_session(self, project: Any, backend_session_id: str, sink: Any) -> _Started:
        self.load_calls += 1
        # session/load resumes the same backend session, so the loaded child is
        # identified by the original backend_session_id (Req 4.7, design A2).
        sid = backend_session_id
        self._children[sid] = self._children.get(sid, 0) + 1
        self.live_children += 1
        self.max_live_children = max(self.max_live_children, self.live_children)
        return _Started(sid, sid, 100 + self.load_calls, object(), object())

    async def prompt(self, session: _Started, text: str) -> None:
        self.active_turns += 1
        self.max_active_turns = max(self.max_active_turns, self.active_turns)
        self.prompt_calls.append(text)
        self.turn_started.set()
        try:
            await self.release.wait()
        finally:
            self.active_turns -= 1

    async def cancel(self, session: _Started) -> None:
        self.cancel_calls += 1
        self.release.set()

    async def close_session(self, session: _Started) -> None:
        self.close_calls += 1
        sid = session.backend_session_id
        if self._children.get(sid, 0) > 0:
            self._children[sid] -= 1
            if self._children[sid] == 0:
                del self._children[sid]
            self.live_children -= 1
        self.release.set()

    async def answer_permission(self, session: _Started, request_id: Any, outcome: Any) -> None:
        return None

    async def set_mode(self, session: _Started, mode: str) -> None:
        return None

    def reset_turn_gate(self) -> None:
        self.release = asyncio.Event()
        self.turn_started = asyncio.Event()


class _MemoryStore:
    """Permissive dependency double for the gateway's L3/session adapter."""

    def __init__(self) -> None:
        self.records: dict[str, Any] = {}

    def __getattr__(self, name: str) -> Callable[..., Any]:
        async def method(*args: Any, **kwargs: Any) -> Any:
            return None

        return method


class _ProjectStore:
    def __init__(self, project: Any) -> None:
        self.project = project

    def __getattr__(self, name: str) -> Callable[..., Any]:
        async def method(*args: Any, **kwargs: Any) -> Any:
            return self.project

        return method


def _project(number: int = 1) -> Any:
    return SimpleNamespace(
        project_id=f"project-{number}",
        id=f"project-{number}",
        name=f"project-{number}",
        root=Path.cwd(),
        kiro_mode=None,
        idle_timeout_minutes=15,
    )


def _value_for_parameter(name: str, values: dict[str, Any]) -> Any:
    lowered = name.lower()
    aliases = (
        ("project_store", "project_store"),
        ("backend_factory", "backend_factory"),
        ("max_agent_processes", "max_processes"),
        ("agent_session", "session_id"),
        ("session_id", "session_id"),
        ("project", "project"),
        ("backend", "backend"),
        ("sink", "sink"),
        ("session", "session"),
        ("prompt", "prompt"),
        ("text", "prompt"),
        ("message", "prompt"),
        ("clear", "clear"),
        ("reason", "reason"),
        ("mode", "mode"),
        ("limit", "max_processes"),
        ("memory", "memory_floor"),
        ("store", "store"),
        ("l3", "store"),
        ("limits", "limits"),
    )
    for needle, key in aliases:
        if needle in lowered and key in values:
            return values[key]
    return values.get(name)


async def _call(
    target: Any,
    names: tuple[str, ...],
    values: dict[str, Any],
    *,
    required: bool = True,
    ignore_errors: bool = False,
) -> Any:
    method: Any = None
    for name in names:
        candidate = getattr(target, name, None)
        if callable(candidate):
            method = candidate
            break
    if method is None:
        if required:
            pytest.fail(f"AgentGateway has none of the required operations: {names}")
        return None

    signature = inspect.signature(method)
    kwargs: dict[str, Any] = {}
    positional: list[Any] = []
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        value = _value_for_parameter(parameter.name, values)
        if value is None:
            if parameter.default is not inspect.Parameter.empty:
                continue
            pytest.fail(f"Cannot supply required AgentGateway argument {parameter.name!r}")
        if parameter.kind == parameter.POSITIONAL_ONLY:
            positional.append(value)
        else:
            kwargs[parameter.name] = value
    try:
        result = method(*positional, **kwargs)
    except Exception:
        if ignore_errors:
            return None
        raise
    if inspect.isawaitable(result):
        try:
            return await result
        except Exception:
            if ignore_errors:
                return None
            raise
    return result


def _session_id(result: Any, gateway: Any) -> str:
    for candidate in (result, getattr(result, "record", None)):
        if candidate is None:
            continue
        for name in ("agent_session_id", "session_id", "id"):
            value = getattr(candidate, name, None)
            if value is not None:
                return str(value)
        if isinstance(candidate, dict):
            for name in ("agent_session_id", "session_id", "id"):
                if candidate.get(name) is not None:
                    return str(candidate[name])
    for attr in ("sessions", "_sessions", "runtimes", "_runtimes"):
        collection = getattr(gateway, attr, None)
        if isinstance(collection, dict) and collection:
            return str(next(iter(collection)))
    return "session-1"


def _contains_code(value: Any, code: str) -> bool:
    if value is None:
        return False
    if isinstance(value, BaseException):
        return code in str(value) or _contains_code(getattr(value, "notice", None), code)
    if isinstance(value, dict):
        return any(
            (key in {"code", "notice_code", "error_code"} and item == code)
            or _contains_code(item, code)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple, set)):
        return any(_contains_code(item, code) for item in value)
    return getattr(value, "code", None) == code or code in str(value)


def _make_gateway(backend: _BlockingBackend, max_processes: int) -> Any:
    from capme.agent.gateway import AgentGateway

    project = _project()
    store = _MemoryStore()
    project_store = _ProjectStore(project)
    limits = SimpleNamespace(
        max_agent_processes=max_processes,
        agent_memory_max=2 * 1024**3,
        memory_floor=0,
        memory_floor_bytes=0,
    )
    values = {
        "backend": backend,
        "backend_factory": lambda *args, **kwargs: backend,
        "store": store,
        "project_store": project_store,
        "limits": limits,
        "max_processes": max_processes,
        "memory_floor": 0,
    }
    signature = inspect.signature(AgentGateway)
    kwargs: dict[str, Any] = {}
    for parameter in signature.parameters.values():
        if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
            continue
        value = _value_for_parameter(parameter.name, values)
        if value is None:
            if parameter.default is inspect.Parameter.empty:
                pytest.fail(f"Cannot construct AgentGateway argument {parameter.name!r}")
            continue
        kwargs[parameter.name] = value
    return AgentGateway(**kwargs)


async def _start(gateway: Any, backend: _BlockingBackend, project: Any) -> tuple[Any, str]:
    result = await _call(
        gateway,
        ("start_session", "start"),
        {
            "project": project,
            "backend": backend,
            "sink": SimpleNamespace(),
            "max_processes": 2,
            "memory_floor": 0,
        },
    )
    return result, _session_id(result, gateway)


async def _finish(gateway: Any, session_id: str) -> None:
    await asyncio.sleep(0)
    await _call(
        gateway,
        ("close_session", "close"),
        {"session_id": session_id, "clear": False, "reason": "property-test"},
        required=False,
        ignore_errors=True,
    )
    await asyncio.sleep(0)


_OPERATION = st.sampled_from(
    ("start", "prompt", "cancel", "idle", "resume", "close", "child_exit")
)


@pytest.mark.asyncio
@settings(max_examples=200, deadline=None)
@given(st.lists(_OPERATION, min_size=1, max_size=30))
@example(["start", "idle", "resume", "idle", "start"])
async def test_property_a5_session_exclusivity(operations: list[str]) -> None:
    """A generated lifecycle never overlaps turns, children, or process slots."""
    backend = _BlockingBackend(asyncio.Event())
    gateway = _make_gateway(backend, max_processes=2)
    project = _project()
    _, session_id = await _start(gateway, backend, project)

    for index, operation in enumerate(operations):
        if operation == "start":
            await _call(
                gateway,
                ("start_session", "start"),
                {"project": _project(index + 2), "backend": backend, "sink": SimpleNamespace()},
                required=False,
        ignore_errors=True,
            )
        elif operation == "prompt":
            backend.reset_turn_gate()
            await _call(
                gateway,
                ("submit_prompt", "prompt"),
                {
                    "session_id": session_id,
                    "prompt": f"prompt-{index}",
                    "client_id": "property-client",
                    "input_kind": "text",
                    "device_class": "DESKTOP_LANDSCAPE",
                },
                required=False,
        ignore_errors=True,
            )
            await asyncio.sleep(0)
        elif operation == "cancel":
            await _call(
                gateway,
                ("cancel", "cancel_turn", "stop"),
                {"session_id": session_id, "clear": False, "reason": "property-test"},
                required=False,
        ignore_errors=True,
            )
        elif operation == "idle":
            await _call(
                gateway,
                ("suspend", "idle_timeout", "handle_idle_timeout"),
                {"session_id": session_id, "reason": "idle-timeout"},
                required=False,
        ignore_errors=True,
            )
        elif operation == "resume":
            await _call(
                gateway,
                ("resume_session", "resume"),
                {"session_id": session_id, "project": project, "sink": SimpleNamespace()},
                required=False,
        ignore_errors=True,
            )
        elif operation == "close":
            await _call(
                gateway,
                ("close_session", "close"),
                {"session_id": session_id, "clear": False, "reason": "property-test"},
                required=False,
        ignore_errors=True,
            )
        else:
            await _call(
                gateway,
                ("child_exit", "handle_child_exit", "process_exited"),
                {"session_id": session_id, "returncode": 1},
                required=False,
        ignore_errors=True,
            )
        assert backend.max_active_turns <= 1
        assert backend.max_live_children <= 2
        assert backend.live_children <= 2

    backend.release.set()
    await _finish(gateway, session_id)
    assert backend.max_active_turns <= 1
    assert backend.max_live_children <= 2


@pytest.mark.asyncio
@settings(max_examples=200, deadline=None)
@given(st.integers(min_value=0, max_value=3))
async def test_property_a5_process_limit_refuses_extra_start(extra_sessions: int) -> None:
    """The configured process limit is a refusal boundary, not a wait queue."""
    backend = _BlockingBackend(asyncio.Event())
    gateway = _make_gateway(backend, max_processes=2)
    started = 0
    rejected: list[Any] = []

    for number in range(2 + extra_sessions):
        try:
            result, _ = await _start(gateway, backend, _project(number + 1))
        except BaseException as error:  # gateways may expose notices as exceptions
            result = error
        if _contains_code(result, "AGENT_LIMIT_REACHED"):
            rejected.append(result)
        elif result is not None:
            started += 1

    assert backend.live_children <= 2
    if extra_sessions:
        assert rejected, "an over-limit start must return or raise AGENT_LIMIT_REACHED"
    assert started <= 2
    backend.release.set()


@pytest.mark.asyncio
async def test_property_a5_prompt_queue_is_fifo_and_has_five_waiting_slots() -> None:
    """The running turn is separate from the five queued prompt slots."""
    backend = _BlockingBackend(asyncio.Event())
    gateway = _make_gateway(backend, max_processes=2)
    _, session_id = await _start(gateway, backend, _project())

    await _call(
        gateway,
        ("submit_prompt", "prompt"),
        {"session_id": session_id, "prompt": "prompt-0", "client_id": "client"},
    )
    await asyncio.wait_for(backend.turn_started.wait(), timeout=1)

    for number in range(1, 6):
        result = await _call(
            gateway,
            ("submit_prompt", "prompt"),
            {"session_id": session_id, "prompt": f"prompt-{number}", "client_id": "client"},
        )
        assert not _contains_code(result, "PROMPT_QUEUE_FULL")

    try:
        result = await _call(
            gateway,
            ("submit_prompt", "prompt"),
            {"session_id": session_id, "prompt": "prompt-6", "client_id": "client"},
        )
    except BaseException as error:
        result = error
    assert _contains_code(result, "PROMPT_QUEUE_FULL")

    backend.release.set()
    await asyncio.sleep(0.05)
    # Each turn must finish before the next starts, and accepted prompts keep order.
    assert backend.max_active_turns <= 1
    assert backend.prompt_calls[:1] == ["prompt-0"]
    assert backend.prompt_calls[1:6] == [f"prompt-{number}" for number in range(1, 6)]
    await _finish(gateway, session_id)
