"""Task 8.2 (capme-agent-frontend): Projects store, REST gating, project.list, archive.

Covers Req 1.1, 1.2, 1.6, 1.7 and 20.3 (Req 1.3, 1.4, 1.5, 1.8 and 20.4 are also touched).
"""
from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi import FastAPI

from capme.agent.projects import (
    CLIENT_ID_HEADER,
    Host,
    ProjectCreate,
    ProjectError,
    ProjectPatch,
    ProjectService,
    ProjectStore,
    build_projects_router,
    turn_snapshot,
)
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge


class FakeWs:
    def __init__(self) -> None:
        self.frames: list[dict[str, Any]] = []

    async def send_text(self, data: str) -> None:
        self.frames.append(json.loads(data))

    def lists(self) -> list[list[dict[str, Any]]]:
        return [f["payload"]["projects"] for f in self.frames if f["type"] == "project.list"]


def _dirs(tmp_path: Path, *names: str) -> list[str]:
    out = []
    for n in names:
        d = tmp_path / n
        d.mkdir()
        out.append(str(d))
    return out


def _run(tmp_path: Path, body: Callable[..., Awaitable[None]]) -> None:
    async def go() -> None:
        journal = Journal(tmp_path / "l3.db")
        bridge = CapmeBridge(journal=journal)
        store = ProjectStore(tmp_path / "l3.db")
        service = ProjectService(store, bridge)
        app = FastAPI()
        app.include_router(build_projects_router(service))
        try:
            await body(bridge, store, service, app)
        finally:
            await store.close()
            await journal.close()

    asyncio.run(go())


async def _connect(bridge: CapmeBridge, kind: str) -> tuple[UUID, FakeWs]:
    ws = FakeWs()
    cid = uuid4()
    await bridge.on_connect(ws, cid, kind)
    return cid, ws


def _http(app: FastAPI) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t")


def test_project_has_all_req_1_1_fields_and_defaults(tmp_path: Path) -> None:
    root, src = _dirs(tmp_path, "r", "s")

    async def body(bridge: CapmeBridge, store: ProjectStore, *_: Any) -> None:
        p = await store.create(
            ProjectCreate(name="a", root=root, source_folders=[{"path": src, "label": "docs"}])  # type: ignore[list-item]
        )
        assert p.project_id.version == 4
        dumped = p.model_dump()
        assert set(dumped) == {
            "project_id", "name", "root", "source_folders", "default_backend", "kiro_mode",
            "kiro_agent", "kiro_model",
            "kiro_effort", "trusted_tools", "critical_scopes", "check_commands",
            "diff_ignore", "budgets", "archived", "created_at", "updated_at",
            # autonomy fields (Req 25, task 18.3)
            "autonomy", "routine_commands", "hard_stop_commands", "unlisted_action", "on_ungated",
            "max_turn_min", "max_hold_min",
        }
        assert (p.kiro_mode, p.kiro_agent, p.kiro_model, p.kiro_effort, p.archived) == ("vibe", None, "qwen3-coder-next", "medium", False)
        assert p.default_backend == "KIRO_ACP"
        assert p.source_folders[0].label == "docs"

    _run(tmp_path, body)


def test_name_length_and_uniqueness_among_non_archived(tmp_path: Path) -> None:
    r1, r2, r3 = _dirs(tmp_path, "r1", "r2", "r3")

    async def body(bridge: CapmeBridge, store: ProjectStore, *_: Any) -> None:
        with pytest.raises(Exception):
            ProjectCreate(name="", root=r1)
        with pytest.raises(Exception):
            ProjectCreate(name="x" * 81, root=r1)
        ProjectCreate(name="x" * 80, root=r1)
        first = await store.create(ProjectCreate(name="same", root=r1))
        with pytest.raises(ProjectError):
            await store.create(ProjectCreate(name="same", root=r2))
        await store.archive(first.project_id)
        second = await store.create(ProjectCreate(name="same", root=r2))  # archived name is free
        with pytest.raises(ProjectError):
            await store.unarchive(first.project_id)  # name now taken
        assert second.name == "same"
        third = await store.create(ProjectCreate(name="other", root=r3))
        assert third.root == r3

    _run(tmp_path, body)


