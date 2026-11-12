"""Unit tests for pipeline bootstrap fixes: Kiro hook payload and settings isolation."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from capme_verification import hook, hook_payload, scope, snapshots, tiers
from capme_verification.config import SettingsError, load_settings
from capme_verification.harness import hashes, runner
from capme_verification.harness.runner import CommandResult
from capme_verification.mutation import python_mutmut

ENV = {
    "VERIFICATION_PROJECT_ID": "capme",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}


def _kiro(task_name: str, spec_name: str = "/repo/.kiro/specs/capme-engine/tasks.md") -> str:
    return json.dumps(
        {
            "session_id": "s1",
            "hook_event_name": "PreTaskExec",
            "cwd": "/repo",
            "spec_name": spec_name,
            "task_name": task_name,
        }
    )


def test_kiro_payload_subtask() -> None:
    p = hook_payload.parse(_kiro("4.1 (a) Write locked tests for redaction"))
    assert p.task_id == "4.1"
    assert p.tasks_file == "/repo/.kiro/specs/capme-engine/tasks.md"


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("5. Checkpoint", "5"),
        ("5.", "5"),
        ("12 Parent", "12"),
        ("10.12.3 Deep", "10.12.3"),
        ("  4.2 (b) Implement", "4.2"),
    ],
)
def test_kiro_payload_task_ids(name: str, expected: str) -> None:
    assert hook_payload.parse(_kiro(name)).task_id == expected


def test_kiro_payload_without_leading_id() -> None:
    assert hook_payload.parse(_kiro("Checkpoint")).task_id is None


def test_kiro_payload_bare_spec_name_is_not_a_file() -> None:
    assert hook_payload.parse(_kiro("1.1 X", spec_name="capme-engine")).tasks_file is None
    assert hook_payload.parse(_kiro("1.1 X", spec_name="tasks.md")).tasks_file == "tasks.md"


def test_old_spellings_win_and_still_work() -> None:
    both = json.dumps({"task_id": "3.1", "task_name": "9.9 Other", "tasks_file": "a", "spec_name": "/b/tasks.md"})
    p = hook_payload.parse(both)
    assert (p.task_id, p.tasks_file) == ("3.1", "a")
    assert hook_payload.parse('{"taskId": 7}').task_id == "7"
    assert hook_payload.parse('{"tasksFilePath": "t.md"}').tasks_file == "t.md"
    assert hook_payload.parse('{"task_id": "x", "task_name": "2.2 T"}').task_id == "2.2"
    assert hook_payload.parse("").task_id is None


def test_nested_task_spellings_and_relative_spec_path() -> None:
    assert hook_payload.parse('{"task": {"taskId": "6.1"}}').task_id == "6.1"
    assert hook_payload.parse('{"task": {"task_id": "6.2"}}').task_id == "6.2"
    assert hook_payload.parse('{"task": {"id": "6.3"}}').task_id == "6.3"
    # A separator makes spec_name a path even without the .md suffix.
    assert hook_payload.parse('{"spec_name": "specs/x/tasks"}').tasks_file == "specs/x/tasks"
    # Non-object stdin yields no task and no file.
    assert hook_payload.parse("[1]") == hook_payload.HookPayload(None, None, None)


def test_hook_payload_is_immutable() -> None:
    p = hook_payload.parse('{"task_id": "1.1"}')
    with pytest.raises(AttributeError):
        p.task_id = "2.2"  # type: ignore[misc]


def test_load_settings_ignores_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("VERIFICATION_LOG_PATH", "/from/os/environ.jsonl")
    with pytest.raises(SettingsError, match="VERIFICATION_PROJECT_ID"):
        load_settings({})
    s = load_settings({**ENV, "VERIFICATION_PROJECT_ID": "given"})
    assert s.VERIFICATION_PROJECT_ID == "given"
    assert str(s.VERIFICATION_LOG_PATH) == "verification/log/verification_log.jsonl"


def test_load_settings_default_reads_os_environ(monkeypatch: pytest.MonkeyPatch) -> None:
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    assert load_settings().VERIFICATION_PROJECT_ID == "capme"


# ---------------------------------------------------------------- scope: Kiro bookkeeping, cache artifacts
@pytest.mark.parametrize("tags", [[], ["verification-layer"], ["transport-layer"], ["locked-tests"]])
@pytest.mark.parametrize(
    "path",
    [
        ".kiro/specs/capme-engine/tasks.md",
        ".kiro/specs/capme-engine/tasks.meta.json",
        ".kiro/specs/other-spec/tasks.md",
    ],
)
def test_kiro_bookkeeping_is_never_out_of_scope(path: str, tags: list[str]) -> None:
    assert scope.out_of_scope([path], tags) == []
    assert scope.is_kiro_bookkeeping(path)


@pytest.mark.parametrize(
    "path",
    [
        ".kiro/specs/capme-engine/design.md",
        ".kiro/specs/capme-engine/requirements.md",
        ".kiro/specs/capme-engine/tasks.md.bak",
        ".kiro/specs/capme-engine/sub/tasks.md",
        ".kiro/specs/tasks.md",
        ".kiro/tasks.md",
        ".kiro/hooks/verification-pre.json",
        ".kiro/settings/mcp.json",
        ".kiro/specs/../hooks/tasks.md",
        "other/.kiro/specs/capme-engine/tasks.md",
    ],
)
def test_other_kiro_paths_stay_out_of_scope(path: str) -> None:
    assert scope.out_of_scope([path], ["verification-layer", "transport-layer"]) == [path]


@pytest.mark.parametrize(
    "path",
    [
        "src/capme_verification/__pycache__/scope.cpython-312.pyc",
        "tests/unit/python/__pycache__/t.pyc",
        "tests/unit/python/x.pyc",
        "src/.pytest_cache/v/cache/lastfailed",
        "src/.hypothesis/constants/abc",
    ],
)
def test_cache_artifacts_are_never_out_of_scope(path: str) -> None:
    assert scope.out_of_scope([path], []) == []
    assert snapshots.is_artifact(path)


def test_parent_escape_with_artifact_name_is_still_out_of_scope() -> None:
    assert scope.out_of_scope(["../x/__pycache__/a.pyc"], []) == ["../x/__pycache__/a.pyc"]


def test_is_artifact_requires_directory_or_suffix() -> None:
    assert not snapshots.is_artifact("src/pycache.py")
    assert not snapshots.is_artifact("src/__pycache__")  # a file named like the directory
    assert not snapshots.is_artifact("src/hypothesis/x.py")


# ---------------------------------------------------------------- hashes ignore caches
def test_hash_verification_ignores_cache_files(tmp_path: Path) -> None:
    task_dir = tmp_path.joinpath("tests", "properties", "python", "9.9")
    task_dir.mkdir(parents=True)
    (task_dir / "test_x.py").write_text("def test_a():\n    pass\n")
    hashes.lock_harness(tmp_path, "9.9")
    (task_dir / "__pycache__").mkdir()
    (task_dir / "__pycache__" / "test_x.cpython-312.pyc").write_bytes(b"\0")
    (task_dir / ".pytest_cache").mkdir()
    (task_dir / ".pytest_cache" / "README.md").write_text("x")
    (task_dir / ".hypothesis").mkdir()
    (task_dir / ".hypothesis" / "unicode_data").write_text("x")
    (task_dir / "stray.pyc").write_bytes(b"\0")
    assert hashes.verify_hashes(tmp_path, "9.9", hashes.read_hashes(tmp_path)) == []
    (task_dir / "extra.py").write_text("")
    assert hashes.verify_hashes(tmp_path, "9.9", hashes.read_hashes(tmp_path)) == [
        f"extra: {'/'.join(('tests', 'properties', 'python', '9.9', 'extra.py'))}"
    ]


# ---------------------------------------------------------------- snapshots and the hooks (V-2)
def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout


TASKS = """\
- [ ] 1 Parent
  - _Tier: 2_
