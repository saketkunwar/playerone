"""Tests for capme_verification.log.writer (Req 23.9, 24.41, 25.1-25.5, 25.12).

Every test writes to tmp_path. The repo's verification log is never touched.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import textwrap
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from capme.security.redact import configure_secrets
from capme_verification.config import load_settings
from capme_verification.log import writer
from capme_verification.log.schema import VanillaBaselineEvent, parse_event
from capme_verification.log.writer import ToolError, VerificationLogWriter, append, redact_tree
from helpers import FAKE_SECRET_A, FAKE_SECRET_B, make_caught_bug, make_event, make_vanilla_event

PROJECT = "proj-under-test"
TESTS_DIR = str(Path(__file__).resolve().parent)


def _lines(path: Path) -> list[bytes]:
    return path.read_bytes().splitlines(keepends=True)


# --------------------------------------------------------------------------- redact_tree


class TestRedactTree:
    def test_string(self) -> None:
        configure_secrets([FAKE_SECRET_A])
        assert redact_tree(f"a{FAKE_SECRET_A}") == "a[REDACTED]"

    def test_nested_dict_and_list(self) -> None:
        configure_secrets([FAKE_SECRET_A])
        tree = {"a": [FAKE_SECRET_A, {"b": f"x {FAKE_SECRET_A}"}], "c": ("t", FAKE_SECRET_A)}
        out = redact_tree(tree)
        assert FAKE_SECRET_A not in json.dumps(out)
        assert out["a"][0] == "[REDACTED]"
        assert out["c"] == ["t", "[REDACTED]"]  # tuples become lists

    def test_keys_are_redacted(self) -> None:
        configure_secrets([FAKE_SECRET_A])
        assert redact_tree({FAKE_SECRET_A: 1}) == {"[REDACTED]": 1}

    def test_non_strings_are_untouched(self) -> None:
        tree = {"i": 1, "f": 1.5, "b": True, "n": None}
        assert redact_tree(tree) == tree

    def test_does_not_mutate_input(self) -> None:
        configure_secrets([FAKE_SECRET_A])
        tree = {"a": [FAKE_SECRET_A]}
        redact_tree(tree)
        assert tree == {"a": [FAKE_SECRET_A]}


# --------------------------------------------------------------------------- append basics


class TestAppend:
    def test_returns_event_id_and_writes_one_line(self, log_path: Path) -> None:
        raw = make_event()
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, uuid.UUID)
        assert str(result) == raw["event_id"]
        data = log_path.read_bytes()
        assert data.endswith(b"\n") and data.count(b"\n") == 1

    def test_line_is_valid_event_json(self, log_path: Path) -> None:
        append(make_event(notes="hello"), log_path, PROJECT)
        obj = json.loads(log_path.read_text(encoding="utf-8"))
        assert obj["notes"] == "hello"
        parse_event(obj)

    def test_creates_missing_parent_directories(self, tmp_path: Path) -> None:
        p = tmp_path / "a" / "b" / "c" / "log.jsonl"
        assert isinstance(append(make_event(), p, PROJECT), uuid.UUID)
        assert p.exists()

    def test_second_append_adds_second_line(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        append(make_event(), log_path, PROJECT)
        assert len(_lines(log_path)) == 2

    def test_each_line_ends_with_a_single_newline(self, log_path: Path) -> None:
        for _ in range(3):
            append(make_event(), log_path, PROJECT)
        for line in _lines(log_path):
            assert line.endswith(b"\n") and not line.endswith(b"\n\n")
            assert line.count(b"\n") == 1

    def test_does_not_mutate_the_input_dict(self, log_path: Path) -> None:
        raw = make_event(project_id="caller-supplied")
        before = json.dumps(raw, sort_keys=True)
        append(raw, log_path, PROJECT)
        assert json.dumps(raw, sort_keys=True) == before

    def test_unicode_is_written_as_utf8(self, log_path: Path) -> None:
        append(make_event(notes="héllo ✓ 日本語"), log_path, PROJECT)
        assert "héllo ✓ 日本語" in log_path.read_text(encoding="utf-8")

    def test_vanilla_baseline_event_accepted(self, log_path: Path) -> None:
        result = append(make_vanilla_event(), log_path, PROJECT)
        assert isinstance(result, uuid.UUID)
        ev = parse_event(json.loads(log_path.read_text(encoding="utf-8")))
        assert isinstance(ev, VanillaBaselineEvent)

    def test_caught_bug_with_counterexample_accepted(self, log_path: Path) -> None:
        assert isinstance(append(make_caught_bug(), log_path, PROJECT), uuid.UUID)

    def test_written_line_round_trips(self, log_path: Path) -> None:
        raw = make_event(mutation_kill_rate=0.875, token_cost_usd=0.02, notes="x")
        append(raw, log_path, PROJECT)
        stored = parse_event(json.loads(log_path.read_text(encoding="utf-8")))
        expected = parse_event({**raw, "project_id": PROJECT})
        assert stored == expected


class TestProjectId:
    def test_writer_overrides_caller_project_id(self, log_path: Path) -> None:
        append(make_event(project_id="someone-else"), log_path, PROJECT)
        assert json.loads(log_path.read_text(encoding="utf-8"))["project_id"] == PROJECT

    def test_missing_caller_project_id_is_filled_in(self, log_path: Path) -> None:
        raw = make_event()
        del raw["project_id"]
        assert isinstance(append(raw, log_path, PROJECT), uuid.UUID)
        assert json.loads(log_path.read_text(encoding="utf-8"))["project_id"] == PROJECT

    def test_empty_writer_project_id_is_rejected(self, log_path: Path) -> None:
        result = append(make_event(), log_path, "")
        assert isinstance(result, ToolError) and result.code == "SCHEMA"
        assert not log_path.exists()


# --------------------------------------------------------------------------- redaction on write


class TestRedactionOnAppend:
    def test_secret_in_notes_is_not_written(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A])
        append(make_event(notes=f"leaked {FAKE_SECRET_A}"), log_path, PROJECT)
        raw = log_path.read_text(encoding="utf-8")
        assert FAKE_SECRET_A not in raw
        assert "leaked [REDACTED]" in raw

    def test_secret_in_nested_mutant_patch_is_not_written(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A])
        m = {"file": "a.py", "line": 1, "operator": "AOR", "status": "SURVIVED", "patch": f"+k='{FAKE_SECRET_A}'"}
        append(make_event(surviving_mutants=[m]), log_path, PROJECT)
        assert FAKE_SECRET_A not in log_path.read_text(encoding="utf-8")

    def test_secret_in_list_field_is_not_written(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A])
        append(make_event(requirement_ids=[FAKE_SECRET_A, "1.1"]), log_path, PROJECT)
        assert FAKE_SECRET_A not in log_path.read_text(encoding="utf-8")

    def test_multiple_secrets(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A, FAKE_SECRET_B])
        append(make_event(notes=f"{FAKE_SECRET_A}/{FAKE_SECRET_B}", counterexample=FAKE_SECRET_B), log_path, PROJECT)
        raw = log_path.read_text(encoding="utf-8")
        assert FAKE_SECRET_A not in raw and FAKE_SECRET_B not in raw

    def test_pattern_match_is_redacted(self, log_path: Path) -> None:
        append(make_event(notes="header Authorization: Bearer abcdef123456"), log_path, PROJECT)
        assert "abcdef123456" not in log_path.read_text(encoding="utf-8")

    def test_event_remains_valid_after_redaction(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A])
        append(make_event(notes=FAKE_SECRET_A), log_path, PROJECT)
        ev = parse_event(json.loads(log_path.read_text(encoding="utf-8")))
        assert ev.notes == "[REDACTED]"

    def test_schema_error_message_does_not_leak_secret(self, log_path: Path) -> None:
        configure_secrets([FAKE_SECRET_A])
        result = append(make_event(tier=FAKE_SECRET_A), log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "SCHEMA"
        assert FAKE_SECRET_A not in result.message


# --------------------------------------------------------------------------- rejection (Req 25.4, 25.5)


class TestSchemaRejection:
    def test_invalid_event_returns_schema_error(self, log_path: Path) -> None:
        result = append(make_event(tier=9), log_path, PROJECT)
        assert isinstance(result, ToolError)
        assert result.code == "SCHEMA"
        assert "tier" in result.message

    def test_invalid_event_writes_nothing_to_new_log(self, log_path: Path) -> None:
        append(make_event(stage=99), log_path, PROJECT)
        assert not log_path.exists()

    def test_invalid_event_leaves_existing_log_byte_identical(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        before = log_path.read_bytes()
        idx_before = (log_path.parent / (log_path.name + ".ids")).read_bytes()
        append(make_event(outcome="NOPE"), log_path, PROJECT)
        assert log_path.read_bytes() == before
        assert (log_path.parent / (log_path.name + ".ids")).read_bytes() == idx_before

    def test_missing_key_rejected(self, log_path: Path) -> None:
        raw = make_event()
        del raw["notes"]
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "SCHEMA"

    def test_caught_bug_without_counterexample_rejected(self, log_path: Path) -> None:
        result = append(make_event(outcome="CAUGHT_BUG"), log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "SCHEMA"
        assert not log_path.exists()

    def test_comparison_fields_on_non_vanilla_rejected(self, log_path: Path) -> None:
        result = append(make_event(vanilla_test_count=None), log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "SCHEMA"


class TestDuplicateEventId:
    def test_duplicate_rejected_and_log_unchanged(self, log_path: Path) -> None:
        raw = make_event()
        append(raw, log_path, PROJECT)
        before = log_path.read_bytes()
        result = append(dict(raw, notes="different body, same id"), log_path, PROJECT)
        assert isinstance(result, ToolError)
        assert result.code == "DUPLICATE_EVENT_ID"
        assert result.message == raw["event_id"]
        assert log_path.read_bytes() == before

    def test_distinct_ids_both_accepted(self, log_path: Path) -> None:
        a, b = make_event(), make_event()
        assert isinstance(append(a, log_path, PROJECT), uuid.UUID)
        assert isinstance(append(b, log_path, PROJECT), uuid.UUID)

    def test_duplicate_detected_when_index_missing(self, log_path: Path) -> None:
        raw = make_event()
        append(raw, log_path, PROJECT)
        (log_path.parent / (log_path.name + ".ids")).unlink()
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"

    def test_duplicate_detected_when_index_corrupt(self, log_path: Path) -> None:
        raw = make_event()
        append(raw, log_path, PROJECT)
        (log_path.parent / (log_path.name + ".ids")).write_text("garbage\n", encoding="utf-8")
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"

    def test_duplicate_detected_when_index_is_empty_file(self, log_path: Path) -> None:
        raw = make_event()
        append(raw, log_path, PROJECT)
        (log_path.parent / (log_path.name + ".ids")).write_bytes(b"")
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"

    def test_stale_index_after_foreign_append(self, log_path: Path) -> None:
        """Another process appended a line without updating our index."""
        append(make_event(), log_path, PROJECT)
        foreign = parse_event({**make_event(), "project_id": PROJECT})
        from capme_verification.log.schema import to_line

        with log_path.open("ab") as f:
            f.write(to_line(foreign).encode("utf-8"))
        result = append(make_event(event_id=str(foreign.event_id)), log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"

    def test_log_lines_not_indexed_still_found_after_index_size_mismatch(self, log_path: Path) -> None:
        raw = make_event()
        append(raw, log_path, PROJECT)
        idx = log_path.parent / (log_path.name + ".ids")
        lines = idx.read_text(encoding="utf-8").splitlines()
        lines[0] = "1"  # wrong size
        lines = lines[:1]  # and ID removed
        idx.write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"

    def test_unparsable_pre_existing_lines_do_not_break_id_scan(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        raw = make_event()
        from capme_verification.log.schema import to_line

        ev = parse_event({**raw, "project_id": PROJECT})
        log_path.write_bytes(b"not json at all\n[1,2,3]\n" + to_line(ev).encode("utf-8"))
        result = append(raw, log_path, PROJECT)
        assert isinstance(result, ToolError) and result.code == "DUPLICATE_EVENT_ID"


class TestIndexFile:
    def test_index_records_size_and_ids(self, log_path: Path) -> None:
        a, b = make_event(), make_event()
        append(a, log_path, PROJECT)
        append(b, log_path, PROJECT)
        idx = (log_path.parent / (log_path.name + ".ids")).read_text(encoding="utf-8").splitlines()
        assert int(idx[0]) == log_path.stat().st_size
        assert set(idx[1:]) == {a["event_id"], b["event_id"]}

    def test_no_temp_index_left_behind(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        assert not (log_path.parent / (log_path.name + ".ids.tmp")).exists()


# --------------------------------------------------------------------------- incomplete tail


class TestIncompleteTail:
    def test_refuses_when_last_byte_not_newline(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b'{"half":')
        result = append(make_event(), log_path, PROJECT)
        assert isinstance(result, ToolError)
        assert result.code == "LOG_TAIL_INCOMPLETE"

    def test_log_is_not_repaired_or_modified(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b'{"half":')
        append(make_event(), log_path, PROJECT)
        assert log_path.read_bytes() == b'{"half":'

    def test_stays_refused_on_repeat(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b"line1\nline2-no-newline")
        for _ in range(2):
            r = append(make_event(), log_path, PROJECT)
            assert isinstance(r, ToolError) and r.code == "LOG_TAIL_INCOMPLETE"

    def test_appends_work_again_after_manual_repair(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b'{"half":')
        assert isinstance(append(make_event(), log_path, PROJECT), ToolError)
        log_path.write_bytes(b'{"half":}\n')
        assert isinstance(append(make_event(), log_path, PROJECT), uuid.UUID)

    def test_empty_existing_file_is_fine(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b"")
        assert isinstance(append(make_event(), log_path, PROJECT), uuid.UUID)

    def test_schema_check_comes_before_tail_check(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        log_path.write_bytes(b"x")
        r = append(make_event(tier=7), log_path, PROJECT)
        assert isinstance(r, ToolError) and r.code == "SCHEMA"


# --------------------------------------------------------------------------- IO errors


class TestIoErrors:
    def test_parent_is_a_file(self, tmp_path: Path) -> None:
        blocker = tmp_path / "blocker"
        blocker.write_text("x", encoding="utf-8")
        r = append(make_event(), blocker / "log.jsonl", PROJECT)
        assert isinstance(r, ToolError) and r.code == "IO"

    def test_log_path_is_a_directory(self, tmp_path: Path) -> None:
        d = tmp_path / "adir"
        d.mkdir()
        r = append(make_event(), d, PROJECT)
        assert isinstance(r, ToolError) and r.code == "IO"

    @pytest.mark.skipif(os.geteuid() == 0, reason="root ignores file permissions")
    def test_read_only_log(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        log_path.chmod(0o444)
        try:
            before = log_path.read_bytes()
            r = append(make_event(), log_path, PROJECT)
            assert isinstance(r, ToolError) and r.code == "IO"
            assert log_path.read_bytes() == before
        finally:
            log_path.chmod(0o644)


# --------------------------------------------------------------------------- append-only (Req 25.2, 25.12)


class TestIntegrationAppendOnly:
    def test_log_before_each_append_is_a_byte_prefix_of_after(self, log_path: Path) -> None:
        previous = b""
        for i in range(25):
            raw = make_event(notes=f"event {i} é")
            assert isinstance(append(raw, log_path, PROJECT), uuid.UUID)
            current = log_path.read_bytes()
            assert current.startswith(previous)
            assert len(current) > len(previous)
            previous = current

    def test_prefix_property_holds_across_rejections(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        snap = log_path.read_bytes()
        append(make_event(tier=9), log_path, PROJECT)
        dup = make_event()
        append(dup, log_path, PROJECT)
        after_good = log_path.read_bytes()
        append(dup, log_path, PROJECT)
        assert after_good.startswith(snap)
        assert log_path.read_bytes() == after_good

    def test_pre_existing_content_preserved_byte_for_byte(self, log_path: Path) -> None:
        log_path.parent.mkdir(parents=True)
        legacy = b'{"legacy":true}\n\xff\xfe odd bytes\n   \n'
        log_path.write_bytes(legacy)
        assert isinstance(append(make_event(), log_path, PROJECT), uuid.UUID)
        assert log_path.read_bytes().startswith(legacy)

    def test_does_not_rewrite_file_inode(self, log_path: Path) -> None:
        append(make_event(), log_path, PROJECT)
        ino = log_path.stat().st_ino
        append(make_event(), log_path, PROJECT)
        assert log_path.stat().st_ino == ino

    def test_every_line_parses_as_one_json_object(self, log_path: Path) -> None:
        for i in range(10):
            append(make_event(notes=f"line {i}\nwith newline"), log_path, PROJECT)
        for line in _lines(log_path):
            assert isinstance(json.loads(line), dict)


# --------------------------------------------------------------------------- concurrency (Req 25.3)


class TestIntegrationConcurrency:
    def test_threads_produce_whole_lines_and_no_loss(self, log_path: Path) -> None:
        n_threads, per_thread = 8, 12
        ids: list[str] = []

        def work(t: int) -> list[str]:
            made = []
            for i in range(per_thread):
                raw = make_event(notes=f"t{t}-{i}-" + "x" * 500)
                res = append(raw, log_path, PROJECT)
                assert isinstance(res, uuid.UUID), res
                made.append(raw["event_id"])
            return made

        with ThreadPoolExecutor(max_workers=n_threads) as pool:
            for made in pool.map(work, range(n_threads)):
                ids.extend(made)

        lines = _lines(log_path)
        assert len(lines) == n_threads * per_thread
        parsed = [json.loads(line) for line in lines]
        assert all(isinstance(p, dict) for p in parsed)
        assert sorted(p["event_id"] for p in parsed) == sorted(ids)

    def test_threads_appending_same_id_only_one_wins(self, log_path: Path) -> None:
        raw = make_event()

        def work(_: int) -> Any:
            return append(dict(raw), log_path, PROJECT)

        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(work, range(16)))
        ok = [r for r in results if isinstance(r, uuid.UUID)]
        dup = [r for r in results if isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"]
        assert len(ok) == 1
        assert len(dup) == 15
        assert len(_lines(log_path)) == 1

    def test_separate_processes_produce_whole_lines(self, log_path: Path) -> None:
        script = textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {TESTS_DIR!r})
            from pathlib import Path
            from helpers import make_event
            from capme_verification.log.writer import append
            p = Path(sys.argv[1]); tag = sys.argv[2]
            for i in range(15):
                r = append(make_event(notes=tag + "-" + str(i) + "-" + "y" * 800), p, "proj-mp")
                assert not hasattr(r, "code"), r
            """
        )
        procs = [
            subprocess.Popen([sys.executable, "-c", script, str(log_path), f"p{k}"], env=os.environ.copy())
            for k in range(4)
        ]
        for p in procs:
            assert p.wait(timeout=120) == 0

        lines = _lines(log_path)
        assert len(lines) == 60
        parsed = [json.loads(line) for line in lines]
        assert len({p["event_id"] for p in parsed}) == 60
        # index stays consistent with the log: a repeat of an existing ID is still refused
        r = append(make_event(event_id=parsed[0]["event_id"]), log_path, PROJECT)
        assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"


