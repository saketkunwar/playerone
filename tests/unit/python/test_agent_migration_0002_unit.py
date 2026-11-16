"""Task 6 (capme-agent-frontend): L3 0002_agent.sql and L4 0002_sources.sql keep every old row."""
from __future__ import annotations

import asyncio
import shutil
import sqlite3
from pathlib import Path
from uuid import uuid4

import pytest

from capme.ledger.ledger import ContinuityLedger, DeferReason, LedgerStatus
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store

MIG = Path(__file__).resolve().parents[3] / "src" / "capme" / "memory" / "migrations"
LEGACY = "00000000-0000-4000-8000-000000000000"


def _only_0001(tmp_path: Path, tier: str) -> Path:
    d = tmp_path / f"mig_{tier}"
    d.mkdir()
    shutil.copy(MIG / tier / "0001_init.sql", d / "0001_init.sql")
    return d


def _dump(db: Path, table: str, cols: str) -> list[tuple[object, ...]]:
    con = sqlite3.connect(db)
    try:
        return con.execute(f"SELECT {cols} FROM {table} ORDER BY 1").fetchall()
    finally:
        con.close()


def test_l3_migration_preserves_rows_and_allows_agent_entries(tmp_path: Path) -> None:
    async def go() -> None:
        old = tmp_path / "old.db"
        s = await L3Store.open(old, migrations=_only_0001(tmp_path, "l3"))
        await s.close()
        con = sqlite3.connect(old)
        m1, m2, p1, p2 = (str(uuid4()) for _ in range(4))
        con.execute(
            "INSERT INTO ledger_entries VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), m1, p1, "h1", "ref1", "PINNED_UNRESOLVED", "USER_PIN", "memo", 10, None),
        )
        con.execute(
            "INSERT INTO ledger_entries VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), None, None, "q", None, "RESOLVED", "CALIBRATION_QUESTION", None, 11, 12),
        )
        con.execute(
            "INSERT INTO ledger_entries VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), m2, None, "h2", "ref2", "DECLINED", None, None, 13, 14),
        )
        for pid, mid, st in ((p1, m1, "AWAITING"), (p2, m2, "EXECUTED")):
            con.execute(
                "INSERT INTO hitl_proposals VALUES (?,?,?,?,?,?,?,?,?,?)",
                (pid, mid, "{}", "MEDIUM", 0.5, "[]", st, 99, 5, None),
            )
        con.execute("INSERT INTO csp_history VALUES (?,?,?,?,?,?)", (m1, "s", 1, "t", "{}", "c"))
        con.commit()
        con.close()

        copy = tmp_path / "copy.db"
        shutil.copy(old, copy)
        led_cols = ("entry_id, message_id, proposal_id, bluf_headline, csp_ref, status, defer_reason, "
                    "voice_note_transcript, created_at, resolved_at")
        hp_cols = ("proposal_id, message_id, proposal_json, risk_tier, reversible, allowed_surfaces, "
                   "status, deadline_at, created_at, decided_at")
        before = {
            "ledger_entries": _dump(copy, "ledger_entries", led_cols),
            "hitl_proposals": _dump(copy, "hitl_proposals", hp_cols),
            "csp_history": _dump(copy, "csp_history", "*"),
        }
        assert len(before["ledger_entries"]) == 3 and len(before["hitl_proposals"]) == 2

        store = await L3Store.open(copy)
        assert await store.applied_migrations() == [1, 2, 3]
        await store.close()
        assert _dump(copy, "ledger_entries", led_cols) == before["ledger_entries"]
        assert _dump(copy, "hitl_proposals", hp_cols) == before["hitl_proposals"]
        assert _dump(copy, "csp_history", "*") == before["csp_history"]
        assert {r[0] for r in _dump(copy, "ledger_entries", "agent_session_id")} == {None}
        assert {r[0] for r in _dump(copy, "hitl_proposals", "agent_session_id")} == {None}

        led = ContinuityLedger(copy)
        e = await led.create(
            message_id=None, proposal_id=uuid4(), bluf_headline="ungated", csp_ref=None,
            defer_reason=DeferReason.UNGATED_ACTION, agent_session_id="agent-1",
        )
        assert not hasattr(e, "entry") and e.agent_session_id == "agent-1"  # type: ignore[union-attr]
        assert e.to_wire()["agent_session_id"] == "agent-1"  # type: ignore[union-attr]
        assert (await led.get(e.entry_id)) == e  # type: ignore[union-attr]
        assert (await led.transition(e.entry_id, LedgerStatus.RESOLVED)).status is LedgerStatus.RESOLVED  # type: ignore[union-attr]
        # engine rules still hold
        with pytest.raises(ValueError):
            await led.create(message_id=None, proposal_id=None, bluf_headline="x", csp_ref=None,
                             defer_reason=DeferReason.USER_PIN)
        with pytest.raises(ValueError):
            await led.create(message_id=None, proposal_id=None, bluf_headline="x", csp_ref=None,
                             defer_reason=DeferReason.CALIBRATION_QUESTION, agent_session_id="a")
        await led.close()

        con = sqlite3.connect(copy)
        con.execute(
            "INSERT INTO hitl_proposals (proposal_id, message_id, agent_session_id, proposal_json, risk_tier,"
            " reversible, allowed_surfaces, status, created_at) VALUES ('p9', NULL, 'a', '{}', 'LOW', 1, '[]',"
            " 'AWAITING', 1)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            con.execute(
                "INSERT INTO hitl_proposals (proposal_id, proposal_json, risk_tier, reversible, allowed_surfaces,"
                " status, created_at) VALUES ('p10', '{}', 'LOW', 1, '[]', 'AWAITING', 1)"
            )
        con.close()

    asyncio.run(go())


