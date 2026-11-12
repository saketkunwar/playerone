"""Multi-spec verification pipeline (task 1.1 and 1.2; Req 24.1 to 24.6; design A24).

Includes Property A27 (migration is lossless and idempotent) as a Hypothesis test.
Temporary repos only.
"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from capme_verification import hook, hook_payload, specs, tiers
from capme_verification.gate_status import StateFileError, read_json
from capme_verification.harness import hashes
from capme_verification.harness.runner import CommandResult

ENV = {
    "VERIFICATION_PROJECT_ID": "t",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}
REPO_ROOT = Path(__file__).resolve().parents[3]

# ------------------------------------------------------------------ Property A27
_ids = st.from_regex(r"[0-9]{1,2}(\.[0-9]{1,2}){0,2}", fullmatch=True)
_json_leaf = st.one_of(st.none(), st.booleans(), st.integers(), st.text(max_size=12))
_record = st.fixed_dictionaries(
    {"status": st.sampled_from(["PASSED", "FAILED", "ARBITRATING", "RERUN", "WAIVED"])},
    optional={
        "ts_utc": st.text(max_size=32),
        "failing_oracles": st.lists(st.text(max_size=8), max_size=3),
        "consecutive_failures": st.integers(0, 5),
        "reason": st.one_of(st.none(), st.text(max_size=20)),
        "extra": st.dictionaries(st.text(min_size=1, max_size=4), _json_leaf, max_size=2),
    },
)
_gate_v1 = st.builds(
    lambda tasks: {"version": 1, "tasks": tasks}, st.dictionaries(_ids, _record, max_size=6)
)
_hash_entry = st.fixed_dictionaries(
    {"path": st.text(min_size=1, max_size=20), "sha256": st.text("0123456789abcdef", min_size=64, max_size=64)}
)
_hashes_v1 = st.builds(
    lambda per, shared: {**per, "_shared": shared},
    st.dictionaries(_ids, st.lists(_hash_entry, max_size=3), max_size=5),
    st.lists(_hash_entry, max_size=3),
)
_task_entry = st.fixed_dictionaries(
    {
        "task_id": _ids,
        "title": st.text(max_size=20),
        "tier": st.sampled_from([0, 1, 2]),
        "tags": st.lists(st.text(min_size=1, max_size=8), max_size=3),
        "requirement_ids": st.lists(_ids, max_size=3),
        "stubs": st.lists(st.text(min_size=1, max_size=8), max_size=2),
    }
)
_registry_v1 = st.builds(
    lambda sha, tasks: {"version": 1, "tasks_md_sha256": sha, "tasks": tasks},
    st.text("0123456789abcdef", min_size=64, max_size=64),
    st.lists(_task_entry, max_size=5),
)


@settings(max_examples=60, deadline=None)
@given(_gate_v1)
def test_a27_gate_status_migration_is_lossless_and_idempotent(doc: dict[str, Any]) -> None:
    before = copy.deepcopy(doc)
    once = specs.migrate_gate_doc(doc)
    assert doc == before  # input untouched
    assert once["version"] == 2
    assert set(once["tasks"]) == {f"capme-engine/{k}" for k in doc["tasks"]}
    for k, rec in doc["tasks"].items():
        assert once["tasks"][f"capme-engine/{k}"] == rec  # every other field equal
    assert specs.migrate_gate_doc(once) == once


@settings(max_examples=60, deadline=None)
@given(_hashes_v1)
def test_a27_harness_hash_migration_is_lossless_and_idempotent(doc: dict[str, Any]) -> None:
    before = copy.deepcopy(doc)
    once = specs.migrate_hashes_doc(doc)
    assert doc == before
    assert set(once) == {k if k == "_shared" else f"capme-engine/{k}" for k in doc}
    for k, v in doc.items():
        assert once[k if k == "_shared" else f"capme-engine/{k}"] == v
    assert specs.migrate_hashes_doc(once) == once


@settings(max_examples=60, deadline=None)
@given(_registry_v1)
def test_a27_registry_migration_is_lossless_and_idempotent(doc: dict[str, Any]) -> None:
    before = copy.deepcopy(doc)
    once = specs.migrate_registry_doc(doc)
    assert doc == before
    assert once == {
        "version": 2,
        "specs": {"capme-engine": {"tasks_md_sha256": doc["tasks_md_sha256"], "tasks": doc["tasks"]}},
    }
    assert specs.migrate_registry_doc(once) == once


@settings(max_examples=30, deadline=None)
@given(_gate_v1)
def test_a27_file_migration_keeps_original_as_v1_bak(doc: dict[str, Any]) -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "gate_status.json"
        p.write_text(json.dumps(doc))
        original = p.read_bytes()
        assert specs.ensure_v2(p, "gate") is True
        assert (Path(d) / "gate_status.json.v1.bak").read_bytes() == original
        assert read_json(p) == specs.migrate_gate_doc(doc)
        assert specs.ensure_v2(p, "gate") is False  # second load: nothing to do
        assert (Path(d) / "gate_status.json.v1.bak").read_bytes() == original


def test_ensure_v2_leaves_absent_and_unparsable_files_alone(tmp_path: Path) -> None:
    assert specs.ensure_v2(tmp_path / "gate_status.json", "gate") is False
    assert not (tmp_path / "gate_status.json").exists()
    bad = tmp_path / "tier_registry.json"
    bad.write_text("{nope")
    with pytest.raises(StateFileError, match="tier_registry.json"):
        specs.ensure_v2(bad, "registry")
    assert bad.read_text() == "{nope"
    assert not (tmp_path / "tier_registry.json.v1.bak").exists()


# ------------------------------------------------------------------ keys and refs
def test_ref_key_roundtrip() -> None:
    assert specs.ref("capme-engine", "4.2") == "4.2"
    assert specs.ref("capme-agent-frontend", "4.2") == "capme-agent-frontend/4.2"
    assert specs.key("capme-engine", "4.2") == "capme-engine/4.2"
    assert specs.split_ref("4.2") == ("capme-engine", "4.2")
    assert specs.split_ref("capme-agent-frontend/4.2") == ("capme-agent-frontend", "4.2")
    assert specs.key_to_ref("capme-engine/4.2") == "4.2"
    assert specs.ref_to_key("4.2") == "capme-engine/4.2"
    assert specs.ref_to_key("x/4.2") == "x/4.2"


def test_harness_dirs_keep_engine_paths_and_add_the_spec_segment() -> None:
    assert hashes.task_dirs("12.2")["python"] == "tests/properties/python/12.2"
    assert hashes.task_dirs("capme-agent-frontend/5.2") == {
        "python": "tests/properties/python/capme-agent-frontend/5.2",
        "typescript": "tests/properties/desktop/capme-agent-frontend/5.2",
        "kotlin": "tests/properties/android/capme-agent-frontend/5.2",
    }
    assert hashes.ir_path_of("12.2") == "verification/ir/12.2.json"
    assert hook.harness_target("capme-agent-frontend/5.1") == "capme-agent-frontend/5.2"
    assert hook.harness_target("5.1") == "5.2"


# ------------------------------------------------------------------ payload
@pytest.mark.parametrize(
    ("body", "spec"),
    [
        ({"task_name": "1.1 X", "spec_name": "/r/.kiro/specs/capme-agent-frontend/tasks.md"}, "capme-agent-frontend"),
        ({"task_id": "1.1", "tasks_file": ".kiro/specs/capme-agent-frontend/tasks.md"}, "capme-agent-frontend"),
        ({"task_id": "1.1", "spec": "capme-agent-frontend"}, "capme-agent-frontend"),
        ({"task_id": "1.1", "spec_name": "capme-agent-frontend"}, "capme-agent-frontend"),
        ({"task_id": "1.1", "tasks_file": "tasks.md"}, None),
        ({"task_id": "1.1"}, None),
        ({"task_id": "1.1", "spec": "../etc"}, None),
    ],
)
def test_payload_spec(body: dict[str, str], spec: str | None) -> None:
    assert hook_payload.parse(json.dumps(body)).spec == spec


# ------------------------------------------------------------------ registry
ENGINE_TASKS = """\
- [ ] 1.1 (a) Locked
  - _Tier: 2_
  - _Tags: locked-tests_
