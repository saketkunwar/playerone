"""Run a command in its own process group with a wall-clock budget, and never leak children.

Used by ``mutation_report``. Every started group is registered; the group is killed (SIGKILL) when
the budget expires, when the command ends (stragglers included), and from ``kill_all_groups`` on
Ctrl-C or SIGTERM. A SIGKILL of the parent process itself cannot be handled and may leave the
children running. No LLM calls.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

_LIVE: set[int] = set()
_LOCK = threading.Lock()
_CANCELLED = threading.Event()


@dataclass(frozen=True)
class GroupResult:
    returncode: int
    output: str  # merged stdout and stderr
    timed_out: bool
    wall_s: float


Runner = Callable[[list[str], Path, dict[str, str], float, Path], GroupResult]


def _kill_group(pgid: int) -> None:
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def kill_all_groups() -> None:
    """Kill every live group and refuse to start new ones until ``reset_cancel``."""
    _CANCELLED.set()
    with _LOCK:
        groups = list(_LIVE)
    for pgid in groups:
        _kill_group(pgid)


def reset_cancel() -> None:
    _CANCELLED.clear()


def live_groups() -> set[int]:
    with _LOCK:
        return set(_LIVE)


def run_group(
    cmd: list[str], cwd: Path, env: dict[str, str], budget_s: float, out_path: Path
) -> GroupResult:
    """Run ``cmd`` in a new session; output goes to ``out_path``. Kill the group at ``budget_s``."""
    start = time.monotonic()
    timed_out = False
    with open(out_path, "wb") as out:
        proc = subprocess.Popen(  # noqa: S603 - argv list, no shell
            cmd, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=out,
            stderr=subprocess.STDOUT, start_new_session=True)
        with _LOCK:
            _LIVE.add(proc.pid)
        try:
            if _CANCELLED.is_set():
                _kill_group(proc.pid)
            try:
                proc.wait(timeout=budget_s)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            _kill_group(proc.pid)  # before wait(): the unreaped leader keeps the pgid ours
            proc.wait()
            with _LOCK:
                _LIVE.discard(proc.pid)
    text = out_path.read_text(encoding="utf-8", errors="replace")
    return GroupResult(proc.returncode, text, timed_out, time.monotonic() - start)


class Cancelled(KeyboardInterrupt):
    """Raised in the main thread by the signal handler."""


@contextmanager
def cancel_on_signals() -> Iterator[None]:
    """SIGINT, SIGTERM and SIGHUP kill all groups at once and raise ``Cancelled``.

    Only installs handlers in the main thread. Handlers are restored on exit.
    """
    if threading.current_thread() is not threading.main_thread():
        yield
        return

    def handler(signum: int, frame: object) -> None:
        kill_all_groups()
        raise Cancelled(signal.Signals(signum).name)

    sigs = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    old = {s: signal.signal(s, handler) for s in sigs}
    reset_cancel()
    try:
        yield
    finally:
        kill_all_groups()
        for s, h in old.items():
            signal.signal(s, h)
        reset_cancel()
