from pathlib import Path

from capme.inspect.report import inspect_project, render_text


def test_stale_registry_is_not_ready(tmp_path: Path) -> None:
    t = tmp_path / ".kiro/specs/s/tasks.md"
    t.parent.mkdir(parents=True)
    t.write_text("### A\n- [ ] 1. x\n  - _Tier: 0_\n")
    r = tmp_path / "verification/tier_registry.json"
    r.parent.mkdir()
    r.write_text('{"version": 2, "specs": {"s": {"tasks_md_sha256": "bad", "tasks": []}}}')
    rep = inspect_project(tmp_path)
    assert rep["verdict"] == "NOT READY"
    assert "stale" in render_text(rep)


def test_empty_project_is_ready(tmp_path: Path) -> None:
    assert inspect_project(tmp_path)["verdict"] == "READY"


def test_gate_keyed_on_b_task_covers_parent_a_and_c(tmp_path):  # type: ignore[no-untyped-def]
    import json

    from capme.inspect.report import inspect_project

    spec = tmp_path / ".kiro" / "specs" / "s"
    spec.mkdir(parents=True)
    spec.joinpath("tasks.md").write_text(
        "### W\n\n- [x] 1. P\n  - _Tier: 2_\n\n  - [x] 1.1 (a) Tests\n    - _Tier: 2_\n\n"
        "  - [x] 1.2 (b) Impl\n    - _Tier: 2_\n\n  - [x] 1.3 (c) Vanilla\n    - _Tier: 2_\n"
    )
    (tmp_path / "verification").mkdir()
    gate = tmp_path / "verification" / "gate_status.json"
    gate.write_text(json.dumps({"version": 2, "tasks": {"s/1.2": {"status": "PASSED"}}}))
    r = inspect_project(tmp_path)
    assert r["verdict"] == "READY" and r["reasons"] == []
    assert {t["id"]: t["gate"] for t in r["specs"]["s"]["tasks"]} == {
        "1": "PASSED", "1.1": "PASSED", "1.2": "PASSED", "1.3": "PASSED"}
    gate.write_text(json.dumps({"version": 2, "tasks": {"s/1.2": {"status": "FAILED"}}}))
    r = inspect_project(tmp_path)
    assert r["verdict"] == "NOT READY" and len(r["reasons"]) == 4
    gate.write_text(json.dumps({"version": 2, "tasks": {}}))
    assert len(inspect_project(tmp_path)["reasons"]) == 4  # still missing everywhere
