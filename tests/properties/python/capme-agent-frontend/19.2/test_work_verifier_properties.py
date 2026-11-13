"""Locked property harness for Work_Verifier task 19.2.

Property IR
-----------
A13 / Requirements 11.1-11.2: for every generated before/after file tree,
the Work_Diff contains exactly the paths whose complete file identity (type
plus bytes, or symlink target) changed.  This is exercised for both git and
non-git roots.  A non-git snapshot over either configured limit is unavailable.

A14 / Requirement 11.6: for every check start time and event sequence,
staleness is true exactly when a later event in the same session is an
approved mutating file/command action or an Ungated_Action. Earlier events,
denied actions, and events from another session do not stale the run.

The small adapters accommodate spelling differences between the two locked
Work_Verifier modules. They do not supply a fallback implementation: a
missing or ambiguous production API fails the locked test.
"""

from __future__ import annotations

import asyncio
import dataclasses
import inspect
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st

_DIFF_MODULE = "capme.agent.work.diff"
_CHECKS_MODULE = "capme.agent.work.checks"


def _module(name: str) -> Any:
    import importlib

    return importlib.import_module(name)


def _named_callable(module: Any, names: Sequence[str]) -> Callable[..., Any]:
    for name in names:
        value = getattr(module, name, None)
        if callable(value):
            return value
    available = ", ".join(name for name in dir(module) if not name.startswith("_"))
    raise AssertionError(
        f"{module.__name__} must expose one of {tuple(names)}; available: {available}"
    )


def _resolve(value: Any) -> Any:
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def _accepted_kwargs(fn: Callable[..., Any], kwargs: Mapping[str, Any]) -> dict[str, Any]:
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return dict(kwargs)
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
        return dict(kwargs)
    return {key: value for key, value in kwargs.items() if key in parameters}


def _snapshot(root: Path, **limits: Any) -> Any:
    module = _module(_DIFF_MODULE)
    fn = _named_callable(
        module,
        ("snapshot", "take_snapshot", "snapshot_root", "snapshot_tree", "capture_snapshot"),
    )
    return _resolve(fn(root, **_accepted_kwargs(fn, limits)))


def _work_diff(root: Path, before: Any, **limits: Any) -> Any:
    module = _module(_DIFF_MODULE)
    fn = _named_callable(
        module,
        ("compute_work_diff", "compute_diff", "diff_snapshots", "work_diff", "diff"),
    )
    kwargs = _accepted_kwargs(fn, {"root": root, **limits})
    try:
        return _resolve(fn(before, **kwargs))
    except TypeError as first_error:
        # A builder may choose (root, snapshot) rather than (snapshot, root).
        if "root" in kwargs:
            del kwargs["root"]
        try:
            return _resolve(fn(root, before, **kwargs))
        except TypeError:
            raise first_error


def _field(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _as_mapping(value: Any) -> Any:
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    return value


def _change_path(item: Any) -> str | None:
    item = _as_mapping(item)
    names = ("path", "relative_path", "name", "old_path", "before_path", "after_path")
    if isinstance(item, Mapping):
        for name in names:
            value = item.get(name)
            if isinstance(value, (str, os.PathLike)):
                return os.fspath(value)
    for name in names:
        value = getattr(item, name, None)
        if isinstance(value, (str, os.PathLike)):
            return os.fspath(value)
    return None


def _changed_paths(result: Any) -> set[str]:
    result = _as_mapping(result)
    changes = _field(result, "changes", "entries", "files", "paths", default=None)
    if changes is None:
        changes = result
    if isinstance(changes, Mapping):
        paths: set[str] = set()
        for key, item in changes.items():
            if key in {"available", "unavailable", "reason", "unavailable_reason", "unified_diff"}:
                continue
            if isinstance(key, str) and (isinstance(item, (str, Mapping)) or item is None):
                paths.add(key)
            else:
                path = _change_path(item)
                if path is not None:
                    paths.add(path)
        return paths
    if isinstance(changes, Sequence) and not isinstance(changes, (str, bytes, bytearray)):
        paths: set[str] = set()
        for item in changes:
            path = _change_path(item)
            if path is not None:
                paths.add(path)
            elif isinstance(item, str):
                paths.add(item)
        return paths
    path = _change_path(changes)
    return {path} if path is not None else set()


def _available(result: Any) -> bool | None:
    value = _field(result, "available", "is_available", default=None)
    if value is None:
        unavailable = _field(result, "unavailable", default=None)
        return None if unavailable is None else not bool(unavailable)
    return bool(value)


def _write_tree(root: Path, tree: Mapping[str, bytes]) -> None:
    for relative, content in tree.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


_FILE_NAME = st.from_regex(r"[a-z][a-z0-9]{0,5}\.(?:txt|bin)", fullmatch=True)
_FILE_TREE = st.dictionaries(
    _FILE_NAME,
    st.binary(min_size=0, max_size=64),
    max_size=7,
)


@st.composite
def _tree_pair(draw: st.DrawFn) -> tuple[dict[str, bytes], dict[str, bytes]]:
    return draw(_FILE_TREE), draw(_FILE_TREE)


@contextmanager
def _fresh_dir() -> Iterator[Path]:
    """A new empty directory per Hypothesis example.

    Replaces pytest's function-scoped ``tmp_path``, which Hypothesis rejects
    under ``@given`` (HealthCheck.function_scoped_fixture) and which would
    carry one example's files into the next.
    """
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory)


@given(_tree_pair())
@settings(max_examples=35, deadline=None)
def test_a13_non_git_diff_is_the_hash_reference(
    pair: tuple[dict[str, bytes], dict[str, bytes]]
) -> None:
    with _fresh_dir() as directory:
        _check_a13_non_git(directory, pair)


