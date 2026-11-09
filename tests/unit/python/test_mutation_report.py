"""``python -m capme_verification.mutation_report``: sharding, merge, partial results, logging.

mutmut is replaced by ``FakeMutmut`` except in the one smoke test. Process-group handling is
checked with small real ``sleep`` subprocesses (a few seconds at most).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from capme_verification import mutation_report as mr
from capme_verification import snapshots
from capme_verification.mutation import group_runner as gr
from capme_verification.mutation import sharding
from capme_verification.mutation.normalize import RawMutant

ENV = {
    "VERIFICATION_PROJECT_ID": "t",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}
FILE = "src/capme/m.py"
SRC = "".join(f"v{i} = {i} + 1\n" for i in range(1, 13))  # 12 lines, all new in head
STATUSES = ["ok_killed", "ok_killed", "bad_survived", "bad_timeout", "ok_suspicious", "ok_killed"]
TABLE = {(FILE, n): [STATUSES[(2 * n + k) % len(STATUSES)] for k in range(2)] for n in range(1, 13)}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True).stdout.strip()


def raw(file: str, line: int, status: str) -> RawMutant:
    return RawMutant("mutmut", file, line, "op", status)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q")
    (r / ".gitignore").write_text("verification/\n")
    (r / "README").write_text("x")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    base = git(r, "rev-parse", "HEAD")
    (r / "src" / "capme").mkdir(parents=True)
    (r / FILE).write_text(SRC)
    d = r / "tests" / "properties" / "python" / "9.9"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "head")
    head = git(r, "rev-parse", "HEAD")
    snapshots.update_ref(r, snapshots.snap_ref("9.9", 1, "base"), base)
    snapshots.update_ref(r, snapshots.snap_ref("9.9", 1, "head"), head)
    return r


class FakeMutmut:
    """Stands in for ``mutmut run`` and ``mutmut junitxml`` (a Runner)."""

    def __init__(
        self, table: dict[tuple[str, int], list[str]], *, expire: frozenset[str] = frozenset(),
        shard_crash: bool = False,
    ) -> None:
        self.table, self.expire, self.shard_crash = table, expire, shard_crash
        self.calls: list[tuple[list[str], Path, dict[str, str], float]] = []
        self.sources_clean_at_junit: list[bool] = []

    def __call__(
        self, cmd: list[str], cwd: Path, env: dict[str, str], budget_s: float, out_path: Path
    ) -> gr.GroupResult:
        self.calls.append((cmd, cwd, env, budget_s))
        out_path.write_text("")
        if "junitxml" in cmd:
            return self._junit(cwd)
        return self._run(cmd, cwd, budget_s)

    def _run(self, cmd: list[str], cwd: Path, budget_s: float) -> gr.GroupResult:
        patch = Path(cmd[cmd.index("--use-patch-file") + 1]).read_text()
        file = ""
        selected: list[tuple[str, int]] = []
        for ln in patch.splitlines():
            if ln.startswith("+++ b/"):
                file = ln[6:]
            m = re.match(r"@@ -\S+ \+(\d+),(\d+) @@", ln)
            if m:
                selected += [(file, n) for n in range(int(m[1]), int(m[1]) + int(m[2]))]
        counting = cmd[cmd.index("--runner") + 1] == "true"
        entries = [(f, n, s) for (f, n) in selected for s in self.table.get((f, n), [])]
        if not counting and self.shard_crash:
            return gr.GroupResult(1, "baseline run failed", False, 0.1)
        expired = not counting and cwd.name in self.expire
        done = entries[: len(entries) // 2] if expired else entries
        rows = [[f, n, "bad_survived" if counting else s] for f, n, s in done]
        rows += [[f, n, "untested"] for f, n, _ in entries[len(done):]]
        (cwd / ".fake_cache.json").write_text(json.dumps(rows))
        if expired:
            (cwd / file).write_text("MUTATED\n")  # the group was killed mid-mutation
            return gr.GroupResult(-9, "", True, budget_s)
        return gr.GroupResult(0, "", False, 0.5)

    def _junit(self, cwd: Path) -> gr.GroupResult:
        cache = cwd / ".fake_cache.json"
        if not cache.exists():
            return gr.GroupResult(1, "no cache", False, 0.0)
        self.sources_clean_at_junit.append((cwd / FILE).read_text() == SRC)
        cases = []
        for f, n, s in json.loads(cache.read_text()):
            patch = f"--- {f}\n+++ {f}\n@@ -{n} +{n} @@\n-v{n} = {n} + 1\n+v{n} = {n} - 1"
            attrs = f'file="{cwd / f}" line="{n}"'
            if s == "ok_killed":
                cases.append(f"<testcase {attrs}/>")
            else:
                tag = "error" if s == "bad_timeout" else "failure"
                cases.append(f'<testcase {attrs}><{tag} message="{s}">{patch}</{tag}></testcase>')
        xml = ('<?xml version="1.0" ?><testsuites><testsuite name="mutmut">'
               + "".join(cases) + "</testsuite></testsuites>")
        return gr.GroupResult(0, xml, False, 0.1)


def expected_counts(table: dict[tuple[str, int], list[str]]) -> dict[str, int]:
    flat = [s for v in table.values() for s in v]
    return {"total": len(flat), "ok": flat.count("ok_killed"), "timeouts": flat.count("bad_timeout"),
            "survived": flat.count("bad_survived"), "suspicious": flat.count("ok_suspicious")}


def run_main(repo: Path, fake: FakeMutmut, *args: str, env: dict[str, str] | None = None) -> int:
    return mr.main(["9.9", *args], repo=repo, env=ENV if env is None else env, runner=fake)


def reports(repo: Path) -> list[Path]:
    return sorted((repo / "verification" / "mutation_reports" / "9.9").glob("*.json"))


def log_events(repo: Path) -> list[dict[str, object]]:
    p = repo / "verification" / "log" / "verification_log.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text().splitlines() if line.strip()]


# ---------------------------------------------------------------- pure helpers
@given(
    weights=st.dictionaries(
        st.tuples(st.sampled_from(["a.py", "b.py", "c.py"]), st.integers(1, 60)),
        st.integers(1, 6), max_size=40),
    n=st.integers(0, 9),
)
def test_split_lines_never_splits_a_line_and_is_balanced(
    weights: dict[tuple[str, int], int], n: int
) -> None:
    shards = sharding.split_lines(weights, n)
    assigned = [(f, ln) for s in shards for f, ls in s.items() for ln in ls]
    assert sorted(assigned) == sorted(weights)  # every line exactly once, none split or lost
    assert len(shards) <= max(1, n) and all(shards)  # no empty shard
    if shards:
        loads = [sum(weights[(f, ln)] for f, ls in s.items() for ln in ls) for s in shards]
        assert max(loads) - min(loads) <= max(weights.values())  # greedy bound


def test_split_lines_example_is_deterministic() -> None:
    w = {("a.py", 1): 5, ("a.py", 2): 3, ("b.py", 7): 3, ("b.py", 8): 1}
    assert sharding.split_lines(w, 2) == [{"a.py": {1}, "b.py": {8}}, {"a.py": {2}, "b.py": {7}}]
    assert sharding.split_lines({}, 4) == []


def test_synthetic_patch_groups_contiguous_lines_into_hunks(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("one\ntwo\nthree\nfour\nfive\n")
    patch = sharding.synthetic_patch({"a.py": {1, 2, 4, 99}}, tmp_path)
    assert patch.count("@@") == 4  # two hunks, two markers each
    assert "@@ -0,0 +1,2 @@\n+one\n+two\n" in patch and "@@ -3,0 +4,1 @@\n+four\n" in patch
    assert "diff --git a/a.py b/a.py" in patch and "99" not in patch


def test_count_by_line_ignores_unchanged_lines_and_skipped_mutants() -> None:
    rows = [raw("./a.py", 1, "bad_survived"), raw("a.py", 1, "ok_killed"), raw("a.py", 2, "skipped"),
            raw("a.py", 5, "ok_killed"), raw("b.py", 1, "ok_killed")]
    assert sharding.count_by_line(rows, {"a.py": {1, 2}}) == {("a.py", 1): 2}


def test_tally_conventions() -> None:
    rows = ([raw("a.py", 1, "ok_killed")] * 6 + [raw("a.py", 2, "bad_timeout")] * 2
            + [raw("a.py", 3, "bad_survived")] * 3 + [raw("a.py", 4, "ok_suspicious")]
            + [raw("a.py", 5, "untested")] * 4)
    t = sharding.tally(rows, 20)
    assert (t.total, t.tested, t.killed, t.timeouts) == (20, 12, 8, 2)  # 6 ok_killed + 2 timeouts
    assert (t.survived, t.suspicious, t.untested) == (3, 1, 8)  # suspicious is not killed
    assert t.kill_rate_all == 8 / 20 and t.kill_rate_tested == 8 / 12
    assert t.kill_rate_all_timeouts_not_killed == 6 / 20
    assert t.kill_rate_tested_timeouts_not_killed == 6 / 12


def test_tally_of_nothing_has_no_rate() -> None:
    t = sharding.tally([], 5)
    assert (t.tested, t.untested, t.kill_rate_all, t.kill_rate_tested) == (0, 5, 0.0, None)


# ---------------------------------------------------------------- the command, with a fake mutmut
def test_full_run_merges_shards_prints_table_writes_json_and_logs_one_event(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeMutmut(TABLE)
    assert run_main(repo, fake, "--shards", "3", "--budget-s", "77") == 0
    exp = expected_counts(TABLE)
    out = capsys.readouterr().out
    assert "not a gate" in out and "ok_suspicious" in out and "needs a look" in out
    assert "survivors by file" in out and FILE in out

    (rep_path,) = reports(repo)
    data = json.loads(rep_path.read_text())
    t = data["totals"]
    killed = exp["ok"] + exp["timeouts"]
    assert (t["total"], t["tested"], t["untested"]) == (exp["total"], exp["total"], 0)
    assert (t["killed"], t["timeouts"], t["survived"], t["suspicious"]) == (
        killed, exp["timeouts"], exp["survived"], exp["suspicious"])
    assert t["kill_rate_all"] == killed / exp["total"] and data["partial"] is False
    assert data["shards_run"] == 3 and data["shard_budget_s"] == 77
    assert sum(s["mutants_reported"] for s in data["shards"]) == exp["total"]
    assert data["survivors_by_file"][FILE] == {"survived": exp["survived"], "suspicious": exp["suspicious"]}

    (ev,) = log_events(repo)
    assert (ev["oracle_type"], ev["stage"], ev["oracle_name"]) == ("MUTATION_GATE", 4, "mutation_gate")
    assert ev["mutation_kill_rate"] == killed / exp["total"]
    assert ev["outcome"] == ("PASSED" if killed / exp["total"] >= 0.85 else "CAUGHT_BUG")
    assert str(ev["notes"]).startswith(
        f"mutation=REPORT_ONLY partial=false tested={exp['total']}/{exp['total']} shards=3 budget_s=77")
    assert len(ev["surviving_mutants"]) == exp["survived"] + exp["suspicious"]  # type: ignore[arg-type]


def test_each_shard_runs_in_its_own_copy_and_the_real_tree_is_untouched(repo: Path) -> None:
    fake = FakeMutmut(TABLE)
    assert run_main(repo, fake, "--shards", "3") == 0
    run_calls = [c for c in fake.calls if "run" in c[0] and "mutmut" in c[0]]
    cwds = [c[1] for c in run_calls]
    assert len(set(cwds)) == len(cwds) == 4  # one counting copy + three shard copies
    assert all(repo.resolve() not in (p, *p.parents) for p in cwds)
    assert not list(repo.rglob(".mutmut-cache")) and not list(repo.rglob(".fake_cache.json"))
    assert (repo / FILE).read_text() == SRC
    assert git(repo, "status", "--porcelain") == ""
    # only the report directory and the log were created under verification/
    assert sorted(p.name for p in (repo / "verification").iterdir()) == ["log", "mutation_reports"]
    assert git(repo, "worktree", "list").count("\n") == 0  # temporary worktree removed
    assert not any(c.exists() for c in cwds)


def test_budget_expiry_keeps_partial_results_and_restores_sources(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeMutmut(TABLE, expire=frozenset({"shard1"}))
    assert run_main(repo, fake, "--shards", "2", "--budget-s", "9") == 0
    exp = expected_counts(TABLE)
    data = json.loads(reports(repo)[0].read_text())
    t = data["totals"]
    assert data["partial"] is True and t["total"] == exp["total"]
    assert 0 < t["tested"] < t["total"] and t["untested"] == t["total"] - t["tested"]
    expired = [s for s in data["shards"] if s["budget_expired"]]
    assert [s["shard"] for s in expired] == [1] and expired[0]["returncode"] == -9
    assert t["kill_rate_all"] == t["killed"] / t["total"]  # untested count against the primary rate
    assert t["kill_rate_tested"] == t["killed"] / t["tested"]
    assert fake.sources_clean_at_junit and all(fake.sources_clean_at_junit)  # restored before junit
    out = capsys.readouterr().out
    assert "PARTIAL" in out and "EXPIRED" in out
    (ev,) = log_events(repo)
    assert f"partial=true tested={t['tested']}/{t['total']} shards=2 budget_s=9" in str(ev["notes"])


def test_nothing_tested_logs_nothing_and_exits_1(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run_main(repo, FakeMutmut(TABLE, shard_crash=True), "--shards", "2") == 1
    assert log_events(repo) == [] and not (repo / "verification" / "log").exists()
    data = json.loads(reports(repo)[0].read_text())  # diagnostics are still kept
    assert data["totals"]["tested"] == 0 and all(s["error"] for s in data["shards"])
    assert "no Verification_Log event" in capsys.readouterr().err


def test_timeouts_and_suspicious_get_their_own_columns(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    table = {(FILE, n): ["bad_timeout", "ok_suspicious"] for n in range(1, 4)}
    assert run_main(repo, FakeMutmut(table), "--shards", "1") == 0
    t = json.loads(reports(repo)[0].read_text())["totals"]
    assert (t["timeouts"], t["suspicious"], t["killed"], t["survived"]) == (3, 3, 3, 0)
    assert t["kill_rate_all"] == 0.5 and t["kill_rate_all_timeouts_not_killed"] == 0.0
    out = capsys.readouterr().out
    assert "timeouts         3" in out and "suspicious       3" in out and "NOT counted as killed" in out
    (ev,) = log_events(repo)
    assert "timeouts=3 suspicious=3" in str(ev["notes"]) and ev["outcome"] == "CAUGHT_BUG"


def test_defaults_come_from_pipeline_toml_and_flags_override(repo: Path) -> None:
    (repo / "verification").mkdir(exist_ok=True)
    (repo / "verification" / "pipeline.toml").write_text(
        "mutation_shards = 2\nmutation_shard_budget_s = 55\nmutation_threshold = 0.1\n"
        'mutation_report_only_tasks = ["9.9"]\n')
    fake = FakeMutmut(TABLE)
    assert run_main(repo, fake) == 0
    (ev,) = log_events(repo)
    assert "shards=2 budget_s=55" in str(ev["notes"]) and ev["outcome"] == "PASSED"  # threshold 0.1
    shard_budgets = {c[3] for c in fake.calls if "run" in c[0] and c[3] != mr.COUNT_BUDGET_S}
    assert shard_budgets == {55}
    assert run_main(repo, FakeMutmut(TABLE), "--shards", "3", "--budget-s", "66") == 0
    assert "shards=3 budget_s=66" in str(log_events(repo)[-1]["notes"])


def test_default_shards_is_capped_at_seven_and_leaves_a_cpu(monkeypatch: pytest.MonkeyPatch) -> None:
    for cpus, want in ((None, 1), (1, 1), (2, 1), (4, 3), (8, 7), (64, 7)):
        monkeypatch.setattr(os, "cpu_count", lambda c=cpus: c)  # type: ignore[misc]
        assert mr.default_shards() == want


def test_default_refs_are_the_newest_complete_snapshot_pair(repo: Path) -> None:
    head1 = git(repo, "rev-parse", "HEAD")
    (repo / FILE).write_text(SRC + "v13 = 13 + 1\n")
    git(repo, "commit", "-qam", "more")
    head2 = git(repo, "rev-parse", "HEAD")
    snapshots.update_ref(repo, snapshots.snap_ref("9.9", 2, "base"), head1)
    snapshots.update_ref(repo, snapshots.snap_ref("9.9", 2, "head"), head2)
    snapshots.update_ref(repo, snapshots.snap_ref("9.9", 3, "base"), head2)  # no head: ignored
    assert mr.newest_snapshot(repo, "9.9") == (head1, head2)
    with pytest.raises(mr.ReportError, match="--base and --head"):
        mr.newest_snapshot(repo, "1.1")


def test_explicit_base_and_head(repo: Path) -> None:
    base = git(repo, "rev-parse", "HEAD~1")
    head = git(repo, "rev-parse", "HEAD")
    assert run_main(repo, FakeMutmut(TABLE), "--base", "HEAD~1", "--head", "HEAD", "--shards", "1") == 0
    data = json.loads(reports(repo)[0].read_text())
    assert (data["base"], data["head"]) == (base, head)  # names are resolved to commits
    fake = FakeMutmut(TABLE)
    assert run_main(repo, fake, "--base", "no-such-ref") == 2 and fake.calls == []


def test_hardened_profile_options_reach_the_runner(repo: Path) -> None:
    gate = FakeMutmut(TABLE)
    assert run_main(repo, gate, "--shards", "1") == 0
    runner_arg = [c[0][c[0].index("--runner") + 1] for c in gate.calls if "--runner" in c[0]][-1]
    assert "--hypothesis-profile=capme-gate" in runner_arg and "capme_mut_profile" not in runner_arg
    mut = FakeMutmut(TABLE)
    assert run_main(repo, mut, "--shards", "1", "--profile", "capme-mut", "--examples", "7") == 0
    cmd, _, env, _ = [c for c in mut.calls if "--runner" in c[0]][-1]
    runner_arg = cmd[cmd.index("--runner") + 1]
    assert "--hypothesis-profile=capme-mut" in runner_arg and "-p capme_mut_profile" in runner_arg
    assert env["CAPME_MUT_EXAMPLES"] == "7" and str(mr.PLUGIN_DIR) in env["PYTHONPATH"]
    assert (mr.PLUGIN_DIR / "capme_mut_profile.py").is_file()


def test_vanilla_suite_uses_the_vanilla_directory_and_no_plugins(repo: Path) -> None:
    d = repo / "verification" / "vanilla" / "9.9" / "tests"
    d.mkdir(parents=True)
    (d / "test_v.py").write_text("def test_x():\n    pass\n")
    git(repo, "add", "-Af")
    git(repo, "commit", "-qm", "vanilla")
    head = git(repo, "rev-parse", "HEAD")
    base = git(repo, "rev-parse", "HEAD~2")
    fake = FakeMutmut(TABLE)
    assert run_main(repo, fake, "--suite", "vanilla", "--base", base, "--head", head, "--shards", "1") == 0
    runner_arg = [c[0][c[0].index("--runner") + 1] for c in fake.calls if "--runner" in c[0]][-1]
    assert "verification/vanilla/9.9/tests" in runner_arg and "hypothesis" not in runner_arg


def test_errors_exit_2_without_running_or_logging(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fake = FakeMutmut(TABLE)
    assert mr.main(["1.1"], repo=repo, env=ENV, runner=fake) == 2  # no snapshots for 1.1
    assert mr.main(["9.9"], repo=repo, env={}, runner=fake) == 2  # settings missing, log wanted
    assert "VERIFICATION_PROJECT_ID" in capsys.readouterr().err
    (repo / "verification").mkdir(exist_ok=True)
    (repo / "verification" / "pipeline.toml").write_text("mutation_shards = 0\n")
    assert run_main(repo, fake) == 2  # broken config
    assert fake.calls == [] and log_events(repo) == []


def test_no_log_flag_works_without_settings(repo: Path) -> None:
    assert mr.main(["9.9", "--no-log", "--shards", "1"], repo=repo, env={}, runner=FakeMutmut(TABLE)) == 0
    assert log_events(repo) == [] and len(reports(repo)) == 1


def test_no_python_change_exits_2(repo: Path) -> None:
    head = git(repo, "rev-parse", "HEAD")
    assert run_main(repo, FakeMutmut(TABLE), "--base", head, "--head", head) == 2


# ---------------------------------------------------------------- process groups (real subprocesses)
def sleepers(tag: str) -> list[int]:
    """Pids of live ``sleep <tag>`` processes (zombies excluded)."""
    pids = []
    for d in Path("/proc").iterdir():
        if not d.name.isdigit():
            continue
        try:
            cmd = (d / "cmdline").read_bytes().split(b"\0")
            state = (d / "stat").read_text().rsplit(")", 1)[-1].split()[0]
        except OSError:
            continue
        if cmd[:2] == [b"sleep", tag.encode()] and state != "Z":
            pids.append(int(d.name))
    return pids


def wait_gone(tag: str, secs: float = 3.0) -> bool:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if not sleepers(tag):
            return True
        time.sleep(0.05)
    return not sleepers(tag)


def test_budget_expiry_kills_the_whole_process_group(tmp_path: Path) -> None:
    t0 = time.monotonic()
    res = gr.run_group(["sh", "-c", "sleep 57.11 & sleep 57.12"], tmp_path, dict(os.environ), 1.0,
                       tmp_path / "out.log")
    assert res.timed_out and time.monotonic() - t0 < 5 and res.returncode != 0
    assert wait_gone("57.11") and wait_gone("57.12")
    assert gr.live_groups() == set()


def test_stragglers_are_killed_when_the_leader_exits(tmp_path: Path) -> None:
    res = gr.run_group(["sh", "-c", "sleep 57.21 & echo done"], tmp_path, dict(os.environ), 10,
                       tmp_path / "out.log")
    assert res.returncode == 0 and not res.timed_out and res.output.strip() == "done"
    assert wait_gone("57.21")


def test_kill_all_groups_stops_a_running_group(tmp_path: Path) -> None:
    box: list[gr.GroupResult] = []
    t = threading.Thread(target=lambda: box.append(gr.run_group(
        ["sh", "-c", "sleep 57.31 & sleep 57.32"], tmp_path, dict(os.environ), 60, tmp_path / "o.log")))
    t.start()
    try:
        time.sleep(0.4)
        assert len(gr.live_groups()) == 1
        gr.kill_all_groups()
        t.join(5)
        assert not t.is_alive() and box[0].returncode != 0 and not box[0].timed_out
        assert wait_gone("57.31") and wait_gone("57.32")
        # a group started after the cancel is killed at once
        late = gr.run_group(["sleep", "57.33"], tmp_path, dict(os.environ), 30, tmp_path / "l.log")
        assert late.returncode != 0 and wait_gone("57.33")
    finally:
        gr.reset_cancel()


SIGTERM_SCRIPT = """
import os, sys, threading, time
from pathlib import Path
from capme_verification.mutation import group_runner as g
out = Path(sys.argv[1])
def work():
    g.run_group(["sh", "-c", "sleep 57.41 & sleep 57.42"], out, dict(os.environ), 60, out / "o.log")
