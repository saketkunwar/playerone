"""The Tier 2 post gate no longer runs or consults mutation testing.

Temporary repos only. The locked harness is replaced by fakes; the executor records every command
so the tests can show that mutmut is never started.
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from capme_verification import hook, pipeline_config, tiers
from capme_verification.harness.runner import CommandResult
from capme_verification.mutation import python_mutmut
from capme_verification.schemas import OracleResult, RunHarnessOut, ToolErrorOut

ENV = {
    "VERIFICATION_PROJECT_ID": "t",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}
TASKS = """\
- [ ] 1 Parent
  - _Tier: 2_
- [ ] 1.1 (a) Write locked tests
  - _Tier: 2_
  - _Tags: locked-tests_
- [ ] 1.2 (b) Implement
  - _Tier: 2_
- [ ] 1.3 (c) Implement more
  - _Tier: 2_
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


class Recorder:
    def __init__(self) -> None:
        self.cmds: list[list[str]] = []

    def __call__(self, cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        self.cmds.append(cmd)
        return CommandResult(0, "", "")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q")
    (r / ".gitignore").write_text("verification/\n")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("x = 1\n")
    (r / "tasks.md").write_text(TASKS)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    tiers.sync(r / "tasks.md", r / "verification" / "tier_registry.json")
    for tid in ("1.2", "1.3"):
        d = r / "tests" / "properties" / "python" / tid
        d.mkdir(parents=True)
        (d / "test_p.py").write_text("def test_x():\n    pass\n")
        assert hook.pipeline.lock_harness(r, tid)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "harness")
    return r


def oracle(outcome: str = "PASSED") -> OracleResult:
    return OracleResult(
        oracle_name="python.p1", property_id=1, oracle_type="PBT_INVARIANT", mr_class=None,
        requirement_ids=[], language="python", outcome=outcome,  # type: ignore[arg-type]
        counterexample=None if outcome == "PASSED" else "x=0",
        hypothesis_examples_tried=5, hypothesis_shrink_steps=0, seed="1", wall_clock_ms=3)


def harness(passed: bool = True, tampered: bool = False) -> RunHarnessOut:
    return RunHarnessOut(passed=passed, harness_tampered=tampered,
                         oracles=[oracle("PASSED" if passed else "FAILED")])


