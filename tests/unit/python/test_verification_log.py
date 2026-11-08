import json
import threading
import uuid
from pathlib import Path
from typing import Any

import pytest

from capme_verification.config import SettingsError, load_settings
from capme_verification.log.schema import parse_event, to_line
from capme_verification.log.writer import ToolError, append

ENV = {
    "VERIFICATION_PROJECT_ID": "capme",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}


def ev(**kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "event_id": str(uuid.uuid4()), "ts_utc": "2025-01-01T00:00:00Z", "project_id": "x",
        "task_id": "2.1", "task_title": "t", "tier": 1, "stage": 0,
        "oracle_type": "MUTATION_GATE", "mr_class": None, "requirement_ids": ["25.1"],
        "oracle_name": "o", "outcome": "PASSED", "counterexample": None,
        "hypothesis_examples_tried": None, "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": None, "mutation_kill_rate": None, "surviving_mutants": None,
        "vanilla_shadow_missed": None, "false_positive_reason": None,
        "arbiter_resolution": None, "token_cost_usd": None, "langfuse_trace_id": None,
        "notes": None,
    }
    d.update(kw)
    return d


def test_settings_ok_and_default_path() -> None:
    s = load_settings(ENV)
    assert str(s.VERIFICATION_LOG_PATH) == "verification/log/verification_log.jsonl"
    assert s.model_for_role("ARBITER") == "a"


def test_settings_missing_project_id() -> None:
    env = {k: v for k, v in ENV.items() if k != "VERIFICATION_PROJECT_ID"}
    with pytest.raises(SettingsError, match="VERIFICATION_PROJECT_ID"):
        load_settings(env)
    with pytest.raises(SettingsError, match="VERIFICATION_PROJECT_ID"):
        load_settings({**ENV, "VERIFICATION_PROJECT_ID": ""})


def test_settings_models_unset_or_equal() -> None:
    with pytest.raises(SettingsError, match="VERIFICATION_ARBITER_MODEL"):
        load_settings({k: v for k, v in ENV.items() if k != "VERIFICATION_ARBITER_MODEL"})
    with pytest.raises(SettingsError, match="must differ"):
        load_settings({**ENV, "VERIFICATION_VERIFIER_MODEL": "b"})


def test_append_roundtrip_and_project_override(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    e = ev()
    assert isinstance(append(e, p, "proj"), uuid.UUID)
    line = p.read_text()
    assert line.endswith("\n") and line.count("\n") == 1
    obj = json.loads(line)
    assert obj["project_id"] == "proj" and obj["notes"] is None
    parsed = parse_event(obj)
    assert parse_event(json.loads(to_line(parsed))) == parsed


def test_prefix_preserved_and_duplicate_rejected(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    e = ev()
    append(e, p, "proj")
    before = p.read_bytes()
    r = append(e, p, "proj")
    assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"
    assert p.read_bytes() == before
    append(ev(), p, "proj")
    assert p.read_bytes().startswith(before)


def test_stale_index_rebuilt(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    e = ev()
    append(e, p, "proj")
    (tmp_path / "log.jsonl.ids").unlink()
    r = append(e, p, "proj")
    assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"


def test_schema_rejections_write_nothing(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    missing = ev()
    del missing["notes"]
    for bad in (
        missing, ev(stage=7), ev(extra_field=1), ev(vanilla_test_count=1),
        ev(ts_utc="2025-01-01T00:00:00+02:00"), ev(event_id=str(uuid.uuid1())),
        ev(oracle_type="PBT_INVARIANT", outcome="CAUGHT_BUG"),
    ):
        r = append(bad, p, "proj")
        assert isinstance(r, ToolError) and r.code == "SCHEMA"
    assert not p.exists() or p.read_bytes() == b""


def test_caught_bug_with_counterexample_ok(tmp_path: Path) -> None:
    r = append(
        ev(oracle_type="PBT_INVARIANT", outcome="CAUGHT_BUG", counterexample="x=0",
           hypothesis_examples_tried=5, hypothesis_shrink_steps=2),
        tmp_path / "l.jsonl", "p",
    )
    assert isinstance(r, uuid.UUID)


def test_incomplete_tail_refused(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    p.write_bytes(b'{"partial"')
    r = append(ev(), p, "proj")
    assert isinstance(r, ToolError) and r.code == "LOG_TAIL_INCOMPLETE"
    assert p.read_bytes() == b'{"partial"'


def test_secret_redacted(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    append(ev(notes="key sk-ant-abcdefghij1234"), p, "proj")
    assert "sk-ant-" not in p.read_text()


def test_concurrent_appends_each_one_line(tmp_path: Path) -> None:
    p = tmp_path / "log.jsonl"
    ts = [threading.Thread(target=append, args=(ev(), p, "proj")) for _ in range(20)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    lines = p.read_text().splitlines()
    assert len(lines) == 20 and len({json.loads(x)["event_id"] for x in lines}) == 20
