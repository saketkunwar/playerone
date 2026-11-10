"""Concurrent first use of a path-based Continuity_Ledger opens exactly one L3Store (task 14.2)."""
from __future__ import annotations

import asyncio
from pathlib import Path
from uuid import uuid4

import pytest

from capme.ledger import ledger as ledger_module
from capme.ledger.ledger import ContinuityLedger, ExistingEntry, LedgerEntry
from capme.memory.l3 import L3Store


@pytest.mark.asyncio
async def test_concurrent_first_creates_for_one_message_make_one_entry(tmp_path: Path) -> None:
    ledger = ContinuityLedger(tmp_path / "l3.db")  # no initialize(): the first calls open the store
    message_id = uuid4()
    try:
        results = await asyncio.gather(
            *(
                ledger.create(
                    message_id=message_id,
                    proposal_id=None,
                    bluf_headline="h",
                    csp_ref="c",
                    defer_reason="USER_PIN",
                )
                for _ in range(8)
            )
        )
        assert sum(isinstance(r, LedgerEntry) for r in results) == 1
        assert sum(isinstance(r, ExistingEntry) for r in results) == 7
        assert len(await ledger.unresolved_for_hydration()) == 1
    finally:
        await ledger.close()


@pytest.mark.asyncio
async def test_concurrent_first_use_opens_one_store(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    opened: list[L3Store] = []
    real_open = L3Store.open.__func__  # type: ignore[attr-defined]

    async def counting_open(cls: type[L3Store], *args: object, **kwargs: object) -> L3Store:
        store: L3Store = await real_open(cls, *args, **kwargs)
        opened.append(store)
        return store

    monkeypatch.setattr(ledger_module.L3Store, "open", classmethod(counting_open))
    ledger = ContinuityLedger(tmp_path / "l3.db")
    try:
        await asyncio.gather(*(ledger.initialize() for _ in range(8)))
        assert len(opened) == 1
    finally:
        await ledger.close()


@pytest.mark.asyncio
async def test_reopen_after_close_still_works(tmp_path: Path) -> None:
    ledger = ContinuityLedger(tmp_path / "l3.db")
    await ledger.initialize()
    await ledger.close()
    await ledger.initialize()
    await ledger.close()
