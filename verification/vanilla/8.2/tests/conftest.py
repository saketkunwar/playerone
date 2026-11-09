"""Fixtures for the vanilla 8.2 suite. Every database lives under pytest's tmp_path."""
from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge, ClientConnection

from helpers import Clock, FakeWS


@pytest.hookimpl(tryfirst=True)
def pytest_configure(config: pytest.Config) -> None:
    """No ini file is allowed for this suite, so switch pytest-asyncio to auto mode here."""
    config.option.asyncio_mode = "auto"


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "data" / "capme_l3.db"


@pytest_asyncio.fixture
async def journal(db_path: Path, clock: Clock) -> AsyncIterator[Journal]:
    j = Journal(db_path, clock=clock)
    yield j
    await j.close()


@pytest_asyncio.fixture
async def bridge(journal: Journal) -> CapmeBridge:
    return CapmeBridge(journal=journal)


@pytest.fixture
def make_ws() -> Callable[..., FakeWS]:
    return FakeWS


@pytest_asyncio.fixture
async def connect(bridge: CapmeBridge) -> Callable[..., object]:
    """Connect a client and return ``(conn, ws)``."""

    async def _connect(
        client_type: str = "desktop",
        client_id: UUID | None = None,
        ws: FakeWS | None = None,
    ) -> tuple[ClientConnection, FakeWS]:
        ws = ws or FakeWS()
        cid = client_id or uuid4()
        await bridge.on_connect(ws, cid, client_type)
        return bridge._connections[cid], ws

    return _connect