- [ ] 1.1 (a) Write locked tests
  - _Tier: 2_
  - _Tags: locked-tests_
- [ ] 1.2 (b) Implement
  - _Tier: 2_
- [ ] 1.4 Tier one
  - _Tier: 1_
"""
SPEC = Path(".kiro") / "specs" / "s"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "r"
    r.mkdir()
    _git(r, "init", "-q")
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    (r / ".gitignore").write_text("verification/\n__pycache__/\n")
    (r / "src").mkdir()
    (r / "src" / "a.py").write_text("x = 1\n")
    (r / SPEC).mkdir(parents=True)
    (r / SPEC / "tasks.md").write_text(TASKS)
    (r / SPEC / "tasks.meta.json").write_text("{}\n")
    (r / SPEC / "design.md").write_text("d\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "init")
    tiers.sync(r / SPEC / "tasks.md", r / "verification" / "tier_registry.json", spec="capme-engine")
    return r


def _ok(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
    return CommandResult(0, "", "")


def _hook(repo: Path, mode: str, task_id: str) -> int:
    return hook.main(
        [mode], stdin_text=json.dumps({"task_name": f"{task_id} Title"}),
        repo=repo, env=ENV, executor=_ok,
    )


def _record(repo: Path, task_id: str) -> dict[str, Any]:
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    rec: dict[str, Any] = data["tasks"]["capme-engine/" + task_id]
    return rec


def test_snapshot_leaves_out_forced_cache_files_and_pipeline_files_stay_out_of_the_diff(
    repo: Path,
) -> None:
    props = repo.joinpath("tests", "properties", "python", "1.2")
    props.mkdir(parents=True)
    (props / "test_t.py").write_text("def test_a():\n    pass\n")
    base = snapshots.take(repo, "base")
    # What running pytest, the hooks and Kiro leave behind:
    (props / "__pycache__").mkdir()
    (props / "__pycache__" / "test_t.cpython-312.pyc").write_bytes(b"\0")
    (props / ".hypothesis").mkdir()
    (props / ".hypothesis" / "constants").write_text("c")
    (props / ".pytest_cache").mkdir()
    (props / ".pytest_cache" / "CACHEDIR.TAG").write_text("c")
    (repo / "src" / "__pycache__").mkdir()
    (repo / "src" / "__pycache__" / "a.cpython-312.pyc").write_bytes(b"\0")
    (repo / SPEC / "tasks.meta.json").write_text('{"k": 1}\n')
    head = snapshots.take(repo, "head")
    assert snapshots.changed_paths(repo, base, head) == {f"{SPEC.as_posix()}/tasks.meta.json"}
    tree = _git(repo, "ls-tree", "-r", "--name-only", head).splitlines()
    assert not [p for p in tree if snapshots.is_artifact(p)]


def test_tier1_post_ignores_kiro_bookkeeping_and_pipeline_files(repo: Path) -> None:
    assert _hook(repo, "pre", "1.4") == 0
    (repo / "src" / "a.py").write_text("x = 2\n")
    (repo / SPEC / "tasks.md").write_text(TASKS.replace("[ ] 1.4", "[-] 1.4"))
    (repo / SPEC / "tasks.meta.json").write_text('{"status": "in_progress"}\n')
    assert _hook(repo, "post", "1.4") == 0
    assert _record(repo, "1.4")["status"] == "PASSED"
    base = snapshots.resolve(repo, snapshots.snap_ref("1.4", 1, "base"))
    head = snapshots.resolve(repo, snapshots.snap_ref("1.4", 1, "head"))
    assert base is not None and head is not None
    # V-2: nothing the pre or post hook wrote (state, status, registry) is in base..head.
    assert sorted(snapshots.changed_paths(repo, base, head)) == [
        ".kiro/specs/s/tasks.md",
        ".kiro/specs/s/tasks.meta.json",
        "src/a.py",
    ]


def test_other_kiro_edit_still_fails_tier1_post(repo: Path) -> None:
    assert _hook(repo, "pre", "1.4") == 0
    (repo / SPEC / "tasks.meta.json").write_text('{"x": 1}\n')
    (repo / SPEC / "design.md").write_text("changed\n")
    assert _hook(repo, "post", "1.4") == 0
    rec = _record(repo, "1.4")
    assert rec["status"] == "FAILED"
    assert ".kiro/specs/s/design.md" in str(rec["reason"])
    assert "tasks.meta.json" not in str(rec["reason"])


def test_locked_tests_post_ignores_kiro_bookkeeping_and_caches(repo: Path) -> None:
    assert _hook(repo, "pre", "1.1") == 0
    props = repo.joinpath("tests", "properties", "python", "1.2")
    props.mkdir(parents=True)
    (props / "test_p.py").write_text("def test_x():\n    pass\n")
    (props / "__pycache__").mkdir()
    (props / "__pycache__" / "test_p.cpython-312.pyc").write_bytes(b"\0")
    (repo / SPEC / "tasks.meta.json").write_text('{"status": "done"}\n')
    (repo / SPEC / "tasks.md").write_text(TASKS.replace("[ ] 1.1", "[x] 1.1"))
    assert _hook(repo, "post", "1.1") == 0
    rec = _record(repo, "1.1")
    assert rec["status"] == "PASSED", rec
    locked = json.loads((repo / "verification" / "harness_hashes.json").read_text())
    assert [e["path"].rsplit("/", 1)[-1] for e in locked["capme-engine/1.2"]] == ["test_p.py"]


def test_locked_tests_post_still_fails_on_other_writes(repo: Path) -> None:
    assert _hook(repo, "pre", "1.1") == 0
    props = repo.joinpath("tests", "properties", "python", "1.2")
    props.mkdir(parents=True)
    (props / "test_p.py").write_text("def test_x():\n    pass\n")
    (repo / SPEC / "design.md").write_text("changed\n")
    (repo / "src" / "a.py").write_text("x = 5\n")
    assert _hook(repo, "post", "1.1") == 0
    rec = _record(repo, "1.1")
    assert rec["status"] == "FAILED"
    assert ".kiro/specs/s/design.md" in str(rec["reason"])
    assert "src/a.py" in str(rec["reason"])


# ---------------------------------------------------------------- runner and mutmut command lines
def test_harness_command_loads_plugin_and_disables_caches(tmp_path: Path) -> None:
    cmd, cwd = runner.command_for("python", tmp_path, "4.2", 7, tmp_path / "j.xml")
    assert cwd == tmp_path
    assert ["-p", "no:cacheprovider"] == cmd[cmd.index("no:cacheprovider") - 1 : cmd.index("no:cacheprovider") + 1]
    assert "capme_verification.pytest_capme" in cmd
    assert cmd[cmd.index("capme_verification.pytest_capme") - 1] == "-p"
    assert "--hypothesis-profile=capme-gate" in cmd


def test_mutmut_hardened_runner_loads_plugin_vanilla_does_not(tmp_path: Path) -> None:
    hard = python_mutmut.runner_command(tmp_path, "t", "hardened", 3)
    assert "-p capme_verification.pytest_capme" in hard and "-p no:cacheprovider" in hard
    assert "--hypothesis-profile=capme-gate" in hard
    van = python_mutmut.runner_command(tmp_path, "t", "vanilla", 3)
    assert "pytest_capme" not in van and "-p no:cacheprovider" in van


def test_clean_env_never_writes_bytecode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    assert runner.clean_env({})["PYTHONDONTWRITEBYTECODE"] == "1"
    assert runner.clean_env({"A": "b"})["A"] == "b"


# ---------------------------------------------------------------- pytest plugin
def test_plugin_registers_gate_profile_before_pytest_reads_the_option(tmp_path: Path) -> None:
    """A fresh pytest with the profile option and no conftest must start and run."""
    (tmp_path / "test_ok.py").write_text(
        "from hypothesis import given, strategies as st\n"
        "@given(st.integers())\n"
        "def test_p7_int(i):\n    assert i == i\n"
    )
    telemetry = tmp_path / "t.jsonl"
    env = {
        **os.environ,
        "CAPME_TELEMETRY_PATH": str(telemetry),
        "CAPME_SEED": "5",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    bare = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--hypothesis-profile=capme-gate",
         "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert bare.returncode != 0 and "capme-gate" in bare.stdout + bare.stderr
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", runner.PYTEST_PLUGIN,
         "--hypothesis-profile=capme-gate", "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    rows = [json.loads(line) for line in telemetry.read_text().splitlines()]
    assert len(rows) == 1
    row = rows[0]
    assert (row["oracle_name"], row["property_id"], row["outcome"]) == ("test_p7_int", 7, "PASSED")
    assert row["examples_tried"] == 200 and row["seed"] == "5"
    assert not (tmp_path / "__pycache__").exists() and not (tmp_path / ".pytest_cache").exists()


def test_plugin_telemetry_records_failure_and_property_name_style(tmp_path: Path) -> None:
    (tmp_path / "test_bad.py").write_text(
        "from hypothesis import given, strategies as st\n"
        "@given(st.integers(min_value=0, max_value=1000))\n"
        "def test_property_44_bad(i):\n    assert i < 3\n"
    )
    telemetry = tmp_path / "t.jsonl"
    env = {**os.environ, "CAPME_TELEMETRY_PATH": str(telemetry), "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", runner.PYTEST_PLUGIN,
         "--hypothesis-profile=capme-gate", "--rootdir", str(tmp_path), str(tmp_path)],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert proc.returncode == 1
    row = json.loads(telemetry.read_text().splitlines()[0])
    assert (row["property_id"], row["outcome"]) == (44, "FAILED")
    assert row["counterexample"] is not None and row["shrink_steps"] > 0
    assert not (tmp_path / ".hypothesis" / "examples").exists()  # database=None


def test_plugin_defers_to_locked_conftest(tmp_path: Path) -> None:
    """With the shared locked conftest loaded, telemetry is written once, not twice."""
    harness = tmp_path.joinpath("tests", "properties", "python")
    (harness / "1.2").mkdir(parents=True)
    runner.install_shared_helpers(tmp_path)
    (harness / "1.2" / "test_p.py").write_text(
        "from hypothesis import given, strategies as st\n"
        "@given(st.integers())\n"
        "def test_p3_x(i):\n    assert i == i\n"
    )
    telemetry = tmp_path / "t.jsonl"
    env = {**os.environ, "CAPME_TELEMETRY_PATH": str(telemetry), "PYTHONDONTWRITEBYTECODE": "1"}
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", runner.PYTEST_PLUGIN,
         "--hypothesis-profile=capme-gate", "--rootdir", str(tmp_path), str(harness / "1.2")],
        cwd=tmp_path, env=env, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert len(telemetry.read_text().splitlines()) == 1
