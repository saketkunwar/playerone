"""AgentOrchestrator: connects the Agent_Gateway to the Wave 3 components (task 22.1).

The gateway calls this object at fixed points of a session and a turn. It owns no state that
outlives a turn except what its collaborators hold. Nothing here calls a model.

* Before a prompt (``refresh_project``, ``check_prompt``): the Project is read again so an
  autonomy change applies from the next turn and the Kiro backend re-applies its Policy_Profile
  (Req 1.8, 25.1, 25.2); the Budget_Guard and the ungated suspension can refuse the prompt
  (Req 10.4, 18.3).
* At turn start (``begin_turn``): the per-turn Autonomy_Policy snapshot, the Work_Verifier
  snapshot, and the ``max_turn_min`` watcher (Req 11.1, 25.7, 25.10).
* While the turn runs (``observe``, ``handle_permission_request``, ``on_answered``): tool calls
  and decisions are tracked; every PERMISSION_REQUEST goes through the trusted-tools check, the
  Autonomy_Policy and the Permission_Bridge (Req 3.2, 9, 25.6).
* At turn end (``end_turn``): Work_Diff, ungated detection, the classification lines of the
  Turn_Record, usage for the Budget_Guard and the RUN_FINISHED or RUN_NEEDS_YOU notice
  (Req 10, 18.1, 25.8, 25.9, 25.13).

Notices go to the session's sink as BACKEND_ERROR events ``{"code", "message"}``, the same
form the Kiro backend uses, with fixed texts that never contain agent text (Req 20.2).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import logging
import os
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

from capme.agent import ungated as ung
from capme.agent.autonomy import (
    PolicyDecision,
    PolicySnapshot,
    decide,
    glob_matches,
    render_profile,
    snapshot_from_project,
)
from capme.agent.budget import KIRO_CREDITS, BudgetGuard
from capme.agent.models import ActionKind, AgentAction, AgentEventKind, PermissionOutcome, Selected
from capme.agent.permission import FsView, GlobScope, PermissionBridge, build_action, scope_hit
from capme.agent.projects import FIXED_CRITICAL_SCOPES, HostPaths, effective_scopes
from capme.agent.sessions import GatewayNotice
from capme.agent.tool_table import is_read_only, project_read_paths, trust_key
from capme.agent.work.diff import Snapshot, compute_work_diff
from capme.agent.work.diff import snapshot as take_snapshot
from capme.hitl.scopes import CriticalScope, intersects

log = logging.getLogger(__name__)

AUTONOMOUS = frozenset({"ROUTINE", "YOLO"})
WATCH_POLL_S = 1.0
DEFAULT_MAX_HOLD_MIN_ASK = 30  # Req 9.8
DEFAULT_MAX_HOLD_MIN_AUTONOMOUS = 720  # Req 25.14
MAX_FINAL_MESSAGE_CHARS = 8192
#: Surfaces that are decisions of the Autonomy_Policy itself, not Bridge approvals (Req 25.8).
_POLICY_SURFACES = frozenset({"autonomy", "trusted_tools"})
_FILE_KINDS = frozenset({"FILE_WRITE", "FILE_DELETE", "FILE_MOVE"})

# Fixed notice texts. None of them contains agent text (Req 20.2, 25.13).
TEXT_RUN_FINISHED = "The agent run finished."
TEXT_RUN_NEEDS_YOU = "The agent run needs you."
TEXT_TURN_TIME_LIMIT = "The turn exceeded the Project's turn time limit and was cancelled."
TEXT_UNGATED = "The agent changed something without an approval."
TEXT_UNGATED_HOLD = "A session with an unresolved ungated action accepts no new prompt."
TEXT_UNGATED_CHECK_FAILED = "The ungated action check could not run for the last turn."

NoticeHook = Callable[[str, str, str], Awaitable[None] | None]


class OsFs:
    """The real filesystem as the Permission_Bridge's ``FsView``."""

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def exists(self, path: str) -> bool:
        return os.path.exists(path)

    def is_file(self, path: str) -> bool:
        return os.path.isfile(path)

    def read_bytes(self, path: str) -> bytes:
        with open(path, "rb") as handle:
            return handle.read(1024 * 1024 + 1)


