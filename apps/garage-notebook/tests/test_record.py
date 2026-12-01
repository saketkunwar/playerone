"""Recording a demo: deterministic, verified, and equal to the hand-written answer key."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from notebook import clock, demo, eventlog, record, service
from notebook.eval import run as evaluation
from notebook.eval.metrics import Item
from notebook.llm.client import Settings
from notebook.llm.fallback import Proposer
from notebook.profiles import registry
from notebook.storage import RunStore


def replay_proposer() -> Proposer:
    """The model, answering only from the saved answers in the repository. No network."""
    return Proposer(Settings(enabled=True, replay=True))


def rows(path: Path, table: str) -> list[tuple[object, ...]]:
    db = sqlite3.connect(path)
    try:
        return db.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
    finally:
        db.close()


@pytest.fixture(scope="module")
def first(tmp_path_factory: pytest.TempPathFactory) -> dict[str, record.RecordResult]:
    out = tmp_path_factory.mktemp("first")
    return {d: asyncio.run(record.record_demo(d, replay_proposer(), out)) for d in ("joinery-mallet", "joinery-gada")}


def test_recording_twice_gives_the_same_database_and_head_hash(first: dict[str, record.RecordResult], tmp_path: Path) -> None:
    for demo_id, one in first.items():
        two = asyncio.run(record.record_demo(demo_id, replay_proposer(), tmp_path))
        assert one.head_hash == two.head_hash and one.events == two.events
        for table in ("runs", "events"):
            assert rows(one.db_path, table) == rows(two.db_path, table), (demo_id, table)


def test_the_committed_recordings_are_what_recording_makes_today(first: dict[str, record.RecordResult]) -> None:
    """If this fails, the code or the profile changed: record again (and look at what changed)."""
    for demo_id, one in first.items():
        committed = record.RECORDED_DIR / f"{demo_id}.sqlite3"
        assert committed.is_file(), "record the demo and commit it"
        assert eventlog.verify_database(committed).head_hash == one.head_hash


def test_every_recording_verifies_and_is_one_file(first: dict[str, record.RecordResult]) -> None:
    for one in first.values():
        report = eventlog.verify_database(one.db_path)
        assert report.ok and report.runs_checked == one.runs and report.head_hash == one.head_hash
        assert not Path(f"{one.db_path}-wal").exists() and not Path(f"{one.db_path}-shm").exists()
        assert sqlite3.connect(one.db_path).execute("PRAGMA journal_mode").fetchone()[0] == "delete"


@pytest.mark.parametrize("demo_id,runs", [("joinery-mallet", 24), ("joinery-gada", 20)])
def test_the_recording_matches_the_hand_written_answer_key(first: dict[str, record.RecordResult], demo_id: str, runs: int) -> None:
    key = evaluation.load_demo(demo_id)

    async def stored() -> list[object]:
        store = await RunStore.open_runs(first[demo_id].db_path)
        try:
            return list(await store.list_runs("default", "joinery"))
        finally:
            await store.close()

    found = asyncio.run(stored())
    assert len(found) == runs == len(key["runs"])
    for stored_run, entry in zip(found, key["runs"], strict=True):
        csp = stored_run.csp  # type: ignore[attr-defined]
        assert stored_run.narration_text == entry["text"]  # type: ignore[attr-defined]
        cue = csp.epistemic_summary.earcon_cue
        assert cue is not None and cue.name == entry["expect"]["earcon"], entry["run"]
        assert entry["expect"]["headline_contains"] in csp.spoken_projection.bluf_headline, entry["run"]
        assert service.needs_clarification(csp) == entry["expect"]["asks_question"]
        produced = evaluation.items_from_csp(csp, registry.get("joinery"))
        for item in entry["items"]:
            assert Item.from_expected(item) in produced, (entry["run"], item)


def test_the_model_work_is_in_the_events_and_the_draft_is_only_in_the_mallet(first: dict[str, record.RecordResult]) -> None:
    def kinds(path: Path) -> dict[str, int]:
        counts: dict[str, int] = {}
        for (kind,) in sqlite3.connect(path).execute("SELECT kind FROM events"):
            counts[kind] = counts.get(kind, 0) + 1
        return counts

    mallet, gada = first["joinery-mallet"], first["joinery-gada"]
    assert kinds(mallet.db_path) == {eventlog.RUN_STORED: 24, eventlog.PROFILE_DRAFTED: 1, eventlog.PROFILE_SAVED: 1, eventlog.PROFILE_DRAFT_DECIDED: 1}
    assert kinds(gada.db_path) == {eventlog.RUN_STORED: 20}
    assert (mallet.accepted, gada.accepted, mallet.refused, gada.refused) == (9, 6, 0, 0)
    with_model = 0
    for (payload,) in sqlite3.connect(mallet.db_path).execute("SELECT payload FROM events WHERE kind = ?", (eventlog.RUN_STORED,)):
        llm = json.loads(payload).get("llm")
        with_model += 1 if llm and llm.get("accepted") else 0
    assert with_model == 8


def test_the_draft_in_the_mallet_recording_was_approved_with_its_hash(first: dict[str, record.RecordResult]) -> None:
    db = sqlite3.connect(first["joinery-mallet"].db_path)
    drafted = json.loads(db.execute("SELECT payload FROM events WHERE kind = ?", (eventlog.PROFILE_DRAFTED,)).fetchone()[0])
    decided = json.loads(db.execute("SELECT payload FROM events WHERE kind = ?", (eventlog.PROFILE_DRAFT_DECIDED,)).fetchone()[0])
    assert decided["decision"] == "approved" and decided["diff_sha256"] == drafted["diff_sha256"] and len(decided["diff_sha256"]) == 64
    assert drafted["new_id"] == record.GRAIN_PROFILE_ID and drafted["diff"]["variables"][0]["id"] == "grain_type"


def test_recording_does_not_touch_the_owners_profiles(first: dict[str, record.RecordResult]) -> None:
    assert not any(i.id == record.GRAIN_PROFILE_ID for i in registry.list())


def test_the_clock_and_ids_are_back_to_normal_afterwards() -> None:
    # the recordings start in January 2026; the real clock is later than that
    assert clock.now() > record.STARTS['joinery-gada'] + timedelta(days=30)
    assert clock.new_uuid() != clock.new_uuid()


def test_the_audio_list_names_one_file_per_run_and_none_exists_yet(first: dict[str, record.RecordResult]) -> None:
    for demo_id, one in first.items():
        data = json.loads(one.audio_manifest.read_text(encoding="utf-8"))
        narrations = service.load_demo_narrations(demo_id)
        assert [r["file"] for r in data["runs"]] == [f"audio/{demo_id}/{n:02d}.mp3" for n in range(1, len(narrations) + 1)]
        assert [r["text"] for r in data["runs"]] == [n.strip() for n in narrations]
        assert "skips it if not" in data["note"]
        assert not list(one.audio_manifest.parent.rglob("*.mp3"))


def test_a_recording_without_the_model_is_made_from_the_rules_alone(tmp_path: Path) -> None:
    result = asyncio.run(record.record_demo("joinery-gada", None, tmp_path))
    assert result.asked == 0 and result.accepted == 0 and not result.drafted and eventlog.verify_database(result.db_path).ok


def test_an_unknown_demo_is_refused(tmp_path: Path) -> None:
    with pytest.raises(record.RecordingError):
        asyncio.run(record.record_demo("joinery-chair", None, tmp_path))


def test_the_demo_command_still_checks_a_demo_against_its_key() -> None:
    assert demo.key_path("joinery-mallet").is_file()
