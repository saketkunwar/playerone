"""Critical_Scope syntax and intersection (design component 12; Req 13.3).

Scopes and targets are ``/``-separated paths. Segments match case-sensitively, ``*`` matches
exactly one segment and ``**`` matches zero or more. A scope denotes the subtree rooted at its
path, so a target intersects a pattern when some path matching the pattern is a prefix of the
target or has the target as a prefix.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache


def _validate_path(path: str, what: str) -> tuple[str, ...]:
    if not path:
        raise ValueError(f"{what} must not be empty")
    segments = tuple(path.split("/"))
    if any(s == "" for s in segments):
        raise ValueError(f"{what} must not contain empty segments")
    if any(s == ".." for s in segments):
        raise ValueError(f"{what} must not contain '..' segments")
    return segments


@dataclass(frozen=True)
class CriticalScope:
    pattern: str  # from config `critical_scopes = ["prod/**", "*/billing/**"]`

    def __post_init__(self) -> None:
        _validate_path(self.pattern, "critical scope pattern")


@lru_cache(maxsize=4096)
def _intersects(pattern: tuple[str, ...], target: tuple[str, ...], i: int, j: int) -> bool:
    if i == len(pattern) or j == len(target):
        return True
    head = pattern[i]
    if head == "**":
        return _intersects(pattern, target, i + 1, j) or _intersects(pattern, target, i, j + 1)
    if head == "*" or head == target[j]:
        return _intersects(pattern, target, i + 1, j + 1)
    return False


def intersects(scope: CriticalScope, target_scope: str) -> bool:
    """True for the RCC8 relations PO, EQ, TPP, NTPP, TPPi and NTPPi; false for DC and EC."""
    pattern = _validate_path(scope.pattern, "critical scope pattern")
    target = _validate_path(target_scope, "target scope")
    return _intersects(pattern, target, 0, 0)