def test_rejection_names_failing_path(tmp_path: Path) -> None:
    (root,) = _dirs(tmp_path, "r")
    missing = str(tmp_path / "nope")

    async def body(bridge: CapmeBridge, store: ProjectStore, *_: Any) -> None:
        with pytest.raises(ProjectError, match="nope"):
            await store.create(
                ProjectCreate(name="a", root=root, source_folders=[{"path": missing, "label": "x"}])  # type: ignore[list-item]
            )
        with pytest.raises(ProjectError, match="absolute"):
            await store.create(ProjectCreate(name="a", root="relative/dir"))

    _run(tmp_path, body)


def test_projects_survive_restart_in_l3(tmp_path: Path) -> None:
    (root,) = _dirs(tmp_path, "r")
    db = tmp_path / "l3.db"

    async def go() -> None:
        s1 = ProjectStore(db)
        p = await s1.create(
            ProjectCreate(name="keep", root=root, budgets={"max_turns": 5}, check_commands=["pytest"])
        )
        await s1.close()
        s2 = ProjectStore(db)
        try:
            again = await s2.get(p.project_id)
            assert again == p
            assert [x.project_id for x in await s2.list()] == [p.project_id]
            assert again.budgets == {"max_turns": 5}
        finally:
            await s2.close()

    asyncio.run(go())


def test_rest_accepts_desktop_and_rejects_android_and_unknown(tmp_path: Path) -> None:
    root, root2 = _dirs(tmp_path, "r", "r2")

    async def body(bridge: CapmeBridge, store: ProjectStore, service: ProjectService, app: FastAPI) -> None:
        desk, _ = await _connect(bridge, "desktop")
        andr, _ = await _connect(bridge, "android")
        async with _http(app) as http:
            payload = {"name": "p", "root": root}
            for headers in (
                {},
                {CLIENT_ID_HEADER: str(andr)},
                {CLIENT_ID_HEADER: str(uuid4())},
                {CLIENT_ID_HEADER: "not-a-uuid"},
            ):
                r = await http.post("/api/projects", json=payload, headers=headers)
                assert r.status_code == 403, headers
            assert await store.list() == []

            ok = await http.post("/api/projects", json=payload, headers={CLIENT_ID_HEADER: str(desk)})
            assert ok.status_code == 201
            pid = ok.json()["project_id"]

            for method, url, body_ in (
                ("PATCH", f"/api/projects/{pid}", {"name": "z"}),
                ("POST", f"/api/projects/{pid}/archive", None),
                ("POST", f"/api/projects/{pid}/unarchive", None),
            ):
                r = await http.request(method, url, json=body_, headers={CLIENT_ID_HEADER: str(andr)})
                assert r.status_code == 403
                assert (await store.get(UUID(pid))).name == "p"
                assert not (await store.get(UUID(pid))).archived

            d = {CLIENT_ID_HEADER: str(desk)}
            assert (await http.patch(f"/api/projects/{pid}", json={"name": "z"}, headers=d)).json()["name"] == "z"
            assert (await http.post(f"/api/projects/{pid}/archive", headers=d)).json()["archived"] is True
            assert (await http.post(f"/api/projects/{pid}/unarchive", headers=d)).json()["archived"] is False
            bad = await http.patch(f"/api/projects/{pid}", json={"root": str(tmp_path / "gone")}, headers=d)
            assert bad.status_code == 422 and "gone" in bad.json()["detail"]
            assert (await http.patch(f"/api/projects/{uuid4()}", json={}, headers=d)).status_code == 404
            assert root2

    _run(tmp_path, body)