class UngatedPort(Protocol):
    """Where Ungated_Actions are kept (the Continuity_Ledger in production)."""

    async def record(self, agent_session_id: str, item: ung.UngatedRecord, headline: str) -> None: ...

    async def unresolved(self, agent_session_id: str) -> int:
        """Number of PINNED_UNRESOLVED UNGATED_ACTION entries of the session."""
        ...


@dataclass(frozen=True)
class RequestContext:
    """What the engine proposal gate needs about the request being handled."""

    session_id: str
    request_id: Any
    action: AgentAction
    tool_call_id: str | None
    scopes: tuple[CriticalScope, ...] = ()


#: Set while ``PermissionBridge.handle_request`` runs, so ``submit`` knows whose proposal it is.
REQUEST_CONTEXT: contextvars.ContextVar[RequestContext | None] = contextvars.ContextVar(
    "agent_request_context", default=None
)


@dataclass
class TurnGuard:
    """State of one running turn (``runtime.guard``)."""

    project: Any
    policy: PolicySnapshot | None
    profile_sha256: str
    backend: str
    started: float
    last_tick: float
    snapshot: Snapshot | None = None
    waiting_total: float = 0.0
    status_waiting: bool = False
    tool_calls: dict[str, dict[str, Any]] = field(default_factory=dict)
    requests: dict[Any, tuple[str | None, AgentAction]] = field(default_factory=dict)
    decisions: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    usage: dict[str, Any] = field(default_factory=dict)
    watcher: asyncio.Task[None] | None = None
    limit_hit: bool = False
    #: Set by ``_detect`` for the turn-end hook: the Work_Diff entries and the Ungated records.
    work_diff: list[dict[str, str]] = field(default_factory=list)
    work_diff_available: bool = False
    ungated: list[Any] = field(default_factory=list)


class _TurnPolicy:
    """The turn's Autonomy_Policy in the shape ``detect_ungated_actions`` takes."""

    def __init__(self, snapshot: PolicySnapshot, root: Path, fs: FsView) -> None:
        self._snapshot, self._root, self._fs = snapshot, root, fs

    def decide(self, call: Mapping[str, Any]) -> PolicyDecision:
        return decide(self._snapshot, build_action({"tool_call": dict(call)}, self._root, self._fs))


class _AskPolicy:
    """Used at ASK, where the detector never consults the policy; answers ASK if it does."""

    def decide(self, call: Mapping[str, Any]) -> str:
        return "ASK"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _autonomy(project: Any) -> str:
    return str(getattr(project, "autonomy", "ASK"))


def _own_critical_scopes(project: Any) -> list[str]:
    return [s for s in (getattr(project, "critical_scopes", None) or ()) if not s.startswith("!")]


def project_view(project: Any, on_ungated: str = "suspend") -> dict[str, Any]:
    """The ``project`` argument of ``detect_ungated_actions``.

    ``on_ungated`` is the ``[agent] on_ungated`` setting; a Project that carries its own value wins.
    """
    return {
        "autonomy": _autonomy(project),
        "diff_ignore": list(getattr(project, "diff_ignore", None) or ()),
        "critical_scopes": _own_critical_scopes(project),
        "on_ungated": getattr(project, "on_ungated", None) or on_ungated,
    }


def _targets_of(action: AgentAction) -> list[str]:
    """Root-relative targets of a file action (``outside:<abs>`` for a path outside the root)."""
    return [part.strip() for part in action.target_scope.split(" -> ") if part.strip()]


