"""The recorded hammer session: made from saved model answers, the same every time, and it audits clean."""

from __future__ import annotations

import json

import pytest

from notebook import eventlog, record
from notebook.llm.fallback import Proposer

SESSION = "hammer-nepal"


@pytest.fixture()
def proposer(monkeypatch):
    monkeypatch.setenv("NOTEBOOK_LLM_REPLAY", "1")  # saved answers only: a missing answer fails, nothing goes to the network
    monkeypatch.setenv("NOTEBOOK_LLM_CACHE_DIR", str(record.RECORDED_DIR / "llm-cache" / SESSION))
    made = Proposer.from_env(force=True)
    assert made is not None
    return made


def test_recording_twice_gives_the_same_event_log_head(tmp_path, proposer):
    first = record.record_session(SESSION, proposer, tmp_path / "a")
    second = record.record_session(SESSION, proposer, tmp_path / "b")
    assert first.head_hash == second.head_hash
    assert eventlog.verify_database(first.db_path).ok


def test_the_committed_recording_matches_a_fresh_one(tmp_path, proposer):
    fresh = record.record_session(SESSION, proposer, tmp_path)
    committed = eventlog.verify_database(record.RECORDED_DIR / f"{SESSION}.sqlite3")
    assert committed.ok and committed.head_hash == fresh.head_hash


def test_the_replies_hold_what_the_phone_showed(tmp_path, proposer):
    result = record.record_session(SESSION, proposer, tmp_path)
    steps = json.loads(result.replies_path.read_text(encoding="utf-8"))["steps"]
    replies = [s["reply"] for s in steps]
    assert [r["kind"] for r in replies[:3]] == ["run", "answer", "run"]
    assert any(r.get("has_conflict") for r in replies), "the sanding runs hold engine conflicts"
    answers = [a for r in replies for a in r.get("answers", [])]
    assert any(a.get("heard") for a in answers), "a mishearing was noticed and said"
    assert all(len(a["spoken"].split()) <= 32 for a in answers)
    assert all(a["spoken"].rstrip().endswith((".", "!", "?")) for a in answers)
