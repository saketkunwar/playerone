"""Vanilla tests for the Spec_Inspector (A18, Req 21.1-21.6)."""
from __future__ import annotations

import hashlib
import json
import socket
import subprocess
import sys
from pathlib import Path

import pytest

from capme.inspect import compute_verdict, inspect_project, render_text
from capme.inspect.__main__ import main
from capme.inspect.parser import parse_tasks_md

TASKS = """# Plan

### Alpha
- [x] 1. Done task
  - _Tier: 2_
  - _Requirements: 1.1_
- [ ] 2. Open task
  - _Tier: 1_
- [ ]* 3. Optional open

> ON HOLD until later
### Beta
> ON HOLD waiting
- [ ] 4. Held task
  - _Tier: 0_
"""


def make_project(
    tmp_path: Path,
    tasks: str = TASKS,
    gate: dict | None = None,
    registry: dict | str | None = "match",
    spec: str = "demo",
) -> Path:
    d = tmp_path / ".kiro" / "specs" / spec
    d.mkdir(parents=True)
    (d / "tasks.md").write_text(tasks, encoding="utf-8")
    v = tmp_path / "verification"
    v.mkdir()
    if gate is not None:
        (v / "gate_status.json").write_text(json.dumps(gate))
    if registry is not None:
        h = hashlib.sha256(tasks.encode()).hexdigest()
        if registry == "match":
            registry = {"specs": {spec: {"tasks_md_sha256": h}}}
        elif registry == "stale":
            registry = {"specs": {spec: {"tasks_md_sha256": "0" * 64}}}
        (v / "tier_registry.json").write_text(json.dumps(registry))
    return tmp_path


def gate_v2(**entries: str) -> dict:
    return {"version": 2, "tasks": {k.replace("_", "/", 1).replace("__", "."): {"status": v} for k, v in entries.items()}}


# ---------- parser ----------

def test_parser_tasks_and_flags() -> None:
    p = parse_tasks_md(TASKS)
    by = {t.id: t for t in p.tasks}
    assert set(by) == {"1", "2", "3", "4"}
    assert by["1"].checked and not by["1"].optional and by["1"].tier == 2
    assert not by["2"].checked and by["2"].tier == 1
    assert by["3"].optional and not by["3"].checked and by["3"].tier is None
    assert by["1"].section == "Alpha"


def test_parser_dotted_ids_and_in_progress_markers() -> None:
    p = parse_tasks_md("### S\n  - [x] 1.2 Sub\n  - [-] 1.3. Other\n  - [~] 1.4 Third\n")
    assert [t.id for t in p.tasks] == ["1.2", "1.3", "1.4"]
    assert [t.checked for t in p.tasks] == [True, False, False]


def test_parser_on_hold_only_before_first_task() -> None:
    p = parse_tasks_md(TASKS)
    sections = {s.name: s for s in p.sections}
    assert sections["Beta"].on_hold is True
    assert sections["Alpha"].on_hold is False


def test_parser_malformed_metadata_reports_line() -> None:
    text = "### S\n- [ ] 1. T\n  - _Tier: 2_ trailing text\n  - _Requirements: 1.1_\n"
    p = parse_tasks_md(text, file="x/tasks.md")
    assert len(p.malformed) == 1
    m = p.malformed[0]
    assert m.file == "x/tasks.md"
    assert m.line == 3


@pytest.mark.parametrize("name", ["Tier", "Tags", "Requirements", "Stubs"])
def test_parser_malformed_for_each_metadata_kind(name: str) -> None:
    p = parse_tasks_md(f"### S\n- [ ] 1. T\n  - _{name}: a_ junk\n")
    assert [m.line for m in p.malformed] == [3]


def test_parser_invalid_tier_value_is_malformed() -> None:
    p = parse_tasks_md("### S\n- [ ] 1. T\n  - _Tier: 7_\n")
    assert len(p.malformed) == 1
    assert p.tasks[0].tier is None


def test_parser_well_formed_has_no_malformed() -> None:
    assert parse_tasks_md(TASKS).malformed == []


# ---------- verdict ----------

def _parsed(text: str):
    return {"s": parse_tasks_md(text)}


def test_verdict_ready() -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 2_\n")
    v, reasons = compute_verdict(specs, {"s/1": "PASSED"}, False, 0)
    assert v == "READY" and reasons == []


def test_verdict_not_ready_missing_gate() -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 2_\n")
    v, reasons = compute_verdict(specs, {"s/1": None}, False, 0)
    assert v == "NOT READY" and reasons


@pytest.mark.parametrize("status", ["FAILED", "PENDING", "RUNNING", "ARBITRATED"])
def test_verdict_not_ready_bad_gate_status(status: str) -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 2_\n")
    assert compute_verdict(specs, {"s/1": status}, False, 0)[0] == "NOT READY"


