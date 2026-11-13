"""``GET /api/agent/sessions/{sid}/views/{template_id}`` (design A26; Req 26.4)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException

from capme.views.catalog import build_session_catalog
from capme.views.spec import ViewData, ViewDocument, canonical_data_sha256
from capme.views.validate import load_template, spec_or_default

StateProvider = Callable[[str], Mapping[str, Any] | None]


def build_view_document(template: Any, state: Mapping[str, Any]) -> tuple[ViewDocument, str | None]:
    """Validate the template, resolve every binding and hash the data. Returns the reason on fallback."""
    catalog = build_session_catalog(state)
    spec, reason = spec_or_default(template, catalog)
    data: dict[str, ViewData | None] = {}
    stack = [spec.root]
    while stack:
        node = stack.pop()
        if node.bind is not None:
            entry = catalog.get(node.bind)
            data[node.bind] = None if entry is None else ViewData.model_validate(entry)
        stack.extend(node.children)
    data = dict(sorted(data.items()))
    document = ViewDocument(
        spec=spec,
        data=data,
        data_sha256=canonical_data_sha256(data),
        computed_at=datetime.now(UTC),
    )
    return document, reason


def build_views_router(state_provider: StateProvider) -> APIRouter:
    router = APIRouter(prefix="/api/agent/sessions")

    @router.get("/{sid}/views/{template_id}")
    def get_view(sid: str, template_id: str) -> dict[str, Any]:
        state = state_provider(sid)
        if state is None:
            raise HTTPException(status_code=404, detail="unknown session")
        template = load_template(template_id)
        if template is None:
            raise HTTPException(status_code=404, detail="unknown view template")
        document, _ = build_view_document(template, state)
        return document.model_dump(mode="json", by_alias=True)

    return router
