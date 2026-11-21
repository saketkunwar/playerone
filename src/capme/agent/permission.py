"""Permission_Bridge (capme-agent-frontend component A6; Req 9, 19.5, 19.7, 25.6, 25.7, 25.14).

Pure functions build the Agent_Action, the HITL_Proposal and the rationale from the tool call
only. No model is called and no agent message text is read (Req 9.1, 20.2). ``PermissionBridge``
holds the request state machine: at most one answer per request, ``allow_once`` only after the
Mutation_Risk_Gate executed the proposal, and a decision recorded before the answer is sent.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import logging
import os
import shlex
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from capme.agent.autonomy import (
    Decision,
    PolicySnapshot,
    decide,
    glob_matches,
    shell_file_effects,
)
from capme.agent.models import ActionKind, AgentAction, Cancelled, Selected
from capme.agent.permission_log import state_of_option
from capme.csp.models import HitlProposal, RiskTier
from capme.hitl.executor import ExecutionResult
from capme.hitl.scopes import CriticalScope, intersects

__all__ = [
    "ActionKind",
    "GlobScope",
    "AgentPermissionExecutor",
    "ApprovalView",
    "OptionKind",
    "PermissionBridge",
    "RiskTier",
    "agent_floor",
    "approval_view",
    "build_action",
    "build_proposal",
    "clip300",
    "proposal_digest",
    "rationale",
    "resolve_option",
    "select_option",
]

AGENT_PREFIX = "agent:"
MAX_STATE_BYTES = 1024 * 1024  # Req 9.3
log = logging.getLogger(__name__)

ABSENT = "ABSENT"
_AUTONOMOUS = frozenset({"ROUTINE", "YOLO"})
_MEDIUM_FLOOR = frozenset(
    {
        ActionKind.FILE_DELETE,
        ActionKind.FILE_MOVE,
        ActionKind.COMMAND_EXEC,
        ActionKind.NETWORK,
        ActionKind.MCP_TOOL,
    }
)


class OptionKind(StrEnum):
    ALLOW_ONCE = "allow_once"
    REJECT_ONCE = "reject_once"


class FsView(Protocol):
    def realpath(self, path: str) -> str: ...
    def exists(self, path: str) -> bool: ...
    def is_file(self, path: str) -> bool: ...
    def read_bytes(self, path: str) -> bytes: ...


# ----- request access (ACP dicts or attribute objects; camelCase or snake_case) -----


def _get(obj: Any, *names: str) -> Any:
    for name in names:
        if isinstance(obj, Mapping):
            if name in obj:
                return obj[name]
        elif hasattr(obj, name):
            return getattr(obj, name)
    return None


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _str(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None


def _first(raw: Mapping[str, Any], *names: str) -> str | None:
    for name in names:
        found = _str(raw.get(name))
        if found is not None:
            return found
    return None


def _mcp_identity(request: Any, tool_call: Any) -> tuple[str, str] | None:
    kiro: dict[str, Any] = {}
    for meta in (_get(request, "_meta"), _get(tool_call, "_meta")):
        kiro.update(_mapping(_mapping(meta).get("kiro")))
    identity = _mapping(_mapping(kiro.get("mcpTool")).get("identity"))
    server, tool = _str(identity.get("serverName")), _str(identity.get("toolName"))
    return (server, tool) if server and tool else None


def _locations(tool_call: Any) -> list[str]:
    out: list[str] = []
    for loc in _get(tool_call, "locations") or []:
        path = _str(_get(loc, "path"))
        if path:
            out.append(path)
    return out


# ----- Agent_Action (Req 9.1 to 9.3) -----


def _absolute(path: str, root: Path, fs: FsView) -> str:
    joined = path if os.path.isabs(path) else os.path.join(str(root), path)
    return os.path.normpath(fs.realpath(os.path.normpath(joined)))


def _scope(absolute: str, root: Path, fs: FsView) -> str:
    base = os.path.normpath(fs.realpath(str(root)))
    if absolute == base or absolute.startswith(base.rstrip("/") + "/"):
        rel = os.path.relpath(absolute, base)
        return rel
    return f"outside:{absolute}"


def _file_state(path: str, fs: FsView) -> Any:
    try:
        if not fs.exists(path) or not fs.is_file(path):
            return ABSENT
        data = fs.read_bytes(path)
    except OSError:
        return ABSENT
    return {
        "sha256": hashlib.sha256(data).hexdigest(),
        "content": data[:MAX_STATE_BYTES].decode("utf-8", errors="replace"),
    }


def _other(note: str) -> AgentAction:
    return AgentAction(
        action_kind=ActionKind.OTHER,
        target_resource=note,
        target_scope="other",
        state_before=None,
        state_after=None,
    )


def _proposed_content(raw: Mapping[str, Any]) -> Any:
    for name in ("text", "content", "new_text", "newText", "new_str", "newStr", "file_text"):
        value = raw.get(name)
        if isinstance(value, str):
            return value
    return None


def _meta_command(request: Any, tool_call: Any) -> str | None:
    for meta in (_get(tool_call, "_meta"), _get(request, "_meta")):
        found = _str(_mapping(_mapping(meta).get("kiro")).get("command"))
        if found is not None:
            return found
    return None


def build_action(request: Any, root: Path, fs: FsView) -> AgentAction:
    """Deterministic Agent_Action from the tool call; unknown or incomplete data is OTHER."""
    tool_call = _get(request, "tool_call", "toolCall")
    raw = _mapping(_get(tool_call, "raw_input", "rawInput"))
    kind = _get(tool_call, "kind")
    kind = kind.lower() if isinstance(kind, str) else ""
    locations = _locations(tool_call)

    mcp = _mcp_identity(request, tool_call)
    if mcp is not None:
        server, tool = mcp
        return AgentAction(
            action_kind=ActionKind.MCP_TOOL,
            target_resource=f"@{server}/{tool}",
            target_scope=f"mcp/{server.replace('/', '_')}/{tool.replace('/', '_')}",
            state_before=None,
            state_after=json.dumps(raw, sort_keys=True, default=str),
        )

    if kind in {"edit", "delete"}:
        path = _first(raw, "path", "file_path", "filePath") or (locations[0] if locations else None)
        if path is None:
            return _other(f"incomplete {kind} request")
        absolute = _absolute(path, root, fs)
        if kind == "delete":
            return AgentAction(
                action_kind=ActionKind.FILE_DELETE,
                target_resource=absolute,
                target_scope=_scope(absolute, root, fs),
                state_before=_file_state(absolute, fs),
                state_after=ABSENT,
            )
        return AgentAction(
            action_kind=ActionKind.FILE_WRITE,
            target_resource=absolute,
            target_scope=_scope(absolute, root, fs),
            state_before=_file_state(absolute, fs),
            state_after=_proposed_content(raw),
        )

    if kind == "move":
        src = _first(raw, "src", "source", "from", "old_path", "oldPath")
        dst = _first(raw, "dst", "destination", "to", "new_path", "newPath")
        if src is None or dst is None:
            return _other("incomplete move request")
        a_src, a_dst = _absolute(src, root, fs), _absolute(dst, root, fs)
        return AgentAction(
            action_kind=ActionKind.FILE_MOVE,
            target_resource=f"{a_src} -> {a_dst}",
            target_scope=f"{_scope(a_src, root, fs)} -> {_scope(a_dst, root, fs)}",
            state_before=_file_state(a_src, fs),
            state_after=a_dst,
        )

    if kind == "execute":
        command = _first(raw, "command", "cmd") or _meta_command(request, tool_call)
        if command is None:
            return _other("incomplete execute request")
        args = raw.get("args")
        argv = [command, *[str(a) for a in args]] if isinstance(args, list) else [command]
        line = shlex.join(argv) if isinstance(args, list) else command
        cwd = _absolute(_first(raw, "cwd", "working_directory", "workingDirectory") or str(root), root, fs)
        scope = _scope(cwd, root, fs)
        try:
            effects = shell_file_effects(line, cwd, fs.realpath)
        except ValueError:
            effects = None  # unparsable: the policy asks, the gate sees a plain command
        if effects is not None:
            if effects.simple_delete is not None:  # kiro-cli 3.3.0 sends a delete as ``rm``
                path = effects.simple_delete
                return AgentAction(
                    action_kind=ActionKind.FILE_DELETE,
                    target_resource=path,
                    target_scope=_scope(path, root, fs),
                    state_before=_file_state(path, fs),
                    state_after=ABSENT,
                )
            if effects.simple_move is not None:
                a_src, a_dst = effects.simple_move
                return AgentAction(
                    action_kind=ActionKind.FILE_MOVE,
                    target_resource=f"{a_src} -> {a_dst}",
                    target_scope=f"{_scope(a_src, root, fs)} -> {_scope(a_dst, root, fs)}",
                    state_before=_file_state(a_src, fs),
                    state_after=a_dst,
                )
            if effects.touched:
                scope = " -> ".join([scope, *(_scope(path, root, fs) for path in effects.touched)])
        return AgentAction(
            action_kind=ActionKind.COMMAND_EXEC,
            target_resource=line,
            target_scope=scope,
            state_before=None,
            state_after={"command": line, "cwd": cwd},
        )

    if kind == "fetch":
        url = _first(raw, "url", "uri")
        if url is None:
            return _other("incomplete fetch request")
        method = (_first(raw, "method") or "GET").upper()
        host = url.split("://", 1)[-1].split("/", 1)[0].replace("/", "_") or "unknown"
        return AgentAction(
            action_kind=ActionKind.NETWORK,
            target_resource=url,
            target_scope=f"network/{host}",
            state_before=None,
            state_after={"url": url, "method": method},
        )

    if kind in {"read", "search"}:
        # Reads inside the project never reach here (the orchestrator allows them). A read that does is of something
        # outside the project or protected: still OTHER (fail-closed, HIGH_CRITICAL), but it says what it is.
        path = _first(raw, "path", "file_path", "filePath") or (locations[0] if locations else None)
        if path is not None:
            absolute = _absolute(path, root, fs)
            return AgentAction(
                action_kind=ActionKind.OTHER,
                target_resource=f"{kind} {absolute}",
                target_scope=_scope(absolute, root, fs),
                state_before=None,
                state_after=None,
            )

    return _other(f"unclassified tool call {kind or 'without kind'}")


# ----- risk floors (Req 9.5) -----


def agent_floor(kind: ActionKind | str, scope_hit: bool, tier: RiskTier) -> RiskTier:
    """Raise ``tier`` to the agent floor; never lower it."""
    action_kind = ActionKind(kind) if not isinstance(kind, ActionKind) else kind
    if scope_hit or action_kind is ActionKind.OTHER:
        return RiskTier.HIGH_CRITICAL
    if action_kind in _MEDIUM_FLOOR:
        return max(tier, RiskTier.MEDIUM)
    return tier


@dataclass(frozen=True)
class GlobScope(CriticalScope):
    """A Critical_Scope written as a file-name glob, for example ``**/.env*``.

    The engine's ``intersects`` treats a leading ``**`` as matching every path, so such a pattern
    cannot go through it. A GlobScope is matched with the Autonomy_Policy's glob rule instead.
    Its pattern is not checked as a path.
    """

    def __post_init__(self) -> None:
        if not self.pattern:
            raise ValueError("critical scope pattern must not be empty")


def scope_hit(action: AgentAction, scopes: Sequence[CriticalScope]) -> bool:
    """True when any path of the action intersects a Critical_Scope (a move's paths one by one)."""
    for part in action.target_scope.split(" -> "):
        if not part:
            continue
        for scope in scopes:
            if isinstance(scope, GlobScope):
                if glob_matches(part, scope.pattern):
                    return True
                continue
            if part.startswith("outside:"):
                continue
            try:
                if intersects(scope, part):
                    return True
            except ValueError:
                return True  # a scope that cannot be compared fails closed
    return False


# ----- HITL_Proposal and rationale (Req 9.4) -----


def clip300(text: str) -> str:
    return text if len(text) <= 300 else text[:299] + "\u2026"


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def proposal_digest(action: AgentAction) -> str:
    """SHA-256 over the action fields the operator approves."""
    body = _canonical(
        [
            str(action.action_kind),
            action.target_resource,
            action.target_scope,
            action.state_before,
            action.state_after,
        ]
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


_TEMPLATES: dict[ActionKind, str] = {
    ActionKind.FILE_WRITE: "The agent asks to write the file {target}.",
    ActionKind.FILE_DELETE: "The agent asks to delete the file {target}.",
    ActionKind.FILE_MOVE: "The agent asks to move {target}.",
    ActionKind.COMMAND_EXEC: "The agent asks to run the command {target} in {scope}.",
    ActionKind.NETWORK: "The agent asks to call {target}.",
    ActionKind.MCP_TOOL: "The agent asks to use the tool {target}.",
    ActionKind.OTHER: "The agent asks for an action of unknown kind: {target}.",
}


def rationale(action: AgentAction) -> str:
    """Fixed template of the Agent_Action fields; agent prose is never used."""
    text = _TEMPLATES[ActionKind(action.action_kind)].format(
        target=clip300(action.target_resource), scope=clip300(action.target_scope)
    )
    return text + f" Digest {proposal_digest(action)[:12]}."


def _state_view(value: Any) -> Any:
    if value is None or value == ABSENT:
        return value
    return {"digest": hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest(), "preview": clip300(_canonical(value))}


def build_proposal(action: AgentAction) -> HitlProposal:
    scope = action.target_scope.replace("//", "/").strip("/") or "."
    if ".." in scope.split("/"):
        scope = "other"
    return HitlProposal(
        target_resource=clip300(AGENT_PREFIX + action.target_resource)[:300],
        target_scope=scope,
        state_before=_state_view(action.state_before),
        state_after=_state_view(action.state_after),
        human_rationale=rationale(action),
    )


# ----- approval view (Req 9.12) -----


@dataclass(frozen=True)
class ApprovalView:
    action_kind: str
    lines: list[str]


def approval_view(action: AgentAction) -> ApprovalView:
    kind = ActionKind(action.action_kind)
    before, after = action.state_before, action.state_after
    if kind is ActionKind.FILE_WRITE:
        old = before["content"] if isinstance(before, Mapping) else ""
        new = after if isinstance(after, str) else _canonical(after)
        lines = list(
            difflib.unified_diff(
                str(old).splitlines(), new.splitlines(), "before", "after", lineterm=""
            )
        )
        return ApprovalView(kind.value, [action.target_resource, *lines])
    if kind in {ActionKind.FILE_DELETE, ActionKind.FILE_MOVE}:
        sha = before["sha256"] if isinstance(before, Mapping) else ABSENT
        return ApprovalView(kind.value, [action.target_resource, f"before sha256: {sha}"])
    if kind is ActionKind.COMMAND_EXEC:
        cwd = after.get("cwd", "") if isinstance(after, Mapping) else ""
        return ApprovalView(kind.value, [f"command: {action.target_resource}", f"cwd: {cwd}"])
    if kind is ActionKind.NETWORK:
        method = after.get("method", "GET") if isinstance(after, Mapping) else "GET"
        return ApprovalView(kind.value, [f"url: {action.target_resource}", f"method: {method}"])
    if kind is ActionKind.MCP_TOOL:
        return ApprovalView(kind.value, [f"tool: {action.target_resource}", f"arguments: {after}"])
    return ApprovalView(kind.value, [action.target_resource])


# ----- option resolution (Req 9.6, 9.7) -----

_EXECUTED = frozenset({"executed", "allowed", "approve", "approved", "allow"})


def resolve_option(outcome: str) -> OptionKind:
    """Executed → allow_once; anything else → reject_once. Never a persistent option."""
    return OptionKind.ALLOW_ONCE if str(outcome).lower() in _EXECUTED else OptionKind.REJECT_ONCE


def select_option(options: Any, kind: OptionKind) -> str | None:
    """Id of the offered option whose kind is exactly ``kind``, or None."""
    for option in options or []:
        if _get(option, "kind") == kind.value:
            return _str(_get(option, "optionId", "option_id"))
    return None


# ----- request state machine -----


class _State(StrEnum):
    OPEN = "OPEN"
    HELD = "HELD"
    ANSWERED = "ANSWERED"


@dataclass
class _Entry:
    session_id: str
    request_id: Any
    action: AgentAction
    proposal: HitlProposal | None
    state: _State = _State.OPEN
    held_at: float | None = None
    max_hold_s: float = 1800.0
    autonomous: bool = False
    half_sent: bool = False


Notice = Callable[[str, str], Awaitable[None] | None]


class _Gateway(Protocol):
    async def answer_permission(
        self,
        session_id: str,
        request_id: Any,
        outcome: Any,
        *,
        proposal_id: str | None = ...,
        surface: str = ...,
    ) -> None: ...


@dataclass
class PermissionBridge:
    """One bridge per backend. All callbacks are injected; none calls a model.

    ``submit(proposal, floor)`` hands the proposal to the Mutation_Risk_Gate; ``floor`` maps the
    classified tier to the final tier. ``ledger_set(proposal_id, status)`` updates the ledger.
    ``record_autonomy(session_id, request_id, decision)`` appends to the Turn_Record.
    """

    gateway: _Gateway
    notice: Notice
    submit: Callable[[HitlProposal, Callable[[RiskTier], RiskTier]], Awaitable[None]]
    ledger_set: Callable[[str, str], Awaitable[None] | None]
    record_autonomy: Callable[[str, Any, dict[str, str]], Awaitable[None] | None]
    scopes: Callable[[], Sequence[CriticalScope]]
    clock: Callable[[], float]
    pause: Callable[[str], Awaitable[None] | None] | None = None
    #: ``(session_id, code, text)``; when set, notices about one session go here, not to ``notice``.
    session_notice: Callable[[str, str, str], Awaitable[None] | None] | None = None
    #: Stores a row per request in L3 (Req 28.1). The terminal write is part of the fail-closed answer.
    requests: Any = None
    _entries: dict[tuple[str, Any], _Entry] = field(default_factory=dict)
    _by_proposal: dict[str, tuple[str, Any]] = field(default_factory=dict)
    _done: set[tuple[str, Any]] = field(default_factory=set)

    async def _call(self, fn: Callable[..., Any], *args: Any) -> None:
        result = fn(*args)
        if hasattr(result, "__await__"):
            await result

    async def _notice(self, code: str, text: str, session_id: str | None = None) -> None:
        if session_id is not None and self.session_notice is not None:
            await self._call(self.session_notice, session_id, code, text)
            return
        await self._call(self.notice, code, text)

    # --- request rows (Req 28.1) ---

    async def _bookkeep(self, method: str, *args: Any) -> None:
        """Non-terminal row updates: a failure is logged inside the log and never stops the request."""
        if self.requests is None:
            return
        try:
            await getattr(self.requests, method)(*args)
        except Exception:
            log.exception("permission request log %s failed", method)

    @staticmethod
    def _terminal_of(outcome: Any) -> tuple[str, str | None]:
        if isinstance(outcome, Cancelled):
            return "CANCELLED", None
        option = outcome.option_kind if isinstance(outcome, Selected) else None
        return state_of_option(option), option

    # --- answering: at most once, record before send ---

    async def _answer(
        self,
        entry: _Entry,
        outcome: Any,
        proposal_id: str | None = None,
        surface: str = "permission_bridge",
        state: str | None = None,
    ) -> bool:
        key = (entry.session_id, entry.request_id)
        if key in self._done:
            return False
        self._done.add(key)
        entry.state = _State.ANSWERED
        self._entries.pop(key, None)
        try:
            if self.requests is not None:
                terminal, option = self._terminal_of(outcome)
                await self.requests.answered(entry.session_id, entry.request_id, state or terminal, option)
            await self.gateway.answer_permission(
                entry.session_id, entry.request_id, outcome, proposal_id=proposal_id, surface=surface
            )
            if self.requests is not None:
                self.requests.finish(entry.session_id, entry.request_id)
        except Exception:
            # Req 19.5: no allow_once that depends on a failed write; reject, pause, notice.
            if isinstance(outcome, Selected) and outcome.option_kind == OptionKind.ALLOW_ONCE:
                try:
                    await self.gateway.answer_permission(
                        entry.session_id,
                        entry.request_id,
                        Selected(option_kind=OptionKind.REJECT_ONCE.value),
                        proposal_id=proposal_id,
                        surface=surface,
                    )
                except Exception:  # the process may be gone; nothing more can be sent
                    pass
            if self.requests is not None:
                # The row may already say ALLOWED; what was really sent is reject_once.
                try:
                    await self.requests.answered(
                        entry.session_id, entry.request_id, "REJECTED", "reject_once", overwrite=True
                    )
                except Exception:
                    log.exception("could not correct the permission request row")
                self.requests.finish(entry.session_id, entry.request_id)
            if self.pause is not None:
                await self._call(self.pause, entry.session_id)
            await self._notice(
                "AGENT_RECORD_WRITE_FAILED",
                "The permission record could not be written.",
                entry.session_id,
            )
            return False
        return True

    @staticmethod
    def _sel(kind: OptionKind) -> Selected:
        return Selected(option_kind=kind.value)

    # --- request entry ---

    async def handle_request(
        self,
        session_id: str,
        request_id: Any,
        request: Any,
        root: Path,
        fs: FsView,
        *,
        policy: PolicySnapshot | None = None,
        profile_hash: str = "",
        max_hold_s: float = 1800.0,
    ) -> None:
        key = (session_id, request_id)
        if key in self._done or key in self._entries:
            return
        action = build_action(request, root, fs)
        autonomous = policy is not None and str(policy.autonomy) in _AUTONOMOUS
        entry = _Entry(session_id, request_id, action, None, max_hold_s=max_hold_s, autonomous=autonomous)
        self._entries[key] = entry

        if policy is not None and autonomous:
            verdict = decide(policy, action)
            log.info("autonomy %s of %s: %s (%s)", request_id, session_id[:8], verdict.decision, verdict.rule)
            await self._call(
                self.record_autonomy,
                session_id,
                request_id,
                {
                    "autonomy": str(policy.autonomy),
                    "profile_sha256": profile_hash,
                    "decision": str(verdict.decision),
                    "rule": verdict.rule,
                },
            )
            if verdict.decision is Decision.DENY:
                await self._notice(
                    "HARD_STOP_BLOCKED", f"Blocked by a hard stop: {verdict.rule}.", session_id
                )
                await self._answer(entry, self._sel(OptionKind.REJECT_ONCE), surface="autonomy")
                return
            floor_tier = agent_floor(
                action.action_kind, scope_hit(action, self.scopes()), RiskTier.NONE
            )
            if verdict.decision is Decision.ALLOW:
                await self._answer(entry, self._sel(OptionKind.ALLOW_ONCE), surface="autonomy")
                return
            if policy.unlisted_action == "ALLOW" and floor_tier < RiskTier.HIGH_CRITICAL:
                await self._answer(
                    entry, self._sel(OptionKind.ALLOW_ONCE), surface="autonomy_unlisted"
                )
                return

        # The engine assigns ids to proposals inside a CSP; an agent proposal has none, so the
        # bridge gives it one. build_proposal stays a pure function of the action.
        proposal = build_proposal(action).model_copy(update={"proposal_id": uuid4()})
        entry.proposal = proposal
        await self._bookkeep("proposed", session_id, request_id, str(proposal.proposal_id))
        await self.submit(proposal, self._floor_for(action))

    def _floor_for(self, action: AgentAction) -> Callable[[RiskTier], RiskTier]:
        hit = scope_hit(action, self.scopes())
        return lambda tier: agent_floor(action.action_kind, hit, tier)

    def is_open(self, session_id: str, request_id: Any) -> bool:
        """True while the bridge holds the request and has not answered it."""
        return (session_id, request_id) in self._entries

    async def reject(self, session_id: str, request_id: Any) -> bool:
        """Answer ``reject_once`` for an open request (a failure while handling it). False if none."""
        entry = self._entries.get((session_id, request_id))
        if entry is None:
            return False
        pid = str(entry.proposal.proposal_id) if entry.proposal and entry.proposal.proposal_id else None
        return await self._answer(entry, self._sel(OptionKind.REJECT_ONCE), pid)

    def bind_proposal(self, session_id: str, request_id: Any, proposal_id: str) -> None:
        self._by_proposal[proposal_id] = (session_id, request_id)

    def _entry_for(self, proposal_id: str) -> _Entry | None:
        key = self._by_proposal.get(proposal_id)
        return self._entries.get(key) if key else None

    # --- gate outcomes ---

    async def on_executed(self, proposal_id: str) -> bool:
        entry = self._entry_for(proposal_id)
        if entry is None:
            return False
        return await self._answer(entry, self._sel(resolve_option("executed")), proposal_id)

    async def on_declined(self, proposal_id: str) -> bool:
        entry = self._entry_for(proposal_id)
        if entry is None:
            return False
        return await self._answer(entry, self._sel(resolve_option("declined")), proposal_id)

    async def on_deferred(self, proposal_id: str) -> None:
        entry = self._entry_for(proposal_id)
        if entry is None or entry.state is _State.ANSWERED:
            return
        entry.state = _State.HELD
        entry.held_at = self.clock()
        await self._bookkeep("held", entry.session_id, entry.request_id)
        if entry.autonomous:
            await self._notice("RUN_NEEDS_YOU", "The run needs your approval.", entry.session_id)

    async def cancel(self, session_id: str, request_id: Any, *, process_alive: bool = True) -> None:
        """Turn cancelled or child exited (Req 9.9): cancelled outcome, ledger SUPERSEDED."""
        entry = self._entries.get((session_id, request_id))
        if entry is None:
            return
        pid = str(entry.proposal.proposal_id) if entry.proposal and entry.proposal.proposal_id else None
        if pid is not None:
            await self._call(self.ledger_set, pid, "SUPERSEDED")
        if process_alive:
            await self._answer(entry, Cancelled(), pid)
        else:
            self._done.add((session_id, request_id))
            self._entries.pop((session_id, request_id), None)
            if self.requests is not None:
                try:
                    await self.requests.answered(session_id, request_id, "CANCELLED", None)
                except Exception:
                    log.exception("could not store the cancelled permission request")
                self.requests.finish(session_id, request_id)

    async def forget_session(self, session_id: str) -> None:
        """The child process of a session is gone (suspend, resume, crash, close).

        Kiro numbers its JSON-RPC requests per process, so a new child reuses request ids.
        Open requests are superseded without an answer (nothing can be sent), and the
        answered-id set and the proposal bindings of the session are dropped so a reused id
        is handled as a new request (Req 9.9).
        """
        for key in [k for k in self._entries if k[0] == session_id]:
            await self.cancel(key[0], key[1], process_alive=False)
        self._done = {k for k in self._done if k[0] != session_id}
        self._by_proposal = {p: k for p, k in self._by_proposal.items() if k[0] != session_id}

    async def tick(self) -> None:
        """Expire holds and repeat RUN_NEEDS_YOU at half of Max_Hold (Req 9.8, 25.14)."""
        now = self.clock()
        for entry in list(self._entries.values()):
            if entry.state is not _State.HELD or entry.held_at is None:
                continue
            age = now - entry.held_at
            pid = (
                str(entry.proposal.proposal_id)
                if entry.proposal and entry.proposal.proposal_id
                else None
            )
            if age >= entry.max_hold_s:
                if pid is not None:
                    await self._call(self.ledger_set, pid, "DECLINED")
                await self._answer(entry, self._sel(OptionKind.REJECT_ONCE), pid, state="EXPIRED")
                await self._notice(
                    "APPROVAL_HOLD_EXPIRED",
                    "The approval hold expired and was declined.",
                    entry.session_id,
                )
            elif entry.autonomous and not entry.half_sent and age >= entry.max_hold_s / 2:
                entry.half_sent = True
                await self._notice(
                    "RUN_NEEDS_YOU", "The run still needs your approval.", entry.session_id
                )

    async def discard_answer(self, session_id: str, request_id: Any) -> None:
        """A hitl.answer for a request already answered (Req 9.10)."""
        if (session_id, request_id) in self._done:
            await self._notice(
                "HITL_ALREADY_DECIDED", "This request is already answered.", session_id
            )


class AgentPermissionExecutor:
    """MutationExecutor registered under ``agent:``; executing a proposal answers allow_once."""

    def __init__(self, bridge: PermissionBridge) -> None:
        self._bridge = bridge

    async def execute(self, p: HitlProposal) -> ExecutionResult:
        if p.proposal_id is None:
            return ExecutionResult(ok=False, detail="proposal has no id")
        ok = await self._bridge.on_executed(str(p.proposal_id))
        return ExecutionResult(ok=ok, detail="" if ok else "request not open")