def test_verdict_waived_ticked_tier2_is_not_blocker() -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 2_\n")
    v, _ = compute_verdict(specs, {"s/1": "WAIVED"}, False, 1)
    assert v == "READY WITH GAPS"


def test_verdict_unticked_tier2_without_gate_is_fine() -> None:
    specs = _parsed("### A\n- [ ] 1. T\n  - _Tier: 2_\n")
    assert compute_verdict(specs, {}, False, 0)[0] == "READY"


def test_verdict_tier1_ticked_without_gate_is_fine() -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 1_\n")
    assert compute_verdict(specs, {}, False, 0)[0] == "READY"


def test_verdict_stale_registry_is_not_ready() -> None:
    specs = _parsed("### A\n- [x] 1. T\n")
    v, reasons = compute_verdict(specs, {}, True, 0)
    assert v == "NOT READY"
    assert any("stale" in r.lower() for r in reasons)


def test_verdict_open_optional_in_finished_section_is_gap() -> None:
    specs = _parsed("### A\n- [x] 1. T\n- [ ]* 2. Opt\n")
    assert compute_verdict(specs, {}, False, 0)[0] == "READY WITH GAPS"


def test_verdict_open_optional_in_unfinished_section_is_ready() -> None:
    specs = _parsed("### A\n- [ ] 1. T\n- [ ]* 2. Opt\n")
    assert compute_verdict(specs, {}, False, 0)[0] == "READY"


def test_verdict_done_optional_is_ready() -> None:
    specs = _parsed("### A\n- [x] 1. T\n- [x]* 2. Opt\n")
    assert compute_verdict(specs, {}, False, 0)[0] == "READY"


def test_verdict_not_ready_beats_gaps() -> None:
    specs = _parsed("### A\n- [x] 1. T\n  - _Tier: 2_\n- [ ]* 2. Opt\n")
    assert compute_verdict(specs, {"s/1": None}, False, 2)[0] == "NOT READY"


# ---------- report ----------

def test_report_counts_per_section(tmp_path: Path) -> None:
    root = make_project(tmp_path, gate={"version": 2, "tasks": {"demo/1": {"status": "PASSED"}}})
    r = inspect_project(root)
    spec = r["specs"]["demo"]
    assert spec["done"] == 1 and spec["open"] == 2 and spec["optional"] == 1
    secs = {s["name"]: s for s in spec["sections"]}
    assert secs["Alpha"]["done"] == 1
    assert secs["Alpha"]["open"] == 1
    assert secs["Alpha"]["optional_open"] == 1
    assert secs["Alpha"]["tiers"] == {"1": 1, "2": 1}
    assert secs["Beta"]["on_hold"] is True
    assert secs["Alpha"]["on_hold"] is False


def test_report_verdict_ready_with_gate_passed(tmp_path: Path) -> None:
    tasks = "### A\n- [x] 1. T\n  - _Tier: 2_\n"
    root = make_project(tmp_path, tasks=tasks, gate={"version": 2, "tasks": {"demo/1": {"status": "PASSED"}}})
    r = inspect_project(root)
    assert r["verdict"] == "READY"
    assert r["gate"]["by_status"] == {"PASSED": 1}
    assert r["tier_registry"]["stale"] is False


def test_report_not_ready_without_gate_entry(tmp_path: Path) -> None:
    tasks = "### A\n- [x] 1. T\n  - _Tier: 2_\n"
    root = make_project(tmp_path, tasks=tasks, gate={"version": 2, "tasks": {}})
    r = inspect_project(root)
    assert r["verdict"] == "NOT READY"
    assert r["specs"]["demo"]["tasks"][0]["gate"] is None


def test_report_v1_gate_format_keyed_by_task_id(tmp_path: Path) -> None:
    tasks = "### A\n- [x] 1. T\n  - _Tier: 2_\n"
    root = make_project(tmp_path, tasks=tasks, gate={"tasks": {"1": {"status": "PASSED"}}})
    assert inspect_project(root)["verdict"] == "READY"


def test_report_stale_registry(tmp_path: Path) -> None:
    root = make_project(tmp_path, tasks="### A\n- [x] 1. T\n", gate={"version": 2, "tasks": {}}, registry="stale")
    r = inspect_project(root)
    assert r["tier_registry"]["stale"] is True
    assert r["tier_registry"]["stale_specs"] == ["demo"]
    assert r["verdict"] == "NOT READY"


def test_report_registry_changes_when_tasks_edited(tmp_path: Path) -> None:
    root = make_project(tmp_path, tasks="### A\n- [x] 1. T\n", gate={"version": 2, "tasks": {}})
    assert inspect_project(root)["tier_registry"]["stale"] is False
    p = root / ".kiro" / "specs" / "demo" / "tasks.md"
    p.write_text(p.read_text() + "- [ ] 2. New\n")
    assert inspect_project(root)["tier_registry"]["stale"] is True