def critical_scopes_of(project: Any, host: HostPaths | None) -> tuple[CriticalScope, ...]:
    """The Project's effective Critical_Scopes (Req 1.5, 9.5).

    Subtree patterns (``.git/**``, ``outside:/**``) are engine scopes. Patterns that start with a
    wildcard (``**/.env*``) are ``GlobScope`` objects, because the engine's ``intersects`` would
    match every path against them.
    """
    if host is not None:
        patterns = effective_scopes(project, host)
    else:
        own = [s for s in (getattr(project, "critical_scopes", None) or ()) if not s.startswith("!")]
        patterns = (*FIXED_CRITICAL_SCOPES, *own)
    out: list[CriticalScope] = []
    for pattern in patterns:
        if not pattern:
            continue
        scope: CriticalScope
        if "*" in pattern.split("/", 1)[0]:
            scope = GlobScope(pattern)
        else:
            try:
                scope = CriticalScope(pattern)
            except ValueError:
                scope = GlobScope(pattern)  # not a comparable path: still matched as a glob
        out.append(scope)
    return tuple(out)


def parts_hit(target_scope: str, scopes: Sequence[CriticalScope]) -> bool:
    """True when any path of an action, a move's two paths separately, hits a scope.

    ``outside:<abs>`` paths are compared too, so a move out of the Project_Root is HIGH_CRITICAL.
    A target that cannot be compared fails closed.
    """
    for part in target_scope.split(" -> "):
        part = part.strip()
        if not part.startswith("outside:"):
            part = part.replace("//", "/").strip("/")
        if not part:
            continue
        for scope in scopes:
            if isinstance(scope, GlobScope):
                if glob_matches(part, scope.pattern):
                    return True
                continue
            try:
                if intersects(scope, part):
                    return True
            except ValueError:
                return True
    return False


