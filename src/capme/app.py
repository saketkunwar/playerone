"""FastAPI application factory (design ``app.py``; Req 3.2, 5.1, 22.3, 23.1-23.3).

``create_app`` is what ``capme.main`` runs (``capme.app:create_app``, ``factory=True``). The
returned ASGI app is the FastAPI app wrapped in ``BearerAuthMiddleware``, so a missing or invalid
token is rejected with HTTP 401 before routing, for REST and for the WebSocket upgrade. The
token is the browser subprotocol ``capme.bearer.<token>`` or an ``Authorization`` header.

Not here yet: static Desktop_Client assets, SmallWebRTC signalling, the CSP pipeline, and the
startup warm-ups. Later tasks add them to this factory.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, WebSocket
from starlette.types import ASGIApp

from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.config import Settings, load_settings
from capme.rest import build_rest_router
from capme.security.auth import WS_SUBPROTOCOL_PREFIX, BearerAuthMiddleware
from capme.sessions import Clock, SessionManager

log = logging.getLogger(__name__)

DEFAULT_L3_PATH = "data/capme_l3.db"
DEFAULT_TICK_INTERVAL_S = 0.25  # well inside the 500 ms budget of Req 5.3, 5.13


@dataclass(frozen=True)
class AppParts:
    """The built application and the objects tests and later tasks need to reach."""

    asgi: ASGIApp  # FastAPI wrapped in BearerAuthMiddleware: what uvicorn serves
    fastapi: FastAPI
    bridge: CapmeBridge
    sessions: SessionManager
    journal: Journal
    settings: Settings


def _chosen_subprotocol(ws: WebSocket) -> str | None:
    """Echo the bearer subprotocol the browser offered; a browser requires the server to select one."""
    for offered in ws.scope.get("subprotocols", []):
        if offered.startswith(WS_SUBPROTOCOL_PREFIX):
            return str(offered)
    return None


def build_app(
    settings: Settings | None = None,
    *,
    l3_path: str | Path = DEFAULT_L3_PATH,
    clock: Clock = time.monotonic,
    tick_interval_s: float | None = DEFAULT_TICK_INTERVAL_S,
) -> AppParts:
    """Build the app. ``tick_interval_s=None`` disables the background maintenance loop."""
    cfg = settings if settings is not None else load_settings()
    sessions = SessionManager(idle_s=cfg.session_idle_s, clock=clock)
    journal = Journal(l3_path)
    bridge = CapmeBridge(journal=journal, sessions=sessions)

    async def maintenance() -> None:
        assert tick_interval_s is not None
        while True:
            await asyncio.sleep(tick_interval_s)
            try:
                await bridge.tick()
            except Exception:
                log.exception("bridge maintenance tick failed")

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(maintenance()) if tick_interval_s is not None else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            await journal.close()

    app = FastAPI(title="CAPME", lifespan=lifespan)
    app.include_router(build_rest_router(bridge))

    @app.websocket("/ws")
    async def ws_endpoint(
        ws: WebSocket, client_id: UUID, client_type: Literal["android", "desktop"]
    ) -> None:
        await ws.accept(subprotocol=_chosen_subprotocol(ws))
        conn = await bridge.on_connect(ws, client_id, client_type)
        try:
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                text = message.get("text")
                try:
                    if text is not None:
                        await bridge.on_text_frame(conn, text)
                    else:
                        await bridge.on_binary_frame(conn)
                except Exception:
                    log.exception("error handling a frame from client %s", client_id)
        finally:
            await bridge.on_disconnect(conn)

    return AppParts(
        asgi=BearerAuthMiddleware(app, cfg.bearer_token),
        fastapi=app,
        bridge=bridge,
        sessions=sessions,
        journal=journal,
        settings=cfg,
    )


def create_app(
    settings: Settings | None = None,
    *,
    l3_path: str | Path = DEFAULT_L3_PATH,
    clock: Clock = time.monotonic,
    tick_interval_s: float | None = DEFAULT_TICK_INTERVAL_S,
) -> ASGIApp:
    """uvicorn factory entry point (``capme.app:create_app``)."""
    return build_app(settings, l3_path=l3_path, clock=clock, tick_interval_s=tick_interval_s).asgi
