"""Locked Hypothesis harness for task 18.6, Permission_Bridge.

Property IR (from Requirements 9.1-9.7, 9.13, 19.5 and 19.7):

* A7. Agent actions and their proposal-facing fields are a deterministic
  function of the permission request's tool data and filesystem view. Changing
  agent prose cannot change the action, rationale, or risk input.
* A8. Tool kinds map to the fixed Action_Kind values and canonical action
  targets. Unknown or incomplete tool data fails closed as OTHER.
* A9. The agent-specific risk floors are monotonic: Critical_Scope hits and
  OTHER are HIGH_CRITICAL; destructive/external action kinds are at least
  MEDIUM; a pre-existing higher tier is never lowered.
* A10. Terminal permission outcomes have the one-answer/no-orphan contract:
  execution produces allow_once, decline produces reject_once, and a closed
  request cannot produce another answer.
* A11. The bridge's option resolver admits only allow_once and reject_once;
  allow_always and reject_always are never selected.

The first three properties exercise the pure Permission_Bridge functions. The
last two use the small resolver explicitly specified by A6; no child process,
LLM, Ollama, or real gate is used by this harness.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from hypothesis import given, strategies as st


_PERMISSION_MODULE = "capme.agent.permission"


def _permission_module() -> Any:
    return importlib.import_module(_PERMISSION_MODULE)


@contextlib.contextmanager
def _fresh_dir() -> Iterator[Path]:
    """A new empty directory per Hypothesis example, removed afterwards.

    Replaces pytest's function-scoped ``tmp_path``, which Hypothesis rejects
    under ``@given`` (HealthCheck.function_scoped_fixture).
    """
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory).resolve()


def _value(value: Any) -> Any:
    """Return an enum's wire value while keeping plain test doubles usable."""
    return getattr(value, "value", value)


def _field(value: Any, *names: str) -> Any:
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    raise AssertionError(f"expected one of {names!r} on {value!r}")


class _FsView:
    """Minimal deterministic filesystem view used by build_action."""

    def __init__(self, root: Path, before: bytes = b"before") -> None:
        self.root = root
        self.before = before
        self.file = root / "tracked.txt"
        self.file.write_bytes(before)

    def realpath(self, path: str | os.PathLike[str]) -> str:
        return os.path.realpath(os.fspath(path))

    def exists(self, path: str | os.PathLike[str]) -> bool:
        return os.path.exists(os.fspath(path))

    def is_file(self, path: str | os.PathLike[str]) -> bool:
        return os.path.isfile(os.fspath(path))

    def read_bytes(self, path: str | os.PathLike[str]) -> bytes:
        return Path(path).read_bytes()

    # These aliases keep the fixture compatible with the named operations in
    # the design's FsView protocol without changing the property being tested.
    def resolve(self, path: str | os.PathLike[str]) -> str:
        return self.realpath(path)

    def read(self, path: str | os.PathLike[str]) -> bytes:
        return self.read_bytes(path)


def _request(
    kind: str,
    raw_input: dict[str, Any],
    *,
    message: str = "",
    meta: dict[str, Any] | None = None,
) -> Any:
    """Build the smallest ACP-shaped request accepted by the pure builder."""
    tool_call = SimpleNamespace(
        kind=kind,
        raw_input=raw_input,
        locations=[],
        content=None,
        _meta=meta or {},
    )
    return SimpleNamespace(
        tool_call=tool_call,
        _meta=meta or {},
        agent_message=message,
        message=message,
    )


def _action_kind(action: Any) -> str:
    return str(
        _value(_field(action, "action_kind", "kind"))
    ).upper().replace("ACTIONKIND.", "")


@given(st.text(max_size=2_000), st.text(max_size=2_000))
def test_a7_agent_prose_cannot_change_deterministic_action(
    first_message: str, second_message: str
) -> None:
    """Req 9.1 and 20.2: agent text is not an input to build_action."""
    with _fresh_dir() as tmp_path:
        _check_a7(tmp_path, first_message, second_message)


def _check_a7(tmp_path: Path, first_message: str, second_message: str) -> None:
    permission = _permission_module()
    fs = _FsView(tmp_path)
    raw = {"path": str(fs.file), "text": "replacement"}

    first = permission.build_action(
        _request("edit", raw, message=first_message), tmp_path, fs
    )
    second = permission.build_action(
        _request("edit", raw, message=second_message), tmp_path, fs
    )

    assert first == second
    assert _action_kind(first) == "FILE_WRITE"