def test_l4_migration_moves_sources_to_snapshots_and_titles(tmp_path: Path) -> None:
    async def go() -> None:
        old = tmp_path / "old4.db"
        s = await L4Store.open(old, migrations=_only_0001(tmp_path, "l4"))
        await s.close()
        con = sqlite3.connect(old)
        con.execute("INSERT INTO sources VALUES ('sid1','Title A','/a.txt',5,100)")
        con.execute("INSERT INTO sources VALUES ('sid2','Title B','/b.txt',7,200)")
        con.execute("INSERT INTO source_segments VALUES ('hello world','sid1',0,5)")
        con.execute("INSERT INTO source_segments VALUES ('second','sid2',0,6)")
        con.execute(
            "INSERT INTO risk_cache VALUES ('h','LOW',1.0,'m',1)")
        con.commit()
        con.close()
        copy = tmp_path / "copy4.db"
        shutil.copy(old, copy)
        store = await L4Store.open(copy)
        assert await store.applied_migrations() == [1, 2]
        await store.close()

        assert _dump(copy, "source_snapshots", "source_id, byte_length, kind, created_at") == [
            ("sid1", 5, "LEGACY", 100), ("sid2", 7, "LEGACY", 200)]
        assert _dump(copy, "source_titles",
                     "project_id, title, source_id, origin_path, from_ms, to_ms") == [
            (LEGACY, "Title A", "sid1", "/a.txt", 100, None),
            (LEGACY, "Title B", "sid2", "/b.txt", 200, None)]
        assert _dump(copy, "source_segments", "text, source_id, project_id, byte_start, byte_end") == [
            ("hello world", "sid1", LEGACY, 0, 5), ("second", "sid2", LEGACY, 0, 6)]
        con = sqlite3.connect(copy)
        assert con.execute("SELECT count(*) FROM source_segments WHERE source_segments MATCH 'hello'").fetchone() == (1,)
        assert con.execute("SELECT name FROM sqlite_master WHERE name='sources'").fetchall() == []
        assert con.execute("SELECT count(*) FROM risk_cache").fetchone() == (1,)
        con.close()

    asyncio.run(go())


def test_hitl_request_wire_model_accepts_agent_entries() -> None:
    from pydantic import ValidationError

    from capme.bridge.events import HitlRequest

    base = {"proposal_id": str(uuid4()), "risk_tier": "LOW", "reversible": 1.0, "summary": "s",
            "allowed_surfaces": ["TAP"]}
    agent = HitlRequest.model_validate({**base, "agent_session_id": "a-1", "action": {"kind": "x"}})
    assert agent.message_id is None
    HitlRequest.model_validate({**base, "message_id": str(uuid4())})
    with pytest.raises(ValidationError):
        HitlRequest.model_validate(base)
    with pytest.raises(ValidationError):
        HitlRequest.model_validate({**base, "message_id": str(uuid4()), "agent_session_id": "a"})
