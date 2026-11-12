"""Gap-filling unit tests for the verification core (task 2.7).

Covers registry misses, unparsable state files, scope violations, duplicate event IDs and
incomplete log tails at the hook and log-writer level. Temporary repos only.
"""
from __future__ import annotations

import json
import subprocess
import uuid
from pathlib import Path

import pytest

from capme_verification import hook, scope, tiers
from capme_verification.harness.runner import CommandResult
from capme_verification.log.writer import ToolError, VerificationLogWriter, append
from capme_verification.config import load_settings

ENV = {
    "VERIFICATION_PROJECT_ID": "t",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}

TASKS = """\
- [ ] 1.4 Tier one
  - _Tier: 1_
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


def pre(repo: Path, task_id: str) -> int:
    return hook.main(["pre"], stdin_text=json.dumps({"taskId": task_id}), repo=repo, env=ENV)


def post(repo: Path, task_id: str) -> int:
    return hook.main(
        ["post"], stdin_text=json.dumps({"taskId": task_id}), repo=repo, env=ENV, executor=ok_exec
    )


def gate(repo: Path) -> dict[str, dict[str, object]]:
    data = json.loads((repo / "verification" / "gate_status.json").read_text())
    # v2 keys are "<spec>/<id>"; these engine tests index by bare id
    return {k.removeprefix("capme-engine/"): v for k, v in data["tasks"].items()}


# ---- registry misses (Req 24.13)
def test_pre_registry_miss_is_tier2_and_needs_locked_harness(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pre(repo, "9.9") == 2
    captured = capsys.readouterr()
    assert "not in Tier_Registry; treating as Tier 2" in captured.out
    assert "no locked harness is recorded for task 9.9" in captured.err


def test_post_registry_miss_is_tier2_and_fails(repo: Path) -> None:
    d = repo / "tests" / "properties" / "python" / "9.9"
    d.mkdir(parents=True)
    (d / "test_p.py").write_text("def test_x():\n    pass\n")
    assert hook.pipeline.lock_harness(repo, "9.9")
    assert pre(repo, "9.9") == 0
    (repo / "src" / "a.py").write_text("x = 2\n")
    assert post(repo, "9.9") == 0
    rec = gate(repo)["9.9"]
    # A Tier 1 task with the same change and passing checks would be PASSED. Tier 2 runs the
    # mutation gate, which the stub executor cannot satisfy.
    assert rec["status"] == "FAILED"


# ---- unparsable state files (Req 24.14)
def test_pre_unparsable_registry_names_file(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "verification" / "tier_registry.json").write_text("{nope")
    assert pre(repo, "1.4") == 2
    assert "tier_registry.json" in capsys.readouterr().err


def test_pre_unparsable_gate_status_names_file(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    (repo / "verification" / "gate_status.json").write_text("{nope")
    assert pre(repo, "1.4") == 2
    assert "gate_status.json" in capsys.readouterr().err
    assert not (repo / "verification" / "task_state" / "1.4.json").exists()


def test_post_unparsable_gate_status_exits_0_without_overwriting(
    repo: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert pre(repo, "1.4") == 0
    path = repo / "verification" / "gate_status.json"
    path.write_text("{nope")
    assert post(repo, "1.4") == 0
    assert "gate_status.json" in capsys.readouterr().err
    assert path.read_text() == "{nope"


# ---- scope violations (Req 24.24, 24.40)
@pytest.mark.parametrize(
    "rel", ["tests/properties/python/1.4/test_x.py", "verification/extra.json", ".kiro/x.json"]
)
def test_post_scope_violation_fails_and_names_path(repo: Path, rel: str) -> None:
    assert pre(repo, "1.4") == 0
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n")
    assert post(repo, "1.4") == 0
    rec = gate(repo)["1.4"]
    assert rec["status"] == "FAILED"
    assert "out_of_scope" in str(rec["reason"]) and rel in str(rec["reason"])


def test_scope_check_range_flags_properties_deletion(repo: Path) -> None:
    from capme_verification import snapshots

    d = repo / "tests" / "properties" / "python" / "1.4"
    d.mkdir(parents=True)
    (d / "t.py").write_text("x\n")
    base = snapshots.take(repo, "base")
    (d / "t.py").unlink()
    head = snapshots.take(repo, "head")
    assert scope.check_range(repo, base, head, []) == ["tests/properties/python/1.4/t.py"]


# ---- duplicate event IDs and incomplete tails (Req 25.2, 25.5)
def _event(event_id: str) -> dict[str, object]:
    return {
        "event_id": event_id, "ts_utc": "2025-01-01T00:00:00Z", "project_id": "x",
        "task_id": "2.7", "task_title": "t", "tier": 1, "stage": 0,
        "oracle_type": "MUTATION_GATE", "mr_class": None, "requirement_ids": ["25.2"],
        "oracle_name": "o", "outcome": "PASSED", "counterexample": None,
        "hypothesis_examples_tried": None, "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": None, "mutation_kill_rate": None, "surviving_mutants": None,
        "vanilla_shadow_missed": None, "false_positive_reason": None,
        "arbiter_resolution": None, "token_cost_usd": None, "langfuse_trace_id": None,
        "notes": None,
    }


def test_duplicate_id_rejected_even_with_different_content(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    eid = str(uuid.uuid4())
    assert isinstance(append(_event(eid), p, "proj"), uuid.UUID)
    before = p.read_bytes()
    changed = _event(eid)
    changed["notes"] = "different"
    r = append(changed, p, "proj")
    assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"
    assert p.read_bytes() == before


def test_corrupt_index_falls_back_to_scan_for_duplicates(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    eid = str(uuid.uuid4())
    append(_event(eid), p, "proj")
    (tmp_path / "log.jsonl.ids").write_text("garbage\n")
    r = append(_event(eid), p, "proj")
    assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"


def test_incomplete_tail_after_valid_lines_refused_without_repair(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    append(_event(str(uuid.uuid4())), p, "proj")
    with p.open("ab") as f:
        f.write(b'{"event_id": "trunc')
    before = p.read_bytes()
    r = append(_event(str(uuid.uuid4())), p, "proj")
    assert isinstance(r, ToolError) and r.code == "LOG_TAIL_INCOMPLETE"
    assert p.read_bytes() == before
    # A second attempt is refused too: the tail is never repaired.
    r2 = append(_event(str(uuid.uuid4())), p, "proj")
    assert isinstance(r2, ToolError) and r2.code == "LOG_TAIL_INCOMPLETE"
    assert p.read_bytes() == before


def test_writer_class_uses_settings_and_refuses_incomplete_tail(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    p.write_bytes(b"{")
    w = VerificationLogWriter(load_settings({**ENV, "VERIFICATION_LOG_PATH": str(p)}))
    r = w.append(_event(str(uuid.uuid4())))
    assert isinstance(r, ToolError) and r.code == "LOG_TAIL_INCOMPLETE"
    assert p.read_bytes() == b"{"
