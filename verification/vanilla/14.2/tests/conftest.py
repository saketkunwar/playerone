"""Shared helpers for the vanilla Continuity_Ledger tests (task 14.2)."""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar
from uuid import UUID, uuid4

from capme.ledger.ledger import ContinuityLedger, DeferReason, ExistingEntry, LedgerEntry

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def new_ledger(path: Path, **kwargs: Any) -> ContinuityLedger:
    return ContinuityLedger(path / "capme_l3.db", **kwargs)


async def pin(
    ledger: ContinuityLedger,
    message_id: UUID | None = None,
    reason: DeferReason = DeferReason.USER_PIN,
    proposal_id: UUID | None = None,
    headline: str = "headline",
    **kwargs: Any,
) -> LedgerEntry:
    result = await ledger.create(
        message_id=message_id or uuid4(),
        proposal_id=proposal_id,
        bluf_headline=headline,
        csp_ref="csp-ref",
        defer_reason=reason,
        **kwargs,
    )
    assert isinstance(result, LedgerEntry)
    return result


def raw_sql(db_path: Path, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def is_existing(result: object) -> bool:
    return isinstance(result, ExistingEntry)


Callback = Callable[..., Any]
