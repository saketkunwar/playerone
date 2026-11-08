"""Tests for capme_verification.gate_status (Req 24.14, 24.15; atomic state-file I/O).

All files live under tmp_path. The repo's verification/gate_status.json is never used.
"""
from __future__ import annotations

import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from capme_verification import gate_status as gs


def _record(status: str = "PASSED", **kw: Any) -> dict[str, Any]:
    rec = {
        "status": status,
        "ts_utc": "2025-01-02T03:04:05+00:00",
        "failing_oracles": [],
        "consecutive_failures": 0,
        "reason": None,
    }
    rec.update(kw)
    return rec


def _doc(**tasks: dict[str, Any]) -> dict[str, Any]:
    return {"version": 1, "tasks": dict(tasks)}


# --------------------------------------------------------------------------- constants


class TestConstants:
    def test_version(self) -> None:
        assert gs.GATE_STATUS_VERSION == 1

    def test_blocking_states(self) -> None:
        assert gs.BLOCKING_STATES == frozenset({"FAILED", "ARBITRATING", "RERUN"})

    @pytest.mark.parametrize("state", ["PASSED", "WAIVED"])
    def test_non_blocking_states(self, state: str) -> None:
        assert state not in gs.BLOCKING_STATES

    def test_state_error_is_value_error(self) -> None:
        assert issubclass(gs.StateFileError, ValueError)


# --------------------------------------------------------------------------- write_json_atomic


