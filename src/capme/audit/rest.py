"""REST routes for hydration, audit navigation, export and deletion (design A16; Req 17.1 to 17.7).

* ``GET /api/agent/sessions/{sid}/turns/{n}``: one stored turn (record lines, Work_Diff with entry hashes,
  decisions, CSP id). No model call.
* ``GET /api/agent/sessions/{sid}/audit``: the session's turns and ledger entries with their CSP ids.
* ``GET /api/csp/{message_id}``: the stored CSP, with ``spans`` carrying the snapshot ids.
* ``GET /api/sources/{source_id}/bytes?start&end``: bytes of a stored snapshot (UTF-8 text).
* ``POST /api/agent/sessions/{sid}/export``: writes the Audit_Bundle under ``data/exports`` and verifies it.
* ``GET /api/agent/exports/{name}``: downloads an exported zip.
* ``DELETE /api/agent/sessions/{sid}``: deletes the session's records, then the unreferenced snapshots.

All need only the bearer token the middleware enforces. They answer 503 ``AGENT_DISABLED`` without an agent stack.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse

from capme.agent.sessions import GatewayNotice
from capme.audit import session as audit
from capme.audit.export import ExportError
from capme.audit.verify import verify_bundle
from capme.sources.store import LocalFileSourceStore
from capme.views.narrative_env import REPORT_SESSION_PREFIX

_HEX = re.compile(r"^[0-9a-f]{64}$")
_NAME = re.compile(r"^[A-Za-z0-9._-]+\.zip$")
MAX_BYTES = 4 << 20


def build_audit_router(get_stack: Callable[[], Any], exports_dir: Path) -> APIRouter:
    router = APIRouter()

    def stack() -> Any:
        found = get_stack()
        if found is None:
            raise HTTPException(status_code=503, detail="AGENT_DISABLED")
        return found

    async def store_of_session(sid: str) -> LocalFileSourceStore | None:
        record = await stack().l3.fetchone(
            "SELECT project_id FROM agent_sessions WHERE agent_session_id = ?", (sid,)
        )
        if record is None:
            return None
        try:
            project = await stack().projects.get(UUID(str(record[0])))
        except Exception:
            return None
        found: LocalFileSourceStore = stack().sources_for(project)
        return found

    async def store_of_message(message_id: str) -> LocalFileSourceStore | None:
        row = await stack().l3.fetchone(
            "SELECT agent_session_id FROM turn_records WHERE presenter_message_id = ? LIMIT 1", (message_id,)
        )
        if row is not None:
            return await store_of_session(str(row[0]))
        # A catch-up narrative belongs to a Project window, not to a session (design A28).
        report = await stack().l3.fetchone("SELECT session_id FROM csp_history WHERE message_id = ?", (message_id,))
        if report is None or not str(report[0]).startswith(REPORT_SESSION_PREFIX):
            return None
        try:
            project = await stack().projects.get(UUID(str(report[0])[len(REPORT_SESSION_PREFIX):]))
        except Exception:
            return None
        found: LocalFileSourceStore = stack().sources_for(project)
        return found

    @router.get("/api/agent/sessions/{sid}/turns/{turn}")
    async def turn(sid: str, turn: int) -> dict[str, Any]:
        detail = await audit.turn_detail(stack().l3, await store_of_session(sid), sid, turn)
        if detail is None:
            raise HTTPException(status_code=404, detail="unknown turn")
        return detail

    @router.get("/api/agent/sessions/{sid}/checks/{check_run_id}")
    async def check_run(sid: str, check_run_id: str) -> dict[str, Any]:
        found = await audit.check_run_detail(stack().l3, await store_of_session(sid), sid, check_run_id)
        if found is None:
            raise HTTPException(status_code=404, detail="unknown check run")
        return found

    @router.get("/api/agent/sessions/{sid}/audit")
    async def index(sid: str) -> dict[str, Any]:
        found = await audit.audit_index(stack().l3, sid)
        if found is None:
            raise HTTPException(status_code=404, detail="unknown session")
        return found

    @router.get("/api/csp/{message_id}")
    async def csp(message_id: str) -> dict[str, Any]:
        found = await audit.csp_for_audit(stack().l3, message_id, store_of_message)
        if found is None:
            raise HTTPException(status_code=404, detail="unknown CSP")
        return found

    @router.get("/api/sources/{source_id}/bytes")
    async def source_bytes(source_id: str, start: int = 0, end: int | None = None) -> Response:
        if not _HEX.match(source_id):
            raise HTTPException(status_code=404, detail="unknown source")
        for project in await stack().projects.list():
            store: LocalFileSourceStore = stack().sources_for(project)
            path = store.snapshot_dir / source_id
            if not path.is_file():
                continue
            size = path.stat().st_size
            stop = size if end is None else end
            if not 0 <= start <= stop <= size or stop - start > MAX_BYTES:
                raise HTTPException(status_code=416, detail="range outside the snapshot")
            data = await store.read_bytes(source_id, start, stop)
            return Response(content=data, media_type="text/plain; charset=utf-8")
        raise HTTPException(status_code=404, detail="unknown source")

    @router.post("/api/agent/sessions/{sid}/export")
    async def export(sid: str) -> dict[str, Any]:
        store = await store_of_session(sid)
        try:
            bundle = await audit.export_agent_session(stack().l3, store, sid, exports_dir)
        except audit.UnknownSession as exc:
            raise HTTPException(status_code=404, detail="unknown session") from exc
        except ExportError as exc:
            raise HTTPException(status_code=409, detail=f"EXPORT_ABORTED: {exc}") from exc
        failures = await asyncio.to_thread(verify_bundle, bundle)
        return {
            "agent_session_id": sid,
            "bundle": bundle.name,
            "zip": bundle.name + ".zip",
            "download": f"/api/agent/exports/{bundle.name}.zip",
            "verified": not failures,
            "failures": failures,
        }

    @router.get("/api/agent/exports/{name}")
    async def download(name: str) -> FileResponse:
        path = exports_dir / name
        if not _NAME.match(name) or not path.is_file():
            raise HTTPException(status_code=404, detail="unknown export")
        return FileResponse(path, media_type="application/zip", filename=name)

    @router.delete("/api/agent/sessions/{sid}")
    async def delete(sid: str) -> dict[str, Any]:
        st = stack()
        if not await audit.session_exists(st.l3, sid):
            raise HTTPException(status_code=404, detail="unknown session")
        store = await store_of_session(sid)
        candidates = await audit.session_source_ids(st.l3, sid)
        try:
            await st.gateway.delete_session(sid)
        except GatewayNotice:
            pass  # no live runtime after a restart: the rows are removed below
        await audit.purge_session_rows(st.l3, sid)
        removed = await store.forget_session(sid, candidates) if store is not None else []
        return {"agent_session_id": sid, "deleted": True, "snapshots_removed": removed}

    return router
