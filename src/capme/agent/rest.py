"""REST routes the desktop reads (Wave 4 wiring; Req 12.4, 18.2, 26.4; W9).

* ``GET /api/projects/{id}/sources``: stored sources and the files skipped by the last scan.
* ``GET /api/projects/{id}/budgets``: used and limit per budget key, for the local date.
* ``GET /api/projects/{id}/metrics``: p50 and p95 of the per-turn metrics, per backend (Req 22.2).
* ``GET /api/agent/sessions/{sid}/views/{template_id}``: a View_Document filled from L3. It uses
  ``build_view_document`` unchanged; the sync router in ``capme.views.routes`` cannot read L3.
* ``GET /api/agent/capabilities``: the backend capabilities (Req 2.8), null when unknown.

Reads need only the bearer token the middleware enforces. There is no route for resolving an
Ungated_Action: ``ledger.resolve`` on the Wire_Protocol does it. The routes read the agent stack
at request time (it exists only after startup) and answer 503 ``AGENT_DISABLED`` without one.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from fastapi import APIRouter, HTTPException

from capme.agent.metrics import project_metrics
from capme.agent.projects import ProjectNotFound
from capme.agent.session_state import load_session_state
from capme.views.routes import build_view_document
from capme.views.validate import load_template

BUDGET_LABELS: dict[str, str] = {
    "kiro_credits_per_day": "Kiro credits per day",
    "muse_tokens_per_day": "Muse tokens per day",
}


def build_agent_rest_router(get_stack: Callable[[], Any]) -> APIRouter:
    router = APIRouter()

    def stack() -> Any:
        found = get_stack()
        if found is None:
            raise HTTPException(status_code=503, detail="AGENT_DISABLED")
        return found

    async def project_of(project_id: str) -> Any:
        try:
            return await stack().projects.get(UUID(project_id))
        except (ValueError, ProjectNotFound) as exc:
            raise HTTPException(status_code=404, detail="unknown project") from exc

    @router.get("/api/projects/{project_id}/sources")
    async def sources(project_id: str) -> dict[str, Any]:
        project = await project_of(project_id)
        store = stack().sources_for(project)
        titles = await store.load_titles()
        items = []
        for title in sorted(titles):
            record = await store.resolve(title)
            if record is not None:
                items.append(
                    {"source_id": record.source_id, "title": record.title, "byte_length": record.byte_length}
                )
        skipped = [{"path": s.path, "reason": s.reason} for s in await store.skips()]
        return {"sources": items, "skipped": skipped}

    @router.get("/api/projects/{project_id}/budgets")
    async def budgets(project_id: str) -> dict[str, Any]:
        project = await project_of(project_id)
        guard = stack().budget
        keys = list(BUDGET_LABELS)
        keys += [k for k in project.budgets if k not in BUDGET_LABELS]
        rows = []
        for key in keys:
            limit = guard.limit_for(key, project)
            rows.append(
                {
                    "key": key,
                    "label": BUDGET_LABELS.get(key, key),
                    "used": guard.usage_today(str(project.project_id), key),
                    "limit": limit,
                }
            )
        return {"budgets": rows}

    @router.get("/api/agent/sessions/{sid}/views/{template_id}")
    async def view(sid: str, template_id: str) -> dict[str, Any]:
        state = await load_session_state(stack().l3, sid)
        if state is None:
            raise HTTPException(status_code=404, detail="unknown session")
        template = load_template(template_id)
        if template is None:
            raise HTTPException(status_code=404, detail="unknown view template")
        document, _ = build_view_document(template, state)
        return document.model_dump(mode="json", by_alias=True)

    @router.get("/api/projects/{project_id}/metrics")
    async def metrics(project_id: str) -> dict[str, Any]:
        project = await project_of(project_id)
        return await project_metrics(stack().l3, str(project.project_id))

    @router.get("/api/agent/capabilities")
    async def capabilities() -> dict[str, Any]:
        return {"capabilities": await stack().wire.capabilities()}

    return router
