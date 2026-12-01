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
from typing import Any, Literal
from uuid import UUID

from fastapi import FastAPI, WebSocket
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp

from capme.agent.kiro_models import build_models_router
from capme.agent.rest import build_agent_rest_router
from capme.agent.gateway import AgentGateway
from capme.agent.projects import Host, ProjectService, ProjectStore, build_projects_router
from capme.agent.recovery import RecoveryService, graceful_shutdown
from capme.agent.stack import AgentStack, build_agent_stack
from capme.audit.rest import build_audit_router
from capme.doctor import DoctorEnv, build_doctor_router
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.memory.l3 import L3Store
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.ledger.ledger import ContinuityLedger
from capme.ledger.wiring import attach_ledger_to_bridge
from capme.config import (
    DEFAULT_L3_PATH,
    ConfigError,
    FrontendConfig,
    Settings,
    frontend_config_path,
    load_frontend_config,
    load_settings,
)
from capme.llm.provider import LLMProvider, get_provider
from capme.rest import build_rest_router
from capme.security.auth import WS_SUBPROTOCOL_PREFIX, BearerAuthMiddleware
from capme.sessions import Clock, SessionManager
from capme.sources.store import LocalFileSourceStore
from capme.views.narrative import NarrativeEngine
from capme.views.narrative_env import StackNarrativeEnv
from capme.views.project_records import LazyBudget, LazyReportStore, build_report_source
from capme.views.report import build_reports_router
from capme.textslice import TextSlice, attach_text_slice
from capme.voicewiring import VoiceTurns

log = logging.getLogger(__name__)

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


def _frontend_from(path: Path) -> FrontendConfig:
    try:
        return load_frontend_config(path)
    except ConfigError:
        log.warning("invalid frontend config %s; using defaults", path, exc_info=True)
        return FrontendConfig()


def _muse_auth_file(cfg: Settings, l3_path: str | Path, frontend: FrontendConfig | None) -> str | None:
    """``[muse].auth_file`` for the Muse provider (Req 5.4); None when the provider is not Muse."""
    if (cfg.llm_provider or "").strip().lower() != "muse":
        return None
    if frontend is None:
        frontend = _frontend_from(frontend_config_path(l3_path))
    return frontend.muse.auth_file


