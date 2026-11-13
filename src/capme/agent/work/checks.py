"""Check_Command runner and the STALE rule."""

from __future__ import annotations

import asyncio
import os
import shutil
import signal
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_S = 600
MIN_TIMEOUT_S = 1
MAX_TIMEOUT_S = 7200
DEFAULT_MEMORY_BYTES = 4 * 1024**3
TAIL_BYTES = 1024 * 1024

MUTATING_KINDS = frozenset({"FILE_WRITE", "FILE_DELETE", "FILE_MOVE", "COMMAND_EXEC"})
APPROVED_DECISIONS = frozenset({"ALLOWED", "APPROVED", "AUTO_ALLOWED", "ALLOW"})

# A SIGKILLed child is -9 from asyncio, or 128+9 when a shell wrapper reports it.
# Only treated as out-of-memory when the run was under the memory cap.
_SIGKILL_CODES = frozenset({-signal.SIGKILL, 128 + signal.SIGKILL})
_DRAIN_GRACE_S = 5.0

_run_lock = asyncio.Lock()  # one Check_Run at a time across all Projects


class CheckError(Exception):
    pass


def _get(event: Any, name: str) -> Any:
    if isinstance(event, Mapping):
        return event.get(name)
    return getattr(event, name, None)


def is_check_stale(started_at: float, session_id: str, events: Iterable[Any]) -> bool:
    """True when a later same-session approved mutation or Ungated_Action exists."""
    for event in events:
        if _get(event, "session_id") != session_id:
            continue
        at = _get(event, "at")
        if at is None or at <= started_at:
            continue
        kind = _get(event, "kind")
        if kind == "UNGATED_ACTION":
            return True
        if kind in MUTATING_KINDS and _get(event, "decision") in APPROVED_DECISIONS:
            return True
    return False


def check_title(agent_session_id: str, check_run_id: str) -> str:
    return f"check/{agent_session_id}/{check_run_id}"


@dataclass(frozen=True)
class CheckResult:
    status: str  # PASSED | FAILED | TIMEOUT | OUT_OF_MEMORY | REFUSED
    exit_code: int | None
    duration_s: float
    stdout: bytes = b""
    stderr: bytes = b""
    code: str | None = None  # e.g. CHECK_UNCAPPED
    started_at: float = 0.0


def validate_timeout(timeout_s: int) -> int:
    if not MIN_TIMEOUT_S <= timeout_s <= MAX_TIMEOUT_S:
        raise CheckError(f"timeout must be {MIN_TIMEOUT_S}..{MAX_TIMEOUT_S} s")
    return timeout_s


def validate_cwd(root: Path, cwd: Path) -> Path:
    resolved = cwd.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise CheckError("working directory must be inside the Project_Root")
    return resolved


async def can_create_scope() -> bool:
    if shutil.which("systemd-run") is None:
        return False
    proc = await asyncio.create_subprocess_exec(
        "systemd-run", "--user", "--scope", "-q", "true",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    return await proc.wait() == 0


async def _drain(stream: asyncio.StreamReader | None, buf: bytearray) -> None:
    """Read a pipe into buf, keeping about the last TAIL_BYTES, so a kill loses nothing read."""
    if stream is None:
        return
    while chunk := await stream.read(65536):
        buf += chunk
        if len(buf) > 2 * TAIL_BYTES:
            del buf[:-TAIL_BYTES]


def _killpg(proc: asyncio.subprocess.Process) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


async def run_check(
    argv: list[str],
    *,
    root: Path,
    cwd: Path | None = None,
    timeout_s: int = DEFAULT_TIMEOUT_S,
    memory_bytes: int = DEFAULT_MEMORY_BYTES,
    allow_uncapped: bool = False,
) -> CheckResult:
    """Run argv (no shell) under the global lock. Refuses without a scope unless allowed."""
    if not argv:
        raise CheckError("empty argv")
    validate_timeout(timeout_s)
    workdir = validate_cwd(root, cwd or root)
    capped = await can_create_scope()
    if not capped and not allow_uncapped:
        return CheckResult("REFUSED", None, 0.0, code="CHECK_UNCAPPED", started_at=time.time())
    full = list(argv)
    if capped:
        full = [
            "systemd-run", "--user", "--scope", "-q",
            "-p", f"MemoryMax={memory_bytes}", "-p", "MemorySwapMax=0", *argv,
        ]
    async with _run_lock:
        started = time.time()
        t0 = time.monotonic()
        proc = await asyncio.create_subprocess_exec(
            *full, cwd=workdir, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, start_new_session=True,
        )
        out, err = bytearray(), bytearray()
        readers = [
            asyncio.ensure_future(_drain(proc.stdout, out)),
            asyncio.ensure_future(_drain(proc.stderr, err)),
        ]
        waiter = asyncio.ensure_future(proc.wait())
        everything = {waiter, *readers}
        try:
            _, pending = await asyncio.wait(everything, timeout=timeout_s)
        except asyncio.CancelledError:
            _killpg(proc)
            for task in everything:
                task.cancel()
            raise
        if pending:
            # Req 11.8: stop the process group, keep what it wrote before the kill (Req 11.5).
            _killpg(proc)
            _, still = await asyncio.wait(everything, timeout=_DRAIN_GRACE_S)
            for task in still:
                task.cancel()
            return CheckResult(
                "TIMEOUT", None, time.monotonic() - t0,
                bytes(out[-TAIL_BYTES:]), bytes(err[-TAIL_BYTES:]), started_at=started,
            )
        _killpg(proc)
        code = proc.returncode
        status = "PASSED" if code == 0 else "FAILED"
        if capped and code in _SIGKILL_CODES:  # SIGKILL from the cgroup OOM killer
            status = "OUT_OF_MEMORY"
        return CheckResult(
            status, code, time.monotonic() - t0,
            bytes(out[-TAIL_BYTES:]), bytes(err[-TAIL_BYTES:]), started_at=started,
        )