- [ ] 1.2 (b) Implement
  - _Tier: 2_
- [ ] 1.3 Tier one
  - _Tier: 1_
"""
OTHER_TASKS = """\
- [ ] 1.1 (a) Locked
  - _Tier: 2_
  - _Tags: locked-tests_
- [ ] 1.2 (b) Implement
  - _Tier: 2_
- [ ] 1.3 Tier one
  - _Tier: 1_
  - _Requirements: 9.9_
"""
OTHER = "capme-agent-frontend"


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
    for spec, text in (("capme-engine", ENGINE_TASKS), (OTHER, OTHER_TASKS)):
        d = r / ".kiro" / "specs" / spec
        d.mkdir(parents=True)
        (d / "tasks.md").write_text(text)
    git(r, "add", "-A")
    git(r, "commit", "-qm", "init")
    return r


def test_discover_specs_and_sync_all(repo: Path) -> None:
    found = specs.discover_specs(repo)
    assert list(found) == [OTHER, "capme-engine"]
    out = repo / "verification" / "tier_registry.json"
    regs = tiers.sync_all(repo, out)
    assert [r.spec for r in regs] == [OTHER, "capme-engine"]
    data = json.loads(out.read_text())
    assert data["version"] == 2 and set(data["specs"]) == {OTHER, "capme-engine"}
    assert tiers.lookup("1.3", out, OTHER) is not None
    assert tiers.lookup("1.3", out, OTHER).requirement_ids == ["9.9"]  # type: ignore[union-attr]
    assert tiers.lookup("1.3", out).requirement_ids == []  # type: ignore[union-attr]
    assert tiers.lookup("1.3", out, "nope") is None
    reg = tiers.load_registry(out, OTHER)
    assert not tiers.is_stale(reg, repo / ".kiro/specs" / OTHER / "tasks.md")
    assert tiers.is_stale(tiers.load_registry(out, "nope"), repo / ".kiro/specs" / OTHER / "tasks.md")


def test_sync_one_spec_keeps_the_other_sections(repo: Path) -> None:
    out = repo / "verification" / "tier_registry.json"
    tiers.sync_all(repo, out)
    before = json.loads(out.read_text())["specs"]["capme-engine"]
    (repo / ".kiro/specs" / OTHER / "tasks.md").write_text(OTHER_TASKS + "- [ ] 1.4 More\n  - _Tier: 0_\n")
    tiers.sync(repo / ".kiro/specs" / OTHER / "tasks.md", out)
    after = json.loads(out.read_text())["specs"]
    assert after["capme-engine"] == before
    assert [t["task_id"] for t in after[OTHER]["tasks"]][-1] == "1.4"


def test_v1_registry_is_read_as_the_engine_spec_and_extended_on_sync(repo: Path) -> None:
    out = repo / "verification" / "tier_registry.json"
    v1 = {"version": 1, "tasks_md_sha256": "ab" * 32, "tasks": [
        {"task_id": "1.1", "title": "t", "tier": 2, "tags": [], "requirement_ids": [], "stubs": []}]}
    out.parent.mkdir(parents=True)
    out.write_text(json.dumps(v1))
    assert tiers.lookup("1.1", out) is not None
    assert tiers.lookup("1.1", out, OTHER) is None
    tiers.sync(repo / ".kiro/specs" / OTHER / "tasks.md", out)
    data = json.loads(out.read_text())
    assert data["specs"]["capme-engine"]["tasks"] == v1["tasks"]
    assert OTHER in data["specs"]


# ------------------------------------------------------------------ hooks
def _ok(cmd: list[str], cwd: Path, env: dict[str, str], timeout: int) -> CommandResult:
    return CommandResult(0, "", "")


def _payload(task_id: str, spec: str | None) -> str:
    body: dict[str, str] = {"taskId": task_id}
    if spec:
        body["tasks_file"] = f".kiro/specs/{spec}/tasks.md"
    return json.dumps(body)


def _pre(repo: Path, task_id: str, spec: str | None = None) -> int:
    return hook.main(["pre"], stdin_text=_payload(task_id, spec), repo=repo, env=ENV)


def _post(repo: Path, task_id: str, spec: str | None = None) -> int:
    return hook.main(["post"], stdin_text=_payload(task_id, spec), repo=repo, env=ENV, executor=_ok)


def _gate(repo: Path) -> dict[str, dict[str, Any]]:
    return json.loads((repo / "verification" / "gate_status.json").read_text())["tasks"]  # type: ignore[no-any-return]


def test_same_task_id_in_two_specs_is_two_tasks(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    # 1.3 is Tier 1 in both specs; run it in the second spec first, then the engine
    assert _pre(repo, "1.3", OTHER) == 0
    (repo / "src" / "a.py").write_text("x = 2\n")
    assert _post(repo, "1.3", OTHER) == 0
    assert _pre(repo, "1.3") == 0
    assert _post(repo, "1.3") == 0
    tasks = _gate(repo)
    assert set(tasks) == {f"{OTHER}/1.3", "capme-engine/1.3"}
    assert (repo / "verification/task_state" / OTHER / "1.3.json").is_file()  # added <spec> segment
    assert (repo / "verification/task_state/1.3.json").is_file()  # engine path unchanged
    assert json.loads((repo / "verification/gate_status.json").read_text())["version"] == 2


def test_pre_is_blocked_only_by_failures_of_the_same_spec(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    gate = repo / "verification" / "gate_status.json"
    gate.write_text(json.dumps({"version": 2, "tasks": {
        "capme-engine/1.2": {"status": "FAILED", "ts_utc": "t", "failing_oracles": [],
                             "consecutive_failures": 1, "reason": "x"}}}))
    assert _pre(repo, "1.3", OTHER) == 0  # an engine failure does not block the other spec
    assert _pre(repo, "1.3") == 2  # but it blocks the engine
    gate.write_text(json.dumps({"version": 2, "tasks": {
        f"{OTHER}/1.2": {"status": "ARBITRATING", "ts_utc": "t", "failing_oracles": [],
                         "consecutive_failures": 3, "reason": "x"}}}))
    assert _pre(repo, "1.3", OTHER) == 2
    assert _pre(repo, "1.3") == 0


def test_first_run_migrates_a_v1_gate_file_and_keeps_every_record(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    rec = {"status": "WAIVED", "ts_utc": "2026-11-08T09:09:32.107921+00:00", "failing_oracles": [],
           "consecutive_failures": 1, "reason": "waived"}
    gate = repo / "verification" / "gate_status.json"
    gate.write_text(json.dumps({"version": 1, "tasks": {"1.1": rec}}))
    original = gate.read_bytes()
    assert _pre(repo, "1.3") == 0
    assert (repo / "verification" / "gate_status.json.v1.bak").read_bytes() == original
    assert json.loads(gate.read_text()) == {"version": 2, "tasks": {"capme-engine/1.1": rec}}


def test_locked_tests_task_locks_the_harness_of_the_next_sibling_in_its_spec(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    assert _pre(repo, "1.1", OTHER) == 0
    d = repo / "tests/properties/python" / OTHER / "1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    assert _post(repo, "1.1", OTHER) == 0
    assert _gate(repo)[f"{OTHER}/1.1"]["status"] == "PASSED"
    raw = json.loads((repo / "verification/harness_hashes.json").read_text())
    assert f"{OTHER}/1.2" in raw and "1.2" not in raw
    assert hashes.read_hashes(repo)[f"{OTHER}/1.2"][0]["path"] == f"tests/properties/python/{OTHER}/1.2/test_p.py"
    assert hashes.verify_hashes(repo, f"{OTHER}/1.2", hashes.read_hashes(repo)) == []


def test_tier2_pre_needs_the_harness_recorded_under_the_spec_key(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    # a harness recorded for the ENGINE task 1.2 must not satisfy the other spec's 1.2
    d = repo / "tests/properties/python/1.2"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    hashes.lock_harness(repo, "1.2")
    assert _pre(repo, "1.2") == 0
    assert _pre(repo, "1.2", OTHER) == 2


# ------------------------------------------------------------------ PreToolUse guard
def _guard(repo: Path, tool_input: dict[str, str]) -> int:
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "verification" / "pretooluse_guard.py")],
        input=json.dumps({"tool_name": "fs_write", "tool_input": tool_input}),
        cwd=repo, capture_output=True, text=True, check=False,
    )
    return proc.returncode


def test_guard_finds_the_single_active_task_across_specs(repo: Path) -> None:
    tiers.sync_all(repo, repo / "verification" / "tier_registry.json")
    target = {"path": f"tests/properties/python/{OTHER}/1.2/test_p.py", "text": "x"}
    assert _guard(repo, target) == 2  # nothing in progress
    other_md = repo / ".kiro/specs" / OTHER / "tasks.md"
    other_md.write_text(OTHER_TASKS.replace("[ ] 1.1", "[-] 1.1"))
    assert _guard(repo, target) == 0  # 1.1 of the other spec is locked-tests
    other_md.write_text(OTHER_TASKS.replace("[ ] 1.2", "[-] 1.2"))
    assert _guard(repo, target) == 2  # 1.2 is not
    (repo / ".kiro/specs/capme-engine/tasks.md").write_text(ENGINE_TASKS.replace("[ ] 1.1", "[-] 1.1"))
    assert _guard(repo, target) == 2  # two tasks in progress across specs: fail closed
    assert _guard(repo, {"path": "src/a.py", "text": "x"}) == 0  # not a protected path


def test_guard_reads_a_v1_registry_as_the_engine_spec(repo: Path) -> None:
    v1 = {"version": 1, "tasks_md_sha256": "00", "tasks": [
        {"task_id": "1.1", "title": "t", "tier": 2, "tags": ["locked-tests"], "requirement_ids": [], "stubs": []}]}
    (repo / "verification").mkdir(exist_ok=True)
    (repo / "verification/tier_registry.json").write_text(json.dumps(v1))
    (repo / ".kiro/specs/capme-engine/tasks.md").write_text(ENGINE_TASKS.replace("[ ] 1.1", "[-] 1.1"))
    assert _guard(repo, {"path": "tests/properties/python/1.2/test_p.py", "text": "x"}) == 0


# ------------------------------------------------------------------ slicer
def test_spec_slice_takes_a_spec_name() -> None:
    cmd = [sys.executable, str(REPO_ROOT / "scripts/spec_slice.py")]
    ok = subprocess.run([*cmd, "1.1", "--spec", "capme-agent-frontend"], capture_output=True, text=True)
    assert ok.returncode == 0 and "Multi-spec verification pipeline" in ok.stdout
    engine = subprocess.run([*cmd, "4.2"], capture_output=True, text=True)
    assert engine.returncode == 0  # default spec is the engine
    missing = subprocess.run([*cmd, "1.1", "--spec", "nope"], capture_output=True, text=True)
    assert missing.returncode == 2 and "nope" in missing.stderr
    bad = subprocess.run([*cmd, "1.1", "--spec", "../x"], capture_output=True, text=True)
    assert bad.returncode == 2
