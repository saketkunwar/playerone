"""Vanilla tests for task 8.2 Projects (Req 1.3, 1.4, 1.5, 1.8)."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any

import pytest

from capme.agent.projects import (
    FIXED_CRITICAL_SCOPES,
    Host,
    ProjectCreate,
    ProjectError,
    ProjectPatch,
    ProjectStore,
    SourceFolder,
    effective_scopes,
    turn_snapshot,
    validate_paths,
)


def _mk(tmp_path: Path, name: str) -> str:
    d = tmp_path / name
    d.mkdir()
    return str(d)


def _host(tmp_path: Path) -> Host:
    return Host(
        home=tmp_path / "home",
        data_dir=tmp_path / "data",
        config_file=tmp_path / "cfg" / "capme.toml",
        secrets_file=tmp_path / "cfg" / "secrets.env",
    )


def _with_store(tmp_path: Path, body: Any) -> Any:
    async def go() -> Any:
        store = ProjectStore(tmp_path / "l3.db")
        try:
            return await body(store)
        finally:
            await store.close()

    return asyncio.run(go())


# ---- Req 1.3 -------------------------------------------------------------------------------

def test_create_accepts_valid_root_and_sources(tmp_path: Path) -> None:
    root, src = _mk(tmp_path, "r"), _mk(tmp_path, "s")

    async def body(store: ProjectStore) -> None:
        p = await store.create(
            ProjectCreate(name="a", root=root, source_folders=[SourceFolder(path=src, label="docs")])
        )
        assert p.root == root
        assert (await store.get(p.project_id)).source_folders[0].path == src

    _with_store(tmp_path, body)


def test_create_rejects_missing_root_naming_path(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope")

    async def body(store: ProjectStore) -> None:
        with pytest.raises(ProjectError) as e:
            await store.create(ProjectCreate(name="a", root=missing))
        assert missing in e.value.reason

    _with_store(tmp_path, body)


def test_create_rejects_root_that_is_a_file(tmp_path: Path) -> None:
    f = tmp_path / "f.txt"
    f.write_text("x")

    async def body(store: ProjectStore) -> None:
        with pytest.raises(ProjectError) as e:
            await store.create(ProjectCreate(name="a", root=str(f)))
        assert str(f) in e.value.reason

    _with_store(tmp_path, body)


def test_create_rejects_relative_root(tmp_path: Path) -> None:
    async def body(store: ProjectStore) -> None:
        with pytest.raises(ProjectError):
            await store.create(ProjectCreate(name="a", root="relative/dir"))

    _with_store(tmp_path, body)


def test_create_rejects_bad_source_folder_naming_it(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    bad = str(tmp_path / "missing_src")

    async def body(store: ProjectStore) -> None:
        with pytest.raises(ProjectError) as e:
            await store.create(
                ProjectCreate(name="a", root=root, source_folders=[SourceFolder(path=bad, label="x")])
            )
        assert bad in e.value.reason

    _with_store(tmp_path, body)


def test_second_source_folder_failing_is_named(tmp_path: Path) -> None:
    root, ok = _mk(tmp_path, "r"), _mk(tmp_path, "ok")
    bad = str(tmp_path / "bad")
    with pytest.raises(ProjectError) as e:
        validate_paths(root, [SourceFolder(path=ok, label="a"), SourceFolder(path=bad, label="b")])
    assert bad in e.value.reason


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_unreadable_root_rejected(tmp_path: Path) -> None:
    root = _mk(tmp_path, "locked")
    os.chmod(root, 0)
    try:
        with pytest.raises(ProjectError) as e:
            validate_paths(root, [])
        assert root in e.value.reason
    finally:
        os.chmod(root, 0o700)


def test_rejected_create_stores_nothing(tmp_path: Path) -> None:
    async def body(store: ProjectStore) -> None:
        with pytest.raises(ProjectError):
            await store.create(ProjectCreate(name="a", root=str(tmp_path / "nope")))
        assert await store.list() == []

    _with_store(tmp_path, body)


def test_edit_rejects_bad_root_and_keeps_old(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    bad = str(tmp_path / "gone")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        with pytest.raises(ProjectError) as e:
            await store.edit(p.project_id, ProjectPatch(root=bad))
        assert bad in e.value.reason
        assert (await store.get(p.project_id)).root == root

    _with_store(tmp_path, body)


def test_edit_rejects_bad_source_folder(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    bad = str(tmp_path / "gone")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        with pytest.raises(ProjectError) as e:
            await store.edit(
                p.project_id, ProjectPatch(source_folders=[SourceFolder(path=bad, label="x")])
            )
        assert bad in e.value.reason

    _with_store(tmp_path, body)


# ---- Req 1.4 -------------------------------------------------------------------------------

def test_duplicate_root_rejected_on_create(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        await store.create(ProjectCreate(name="a", root=root))
        with pytest.raises(ProjectError):
            await store.create(ProjectCreate(name="b", root=root))
        assert len(await store.list()) == 1

    _with_store(tmp_path, body)


def test_duplicate_root_rejected_on_edit(tmp_path: Path) -> None:
    r1, r2 = _mk(tmp_path, "r1"), _mk(tmp_path, "r2")

    async def body(store: ProjectStore) -> None:
        await store.create(ProjectCreate(name="a", root=r1))
        b = await store.create(ProjectCreate(name="b", root=r2))
        with pytest.raises(ProjectError):
            await store.edit(b.project_id, ProjectPatch(root=r1))
        assert (await store.get(b.project_id)).root == r2

    _with_store(tmp_path, body)


def test_edit_keeping_own_root_is_allowed(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        q = await store.edit(p.project_id, ProjectPatch(root=root, kiro_mode="plan"))
        assert q.kiro_mode == "plan"

    _with_store(tmp_path, body)


def test_root_of_archived_project_can_be_reused(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        a = await store.create(ProjectCreate(name="a", root=root))
        await store.archive(a.project_id)
        b = await store.create(ProjectCreate(name="b", root=root))
        assert b.root == root

    _with_store(tmp_path, body)


def test_unarchive_with_root_taken_rejected(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        a = await store.create(ProjectCreate(name="a", root=root))
        await store.archive(a.project_id)
        await store.create(ProjectCreate(name="b", root=root))
        with pytest.raises(ProjectError):
            await store.unarchive(a.project_id)

    _with_store(tmp_path, body)


# ---- Req 1.5 -------------------------------------------------------------------------------

def test_effective_scopes_include_fixed_scopes(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        scopes = effective_scopes(p, _host(tmp_path))
        for s in (".git/**", "**/.env*", "**/*secret*", "**/*.pem", "**/*.key"):
            assert s in scopes
        for s in FIXED_CRITICAL_SCOPES:
            assert s in scopes

    _with_store(tmp_path, body)


def test_effective_scopes_cover_outside_root(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        assert any(s.startswith("outside:") for s in effective_scopes(p, _host(tmp_path)))

    _with_store(tmp_path, body)


def test_effective_scopes_name_host_paths(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    host = _host(tmp_path)

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root))
        joined = "\n".join(effective_scopes(p, host))
        for path in (host.home / ".ssh", host.home / ".config", host.home / ".kiro",
                     host.data_dir, host.config_file, host.secrets_file):
            assert str(path) in joined, path

    _with_store(tmp_path, body)


def test_every_source_folder_is_a_scope(tmp_path: Path) -> None:
    root, s1, s2 = _mk(tmp_path, "r"), _mk(tmp_path, "s1"), _mk(tmp_path, "s2")

    async def body(store: ProjectStore) -> None:
        p = await store.create(
            ProjectCreate(
                name="a",
                root=root,
                source_folders=[SourceFolder(path=s1, label="1"), SourceFolder(path=s2, label="2")],
            )
        )
        joined = "\n".join(effective_scopes(p, _host(tmp_path)))
        assert s1 in joined and s2 in joined

    _with_store(tmp_path, body)


def test_source_folder_inside_root_is_relative_scope(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    inner = Path(root) / "docs"
    inner.mkdir()

    async def body(store: ProjectStore) -> None:
        p = await store.create(
            ProjectCreate(name="a", root=root, source_folders=[SourceFolder(path=str(inner), label="d")])
        )
        assert "docs/**" in effective_scopes(p, _host(tmp_path))

    _with_store(tmp_path, body)


def test_configured_scopes_are_added(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, critical_scopes=["build/**"]))
        scopes = effective_scopes(p, _host(tmp_path))
        assert "build/**" in scopes and ".git/**" in scopes

    _with_store(tmp_path, body)


def test_defaults_cannot_be_removed_by_negation(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(
            ProjectCreate(name="a", root=root, critical_scopes=["!.git/**", "!**/*.pem"])
        )
        scopes = effective_scopes(p, _host(tmp_path))
        assert ".git/**" in scopes and "**/*.pem" in scopes

    _with_store(tmp_path, body)


def test_edit_cannot_remove_defaults(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, critical_scopes=["x/**"]))
        q = await store.edit(p.project_id, ProjectPatch(critical_scopes=[]))
        scopes = effective_scopes(q, _host(tmp_path))
        assert ".git/**" in scopes and "x/**" not in scopes

    _with_store(tmp_path, body)


def test_scopes_have_no_duplicates(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, critical_scopes=[".git/**"]))
        scopes = effective_scopes(p, _host(tmp_path))
        assert len(scopes) == len(set(scopes))

    _with_store(tmp_path, body)


# ---- Req 1.8 -------------------------------------------------------------------------------

def test_snapshot_unchanged_by_later_edit(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    host = _host(tmp_path)

    async def body(store: ProjectStore) -> None:
        p = await store.create(
            ProjectCreate(
                name="a", root=root, critical_scopes=["old/**"],
                check_commands=["pytest"], budgets={"usd": 1.0},
            )
        )
        snap = turn_snapshot(p, host)
        await store.edit(
            p.project_id,
            ProjectPatch(critical_scopes=["new/**"], check_commands=["make"], budgets={"usd": 9.0}),
        )
        assert snap.check_commands == ("pytest",)
        assert snap.budgets["usd"] == 1.0
        assert "old/**" in snap.critical_scopes and "new/**" not in snap.critical_scopes

    _with_store(tmp_path, body)


def test_next_snapshot_uses_new_values(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")
    host = _host(tmp_path)

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, check_commands=["pytest"]))
        await store.edit(p.project_id, ProjectPatch(check_commands=["make"], budgets={"usd": 2.0}))
        snap = turn_snapshot(await store.get(p.project_id), host)
        assert snap.check_commands == ("make",)
        assert snap.budgets["usd"] == 2.0

    _with_store(tmp_path, body)


def test_snapshot_budgets_are_read_only(tmp_path: Path) -> None:
    root = _mk(tmp_path, "r")

    async def body(store: ProjectStore) -> None:
        p = await store.create(ProjectCreate(name="a", root=root, budgets={"usd": 1.0}))
        snap = turn_snapshot(p, _host(tmp_path))
        with pytest.raises(TypeError):
            snap.budgets["usd"] = 5.0  # type: ignore[index]

    _with_store(tmp_path, body)