def test_report_waived_counts_to_gaps(tmp_path: Path) -> None:
    tasks = "### A\n- [x] 1. T\n  - _Tier: 2_\n"
    root = make_project(tmp_path, tasks=tasks, gate={"version": 2, "tasks": {"demo/1": {"status": "WAIVED"}}})
    r = inspect_project(root)
    assert r["verdict"] == "READY WITH GAPS"
    assert r["gate"]["by_status"] == {"WAIVED": 1}


def test_report_no_gate_or_registry_files(tmp_path: Path) -> None:
    root = make_project(tmp_path, tasks="### A\n- [ ] 1. T\n", gate=None, registry=None)
    r = inspect_project(root)
    assert r["gate"]["present"] is False
    assert r["tier_registry"]["present"] is False
    assert r["verdict"] == "READY"


def test_report_no_specs_dir(tmp_path: Path) -> None:
    r = inspect_project(tmp_path)
    assert r["specs"] == {}
    assert r["verdict"] == "READY"


def test_report_multiple_specs(tmp_path: Path) -> None:
    make_project(tmp_path, tasks="### A\n- [x] 1. T\n", gate=None, registry=None, spec="one")
    d = tmp_path / ".kiro" / "specs" / "two"
    d.mkdir(parents=True)
    (d / "tasks.md").write_text("### B\n- [ ] 1. U\n")
    r = inspect_project(tmp_path)
    assert set(r["specs"]) == {"one", "two"}
    assert r["specs"]["two"]["open"] == 1


def test_report_lists_malformed_with_file_and_line(tmp_path: Path) -> None:
    tasks = "### A\n- [ ] 1. T\n  - _Tier: 2_ oops\n"
    root = make_project(tmp_path, tasks=tasks, gate=None, registry=None)
    m = inspect_project(root)["specs"]["demo"]["malformed"]
    assert len(m) == 1
    assert m[0]["line"] == 3
    assert m[0]["file"].endswith("tasks.md")


def test_report_corrupt_gate_file_does_not_crash(tmp_path: Path) -> None:
    root = make_project(tmp_path, tasks="### A\n- [ ] 1. T\n", gate=None, registry=None)
    (root / "verification" / "gate_status.json").write_text("{not json")
    r = inspect_project(root)
    assert r["verdict"] == "READY"


def test_report_is_json_serialisable(tmp_path: Path) -> None:
    root = make_project(tmp_path, gate={"version": 2, "tasks": {}})
    json.dumps(inspect_project(root))


def test_render_text_mentions_verdict_and_malformed(tmp_path: Path) -> None:
    tasks = "### A\n- [x] 1. T\n  - _Tier: 2_\n  - _Tags: a_ x\n"
    root = make_project(tmp_path, tasks=tasks, gate={"version": 2, "tasks": {}})
    out = render_text(inspect_project(root))
    assert "NOT READY" in out
    assert "malformed" in out
    assert "ON HOLD" not in out


def test_render_text_marks_on_hold(tmp_path: Path) -> None:
    root = make_project(tmp_path, gate=None, registry=None)
    assert "ON HOLD" in render_text(inspect_project(root))


# ---------- read-only (Req 21.5) ----------

def _snapshot(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def test_inspect_writes_nothing(tmp_path: Path) -> None:
    root = make_project(tmp_path, gate={"version": 2, "tasks": {}})
    before = _snapshot(root)
    inspect_project(root)
    assert _snapshot(root) == before


def test_inspect_makes_no_network_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> None:
        raise AssertionError("network used")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(socket, "create_connection", boom)
    root = make_project(tmp_path, gate={"version": 2, "tasks": {}})
    inspect_project(root)


# ---------- CLI (Req 21.6) ----------

def test_cli_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_project(tmp_path, tasks="### A\n- [ ] 1. T\n", gate=None, registry=None)
    assert main([str(root)]) == 0
    assert "Verdict: READY" in capsys.readouterr().out


def test_cli_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root = make_project(tmp_path, tasks="### A\n- [ ] 1. T\n", gate=None, registry=None)
    assert main([str(root), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["verdict"] == "READY"
    assert "demo" in data["specs"]


def test_cli_module_entry_point(tmp_path: Path) -> None:
    root = make_project(tmp_path, tasks="### A\n- [ ] 1. T\n", gate=None, registry=None)
    res = subprocess.run(
        [sys.executable, "-m", "capme.inspect", str(root)], capture_output=True, text=True, timeout=60
    )
    assert res.returncode == 0
    assert "Verdict" in res.stdout
