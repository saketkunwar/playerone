"""The Session_Brief: where a session stands and what is open, from stored records, with a link on every item (Req 28.13)."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from capme.agent.session_state import _credits_of, load_session_state
from capme.agent.turn_record import ZERO_HASH, TurnRecord, flush_turn_record_lines
from capme.memory.l3 import L3Store
from capme.views.routes import build_view_document
from capme.views.validate import load_template

PROJECT = "11111111-1111-4111-8111-111111111111"
SID = "22222222-2222-4222-8222-222222222222"


async def _turn(l3: L3Store, index: int, prompt: str, events: list[tuple[str, dict[str, Any]]], stop: str = "END_TURN") -> None:
    record = TurnRecord(SID, index, prompt, "DESKTOP_LANDSCAPE", "2026-01-01T00:00:00.000Z",
                        ZERO_HASH if index == 1 else "p")
    for i, (kind, payload) in enumerate(events, 1):
        record.append_event(i, kind, f"2026-01-01T00:00:{i:02d}.000Z", payload)
    record.close(stop, "2026-01-01T00:01:00.000Z", {})
    await flush_turn_record_lines(record, l3)
    await l3.execute(
        "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256, prev_record_sha256, byte_length,"
        " source_id, created_at) VALUES (?,?,?,?,?,?,?)",
        (SID, index, f"h{index}", "", 1, f"turn/{SID}/{index}", 1_700_000_000_000 + index * 1000),
    )


async def _session(l3: L3Store, status: str = "IDLE") -> None:
    await l3.execute(
        "INSERT INTO projects (project_id, name, root, config_json, archived, created_at, updated_at)"
        " VALUES (?,?,?,?,0,1,1)", (PROJECT, "p", "/tmp", "{}"))
    await l3.execute(
        "INSERT INTO agent_sessions (agent_session_id, project_id, backend, title, status, created_at, last_activity_at)"
        " VALUES (?,?,?,?,?,1,1)", (SID, PROJECT, "KIRO_ACP", "Build", status))


def _run(tmp_path: Path, body: Any) -> None:
    async def go() -> None:
        l3 = await L3Store.open(tmp_path / "l3.db")
        try:
            await body(l3)
        finally:
            await l3.close()

    asyncio.run(go())


def _brief(state: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    document, reason = build_view_document(load_template("session_brief"), state)
    assert reason is None, reason  # the template validates and is not replaced by the default
    data = document.model_dump(mode="json", by_alias=True)["data"]
    return {k: (v["value"].get("items") or v["value"].get("files")) for k, v in data.items()}


async def _seed_busy_session(l3: L3Store) -> None:
    await _session(l3, "WAITING_ON_USER")
    await _turn(l3, 1, "set up the repo", [("MESSAGE_CHUNK", {"text": "Done."})])
    await _turn(l3, 2, "make the tests pass", [
        ("MESSAGE_CHUNK", {"text": "Running them."}),
        ("PERMISSION_REQUEST", {"request_id": 5, "tool_call": {"toolCallId": "t", "title": "Run pytest"},
                               "options": [], "_meta": {"kiro": {"consent": {"capability": "shell", "resource": "pytest -q"}}}}),
        ("MESSAGE_CHUNK", {"text": "I need your approval "}),
        ("MESSAGE_CHUNK", {"text": "to run the tests."}),
    ], stop="END_TURN")
    await l3.execute(
        "INSERT INTO work_diffs (agent_session_id, turn_index, available, entries_json) VALUES (?,?,?,?)",
        (SID, 2, 1, json.dumps({"entries": [{"path": "src/a.py", "change": "MODIFIED"}], "decisions": []})))
    await l3.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at)"
        " VALUES (?,?,?,?,?)", (f"{SID}:2:5", SID, 2, "HELD", 10))
    await l3.execute(
        "INSERT INTO permission_requests (request_key, agent_session_id, turn_index, state, received_at, answered_at)"
        " VALUES (?,?,?,?,?,?)", (f"{SID}:2:4", SID, 2, "ALLOWED", 5, 6))
    for cid, name, code, ended in (("c1", "pytest -q", 1, 100), ("c2", "mypy src", 0, 110), ("c3", "pytest -q", 1, 120)):
        await l3.execute(
            "INSERT INTO check_runs (check_run_id, agent_session_id, project_id, name, argv_json, started_at, ended_at,"
            " result, exit_code) VALUES (?,?,?,?,?,?,?,?,?)", (cid, SID, PROJECT, name, "[]", ended - 1, ended, "EXITED", code))
    await l3.execute(
        "INSERT INTO check_runs (check_run_id, agent_session_id, project_id, name, argv_json, started_at) VALUES (?,?,?,?,?,?)",
        ("c4", SID, PROJECT, "slow", "[]", 130))  # still running: not shown
    await l3.execute(
        "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json, ledger_entry_id, created_at)"
        " VALUES (?,?,?,?,?,?,?)",
        ("u1", SID, 2, "tool_call", json.dumps({"action_kind": "execute", "command": "rm -rf build"}), "", 50))
    await _ungated_entry(l3, "e-u1", "PINNED_UNRESOLVED")


async def _ungated_entry(l3: L3Store, entry_id: str, status: str) -> None:
    """The ledger entry the orchestrator writes for each Ungated_Action; the action row is not linked to it."""
    await l3.execute(
        "INSERT INTO ledger_entries (entry_id, message_id, proposal_id, agent_session_id, bluf_headline, csp_ref,"
        " status, defer_reason, created_at, resolved_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (entry_id, None, None, SID, "Unapproved execute tool call", None, status, "UNGATED_ACTION", 1,
         None if status == "PINNED_UNRESOLVED" else 2))


def test_the_brief_says_where_the_session_stands(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _seed_busy_session(l3)
        state = await load_session_state(l3, SID)
        assert state is not None
        brief = _brief(state)
        last = brief["session.brief_last"]
        assert [i["text"] for i in last] == [
            "The agent is waiting for you.",
            'You last asked: "make the tests pass"',
            "Turn 2 ended: END_TURN",
            'Agent says (unverified): "I need your approval to run the tests."',
        ]
        assert last[1]["ref"] == {"kind": "TURN", "id": f"{SID}:2"}

    _run(tmp_path, body)


def test_the_brief_lists_what_is_open_and_links_each_item(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _seed_busy_session(l3)
        state = await load_session_state(l3, SID)
        assert state is not None
        items = _brief(state)["session.brief_open"]
        by_text = {i["text"]: i for i in items}
        assert set(by_text) == {
            "Waiting for your approval: shell pytest -q",
            "Check failing: pytest -q",
            "Ran without approval: execute rm -rf build",
        }
        assert by_text["Waiting for your approval: shell pytest -q"]["ref"] == {"kind": "LEDGER", "id": f"{SID}:2:5"}
        assert by_text["Check failing: pytest -q"]["ref"] == {"kind": "CHECK_RUN", "id": f"{SID}:c3"}  # the latest run
        assert by_text["Ran without approval: execute rm -rf build"]["ref"] == {"kind": "LEDGER", "id": f"{SID}:2:u1"}
        files = _brief(state)["session.brief_files"]
        assert [(f["path"], f["change"], f["ref"]) for f in files] == [
            ("src/a.py", "MODIFIED", {"kind": "WORK_DIFF", "id": f"{SID}:2:src/a.py"})
        ]

    _run(tmp_path, body)


def test_a_resolved_ungated_action_is_not_open(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _session(l3)
        await _turn(l3, 1, "x", [("MESSAGE_CHUNK", {"text": "ok"})])
        await l3.execute(
            "INSERT INTO ledger_entries (entry_id, message_id, proposal_id, agent_session_id, bluf_headline, csp_ref,"
            " status, created_at, resolved_at) VALUES (?,?,?,?,?,?,?,?,?)",
            ("e1", "44444444-4444-4444-8444-444444444444", None, SID, "x", "44444444-4444-4444-8444-444444444444", "RESOLVED", 1, 2))
        await l3.execute(
            "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json, ledger_entry_id,"
            " created_at) VALUES (?,?,?,?,?,?,?)", ("u1", SID, 1, "tool_call", "{}", "e1", 5))
        state = await load_session_state(l3, SID)
        assert state is not None
        assert [i["text"] for i in _brief(state)["session.brief_open"]] == ["Nothing is waiting for you."]

    _run(tmp_path, body)


def test_a_session_with_no_turn_says_so(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _session(l3)
        state = await load_session_state(l3, SID)
        assert state is not None
        brief = _brief(state)
        assert [i["text"] for i in brief["session.brief_last"]] == ["No turn has run in this session yet."]
        assert brief["session.brief_files"] == []

    _run(tmp_path, body)


def test_the_summary_tab_links_and_keeps_fractional_credits(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _seed_busy_session(l3)
        state = await load_session_state(l3, SID)
        assert state is not None
        assert state["check_runs"][-1]["ref_id"] == f"{SID}:c3"
        assert state["check_runs"][-1]["timestamp"].startswith("1970")  # the run's own time, not the session's
        assert all(r["ref_id"].startswith(f"{SID}:") for r in state["timeline"] if r.get("ref_id"))
        assert state["work_diffs"][0]["ref_id"] == f"{SID}:2:src/a.py"

    _run(tmp_path, body)


def test_credits_keep_their_fraction() -> None:
    assert _credits_of("0.5") == 0.5 and _credits_of("2.0") == 2 and _credits_of("1.25") == 1.25
    assert _credits_of("n/a") == 0 and _credits_of(None) == 0


def test_unlinked_ungated_actions_close_when_their_entries_are_reviewed(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        await _session(l3)
        await _turn(l3, 1, "x", [("MESSAGE_CHUNK", {"text": "ok"})])
        for uid, cmd, at in (("u1", "old one", 1), ("u2", "newer", 2), ("u3", "newest", 3)):
            await l3.execute(
                "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source, detail_json, ledger_entry_id,"
                " created_at) VALUES (?,?,?,?,?,?,?)",
                (uid, SID, 1, "tool_call", json.dumps({"action_kind": "execute", "command": cmd}), "", at))
        await _ungated_entry(l3, "e1", "RESOLVED")
        await _ungated_entry(l3, "e2", "PINNED_UNRESOLVED")
        await _ungated_entry(l3, "e3", "PINNED_UNRESOLVED")
        state = await load_session_state(l3, SID)
        assert state is not None
        assert [i["text"] for i in _brief(state)["session.brief_open"]] == [
            "Ran without approval: execute newer", "Ran without approval: execute newest"]
        await l3.execute("UPDATE ledger_entries SET status = 'RESOLVED', resolved_at = 3 WHERE entry_id IN ('e2','e3')")
        state = await load_session_state(l3, SID)
        assert state is not None
        assert [i["text"] for i in _brief(state)["session.brief_open"]] == ["Nothing is waiting for you."]

    _run(tmp_path, body)
