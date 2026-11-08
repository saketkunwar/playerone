"""Unit tests for the Path-built Verification_Log writer and the Gate_Status document (task 4.2)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

from capme_verification.config import load_settings
from capme_verification.gate_status import StateFileError, read_gate_status, write_json_atomic
from capme_verification.log.writer import ToolError, VerificationLogWriter

ENV = {
    "VERIFICATION_PROJECT_ID": "capme",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}


def _event() -> dict[str, Any]:
    return {
        "event_id": str(uuid4()),
        "ts_utc": "2024-01-01T00:00:00Z",
        "project_id": "caller",
        "task_id": "4.2",
        "task_title": "t",
        "tier": 2,
        "stage": 3,
        "oracle_type": "PBT_INVARIANT",
        "mr_class": None,
        "requirement_ids": ["25.1"],
        "oracle_name": "o",
        "outcome": "PASSED",
        "counterexample": None,
        "hypothesis_examples_tried": None,
        "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": 1,
        "mutation_kill_rate": None,
        "surviving_mutants": None,
        "vanilla_shadow_missed": None,
        "false_positive_reason": None,
        "arbiter_resolution": None,
        "token_cost_usd": None,
        "langfuse_trace_id": None,
        "notes": None,
    }


def test_path_writer_takes_project_id_from_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VERIFICATION_PROJECT_ID", "from-env")
    log = tmp_path / "log.jsonl"
    w = VerificationLogWriter(log)
    assert w.log_path == log
    assert isinstance(w.append(_event()), UUID)
    assert json.loads(log.read_text())["project_id"] == "from-env"


def test_path_writer_without_project_id_names_the_variable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VERIFICATION_PROJECT_ID", raising=False)
    with pytest.raises(KeyError, match="VERIFICATION_PROJECT_ID"):
        VerificationLogWriter(tmp_path / "log.jsonl")


def test_path_writer_with_empty_project_id_rejects_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VERIFICATION_PROJECT_ID", "")
    log = tmp_path / "log.jsonl"
    result = VerificationLogWriter(log).append(_event())
    assert isinstance(result, ToolError) and result.code == "SCHEMA"
    assert not log.exists() or log.read_bytes() == b""


def test_settings_writer_still_works(tmp_path: Path) -> None:
    log = tmp_path / "log.jsonl"
    w = VerificationLogWriter(load_settings({**ENV, "VERIFICATION_LOG_PATH": str(log)}))
    assert w.project_id == "capme"
    assert isinstance(w.append(_event()), UUID)


def test_read_gate_status_returns_the_stored_document(tmp_path: Path) -> None:
    p = tmp_path / "gate_status.json"
    doc = {"version": 1, "tasks": {"4.2": {"status": "PASSED"}}}
    write_json_atomic(p, doc)
    assert read_gate_status(p) == doc


@pytest.mark.parametrize("body", ["[]", '{"tasks": []}', '{"tasks": {"1": 3}}', '{"version": 1}'])
def test_read_gate_status_wrong_shape_names_file(tmp_path: Path, body: str) -> None:
    p = tmp_path / "gate_status.json"
    p.write_text(body)
    with pytest.raises(StateFileError, match="gate_status.json"):
        read_gate_status(p)
