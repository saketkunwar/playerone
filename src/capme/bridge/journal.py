"""L3-backed Wire_Protocol journal and processed-id set (design component 3; Req 3.5, 3.6, 3.8).

Uses the ``wire_journal`` and ``processed_envelopes`` tables of the L3 migration. A journal
row exists from send until the peer's ``ack`` and is removed by nothing else (Req 3.5).
Processed ids are kept seven days (design "Journal and replay").

``Journal(path)`` opens its own :class:`L3Store` on first use. ``Journal.from_store`` shares
an already open store, which the caller then closes.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from capme.bridge.envelope import now_ms
from capme.memory.l3 import L3Store

PROCESSED_RETENTION_MS = 7 * 24 * 60 * 60 * 1000


@dataclass(frozen=True)
class JournalRow:
    envelope_id: UUID
    seq: int
    envelope_json: str


class Journal:
    def __init__(
        self, db_path: str | Path, *, clock: Callable[[], int] = now_ms
    ) -> None:
        self._path = Path(db_path)
        self._clock = clock
        self._store: L3Store | None = None
        self._owns_store = True
        self._open_lock = asyncio.Lock()

    @classmethod
    def from_store(cls, store: L3Store, *, clock: Callable[[], int] = now_ms) -> Journal:
        journal = cls(store.path, clock=clock)
        journal._store = store
        journal._owns_store = False
        return journal

    async def _db(self) -> L3Store:
        if self._store is None:
            async with self._open_lock:
                if self._store is None:
                    self._store = await L3Store.open(self._path)
        return self._store

    async def close(self) -> None:
        """Close the store this journal opened. A shared store is left to its owner."""
        store, self._store = self._store, None
        if store is not None and self._owns_store:
            await store.close()

    async def append(self, client_id: UUID, envelope_id: UUID, envelope_json: str) -> int:
        """Journal one sent envelope for ``client_id``; return its sequence number."""
        db = await self._db()
        async with db.write() as conn:
            cur = await conn.execute(
                "INSERT INTO wire_journal (envelope_id, client_id, seq, envelope_json, created_at) "
                "VALUES (?, ?, (SELECT COALESCE(MAX(seq), 0) + 1 FROM wire_journal "
                "WHERE client_id = ?), ?, ?) RETURNING seq",
                (str(envelope_id), str(client_id), str(client_id), envelope_json, self._clock()),
            )
            row = await cur.fetchone()
        assert row is not None
        return int(row[0])

    async def pending(self, client_id: UUID) -> list[JournalRow]:
        """Every unacknowledged envelope of ``client_id`` in original send order."""
        db = await self._db()
        rows = await db.fetchall(
            "SELECT envelope_id, seq, envelope_json FROM wire_journal "
            "WHERE client_id = ? ORDER BY seq",
            (str(client_id),),
        )
        return [JournalRow(UUID(r[0]), int(r[1]), str(r[2])) for r in rows]

    async def ack(self, client_id: UUID, envelope_id: UUID) -> bool:
        """Remove the journal row the peer acknowledged. True if a row was removed."""
        db = await self._db()
        removed = await db.execute(
            "DELETE FROM wire_journal WHERE envelope_id = ? AND client_id = ?",
            (str(envelope_id), str(client_id)),
        )
        return removed > 0

    async def seen(self, envelope_id: UUID) -> bool:
        db = await self._db()
        row = await db.fetchone(
            "SELECT 1 FROM processed_envelopes WHERE envelope_id = ?", (str(envelope_id),)
        )
        return row is not None

    async def mark_processed(self, envelope_id: UUID, client_id: UUID) -> bool:
        """Record an inbound id. True if it was new, False if it was already recorded."""
        db = await self._db()
        inserted = await db.execute(
            "INSERT OR IGNORE INTO processed_envelopes (envelope_id, client_id, processed_at) "
            "VALUES (?, ?, ?)",
            (str(envelope_id), str(client_id), self._clock()),
        )
        return inserted > 0

    async def purge_processed(self) -> int:
        """Delete processed ids older than seven days; return how many were removed."""
        db = await self._db()
        return await db.execute(
            "DELETE FROM processed_envelopes WHERE processed_at < ?",
            (self._clock() - PROCESSED_RETENTION_MS,),
        )
