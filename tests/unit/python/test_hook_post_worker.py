"""Detached post-hook worker: ``hook post`` returns at once and a background process finishes the gate."""
from __future__ import annotations

import fcntl
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from capme_verification import hook, tiers

ENV = {
    "VERIFICATION_PROJECT_ID": "t",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
    "PATH": os.environ.get("PATH", ""),
}
TASKS = """\
- [ ] 1 Parent
  - _Tier: 2_
- [ ] 1.2 (b) Implement
  - _Tier: 2_
- [ ] 1.4 Tier one
  - _Tier: 1_
- [ ] 1.5 Tier one more
  - _Tier: 1_
"""


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Iterator[Path]:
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
    yield r
    # no test may leave a worker behind
    for marker in (r / "verification" / "task_state").glob("*.worker.json"):
        pid = json.loads(marker.read_text())["pid"]
        if isinstance(pid, int) and pid > 1 and hook._pid_alive(pid):
            os.kill(pid, 9)


def main(mode: str, repo: Path, task_id: str, env: dict[str, str] = ENV) -> int:
    return hook.main([mode], stdin_text=json.dumps({"taskId": task_id}), repo=repo, env=env)


def record(repo: Path, task_id: str) -> dict[str, object]:
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    rec: dict[str, object] = data["tasks"]["capme-engine/" + task_id]
    return rec


def wait_final(repo: Path, task_id: str, timeout: float = 60.0) -> dict[str, object]:
    deadline = time.monotonic() + timeout
    marker = repo / "verification" / "task_state" / f"{task_id}.worker.json"
    while time.monotonic() < deadline:
        if not marker.exists():
            return record(repo, task_id)
        time.sleep(0.1)
    raise AssertionError("worker did not finish")


def test_post_returns_at_once_and_worker_writes_final_status(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (repo / "verification").mkdir(exist_ok=True)
    lock = open(repo / "verification" / "gate_status.json.lock", "a+b")  # before base: in scope
    assert main("pre", repo, "1.4") == 0
    (repo / "src" / "data.txt").write_text("x = 2\n")
    # Hold the Gate_Status_File lock from just before the worker starts, so the worker is
    # provably still running while the pessimistic record is inspected.
    real_spawn = hook._spawn_worker

    def spawn_locked(*a: object, **k: object) -> int | None:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        return real_spawn(*a, **k)  # type: ignore[arg-type]

    monkeypatch.setattr(hook, "_spawn_worker", spawn_locked)
    t0 = time.monotonic()
    try:
        assert main("post", repo, "1.4") == 0
        elapsed = time.monotonic() - t0
        assert elapsed < 10
        data = json.loads((repo / "verification" / "gate_status.json").read_text())
        rec = data["tasks"]["capme-engine/1.4"]
        assert rec["status"] == "FAILED" and rec["reason"].startswith(hook.GATE_IN_PROGRESS)
        assert hook.live_worker(repo, "1.4") is not None
    finally:
        fcntl.flock(lock.fileno(), fcntl.LOCK_UN)
        lock.close()
    final = wait_final(repo, "1.4")
    assert final["status"] == "PASSED" and final["reason"] is None
    log = (repo / hook.log_path("1.4", 1)).read_text()
    assert "gate worker start" in log and "gate worker end" in log and "task 1.4: PASSED" in log


def test_pessimistic_failed_names_the_background_log(repo: Path) -> None:
    assert main("pre", repo, "1.4") == 0
    job = hook._post_begin(repo, hook.hook_payload.parse('{"taskId": "1.4"}'), background=True)
    assert isinstance(job, hook.PostJob)
    rec = record(repo, "1.4")
    assert rec["status"] == "FAILED"
    assert "background" in str(rec["reason"]) and hook.log_path("1.4", 1) in str(rec["reason"])


def test_second_post_does_not_spawn_while_a_worker_is_live(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main("pre", repo, "1.4") == 0
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "post-worker"],
        stdin=subprocess.DEVNULL)
    try:
        hook.write_json_atomic(hook._worker_path(repo, "1.4"),
                               {"pid": sleeper.pid, "started_utc": "x", "attempt": 1})
        spawned: list[object] = []
        monkeypatch.setattr(hook, "_spawn_worker", lambda *a, **k: spawned.append(a) or 1)
        assert main("post", repo, "1.4") == 0
        assert spawned == []
        assert not (repo / "verification" / "gate_status.json").exists()  # status left as is
        assert "already running" in capsys.readouterr().out
    finally:
        sleeper.kill()
        sleeper.wait()


