"""Task 23.1: HARDENED_FALSE_NEGATIVE event, MCP tool and Showcase_Report (frontend Req 24.7, 24.8)."""
import asyncio
import json
import uuid
from pathlib import Path
from typing import Any

import pytest

from capme_verification import pipeline
from capme_verification.config import VerificationSettings, load_settings
from capme_verification.log.schema import HardenedFalseNegativeEvent, VerificationEvent, parse_event
from capme_verification.log.writer import append
from capme_verification.report import generate_showcase_report, render_report
from capme_verification.report.render import read_events
from capme_verification.server import build_server

ENV = {
    "VERIFICATION_PROJECT_ID": "capme",
    "VERIFICATION_BUILDER_MODEL": "b",
    "VERIFICATION_VERIFIER_MODEL": "v",
    "VERIFICATION_ARBITER_MODEL": "a",
}
SPEC = "capme-agent-frontend"


def base(**kw: Any) -> dict[str, Any]:
    d: dict[str, Any] = {
        "event_id": str(uuid.uuid4()), "ts_utc": "2026-11-13T07:00:00Z", "project_id": "capme",
        "task_id": f"{SPEC}/19.2", "task_title": "(b) Implement the Work_Verifier", "tier": 2,
        "stage": 6, "oracle_type": "HARDENED_FALSE_NEGATIVE", "mr_class": None,
        "requirement_ids": ["11.1"], "oracle_name": "hardened_false_negative:vanilla",
        "outcome": "HARDENED_FALSE_NEGATIVE", "counterexample": None,
        "hypothesis_examples_tried": None, "hypothesis_shrink_steps": None,
        "stage_wall_clock_ms": None, "mutation_kill_rate": None, "surviving_mutants": None,
        "vanilla_shadow_missed": None, "false_positive_reason": None, "arbiter_resolution": None,
        "token_cost_usd": None, "langfuse_trace_id": None, "notes": None,
        "spec": SPEC, "violated_criterion": "11.1", "defect_summary": "one line",
        "finder": "vanilla", "finder_ref": "test_x", "fixing_task_id": f"{SPEC}/19.4",
    }
    d.update(kw)
    return d


def old_event(**kw: Any) -> dict[str, Any]:
    d = base(oracle_type="PBT_INVARIANT", outcome="PASSED", task_id="4.2", tier=2)
    for k in ("spec", "violated_criterion", "defect_summary", "finder", "finder_ref", "fixing_task_id"):
        del d[k]
    d.update(kw)
    return d


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    (tmp_path / "verification").mkdir()
    gate = {"version": 2, "tasks": {f"{SPEC}/19.2": {"status": "PASSED"}, f"{SPEC}/5.2": {"status": "FAILED"}}}
    (tmp_path / "verification" / "gate_status.json").write_text(json.dumps(gate))
    return tmp_path


def settings(repo: Path) -> VerificationSettings:
    return load_settings({**ENV, "VERIFICATION_LOG_PATH": str(repo / "log.jsonl")})


def record(repo: Path, **kw: Any) -> Any:
    args: dict[str, Any] = dict(
        spec=SPEC, task_id="19.2", task_title="(b) Implement the Work_Verifier",
        violated_criterion="11.1", defect_summary="modified tracked file reported ADDED",
        finder="vanilla", finder_ref="test_a", fixing_task_id=f"{SPEC}/19.4",
        ts_utc="2026-11-13T08:00:00.000000Z")
    args.update(kw)
    return pipeline.record_hardened_false_negative(settings(repo), repo, **args)


# ---- schema
def test_schema_accepts_and_roundtrips() -> None:
    ev = parse_event(base())
    assert isinstance(ev, HardenedFalseNegativeEvent)
    assert ev.finder == "vanilla" and ev.fixing_task_id == f"{SPEC}/19.4"


@pytest.mark.parametrize("missing", ["spec", "violated_criterion", "defect_summary", "finder", "finder_ref", "fixing_task_id"])
def test_schema_requires_every_field(missing: str) -> None:
    d = base()
    del d[missing]
    with pytest.raises(ValueError):
        parse_event(d)


