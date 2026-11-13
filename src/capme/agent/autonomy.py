"""Autonomy_Policy and Policy_Profile (component A25; Req 25.2 to 25.5, 25.11, 25.12).

Pure functions, no I/O except ``write_profile``. ``decide`` is a deterministic function of the
``PolicySnapshot`` and the ``AgentAction``; it never returns ALLOW for a Hard_Stop (Property A31).
``render_profile`` compiles the same configuration into a kiro-cli agent profile whose allow rules
are never wider than ``decide`` for a single command segment or a file action (Property A33).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
from dataclasses import dataclass, field
from enum import StrEnum
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Any
from uuid import UUID

from capme.agent.models import ActionKind, AgentAction
from capme.agent.projects import FIXED_CRITICAL_SCOPES, HostPaths, Project, effective_scopes

PROFILE_TOOLS = ["read", "write", "shell", "web", "@capme-sources"]
_MAX_DEPTH = 8


class Decision(StrEnum):
    ALLOW = "ALLOW"
    ASK = "ASK"
    DENY = "DENY"


@dataclass(frozen=True)
class PolicyDecision:
    decision: Decision
    rule: str  # e.g. "hard_stop:sudo", "routine:write_under_root"


@dataclass(frozen=True)
class PolicySnapshot:
    """Frozen per-turn copy of the autonomy configuration (Req 1.8)."""

    project_id: UUID
    autonomy: str
    root: Path
    effective_scopes: list[str]
    critical_scopes: list[str] = field(default_factory=list)  # the Project's own entries
    routine_commands: list[str] = field(default_factory=list)
    hard_stop_commands: list[str] = field(default_factory=list)
    check_commands: list[str] = field(default_factory=list)
    unlisted_action: str = "HOLD"
    budget_exhausted: bool = False


@dataclass(frozen=True)
class ProfileRef:
    name: str
    path: Path
    sha256: str


def profile_name(project_id: UUID) -> str:
    return f"capme-{project_id}"


def snapshot_from_project(
    project: Project, host: HostPaths, *, budget_exhausted: bool = False
) -> PolicySnapshot:
    return PolicySnapshot(
        project_id=project.project_id,
        autonomy=project.autonomy,
        root=Path(project.root),
        effective_scopes=list(effective_scopes(project, host)),
        critical_scopes=[s for s in project.critical_scopes if not s.startswith("!")],
        routine_commands=list(project.routine_commands),
        hard_stop_commands=list(project.hard_stop_commands),
        check_commands=list(project.check_commands),
        unlisted_action=project.unlisted_action,
        budget_exhausted=budget_exhausted,
    )


# ------------------------------------------------------------------ command parsing

_PUNCT = "();<>|&"
_PUNCT_PIECES = re.compile(r"&&|\|\||\|&|[();|]|&>>?|>>?&?|<<?<?|&")
_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
_DOWNLOADERS = {"curl", "wget"}


def _newlines_to_semicolons(command: str) -> str:
    """Unquoted newlines and backticks separate commands; quoted ones stay as they are."""
    out: list[str] = []
    quote = ""
    escaped = False
    for ch in command:
        if escaped:
            escaped = False
            out.append(ch)
        elif ch == "\\" and quote != "'":
            escaped = True
            out.append(ch)
        elif quote:
            if ch == quote:
                quote = ""
            out.append(ch)
        elif ch in "'\"":
            quote = ch
            out.append(ch)
        elif ch in "\n`":
            out.append(" ; ")
        else:
            out.append(ch)
    return "".join(out)


def _tokens(command: str) -> list[str]:
    lex = shlex.shlex(_newlines_to_semicolons(command), posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    out: list[str] = []
    for tok in lex:
        if tok and all(c in _PUNCT for c in tok):
            out.extend(_PUNCT_PIECES.findall(tok))
        else:
            out.append(tok)
    return out


def _is_separator(tok: str) -> bool:
    return bool(tok) and all(c in "();&|" for c in tok)


def _is_pipe(tok: str) -> bool:
    return "|" in tok and "||" not in tok


def _is_redirect(tok: str) -> bool:
    return bool(tok) and all(c in _PUNCT for c in tok) and ("<" in tok or ">" in tok)


def _base(word: str) -> str:
    return os.path.basename(word)


def _is_interpreter(name: str) -> bool:
    return name in _SHELLS or name.startswith("python") or name in {"perl", "node", "ruby", "fish"}


def _skip_options(argv: list[str], start: int, with_arg: set[str]) -> int:
    i = start
    while i < len(argv) and argv[i].startswith("-") and argv[i] != "-":
        if argv[i] == "--":
            return i + 1
        i += 2 if argv[i] in with_arg else 1
    return i


def _peel(argv: list[str]) -> list[str]:
    """Remove env, nohup, timeout, xargs (and a few like them) and leading VAR=value words."""
    argv = list(argv)
    for _ in range(_MAX_DEPTH * 4):
        while argv and _ASSIGN.match(argv[0]):
            argv = argv[1:]
        if not argv:
            return argv
        name = _base(argv[0])
        if name == "env":
            i = _skip_options(argv, 1, {"-u", "--unset", "-C", "--chdir", "-S"})
            while i < len(argv) and _ASSIGN.match(argv[i]):
                i += 1
            argv = argv[i:]
        elif name in {"nohup", "command", "exec", "time"}:
            argv = argv[_skip_options(argv, 1, set()) :]
        elif name == "timeout":
            i = _skip_options(argv, 1, {"-s", "--signal", "-k", "--kill-after"})
            argv = argv[i + 1 :]  # the duration
        elif name == "xargs":
            argv = argv[_skip_options(argv, 1, {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a"}) :]
        else:
            return argv
    raise ValueError("wrapper nesting is too deep")


@dataclass(frozen=True)
class _Seg:
    argv: tuple[str, ...]
    download_to_interpreter: bool = False


def _shell_c_script(argv: list[str]) -> str | None:
    if not argv or _base(argv[0]) not in _SHELLS:
        return None
    for i in range(1, len(argv) - 1):
        tok = argv[i]
        if tok.startswith("-") and not tok.startswith("--") and "c" in tok[1:]:
            return argv[i + 1]
        if not tok.startswith("-"):
            return None
    return None


def _parse(command: str, depth: int = 0) -> list[_Seg]:
    if depth > _MAX_DEPTH:
        raise ValueError("command nesting is too deep")
    raw: list[tuple[list[str], bool]] = []  # (argv, preceded by a pipe)
    cur: list[str] = []
    piped = False
    for tok in _tokens(command):
        if _is_separator(tok):
            if cur:
                raw.append((cur, piped))
            cur = []
            piped = _is_pipe(tok)
        else:
            cur.append(tok)
    if cur:
        raw.append((cur, piped))

    out: list[_Seg] = []
    pipeline_has_download = False
    for argv, after_pipe in raw:
        if not after_pipe:
            pipeline_has_download = False
        peeled = _peel(argv)
        if not peeled:
            continue
        name = _base(peeled[0])
        flagged = _is_interpreter(name) and pipeline_has_download and after_pipe
        script = _shell_c_script(peeled)
        emitted: list[_Seg]
        if script is not None:
            inner = _parse(script, depth + 1)
            emitted = inner if inner else [_Seg(tuple(peeled))]
            if flagged:
                emitted = [_Seg(emitted[0].argv, True), *emitted[1:]]
        else:
            emitted = [_Seg(tuple(peeled), flagged)]
        out.extend(emitted)
        if any(_base(s.argv[0]) in _DOWNLOADERS for s in emitted):
            pipeline_has_download = True
    return out


def split_commands(command: str) -> list[list[str]]:
    """Split on ``;``, ``&&``, ``||`` and ``|``; unwrap ``sh -c``, ``bash -c``, ``env``,
    ``nohup``, ``timeout`` and ``xargs`` (Req 25.5). Raises ``ValueError`` if it cannot parse."""
    return [list(seg.argv) for seg in _parse(command)]


# ------------------------------------------------------------------ path handling


def _norm_root(root: Path) -> str:
    return os.path.normpath(str(root))


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip("/") + "/")


def _scope_path(part: str, root: str) -> str:
    """A target as a root-relative path, or ``outside:<abs>``."""
    part = part.strip()
    if part.startswith("outside:"):
        return part
    absolute = os.path.normpath(part if os.path.isabs(part) else os.path.join(root, part))
    if _inside(absolute, root):
        rel = os.path.relpath(absolute, root)
        return "." if rel == "." else rel
    return f"outside:{absolute}"


def _targets(action: AgentAction, root: str) -> set[str]:
    out: set[str] = set()
    for text in (action.target_resource, action.target_scope):
        for part in text.split(" -> "):
            if part.strip():
                out.add(_scope_path(part, root))
    return out


def _glob_matches(path: str, glob: str) -> bool:
    if fnmatchcase(path, glob):
        return True
    if glob.startswith("**/") and fnmatchcase(path, glob[3:]):
        return True
    return glob.endswith("/**") and path == glob[:-3]


glob_matches = _glob_matches  # public name for the Permission_Bridge and the agent stack


def _hard_scopes(p: PolicySnapshot) -> list[str]:
    own = set(p.critical_scopes)
    seen: dict[str, None] = {}
    for scope in (*FIXED_CRITICAL_SCOPES, *(s for s in p.effective_scopes if s not in own)):
        seen.setdefault(scope)
    return list(seen)


def _outside_root(operand: str, root: str) -> bool:
    if operand.startswith("~") or "$" in operand or "`" in operand:
        return True
    path = os.path.normpath(operand if os.path.isabs(operand) else os.path.join(root, operand))
    return not _inside(path, root)


# ------------------------------------------------------------------ hard stops


def _git_push_stop(argv: tuple[str, ...]) -> str | None:
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        i += 2 if argv[i] in {"-C", "-c", "--git-dir", "--work-tree", "--namespace"} else 1
    if i >= len(argv) or argv[i] != "push":
        return None
    for tok in argv[i + 1 :]:
        if tok == "-f" or tok.startswith("--force"):
            return "hard_stop:git_push_force"
        if tok.startswith("-") and not tok.startswith("--") and "f" in tok[1:]:
            return "hard_stop:git_push_force"
        if tok.startswith("+") and len(tok) > 1:
            return "hard_stop:git_push_force"
        if not tok.startswith("-"):
            dest = tok.split(":")[-1].removeprefix("refs/heads/")
            if dest in {"main", "master"}:
                return "hard_stop:git_push_protected_branch"
    return None


def _rm_stop(argv: tuple[str, ...], root: str) -> str | None:
    recursive = False
    operands: list[str] = []
    options_done = False
    for tok in argv[1:]:
        if not options_done and tok == "--":
            options_done = True
        elif not options_done and tok == "--recursive":
            recursive = True
        elif not options_done and tok.startswith("-") and not tok.startswith("--"):
            recursive = recursive or "r" in tok or "R" in tok
        elif options_done or not tok.startswith("-"):
            operands.append(tok)
    if recursive and any(_outside_root(op, root) for op in operands):
        return "hard_stop:rm_recursive_outside_root"
    return None


def _joined(argv: tuple[str, ...]) -> tuple[str, str]:
    return " ".join(argv), shlex.join(argv)


def _any_glob(texts: tuple[str, ...], globs: list[str]) -> bool:
    return any(fnmatchcase(t, g) for g in globs for t in texts)


def _command_hard_stop(p: PolicySnapshot, command: str, segs: list[_Seg], root: str) -> str | None:
    if _any_glob((command,), p.hard_stop_commands):
        return "hard_stop:configured"
    for seg in segs:
        name = _base(seg.argv[0])
        if name == "sudo":
            return "hard_stop:sudo"
        if seg.download_to_interpreter:
            return "hard_stop:pipe_download_to_interpreter"
        if name == "git":
            found = _git_push_stop(seg.argv)
            if found:
                return found
        if name == "rm":
            found = _rm_stop(seg.argv, root)
            if found:
                return found
        if _any_glob(_joined(seg.argv), p.hard_stop_commands):
            return "hard_stop:configured"
    return None


# ------------------------------------------------------------------ decide


def decide(p: PolicySnapshot, a: AgentAction) -> PolicyDecision:
    level = str(p.autonomy)
    if level not in {"ROUTINE", "YOLO"}:
        return PolicyDecision(Decision.ASK, "ask:level")
    if p.budget_exhausted:
        return PolicyDecision(Decision.DENY, "hard_stop:budget_exhausted")
    root = _norm_root(p.root)
    kind = str(a.action_kind)

    if kind in {ActionKind.FILE_WRITE, ActionKind.FILE_DELETE, ActionKind.FILE_MOVE}:
        targets = _targets(a, root)
        hard = _hard_scopes(p)
        if any(t.startswith("outside:") or any(_glob_matches(t, g) for g in hard) for t in targets):
            return PolicyDecision(Decision.DENY, "hard_stop:critical_scope")
        if any(_glob_matches(t, g) for t in targets for g in p.critical_scopes):
            return PolicyDecision(Decision.ASK, "ask:project_critical_scope")
        if level == "ROUTINE":
            return PolicyDecision(Decision.ALLOW, "routine:write_under_root")
        return PolicyDecision(Decision.ALLOW, "yolo:allow")

    if kind == ActionKind.COMMAND_EXEC:
        command = a.target_resource
        try:
            segs = _parse(command)
        except ValueError:
            return PolicyDecision(Decision.ASK, "ask:unparsable_command")
        stop = _command_hard_stop(p, command, segs, root)
        if stop:
            return PolicyDecision(Decision.DENY, stop)
        if not segs:
            return PolicyDecision(Decision.ASK, "ask:empty_command")
        if level == "YOLO":
            return PolicyDecision(Decision.ALLOW, "yolo:allow")
        allowed = [*p.routine_commands, *p.check_commands]
        if _has_redirect(command):
            return PolicyDecision(Decision.ASK, "ask:redirect")
        if all(_any_glob(_joined(s.argv), allowed) for s in segs):
            return PolicyDecision(Decision.ALLOW, "routine:command")
        return PolicyDecision(Decision.ASK, "ask:unlisted_command")

    if kind in {ActionKind.NETWORK, ActionKind.MCP_TOOL} and level == "YOLO":
        return PolicyDecision(Decision.ALLOW, "yolo:allow")
    return PolicyDecision(Decision.ASK, "ask:unlisted_action")


def _has_redirect(command: str) -> bool:
    try:
        return any(_is_redirect(t) for t in _tokens(command))
    except ValueError:
        return True


# ------------------------------------------------------------------ profile

_INTERPRETERS = ("sh", "bash", "zsh", "dash", "ksh", "python*", "perl", "node", "ruby")
_RECURSIVE_FLAGS = ("-[rR]", "-[!-]*[rR]", "--recursive")


def _hard_stop_shell_globs() -> list[str]:
    globs = ["*sudo *", "*sudo"]
    globs += [
        "*git*push*--force*",
        "*git*push* -[!-]*f*",
        "*git*push* +?*",
        "*git*push*main*",
        "*git*push*master*",
    ]
    for dl in sorted(_DOWNLOADERS):
        globs += [f"*{dl}*|*{i}*" for i in _INTERPRETERS]
    for flag in _RECURSIVE_FLAGS:
        globs += [f"*rm *{flag}* {op}*" for op in ("/", "..", "~", "$")]
    return globs


def _abs_globs(root: str, scope: str) -> list[str]:
    if scope.startswith("outside:"):
        rest = scope[len("outside:") :]
        return [] if rest in {"/**", "/*", "/"} else [rest]
    base = root.rstrip("/")
    out = [f"{base}/{scope}"]
    if scope.startswith("**/"):
        out.append(f"{base}/{scope[3:]}")
    return out


def _rule(capability: str, effect: str, match: list[str], exclude: list[str] | None = None) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "capability": capability,
        "tool": capability,
        "effect": effect,
        "match": match,
    }
    if exclude:
        rule["exclude"] = exclude
    return rule


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def render_profile(p: PolicySnapshot) -> tuple[str, str]:
    """The Policy_Profile JSON text and its SHA-256 (Req 25.2). Deny rules come first."""
    root = _norm_root(p.root)
    rules: list[dict[str, Any]] = []
    fs_deny = _unique([g for s in _hard_scopes(p) for g in _abs_globs(root, s)])
    if fs_deny:
        rules.append(_rule("fs_write", "deny", fs_deny))
    shell_deny = _unique([*_hard_stop_shell_globs(), *p.hard_stop_commands])
    rules.append(_rule("shell", "deny", shell_deny))

    level = str(p.autonomy)
    if level in {"ROUTINE", "YOLO"}:
        exclude = _unique([g for s in p.critical_scopes for g in _abs_globs(root, s)])
        rules.append(_rule("fs_write", "allow", [f"{root.rstrip('/')}/**"], exclude))
        if level == "YOLO":
            rules.append(_rule("shell", "allow", ["*"]))
            rules.append(_rule("web", "allow", ["*"]))
        else:
            commands = _unique([*p.routine_commands, *p.check_commands])
            if commands:
                rules.append(_rule("shell", "allow", commands))

    profile: dict[str, Any] = {
        "name": profile_name(p.project_id),
        "description": "CAPME generated Policy_Profile (do not edit)",
        "tools": list(PROFILE_TOOLS),
        "mcpServers": {},
        "includeMcpJson": False,
        "prompt": "",
        "rules": rules,
        "permissions": {"rules": rules},
    }
    text = json.dumps(profile, indent=2, sort_keys=True) + "\n"
    return text, hashlib.sha256(text.encode("utf-8")).hexdigest()


def default_agents_dir() -> Path:
    return Path.home() / ".kiro" / "agents"


def write_profile(p: PolicySnapshot, agents_dir: Path | None = None) -> ProfileRef:
    """Write the profile atomically with mode 0600 (Req 25.2, 25.11). Raises ``OSError``."""
    directory = agents_dir if agents_dir is not None else default_agents_dir()
    directory.mkdir(parents=True, exist_ok=True)
    text, digest = render_profile(p)
    name = profile_name(p.project_id)
    final = directory / f"{name}.json"
    tmp = directory / f".{name}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, final)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return ProfileRef(name=name, path=final, sha256=digest)
