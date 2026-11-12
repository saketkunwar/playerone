"""Backward-compatibility check for the multi-spec migration (task 1.3; Req 24.6).

Replays a recorded engine gate run (Tier 2 task 12.2, Wave 1) before and after the state files
are migrated to v2, and compares the results. Uses a local clone of the committed repository in
a temporary directory; the working tree is never touched.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capme_verification import specs
from capme_verification.harness import runner

REPO_ROOT = Path(__file__).resolve().parents[3]
TASK = "12.2"


def _committed(path: str) -> bytes | None:
    proc = subprocess.run(
        ["git", "show", f"HEAD:{path}"], cwd=REPO_ROOT, capture_output=True, check=False
    )
    return proc.stdout if proc.returncode == 0 else None


def test_every_recorded_entry_survives_migration_unchanged() -> None:
    """The real, committed v1 state files migrate without changing any status, timestamp or hash."""
    gate = _committed("verification/gate_status.json")
    hashes = _committed("verification/harness_hashes.json")
    if gate is None or hashes is None:
        pytest.skip("no committed state files")
    g1, h1 = json.loads(gate), json.loads(hashes)
    if g1.get("version") != 1:
        pytest.skip("committed state files are already v2")
    g2, h2 = specs.migrate_gate_doc(g1), specs.migrate_hashes_doc(h1)
    assert len(g2["tasks"]) == len(g1["tasks"]) and g1["tasks"]
    for k, rec in g1["tasks"].items():
        assert g2["tasks"][f"capme-engine/{k}"] == rec
    for k, entries in h1.items():
        assert h2[k if k == "_shared" else f"capme-engine/{k}"] == entries


def test_recorded_engine_gate_run_gives_the_same_result_after_migration(tmp_path: Path) -> None:
    clone = tmp_path / "clone"
    made = subprocess.run(
        ["git", "clone", "-q", "--local", "--no-hardlinks", str(REPO_ROOT), str(clone)],
        capture_output=True, check=False,
    )
    if made.returncode != 0 or not (clone / "tests/properties/python" / TASK).is_dir():
        pytest.skip("cannot clone the repository or task 12.2 has no committed harness")
    before = runner.run_locked_harness(clone, TASK, seed=1)
    if (clone / "verification/gate_status.json").exists():
        data = json.loads((clone / "verification/gate_status.json").read_text())
        if data.get("version") == 2:
            pytest.skip("the committed state is already v2; nothing to compare")
    changed = specs.migrate_all(clone)
    assert "harness_hashes.json" in changed and "gate_status.json" in changed
    after = runner.run_locked_harness(clone, TASK, seed=1)

    def shape(out: object) -> tuple[bool, bool, list[tuple[str, str]]]:
        return (out.passed, out.harness_tampered,  # type: ignore[attr-defined]
                sorted((o.oracle_name, o.outcome) for o in out.oracles))  # type: ignore[attr-defined]

    assert shape(before) == shape(after)
    assert before.passed and not before.harness_tampered
    for name in ("gate_status.json", "harness_hashes.json", "tier_registry.json"):
        assert (clone / "verification" / f"{name}.v1.bak").exists() or name == "tier_registry.json"