@pytest.fixture
def mutation_calls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Fail loudly (and record) if the gate reaches any mutation entry point."""
    calls: list[str] = []

    def trap(name: str):  # type: ignore[no-untyped-def]
        def fn(*a: object, **k: object) -> None:
            calls.append(name)
            raise AssertionError(f"{name} called by the post gate")
        return fn

    monkeypatch.setattr(hook.pipeline, "run_mutation_gate", trap("pipeline.run_mutation_gate"))
    monkeypatch.setattr(python_mutmut, "run_python_mutation", trap("run_python_mutation"))
    return calls


def fake_harness(monkeypatch: pytest.MonkeyPatch, h: RunHarnessOut | ToolErrorOut) -> None:
    monkeypatch.setattr(hook.pipeline, "run_locked_harness", lambda *a, **k: h)


def write_cfg(repo: Path, text: str) -> None:
    (repo / "verification").mkdir(exist_ok=True)
    (repo / "verification" / "pipeline.toml").write_text(text)


def run(repo: Path, task_id: str, ex: Recorder, i: int = 1) -> dict[str, object]:
    payload = json.dumps({"taskId": task_id})
    assert hook.main(["pre"], stdin_text=payload, repo=repo, env=ENV) == 0
    (repo / "src" / "a.py").write_text(f"x = {i + 1}\n")
    assert hook.main(["post"], stdin_text=payload, repo=repo, env=ENV, executor=ex) == 0
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    rec: dict[str, object] = data["tasks"]["capme-engine/" + task_id]
    return rec


def log_events(repo: Path) -> list[dict[str, object]]:
    p = repo / "verification" / "log" / "verification_log.jsonl"
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


def test_passes_when_harness_passes_and_never_runs_mutation(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    fake_harness(monkeypatch, harness())
    ex = Recorder()
    rec = run(repo, "1.2", ex)
    assert rec["status"] == "PASSED" and not rec.get("failing_oracles")
    assert mutation_calls == []
    assert not any("mutmut" in " ".join(c) for c in ex.cmds)
    assert "mutation" not in str(rec.get("reason") or "")
    out = capsys.readouterr().out
    assert ("mutation testing is not part of the gate; run `python -m "
            "capme_verification.mutation_report 1.2` for a report "
            "(see verification/pipeline.toml)") in out
    assert [e["oracle_name"] for e in log_events(repo)] == ["python.p1"]  # no mutation_gate event


def test_a_source_change_with_zero_or_any_mutants_cannot_fail_the_gate(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str]
) -> None:
    """Before: zero mutants or a low kill rate meant FAILED. Now mutation is not consulted."""
    fake_harness(monkeypatch, harness())
    for i in range(3):
        assert run(repo, "1.2", Recorder(), i)["status"] == "PASSED"
    assert mutation_calls == []


@pytest.mark.parametrize("h", [harness(passed=False), harness(passed=False, tampered=True)])
def test_failing_or_tampered_harness_still_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str], h: RunHarnessOut
) -> None:
    fake_harness(monkeypatch, h)
    rec = run(repo, "1.2", Recorder())
    assert rec["status"] == "FAILED" and "harness" in str(rec["reason"])
    assert mutation_calls == []


def test_harness_tool_error_still_fails(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str]
) -> None:
    fake_harness(monkeypatch, ToolErrorOut(code="RUN_HARNESS", message="no suite"))
    rec = run(repo, "1.2", Recorder())
    assert rec["status"] == "FAILED" and rec["failing_oracles"] == ["run_locked_harness"]


def test_out_of_scope_files_still_fail(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str]
) -> None:
    fake_harness(monkeypatch, harness())
    payload = json.dumps({"taskId": "1.2"})
    assert hook.main(["pre"], stdin_text=payload, repo=repo, env=ENV) == 0
    (repo / "README.md").write_text("hi\n")
    assert hook.main(["post"], stdin_text=payload, repo=repo, env=ENV, executor=Recorder()) == 0
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    assert data["tasks"]["capme-engine/1.2"]["status"] == "FAILED"
    assert "README.md" in str(data["tasks"]["capme-engine/1.2"]["reason"])


def test_harness_failures_still_reach_arbitrating(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str]
) -> None:
    fake_harness(monkeypatch, harness(passed=False))
    for i in range(3):
        rec = run(repo, "1.2", Recorder(), i)
    assert rec["status"] == "ARBITRATING" and rec["consecutive_failures"] == 3


def test_deprecated_report_only_key_is_accepted_and_ignored(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    write_cfg(repo, 'mutation_report_only_tasks = ["1.2"]\nmutation_threshold = 0.99\n')
    fake_harness(monkeypatch, harness())
    assert run(repo, "1.2", Recorder())["status"] == "PASSED"
    assert run(repo, "1.3", Recorder(), 2)["status"] == "PASSED"  # unlisted task behaves the same
    assert "REPORT_ONLY" not in capsys.readouterr().out
    assert all("REPORT_ONLY" not in str(e.get("notes")) for e in log_events(repo))


@pytest.mark.parametrize("text", [
    "this is = = not toml",
    'mutation_report_only_tasks = "1.2"\n',  # wrong type
    'mutation_report_only_task = ["1.2"]\n',  # unknown key
    "mutation_shards = 0\n",
    'mutation_shard_budget_s = "long"\n',
])
def test_broken_pipeline_toml_fails_closed_naming_the_file(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str], text: str
) -> None:
    write_cfg(repo, text)
    fake_harness(monkeypatch, harness())  # would pass without the broken config
    rec = run(repo, "1.2", Recorder())
    assert rec["status"] == "FAILED" and "pipeline.toml" in str(rec["reason"])


def test_missing_pipeline_toml_passes(
    repo: Path, monkeypatch: pytest.MonkeyPatch, mutation_calls: list[str]
) -> None:
    assert not (repo / "verification" / "pipeline.toml").exists()
    fake_harness(monkeypatch, harness())
    assert run(repo, "1.2", Recorder())["status"] == "PASSED"


def test_pipeline_toml_keys_and_defaults(tmp_path: Path) -> None:
    (tmp_path / "verification").mkdir()
    (tmp_path / "verification" / "pipeline.toml").write_text(
        'builder_model = "m"\nagent_model = "m"\ntoken_budget_per_task = 200000\n'
        'mutation_threshold = 0.85\nmutation_report_only_tasks = ["8.2"]\n'
        "mutation_shards = 4\nmutation_shard_budget_s = 300\n"
        "[hook_timeouts_s]\npre = 900\npost = 1800\n[price_per_mtok_usd]\n"
        '"m" = [3.0, 15.0]\n')
    cfg = pipeline_config.load_pipeline_config(tmp_path)
    assert cfg.mutation_report_only_tasks == ["8.2"]  # accepted, ignored
    assert (cfg.mutation_shards, cfg.mutation_shard_budget_s) == (4, 300)
    default = pipeline_config.load_pipeline_config(tmp_path / "nowhere")
    assert (default.mutation_shards, default.mutation_shard_budget_s) == (None, 480)
