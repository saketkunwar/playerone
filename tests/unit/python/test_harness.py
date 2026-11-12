"""Unit tests for harness hashes, runner and telemetry. All work happens in temporary repos."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capme_verification.gate_status import read_json
from capme_verification.harness import hashes, runner, telemetry
from capme_verification.harness.runner import CommandResult

SECRET = "sk-ant-abcdefghijklmnop"


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("verification/\n__pycache__/\n")
    (r / "src").mkdir()
    (r / "src" / "keep.txt").write_text("x")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    return r


def _py_test(repo: Path, task: str, body: str, name: str = "test_p1.py") -> Path:
    d = repo / "tests" / "properties" / "python" / task
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(
        "import pytest\nfrom hypothesis import given, strategies as st\n" + body, encoding="utf-8"
    )
    return p


PASSING = "@given(st.integers())\ndef test_p1_roundtrip(x):\n    assert int(str(x)) == x\n"
FAILING = "@given(st.integers())\ndef test_p2_small(x):\n    assert x < 5\n"


def _lock(repo: Path, task: str) -> None:
    runner.install_shared_helpers(repo)
    hashes.lock_harness(repo, task)


def test_lock_without_harness_files_is_an_error(repo: Path) -> None:
    with pytest.raises(hashes.HarnessLockError):
        hashes.lock_harness(repo, "9.9")


def test_lock_records_files_and_shared_and_keeps_other_tasks(repo: Path) -> None:
    _py_test(repo, "1.1", PASSING)
    _py_test(repo, "2.2", PASSING)
    runner.install_shared_helpers(repo)
    hashes.lock_harness(repo, "1.1")
    out = hashes.lock_harness(repo, "2.2")
    assert out.ir_path == "verification/ir/2.2.json"
    assert [f.path for f in out.harness_files] == ["tests/properties/python/2.2/test_p1.py"]
    assert out.harness_files[0].language == "python"
    data = read_json(repo / hashes.HASHES_PATH)
    assert set(data) == {"capme-engine/1.1", "capme-engine/2.2", "_shared"}
    assert data["_shared"][0]["path"] == "tests/properties/python/conftest.py"
    assert len(data["capme-engine/1.1"][0]["sha256"]) == 64


def test_install_shared_helpers_never_overwrites(repo: Path) -> None:
    assert len(runner.install_shared_helpers(repo)) == 3
    conftest = repo / "tests/properties/python/conftest.py"
    conftest.write_text("# edited")
    assert runner.install_shared_helpers(repo) == []
    assert conftest.read_text() == "# edited"


def test_verify_hashes_detects_modified_missing_and_extra(repo: Path) -> None:
    p = _py_test(repo, "1.1", PASSING)
    _lock(repo, "1.1")
    rec = hashes.read_hashes(repo)
    assert hashes.verify_hashes(repo, "1.1", rec) == []
    p.write_text(p.read_text() + "\n# edit")
    _py_test(repo, "1.1", PASSING, name="test_extra.py")
    (repo / "tests/properties/python/conftest.py").unlink()
    problems = hashes.verify_hashes(repo, "1.1", rec)
    assert "modified: tests/properties/python/1.1/test_p1.py" in problems
    assert "extra: tests/properties/python/1.1/test_extra.py" in problems
    assert "missing: tests/properties/python/conftest.py" in problems
    assert hashes.verify_hashes(repo, "7.7", rec) == ["no recorded hashes for task 7.7"]


def test_run_passing_harness_reports_telemetry(repo: Path) -> None:
    _py_test(repo, "1.1", PASSING)
    _lock(repo, "1.1")
    out = runner.run_locked_harness(repo, "1.1", seed=7)
    assert out.passed and not out.harness_tampered
    (o,) = out.oracles
    assert o.outcome == "PASSED" and o.property_id == 1 and o.language == "python"
    assert o.hypothesis_examples_tried is not None and o.hypothesis_examples_tried >= 100
    assert o.seed == "7"
    assert not (repo / "verification/runs/1.1/1/redact.json").exists()
    assert (repo / "verification/runs/1.1/1/telemetry.jsonl").is_file()


def test_run_failing_harness_has_shrunk_counterexample(repo: Path) -> None:
    _py_test(repo, "1.1", FAILING)
    _lock(repo, "1.1")
    out = runner.run_locked_harness(repo, "1.1", seed=3)
    assert not out.passed
    (o,) = out.oracles
    assert o.outcome == "FAILED"
    assert o.counterexample is not None and "x=5" in o.counterexample
    assert o.hypothesis_examples_tried is not None and o.hypothesis_examples_tried > 0
    assert o.hypothesis_shrink_steps is not None


def test_tev1_skip_is_a_failure(repo: Path) -> None:
    _py_test(repo, "1.1", "@pytest.mark.skip(reason='tev1 unavailable')\n"
             "def test_p3_skipped():\n    pass\n")
    _lock(repo, "1.1")
    out = runner.run_locked_harness(repo, "1.1", seed=1)
    assert not out.passed
    assert all(o.outcome != "PASSED" for o in out.oracles)


def test_tampered_harness_still_runs_but_does_not_pass(repo: Path) -> None:
    p = _py_test(repo, "1.1", PASSING)
    _lock(repo, "1.1")
    p.write_text(p.read_text() + "\n# tamper\n")
    out = runner.run_locked_harness(repo, "1.1", seed=1)
    assert out.harness_tampered and not out.passed
    assert any(o.oracle_name == "test_p1_roundtrip" and o.outcome == "PASSED" for o in out.oracles)


def test_counterexample_is_redacted(repo: Path) -> None:
    _py_test(repo, "1.1", f"@given(st.just('{SECRET}'))\ndef test_p4_leak(s):\n    assert False\n")
    _lock(repo, "1.1")
    out = runner.run_locked_harness(repo, "1.1", seed=1, secret_values=[SECRET])
    (o,) = out.oracles
    assert o.counterexample is not None
    assert SECRET not in o.counterexample and "[REDACTED]" in o.counterexample


def test_missing_hash_record_is_tampering(repo: Path) -> None:
    _py_test(repo, "1.1", PASSING)
    runner.install_shared_helpers(repo)
    out = runner.run_locked_harness(repo, "1.1", seed=1)
    assert out.harness_tampered and not out.passed


def test_no_harness_directory_fails(repo: Path) -> None:
    out = runner.run_locked_harness(repo, "5.5", seed=1)
    assert not out.passed and out.oracles[0].outcome == "ERROR"


def test_seed_comes_from_task_state_and_defaults_are_stable(repo: Path) -> None:
    assert runner.seed_for("1.1", 1) == runner.seed_for("1.1", 1)
    state = repo / "verification/task_state/1.1.json"
    state.parent.mkdir(parents=True)
    state.write_text(json.dumps({"attempt": 2, "seed": "42"}))
    _py_test(repo, "1.1", PASSING)
    _lock(repo, "1.1")
    out = runner.run_locked_harness(repo, "1.1")
    assert out.oracles[0].seed == "42"
    assert (repo / "verification/runs/1.1/2/telemetry.jsonl").is_file()


def test_commands_per_language(tmp_path: Path) -> None:
    j = tmp_path / "j.xml"
    py, _ = runner.command_for("python", tmp_path, "1.1", 5, j)
    assert "--hypothesis-profile=capme-gate" in py and "--hypothesis-seed=5" in py
    ts, ts_cwd = runner.command_for("typescript", tmp_path, "1.1", 5, j)
    assert ts[:4] == ["npx", "--no-install", "vitest", "run"] and ts_cwd.name == "desktop"
    kt, _ = runner.command_for("kotlin", tmp_path, "1.1", 5, j)
    assert "capme.properties.1_1.*" in kt and "-Pcapme.seed=5" in kt


def test_typescript_and_kotlin_results_use_executor_output(repo: Path) -> None:
    for rel in ("tests/properties/desktop/1.1/a.test.ts", "tests/properties/android/1.1/A.kt"):
        f = repo / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("//")
    runner.install_shared_helpers(repo)
    hashes.lock_harness(repo, "1.1")
    seen: list[dict[str, str]] = []

    def fake(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        seen.append(env)
        lang = "typescript" if cmd[0] == "npx" else "kotlin"
        row = {"language": lang, "oracle_name": "P8.thing", "property_id": 8,
               "examples_tried": 200, "shrink_steps": 0, "counterexample": None,
               "seed": env["CAPME_SEED"], "wall_clock_ms": 3, "outcome": "PASSED"}
        with open(env["CAPME_TELEMETRY_PATH"], "a") as f:
            f.write(json.dumps(row) + "\n")
        return CommandResult(0, "", "")

    out = runner.run_locked_harness(repo, "1.1", seed=9, executor=fake)
    assert out.passed
    assert sorted(o.language for o in out.oracles) == ["kotlin", "typescript"]
    assert all("ANTHROPIC_API_KEY" not in e for e in seen)


def test_runner_failure_without_results_is_an_error(repo: Path) -> None:
    f = repo / "tests/properties/desktop/1.1/a.test.ts"
    f.parent.mkdir(parents=True)
    f.write_text("//")
    hashes.lock_harness(repo, "1.1")
    out = runner.run_locked_harness(
        repo, "1.1", seed=1, executor=lambda c, w, e, t: CommandResult(127, "", "npx missing"))
    assert not out.passed and out.oracles[0].outcome == "ERROR"
    assert "npx missing" in (out.oracles[0].counterexample or "")


def test_junit_skip_and_failure_are_not_passes(tmp_path: Path) -> None:
    xml = tmp_path / "j.xml"
    xml.write_text(
        '<testsuite><testcase name="a" time="0.5"/>'
        '<testcase name="b"><skipped message="no tev1"/></testcase>'
        '<testcase name="c"><failure message="boom"/></testcase></testsuite>')
    res = telemetry.build_results("kotlin", [], telemetry.read_junit(xml), {})
    assert [r.outcome for r in res] == ["PASSED", "ERROR", "FAILED"]
    assert res[0].wall_clock_ms == 500


def test_telemetry_worse_junit_outcome_wins_and_ir_is_applied(tmp_path: Path) -> None:
    ir = tmp_path / "ir.json"
    ir.write_text(json.dumps([{"property_id": 17, "oracle_type": "METAMORPHIC",
                               "mr_class": "IDEMPOTENT", "requirement_ids": ["3.1"]}]))
    xml = tmp_path / "j.xml"
    xml.write_text('<testsuite><testcase name="P17.x"><failure message="m"/></testcase></testsuite>')
    rows = [{"language": "typescript", "oracle_name": "P17.x", "property_id": 17,
             "examples_tried": 200, "shrink_steps": 0, "outcome": "PASSED"}]
    (r,) = telemetry.build_results(
        "typescript", rows, telemetry.read_junit(xml), telemetry.read_ir(ir))
    assert r.outcome == "FAILED" and r.oracle_type == "METAMORPHIC" and r.mr_class == "IDEMPOTENT"
    assert r.requirement_ids == ["3.1"]


def test_read_telemetry_skips_other_languages_and_bad_lines(tmp_path: Path) -> None:
    p = tmp_path / "t.jsonl"
    p.write_text('not json\n{"language":"kotlin","oracle_name":"k"}\n'
                 '{"language":"python","oracle_name":"p"}\n')
    assert [r["oracle_name"] for r in telemetry.read_telemetry(p, "python")] == ["p"]
    assert telemetry.read_telemetry(tmp_path / "none", "python") == []
