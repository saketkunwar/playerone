"""Task 9.3 fix: ``SqliteStore.write`` is cancellation safe and a failed open leaks no thread.

aiosqlite runs a statement on its worker thread even after the task awaiting it is cancelled.
These tests reproduce that without sleeping: a thin wrapper around the writer connection starts
the real statement (it is queued on the worker immediately) and then parks the caller forever, so
the test can cancel the caller at exactly ``BEGIN``, ``COMMIT`` or in the body. Requirements:
20.6, 20.7 (durable L3 writes), 3.5 (journal appends use ``write``).
"""
from __future__ import annotations

import asyncio
import os
import sqlite3
import threading
from collections.abc import Awaitable
from pathlib import Path
from typing import Any, TypeVar

import aiosqlite
import pytest

from capme.memory.l3 import L3Store

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


class StallingWriter:
    """Delegates to the real writer connection; one statement kind stalls its caller.

    ``stall_on`` is the leading keyword of the statement to intercept. With ``execute_real`` the
    statement still runs on the worker (as aiosqlite does after a cancel) before the caller parks;
    otherwise the caller gets ``fail_with`` and the statement never runs.
    """

    def __init__(
        self,
        real: aiosqlite.Connection,
        stall_on: str,
        *,
        execute_real: bool = True,
        fail_with: BaseException | None = None,
    ) -> None:
        self._real = real
        self._stall_on = stall_on
        self._execute_real = execute_real
        self._fail_with = fail_with
        self.reached = asyncio.Event()
        self.real_statement: asyncio.Task[Any] | None = None

    def execute(self, sql: str, params: Any = ()) -> Any:
        if sql.strip().upper().startswith(self._stall_on):
            return self._stall(sql, params)
        return self._real.execute(sql, params)

    async def _run_real(self, sql: str, params: Any) -> None:
        await self._real.execute(sql, params)

    async def _stall(self, sql: str, params: Any) -> None:
        if self._fail_with is not None:
            raise self._fail_with
        if self._execute_real:
            # Own task: the statement is queued on the worker and still runs after the caller is
            # cancelled. One yield lets the task run its first step, which queues the statement.
            self.real_statement = asyncio.ensure_future(self._run_real(sql, params))
            await asyncio.sleep(0)
        self.reached.set()
        await asyncio.Event().wait()  # parked until the test cancels the caller

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)


async def open_store(tmp_path: Path) -> L3Store:
    store = await L3Store.open(tmp_path / "l3.db")
    await store.execute("CREATE TABLE IF NOT EXISTS t (k INTEGER PRIMARY KEY, v TEXT)")
    return store


async def rows(store: L3Store) -> list[tuple[Any, ...]]:
    return await store.fetchall("SELECT k, v FROM t ORDER BY k")


def swap_writer(store: L3Store, wrapper: StallingWriter) -> aiosqlite.Connection:
    real = store._writer
    assert real is not None
    store._writer = wrapper  # type: ignore[assignment]
    return real


async def cancel_and_wait(task: asyncio.Task[None]) -> None:
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


def test_cancel_during_begin_leaves_the_next_write_working(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            real = store._writer
            assert real is not None
            stall = StallingWriter(real, "BEGIN")
            swap_writer(store, stall)

            async def doomed() -> None:
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'cancelled')")

            task = asyncio.ensure_future(doomed())
            await stall.reached.wait()
            await cancel_and_wait(task)
            assert stall.real_statement is not None
            await stall.real_statement  # BEGIN IMMEDIATE did run on the worker after the cancel
            store._writer = real
            await store.execute("INSERT INTO t VALUES (2, 'after')")  # used to raise: nested BEGIN
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(2, "after")]  # nothing from the cancelled write


