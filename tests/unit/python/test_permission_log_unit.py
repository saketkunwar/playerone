"""Permission request rows (Req 28.1): every state, the fail-closed write, and the auto-answered requests."""
from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from capme.agent.models import Cancelled, Selected
from capme.agent.orchestrator import AgentOrchestrator
from capme.agent.permission import PermissionBridge
from capme.agent.permission_log import L3PermissionLog
from capme.memory.l3 import L3Store

SID = "sess-1"


class _Fs:
    realpath = staticmethod(lambda p: str(Path(p).resolve()))
    exists = staticmethod(lambda p: Path(p).exists())
    is_file = staticmethod(lambda p: Path(p).is_file())
    read_bytes = staticmethod(lambda p: Path(p).read_bytes())


def _req(kind: str, raw: dict[str, Any]) -> Any:
    return SimpleNamespace(tool_call=SimpleNamespace(kind=kind, raw_input=raw, locations=[], _meta={}), _meta={})


class _Gateway:
    def __init__(self) -> None:
        self.sent: list[Any] = []

    async def answer_permission(self, s: str, r: Any, o: Any, **kw: Any) -> None:
        self.sent.append(o)


async def _noop(*a: Any) -> None:
    return None


def _bridge(log: Any, gateway: Any, clock: Any = lambda: 0.0, pause: Any = None, notice: Any = _noop) -> PermissionBridge:
    return PermissionBridge(gateway, notice, _noop, _noop, _noop, lambda: [], clock, pause=pause, requests=log)


async def _row(l3: L3Store, request_id: int | str, turn: int = 3) -> dict[str, Any]:
    r = await l3.fetchone(
        "SELECT state, proposal_id, option_sent, received_at, answered_at, tool_call_id, turn_index"
        " FROM permission_requests WHERE request_key = ?",
        (f"{SID}:{turn}:{request_id}",),
    )
    assert r is not None, "no row"
    return dict(zip(("state", "proposal_id", "option_sent", "received_at", "answered_at", "tool_call_id", "turn_index"), r))


def _run(tmp_path: Path, body: Any) -> None:
    async def go() -> None:
        l3 = await L3Store.open(tmp_path / "l3.db")
        try:
            await body(l3)
        finally:
            await l3.close()

    asyncio.run(go())


