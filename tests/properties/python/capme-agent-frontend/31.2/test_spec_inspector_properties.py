"""Locked properties for task 31.2, Spec_Inspector (A18).

Property IR
===========
A26 / Req 21.1, 21.3, 21.4: for generated tasks.md text, the product
parser must preserve task id, title, checked state, optional marker, section,
and tier, and must report malformed task metadata with its source line.

Req 21.2, 21.3: for generated task and gate states, the inspector verdict is
NOT READY for a checked Tier 2 task whose gate is missing or not PASSED or
WAIVED; otherwise it is READY WITH GAPS for a waiver or a satisfied section
with an open optional task, and READY in the remaining case.

Req 21.5: inspection is read-only.  The generated project files must be byte
for byte identical after inspection.
"""

from __future__ import annotations

import dataclasses
import hashlib
import inspect as pyinspect
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from hypothesis import example, given, strategies as st


# These are the only product modules used by this harness.  The parser is
# tested directly because A26 is a differential parser property; the CLI is
# used for the public verdict/report contract.
from capme.inspect import parser as inspector_parser


_STATUS = st.sampled_from(["PASSED", "WAIVED", "FAILED", "BLOCKED"])
_TASK_ID = st.integers(min_value=1, max_value=999).map(lambda value: f"31.{value}")
_TITLE = st.text(
    alphabet=st.characters(
        whitelist_categories=("Ll", "Lu", "Nd"), whitelist_characters=" -_"
    ),
    min_size=1,
    max_size=30,
).map(str.strip).filter(lambda value: value and "\n" not in value)
# A tasks.md title never has leading or trailing whitespace: the A18 header
# regex `\s+(.+?)\s*$` (shared with capme_verification.tiers) absorbs it.
# Titles are therefore generated already stripped (Arbiter ruling, 31.2).


def _invoke_parser(tasks_text: str, file_name: str = "tasks.md") -> Any:
    """Call the documented parser without assuming whether it accepts text or a Path.

    The design specifies the parser's behaviour, while the implementation task
    leaves the low-level input convention open.  Signature inspection chooses
    the convention explicitly; exceptions raised by the parser itself are not
    swallowed.
    """

    parse_tasks_md = inspector_parser.parse_tasks_md
    parameters = list(pyinspect.signature(parse_tasks_md).parameters.values())
    if parameters and any(
        token in (parameters[0].name or "").lower()
        for token in ("path", "file", "filename")
    ):
        with TemporaryDirectory() as directory:
            path = Path(directory) / file_name
            path.write_text(tasks_text, encoding="utf-8")
            return parse_tasks_md(path)
    return parse_tasks_md(tasks_text)


def _field(value: Any, *names: str) -> Any:
    """Read a field from a pydantic/dataclass/dict parser record."""

    if isinstance(value, dict):
        for name in names:
            if name in value:
                return value[name]
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    raise AssertionError(f"parser record has none of {names!r}: {value!r}")


def _records(parsed: Any) -> list[Any]:
    """Extract the parser's task sequence while retaining its record objects."""

    if isinstance(parsed, dict):
        for key in ("tasks", "entries", "items"):
            if key in parsed and isinstance(parsed[key], (list, tuple)):
                return list(parsed[key])
    for key in ("tasks", "entries", "items"):
        if hasattr(parsed, key):
            value = getattr(parsed, key)
            if isinstance(value, (list, tuple)):
                return list(value)
    if isinstance(parsed, (list, tuple)):
        return list(parsed)
    raise AssertionError(f"could not find task records in parser result: {parsed!r}")


def _checked_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).lower() in {"x", "done", "complete", "completed", "true"}


def _optional_value(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).lower() in {"*", "optional", "true"}


def _write_project(root: Path, tasks_text: str, gate: dict[str, Any] | None = None) -> None:
    tasks_path = root / ".kiro" / "specs" / "demo" / "tasks.md"
    tasks_path.parent.mkdir(parents=True, exist_ok=True)
    tasks_path.write_text(tasks_text, encoding="utf-8")
    if gate is not None:
        gate_path = root / "verification" / "gate_status.json"
        gate_path.parent.mkdir(parents=True, exist_ok=True)
        gate_path.write_text(json.dumps(gate), encoding="utf-8")