@pytest.mark.parametrize("bad", [
    {"finder": "reviewer"}, {"defect_summary": "two\nlines"}, {"defect_summary": ""},
    {"tier": 1}, {"spec": "other-spec"}, {"outcome": "PASSED"},
])
def test_schema_rejects(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        parse_event(base(**bad))


def test_hfn_fields_not_allowed_on_other_events() -> None:
    with pytest.raises(ValueError):
        parse_event(base(oracle_type="PBT_INVARIANT", outcome="PASSED"))


def test_engine_task_ref_is_bare() -> None:
    assert parse_event(base(spec="capme-engine", task_id="19.2")).task_id == "19.2"


# ---- tool
def test_tool_appends_one_valid_line(repo: Path) -> None:
    out = record(repo)
    assert out.event_id
    lines = (repo / "log.jsonl").read_text().splitlines()
    assert len(lines) == 1
    ev = parse_event(json.loads(lines[0]))
    assert isinstance(ev, HardenedFalseNegativeEvent)
    assert (ev.task_id, ev.tier, ev.requirement_ids) == (f"{SPEC}/19.2", 2, ["11.1"])


def test_tool_refuses_task_without_passed_gate(repo: Path) -> None:
    assert record(repo, task_id="5.2").code == "GATE_NOT_PASSED"
    assert record(repo, task_id="99.9").code == "GATE_NOT_PASSED"
    assert not (repo / "log.jsonl").exists()


def test_tool_refuses_missing_gate_file(tmp_path: Path) -> None:
    assert record(tmp_path).code == "GATE_NOT_PASSED"


def test_tool_refuses_duplicate_and_keeps_log(repo: Path) -> None:
    record(repo)
    before = (repo / "log.jsonl").read_bytes()
    assert record(repo).code == "DUPLICATE_DEFECT"
    assert (repo / "log.jsonl").read_bytes() == before
    assert not hasattr(record(repo, finder_ref="test_b"), "code")  # other finder ref is new


def test_tool_rejects_bad_finder_without_writing(repo: Path) -> None:
    assert record(repo, finder="nobody").code == "SCHEMA"
    assert not (repo / "log.jsonl").exists()


def test_mcp_tool_registered_and_callable(repo: Path) -> None:
    server = build_server(settings(repo), repo)
    assert "record_hardened_false_negative" in {t.name for t in asyncio.run(server.list_tools())}
    res = asyncio.run(server.call_tool("record_hardened_false_negative", dict(
        spec=SPEC, task_id="19.2", task_title="t", violated_criterion="11.8",
        defect_summary="s", finder="live_test", finder_ref="test_live", fixing_task_id="x/1")))
    assert "event_id" in str(res)
    assert len((repo / "log.jsonl").read_text().splitlines()) == 1


# ---- old log compatibility
def test_old_lines_stay_readable_and_untouched(repo: Path) -> None:
    log = repo / "log.jsonl"
    assert not hasattr(append(old_event(), log, "capme"), "code")
    old = log.read_bytes()
    record(repo)
    assert log.read_bytes().startswith(old)  # appended, nothing rewritten
    events, unreadable = read_events(log)
    assert unreadable == 0
    assert type(events[0]) is VerificationEvent and isinstance(events[1], HardenedFalseNegativeEvent)


def test_real_log_lines_all_parse() -> None:
    p = Path(__file__).resolve().parents[3] / "verification" / "log" / "verification_log.jsonl"
    if not p.exists():
        pytest.skip("no log")
    _, unreadable = read_events(p)
    assert unreadable == 0


# ---- report
def test_report_row_and_sections(repo: Path) -> None:
    log = repo / "log.jsonl"
    append(old_event(), log, "capme")
    record(repo, violated_criterion="11.1", finder_ref="test_a")
    record(repo, violated_criterion="11.8", finder_ref="test_b", defect_summary="OOM mislabelled")
    text = render_report(*read_events(log))
    assert "### Task capme-agent-frontend/19.2:" in text
    assert "| hardened false negatives | n/a | 2 |" in text
    assert "| hardened false negatives | n/a | 0 |" in text  # the task 4.2 table
    assert text.count("### Hardened false negative ") == 2
    assert "OOM mislabelled" in text and "Found by: vanilla (test_b)" in text
    assert "Fixed in task: capme-agent-frontend/19.4" in text


def test_report_without_events_says_none(tmp_path: Path) -> None:
    assert "None recorded." in render_report(*read_events(tmp_path / "missing.jsonl"))


def test_report_is_byte_identical_and_order_independent(repo: Path, tmp_path: Path) -> None:
    record(repo, violated_criterion="11.1", finder_ref="a")
    record(repo, violated_criterion="11.8", finder_ref="b")
    out = tmp_path / "r1.md"
    generate_showcase_report(repo / "log.jsonl", out)
    first = out.read_bytes()
    generate_showcase_report(repo / "log.jsonl", out)
    assert out.read_bytes() == first
    lines = (repo / "log.jsonl").read_text().splitlines()
    (tmp_path / "rev.jsonl").write_text("\n".join(reversed(lines)) + "\n")
    out2 = tmp_path / "r2.md"
    generate_showcase_report(tmp_path / "rev.jsonl", out2)
    assert out2.read_bytes() == first