def test_dead_pid_marker_is_stale(repo: Path) -> None:
    done = subprocess.Popen([sys.executable, "-c", "pass"])
    done.wait()
    marker = hook._worker_path(repo, "1.4")
    hook.write_json_atomic(marker, {"pid": done.pid, "started_utc": "x", "attempt": 1})
    assert hook.live_worker(repo, "1.4") is None
    assert main("pre", repo, "1.4") == 0
    (repo / "src" / "data.txt").write_text("x = 3\n")
    assert main("post", repo, "1.4") == 0  # a new worker starts despite the stale marker
    assert wait_final(repo, "1.4")["status"] == "PASSED"
    # a live process that is not a post-worker (recycled pid) is stale too
    hook.write_json_atomic(marker, {"pid": os.getpid(), "started_utc": "x", "attempt": 1})
    assert hook.live_worker(repo, "1.4") is None


def test_sync_env_runs_the_gate_in_process(repo: Path) -> None:
    assert main("pre", repo, "1.4") == 0
    (repo / "src" / "data.txt").write_text("x = 4\n")
    assert main("post", repo, "1.4", {**ENV, hook.SYNC_ENV: "1"}) == 0
    assert record(repo, "1.4")["status"] == "PASSED"  # final status already on disk
    assert not (repo / "verification" / "task_state" / "1.4.worker.json").exists()
    assert not (repo / hook.log_path("1.4", 1)).exists()


def test_pre_message_for_a_gate_in_progress_blocker(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main("pre", repo, "1.2") == 2  # no harness recorded; not the point, set state below
    capsys.readouterr()
    hook.write_json_atomic(repo / "verification" / "gate_status.json", {"version": 1, "tasks": {
        "1.2": {"status": "FAILED", "reason": "gate in progress (running in the background)"}}})
    hook.write_state(repo, "1.2", {"attempt": 2})
    # stale: no live worker
    assert main("pre", repo, "1.4") == 2
    err = capsys.readouterr().err
    assert "blocked by task 1.2" in err and "no gate worker is running" in err
    assert hook.log_path("1.2", 2) in err
    # live worker
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)", "post-worker"])
    try:
        hook.write_json_atomic(hook._worker_path(repo, "1.2"),
                               {"pid": sleeper.pid, "started_utc": "x", "attempt": 2})
        assert main("pre", repo, "1.4") == 2
        err = capsys.readouterr().err
        assert f"task 1.2: gate still running, see {hook.log_path('1.2', 2)}" in err
    finally:
        sleeper.kill()
        sleeper.wait()
    # an ordinary FAILED keeps the old message
    hook.write_json_atomic(repo / "verification" / "gate_status.json", {"version": 1, "tasks": {
        "1.2": {"status": "FAILED", "reason": "locked harness failed"}}})
    assert main("pre", repo, "1.4") == 2
    assert capsys.readouterr().err.strip() == "blocked by task 1.2: FAILED"


def test_worker_job_round_trip_and_bad_job() -> None:
    job = hook.PostJob("1.4", 2, None, "abc")
    assert hook.PostJob.loads(job.dumps()) == job
    with pytest.raises(ValueError):
        hook.PostJob.loads('{"task_id": 1, "attempt": 1, "base": null, "head": "x"}')
