"""Wave 4 wiring, 1.4: sources, budgets, View_Document and capabilities routes."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI

from capme.agent.models import AgentEventKind
from capme.agent.rest import build_agent_rest_router

from agent_wire_env import Rig, rig  # noqa: F401
from test_agent_wiring_orchestrator_unit import FakeBackend, emit, end, tool

pytestmark = pytest.mark.asyncio


def client(stack: Any) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(build_agent_rest_router(lambda: stack))
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


async def test_without_a_stack_every_route_is_503() -> None:
    async with client(None) as http:
        for path in ("/api/agent/capabilities", f"/api/projects/{uuid4()}/sources"):
            r = await http.get(path)
            assert r.status_code == 503 and r.json()["detail"] == "AGENT_DISABLED"


async def test_sources_and_skips(rig: Rig) -> None:
    store = rig.stack.sources_for(rig.project)
    await store.register("notes/a.md", "hello world")
    async with client(rig.stack) as http:
        r = await http.get(f"/api/projects/{rig.project.project_id}/sources")
        assert r.status_code == 200
        body = r.json()
        assert [s["title"] for s in body["sources"]] == ["notes/a.md"]
        assert body["sources"][0]["byte_length"] == 11
        assert body["skipped"] == []
        assert (await http.get(f"/api/projects/{uuid4()}/sources")).status_code == 404
        assert (await http.get("/api/projects/not-a-uuid/sources")).status_code == 404


async def test_skipped_files_show_their_reason(rig: Rig) -> None:
    from capme.sources.store import SkipRecord

    store = rig.stack.sources_for(rig.project)
    await store.save_scan({}, [SkipRecord("big.bin", "TOO_LARGE")])
    async with client(rig.stack) as http:
        body = (await http.get(f"/api/projects/{rig.project.project_id}/sources")).json()
    assert body["skipped"] == [{"path": "big.bin", "reason": "TOO_LARGE"}]


async def test_budgets_used_and_limit(rig: Rig) -> None:
    from capme.agent.projects import ProjectPatch

    project = await rig.store.edit(rig.project.project_id, ProjectPatch(budgets={"kiro_credits_per_day": 10}))
    rig.stack.budget.record_usage(str(project.project_id), "KIRO_CREDITS", 3, project=project)
    async with client(rig.stack) as http:
        r = await http.get(f"/api/projects/{project.project_id}/budgets")
    rows = {b["key"]: b for b in r.json()["budgets"]}
    assert rows["kiro_credits_per_day"]["used"] == 3 and rows["kiro_credits_per_day"]["limit"] == 10
    assert rows["muse_tokens_per_day"]["limit"] is None and rows["muse_tokens_per_day"]["used"] == 0


async def test_view_document_is_filled_from_l3_and_unknowns_are_404(rig: Rig) -> None:
    c = await rig.connect()
    sid = await rig.start(c)

    async def edit(be: FakeBackend, sink: Any, text: str) -> None:
        (rig.root / "f.txt").write_text("x")
        await tool(sink, "t1", "edit", "completed", {"path": "f.txt"})
        await end(sink)

    rig.backend.behaviours.append(edit)
    await rig.send(c, "agent.prompt", {"agent_session_id": sid, "text": "go", "input": "TEXT"})
    await rig.idle(sid)
    async with client(rig.stack) as http:
        assert (await http.get(f"/api/agent/sessions/{uuid4()}/views/session_summary")).status_code == 404
        assert (await http.get(f"/api/agent/sessions/{sid}/views/nope-nope")).status_code == 404
        r = await http.get(f"/api/agent/sessions/{sid}/views/session_summary")
    assert r.status_code == 200
    data = r.json()["data"]
    assert data["session.files_changed"]["value"]["files"][0]["path"] == "f.txt"
    tiles = data["session.facts_tiles"]["value"]["tiles"]
    assert {t["label"]: t["value"] for t in tiles}["Files changed"] == 1


async def test_capabilities_route(rig: Rig) -> None:
    async with client(rig.stack) as http:
        r = await http.get("/api/agent/capabilities")
    assert r.json()["capabilities"]["modes"] is True


_ = (AgentEventKind, emit)