def test_cancel_during_commit_leaves_a_clean_connection(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            real = store._writer
            assert real is not None
            stall = StallingWriter(real, "COMMIT", execute_real=False)
            swap_writer(store, stall)

            async def doomed() -> None:
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'cancelled')")

            task = asyncio.ensure_future(doomed())
            await stall.reached.wait()  # COMMIT never reached the worker: the transaction is open
            await cancel_and_wait(task)
            store._writer = real
            await store.execute("INSERT INTO t VALUES (2, 'after')")
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(2, "after")]


def test_cancel_after_commit_started_keeps_the_connection_clean(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            real = store._writer
            assert real is not None
            stall = StallingWriter(real, "COMMIT")
            swap_writer(store, stall)

            async def doomed() -> None:
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'maybe durable')")

            task = asyncio.ensure_future(doomed())
            await stall.reached.wait()
            await cancel_and_wait(task)
            assert stall.real_statement is not None
            await stall.real_statement
            store._writer = real
            await store.execute("INSERT INTO t VALUES (2, 'after')")
            return await rows(store)
        finally:
            await store.close()

    # The interrupted COMMIT had already been queued, so the first row is durable: allowed, but
    # the connection must be usable and the second write must be present.
    assert run(go()) == [(1, "maybe durable"), (2, "after")]


def test_failing_commit_rolls_back_and_the_next_write_works(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            real = store._writer
            assert real is not None
            swap_writer(
                store,
                StallingWriter(real, "COMMIT", fail_with=sqlite3.OperationalError("simulated")),
            )
            with pytest.raises(sqlite3.OperationalError, match="simulated"):
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'lost')")
            store._writer = real
            await store.execute("INSERT INTO t VALUES (2, 'after')")
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(2, "after")]


def test_cancel_in_the_body_rolls_back(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            inside = asyncio.Event()

            async def doomed() -> None:
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'cancelled')")
                    inside.set()
                    await asyncio.Event().wait()

            task = asyncio.ensure_future(doomed())
            await inside.wait()
            await cancel_and_wait(task)
            await store.execute("INSERT INTO t VALUES (2, 'after')")
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(2, "after")]


def test_a_write_waiting_for_the_lock_proceeds_after_a_cancelled_writer(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            inside = asyncio.Event()

            async def doomed() -> None:
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (1, 'cancelled')")
                    inside.set()
                    await asyncio.Event().wait()

            first = asyncio.ensure_future(doomed())
            await inside.wait()
            queued = asyncio.ensure_future(store.execute("INSERT INTO t VALUES (2, 'queued')"))
            await asyncio.sleep(0)  # let the second writer block on the lock
            await cancel_and_wait(first)
            await queued
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(2, "queued")]


def test_normal_write_still_commits_and_errors_still_roll_back(tmp_path: Path) -> None:
    async def go() -> list[tuple[Any, ...]]:
        store = await open_store(tmp_path)
        try:
            async with store.write() as conn:
                await conn.execute("INSERT INTO t VALUES (1, 'kept')")
            with pytest.raises(RuntimeError, match="boom"):
                async with store.write() as conn:
                    await conn.execute("INSERT INTO t VALUES (2, 'dropped')")
                    raise RuntimeError("boom")
            return await rows(store)
        finally:
            await store.close()

    assert run(go()) == [(1, "kept")]


def test_failed_open_and_close_leave_no_worker_thread(tmp_path: Path) -> None:
    """Every aiosqlite worker is joined before ``open`` fails and before ``close`` returns."""
    if os.geteuid() == 0:
        pytest.skip("permission bits are not enforced for root")
    before = threading.active_count()
    bad = tmp_path / "ro" / "l3.db"
    bad.parent.mkdir()
    bad.parent.chmod(0o555)  # read-only directory: sqlite cannot create the database file
    try:
        for _ in range(20):
            with pytest.raises((sqlite3.OperationalError, OSError)):
                run(L3Store.open(bad))
            assert threading.active_count() == before
    finally:
        bad.parent.chmod(0o755)

    async def cycle() -> None:
        store = await L3Store.open(tmp_path / "ok.db")
        await store.close()

    for _ in range(20):
        run(cycle())
        assert threading.active_count() == before
