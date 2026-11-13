"""Unit tests for the hook CLI and the MCP server (task 2.6). Temporary repos only."""
from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import pytest

from capme_verification import hook, hook_payload, snapshots, tiers
from capme_verification.config import load_settings
from capme_verification.harness.runner import CommandResult
from capme_verification.schemas import OracleResult, RunHarnessOut
from capme_verification.server import build_server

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
- [ ] 1.3 (c) Vanilla
  - _Tier: 2_
  - _Tags: vanilla-tests_
- [ ] 1.4 Tier one
  - _Tier: 1_
- [ ] 1.5 Tier zero
  - _Tier: 0_
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q")
    git(r, "config", "user.email", "t@t")
    git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("verification/\n")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("x = 1\n")
    (r / "tasks.md").write_text(TASKS)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    tiers.sync(r / "tasks.md", r / "verification" / "tier_registry.json")
    return r


def ok_exec(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
    return CommandResult(0, "", "")


def bad_exec(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
    return CommandResult(1, "", "boom")


def payload(task_id: str | None) -> str:
    return json.dumps({} if task_id is None else {"taskId": task_id})


def pre(repo: Path, task_id: str | None, env: dict[str, str] = ENV) -> int:
    return hook.main(["pre"], stdin_text=payload(task_id), repo=repo, env=env)


def post(repo: Path, task_id: str, executor: hook.Executor = ok_exec) -> int:
    return hook.main(["post"], stdin_text=payload(task_id), repo=repo, env=ENV, executor=executor)


def status(repo: Path, task_id: str) -> dict[str, object]:
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    rec: dict[str, object] = data["tasks"]["capme-engine/" + task_id]
    return rec


def set_gate(repo: Path, tasks: dict[str, str]) -> None:
    recs = {k: {"status": v} for k, v in tasks.items()}
    (repo / "verification" / "gate_status.json").write_text(json.dumps({"version": 1, "tasks": recs}))


def test_payload_variants() -> None:
    assert hook_payload.parse('{"task": {"id": "2.6 Title"}}').task_id == "2.6"
    assert hook_payload.parse("not json").task_id is None
    assert hook_payload.parse('{"task_id": "3.1", "spec_path": "x"}').tasks_file == "x"


def test_pre_exit_codes(repo: Path) -> None:
    assert pre(repo, None) == 2
    assert pre(repo, "1.4", {}) == 2  # project id missing
    assert pre(repo, "1") == 0  # parent not gated
    (repo / "verification" / "gate_status.json").write_text("{nope")
    assert pre(repo, "1.4") == 2
    set_gate(repo, {})
    assert pre(repo, "1.4") == 0
    state = json.loads((repo / "verification" / "task_state" / "1.4.json").read_text())
    assert state["attempt"] == 1
    assert snapshots.resolve(repo, snapshots.snap_ref("1.4", 1, "base"))


def test_pre_blocks_on_earlier_tier2_failure_but_not_self(repo: Path) -> None:
    set_gate(repo, {"1.1": "FAILED"})
    assert pre(repo, "1.4") == 2
    set_gate(repo, {"1.4": "RERUN", "1.5": "FAILED"})
    assert pre(repo, "1.4") == 0
    set_gate(repo, {"1.1": "WAIVED"})
    assert pre(repo, "1.4") == 0


def test_pre_tier2_requires_locked_harness(repo: Path) -> None:
    assert pre(repo, "1.2") == 2
    assert pre(repo, "1.1") == 0  # locked-tests task needs no recorded harness


def test_pre_missing_registry_exits_2(repo: Path) -> None:
    (repo / "verification" / "tier_registry.json").unlink()
    assert pre(repo, "1.4") == 2


def test_post_tier1_pass_and_fail(repo: Path) -> None:
    assert pre(repo, "1.4") == 0
    (repo / "src" / "a.py").write_text("x = 2\n")
    assert post(repo, "1.4") == 0
    assert status(repo, "1.4")["status"] == "PASSED"
    assert pre(repo, "1.4") == 0
    (repo / "src" / "a.py").write_text("x = 3\n")
    assert post(repo, "1.4", bad_exec) == 0
    rec = status(repo, "1.4")
    assert rec["status"] == "FAILED" and rec["consecutive_failures"] == 1


def test_post_out_of_scope_fails_even_when_checks_pass(repo: Path) -> None:
    assert pre(repo, "1.4") == 0
    (repo / "README.md").write_text("hi\n")
    assert post(repo, "1.4") == 0
    rec = status(repo, "1.4")
    assert rec["status"] == "FAILED" and "README.md" in str(rec["reason"])


def test_post_vanilla_and_parent_leave_status_unchanged(repo: Path) -> None:
    assert post(repo, "1.3") == 0
    assert post(repo, "1") == 0
    assert not (repo / "verification" / "gate_status.json").exists()


def test_post_locked_tests_runs_lock_harness(repo: Path) -> None:
    assert pre(repo, "1.1") == 0
    assert post(repo, "1.1") == 0  # no harness written: lock fails closed
    assert status(repo, "1.1")["status"] == "FAILED"
    assert pre(repo, "1.1") == 0
    d = repo / "tests" / "properties" / "python" / "1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    assert post(repo, "1.1") == 0
    assert status(repo, "1.1")["status"] == "PASSED"
    hashes = json.loads((repo / "verification" / "harness_hashes.json").read_text())
    assert "capme-engine/1.2" in hashes


def test_post_unexpected_error_leaves_failed(repo: Path) -> None:
    assert pre(repo, "1.4") == 0
    (repo / "src" / "a.py").write_text("x = 9\n")

    def boom(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
        raise RuntimeError("x")

    assert post(repo, "1.4", boom) == 0
    rec = status(repo, "1.4")
    assert rec["status"] == "FAILED" and "RuntimeError" in str(rec["reason"])


def test_post_tier2_with_a_harness_that_cannot_run_is_failed(repo: Path) -> None:
    d = repo / "tests" / "properties" / "python" / "1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    assert hook.pipeline.lock_harness(repo, "1.2")
    assert pre(repo, "1.2") == 0
    assert post(repo, "1.2") == 0
    assert status(repo, "1.2")["status"] == "FAILED"  # the fake executor gives no JUnit: harness error


def test_third_consecutive_failure_sets_arbitrating(repo: Path) -> None:
    d = repo / "tests" / "properties" / "python" / "1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    hook.pipeline.lock_harness(repo, "1.2")
    for i in range(3):
        assert pre(repo, "1.2") == 0
        assert post(repo, "1.2") == 0
        assert status(repo, "1.2")["consecutive_failures"] == min(i + 1, 3)
    assert status(repo, "1.2")["status"] == "ARBITRATING"


def test_backfill_not_yet_available(repo: Path) -> None:
    assert hook.main(["backfill"], stdin_text="", repo=repo, env=ENV) == 2


def test_server_registers_tools(repo: Path) -> None:
    server = build_server(load_settings(ENV), repo)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {
        "lock_harness", "run_locked_harness", "run_mutation_gate", "log_oracle_event",
        "record_hardened_false_negative",
    }


def test_server_log_oracle_event_rejects_bad_event(repo: Path) -> None:
    settings = load_settings({**ENV, "VERIFICATION_LOG_PATH": str(repo / "log.jsonl")})
    server = build_server(settings, repo)
    res = asyncio.run(server.call_tool("log_oracle_event", {"event": {"x": 1}}))
    assert "SCHEMA" in str(res)
    assert not (repo / "log.jsonl").exists() or (repo / "log.jsonl").read_text() == ""


def test_default_log_path_is_relative_to_the_repo_not_cwd(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    d = repo / "tests" / "properties" / "python" / "1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    hook.pipeline.lock_harness(repo, "1.2")
    oracle = OracleResult(
        oracle_name="python.p1", property_id=1, oracle_type="PBT_INVARIANT", mr_class=None,
        requirement_ids=[], language="python", outcome="PASSED", counterexample=None,
        hypothesis_examples_tried=5, hypothesis_shrink_steps=0, seed="1", wall_clock_ms=3)
    monkeypatch.setattr(hook.pipeline, "run_locked_harness", lambda *a, **k: RunHarnessOut(
        passed=True, harness_tampered=False, oracles=[oracle]))
    assert pre(repo, "1.2") == 0
    assert post(repo, "1.2") == 0
    assert status(repo, "1.2")["status"] == "PASSED"
    assert (repo / "verification" / "log" / "verification_log.jsonl").stat().st_size > 0
    assert not (tmp_path / "verification").exists()  # the test's cwd (see conftest.py)