class TestWriteJsonAtomic:
    def test_writes_json_with_trailing_newline(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"a": 1})
        text = p.read_text(encoding="utf-8")
        assert text.endswith("\n") and not text.endswith("\n\n")
        assert json.loads(text) == {"a": 1}

    def test_is_indented_two_spaces(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"a": {"b": 1}})
        assert '\n  "a": {\n    "b": 1\n  }\n' in p.read_text(encoding="utf-8")

    def test_key_order_is_preserved(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"z": 1, "a": 2, "m": 3})
        assert list(json.loads(p.read_text(encoding="utf-8"))) == ["z", "a", "m"]

    def test_unicode_not_escaped(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"k": "日本語 é"})
        assert "日本語 é" in p.read_text(encoding="utf-8")

    def test_accepts_str_path(self, tmp_path: Path) -> None:
        p = tmp_path / "s.json"
        gs.write_json_atomic(str(p), [1, 2, 3])
        assert json.loads(p.read_text(encoding="utf-8")) == [1, 2, 3]

    def test_creates_parent_directories(self, tmp_path: Path) -> None:
        p = tmp_path / "x" / "y" / "state.json"
        gs.write_json_atomic(p, {})
        assert p.exists()

    def test_overwrites_existing_file(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"v": 1})
        gs.write_json_atomic(p, {"v": 2})
        assert json.loads(p.read_text(encoding="utf-8")) == {"v": 2}

    def test_leaves_no_tmp_file(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"v": 1})
        assert not (tmp_path / "state.json.tmp").exists()

    def test_creates_lock_file_beside_target(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"v": 1})
        assert (tmp_path / "state.json.lock").exists()

    def test_failed_serialisation_keeps_old_content(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        gs.write_json_atomic(p, {"v": "old"})
        with pytest.raises(TypeError):
            gs.write_json_atomic(p, {"v": object()})
        assert json.loads(p.read_text(encoding="utf-8")) == {"v": "old"}

    def test_failed_write_releases_lock_for_next_write(self, tmp_path: Path) -> None:
        p = tmp_path / "state.json"
        with pytest.raises(TypeError):
            gs.write_json_atomic(p, {"v": object()})
        gs.write_json_atomic(p, {"v": "ok"})
        assert json.loads(p.read_text(encoding="utf-8")) == {"v": "ok"}

    def test_scalar_and_list_documents(self, tmp_path: Path) -> None:
        for i, obj in enumerate([[], "text", 5, None, True]):
            p = tmp_path / f"s{i}.json"
            gs.write_json_atomic(p, obj)
            assert gs.read_json(p) == obj


# --------------------------------------------------------------------------- read_json


class TestReadJson:
    def test_round_trip(self, tmp_path: Path) -> None:
        p = tmp_path / "s.json"
        obj = {"a": [1, 2, {"b": None}], "c": "é"}
        gs.write_json_atomic(p, obj)
        assert gs.read_json(p) == obj

    def test_reads_file_not_written_by_us(self, tmp_path: Path) -> None:
        p = tmp_path / "plain.json"
        p.write_text('{"x": 1}', encoding="utf-8")
        assert gs.read_json(p) == {"x": 1}

    def test_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(FileNotFoundError):
            gs.read_json(tmp_path / "nope.json")

    def test_invalid_json_names_file(self, tmp_path: Path) -> None:
        p = tmp_path / "bad.json"
        p.write_text("{not json", encoding="utf-8")
        with pytest.raises(gs.StateFileError) as exc:
            gs.read_json(p)
        assert str(p) in str(exc.value)

    def test_empty_file_is_an_error(self, tmp_path: Path) -> None:
        p = tmp_path / "empty.json"
        p.write_text("", encoding="utf-8")
        with pytest.raises(gs.StateFileError):
            gs.read_json(p)

    def test_truncated_json_is_an_error(self, tmp_path: Path) -> None:
        p = tmp_path / "trunc.json"
        p.write_text('{"version": 1, "tasks": {"1.1": {"status": "PA', encoding="utf-8")
        with pytest.raises(gs.StateFileError):
            gs.read_json(p)

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores directory permissions")
    def test_read_only_directory_without_lock_file(self, tmp_path: Path) -> None:
        d = tmp_path / "ro"
        d.mkdir()
        p = d / "s.json"
        p.write_text('{"x": 1}', encoding="utf-8")
        d.chmod(0o555)
        try:
            assert gs.read_json(p) == {"x": 1}
        finally:
            d.chmod(0o755)


# --------------------------------------------------------------------------- read_gate_status


class TestReadGateStatus:
    def test_absent_file_records_no_statuses(self, tmp_path: Path) -> None:
        assert gs.read_gate_status(tmp_path / "gate_status.json") == {}

    def test_absent_file_in_missing_directory(self, tmp_path: Path) -> None:
        assert gs.read_gate_status(tmp_path / "no" / "such" / "gate_status.json") == {}

    def test_valid_document_returned(self, tmp_path: Path) -> None:
        p = tmp_path / "gate_status.json"
        doc = _doc(**{"4.2": _record("FAILED", consecutive_failures=2, reason="out_of_scope: a")})
        gs.write_json_atomic(p, doc)
        assert gs.read_gate_status(p) == doc

    def test_empty_tasks_mapping(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        gs.write_json_atomic(p, _doc())
        assert gs.read_gate_status(p) == {"version": 1, "tasks": {}}

    def test_accepts_str_path(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        gs.write_json_atomic(p, _doc(**{"1.1": _record()}))
        assert "1.1" in gs.read_gate_status(str(p))["tasks"]

    def test_unparsable_file_raises_naming_file(self, tmp_path: Path) -> None:
        p = tmp_path / "gate_status.json"
        p.write_text("<<<", encoding="utf-8")
        with pytest.raises(gs.StateFileError) as exc:
            gs.read_gate_status(p)
        assert str(p) in str(exc.value)

    @pytest.mark.parametrize(
        "content",
        [
            [],
            "just a string",
            42,
            None,
            {},
            {"version": 1},
            {"version": 1, "tasks": []},
            {"version": 1, "tasks": "x"},
            {"version": 1, "tasks": None},
            {"version": 1, "tasks": {"1.1": "PASSED"}},
            {"version": 1, "tasks": {"1.1": _record(), "1.2": ["x"]}},
            {"version": 1, "tasks": {"1.1": None}},
        ],
    )
    def test_wrong_shape_raises_naming_file(self, tmp_path: Path, content: Any) -> None:
        p = tmp_path / "gate_status.json"
        p.write_text(json.dumps(content), encoding="utf-8")
        with pytest.raises(gs.StateFileError) as exc:
            gs.read_gate_status(p)
        assert str(p) in str(exc.value)

    def test_unknown_extra_keys_are_tolerated(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        doc = {"version": 1, "tasks": {"1.1": _record()}, "future": True}
        p.write_text(json.dumps(doc), encoding="utf-8")
        assert gs.read_gate_status(p) == doc


# --------------------------------------------------------------------------- status_of


class TestStatusOf:
    def test_known_task(self) -> None:
        assert gs.status_of({"1.1": _record("FAILED")}, "1.1") == "FAILED"

    def test_unknown_task_is_none(self) -> None:
        assert gs.status_of({"1.1": _record()}, "9.9") is None

    def test_empty_records(self) -> None:
        assert gs.status_of({}, "1.1") is None

    def test_record_without_status(self) -> None:
        assert gs.status_of({"1.1": {"reason": "x"}}, "1.1") is None

    @pytest.mark.parametrize("bad", [None, 3, ["PASSED"], {"a": 1}])
    def test_non_string_status_is_none(self, bad: Any) -> None:
        assert gs.status_of({"1.1": {"status": bad}}, "1.1") is None

    @pytest.mark.parametrize("state", ["PASSED", "FAILED", "ARBITRATING", "RERUN", "WAIVED"])
    def test_every_state_is_returned(self, state: str) -> None:
        assert gs.status_of({"t": _record(state)}, "t") == state

    def test_no_status_means_not_blocking(self) -> None:
        assert gs.status_of({}, "x") not in gs.BLOCKING_STATES


# --------------------------------------------------------------------------- integration


class TestIntegrationGateStatusFile:
    def test_write_then_read_then_lookup(self, tmp_path: Path) -> None:
        p = tmp_path / "verification" / "gate_status.json"
        gs.write_json_atomic(
            p,
            _doc(
                **{
                    "1.1": _record("PASSED"),
                    "2.1": _record("ARBITRATING", consecutive_failures=3),
                    "3.1": _record("RERUN"),
                    "4.1": _record("WAIVED"),
                }
            ),
        )
        tasks = gs.read_gate_status(p)["tasks"]
        blocking = sorted(t for t in tasks if gs.status_of(tasks, t) in gs.BLOCKING_STATES)
        assert blocking == ["2.1", "3.1"]

    def test_update_cycle(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        gs.write_json_atomic(p, _doc(**{"1.1": _record("FAILED", consecutive_failures=1)}))
        doc = gs.read_gate_status(p)
        doc["tasks"]["1.1"] = _record("PASSED")
        gs.write_json_atomic(p, doc)
        assert gs.status_of(gs.read_gate_status(p)["tasks"], "1.1") == "PASSED"

    def test_concurrent_writers_leave_a_whole_document(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        candidates = [_doc(**{f"t{i}": _record("PASSED", reason="r" * 2000)}) for i in range(8)]

        def work(i: int) -> None:
            for _ in range(15):
                gs.write_json_atomic(p, candidates[i])

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(work, range(8)))

        assert gs.read_gate_status(p) in candidates
        assert not (tmp_path / "g.json.tmp").exists()

    def test_readers_never_see_a_partial_document(self, tmp_path: Path) -> None:
        p = tmp_path / "g.json"
        big_a = _doc(**{"a": _record("PASSED", reason="a" * 20000)})
        big_b = _doc(**{"b": _record("FAILED", reason="b" * 20000)})
        gs.write_json_atomic(p, big_a)
        stop = threading.Event()
        errors: list[BaseException] = []
        seen: list[dict[str, Any]] = []

        def writer() -> None:
            i = 0
            while not stop.is_set():
                gs.write_json_atomic(p, big_a if i % 2 == 0 else big_b)
                i += 1

        def reader() -> None:
            try:
                for _ in range(150):
                    seen.append(gs.read_gate_status(p))
            except BaseException as e:  # noqa: BLE001
                errors.append(e)

        w = threading.Thread(target=writer)
        readers = [threading.Thread(target=reader) for _ in range(3)]
        w.start()
        for t in readers:
            t.start()
        for t in readers:
            t.join(timeout=60)
        stop.set()
        w.join(timeout=60)

        assert not errors, errors
        assert seen and all(d in (big_a, big_b) for d in seen)
