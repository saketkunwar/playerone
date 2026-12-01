"""Demo 3: the recorded mallet session as the CAPME audit page reads it."""

from __future__ import annotations

import asyncio
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from notebook import eventlog, export_capme, export_site, record
from notebook.export_site import ExportError, load_recording

MALLET = "joinery-mallet"


@pytest.fixture(scope="module")
def fixture() -> dict[str, Any]:
    data = asyncio.run(load_recording(MALLET, record.RECORDED_DIR))
    return export_capme.build_fixture(data)


def db_rows(sql: str, *args: object) -> list[tuple[Any, ...]]:
    db = sqlite3.connect(record.RECORDED_DIR / f"{MALLET}.sqlite3")
    try:
        return db.execute(sql, args).fetchall()
    finally:
        db.close()


def test_the_committed_fixture_is_what_the_recording_gives_today(fixture: dict[str, Any]) -> None:
    """If this fails, run: app.py export-site --build  (and commit the fixture)."""
    assert export_capme.FIXTURE_PATH.read_text(encoding="utf-8") == export_capme.fixture_text(fixture)


def test_making_the_fixture_twice_gives_the_same_text() -> None:
    one = export_capme.fixture_text(export_capme.build_fixture(asyncio.run(load_recording(MALLET, record.RECORDED_DIR))))
    two = export_capme.fixture_text(export_capme.build_fixture(asyncio.run(load_recording(MALLET, record.RECORDED_DIR))))
    assert one == two


def test_it_names_the_recording_it_came_from(fixture: dict[str, Any]) -> None:
    report = eventlog.verify_database(record.RECORDED_DIR / f"{MALLET}.sqlite3")
    assert fixture["event_log_head"] == report.head_hash and fixture["events"] == report.events
    assert fixture["format"] == export_capme.FIXTURE_FORMAT and "Illustrative placeholder numbers" in fixture["label"]


def test_each_turn_is_the_event_that_logged_its_run(fixture: dict[str, Any]) -> None:
    hashes = {int(json.loads(p)["run"]): h for p, h in db_rows("SELECT payload, hash FROM events WHERE kind = ?", eventlog.RUN_STORED)}
    assert len(hashes) == 24
    for n, digest in hashes.items():
        assert fixture["turns"][str(n)]["record_sha256"] == digest
    assert [t["turn_index"] for t in fixture["audit"]["turns"]] == list(range(1, 26))


def test_the_claims_and_spans_are_the_stored_csps_own(fixture: dict[str, Any]) -> None:
    runs = {r.run_number: r for r in asyncio.run(load_recording(MALLET, record.RECORDED_DIR)).runs}
    for number, run in runs.items():
        record_ = fixture["csps"][str(run.csp.message_id)]
        assert [c["statement"] for c in record_["claims"]] == [c.statement for c in run.csp.audit_claims]
        assert [c["derivation"] for c in record_["audit_claims"]] == [c.derivation.name for c in run.csp.audit_claims]
        assert [s["span_id"] for s in record_["spans"]] == [s.span_id for s in run.csp.provenance_ledger]
        assert fixture["sources"][f"voice:narration:{number}"] == run.narration_text
        for span in record_["spans"]:
            narration = fixture["sources"][span["source_id"]].encode("utf-8")
            assert narration[span["start"]:span["end"]].decode("utf-8") == span["text"], (number, span["span_id"])


def test_the_ledger_status_follows_the_run(fixture: dict[str, Any]) -> None:
    by_id = {e["entry_id"]: e for e in fixture["audit"]["ledger"]}
    assert by_id["run:19"]["status"] == "CONFLICT" and by_id["run:1"]["status"] == "VERIFIED"
    assert "handle was oak after run 18" in by_id["run:19"]["bluf_headline"]


def test_things_the_model_proposed_are_listed_as_stored_without_asking(fixture: dict[str, Any]) -> None:
    accepted = 0
    for (payload,) in db_rows("SELECT payload FROM events WHERE kind = ?", eventlog.RUN_STORED):
        accepted += len((json.loads(payload).get("llm") or {}).get("accepted", []))
    listed = sum(len(t["ungated"]) for t in fixture["turns"].values())
    assert listed == accepted == 9
    for turn in fixture["turns"].values():
        for item in turn["ungated"]:
            assert item["detail"].count('"') == 2 and item["ledger_entry_id"].startswith("run:")


