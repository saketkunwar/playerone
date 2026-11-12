"""Task 8.2 gap tests: archive over REST hides the project from Android (Req 1.7)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from fastapi import FastAPI

from capme.agent.projects import ProjectService, ProjectStore, build_projects_router
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from tests.unit.python.test_projects_store_rest_unit import FakeWs, _http

HDR = "X-Capme-Client-Id"


def test_rest_archive_closes_sessions_and_hides_from_android(tmp_path: Path) -> None:
    root = tmp_path / "r"
    root.mkdir()

    async def go() -> None:
        journal = Journal(tmp_path / "l3.db")
        bridge = CapmeBridge(journal=journal)
        store = ProjectStore(tmp_path / "l3.db")
        service = ProjectService(store, bridge)
        app = FastAPI()
        app.include_router(build_projects_router(service))
        closed: list[UUID] = []

        async def hook(pid: UUID) -> None:
            closed.append(pid)

        store.archive_hooks.append(hook)
        dws, aws = FakeWs(), FakeWs()
        desk, andr = uuid4(), uuid4()
        await bridge.on_connect(dws, desk, "desktop")
        await bridge.on_connect(aws, andr, "android")
        try:
            async with _http(app) as http:
                h = {HDR: str(desk)}
                made = await http.post("/api/projects", json={"name": "p", "root": str(root)}, headers=h)
                pid = made.json()["project_id"]
                assert [p["name"] for p in aws.lists()[-1]] == ["p"]
                # invalid body maps to 422 and changes nothing
                assert (await http.post("/api/projects", json={"name": "", "root": str(root)}, headers=h)).status_code == 422
                r = await http.post(f"/api/projects/{pid}/archive", headers=h)
                assert r.status_code == 200 and closed == [UUID(pid)]
                assert aws.lists()[-1] == []
                assert [p["name"] for p in dws.lists()[-1]] == ["p"]
                assert (await store.get(UUID(pid))).name == "p"
        finally:
            await store.close()
            await journal.close()

    asyncio.run(go())


_ = Any
