"""Continuity_Ledger on Memory_Tier L3 (design component 13; Req 14.1-14.17).

Every entry lives in the ``ledger_entries`` table of ``data/capme_l3.db``. A creation or status
change is one L3 transaction. On failure the transaction rolls back, ``on_write_failed`` is
called (the bridge turns that into ``notice(LEDGER_WRITE_FAILED)``) and ``on_update`` is not
called, so no ``ledger.update`` is sent for that change (Req 14.4). On success ``on_update`` is
called after the commit with the entry (Req 14.16).

The only writable source state is PINNED_UNRESOLVED, so an entry changes status at most once
(Req 14.13, 14.14, 14.17). Hydration sends the PINNED_UNRESOLVED entries with
HIGH_CRITICAL_DEFERRED first, then ascending ``created_at`` (Req 14.15).
"""

from __future__ import annotations

import asyncio
import inspect
import sqlite3
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from capme.memory.l3 import L3Store
from capme.memory.sqlite import MemoryStoreError

MEMO_THRESHOLD = 0.70
SUPERSEDED_THRESHOLD = 0.90
SUPERSEDE_BATCH_SIZE = 16
LEDGER_WRITE_FAILED = "LEDGER_WRITE_FAILED"


class LedgerStatus(StrEnum):
    PINNED_UNRESOLVED = "PINNED_UNRESOLVED"
    RESOLVED = "RESOLVED"
    SUPERSEDED = "SUPERSEDED"
    DECLINED = "DECLINED"


class DeferReason(StrEnum):
    USER_PIN = "USER_PIN"
    HIGH_CRITICAL_DEFERRED = "HIGH_CRITICAL_DEFERRED"
    APPROVAL_TIMEOUT = "APPROVAL_TIMEOUT"
    GATE_UNAVAILABLE = "GATE_UNAVAILABLE"
    CALIBRATION_QUESTION = "CALIBRATION_QUESTION"
    UNGATED_ACTION = "UNGATED_ACTION"


_TERMINAL = (LedgerStatus.RESOLVED, LedgerStatus.SUPERSEDED, LedgerStatus.DECLINED)

_COLUMNS = (
    "entry_id, message_id, proposal_id, bluf_headline, csp_ref, status, defer_reason, "
    "voice_note_transcript, created_at, resolved_at, agent_session_id"
)


class LedgerWriteFailed(Exception):
    """An L3 write for a creation or status change failed and was rolled back (Req 14.4)."""


@dataclass(frozen=True)
class LedgerEntry:
    entry_id: UUID
    message_id: UUID | None
    proposal_id: UUID | None
    bluf_headline: str
    csp_ref: str | None
    status: LedgerStatus
    defer_reason: DeferReason | None
    voice_note_transcript: str | None
    created_at: int
    resolved_at: int | None
    agent_session_id: str | None = None

    def to_wire(self) -> dict[str, Any]:
        """JSON object carried by a ``ledger.update`` event."""
        return {
            "entry_id": str(self.entry_id),
            "message_id": None if self.message_id is None else str(self.message_id),
            "proposal_id": None if self.proposal_id is None else str(self.proposal_id),
            "bluf_headline": self.bluf_headline,
            "csp_ref": self.csp_ref,
            "status": self.status.value,
            "defer_reason": None if self.defer_reason is None else self.defer_reason.value,
            "voice_note_transcript": self.voice_note_transcript,
            "created_at": self.created_at,
            "resolved_at": self.resolved_at,
            "agent_session_id": self.agent_session_id,
        }


@dataclass(frozen=True)
class ExistingEntry:
    """Result of a creation that found an open entry for the same ``message_id`` (Req 14.6)."""

    entry: LedgerEntry


@dataclass(frozen=True)
class TransitionRejected:
    entry_id: UUID
    reason: str


UpdateCallback = Callable[[LedgerEntry], Awaitable[None] | None]
FailureCallback = Callable[[str, str], Awaitable[None] | None]
#: ``(turn_text, entries) -> {entry_id: Score}`` for one batch of at most 16 entries.
SupersessionScorer = Callable[
    [str, Sequence[LedgerEntry]], Awaitable[Mapping[UUID, float]]
]


def memo_transcript(transcript: str, contains_pin_memo: float) -> str | None:
    """The Transcript to store as ``voice_note_transcript`` (Req 14.8)."""
    return transcript if contains_pin_memo >= MEMO_THRESHOLD else None


def _row_to_entry(row: Sequence[Any]) -> LedgerEntry:
    return LedgerEntry(
        entry_id=UUID(row[0]),
        message_id=None if row[1] is None else UUID(row[1]),
        proposal_id=None if row[2] is None else UUID(row[2]),
        bluf_headline=row[3],
        csp_ref=row[4],
        status=LedgerStatus(row[5]),
        defer_reason=None if row[6] is None else DeferReason(row[6]),
        voice_note_transcript=row[7],
        created_at=int(row[8]),
        resolved_at=None if row[9] is None else int(row[9]),
        agent_session_id=None if row[10] is None else str(row[10]),
    )


