"""Kiro_ACP_Backend (component A2; Req 3.1 to 3.15, 4.3, 4.6, 4.7).

Notices go out as BACKEND_ERROR events ``{"code", "message"}``; session state changes as STATUS
events. The backend keeps no L3 state: process rows go through the ``recorder`` callback.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from pydantic import JsonValue

from capme.agent.wrapup import with_wrap_up
from capme.agent.backend import EventSink
from capme.agent.backends.kiro import mapping
from capme.agent.backends.kiro.acp import AcpConnection, ConnectionClosed, Message, RpcError
from capme.agent.backends.kiro.process import (
    KiroProcess,
    ProcessRecorder,
    kiro_argv,
    scope_prefix,
    scrubbed_env,
)
from capme.agent.models import (
    AgentEventKind,
    Cancelled,
    Capabilities,
    JsonRpcId,
    PermissionOutcome,
    SessionStatus,
    StartedSession,
    StopReason,
)
from capme.agent import autonomy
from capme.agent.kiro_models import DEFAULT_KIRO_EFFORT, DEFAULT_KIRO_MODEL
from capme.agent.projects import Project
from capme.security.redact import redact, secret_values_in_use

log = logging.getLogger(__name__)

BACKEND_NAME = "kiro"
INITIALIZE_TIMEOUT_S = 30.0
SESSION_TIMEOUT_S = 60.0
CONFIG_TIMEOUT_S = 30.0
METHOD_NOT_FOUND = -32601

AGENT_UNAVAILABLE = "AGENT_UNAVAILABLE"
AGENT_PROTOCOL_UNSUPPORTED = "AGENT_PROTOCOL_UNSUPPORTED"
AGENT_STALLED = "AGENT_STALLED"
AGENT_MODEL_UNAVAILABLE = "AGENT_MODEL_UNAVAILABLE"
AGENT_MODE_UNAVAILABLE = "AGENT_MODE_UNAVAILABLE"
AGENT_CRASHED = "AGENT_CRASHED"
AGENT_POLICY_UNAVAILABLE = "AGENT_POLICY_UNAVAILABLE"

_LOGIN_HINT = "run `kiro-cli login`"
_INSTALL_HINT = "install kiro-cli and put it on PATH"


class BackendFailed(Exception):
    """The session is FAILED; a notice with ``code`` was already sent."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class _State:
    session: StartedSession
    project: Project
    sink: EventSink
    process: KiroProcess
    conn: AcpConnection
    turn_index: int = 0
    applied_policy: str | None = None  # sha256 of the applied Policy_Profile
    loading: bool = False
    in_turn: bool = False
    last_activity: float = 0.0
    stalled: bool = False
    crashed: bool = False
    pending_permissions: dict[JsonRpcId, dict[str, Any]] = field(default_factory=dict)
    watchdog: asyncio.Task[None] | None = None
    tasks: set[asyncio.Task[None]] = field(default_factory=set)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _mentions_auth(error: RpcError) -> bool:
    text = f"{error.message} {error.data}".lower()
    return any(w in text for w in ("auth", "log in", "login", "logged in", "not logged"))


def _option_values(config_options: object, config_id: str) -> list[str] | None:
    if not isinstance(config_options, list):
        return None
    for option in config_options:
        if isinstance(option, dict) and option.get("id") == config_id:
            values = option.get("options")
            if isinstance(values, list):
                return [str(v.get("value")) for v in values if isinstance(v, dict)]
            return []
    return None


def _current_value(config_options: object, config_id: str) -> object:
    if isinstance(config_options, list):
        for option in config_options:
            if isinstance(option, dict) and option.get("id") == config_id:
                return option.get("currentValue")
    return None