class AgentOrchestrator:
    def __init__(
        self,
        *,
        host: HostPaths | None = None,
        budget: BudgetGuard | None = None,
        projects: Callable[[str], Awaitable[Any]] | None = None,
        ungated_port: UngatedPort | None = None,
        notice_hook: NoticeHook | None = None,
        fs: FsView | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        poll_s: float = WATCH_POLL_S,
        work_diff: bool = True,
        on_ungated: str = "suspend",
    ) -> None:
        #: ``[agent] on_ungated``: "suspend" holds a session after an Ungated_Action (Req 10.4), "alert" records it and goes on (10.5).
        self._on_ungated = on_ungated
        self._host = host
        self._budget = budget
        self._projects = projects
        self._ungated = ungated_port
        self._notice_hook = notice_hook
        self._fs: FsView = fs if fs is not None else OsFs()
        self._clock = clock
        self._sleep = sleep
        self._poll_s = poll_s
        self._work_diff = work_diff
        self.bridge: PermissionBridge | None = None
        self.gateway: Any = None
        #: Awaited at turn end after the Work_Diff and ungated detection: ``(runtime, guard, stop)``.
        self.turn_hook: Callable[[Any, TurnGuard, str], Awaitable[None]] | None = None
        #: Awaited once the turn's record is stored: ``(runtime, turn_index)``.
        self.stored_hook: Callable[[Any, int], Awaitable[None]] | None = None
        #: Starts the Project's Check_Commands in the background; it must return at once (Req 28.2).
        self.check_after_turn: Callable[[Any, TurnGuard, str], None] | None = None

    # ------------------------------------------------------------------ notices

    async def notice(self, runtime: Any, code: str, text: str) -> None:
        turn = getattr(runtime, "turn", None)
        index = turn.record.turn_index if turn is not None else 0
        with contextlib.suppress(Exception):
            await runtime.sink.emit(
                index, AgentEventKind.BACKEND_ERROR, {"code": code, "message": text}, _now_ms()
            )
        await self._hook(runtime.record.agent_session_id, code, text)

    async def notice_for(self, session_id: str, code: str, text: str) -> None:
        """``PermissionBridge.session_notice`` target."""
        runtime = self._runtime(session_id)
        if runtime is None:
            await self._hook(session_id, code, text)
            return
        await self.notice(runtime, code, text)

    async def _hook(self, session_id: str, code: str, text: str) -> None:
        if self._notice_hook is None:
            return
        try:
            result = self._notice_hook(session_id, code, text)
            if result is not None:
                await result
        except Exception:
            log.exception("notice hook failed for %s", code)

    def _runtime(self, session_id: str) -> Any:
        runtimes = getattr(self.gateway, "_runtimes", {})
        return runtimes.get(str(session_id))

    # ------------------------------------------------------------------ before a prompt

    async def refresh_project(self, runtime: Any) -> None:
        """Read the Project again; refuse the prompt when that is not possible (fail closed)."""
        if self._projects is None:
            return
        try:
            fresh = await self._projects(runtime.record.project_id)
        except Exception as exc:
            log.warning("project %s could not be read: %s", runtime.record.project_id, type(exc).__name__)
            raise GatewayNotice("PROJECT_UNAVAILABLE", "the Project could not be read") from exc
        runtime.project = fresh
        update = getattr(self.gateway_backend, "update_project", None)
        if callable(update) and runtime.started is not None:
            await update(runtime.started, fresh)

    @property
    def gateway_backend(self) -> Any:
        return getattr(self.gateway, "_backend", None)

    async def check_prompt(self, runtime: Any) -> None:
        """Req 18.3 and 10.4: raise ``GatewayNotice`` when no prompt may be sent."""
        project = runtime.project
        if self._budget is not None:
            decision = self._budget.may_prompt(project, runtime.record.backend)
            if not decision.allowed:
                raise GatewayNotice(decision.code or "BUDGET_EXHAUSTED", decision.message)
        if self._ungated is not None and ung.should_suspend(project_view(project, self._on_ungated)):
            if await self._ungated.unresolved(runtime.record.agent_session_id) > 0:
                raise GatewayNotice("UNGATED_HOLD", TEXT_UNGATED_HOLD)

    # ------------------------------------------------------------------ turn start

    async def begin_turn(self, runtime: Any) -> None:
        project = runtime.project
        autonomy = _autonomy(project)
        policy: PolicySnapshot | None = None
        digest = ""
        if self._host is not None:
            try:
                policy = snapshot_from_project(project, self._host)
                if autonomy in AUTONOMOUS:
                    digest = render_profile(policy)[1]
            except Exception:
                log.exception("no policy snapshot for %s", runtime.record.agent_session_id)
                policy = None
        snap: Snapshot | None = None
        if self._work_diff:
            try:
                snap = await asyncio.to_thread(take_snapshot, project.root)
            except Exception:
                log.exception("work snapshot failed for %s", runtime.record.agent_session_id)
        now = self._clock()
        guard = TurnGuard(
            project=project,
            policy=policy,
            profile_sha256=digest,
            backend=runtime.record.backend,
            started=now,
            last_tick=now,
            snapshot=snap,
        )
        runtime.guard = guard
        if autonomy in AUTONOMOUS:
            guard.watcher = asyncio.get_running_loop().create_task(self._watch(runtime, guard))

    async def _watch(self, runtime: Any, guard: TurnGuard) -> None:
        """Req 25.10: cancel a turn longer than ``max_turn_min``, minus time spent waiting on the user."""
        limit_min = int(getattr(guard.project, "effective_max_turn_min", None) or 120)
        while True:
            await self._sleep(self._poll_s)
            now = self._clock()
            if self._waiting(runtime, guard):
                guard.waiting_total += now - guard.last_tick
            guard.last_tick = now
            if ung.turn_time_exceeded(
                autonomy=_autonomy(guard.project),
                elapsed_s=now - guard.started,
                waiting_on_user_s=guard.waiting_total,
                max_turn_min=limit_min,
            ):
                guard.limit_hit = True
                await self.notice(runtime, ung.TURN_TIME_LIMIT, TEXT_TURN_TIME_LIMIT)
                with contextlib.suppress(Exception):
                    await self.gateway.cancel(runtime.record.agent_session_id)
                return

    @staticmethod
    def _waiting(runtime: Any, guard: TurnGuard) -> bool:
        return guard.status_waiting or bool(runtime.pending_permissions)

    # ------------------------------------------------------------------ while the turn runs

    def observe(self, runtime: Any, kind: AgentEventKind, payload: dict[str, Any]) -> None:
        guard: TurnGuard | None = runtime.guard
        if guard is None:
            return
        if kind in (AgentEventKind.TOOL_CALL, AgentEventKind.TOOL_CALL_UPDATE):
            call_id = payload.get("toolCallId")
            if not isinstance(call_id, str) or not call_id:
                return
            call = guard.tool_calls.setdefault(call_id, {"tool_call_id": call_id})
            for source, name in (
                ("kind", "kind"),
                ("status", "status"),
                ("title", "title"),
                ("rawInput", "raw_input"),
                ("locations", "locations"),
            ):
                if payload.get(source) is not None:
                    call[name] = payload[source]
        elif kind is AgentEventKind.MESSAGE_CHUNK:
            text = payload.get("text")
            if isinstance(text, str):
                guard.message = (guard.message + text)[-MAX_FINAL_MESSAGE_CHARS:]
        elif kind is AgentEventKind.STATUS:
            guard.status_waiting = payload.get("status") == "WAITING_ON_USER"
        elif kind is AgentEventKind.USAGE:
            for key in ("credits", "input_tokens", "output_tokens"):
                if payload.get(key) is not None:
                    guard.usage[key] = payload[key]

    def _request_policy(self, runtime: Any) -> tuple[PolicySnapshot | None, str]:
        guard: TurnGuard | None = runtime.guard
        if guard is None or guard.policy is None or str(guard.policy.autonomy) not in AUTONOMOUS:
            return None, ""
        policy = guard.policy
        if self._budget is not None and self._budget.exhausted(guard.project, guard.backend):
            policy = replace(policy, budget_exhausted=True)  # a Hard_Stop (Req 25.4)
        return policy, guard.profile_sha256

    @staticmethod
    def _max_hold_s(project: Any) -> float:
        autonomous = _autonomy(project) in AUTONOMOUS
        default = DEFAULT_MAX_HOLD_MIN_AUTONOMOUS if autonomous else DEFAULT_MAX_HOLD_MIN_ASK
        minutes = getattr(project, "max_hold_min", None) or default
        return float(minutes) * 60.0

    async def handle_permission_request(self, runtime: Any, payload: dict[str, Any]) -> None:
        """Route one PERMISSION_REQUEST. Any failure answers ``reject_once``: it never allows."""
        session_id = runtime.record.agent_session_id
        request_id = payload.get("request_id")
        try:
            project = runtime.project
            tool_call = self._with_known_call(runtime.guard, payload.get("tool_call") or {})
            request = {"tool_call": tool_call, "_meta": payload.get("_meta"), "options": payload.get("options")}
            root = Path(project.root)
            action = build_action(request, root, self._fs)
            log.info(
                "permission request %s of %s [%s, autonomy %s]: tool kind %s -> %s",
                request_id, session_id[:8], getattr(project, "name", "?"), _autonomy(project),
                tool_call.get("kind") if isinstance(tool_call, Mapping) else None, action.action_kind,
            )
            call_id = tool_call.get("toolCallId") if isinstance(tool_call, Mapping) else None
            call_id = call_id if isinstance(call_id, str) else None
            guard: TurnGuard | None = runtime.guard
            if guard is not None:
                guard.requests[request_id] = (call_id, action)
            await self._log_received(runtime, session_id, request_id, call_id)

            key = trust_key({"toolCall": tool_call, "_meta": payload.get("_meta")})
            if key is not None and key in (getattr(project, "trusted_tools", None) or ()) and is_read_only(key):
                # Req 3.2: no HITL_Proposal; the table is checked again here, not only at save.
                await self._answer_auto(session_id, request_id, "trusted_tools")
                return

            if self._is_project_read(project, request, root):
                # Looking at the project (list a folder, read a file, search) changes nothing and is not a decision.
                log.info("permission request %s of %s: read inside the project, allowed", request_id, session_id)
                await self._answer_auto(session_id, request_id, "project_read")
                return

            if self.bridge is None:
                raise RuntimeError("no Permission_Bridge is attached")
            policy, digest = self._request_policy(runtime)
            token = REQUEST_CONTEXT.set(
                RequestContext(
                    session_id, request_id, action, call_id, critical_scopes_of(project, self._host)
                )
            )
            try:
                await self.bridge.handle_request(
                    session_id,
                    request_id,
                    request,
                    root,
                    self._fs,
                    policy=policy,
                    profile_hash=digest,
                    max_hold_s=self._max_hold_s(project),
                )
            finally:
                REQUEST_CONTEXT.reset(token)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("permission request %r of %s failed; rejecting it", request_id, session_id)
            await self._reject(session_id, request_id)

    def _is_project_read(self, project: Any, request: Mapping[str, Any], root: Path) -> bool:
        """A kiro ``read`` or ``search`` whose every path is inside the project and clear of every Critical_Scope.

        Fail-closed: a path outside the project, a Critical_Scope (``.git``, ``.env``, keys, secrets, the
        project's own), or anything that is not a plain read still goes to the permission bridge.
        """
        paths = project_read_paths(request)
        if paths is None:
            return False
        scopes = critical_scopes_of(project, self._host)
        for path in paths or ["."]:
            absolute = os.path.normpath(self._fs.realpath(path if os.path.isabs(path) else os.path.join(str(root), path)))
            base = os.path.normpath(self._fs.realpath(str(root)))
            if absolute != base and not absolute.startswith(base.rstrip("/") + "/"):
                return False
            relative = os.path.relpath(absolute, base)
            probe = AgentAction(
                action_kind=ActionKind.FILE_WRITE, target_resource=absolute, target_scope=relative,
                state_before=None, state_after=None,
            )
            if scope_hit(probe, scopes):
                return False
        return True

    @staticmethod
    def _with_known_call(guard: TurnGuard | None, tool_call: Any) -> Any:
        """Fill the empty fields of a request's tool call from the turn's earlier TOOL_CALL events.

        kiro-cli sends ``kind``, ``rawInput`` and ``locations`` with the ``tool_call`` update that
        comes before ``session/request_permission``; the request itself carries only the id and the
        title. Fields the request does carry are kept.
        """
        if guard is None or not isinstance(tool_call, Mapping):
            return tool_call
        call_id = tool_call.get("toolCallId")
        known = guard.tool_calls.get(call_id) if isinstance(call_id, str) else None
        if not known:
            return tool_call
        merged = dict(tool_call)
        for target, source in (
            ("kind", "kind"),
            ("rawInput", "raw_input"),
            ("locations", "locations"),
            ("title", "title"),
        ):
            if merged.get(target) is None and known.get(source) is not None:
                merged[target] = known[source]
        return merged

    async def _log_received(self, runtime: Any, session_id: str, request_id: Any, call_id: str | None) -> None:
        """Store the RECEIVED row of a request (Req 28.1). A failure is logged and the request goes on."""
        requests = getattr(self.bridge, "requests", None)
        if requests is None:
            return
        record = getattr(getattr(runtime, "turn", None), "record", None)
        index = getattr(record, "turn_index", 0)
        try:
            await requests.received(session_id, request_id, int(index) if isinstance(index, int) else 0, call_id)
        except Exception:
            log.exception("could not log permission request %r of %s", request_id, session_id)

    async def _answer_auto(self, session_id: str, request_id: Any, surface: str) -> None:
        """Answer ``allow_once`` for a request CAPME allows by itself, after its row says ALLOWED.

        The row is written first, as for every other answer (Req 28.1). If that write fails, the
        exception reaches ``handle_permission_request``, which rejects the request (Req 19.5).
        """
        requests = getattr(self.bridge, "requests", None)
        if requests is not None:
            await requests.answered(session_id, request_id, "ALLOWED", "allow_once")
        await self.gateway.answer_permission(
            session_id, request_id, Selected(option_kind="allow_once"), proposal_id=None, surface=surface
        )
        if requests is not None:
            requests.finish(session_id, request_id)

    async def _reject(self, session_id: str, request_id: Any) -> None:
        if self.bridge is not None and await self.bridge.reject(session_id, request_id):
            return
        requests = getattr(self.bridge, "requests", None)
        if requests is not None:
            with contextlib.suppress(Exception):
                await requests.answered(session_id, request_id, "REJECTED", "reject_once", overwrite=True)
            requests.finish(session_id, request_id)
        with contextlib.suppress(Exception):
            await self.gateway.answer_permission(
                session_id, request_id, Selected(option_kind="reject_once"), surface="permission_bridge"
            )

    def on_answered(self, runtime: Any, request_id: Any, outcome: PermissionOutcome, surface: str) -> None:
        """Remember the allow_once answers of the turn, as the decisions ungated detection reads."""
        guard: TurnGuard | None = runtime.guard
        if guard is None or request_id not in guard.requests:
            return
        if not isinstance(outcome, Selected) or outcome.option_kind != "allow_once":
            return
        if surface in _POLICY_SURFACES:
            return  # a Policy_Allowed call is classified by re-evaluation (Req 25.8)
        call_id, action = guard.requests[request_id]
        kind = str(getattr(action.action_kind, "value", action.action_kind))
        targets = _targets_of(action) if kind in _FILE_KINDS else [action.target_resource]
        for target in targets:
            guard.decisions.append(
                {
                    "tool_call_id": call_id,
                    "decision": "ALLOWED",
                    "action_kind": kind,
                    "target": target,
                }
            )

    async def cancel_request(self, runtime: Any, request_id: Any, *, process_alive: bool = True) -> bool:
        """Req 9.9 through the bridge. False when the bridge has no open entry for the request."""
        bridge = self.bridge
        session_id = runtime.record.agent_session_id
        if bridge is None or not bridge.is_open(session_id, request_id):
            return False
        await bridge.cancel(session_id, request_id, process_alive=process_alive)
        return True

    async def forget_session(self, runtime: Any) -> None:
        """The session's child is gone: drop the bridge's per-process request state."""
        bridge = self.bridge
        if bridge is not None:
            await bridge.forget_session(runtime.record.agent_session_id)

    # ------------------------------------------------------------------ turn end

    async def end_turn(self, runtime: Any, default_stop: str) -> None:
        guard: TurnGuard | None = runtime.guard
        if guard is None:
            return
        runtime.guard = None
        watcher, guard.watcher = guard.watcher, None
        if watcher is not None and watcher is not asyncio.current_task():
            watcher.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await watcher
        turn = getattr(runtime, "turn", None)
        stop = (getattr(turn, "stop_reason", None) if turn is not None else None) or default_stop
        try:
            await self._detect(runtime, guard)
        except Exception:
            log.exception("ungated detection failed for %s", runtime.record.agent_session_id)
            await self.notice(runtime, "UNGATED_CHECK_FAILED", TEXT_UNGATED_CHECK_FAILED)
        self._feed_usage(guard)
        if self.turn_hook is not None:
            try:
                await self.turn_hook(runtime, guard, stop)
            except Exception:
                log.exception("turn hook failed for %s", runtime.record.agent_session_id)
        if self.check_after_turn is not None:
            try:
                self.check_after_turn(runtime, guard, stop)
            except Exception:
                log.exception("could not start the checks of %s", runtime.record.agent_session_id)
        if stop not in ("BACKEND_CRASHED", "BACKEND_ERROR"):
            notice = ung.turn_end_notice(
                autonomy=_autonomy(guard.project),
                stop_reason=stop,
                queue_empty=not runtime.queue,
                final_message=guard.message,
            )
            if notice is not None:
                text = TEXT_RUN_NEEDS_YOU if notice["code"] == ung.RUN_NEEDS_YOU else TEXT_RUN_FINISHED
                await self.notice(runtime, notice["code"], text)

    async def turn_stored(self, runtime: Any, turn_index: int) -> None:
        """The turn's record is in L3 and registered as a source."""
        if self.stored_hook is None:
            return
        try:
            await self.stored_hook(runtime, turn_index)
        except Exception:
            log.exception("stored hook failed for %s", runtime.record.agent_session_id)

    async def _detect(self, runtime: Any, guard: TurnGuard) -> None:
        project = guard.project
        root = Path(project.root)
        work_diff: list[dict[str, str]] = []
        if guard.snapshot is not None:
            diff = await asyncio.to_thread(compute_work_diff, guard.snapshot)
            if diff.available:
                work_diff = [{"path": c.path, "change": c.kind} for c in diff.changes]
            guard.work_diff_available = bool(diff.available)
            guard.work_diff = work_diff
        calls: list[dict[str, Any]] = []
        for call in guard.tool_calls.values():
            final = dict(call)
            if str(final.get("kind")) in ung.MUTATING_KINDS and str(final.get("status")) == "completed":
                final["target"] = self._call_target(final, root)
            calls.append(final)
        policy: Any
        if guard.policy is not None and _autonomy(project) in AUTONOMOUS:
            policy = _TurnPolicy(guard.policy, root, self._fs)
        else:
            policy = _AskPolicy()
        result = ung.detect_ungated_actions(
            tool_calls=calls,
            decisions=guard.decisions,
            work_diff=work_diff,
            project=project_view(project, self._on_ungated),
            policy=policy,
        )
        guard.ungated = list(result.ungated)
        recorder = getattr(self.gateway, "_recorder", None)
        if recorder is not None and result.classifications:
            recorder.record_classifications(
                runtime, [(c.tool_call_id, c.classification) for c in result.classifications]
            )
        for item in result.ungated:
            await self._record_ungated(runtime, guard, item)

    def _call_target(self, call: Mapping[str, Any], root: Path) -> str:
        action = build_action({"tool_call": dict(call)}, root, self._fs)
        if str(action.action_kind) in _FILE_KINDS:
            targets = _targets_of(action)
            return targets[-1] if targets else action.target_resource
        return action.target_resource

    async def _record_ungated(self, runtime: Any, guard: TurnGuard, item: ung.UngatedRecord) -> None:
        if isinstance(item, ung.ToolCallUngated):
            kind = str(guard.tool_calls.get(item.tool_call_id, {}).get("kind", "tool"))
            headline = f"Unapproved {kind} tool call" if item.reason == "UNGATED" else f"Hard stop reached by a {kind} tool call"
        else:
            headline = f"Unapproved change: {item.path}"[:200]
        if self._ungated is not None:
            await self._ungated.record(runtime.record.agent_session_id, item, headline)
        await self.notice(runtime, item.notice_code, TEXT_UNGATED)

    def _feed_usage(self, guard: TurnGuard) -> None:
        """Req 18.1: Kiro credits of the turn, once per turn, to the Budget_Guard."""
        credits = guard.usage.get("credits")
        if self._budget is None or guard.backend.lower() != "kiro":
            return
        if isinstance(credits, bool) or not isinstance(credits, (int, float)) or credits <= 0:
            return
        try:
            self._budget.record_usage(
                str(getattr(guard.project, "project_id", "")), KIRO_CREDITS, credits, project=guard.project
            )
        except Exception:
            log.exception("could not record usage")