def test_the_approved_change_carries_the_hashes_the_event_log_holds(fixture: dict[str, Any]) -> None:
    ((drafted,),) = db_rows("SELECT payload FROM events WHERE kind = ?", eventlog.PROFILE_DRAFTED)
    ((decided, decided_hash, decided_at),) = db_rows("SELECT payload, hash, at FROM events WHERE kind = ?", eventlog.PROFILE_DRAFT_DECIDED)
    draft, decision = json.loads(drafted), json.loads(decided)
    turn = fixture["turns"]["25"]
    assert turn["record_sha256"] == decided_hash
    action = turn["actions"][0]
    assert action["outcome"] == "approved" == decision["decision"]
    diff_entry, file_entry = turn["work_diff"]["entries"]
    assert diff_entry["entry_sha256"] == draft["diff_sha256"] == decision["diff_sha256"]
    assert file_entry["entry_sha256"] == decision["content_hash"]
    request = turn["permission_requests"][0]
    assert request["state"] == "approved" and request["answered_at"] >= request["received_at"] > 0
    assert fixture["checks"]["draft-profile-valid"]["result"] == "passed"
    assert decided_at  # the decision has its own time in the log


def test_every_run_has_an_engine_check_that_passed(fixture: dict[str, Any]) -> None:
    for n in range(1, 25):
        check = fixture["checks"][f"validate-run-{n}"]
        assert (check["result"], check["exit_code"]) == ("passed", 0)


def test_the_links_the_page_offers_lead_to_real_items(fixture: dict[str, Any]) -> None:
    assert len(fixture["jump"]) >= 5
    for jump in fixture["jump"]:
        target = jump["target"]
        if target["kind"] == "check":
            assert target["checkRunId"] in fixture["checks"]
        else:
            assert str(target["turn"]) in fixture["turns"]
            if target["kind"] == "diff":
                assert target["path"] in [e["path"] for e in fixture["turns"][str(target["turn"])]["work_diff"]["entries"]]


def test_a_draft_that_was_not_approved_is_not_shown_as_an_action() -> None:
    data = asyncio.run(load_recording(MALLET, record.RECORDED_DIR))
    data.drafts = [d.__class__(**{**d.__dict__, "status": "rejected"}) for d in data.drafts]
    fixture = export_capme.build_fixture(data)
    assert "25" not in fixture["turns"] and all(e["entry_id"].startswith("run:") for e in fixture["audit"]["ledger"])


def test_nothing_in_the_fixture_points_at_this_machine(fixture: dict[str, Any]) -> None:
    text = export_capme.fixture_text(fixture)
    assert "/home/" not in text and "sqlite" not in text.lower() and "MODEL_API_KEY" not in text


# ---- putting Demo 3 into the site -----------------------------------------------------------------------------------------


needs_build = pytest.mark.skipif(not (export_site.CAPME_BUILD / "index.html").is_file(), reason="Demo 3 is not built (app.py export-site --build)")


@needs_build
def test_the_built_demo_is_copied_into_the_site_and_linked_from_the_landing_page(tmp_path: Path) -> None:
    result = export_site.export_site(tmp_path / "d")
    assert result.capme and (tmp_path / "d/capme/index.html").is_file() and (tmp_path / "d/capme/data/fixture.json").is_file()
    assert 'href="capme/index.html"' in (tmp_path / "d/index.html").read_text(encoding="utf-8")
    assert not list((tmp_path / "d/capme").rglob("*.map")), "no source maps are published"


@needs_build
def test_a_demo_built_from_an_older_recording_stops_the_export(tmp_path: Path) -> None:
    stale = tmp_path / "build"
    shutil.copytree(export_site.CAPME_BUILD, stale)
    (stale / "data/fixture.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ExportError, match="older recording"):
        export_site.export_site(tmp_path / "d", capme_build=stale)


def test_without_a_build_the_site_has_no_demo_3_and_says_nothing_about_it(tmp_path: Path) -> None:
    result = export_site.export_site(tmp_path / "d", capme_build=tmp_path / "none")
    assert not result.capme and "capme" not in (tmp_path / "d/index.html").read_text(encoding="utf-8").lower().replace("capme audit", "")


def test_the_headers_for_demo_3_let_it_read_its_recording_and_nothing_else() -> None:
    rules = {r["source"]: {h["key"]: h["value"] for h in r["headers"]} for r in export_site.vercel_config()["headers"]}
    capme = rules["/capme/(.*)"]["Content-Security-Policy"]
    assert "connect-src 'self'" in capme and "script-src 'self'" in capme and "default-src 'none'" in capme
    assert "unsafe-eval" not in capme and "unsafe-inline" not in capme and "http" not in capme
    other = next(v for k, v in rules.items() if k.startswith("/((?!capme/")).get("Content-Security-Policy", "")
    assert "connect-src" not in other