with g.cancel_on_signals():
    t = threading.Thread(target=work)
    t.start()
    time.sleep(0.4)
    print("ready", flush=True)
    try:
        time.sleep(30)
    except g.Cancelled:
        t.join()
        print("cancelled", flush=True)
"""


@pytest.mark.parametrize("sig", ["SIGTERM", "SIGINT"])
def test_signal_to_the_command_leaves_no_child_behind(tmp_path: Path, sig: str) -> None:
    import signal

    proc = subprocess.Popen([sys.executable, "-c", SIGTERM_SCRIPT, str(tmp_path)],
                            stdout=subprocess.PIPE, text=True)
    try:
        assert proc.stdout is not None and proc.stdout.readline().strip() == "ready"
        assert sleepers("57.41") and sleepers("57.42")
        proc.send_signal(getattr(signal, sig))
        assert proc.wait(timeout=10) == 0
        assert proc.stdout.read().strip() == "cancelled"
        assert wait_gone("57.41") and wait_gone("57.42")
    finally:
        proc.kill()
        proc.wait()


# ---------------------------------------------------------------- one real mutmut run
@pytest.mark.skipif(
    importlib.util.find_spec("mutmut") is None or importlib.util.find_spec("whatthepatch") is None,
    reason="mutmut and whatthepatch are not installed",
)
def test_smoke_with_real_mutmut_on_a_tiny_repo(tmp_path: Path) -> None:
    r = tmp_path / "real"
    (r / "src" / "pkg").mkdir(parents=True)
    git(r, "init", "-q")
    (r / "README").write_text("x")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "base")
    base = git(r, "rev-parse", "HEAD")
    (r / "src" / "pkg" / "__init__.py").write_text("")
    (r / "src" / "pkg" / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef neg(a):\n    return -a\n")
    d = r / "verification" / "vanilla" / "9.9" / "tests"
    d.mkdir(parents=True)
    (d / "test_calc.py").write_text(
        "from pkg.calc import add, neg\n\n"
        "def test_add():\n    assert add(2, 3) == 5\n    assert add(-1, 1) == 0\n\n"
        "def test_neg():\n    assert neg(4) == -4\n")
    git(r, "add", "-Af")
    git(r, "commit", "-qm", "head")
    head = git(r, "rev-parse", "HEAD")
    t0 = time.monotonic()
    rc = mr.main(["9.9", "--suite", "vanilla", "--base", base, "--head", head, "--shards", "2",
                  "--budget-s", "40", "--no-log"], repo=r, env={})
    assert rc == 0 and time.monotonic() - t0 < 60
    (rep,) = list((r / "verification" / "mutation_reports" / "9.9").glob("*.json"))
    t = json.loads(rep.read_text())["totals"]
    assert t["total"] >= 2 and t["tested"] == t["total"] and t["killed"] == t["total"]
    assert not list(r.rglob(".mutmut-cache"))
