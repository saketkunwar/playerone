"""Turn_Facts (design component A11; Req 8.1, 8.2; Property A19).

``compute_facts`` is a pure function of the Turn_Record lines, the Work_Diff, the turn's
Check_Runs, the permission decisions and the Ungated_Actions. Lines are ordered by
``(received_at, seq)``, so equal timestamps with distinct ``seq`` give the same facts in any
arrival order. ``render_facts_text`` writes one sentence per fact from fixed templates in a
fixed key order, so equal facts give equal bytes.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ActionFact",
    "CheckFact",
    "CommandFact",
    "FileFact",
    "TurnFacts",
    "UngatedFact",
    "compute_facts",
    "facts_title",
    "normalize_command",
    "normalize_path",
    "render_facts_text",
]

APPROVED = "ALLOWED"
DECLINED = "REJECTED"
DEFERRED = "DEFERRED"


@dataclass(frozen=True)
class ActionFact:
    outcome: str  # ALLOWED | REJECTED | DEFERRED
    action_kind: str
    summary: str
    command: str = ""


@dataclass(frozen=True)
class FileFact:
    path: str
    change_type: str


@dataclass(frozen=True)
class CommandFact:
    command: str
    exit_code: int | None


@dataclass(frozen=True)
class CheckFact:
    name: str
    exit_code: int | None
    stale: bool


@dataclass(frozen=True)
class UngatedFact:
    action_kind: str
    detail: str
    status: str


@dataclass(frozen=True)
class TurnFacts:
    stop_reason: str
    actions: tuple[ActionFact, ...] = ()
    work_diff_available: bool = False
    files: tuple[FileFact, ...] = ()
    commands: tuple[CommandFact, ...] = ()
    checks: tuple[CheckFact, ...] = ()  # in run order; the last one per name is the latest
    ungated: tuple[UngatedFact, ...] = ()
    credits: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    duration_ms: int | None = None


def facts_title(agent_session_id: str, turn_index: int) -> str:
    return f"facts/{agent_session_id}/{turn_index}"


def normalize_path(path: str) -> str:
    text = str(path).strip().replace("\\", "/")
    parts = [p for p in text.split("/") if p not in ("", ".")]
    return "/".join(parts)


def normalize_command(command: str) -> str:
    return " ".join(str(command).split())


def _get(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value == int(value):
        return int(value)
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _events(record_lines: Iterable[str]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in record_lines:
        text = line.strip()
        if not text:
            continue
        try:
            obj = json.loads(text)
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get("kind"), str):
            events.append(obj)

    def key(event: dict[str, Any]) -> tuple[str, int, str]:
        seq = _int_or_none(event.get("seq"))
        return (
            str(event.get("received_at", "")).rjust(24, "0"),
            seq if seq is not None else 0,
            json.dumps(event, sort_keys=True, default=str),
        )

    return sorted(events, key=key)


def _command_of(raw_input: Any) -> str:
    if isinstance(raw_input, Mapping):
        for name in ("command", "cmd"):
            value = raw_input.get(name)
            if isinstance(value, str):
                return normalize_command(value)
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                return normalize_command(" ".join(value))
    return ""


def _exit_code_of(raw_output: Any) -> int | None:
    if isinstance(raw_output, Mapping):
        for name in ("exit_code", "exitCode", "returncode"):
            code = _int_or_none(raw_output.get(name))
            if code is not None:
                return code
    return None


#: Kiro records keep the camelCase keys of ACP; the tests of the Presenter use snake_case. Both are read.
_TOOL_KEYS = (("toolCallId", "tool_call_id"), ("rawInput", "raw_input"), ("rawOutput", "raw_output"))


def _tool_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The payload of a tool-call event with the snake_case keys filled from the camelCase ones."""
    out = dict(payload)
    for camel, snake in _TOOL_KEYS:
        if out.get(snake) is None and out.get(camel) is not None:
            out[snake] = out[camel]
    return out


def _file_facts(work_diff: Any) -> tuple[bool, tuple[FileFact, ...]]:
    if work_diff is None:
        return False, ()
    available = bool(_get(work_diff, "available", False))
    raw = _get(work_diff, "files", None)
    if raw is None:
        raw = _get(work_diff, "changes", ())
    files = {
        (normalize_path(_get(f, "path", "")), str(_get(f, "change_type", _get(f, "kind", "")))) for f in raw or ()
    }
    return available, tuple(FileFact(p, c) for p, c in sorted(files))


