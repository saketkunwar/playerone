"""FastAPI application factory (design ``app.py``; Req 3.2, 5.1, 22.3, 23.1-23.3).

``create_app`` is what ``capme.main`` runs (``capme.app:create_app``, ``factory=True``). The
returned ASGI app is the FastAPI app wrapped in ``BearerAuthMiddleware``, so a missing or invalid
token is rejected with HTTP 401 before routing, for REST and for the WebSocket upgrade. The
token is the browser subprotocol ``capme.bearer.<token>`` or an ``Authorization`` header.

The Vite build in ``CAPME_STATIC_DIR`` is served at ``/`` and ``text.input`` runs the CSP
pipeline (``capme.textslice``). Not here yet: SmallWebRTC signalling, the CSP pipeline, and the
startup warm-ups. Later tasks add them to this factory.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp

from capme.agent.projects import ProjectService, ProjectStore, build_projects_router
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.ledger.ledger import ContinuityLedger
from capme.ledger.wiring import attach_ledger_to_bridge
from capme.config import ConfigError, Settings, load_settings
from capme.llm.provider import LLMProvider, get_provider
from capme.rest import build_rest_router
from capme.security.auth import WS_SUBPROTOCOL_PREFIX, BearerAuthMiddleware
from capme.sessions import Clock, SessionManager
from capme.sources.store import LocalFileSourceStore
from capme.textslice import TextSlice, attach_text_slice
from capme.voicewiring import VoiceTurns

log = logging.getLogger(__name__)

DEFAULT_L3_PATH = "data/capme_l3.db"
DEFAULT_STATIC_DIR = "src/desktop/dist"  # override with CAPME_STATIC_DIR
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
    text_slice: TextSlice | None = None
    voice: VoiceTurns | None = None
    projects: ProjectService | None = None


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
    provider: LLMProvider | None = None,
    static_dir: str | Path | None = None,
    source_store: LocalFileSourceStore | None = None,
) -> AppParts:
    """Build the app. ``tick_interval_s=None`` disables the background maintenance loop."""
    cfg = settings if settings is not None else load_settings()
    sessions = SessionManager(idle_s=cfg.session_idle_s, clock=clock)
    journal = Journal(l3_path)
    bridge = CapmeBridge(journal=journal, sessions=sessions)
    ledger = ContinuityLedger(l3_path)
    attach_ledger_to_bridge(ledger, bridge)
    text_slice: TextSlice | None = None
    voice: VoiceTurns | None = None
    try:
        llm = provider if provider is not None else get_provider(cfg)
    except ConfigError:
        log.warning("no LLM provider configured; text.input is not handled")
        llm = None
    if llm is not None:
        voice = VoiceTurns(bridge, cfg)
        text_slice = attach_text_slice(
            bridge, sessions, llm, ledger=ledger, voice=voice, source_store=source_store
        )
    # Registered after the voice wiring: its connect hook awaits a store read, which must not
    # delay binding the audio client's resolver.
    project_store = ProjectStore(l3_path)
    project_service = ProjectService(project_store, bridge)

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
        if source_store is not None:
            await source_store.load_titles()
        task = asyncio.create_task(maintenance()) if tick_interval_s is not None else None
        try:
            yield
        finally:
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            if text_slice is not None:
                await text_slice.aclose()
            await project_store.close()
            await ledger.close()
            await journal.close()

    app = FastAPI(title="CAPME", lifespan=lifespan)
    app.include_router(build_rest_router(bridge))
    app.include_router(build_projects_router(project_service))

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

    # Mounted last so /api and /ws win. Only / , /index.html and /assets are auth-exempt.
    static = Path(static_dir if static_dir is not None else os.environ.get("CAPME_STATIC_DIR", DEFAULT_STATIC_DIR))
    if (static / "index.html").is_file():
        app.mount("/", StaticFiles(directory=static, html=True), name="desktop")

    return AppParts(
        asgi=BearerAuthMiddleware(app, cfg.bearer_token),
        fastapi=app,
        bridge=bridge,
        sessions=sessions,
        journal=journal,
        settings=cfg,
        text_slice=text_slice,
        voice=voice,
        projects=project_service,
    )


def create_app(
    settings: Settings | None = None,
    *,
    l3_path: str | Path = DEFAULT_L3_PATH,
    clock: Clock = time.monotonic,
    tick_interval_s: float | None = DEFAULT_TICK_INTERVAL_S,
    provider: LLMProvider | None = None,
    static_dir: str | Path | None = None,
    source_store: LocalFileSourceStore | None = None,
) -> ASGIApp:
    """uvicorn factory entry point (``capme.app:create_app``)."""
    return build_app(
        settings,
        l3_path=l3_path,
        clock=clock,
        tick_interval_s=tick_interval_s,
        provider=provider,
        static_dir=static_dir,
        source_store=source_store,
    ).asgi