def test_project_list_event_android_hides_archived(tmp_path: Path) -> None:
    root, root2 = _dirs(tmp_path, "r", "r2")

    async def body(bridge: CapmeBridge, store: ProjectStore, service: ProjectService, app: FastAPI) -> None:
        a = await store.create(ProjectCreate(name="live", root=root))
        b = await store.create(ProjectCreate(name="old", root=root2))
        await store.archive(b.project_id)
        _, dws = await _connect(bridge, "desktop")
        _, aws = await _connect(bridge, "android")
        # sent on connect
        assert {p["name"] for p in dws.lists()[-1]} == {"live", "old"}
        assert [p["name"] for p in aws.lists()[-1]] == ["live"]
        # sent to all clients after a change
        await store.unarchive(b.project_id)
        await service.broadcast_list()
        assert {p["name"] for p in aws.lists()[-1]} == {"live", "old"}
        await store.archive(a.project_id)
        await service.broadcast_list()
        assert [p["name"] for p in aws.lists()[-1]] == ["old"]
        assert {p["name"] for p in dws.lists()[-1]} == {"live", "old"}

    _run(tmp_path, body)


def test_archive_closes_sessions_and_keeps_records(tmp_path: Path) -> None:
    (root,) = _dirs(tmp_path, "r")

    async def body(bridge: CapmeBridge, store: ProjectStore, *_: Any) -> None:
        closed: list[UUID] = []

        async def hook(pid: UUID) -> None:
            assert (await store.get(pid)).archived  # already archived when sessions close
            closed.append(pid)

        store.archive_hooks.append(hook)
        p = await store.create(ProjectCreate(name="a", root=root, check_commands=["make"]))
        archived = await store.archive(p.project_id)
        assert closed == [p.project_id]
        assert archived.archived and archived.check_commands == ("make",)
        assert [x.project_id for x in await store.list()] == [p.project_id]  # record kept
        assert await store.list(include_archived=False) == []

    _run(tmp_path, body)


def test_edit_does_not_change_running_turn_snapshot(tmp_path: Path) -> None:
    (root,) = _dirs(tmp_path, "r")
    host = Host(tmp_path / "h", tmp_path / "d", tmp_path / "c.toml", tmp_path / "s.env")

    async def body(bridge: CapmeBridge, store: ProjectStore, *_: Any) -> None:
        p = await store.create(
            ProjectCreate(name="a", root=root, check_commands=["a"], budgets={"turns": 1}, critical_scopes=["x/**"])
        )
        snap = turn_snapshot(p, host)
        p2 = await store.edit(
            p.project_id, ProjectPatch(check_commands=["b"], budgets={"turns": 9}, critical_scopes=["y/**"])
        )
        assert snap.check_commands == ("a",) and snap.budgets["turns"] == 1
        assert "x/**" in snap.critical_scopes and "y/**" not in snap.critical_scopes
        nxt = turn_snapshot(p2, host)
        assert nxt.check_commands == ("b",) and nxt.budgets["turns"] == 9
        with pytest.raises(TypeError):
            snap.budgets["turns"] = 5  # type: ignore[index]

    _run(tmp_path, body)


def test_diff_ignore_create_patch_list_and_legacy_row(tmp_path: Path) -> None:
    (root,) = _dirs(tmp_path, "r")

    async def body(bridge: CapmeBridge, store: ProjectStore, service: ProjectService, app: FastAPI) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, diff_ignore=["*.log"]))
        assert p.diff_ignore == ("*.log",)
        with pytest.raises(Exception):
            ProjectCreate(name="b", root=root, diff_ignore=[""])
        with pytest.raises(Exception):
            ProjectPatch(diff_ignore=["x" * 201])
        q = await store.edit(p.project_id, ProjectPatch(diff_ignore=["build/*", "*.tmp"]))
        assert q.diff_ignore == ("build/*", "*.tmp")
        listed = await store.list()
        assert listed[0].diff_ignore == ("build/*", "*.tmp")
        # a row stored before the field existed loads with []
        db = await store._db()
        row = await db.fetchone("SELECT config_json FROM projects WHERE project_id = ?", (str(p.project_id),))
        cfg = json.loads(row[0])
        del cfg["diff_ignore"]
        await db.execute("UPDATE projects SET config_json=? WHERE project_id=?", (json.dumps(cfg), str(p.project_id)))
        assert (await store.get(p.project_id)).diff_ignore == ()

    _run(tmp_path, body)