# --------------------------------------------------------------------------- VerificationLogWriter


def _env(log: Path | None, project: str = "proj-from-settings") -> dict[str, str]:
    env = {
        "VERIFICATION_PROJECT_ID": project,
        "VERIFICATION_BUILDER_MODEL": "builder-model-x",
        "VERIFICATION_VERIFIER_MODEL": "verifier-model-y",
        "VERIFICATION_ARBITER_MODEL": "arbiter-model-z",
    }
    if log is not None:
        env["VERIFICATION_LOG_PATH"] = str(log)
    return env


class TestVerificationLogWriter:
    def test_from_settings(self, log_path: Path) -> None:
        w = VerificationLogWriter(load_settings(_env(log_path)))
        assert w.log_path == log_path
        assert w.project_id == "proj-from-settings"

    def test_append_through_settings_writer(self, log_path: Path) -> None:
        w = VerificationLogWriter(load_settings(_env(log_path)))
        r = w.append(make_event(project_id="ignored"))
        assert isinstance(r, uuid.UUID)
        assert json.loads(log_path.read_text(encoding="utf-8"))["project_id"] == "proj-from-settings"

    def test_from_path_reads_project_from_environment(self, log_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFICATION_PROJECT_ID", "proj-env")
        w = VerificationLogWriter(log_path)
        assert w.log_path == log_path and w.project_id == "proj-env"
        assert isinstance(w.append(make_event()), uuid.UUID)
        assert json.loads(log_path.read_text(encoding="utf-8"))["project_id"] == "proj-env"

    def test_from_path_without_env_var_raises_key_error_naming_it(self, log_path: Path) -> None:
        with pytest.raises(KeyError) as exc:
            VerificationLogWriter(log_path)
        assert "VERIFICATION_PROJECT_ID" in str(exc.value)

    def test_empty_env_project_id_rejected_at_append(self, log_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("VERIFICATION_PROJECT_ID", "")
        w = VerificationLogWriter(log_path)
        r = w.append(make_event())
        assert isinstance(r, ToolError) and r.code == "SCHEMA"
        assert not log_path.exists()

    def test_duplicate_through_writer(self, log_path: Path) -> None:
        w = VerificationLogWriter(load_settings(_env(log_path)))
        raw = make_event()
        w.append(raw)
        r = w.append(raw)
        assert isinstance(r, ToolError) and r.code == "DUPLICATE_EVENT_ID"

    def test_two_writers_share_one_log(self, log_path: Path) -> None:
        w1 = VerificationLogWriter(load_settings(_env(log_path)))
        w2 = VerificationLogWriter(load_settings(_env(log_path)))
        w1.append(make_event())
        w2.append(make_event())
        w1.append(make_event())
        assert len(_lines(log_path)) == 3

    def test_settings_default_log_path_is_the_documented_one(self) -> None:
        # Only inspects the configured path; nothing is written.
        s = load_settings(_env(None))
        assert s.VERIFICATION_LOG_PATH == Path("verification/log/verification_log.jsonl")


def test_module_exposes_append_and_tool_error() -> None:
    assert writer.append is append
    err = ToolError("IO", "m")
    assert (err.code, err.message) == ("IO", "m")
