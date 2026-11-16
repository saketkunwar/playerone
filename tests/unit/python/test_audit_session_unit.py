"""Audit_Bundle built from an Agent_Session in L3, the CLI export, and deletion with snapshot GC (Req 17.5, 17.7)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capme.audit import session as audit
from capme.audit.__main__ import main
from capme.audit.verify import verify_bundle
from capme.agent.turn_record import ZERO_HASH, TurnRecord, store_turn_record
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore

PROJECT = "11111111-1111-4111-8111-111111111111"
SID = "22222222-2222-4222-8222-222222222222"
OTHER = "33333333-3333-4333-8333-333333333333"
MESSAGE = "44444444-4444-4444-8444-444444444444"
DOC = "The build passed on Monday.\n"


def _record(sid: str, index: int, prev: str) -> TurnRecord:
    rec = TurnRecord(sid, index, "run the build", "DESKTOP_LANDSCAPE", "t0", prev)
    rec.append_event(1, "MESSAGE_CHUNK", "t1", {"text": "done"})
    rec.append_decision("r1", "p1", "DESK", "allow_once", "t2")
    rec.close("completed", "t3", {})
    return rec


async def _seed_session(l3: L3Store, sources: LocalFileSourceStore, sid: str, with_csp: bool) -> list[str]:
    now = 1_000
    await l3.execute(
        "INSERT INTO agent_sessions (agent_session_id, backend_session_id, project_id, backend, mode, title,"
        " status, created_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?,?)",
        (sid, "b", PROJECT, "KIRO_ACP", None, "t", "CLOSED", now, now),
    )
    first = _record(sid, 1, ZERO_HASH)
    await store_turn_record(first, l3, sources)
    await l3.execute(
        "INSERT INTO work_diffs (agent_session_id, turn_index, available, entries_json, source_id) VALUES (?,?,?,?,NULL)",
        (
            sid,
            1,
            1,
            json.dumps(
                {
                    "entries": [{"path": "a.txt", "change": "ADDED"}],
                    "decisions": [{"outcome": "ALLOWED", "action_kind": "fs_write", "summary": "Write a.txt", "command": ""}],
                }
            ),
        ),
    )
    ids = [(await sources.resolve(f"turn/{sid}/1")).source_id]  # type: ignore[union-attr]
    if with_csp:
        doc = await sources.register(f"doc-{sid}.txt", DOC)
        csp = {
            "message_id": MESSAGE,
            "provenance_ledger": [
                {"span_id": "s1", "source_title": f"doc-{sid}.txt", "byte_start": 4, "byte_end": 9, "text": DOC[4:9]}
            ],
            "audit_claims": [{"statement": "The build passed", "cited_span_ids": ["s1"]}],
        }
        await l3.execute(
            "INSERT INTO csp_history (message_id, session_id, created_at, turn_text, csp_json, origin_render_cell)"
            " VALUES (?,?,?,?,?,?)",
            (MESSAGE, "x", now, None, json.dumps(csp), "DEEP_AUDIT_DESKTOP"),
        )
        await l3.execute("INSERT INTO csp_citations (message_id, source_id) VALUES (?,?)", (MESSAGE, doc.source_id))
        await l3.execute(
            "UPDATE turn_records SET presenter_message_id = ? WHERE agent_session_id = ? AND turn_index = 1",
            (MESSAGE, sid),
        )
        await l3.execute(
            "INSERT INTO ledger_entries (entry_id, message_id, proposal_id, agent_session_id, bluf_headline, csp_ref,"
            " status, created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("e1", MESSAGE, None, sid, "Build result", MESSAGE, "PINNED_UNRESOLVED", now),
        )
        ids.append(doc.source_id)
    return ids


@pytest.mark.asyncio
async def test_export_from_l3_verifies_and_navigation_data_is_stored(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore(PROJECT, tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        await _seed_session(l3, sources, SID, True)
        bundle = await audit.export_agent_session(l3, sources, SID, tmp_path / "exports")
        assert verify_bundle(bundle) == []
        assert (bundle.parent / (bundle.name + ".zip")).is_file()
        assert verify_bundle(bundle.parent / (bundle.name + ".zip")) == []
        assert (bundle / "ledger.json").is_file() and list((bundle / "csps").iterdir())

        turn = await audit.turn_detail(l3, sources, SID, 1)
        assert turn is not None and turn["csp_message_id"] == MESSAGE
        action = turn["actions"][0]
        assert action["outcome"] == "ALLOWED" and action["permission"]["option_kind"] == "allow_once"
        assert action["diff_entries"][0]["entry_sha256"] == audit.entry_sha256({"path": "a.txt", "change": "ADDED"})
        index = await audit.audit_index(l3, SID)
        assert index is not None and index["ledger"][0]["csp_ref"] == MESSAGE

        async def find(_m: str) -> LocalFileSourceStore:
            return sources

        csp = await audit.csp_for_audit(l3, MESSAGE, find)
        assert csp is not None and csp["spans"][0]["source_id"] and csp["claims"][0]["cited_span_ids"] == ["s1"]
    finally:
        await l3.close()
        await l4.close()


@pytest.mark.asyncio
async def test_cli_export_writes_a_bundle_that_verifies(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data = tmp_path / "data"
    data.mkdir()
    l3 = await L3Store.open(data / "capme_l3.db")
    l4 = await L4Store.open(data / "capme_l4.db")
    try:
        sources = LocalFileSourceStore(PROJECT, data / "sources" / PROJECT, data / "capme_l4.db", l4=l4, l3=l3)
        await _seed_session(l3, sources, SID, True)
    finally:
        await l3.close()
        await l4.close()
    import asyncio

    code = await asyncio.to_thread(main, ["export", SID, "--data-dir", str(data)])
    assert code == 0
    bundle = Path(capsys.readouterr().out.strip().splitlines()[-1])
    assert bundle.parent == data / "exports" and verify_bundle(bundle) == []
    assert await asyncio.to_thread(main, ["export", "nope", "--data-dir", str(data)]) == 1


@pytest.mark.asyncio
async def test_delete_removes_rows_and_only_unreferenced_snapshots(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        sources = LocalFileSourceStore(PROJECT, tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        mine = await _seed_session(l3, sources, SID, False)
        theirs = await _seed_session(l3, sources, OTHER, True)
        removed = await audit.delete_session_data(l3, sources, SID)
        assert removed == mine
        for source_id in mine:
            assert not (sources.snapshot_dir / source_id).exists()
        for source_id in theirs:
            assert (sources.snapshot_dir / source_id).is_file()
        assert not await audit.session_exists(l3, SID)
        for table in ("turn_records", "turn_record_lines", "work_diffs", "turn_record_spans"):
            assert await l3.fetchone(f"SELECT 1 FROM {table} WHERE agent_session_id = ?", (SID,)) is None  # noqa: S608
        assert await audit.session_exists(l3, OTHER)

        # the second session's CSP cites a project document: deleting the session removes the CSP and its
        # citation and its turn record snapshot, but the document keeps its title and stays
        removed_other = await audit.delete_session_data(l3, sources, OTHER)
        assert removed_other == [theirs[0]]
        assert (sources.snapshot_dir / theirs[1]).is_file()
        assert await l3.fetchone("SELECT 1 FROM csp_citations") is None
        assert await l3.fetchone("SELECT 1 FROM csp_history") is None
        with pytest.raises(audit.UnknownSession):
            await audit.delete_session_data(l3, sources, SID)
    finally:
        await l3.close()
        await l4.close()
