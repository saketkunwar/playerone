from __future__ import annotations

import json
from pathlib import Path

import pytest

from capme_verification.gate_status import (
    StateFileError,
    read_gate_status,
    write_json_atomic,
)
from capme_verification.tiers import (
    is_stale,
    load_registry,
    lookup,
    main,
    parse_tasks_md,
    sync,
)

SAMPLE = """\
- [ ] 7. Parent
  - _Tier: 1_
  - _Requirements: 1.1_

  - [~] 7.3 Prune (TypeScript)
    - _Tier: 2_
    - _Tags: ui-layout, locked-tests_
    - _Stubs: a.ts::prune, a.ts::best_
    - _Requirements: 7.6, 7.7_

  - [ ]* 7.4 No tier here
    - _Requirements: 1.1_
"""


def test_parse_fields_and_omission() -> None:
    entries = parse_tasks_md(SAMPLE)
    assert [e.task_id for e in entries] == ["7", "7.3"]
    e = entries[1]
    assert e.tier == 2
    assert e.tags == ["ui-layout", "locked-tests"]
    assert e.stubs == ["a.ts::prune", "a.ts::best"]
    assert e.requirement_ids == ["7.6", "7.7"]
    assert e.title == "Prune (TypeScript)"


def test_sync_lookup_stale(tmp_path: Path) -> None:
    md = tmp_path / "tasks.md"
    md.write_text(SAMPLE)
    out = tmp_path / "v" / "tier_registry.json"
    reg = sync(md, out)
    assert lookup("7.3", out) is not None
    assert lookup("7.4", out) is None
    assert reg.tasks_before("7.3")[0].task_id == "7"
    assert not is_stale(reg, md)
    md.write_text(SAMPLE + "\n")
    assert is_stale(reg, md)


def test_registry_missing_or_unparsable(tmp_path: Path) -> None:
    p = tmp_path / "r.json"
    with pytest.raises(StateFileError, match="r.json"):
        load_registry(p)
    p.write_text("{nope")
    with pytest.raises(StateFileError, match="r.json"):
        load_registry(p)


def test_gate_status_absent_and_bad(tmp_path: Path) -> None:
    p = tmp_path / "gate_status.json"
    assert read_gate_status(p) == {}
    p.write_text("[")
    with pytest.raises(StateFileError, match="gate_status.json"):
        read_gate_status(p)


def test_write_json_atomic_roundtrip(tmp_path: Path) -> None:
    p = tmp_path / "d" / "x.json"
    write_json_atomic(p, {"version": 1, "tasks": {"1": {"status": "PASSED"}}})
    write_json_atomic(p, {"version": 1, "tasks": {}})
    assert json.loads(p.read_text()) == {"version": 1, "tasks": {}}
    assert not (tmp_path / "d" / "x.json.tmp").exists()


def test_cli_sync(tmp_path: Path) -> None:
    md = tmp_path / "t.md"
    md.write_text(SAMPLE)
    out = tmp_path / "o.json"
    assert main(["sync", str(md), "--out", str(out)]) == 0
    assert json.loads(out.read_text())["version"] == 1
