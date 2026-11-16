"""Child process wrapper for ``kiro-cli acp`` (component A2; Req 3.1, 3.2, 3.5, 3.12)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
import subprocess
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from capme.security.redact import MIN_SECRET_LENGTH, redact
from capme.agent.backends.kiro.acp import STREAM_LIMIT

log = logging.getLogger(__name__)

KIRO_ENGINE_ARGS = ("--agent-engine", "v3")
STDERR_RING_LINES = 200
STDERR_SHOWN_LINES = 20  # Req 3.12

_ALLOWED_ENV = re.compile(r"^(?:HOME|PATH|LANG|LC_ALL|TERM|XDG_.*|KIRO_.*)$")


def kiro_argv(project: object, kiro_bin: str) -> list[str]:
    """Constant argv. No Project field reaches it; none of the trust flags is ever passed."""
    return [kiro_bin, "acp", *KIRO_ENGINE_ARGS]


def scrubbed_env(
    parent_env: Mapping[str, str] | None = None, secrets: Iterable[str] = ()
) -> dict[str, str]:
    """Allow-listed names only, minus any variable that holds a configured secret (Req 3.5).

    A variable holds a secret when its value is the secret or contains it (``KIRO_X=Bearer <token>``).
    """
    source = os.environ if parent_env is None else parent_env
    # Values under the redactor's minimum are not secrets it can handle, and as a substring they would drop
    # nearly every variable.
    secret_values = {s for s in secrets if len(s) >= MIN_SECRET_LENGTH}
    return {
        name: value
        for name, value in source.items()
        if _ALLOWED_ENV.fullmatch(name) is not None and not any(s in value for s in secret_values)
    }


_scope_probe: bool | None = None


def scope_available() -> bool:
    """Whether ``systemd-run --user --scope`` works; probed once."""
    global _scope_probe
    if _scope_probe is None:
        try:
            done = subprocess.run(
                ["systemd-run", "--user", "--scope", "-q", "true"],
                capture_output=True,
                timeout=10,
                check=False,
            )
            _scope_probe = done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            _scope_probe = False
    return _scope_probe


def scope_prefix(memory_max: str | None, unit: str, available: bool | None = None) -> list[str]:
    """``systemd-run`` prefix limiting memory, or [] when scopes are unavailable."""
    ok = scope_available() if available is None else available
    if not ok or not memory_max:
        return []
    return [
        "systemd-run", "--user", "--scope", "-q",
        "-p", f"MemoryMax={memory_max}", "-p", "MemorySwapMax=0",
        "--unit", unit,
    ]  # fmt: skip


class StderrRing:
    """Last 200 stderr lines, redacted on entry (Req 3.12)."""

    def __init__(self, size: int = STDERR_RING_LINES) -> None:
        self._lines: deque[str] = deque(maxlen=size)

    def add(self, line: str) -> str:
        clean = redact(line.rstrip("\r\n"))
        self._lines.append(clean)
        return clean

    def tail(self, count: int = STDERR_SHOWN_LINES) -> list[str]:
        return list(self._lines)[-count:]


@dataclass
class ProcessRow:
    """What L3 ``agent_processes`` records before the first stdin write (Req 19.3)."""

    pid: int
    pgid: int
    unit: str
    agent_session_id: str = ""  # the session the child belongs to; "" when unknown


ProcessRecorder = Callable[[ProcessRow], Awaitable[None]]


class KiroProcess:
    def __init__(self, proc: asyncio.subprocess.Process, unit: str) -> None:
        self.proc = proc
        self.unit = unit
        self.stderr = StderrRing()
        self._stderr_task: asyncio.Task[None] | None = None

    @classmethod
    async def spawn(
        cls,
        argv: list[str],
        *,
        cwd: str,
        env: dict[str, str],
        unit: str,
        recorder: ProcessRecorder | None = None,
        agent_session_id: str = "",
    ) -> KiroProcess:
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
            env=env,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
            limit=STREAM_LIMIT,
        )
        child = cls(proc, unit)
        if recorder is not None:
            try:
                await recorder(ProcessRow(proc.pid, os.getpgid(proc.pid), unit, agent_session_id))
            except Exception:
                await child.terminate()
                raise
        child._stderr_task = asyncio.create_task(child._drain_stderr())
        return child

    async def _drain_stderr(self) -> None:
        stream: Any = self.proc.stderr
        while stream is not None:
            try:
                raw = await stream.readline()
            except (ValueError, OSError):
                continue
            if not raw:
                return
            log.info("kiro-cli stderr: %s", self.stderr.add(raw.decode("utf-8", "replace")))

    @property
    def returncode(self) -> int | None:
        return self.proc.returncode

    async def terminate(self, grace_s: float = 3.0) -> None:
        """Stop the whole process group: SIGTERM, then SIGKILL after ``grace_s``."""
        proc = self.proc
        if proc.returncode is None:
            self._signal(signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), grace_s)
            except TimeoutError:
                self._signal(signal.SIGKILL)
                await proc.wait()
        if self._stderr_task is not None:
            self._stderr_task.cancel()
            await asyncio.gather(self._stderr_task, return_exceptions=True)

    def _signal(self, sig: signal.Signals) -> None:
        try:
            os.killpg(self.proc.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