def _run_json_inspector(root: Path) -> Any:
    result = subprocess.run(
        [sys.executable, "-m", "capme.inspect", str(root), "--json"],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(result.stdout)


def _json_text(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True)


def _find_verdict(payload: Any) -> str:
    if isinstance(payload, dict):
        for key in ("verdict", "status"):
            value = payload.get(key)
            if isinstance(value, str) and value in {
                "READY",
                "READY WITH GAPS",
                "NOT READY",
            }:
                return value
        for value in payload.values():
            try:
                return _find_verdict(value)
            except AssertionError:
                pass
    elif isinstance(payload, list):
        for value in payload:
            try:
                return _find_verdict(value)
            except AssertionError:
                pass
    raise AssertionError(f"JSON report contains no inspector verdict: {payload!r}")


def _gate_payload(task_id: str, status: str, v2: bool) -> dict[str, Any]:
    key = f"demo/{task_id}" if v2 else task_id
    # A24 permits both registry generations while gate entries retain a
    # status-bearing record.  The inspector must select the appropriate key.
    return {"tasks": {key: {"status": status}}}


@st.composite
def _task_case(draw: st.DrawFn) -> tuple[str, list[dict[str, Any]]]:
    count = draw(st.integers(min_value=1, max_value=5))
    ids = [f"31.{index}" for index in range(1, count + 1)]
    rows: list[dict[str, Any]] = []
    lines = ["### Generated section"]
    for task_id in ids:
        checked = draw(st.booleans())
        optional = draw(st.booleans())
        title = draw(_TITLE)
        tier = draw(st.integers(min_value=0, max_value=2))
        marker = "x" if checked else " "
        optional_marker = "*" if optional else ""
        lines.append(f"- [{marker}]{optional_marker} {task_id}. {title}")
        lines.append(f"  - _Tier: {tier}_")
        rows.append(
            {
                "id": task_id,
                "title": title,
                "checked": checked,
                "optional": optional,
                "tier": tier,
            }
        )
    return "\n".join(lines) + "\n", rows


@given(case=_task_case())
@example(
    # Regression for the reported counterexample (a title with leading and
    # trailing spaces).  Per the A18 header regex the parsed title is the
    # stripped text.
    case=(
        "### Generated section\n- [ ]* 31.1.  a b \n  - _Tier: 2_\n",
        [{"id": "31.1", "title": "a b", "checked": False, "optional": True, "tier": 2}],
    )
)
def test_parser_preserves_generated_task_entries(case: tuple[str, list[dict[str, Any]]]) -> None:
    tasks_text, expected = case
    parsed = _invoke_parser(tasks_text)
    records = _records(parsed)
    assert len(records) == len(expected)

    for record, row in zip(records, expected):
        assert str(_field(record, "id", "task_id", "number")) == row["id"]
        assert str(_field(record, "title", "name")) == row["title"]
        assert _checked_value(_field(record, "checked", "done", "completed", "status")) is row[
            "checked"
        ]
        assert _optional_value(_field(record, "optional", "is_optional")) is row["optional"]
        assert int(_field(record, "tier")) == row["tier"]


@given(
    prefix=st.lists(_TITLE, min_size=0, max_size=3),
    malformed_kind=st.sampled_from(["Tier", "Tags", "Requirements", "Stubs"]),
)
def test_parser_reports_malformed_metadata_with_file_and_line(
    prefix: list[str], malformed_kind: str
) -> None:
    malformed_line = f"- _{malformed_kind}: value_ trailing text"
    tasks_text = "\n".join([*prefix, "### Section", malformed_line, ""]) 
    parsed = _invoke_parser(tasks_text)
    rendered = repr(parsed)
    # The parser's report may be a dataclass, a dict, or a list of diagnostics;
    # all forms must retain the source location required by Req 21.4.
    assert "tasks.md" in rendered or "file" in rendered.lower()
    assert "line" in rendered.lower()
    assert str(len(prefix) + 2) in rendered


@given(status=_STATUS, v2=st.booleans())
def test_verdict_follows_gate_status_rule(status: str, v2: bool) -> None:
    task_id = "31.1"
    tasks_text = (
        "### Required section\n"
        f"- [x] {task_id}. Required task\n"
        "  - _Tier: 2_\n"
    )
    gate = _gate_payload(task_id, status, v2)
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _write_project(root, tasks_text, gate)
        report = _run_json_inspector(root)

    expected = "NOT READY" if status not in {"PASSED", "WAIVED"} else (
        "READY WITH GAPS" if status == "WAIVED" else "READY"
    )
    assert _find_verdict(report) == expected


@given(
    has_required_done=st.booleans(),
    optional_open=st.booleans(),
    waived=st.booleans(),
)
def test_optional_and_waived_states_produce_ready_with_gaps(
    has_required_done: bool, optional_open: bool, waived: bool
) -> None:
    required_marker = "x" if has_required_done else " "
    optional_line = (
        "- [ ]* 31.2. Optional task\n" if optional_open else "- [x]* 31.2. Optional task\n"
    )
    tasks_text = (
        "### Section\n"
        f"- [{required_marker}] 31.1. Required task\n"
        "  - _Tier: 0_\n"
        f"{optional_line}"
        "  - _Tier: 0_\n"
    )
    gate = {"tasks": {"31.1": {"status": "WAIVED" if waived else "PASSED"}}}
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _write_project(root, tasks_text, gate)
        report = _run_json_inspector(root)

    if waived or (has_required_done and optional_open):
        expected = "READY WITH GAPS"
    else:
        expected = "READY"
    assert _find_verdict(report) == expected


def test_inspection_reports_malformed_source_line_and_is_read_only() -> None:
    tasks_text = (
        "### Held section\n"
        "> ON HOLD pending review\n"
        "- [x] 31.1. Checked task\n"
        "  - _Tier: 2_\n"
        "- _Tags: malformed_ trailing\n"
    )
    with TemporaryDirectory() as directory:
        root = Path(directory)
        _write_project(root, tasks_text, {"tasks": {"31.1": {"status": "PASSED"}}})
        before = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*")
            if path.is_file()
        }
        report = _run_json_inspector(root)
        after = {
            path: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in root.rglob("*")
            if path.is_file()
        }

    rendered = _json_text(report)
    assert "31.1" in rendered
    assert "ON HOLD" in rendered or "on_hold" in rendered.lower()
    assert "line" in rendered.lower()
    assert "5" in rendered
    assert before == after
