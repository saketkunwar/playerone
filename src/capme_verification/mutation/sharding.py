"""Pure helpers for the sharded mutation report: line weights, shard split, patch, tally.

A shard is a set of changed lines. Mutants of one line always stay in one shard, because the unit
of assignment is the line. No LLM calls.
"""
from __future__ import annotations

import shutil
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from capme_verification.mutation import normalize

# Directories that no test of the suite needs; skipping them keeps shard copies small.
COPY_IGNORE = shutil.ignore_patterns(
    ".git", ".hypothesis", "__pycache__", ".mutmut-cache", ".venv", "node_modules",
    "pre-plans", "docs", "powers",
)

# mutmut statuses, by meaning. ``ok_suspicious`` is tested but is NOT counted as killed.
KILLED = "ok_killed"
TIMEOUT = "bad_timeout"
SURVIVED = "bad_survived"
SUSPICIOUS = "ok_suspicious"
TESTED: frozenset[str] = frozenset({KILLED, TIMEOUT, SURVIVED, SUSPICIOUS})


def on_changed_lines(
    raw: Iterable[normalize.RawMutant], lines: Mapping[str, set[int]]
) -> list[normalize.RawMutant]:
    """Raw mutants that sit on a changed line and are valid (not skipped)."""
    out: list[normalize.RawMutant] = []
    for r in raw:
        file = r.file.replace("\\", "/").removeprefix("./")
        if normalize.map_status("mutmut", r.status) is not None and r.line in lines.get(file, ()):
            out.append(r)
    return out


def count_by_line(
    raw: Iterable[normalize.RawMutant], lines: Mapping[str, set[int]]
) -> dict[tuple[str, int], int]:
    """Valid mutants per (file, line) on changed lines."""
    out: dict[tuple[str, int], int] = {}
    for r in on_changed_lines(raw, lines):
        key = (r.file.replace("\\", "/").removeprefix("./"), r.line)
        out[key] = out.get(key, 0) + 1
    return out


def split_lines(weights: Mapping[tuple[str, int], int], n: int) -> list[dict[str, set[int]]]:
    """Balance lines over at most ``n`` shards (greedy, heaviest line first, ties by name).

    Never returns an empty shard and never splits a line. ``n`` below 1 is treated as 1.
    """
    k = max(1, min(n, len(weights)))
    shards: list[dict[str, set[int]]] = [{} for _ in range(k)]
    load = [0] * k
    for (file, line), w in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0])):
        i = min(range(k), key=lambda j: (load[j], j))
        shards[i].setdefault(file, set()).add(line)
        load[i] += w
    return [s for s in shards if s]


def synthetic_patch(lines: Mapping[str, set[int]], root: Path) -> str:
    """A ``-U0`` patch that adds exactly ``lines``; mutmut's ``--use-patch-file`` reads only
    which new-file lines to mutate, so the text of the file is all it needs."""
    parts: list[str] = []
    for file in sorted(lines):
        src = (root / file).read_text(encoding="utf-8").splitlines()
        nums = sorted(n for n in lines[file] if 1 <= n <= len(src))
        if not nums:
            continue
        parts.append(f"diff --git a/{file} b/{file}\nindex 0000000..1111111 100644\n"
                     f"--- a/{file}\n+++ b/{file}\n")
        i = 0
        while i < len(nums):
            j = i
            while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
                j += 1
            first, count = nums[i], nums[j] - nums[i] + 1
            parts.append(f"@@ -{first - 1},0 +{first},{count} @@\n")
            parts.extend(f"+{src[n - 1]}\n" for n in range(nums[i], nums[j] + 1))
            i = j + 1
    return "".join(parts)


def copy_tree(src: Path, dst: Path) -> None:
    shutil.copytree(src, dst, symlinks=True, ignore=COPY_IGNORE)


def restore_sources(pristine: Path, shard: Path, files: Sequence[str]) -> None:
    """mutmut edits sources in place; a killed run can leave one mutated, which would make
    ``mutmut junitxml`` regenerate different mutants. Put the originals back."""
    for f in files:
        shutil.copyfile(pristine / f, shard / f)


@dataclass(frozen=True)
class Tally:
    """Counts over mutants on changed lines.

    ``killed`` = ok_killed + bad_timeout (timeouts counted as killed, as ``normalize`` does).
    ``suspicious`` (mutmut ok_suspicious) is tested but neither killed nor survived.
    ``untested`` = total - tested, so a shard that never reported counts here.
    """

    total: int
    tested: int
    killed: int
    timeouts: int
    survived: int
    suspicious: int
    untested: int
    kill_rate_all: float | None
    kill_rate_tested: float | None
    kill_rate_all_timeouts_not_killed: float | None
    kill_rate_tested_timeouts_not_killed: float | None

    def as_dict(self) -> dict[str, int | float | None]:
        return asdict(self)


def _div(a: int, b: int) -> float | None:
    return a / b if b else None


def tally(raw: Iterable[normalize.RawMutant], total: int) -> Tally:
    """``raw``: mutants reported by the shards (already limited to changed lines)."""
    statuses = [r.status for r in raw if r.status in TESTED]
    timeouts = statuses.count(TIMEOUT)
    ok = statuses.count(KILLED)
    survived = statuses.count(SURVIVED)
    suspicious = statuses.count(SUSPICIOUS)
    tested = len(statuses)
    total = max(total, tested)
    killed = ok + timeouts
    return Tally(
        total=total, tested=tested, killed=killed, timeouts=timeouts, survived=survived,
        suspicious=suspicious, untested=total - tested,
        kill_rate_all=_div(killed, total), kill_rate_tested=_div(killed, tested),
        kill_rate_all_timeouts_not_killed=_div(ok, total),
        kill_rate_tested_timeouts_not_killed=_div(ok, tested),
    )