def _check_a13_non_git(
    tmp_path: Path, pair: tuple[dict[str, bytes], dict[str, bytes]]
) -> None:
    before_tree, after_tree = pair
    root = tmp_path / "nongit"
    root.mkdir()
    _write_tree(root, before_tree)
    before = _snapshot(root)
    for path in list(root.rglob("*")):
        if path.is_file() or path.is_symlink():
            path.unlink()
    _write_tree(root, after_tree)

    result = _work_diff(root, before)
    expected = {
        path
        for path in set(before_tree) | set(after_tree)
        if before_tree.get(path) != after_tree.get(path)
    }
    assert _changed_paths(result) == expected
    assert _available(result) is not False


def test_a13_tracks_rename_binary_and_symlink_changes(tmp_path: Path) -> None:
    root = tmp_path / "special"
    root.mkdir()
    (root / "old.txt").write_bytes(b"same-content")
    (root / "binary.bin").write_bytes(b"\x00\xff\x00")
    (root / "link").symlink_to("old.txt")
    before = _snapshot(root)

    (root / "old.txt").rename(root / "new.txt")
    (root / "binary.bin").write_bytes(b"\x00\xfe\x00")
    (root / "link").unlink()
    (root / "link").symlink_to("new.txt")
    result = _work_diff(root, before)
    assert _changed_paths(result) == {"old.txt", "new.txt", "binary.bin", "link"}


def test_a13_git_diff_uses_the_work_tree_snapshot(tmp_path: Path) -> None:
    if shutil.which("git") is None:
        pytest.fail("locked A13 harness requires git for its git-root case")
    root = tmp_path / "git"
    root.mkdir()
    (root / "tracked.txt").write_text("before", encoding="utf-8")
    # Fixture setup only: isolate from the operator's global and system git
    # config (for example commit.gpgsign = true, which needs an interactive
    # signing agent and fails the commit with exit 128 in the gate).
    setup_env = {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    subprocess.run(["git", "init", "-q"], cwd=root, check=True, env=setup_env)
    subprocess.run(["git", "add", "tracked.txt"], cwd=root, check=True, env=setup_env)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=CAPME",
            "-c",
            "user.email=capme@example.invalid",
            "-c",
            "commit.gpgsign=false",
            "commit",
            "-qm",
            "base",
        ],
        cwd=root,
        check=True,
        env=setup_env,
    )
    before = _snapshot(root)
    (root / "tracked.txt").write_text("after", encoding="utf-8")
    (root / "untracked.bin").write_bytes(b"\x00\x01")
    result = _work_diff(root, before)
    assert _changed_paths(result) == {"tracked.txt", "untracked.bin"}


def test_a13_non_git_limit_marks_diff_unavailable(tmp_path: Path) -> None:
    root = tmp_path / "limited"
    root.mkdir()
    _write_tree(root, {"a.txt": b"a", "b.txt": b"b", "c.txt": b"c"})
    before = _snapshot(root, file_limit=2, byte_limit=1024)
    result = _work_diff(root, before, file_limit=2, byte_limit=1024)
    assert _available(result) is False
    assert _field(result, "reason", "unavailable_reason", default="")


def _stale_callable() -> Callable[..., Any]:
    module = _module(_CHECKS_MODULE)
    return _named_callable(
        module,
        ("is_check_stale", "check_is_stale", "is_stale", "check_run_is_stale", "stale"),
    )


def _stale(
    fn: Callable[..., Any], started_at: float, session_id: str, events: list[dict[str, Any]]
) -> bool:
    run = SimpleNamespace(started_at=started_at, session_id=session_id)
    values: dict[str, Any] = {
        "check_run": run,
        "run": run,
        "started_at": started_at,
        "start_time": started_at,
        "session_id": session_id,
        "events": events,
        "decisions": events,
        "actions": events,
        "ungated_actions": [event for event in events if event.get("kind") == "UNGATED_ACTION"],
    }
    try:
        parameters = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return bool(_resolve(fn(run, events)))
    kwargs: dict[str, Any] = {}
    for name, parameter in parameters.items():
        if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        if name in values:
            kwargs[name] = values[name]
        elif parameter.default is inspect.Parameter.empty:
            raise AssertionError(f"cannot bind required staleness parameter {name!r}")
    return bool(_resolve(fn(**kwargs)))


@given(
    start=st.integers(min_value=1, max_value=1_000),
    later=st.integers(min_value=1, max_value=1_000),
    other_later=st.integers(min_value=1, max_value=1_000),
)
@settings(max_examples=50, deadline=None)
def test_a14_stale_iff_later_same_session_mutation(
    start: int, later: int, other_later: int
) -> None:
    fn = _stale_callable()
    same_session = "session-a"
    events = [
        {"session_id": same_session, "at": start - 1, "kind": "FILE_WRITE", "decision": "ALLOWED"},
        {"session_id": same_session, "at": later, "kind": "FILE_WRITE", "decision": "ALLOWED"},
        {"session_id": same_session, "at": later, "kind": "COMMAND_EXEC", "decision": "DENIED"},
        {"session_id": "session-b", "at": other_later, "kind": "FILE_DELETE", "decision": "ALLOWED"},
    ]
    assert _stale(fn, start, same_session, events) is (later > start)

    assert _stale(
        fn,
        start,
        same_session,
        [{"session_id": same_session, "at": start + 1, "kind": "UNGATED_ACTION"}],
    ) is True
    assert _stale(
        fn,
        start,
        same_session,
        [
            {"session_id": same_session, "at": start, "kind": "FILE_MOVE", "decision": "ALLOWED"},
            {"session_id": same_session, "at": start - 1, "kind": "COMMAND_EXEC", "decision": "ALLOWED"},
        ],
    ) is False