def _tool_cases(root: Path) -> list[tuple[str, dict[str, Any], str]]:
    tracked = str(root / "tracked.txt")
    return [
        ("edit", {"path": tracked, "text": "after"}, "FILE_WRITE"),
        ("delete", {"path": tracked}, "FILE_DELETE"),
        (
            "move",
            {"src": tracked, "dst": str(root / "moved.txt")},
            "FILE_MOVE",
        ),
        (
            "execute",
            {"command": "python", "args": ["-V"], "cwd": str(root)},
            "COMMAND_EXEC",
        ),
        (
            "fetch",
            {"url": "https://example.test/resource", "method": "GET"},
            "NETWORK",
        ),
        ("unknown-tool-kind", {"title": "opaque"}, "OTHER"),
    ]


@given(st.data())
def test_a8_tool_kind_mapping_is_fixed_and_fails_closed(
    data: st.DataObject,
) -> None:
    """Req 9.2-9.3: the mapping has no model-dependent or message-dependent path."""
    with _fresh_dir() as tmp_path:
        _check_a8(tmp_path, data)


def _check_a8(tmp_path: Path, data: st.DataObject) -> None:
    permission = _permission_module()
    fs = _FsView(tmp_path)
    tool_kind, raw, expected = data.draw(st.sampled_from(_tool_cases(tmp_path)))

    action = permission.build_action(_request(tool_kind, raw), tmp_path, fs)

    assert _action_kind(action) == expected
    target_resource = _field(action, "target_resource")
    if expected in {"FILE_WRITE", "FILE_DELETE", "FILE_MOVE"}:
        assert os.path.isabs(str(target_resource))
    if expected == "NETWORK":
        assert str(target_resource).startswith("https://")


def _risk_rank(tier: Any) -> int:
    name = str(_value(tier)).upper().replace("RISKTIER.", "")
    # The ordering is the engine contract; accepting an IntEnum as well keeps
    # this assertion independent of the engine's concrete enum implementation.
    order = {"LOW": 0, "MEDIUM": 1, "HIGH": 2, "HIGH_CRITICAL": 3}
    if name in order:
        return order[name]
    return int(tier)


@given(st.data())
def test_a9_agent_risk_floors_are_monotonic(data: st.DataObject) -> None:
    """Req 9.5: floors are applied after classification and never lower risk."""
    permission = _permission_module()
    action_kind = getattr(permission, "ActionKind")
    risk_tier = getattr(permission, "RiskTier")
    kinds = list(action_kind)
    tiers = list(risk_tier)
    kind = data.draw(st.sampled_from(kinds))
    base = data.draw(st.sampled_from(tiers))
    scope_hit = data.draw(st.booleans())

    result = permission.agent_floor(kind, scope_hit, base)

    assert _risk_rank(result) >= _risk_rank(base)
    kind_name = str(_value(kind)).upper().replace("ACTIONKIND.", "")
    if scope_hit or kind_name == "OTHER":
        assert _risk_rank(result) == _risk_rank(risk_tier.HIGH_CRITICAL)
    elif kind_name in {
        "FILE_DELETE",
        "FILE_MOVE",
        "COMMAND_EXEC",
        "NETWORK",
        "MCP_TOOL",
    }:
        assert _risk_rank(result) >= _risk_rank(risk_tier.MEDIUM)


def _option_resolver(permission: Any) -> Any:
    """Return the A6 resolver without coupling the harness to its method name."""
    for name in ("resolve_option", "resolve_answer_option", "option_for_outcome"):
        resolver = getattr(permission, name, None)
        if callable(resolver):
            return resolver
    bridge = getattr(permission, "PermissionBridge", None)
    if bridge is not None:
        for name in ("resolve_option", "_resolve_option", "option_for_outcome"):
            resolver = getattr(bridge, name, None)
            if callable(resolver):
                return resolver
    raise AssertionError("Permission_Bridge must expose its option resolver")


@given(st.sampled_from(["executed", "allowed", "approve"]), st.booleans())
def test_a10_execution_resolves_to_one_allow_once_option(
    outcome: str, repeated: bool
) -> None:
    """Req 9.6 and 19.7: an executed proposal can only answer allow_once."""
    permission = _permission_module()
    resolver = _option_resolver(permission)
    first = resolver(outcome)
    second = resolver(outcome) if repeated else first

    assert _value(first) == "allow_once"
    assert _value(second) == "allow_once"
    assert _value(first) not in {"allow_always", "reject_always"}


@given(st.sampled_from(["declined", "rejected", "reject"]))
def test_a11_decline_resolves_only_to_reject_once_option(outcome: str) -> None:
    """Req 9.7: the bridge cannot select either persistent option."""
    permission = _permission_module()
    resolver = _option_resolver(permission)
    selected = resolver(outcome)

    assert _value(selected) == "reject_once"
    assert _value(selected) not in {"allow_always", "reject_always"}