def compute_facts(
    record_lines: Sequence[str],
    work_diff: Any,
    check_runs: Sequence[Any],
    decisions: Sequence[Any],
    ungated: Sequence[Any],
) -> TurnFacts:
    """The Turn_Facts for one turn (Req 8.1, 8.2)."""
    events = _events(record_lines)
    stop_reason = ""
    usage: Mapping[str, Any] = {}
    calls: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for event in events:
        kind = event["kind"]
        payload = event.get("payload")
        if not isinstance(payload, Mapping):
            payload = {}
        if kind == "TURN_END":
            stop_reason = str(payload.get("stop_reason", ""))
        elif kind == "USAGE":
            usage = payload
        elif kind in ("TOOL_CALL", "TOOL_CALL_UPDATE"):
            payload = _tool_payload(payload)
            call_id = str(payload.get("tool_call_id", ""))
            if call_id not in calls:
                calls[call_id] = {}
                order.append(call_id)
            calls[call_id].update({k: v for k, v in payload.items() if v is not None})

    commands = tuple(
        CommandFact(_command_of(calls[i].get("raw_input")), _exit_code_of(calls[i].get("raw_output")))
        for i in order
        if calls[i].get("kind") == "execute"
        and calls[i].get("status") == "completed"
        and _command_of(calls[i].get("raw_input"))
    )

    actions = tuple(
        sorted(
            (
                ActionFact(
                    outcome=str(_get(d, "outcome", "")),
                    action_kind=str(_get(d, "action_kind", "")),
                    summary=str(_get(d, "summary", "")),
                    command=normalize_command(_get(d, "command", "") or ""),
                )
                for d in decisions
            ),
            key=lambda a: (a.outcome, a.action_kind, a.summary, a.command),
        )
    )
    available, files = _file_facts(work_diff)
    checks = tuple(
        CheckFact(
            name=str(_get(c, "name", "")),
            exit_code=_int_or_none(_get(c, "exit_code")),
            stale=bool(_get(c, "stale", False)),
        )
        for c in check_runs
    )
    ungated_facts = tuple(
        sorted(
            {
                UngatedFact(
                    str(_get(u, "action_kind", "")),
                    normalize_command(str(_get(u, "command", "") or _get(u, "path", "") or "")),
                    str(_get(u, "status", "")),
                )
                for u in ungated
            },
            key=lambda u: (u.action_kind, u.detail, u.status),
        )
    )
    times = [t for t in (_number(e.get("received_at")) for e in events) if t is not None]
    duration = int(max(times) - min(times)) if times else None
    credits = usage.get("credits")
    return TurnFacts(
        stop_reason=stop_reason,
        actions=actions,
        work_diff_available=available,
        files=files,
        commands=commands,
        checks=checks,
        ungated=ungated_facts,
        credits=None if credits is None else str(credits),
        input_tokens=_int_or_none(usage.get("input_tokens")),
        output_tokens=_int_or_none(usage.get("output_tokens")),
        duration_ms=duration,
    )


_OUTCOME_WORD = {APPROVED: "approved", DECLINED: "declined", DEFERRED: "deferred"}


def _code(code: int | None) -> str:
    return "unreported" if code is None else str(code)


def render_facts_text(facts: TurnFacts) -> str:
    """One sentence per fact, fixed templates, fixed order (Property A19)."""
    lines = [f"The turn ended with stop reason {facts.stop_reason or 'unknown'}."]
    for a in facts.actions:
        word = _OUTCOME_WORD.get(a.outcome, a.outcome.lower())
        lines.append(f"The action {a.summary or a.command or a.action_kind} ({a.action_kind}) was {word}.")
    if not facts.work_diff_available:
        lines.append("The work diff is not available.")
    for f in facts.files:
        lines.append(f"The file {f.path} was {f.change_type.lower()}.")
    for c in facts.commands:
        lines.append(f"The command {c.command} ran with exit code {_code(c.exit_code)}.")
    for k in facts.checks:
        lines.append(
            f"The check {k.name} ran with exit code {_code(k.exit_code)} and is {'stale' if k.stale else 'current'}."
        )
    for u in facts.ungated:
        lines.append(f"The ungated action {u.action_kind} {u.detail} had status {u.status}.")
    lines.append(
        f"The turn used credits {facts.credits if facts.credits is not None else 'unreported'}, "
        f"input tokens {facts.input_tokens if facts.input_tokens is not None else 'unreported'}, "
        f"output tokens {facts.output_tokens if facts.output_tokens is not None else 'unreported'}."
    )
    lines.append(
        f"The turn took {facts.duration_ms if facts.duration_ms is not None else 'an unreported number of'} ms."
    )
    return "\n".join(lines) + "\n"