async def _call(fn: Callable[..., Any] | None, *args: Any) -> None:
    if fn is None:
        return
    result = fn(*args)
    if inspect.isawaitable(result):
        await result


class ContinuityLedger:
    def __init__(
        self,
        db_path: str | Path | None = None,
        *,
        store: L3Store | None = None,
        on_update: UpdateCallback | None = None,
        on_write_failed: FailureCallback | None = None,
        clock: Callable[[], int] | None = None,
    ) -> None:
        if db_path is None and store is None:
            raise ValueError("ContinuityLedger needs db_path or store")
        self._path = Path(db_path) if db_path is not None else None
        self._store = store
        self._owns_store = store is None
        self._open_lock = asyncio.Lock()
        self.on_update = on_update
        self.on_write_failed = on_write_failed
        self._clock = clock or (lambda: int(time.time() * 1000))

    @classmethod
    def from_store(cls, store: L3Store, **kwargs: Any) -> ContinuityLedger:
        return cls(store=store, **kwargs)

    async def initialize(self) -> None:
        await self._db()

    async def _db(self) -> L3Store:
        store = self._store
        if store is not None:
            return store
        # Serialise the lazy open: concurrent first callers must share one L3Store,
        # not each open one and run migrations on the same file at once.
        async with self._open_lock:
            if self._store is None:
                assert self._path is not None
                self._store = await L3Store.open(self._path)
            return self._store

    async def close(self) -> None:
        store, self._store = self._store, None
        if store is not None and self._owns_store:
            await store.close()

    async def _failed(self, what: str, exc: BaseException) -> LedgerWriteFailed:
        await _call(self.on_write_failed, LEDGER_WRITE_FAILED, f"Ledger {what} failed")
        return LedgerWriteFailed(f"{what}: {exc}")

    async def create(
        self,
        *,
        message_id: UUID | None,
        proposal_id: UUID | None,
        bluf_headline: str,
        csp_ref: str | None,
        defer_reason: DeferReason | str | None,
        status: LedgerStatus | str = LedgerStatus.PINNED_UNRESOLVED,
        voice_note_transcript: str | None = None,
        agent_session_id: str | None = None,
    ) -> LedgerEntry | ExistingEntry:
        status = LedgerStatus(status)
        reason = None if defer_reason is None else DeferReason(defer_reason)
        is_question = reason is DeferReason.CALIBRATION_QUESTION
        no_message = message_id is None
        if no_message != (csp_ref is None):
            raise ValueError("message_id and csp_ref are null together")
        if is_question and agent_session_id is not None:
            raise ValueError("a CALIBRATION_QUESTION entry has no agent_session_id")
        if no_message != (is_question or agent_session_id is not None):
            raise ValueError(
                "message_id and csp_ref are null exactly for CALIBRATION_QUESTION "
                "or for an entry with agent_session_id"
            )

        store = await self._db()
        entry_id = uuid4()
        try:
            async with store.write() as conn:
                if message_id is not None and status is LedgerStatus.PINNED_UNRESOLVED:
                    async with conn.execute(
                        f"SELECT {_COLUMNS} FROM ledger_entries "
                        "WHERE message_id = ? AND status = 'PINNED_UNRESOLVED'",
                        (str(message_id),),
                    ) as cur:
                        existing = await cur.fetchone()
                    if existing is not None:
                        return ExistingEntry(_row_to_entry(existing))
                # Strictly increasing created_at keeps creation order stable within a millisecond.
                async with conn.execute("SELECT COALESCE(MAX(created_at), 0) FROM ledger_entries") as cur:
                    top = await cur.fetchone()
                assert top is not None
                created_at = max(self._clock(), int(top[0]) + 1)
                resolved_at = None if status is LedgerStatus.PINNED_UNRESOLVED else created_at
                await conn.execute(
                    f"INSERT INTO ledger_entries ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(entry_id),
                        None if message_id is None else str(message_id),
                        None if proposal_id is None else str(proposal_id),
                        bluf_headline,
                        csp_ref,
                        status.value,
                        None if reason is None else reason.value,
                        voice_note_transcript,
                        created_at,
                        resolved_at,
                        agent_session_id,
                    ),
                )
                entry = LedgerEntry(
                    entry_id, message_id, proposal_id, bluf_headline, csp_ref, status,
                    reason, voice_note_transcript, created_at, resolved_at, agent_session_id,
                )
        except (sqlite3.Error, MemoryStoreError, OSError) as exc:
            raise await self._failed("creation", exc) from exc
        await _call(self.on_update, entry)
        return entry

    async def transition(
        self, entry_id: UUID, to: LedgerStatus | str
    ) -> LedgerEntry | TransitionRejected:
        try:
            target = LedgerStatus(to)
        except ValueError:
            return TransitionRejected(entry_id, "unknown status")
        if target not in _TERMINAL:
            return TransitionRejected(entry_id, "target must be RESOLVED, SUPERSEDED or DECLINED")

        store = await self._db()
        try:
            async with store.write() as conn:
                cur = await conn.execute(
                    "UPDATE ledger_entries SET status = ?, resolved_at = ? "
                    "WHERE entry_id = ? AND status = 'PINNED_UNRESOLVED'",
                    (target.value, self._clock(), str(entry_id)),
                )
                if cur.rowcount == 0:
                    return TransitionRejected(entry_id, "entry is missing or not PINNED_UNRESOLVED")
                async with conn.execute(
                    f"SELECT {_COLUMNS} FROM ledger_entries WHERE entry_id = ?", (str(entry_id),)
                ) as sel:
                    row = await sel.fetchone()
                assert row is not None
                entry = _row_to_entry(row)
        except (sqlite3.Error, MemoryStoreError, OSError) as exc:
            raise await self._failed("status change", exc) from exc
        await _call(self.on_update, entry)
        return entry

    async def get(self, entry_id: UUID) -> LedgerEntry | None:
        store = await self._db()
        row = await store.fetchone(
            f"SELECT {_COLUMNS} FROM ledger_entries WHERE entry_id = ?", (str(entry_id),)
        )
        return None if row is None else _row_to_entry(row)

    async def find_open_by_message(self, message_id: UUID) -> LedgerEntry | None:
        store = await self._db()
        row = await store.fetchone(
            f"SELECT {_COLUMNS} FROM ledger_entries "
            "WHERE message_id = ? AND status = 'PINNED_UNRESOLVED'",
            (str(message_id),),
        )
        return None if row is None else _row_to_entry(row)

    async def find_open_by_proposal(self, proposal_id: UUID) -> LedgerEntry | None:
        store = await self._db()
        row = await store.fetchone(
            f"SELECT {_COLUMNS} FROM ledger_entries "
            "WHERE proposal_id = ? AND status = 'PINNED_UNRESOLVED'",
            (str(proposal_id),),
        )
        return None if row is None else _row_to_entry(row)

    async def unresolved_for_hydration(self) -> list[LedgerEntry]:
        store = await self._db()
        rows = await store.fetchall(
            f"SELECT {_COLUMNS} FROM ledger_entries WHERE status = 'PINNED_UNRESOLVED' "
            "ORDER BY (defer_reason = 'HIGH_CRITICAL_DEFERRED') DESC, created_at ASC, entry_id ASC"
        )
        return [_row_to_entry(r) for r in rows]

    async def hydrate(self, send: Callable[[LedgerEntry], Awaitable[None] | None]) -> int:
        """On Desktop_Client connect: send one ``ledger.update`` per open entry (Req 14.15)."""
        entries = await self.unresolved_for_hydration()
        for entry in entries:
            await _call(send, entry)
        return len(entries)

    async def create_from_voice(
        self,
        *,
        transcript: str,
        contains_pin_memo: float,
        message_id: UUID | None,
        proposal_id: UUID | None,
        bluf_headline: str,
        csp_ref: str | None,
        defer_reason: DeferReason | str | None = DeferReason.USER_PIN,
    ) -> LedgerEntry | ExistingEntry:
        """Create an entry from a voice turn; keep the Transcript when the memo Score is 0.70+ (Req 14.8)."""
        return await self.create(
            message_id=message_id,
            proposal_id=proposal_id,
            bluf_headline=bluf_headline,
            csp_ref=csp_ref,
            defer_reason=defer_reason,
            voice_note_transcript=memo_transcript(transcript, contains_pin_memo),
        )

    async def on_user_turn(
        self, turn_text: str, scorer: SupersessionScorer | None = None
    ) -> list[LedgerEntry]:
        """Per-user-turn trigger for Req 14.9; ``scorer`` defaults to the Jev call site."""
        if scorer is None:
            from capme.ledger.jev import score_supersession

            scorer = score_supersession
        return await self.supersede_by_turn(turn_text, scorer)

    async def supersede_by_turn(self, turn_text: str, scorer: SupersessionScorer) -> list[LedgerEntry]:
        """Mark open entries SUPERSEDED when ``pin_superseded_by_turn`` is 0.90 or higher (Req 14.9).

        Entries are scored in batches of 16 per Jev call.
        """
        open_entries = await self.unresolved_for_hydration()
        changed: list[LedgerEntry] = []
        for start in range(0, len(open_entries), SUPERSEDE_BATCH_SIZE):
            batch = open_entries[start : start + SUPERSEDE_BATCH_SIZE]
            scores = await scorer(turn_text, batch)
            for entry in batch:
                if scores.get(entry.entry_id, 0.0) >= SUPERSEDED_THRESHOLD:
                    result = await self.transition(entry.entry_id, LedgerStatus.SUPERSEDED)
                    if isinstance(result, LedgerEntry):
                        changed.append(result)
        return changed
