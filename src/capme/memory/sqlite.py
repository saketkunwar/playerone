"""Shared SQLite store for L3 and L4 (design component 17; Req 20.6, 20.7, 20.9).

Settings (design "Latency targets"): ``journal_mode=WAL``, ``synchronous=NORMAL``,
``busy_timeout=2000``, one writer connection behind an ``asyncio.Lock`` and a small
reader pool. Schema comes from ordered ``NNNN_name.sql`` migrations, each applied in
one transaction and recorded in ``schema_migrations`` so re-opening is idempotent.
"""

from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import asynccontextmanager
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Any, ClassVar, Self

import aiosqlite

BUSY_TIMEOUT_MS = 2000
DEFAULT_READERS = 2

SqlParams = Sequence[Any] | Mapping[str, Any]
Row = tuple[Any, ...]


class MemoryStoreError(Exception):
    """Store misuse or a migration that cannot be applied."""


def split_statements(script: str) -> list[str]:
    """Split a SQL script into complete statements (comments and blank tails dropped)."""
    statements: list[str] = []
    buf = ""
    for line in script.splitlines(keepends=True):
        buf += line
        if sqlite3.complete_statement(buf):
            statements.append(buf.strip())
            buf = ""
    if any(ln.strip() and not ln.strip().startswith("--") for ln in buf.splitlines()):
        raise MemoryStoreError("migration ends with an incomplete SQL statement")
    return statements


def _migration_files(directory: Traversable) -> list[tuple[int, str, str]]:
    found: list[tuple[int, str, str]] = []
    for entry in directory.iterdir():
        if not entry.name.endswith(".sql"):
            continue
        prefix = entry.name.split("_", 1)[0]
        if not prefix.isdigit():
            raise MemoryStoreError(f"migration file name has no numeric prefix: {entry.name}")
        found.append((int(prefix), entry.name, entry.read_text(encoding="utf-8")))
    found.sort()
    versions = [v for v, _, _ in found]
    if len(set(versions)) != len(versions):
        raise MemoryStoreError("two migration files share a version")
    return found


class SqliteStore:
    """Async SQLite database: one serialized writer, pooled readers, migrations on open."""

    migrations_name: ClassVar[str]  # subdirectory of capme/memory/migrations

    def __init__(self, path: Path) -> None:
        self.path = path
        self._writer: aiosqlite.Connection | None = None
        self._readers: asyncio.Queue[aiosqlite.Connection] = asyncio.Queue()
        self._reader_conns: list[aiosqlite.Connection] = []
        self._write_lock = asyncio.Lock()
        self._closed = False

    @classmethod
    async def open(
        cls,
        path: Path,
        *,
        readers: int = DEFAULT_READERS,
        migrations: Traversable | None = None,
    ) -> Self:
        """Create the file if needed, enable WAL, apply pending migrations, open readers."""
        store = cls(path)
        directory = migrations or resources.files("capme.memory").joinpath(
            "migrations", cls.migrations_name
        )
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            store._writer = await store._connect()
            await store._migrate(directory)
            for _ in range(max(1, readers)):
                conn = await store._connect(read_only=True)
                store._reader_conns.append(conn)
                store._readers.put_nowait(conn)
        except BaseException:
            await store.close()
            raise
        return store

    async def _connect(self, *, read_only: bool = False) -> aiosqlite.Connection:
        # isolation_level=None: no implicit transactions; write() issues BEGIN/COMMIT itself.
        conn = await aiosqlite.connect(self.path, isolation_level=None)
        try:
            async with conn.execute("PRAGMA journal_mode=WAL") as cur:
                row = await cur.fetchone()
            if row is None or str(row[0]).lower() != "wal":
                raise MemoryStoreError("SQLite refused WAL journal mode")
            await conn.execute("PRAGMA synchronous=NORMAL")
            await conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            if read_only:
                await conn.execute("PRAGMA query_only=ON")
        except BaseException:
            await conn.close()
            raise
        return conn

    async def close(self) -> None:
        """Close every connection. Safe to call twice."""
        self._closed = True
        conns = [*self._reader_conns]
        if self._writer is not None:
            conns.append(self._writer)
        self._reader_conns.clear()
        self._writer = None
        for conn in conns:
            await conn.close()

    def _require_open(self) -> aiosqlite.Connection:
        if self._closed or self._writer is None:
            raise MemoryStoreError("store is closed")
        return self._writer

    @asynccontextmanager
    async def write(self) -> AsyncIterator[aiosqlite.Connection]:
        """Exclusive write transaction: commit on success, roll back on any exception."""
        async with self._write_lock:
            conn = self._require_open()
            await conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                await conn.execute("ROLLBACK")
                raise
            else:
                await conn.execute("COMMIT")

    async def execute(self, sql: str, params: SqlParams = ()) -> int:
        """Run one write statement in its own transaction; return the affected row count."""
        async with self.write() as conn:
            cur = await conn.execute(sql, params)
            return cur.rowcount

    async def executemany(self, sql: str, rows: Iterable[SqlParams]) -> None:
        async with self.write() as conn:
            await conn.executemany(sql, rows)

    async def fetchall(self, sql: str, params: SqlParams = ()) -> list[Row]:
        self._require_open()
        conn = await self._readers.get()
        try:
            async with conn.execute(sql, params) as cur:
                return [tuple(r) for r in await cur.fetchall()]
        finally:
            self._readers.put_nowait(conn)

    async def fetchone(self, sql: str, params: SqlParams = ()) -> Row | None:
        rows = await self.fetchall(sql, params)
        return rows[0] if rows else None

    async def applied_migrations(self) -> list[int]:
        rows = await self.fetchall("SELECT version FROM schema_migrations ORDER BY version")
        return [int(r[0]) for r in rows]

    async def _migrate(self, directory: Traversable) -> None:
        async with self.write() as conn:
            await conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at INTEGER NOT NULL)"
            )
        for version, name, script in _migration_files(directory):
            # Re-check inside the write transaction so two processes cannot both apply it.
            async with self.write() as conn:
                async with conn.execute(
                    "SELECT 1 FROM schema_migrations WHERE version = ?", (version,)
                ) as cur:
                    if await cur.fetchone() is not None:
                        continue
                for statement in split_statements(script):
                    await conn.execute(statement)
                await conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, int(time.time() * 1000)),
                )