def test_allowed_row_has_proposal_and_answer_time(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        log, gw = L3PermissionLog(l3), _Gateway()
        b = _bridge(log, gw)
        await log.received(SID, 1, 3, "call-1")
        assert (await _row(l3, 1))["state"] == "RECEIVED"
        await b.handle_request(SID, 1, _req("delete", {"path": "a"}), tmp_path, _Fs())
        row = await _row(l3, 1)
        assert row["state"] == "PROPOSED" and row["proposal_id"]
        b.bind_proposal(SID, 1, row["proposal_id"])
        assert await b.on_executed(row["proposal_id"])
        done = await _row(l3, 1)
        assert done["state"] == "ALLOWED" and done["option_sent"] == "allow_once"
        assert done["answered_at"] is not None and done["answered_at"] >= done["received_at"]
        assert done["tool_call_id"] == "call-1" and done["turn_index"] == 3

    _run(tmp_path, body)


def test_declined_and_deferred_then_expired(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        log, gw = L3PermissionLog(l3), _Gateway()
        now = [0.0]
        b = _bridge(log, gw, clock=lambda: now[0])
        await log.received(SID, 1, 3, None)
        await b.handle_request(SID, 1, _req("delete", {"path": "a"}), tmp_path, _Fs())
        pid = (await _row(l3, 1))["proposal_id"]
        b.bind_proposal(SID, 1, pid)
        assert await b.on_declined(pid)
        assert (await _row(l3, 1))["state"] == "REJECTED"

        await log.received(SID, 2, 3, None)
        await b.handle_request(SID, 2, _req("delete", {"path": "b"}), tmp_path, _Fs(), max_hold_s=100)
        pid2 = (await _row(l3, 2))["proposal_id"]
        b.bind_proposal(SID, 2, pid2)
        await b.on_deferred(pid2)
        assert (await _row(l3, 2))["state"] == "HELD"
        now[0] = 500.0
        await b.tick()
        expired = await _row(l3, 2)
        assert expired["state"] == "EXPIRED" and expired["option_sent"] == "reject_once"
        assert expired["answered_at"] is not None

    _run(tmp_path, body)


def test_cancel_with_and_without_a_live_process(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        log, gw = L3PermissionLog(l3), _Gateway()
        b = _bridge(log, gw)
        for rid in (1, 2):
            await log.received(SID, rid, 3, None)
            await b.handle_request(SID, rid, _req("delete", {"path": f"f{rid}"}), tmp_path, _Fs())
        await b.cancel(SID, 1, process_alive=True)
        assert isinstance(gw.sent[-1], Cancelled)
        await b.forget_session(SID)  # the child is gone: request 2 is superseded without an answer
        for rid in (1, 2):
            row = await _row(l3, rid)
            assert row["state"] == "CANCELLED" and row["answered_at"] is not None
        assert len(gw.sent) == 1

    _run(tmp_path, body)


def test_a_failed_terminal_write_rejects_pauses_and_notices(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        class BrokenLog(L3PermissionLog):
            async def answered(self, *a: Any, **kw: Any) -> None:
                if not kw.get("overwrite"):
                    raise RuntimeError("disk full")
                await super().answered(*a, **kw)

        log, gw = BrokenLog(l3), _Gateway()
        paused: list[str] = []
        notices: list[str] = []

        async def pause(sid: str) -> None:
            paused.append(sid)

        async def notice(code: str, text: str) -> None:
            notices.append(code)

        b = _bridge(log, gw, pause=pause, notice=notice)
        await log.received(SID, 1, 3, None)
        await b.handle_request(SID, 1, _req("delete", {"path": "a"}), tmp_path, _Fs())
        pid = (await _row(l3, 1))["proposal_id"]
        b.bind_proposal(SID, 1, pid)
        assert not await b.on_executed(pid)
        assert [o.option_kind for o in gw.sent] == ["reject_once"]  # no allow_once after a failed write
        assert paused == [SID]
        assert (await _row(l3, 1))["state"] == "REJECTED"

    _run(tmp_path, body)


def test_a_failed_decision_record_does_not_leave_an_allowed_row(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        class FailingGateway(_Gateway):
            async def answer_permission(self, s: str, r: Any, o: Any, **kw: Any) -> None:
                if isinstance(o, Selected) and o.option_kind == "allow_once":
                    raise OSError("record write failed")
                await super().answer_permission(s, r, o, **kw)

        log, gw = L3PermissionLog(l3), FailingGateway()
        b = _bridge(log, gw)
        await log.received(SID, 1, 3, None)
        await b.handle_request(SID, 1, _req("delete", {"path": "a"}), tmp_path, _Fs())
        pid = (await _row(l3, 1))["proposal_id"]
        b.bind_proposal(SID, 1, pid)
        assert not await b.on_executed(pid)
        assert (await _row(l3, 1))["state"] == "REJECTED"

    _run(tmp_path, body)


def _orchestrator(log: Any, gateway: Any) -> Any:
    return SimpleNamespace(bridge=SimpleNamespace(requests=log), gateway=gateway)


@pytest.mark.parametrize("surface", ["trusted_tools", "project_read"])
def test_auto_answered_requests_are_recorded_without_a_proposal(tmp_path: Path, surface: str) -> None:
    async def body(l3: L3Store) -> None:
        log, gw = L3PermissionLog(l3), _Gateway()
        orch = _orchestrator(log, gw)
        await log.received(SID, 7, 3, "c")
        await AgentOrchestrator._answer_auto(orch, SID, 7, surface)
        row = await _row(l3, 7)
        assert row["state"] == "ALLOWED" and row["proposal_id"] is None and row["answered_at"] is not None
        assert [o.option_kind for o in gw.sent] == ["allow_once"]

    _run(tmp_path, body)


def test_an_auto_answer_is_not_sent_when_its_row_cannot_be_written(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        class BrokenLog(L3PermissionLog):
            async def answered(self, *a: Any, **kw: Any) -> None:
                raise RuntimeError("disk full")

        log, gw = BrokenLog(l3), _Gateway()
        await log.received(SID, 8, 3, None)
        with pytest.raises(RuntimeError):
            await AgentOrchestrator._answer_auto(_orchestrator(log, gw), SID, 8, "project_read")
        assert gw.sent == []  # the caller rejects the request instead

    _run(tmp_path, body)


def test_a_request_reusing_an_id_starts_a_fresh_row(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        log = L3PermissionLog(l3)
        await log.received(SID, 1, 3, "a")
        await log.answered(SID, 1, "CANCELLED", None)
        await log.received(SID, 1, 3, "b")  # a new child process numbers its requests from 1 again
        row = await _row(l3, 1)
        assert row["state"] == "RECEIVED" and row["answered_at"] is None and row["tool_call_id"] == "b"

    _run(tmp_path, body)


def test_a_terminal_row_is_not_overwritten_by_a_late_answer(tmp_path: Path) -> None:
    async def body(l3: L3Store) -> None:
        log = L3PermissionLog(l3)
        await log.received(SID, 1, 3, None)
        await log.answered(SID, 1, "ALLOWED", "allow_once")
        await log.answered(SID, 1, "CANCELLED", None)
        assert (await _row(l3, 1))["state"] == "ALLOWED"

    _run(tmp_path, body)