class KiroAcpBackend:
    def __init__(
        self,
        *,
        kiro_bin: str = "kiro-cli",
        stall_timeout_s: float = 300.0,
        memory_max: str | None = None,
        scope_available: bool | None = None,
        secrets: Callable[[], Iterable[str]] = secret_values_in_use,
        span_tool_server: Callable[[Project], dict[str, Any]] | None = None,
        session_span_tool_server: Callable[[Project, UUID], dict[str, Any]] | None = None,
        recorder: ProcessRecorder | None = None,
        env: dict[str, str] | None = None,
        policy_snapshot: Callable[[Project], autonomy.PolicySnapshot] | None = None,
        agents_dir: Path | None = None,
    ) -> None:
        # Source of the per-turn PolicySnapshot (Req 25.2); without it a Project at ROUTINE or
        # YOLO fails closed with AGENT_POLICY_UNAVAILABLE.
        self._policy_snapshot = policy_snapshot
        self._agents_dir = agents_dir
        self._kiro_bin = kiro_bin
        self._stall_timeout_s = stall_timeout_s
        self._memory_max = memory_max
        self._scope_available = scope_available
        self._secrets = secrets
        self._span_tool_server = span_tool_server
        # Per-session variant: also gets the agent_session_id, so each session can have its
        # own sink socket (Req 13.5). It wins over ``span_tool_server`` when both are given.
        self._session_span_tool_server = session_span_tool_server
        self._recorder = recorder
        self._env = env
        self._states: dict[UUID, _State] = {}

    # ---------------------------------------------------------------- protocol
    async def capabilities(self) -> Capabilities:
        return Capabilities(tools=True, permissions=True, resume=True, modes=True, usage=True)

    async def start_session(
        self, project: Project, sink: EventSink, *, agent_session_id: UUID | None = None
    ) -> StartedSession:
        return await self._open(project, sink, None, agent_session_id or uuid4())

    async def load_session(
        self,
        project: Project,
        backend_session_id: str,
        sink: EventSink,
        *,
        agent_session_id: UUID | None = None,
    ) -> StartedSession:
        return await self._open(project, sink, backend_session_id, agent_session_id or uuid4())

    async def prompt(self, session: StartedSession, text: str) -> None:
        st = self._state(session)
        await self._ensure_policy(st)  # fails closed before any prompt (Req 25.2)
        st.turn_index += 1
        st.in_turn = True
        st.stalled = False
        st.last_activity = asyncio.get_running_loop().time()
        st.watchdog = asyncio.create_task(self._watch_stall(st))
        stop = StopReason.BACKEND_ERROR
        try:
            result = await st.conn.request(
                "session/prompt",
                {
                    "sessionId": session.backend_session_id,
                    "prompt": [{"type": "text", "text": with_wrap_up(str(text))}],
                },
            )
            stop = mapping.map_stop_reason(
                result.get("stopReason") if isinstance(result, dict) else None
            )
        except ConnectionClosed:
            stop = StopReason.BACKEND_CRASHED
            await self._report_crash(st)
        except RpcError as exc:
            await self._emit(
                st, AgentEventKind.BACKEND_ERROR,
                {"code": "AGENT_ERROR", "message": redact(exc.message)},
            )  # fmt: skip
        finally:
            st.in_turn = False
            if st.watchdog is not None:
                st.watchdog.cancel()
                await asyncio.gather(st.watchdog, return_exceptions=True)
                st.watchdog = None
        await self._emit(st, AgentEventKind.TURN_END, {"stop_reason": stop.value})

    async def update_project(self, session: StartedSession, project: Project) -> None:
        """Use the Project's current configuration from the next Agent_Turn (Req 1.8, 25.1)."""
        self._state(session).project = project

    async def cancel(self, session: StartedSession) -> None:
        st = self._state(session)
        try:
            await st.conn.notify("session/cancel", {"sessionId": session.backend_session_id})
        except ConnectionClosed:
            pass

    async def answer_permission(
        self, session: StartedSession, request_id: JsonRpcId, outcome: PermissionOutcome
    ) -> None:
        st = self._state(session)
        params = st.pending_permissions.pop(request_id, None)
        if params is None:
            raise KeyError(f"no pending permission request {request_id!r}")
        if isinstance(outcome, Cancelled):
            body: dict[str, Any] = {"outcome": "cancelled"}
        else:
            option_id = next(
                (
                    o.get("optionId")
                    for o in params.get("options", [])
                    if isinstance(o, dict) and o.get("kind") == outcome.option_kind
                ),
                None,
            )
            if option_id is None:
                body = {"outcome": "cancelled"}  # never invent an option the agent did not offer
            else:
                body = {"outcome": "selected", "optionId": option_id}
        await st.conn.respond(request_id, {"outcome": body})
        self._resume_if_waiting(st)

    async def set_mode(self, session: StartedSession, mode: str) -> None:
        st = self._state(session)
        if mode not in session.available_modes:
            names = ", ".join(session.available_modes)
            await self._notice(st, AGENT_MODE_UNAVAILABLE, f"mode {mode!r} is not advertised; advertised modes: {names}")
            raise ValueError(f"mode {mode!r} is not advertised ({names})")
        await self._apply_mode(st, mode)

    async def close_session(self, session: StartedSession) -> None:
        st = self._states.pop(session.agent_session_id, None)
        if st is None:
            return
        await self._teardown(st)

    # ----------------------------------------------------------------- helpers
    def _state(self, session: StartedSession) -> _State:
        try:
            return self._states[session.agent_session_id]
        except KeyError:
            raise KeyError("session is not open on the Kiro backend") from None

    async def _emit(self, st: _State, kind: AgentEventKind, payload: dict[str, JsonValue], turn: int | None = None) -> None:
        await st.sink.emit(st.turn_index if turn is None else turn, kind, payload, _now_ms())

    async def _notice(self, st: _State, code: str, message: str) -> None:
        await self._emit(st, AgentEventKind.BACKEND_ERROR, {"code": code, "message": message})

    async def _status(self, st: _State, status: SessionStatus) -> None:
        await self._emit(st, AgentEventKind.STATUS, {"status": status.value})

    async def _fail(self, st: _State, code: str, message: str) -> BackendFailed:
        await self._status(st, SessionStatus.FAILED)
        await self._notice(st, code, message)
        await self._teardown(st)
        return BackendFailed(code, message)

    async def _teardown(self, st: _State) -> None:
        if st.watchdog is not None:
            st.watchdog.cancel()
        for task in list(st.tasks):
            task.cancel()
        await st.conn.stop()
        await st.process.terminate()

    # -------------------------------------------------------------------- open
    async def _open(
        self, project: Project, sink: EventSink, load_id: str | None, sid: UUID
    ) -> StartedSession:
        placeholder = StartedSession(
            agent_session_id=sid, backend_session_id=load_id or "", backend=BACKEND_NAME
        )
        if shutil.which(self._kiro_bin) is None:
            await sink.emit(
                0, AgentEventKind.STATUS, {"status": SessionStatus.FAILED.value}, _now_ms()
            )
            msg = f"{self._kiro_bin} is not on PATH: {_INSTALL_HINT}"
            await sink.emit(
                0, AgentEventKind.BACKEND_ERROR, {"code": AGENT_UNAVAILABLE, "message": msg}, _now_ms()
            )  # fmt: skip
            raise BackendFailed(AGENT_UNAVAILABLE, msg)
        unit = f"capme-agent-{str(sid)[:8]}-{int(time.time())}"
        argv = scope_prefix(self._memory_max, unit, self._scope_available) + kiro_argv(
            project, self._kiro_bin
        )
        env = scrubbed_env(self._env, self._secrets())
        proc = await KiroProcess.spawn(
            argv,
            cwd=project.root,
            env=env,
            unit=unit,
            recorder=self._recorder,
            agent_session_id=str(sid),
        )
        assert proc.proc.stdin is not None and proc.proc.stdout is not None
        holder: list[_State] = []
        conn = AcpConnection(
            proc.proc.stdout,
            proc.proc.stdin,
            on_request=lambda m: self._on_request(holder[0], m),
            on_notification=lambda m: self._on_notification(holder[0], m),
            on_activity=lambda: self._on_activity(holder[0]),
            on_closed=lambda garbage: self._on_closed(holder[0], garbage),
            on_message=lambda m: self._on_raw_message(holder[0], m),
        )
        st = _State(session=placeholder, project=project, sink=sink, process=proc, conn=conn)
        holder.append(st)
        self._states[sid] = st
        conn.start()
        try:
            session = await self._handshake(st, load_id)
        except BackendFailed:
            self._states.pop(sid, None)
            raise
        st.session = session
        await self._status(st, SessionStatus.IDLE)
        return session

    async def _handshake(self, st: _State, load_id: str | None) -> StartedSession:
        conn, project = st.conn, st.project
        try:
            init = await conn.request(
                "initialize",
                {
                    "protocolVersion": 1,
                    "clientCapabilities": {
                        "fs": {"readTextFile": False, "writeTextFile": False},
                        "terminal": False,
                    },
                },
                timeout=INITIALIZE_TIMEOUT_S,
            )
        except TimeoutError:
            raise await self._fail(st, AGENT_UNAVAILABLE, "kiro-cli did not answer initialize within 30 s") from None
        except ConnectionClosed:
            raise await self._fail(st, AGENT_UNAVAILABLE, await self._exit_text(st, "kiro-cli exited before initialize completed")) from None
        except RpcError as exc:
            hint = f": {_LOGIN_HINT}" if _mentions_auth(exc) else ""
            raise await self._fail(st, AGENT_UNAVAILABLE, f"initialize failed ({redact(exc.message)}){hint}") from None
        if not isinstance(init, dict) or init.get("protocolVersion") != 1:
            raise await self._fail(st, AGENT_PROTOCOL_UNSUPPORTED, "kiro-cli speaks an unsupported ACP protocol version (need 1)")

        mcp: list[dict[str, Any]] = []
        if self._session_span_tool_server is not None:
            mcp = [self._session_span_tool_server(project, st.session.agent_session_id)]
        elif self._span_tool_server is not None:
            mcp = [self._span_tool_server(project)]
        params: dict[str, Any] = {"cwd": project.root, "mcpServers": mcp}
        if project.autonomy != "ASK":
            await self._write_policy(st)  # before session/new so the mode can be advertised
        try:
            if load_id is None:
                result = await conn.request("session/new", params, timeout=SESSION_TIMEOUT_S)
            else:
                st.loading = True
                st.session = st.session.model_copy(update={"backend_session_id": load_id})
                result = await conn.request(
                    "session/load", {**params, "sessionId": load_id}, timeout=SESSION_TIMEOUT_S
                )
                st.loading = False
        except TimeoutError:
            raise await self._fail(st, AGENT_UNAVAILABLE, "kiro-cli did not answer the session request within 60 s") from None
        except ConnectionClosed:
            raise await self._fail(st, AGENT_UNAVAILABLE, await self._exit_text(st, "kiro-cli exited during session setup")) from None
        except RpcError as exc:
            hint = f": {_LOGIN_HINT}" if _mentions_auth(exc) else ""
            raise await self._fail(st, AGENT_UNAVAILABLE, f"session setup failed ({redact(exc.message)}){hint}") from None
        finally:
            st.loading = False
        result = result if isinstance(result, dict) else {}
        backend_session_id = str(result.get("sessionId") or load_id or "")
        raw_modes = result.get("modes")
        modes: dict[str, Any] = raw_modes if isinstance(raw_modes, dict) else {}
        available = [
            str(m.get("id")) for m in modes.get("availableModes", []) if isinstance(m, dict)
        ]
        session = st.session.model_copy(
            update={"backend_session_id": backend_session_id, "available_modes": available}
        )
        st.session = session
        try:
            await self._configure(st, result.get("configOptions"), modes.get("currentModeId"))
        except TimeoutError:
            raise await self._fail(st, AGENT_UNAVAILABLE, "kiro-cli did not answer a session setting within 30 s") from None
        except ConnectionClosed:
            raise await self._fail(st, AGENT_UNAVAILABLE, await self._exit_text(st, "kiro-cli exited during session setup")) from None
        return st.session

    async def _configure(self, st: _State, config_options: object, current_mode: object) -> None:
        project, conn = st.project, st.conn
        sid = st.session.backend_session_id
        # a. model
        model = project.kiro_model or DEFAULT_KIRO_MODEL
        if model:
            advertised = _option_values(config_options, "model")
            # A session/load result may omit configOptions; try the setter anyway and let the
            # answer decide. A list that does not offer the model is final.
            ok = advertised is None or model in advertised
            if ok:
                try:
                    res = await conn.request(
                        "session/set_config_option",
                        {"sessionId": sid, "configId": "model", "value": model},
                        timeout=CONFIG_TIMEOUT_S,
                    )
                    got = _current_value(
                        res.get("configOptions") if isinstance(res, dict) else None, "model"
                    )
                    ok = got == model
                    if ok:
                        await self._set_effort(st, res.get("configOptions"), project.kiro_effort or DEFAULT_KIRO_EFFORT)
                except RpcError:
                    ok = False
            if not ok:
                await self._notice(
                    st, AGENT_MODEL_UNAVAILABLE,
                    f"model {model!r} is not available; advertised models: "
                    + ", ".join(advertised or []),
                )  # fmt: skip
        # b. autopilot
        try:
            await conn.request(
                "session/set_config_option",
                {"sessionId": sid, "configId": "autopilot", "value": "on"},
                timeout=CONFIG_TIMEOUT_S,
            )
        except RpcError as exc:
            log.warning("autopilot could not be set: %s", redact(exc.message))
        # c. mode (for ROUTINE and YOLO: the Policy_Profile, Req 25.2)
        if project.autonomy != "ASK":
            await self._select_policy(st)
            return
        wanted = project.kiro_agent or project.kiro_mode
        if wanted != current_mode:
            if wanted not in st.session.available_modes:
                await self._notice(
                    st, AGENT_MODE_UNAVAILABLE,
                    f"mode {wanted!r} is not advertised; advertised modes: "
                    + ", ".join(st.session.available_modes),
                )  # fmt: skip
            else:
                await self._apply_mode(st, wanted)

    async def _set_effort(self, st: _State, config_options: object, wanted: str) -> None:
        """Set the effort of a model that has one. A model without effort advertises no ``effortLevel``."""
        levels = _option_values(config_options, "effortLevel")
        if not levels or wanted not in levels or _current_value(config_options, "effortLevel") == wanted:
            return
        try:
            await st.conn.request(
                "session/set_config_option",
                {"sessionId": st.session.backend_session_id, "configId": "effortLevel", "value": wanted},
                timeout=CONFIG_TIMEOUT_S,
            )
        except RpcError as exc:
            log.warning("effort could not be set: %s", redact(exc.message))

    async def _policy_failed(self, st: _State, why: str) -> BackendFailed:
        return await self._fail(st, AGENT_POLICY_UNAVAILABLE, f"the Policy_Profile is unavailable: {why}")

    async def _write_policy(self, st: _State) -> str:
        if self._policy_snapshot is None:
            raise await self._policy_failed(st, "no policy source is configured")
        try:
            snap = self._policy_snapshot(st.project)
            ref = autonomy.write_profile(snap, self._agents_dir)
        except (OSError, ValueError) as exc:
            raise await self._policy_failed(st, f"could not write it ({type(exc).__name__})") from None
        return ref.sha256

    async def _select_policy(self, st: _State) -> None:
        """Write, select and check the profile; any failure sets FAILED and sends no prompt."""
        name = autonomy.profile_name(st.project.project_id)
        digest = await self._write_policy(st)
        if name not in st.session.available_modes:
            raise await self._policy_failed(st, f"mode {name!r} is not advertised")
        try:
            res = await st.conn.request(
                "session/set_config_option",
                {"sessionId": st.session.backend_session_id, "configId": "mode", "value": name},
                timeout=CONFIG_TIMEOUT_S,
            )
        except (RpcError, TimeoutError, ConnectionClosed):
            raise await self._policy_failed(st, "it could not be selected") from None
        got = _current_value(res.get("configOptions") if isinstance(res, dict) else None, "mode")
        if got != name:
            raise await self._policy_failed(st, "it was not applied")
        st.applied_policy = digest

    async def _ensure_policy(self, st: _State) -> None:
        """Before each turn: re-apply the profile when the snapshot changed (Req 25.2)."""
        project = st.project
        if project.autonomy == "ASK":
            if st.applied_policy is not None:
                # Leaving ROUTINE or YOLO: the permissive profile stays recorded as applied
                # until the configured mode is back in force, so a failure is retried next turn.
                wanted = project.kiro_agent or project.kiro_mode
                if wanted not in st.session.available_modes:
                    names = ", ".join(st.session.available_modes)
                    raise await self._fail(
                        st, AGENT_MODE_UNAVAILABLE,
                        f"mode {wanted!r} is not advertised; the permissive Policy_Profile cannot be "
                        f"left; advertised modes: {names}",
                    )  # fmt: skip
                try:
                    await self._apply_mode(st, wanted)
                except (RpcError, TimeoutError, ConnectionClosed):
                    raise await self._fail(
                        st, AGENT_MODE_UNAVAILABLE,
                        f"mode {wanted!r} could not be selected; the permissive Policy_Profile is still active",
                    ) from None  # fmt: skip
                st.applied_policy = None
            return
        if self._policy_snapshot is None:
            raise await self._policy_failed(st, "no policy source is configured")
        try:
            digest = autonomy.render_profile(self._policy_snapshot(project))[1]
        except (OSError, ValueError):
            raise await self._policy_failed(st, "its configuration could not be read") from None
        if digest != st.applied_policy:
            await self._select_policy(st)

    async def _apply_mode(self, st: _State, mode: str) -> None:
        sid = st.session.backend_session_id
        try:
            await st.conn.request(
                "session/set_mode", {"sessionId": sid, "modeId": mode}, timeout=CONFIG_TIMEOUT_S
            )
        except RpcError as exc:
            if exc.code != METHOD_NOT_FOUND:
                raise
            await st.conn.request(
                "session/set_config_option",
                {"sessionId": sid, "configId": "mode", "value": mode},
                timeout=CONFIG_TIMEOUT_S,
            )

    async def _exit_text(self, st: _State, base: str) -> str:
        try:
            await asyncio.wait_for(st.process.proc.wait(), 2)
        except TimeoutError:
            pass
        tail = " | ".join(st.process.stderr.tail(3))
        lowered = tail.lower()
        if "login" in lowered or "logged in" in lowered or "not authenticated" in lowered:
            return f"{base}: kiro-cli reports no user is logged in: {_LOGIN_HINT}"
        return f"{base}: {_INSTALL_HINT} if it is missing, or {_LOGIN_HINT} if you are not logged in"

    # ---------------------------------------------------------------- callbacks
    def _spawn(self, st: _State, coro: Any) -> None:
        task: asyncio.Task[None] = asyncio.create_task(coro)
        st.tasks.add(task)
        task.add_done_callback(st.tasks.discard)

    def _on_activity(self, st: _State) -> None:
        st.last_activity = asyncio.get_running_loop().time()
        if st.stalled:
            st.stalled = False
            self._spawn(st, self._status(st, SessionStatus.RUNNING))

    def _on_closed(self, st: _State, garbage: bool) -> None:
        st.crashed = True

    def _on_raw_message(self, st: _State, message: Message) -> None:
        """Hand every upstream message to a sink that wants raw messages (Req 7.2).

        Messages replayed by ``session/load`` are never handed over (Req 4.7): none while the
        load runs, and none that carry the replay mark.
        """
        if st.loading:
            return
        params = message.get("params")
        update = params.get("update") if isinstance(params, dict) else None
        if isinstance(update, dict) and mapping.is_replay(update):
            return
        tap = getattr(st.sink, "raw_message", None)
        if callable(tap):
            tap(message)

    def _on_notification(self, st: _State, message: Message) -> None:
        if message.get("method") != "session/update":
            self._spawn(st, self._emit(st, AgentEventKind.RAW, {"message": message}, 0))
            return
        params = message.get("params")
        update = params.get("update") if isinstance(params, dict) else None
        if not isinstance(update, dict):
            self._spawn(st, self._emit(st, AgentEventKind.RAW, {"message": message}, 0))
            return
        if st.loading:
            # Replayed history, or unmarked housekeeping sent before the load response:
            # never part of a turn (Req 4.7).
            self._spawn(st, self._emit(st, AgentEventKind.RAW, {"message": message}, 0))
            return
        if mapping.is_replay(update):
            self._spawn(st, self._emit(st, AgentEventKind.RAW, {"message": message}, 0))
            return
        kind, payload = mapping.map_update(update)
        self._spawn(st, self._emit(st, kind, payload))

    async def _on_request(self, st: _State, message: Message) -> None:
        rid = message["id"]
        params = message.get("params")
        if message.get("method") == "session/request_permission" and isinstance(params, dict):
            st.pending_permissions[rid] = params
            await self._emit(st, AgentEventKind.PERMISSION_REQUEST, mapping.permission_payload(rid, params))
            return
        await st.conn.respond_error(rid, METHOD_NOT_FOUND, f"method not found: {message.get('method')}")
        await self._emit(st, AgentEventKind.RAW, {"message": message})

    def _resume_if_waiting(self, st: _State) -> None:
        st.last_activity = asyncio.get_running_loop().time()

    async def _watch_stall(self, st: _State) -> None:
        loop = asyncio.get_running_loop()
        while True:
            wait = st.last_activity + self._stall_timeout_s - loop.time()
            if wait > 0:
                await asyncio.sleep(wait)
                continue
            if not st.stalled and not st.pending_permissions:
                st.stalled = True
                await self._status(st, SessionStatus.STALLED)
                await self._notice(
                    st, AGENT_STALLED,
                    f"no message from kiro-cli for {self._stall_timeout_s:g} s; the turn was not cancelled",
                )  # fmt: skip
            await asyncio.sleep(self._stall_timeout_s)

    async def _report_crash(self, st: _State) -> None:
        tail = st.process.stderr.tail()
        if st.conn.crashed_on_garbage:
            msg = "kiro-cli sent 20 consecutive lines that are not JSON"
        else:
            msg = "kiro-cli exited unexpectedly"
        await self._emit(
            st, AgentEventKind.BACKEND_ERROR,
            {"code": AGENT_CRASHED, "message": msg, "stderr_tail": list(tail)},
        )  # fmt: skip