def build_app(
    settings: Settings | None = None,
    *,
    l3_path: str | Path = DEFAULT_L3_PATH,
    clock: Clock = time.monotonic,
    tick_interval_s: float | None = DEFAULT_TICK_INTERVAL_S,
    provider: LLMProvider | None = None,
    static_dir: str | Path | None = None,
    source_store: LocalFileSourceStore | None = None,
    agent_gateway: AgentGateway | None = None,
    agent_enabled: bool = False,
    frontend: FrontendConfig | None = None,
    jev_enabled: bool = False,
) -> AppParts:
    """Build the app. ``tick_interval_s=None`` disables the background maintenance loop.

    ``agent_gateway`` is a gateway built by the caller: the lifespan runs the startup sweep and
    the graceful shutdown for it. ``agent_enabled`` builds the whole agent stack in the lifespan
    instead (capme.agent.stack): gateway, Permission_Bridge, Budget_Guard, Recovery and the
    engine gate wiring. ``create_app`` turns it on. ``frontend`` holds the ``[agent]`` and
    ``[budgets]`` sections; without it they are read from ``config/capme.toml`` next to ``data/``
    (defaults when the file is missing or invalid). ``jev_enabled`` installs the Jev_Classifier (``tev1``
    through Ollama) for every call site and warms it up in the background; without it every call site answers
    its safe default (so every proposal is HIGH_CRITICAL). ``create_app`` turns it on.
    """
    cfg = settings if settings is not None else load_settings()
    sessions = SessionManager(idle_s=cfg.session_idle_s, clock=clock)
    journal = Journal(l3_path)
    bridge = CapmeBridge(journal=journal, sessions=sessions)
    ledger = ContinuityLedger(l3_path)
    attach_ledger_to_bridge(ledger, bridge)
    text_slice: TextSlice | None = None
    voice: VoiceTurns | None = None
    try:
        llm = provider if provider is not None else get_provider(cfg, _muse_auth_file(cfg, l3_path, frontend))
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
    desk: DeskHitl | None = text_slice.desk if text_slice is not None else None
    if desk is None and agent_enabled:
        desk = attach_desk_hitl(bridge, ledger)  # the agent's approvals need the desk handlers
    agent_stack: list[AgentStack] = []

    async def maintenance() -> None:
        assert tick_interval_s is not None
        while True:
            await asyncio.sleep(tick_interval_s)
            try:
                await bridge.tick()
            except Exception:
                log.exception("bridge maintenance tick failed")
            for stack in agent_stack:
                try:
                    await stack.tick()
                except Exception:
                    log.exception("agent maintenance tick failed")

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if source_store is not None:
            await source_store.load_titles()
        recovery_db: L3Store | None = None
        recovery: RecoveryService | None = None
        gateway = agent_gateway
        if agent_gateway is not None or (agent_enabled and desk is not None):
            recovery_db = await L3Store.open(Path(l3_path))
            if gateway is None:
                assert desk is not None
                data_dir = Path(l3_path).resolve().parent
                fe = frontend if frontend is not None else _frontend_from(data_dir.parent / "config" / "capme.toml")
                stack = await build_agent_stack(
                    l3=recovery_db,
                    bridge=bridge,
                    ledger=ledger,
                    desk=desk,
                    projects=project_store,
                    host=Host(
                        home=Path.home(),
                        data_dir=data_dir,
                        config_file=data_dir.parent / "config" / "capme.toml",
                        secrets_file=Path(cfg.secrets_file).expanduser().resolve(),
                    ),
                    data_dir=data_dir,
                    presenter_provider=llm,
                    presenter_setting=fe.agent.presenter,
                    kiro_bin=fe.agent.kiro_bin,
                    on_ungated=fe.agent.on_ungated,
                    max_agent_processes=fe.limits.max_agent_processes,
                    on_release=voice.on_agent_release if voice is not None else None,
                    confirmations=voice.confirmations if voice is not None else None,
                    budgets={
                        key: float(value)
                        for key, value in (
                            ("kiro_credits_per_day", fe.budgets.kiro_credits_per_day),
                            ("muse_tokens_per_day", fe.budgets.muse_tokens_per_day),
                        )
                        if value != "unlimited"
                    },
                )
                agent_stack.append(stack)
                _.state.agent_stack = stack
                gateway = stack.gateway
                recovery = stack.recovery
            else:
                recovery = RecoveryService(recovery_db)
            # Startup sweep (Req 19.3) runs before any session is served.
            await recovery.startup_sweep()
        task = asyncio.create_task(maintenance()) if tick_interval_s is not None else None
        jev_client = None
        if jev_enabled:
            from capme.jev import callsites
            from capme.jev.ollama import client_from_settings

            jev_client = client_from_settings(cfg)
            callsites.configure(jev_client, cfg.env)
            jev_client.start()
        try:
            yield
        finally:
            if jev_client is not None:
                from capme.jev import callsites

                callsites.configure(None, cfg.env)
                await jev_client.aclose()
            if gateway is not None:
                try:
                    await graceful_shutdown(gateway, recovery)  # Req 19.4
                except Exception:
                    log.exception("agent gateway shutdown failed")
            for stack in agent_stack:
                await stack.aclose()
            if recovery_db is not None:
                await recovery_db.close()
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
    app.include_router(
        build_agent_rest_router(lambda: agent_stack[0] if agent_stack else None)
    )
    # Hydration, audit navigation, export and deletion (design A16, Req 17).
    app.include_router(
        build_audit_router(
            lambda: agent_stack[0] if agent_stack else None,
            Path(l3_path).resolve().parent / "exports",
        )
    )
    app.include_router(build_models_router(lambda: _frontend_from(Path(l3_path).resolve().parent.parent / "config" / "capme.toml").agent.kiro_bin if frontend is None else frontend.agent.kiro_bin))
    # Doctor (design A22, Req 22.4): read at request time, so the config file is current.
    async def doctor_env() -> DoctorEnv:
        data_dir = Path(l3_path).resolve().parent
        fe = frontend if frontend is not None else _frontend_from(data_dir.parent / "config" / "capme.toml")

        async def list_projects() -> list[Any]:
            return await project_store.list()

        return DoctorEnv(cfg, fe, data_dir, os.environ, list_projects)

    app.include_router(build_doctor_router(doctor_env))
    # Catch-up report (design A27, Req 27): records come from L3; the Arranger uses the Presenter's provider.
    report_budget = LazyBudget(lambda: agent_stack[0] if agent_stack else None)
    narrative = NarrativeEngine(
        llm, StackNarrativeEnv(lambda: agent_stack[0] if agent_stack else None), budget=report_budget
    )
    app.include_router(
        build_reports_router(
            build_report_source(l3_path),
            store=LazyReportStore(l3_path),
            provider=llm,
            budget=report_budget,
            narrate=narrative.narrate,
        )
    )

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
    agent_enabled: bool = True,
    frontend: FrontendConfig | None = None,
    jev_enabled: bool = True,
) -> ASGIApp:
    """uvicorn factory entry point (``capme.app:create_app``). The agent stack is on by default."""
    return build_app(
        settings,
        l3_path=l3_path,
        clock=clock,
        tick_interval_s=tick_interval_s,
        provider=provider,
        static_dir=static_dir,
        source_store=source_store,
        agent_enabled=agent_enabled,
        frontend=frontend,
        jev_enabled=jev_enabled,
    ).asgi
