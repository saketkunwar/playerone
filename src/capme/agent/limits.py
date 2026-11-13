"""Resource limits (component A17; Req 18.5, 18.6, 18.7). Pure helpers, no LLM calls."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

DEFAULT_MEMORY_MAX = "2G"
DEFAULT_MEMORY_FLOOR_BYTES = 2 * 1024**3
CONTEXT_WARNING_PERCENT = 80


def parse_mem_available(meminfo: str) -> int:
    """Return MemAvailable from /proc/meminfo text, in bytes (the file reports kB)."""
    for line in meminfo.splitlines():
        if line.startswith("MemAvailable:"):
            fields = line.split(":", 1)[1].split()
            if not fields:
                break
            value = int(fields[0])
            unit = fields[1].lower() if len(fields) > 1 else "b"
            factor = {"kb": 1024, "b": 1}.get(unit)
            if factor is None:
                raise ValueError(f"unsupported MemAvailable unit: {unit}")
            return value * factor
    raise ValueError("MemAvailable not found in meminfo")


def read_mem_available(meminfo: str | None = None, path: str | Path = "/proc/meminfo") -> int:
    """Read MemAvailable in bytes from `meminfo` text, or from the file at `path`."""
    text = meminfo if meminfo is not None else Path(path).read_text(encoding="utf-8")
    return parse_mem_available(text)


@dataclass(frozen=True)
class MemoryDecision:
    allowed: bool
    available: int
    floor: int
    code: str | None = None
    message: str = ""

    def __bool__(self) -> bool:
        return self.allowed


def check_memory_floor(available: int, floor: int = DEFAULT_MEMORY_FLOOR_BYTES) -> MemoryDecision:
    """Allow a child or Check_Run start only when available memory is at least the floor."""
    if available >= floor:
        return MemoryDecision(True, available, floor)
    return MemoryDecision(
        False, available, floor, "LOW_MEMORY", f"available memory {available} bytes is below the floor {floor}"
    )


def systemd_scope_prefix(memory_max: str = DEFAULT_MEMORY_MAX) -> list[str]:
    """Command prefix that runs a child in a user scope with a memory cap and swap disabled."""
    return [
        "systemd-run",
        "--user",
        "--scope",
        "-q",
        "-p",
        f"MemoryMax={memory_max}",
        "-p",
        "MemorySwapMax=0",
    ]


def scoped_command(command: Sequence[str], memory_max: str = DEFAULT_MEMORY_MAX) -> list[str]:
    return [*systemd_scope_prefix(memory_max), *command]


def context_warning(used: int, limit: int) -> bool:
    """True when reported context use is at or above 80 percent of the limit."""
    if limit <= 0:
        return False
    return used * 100 >= limit * CONTEXT_WARNING_PERCENT
