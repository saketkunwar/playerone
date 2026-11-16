"""Task 35 fixes: the agent stack wires the Span_Tool and the Source_Folder indexer (Req 12.7, 13.1).

Found by the first real project run: the real stack gave the agent no ``capme-sources`` MCP server and nothing called the
indexer, so a Source_Folder was never indexed and every document question was answered "tools unavailable".
No child process and no model.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

from capme.agent.projects import Host, ProjectCreate, ProjectStore, SourceFolder
from capme.agent.stack import INDEX_INTERVAL_S, AgentStack, build_agent_stack
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.deskhitl import attach_desk_hitl
from capme.ledger.ledger import ContinuityLedger
from capme.memory.l3 import L3Store

from test_agent_wiring_orchestrator_unit import FakeBackend

pytestmark = pytest.mark.asyncio


class Env:
    def __init__(self, stack: AgentStack, store: ProjectStore, tmp: Path) -> None:
        self.stack, self.store, self.tmp = stack, store, tmp


async def _build(tmp_path: Path, *, backend: Any) -> tuple[Env, list[Any]]:
    l3 = await L3Store.open(tmp_path / "data" / "capme_l3.db")
    journal = Journal(tmp_path / "data" / "capme_l3.db")
    bridge = CapmeBridge(journal=journal)
    ledger = ContinuityLedger(store=l3)
    desk = attach_desk_hitl(bridge, ledger)
    store = ProjectStore(tmp_path / "data" / "capme_l3.db")
    stack = await build_agent_stack(
        l3=l3,
        bridge=bridge,
        ledger=ledger,
        desk=desk,
        projects=store,
        host=Host(
            home=tmp_path / "home",
            data_dir=tmp_path / "data",
            config_file=tmp_path / "config" / "capme.toml",
            secrets_file=tmp_path / "config" / "secrets.env",
        ),
        data_dir=tmp_path / "data",
        backend=backend,
    )
    return Env(stack, store, tmp_path), [l3, journal, store]


@pytest_asyncio.fixture
async def make(tmp_path: Path) -> AsyncIterator[Any]:
    built: list[tuple[Env, list[Any]]] = []

    async def factory(*, backend: Any) -> Env:
        env, closers = await _build(tmp_path, backend=backend)
        built.append((env, closers))
        return env

    yield factory
    for env, closers in built:
        await env.stack.aclose()
        for closer in reversed(closers):
            await closer.close()


async def _project(env: Env, folder: Path, name: str = "docs") -> Any:
    root = env.tmp / f"root-{name}"
    root.mkdir(exist_ok=True)
    return await env.store.create(
        ProjectCreate(name=name, root=str(root), source_folders=[SourceFolder(path=str(folder), label="docs")])
    )


async def _run_indexer(env: Env) -> None:
    env.stack._index_next_check = 0.0
    await env.stack.tick()
    task = env.stack._index_task
    assert task is not None
    await task


async def test_tick_indexes_the_source_folders_of_a_project(make: Any, tmp_path: Path) -> None:
    env = await make(backend=FakeBackend())
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.txt").write_text("alpha beta gamma\n")
    project = await _project(env, folder)
    await _run_indexer(env)
    titles = await env.stack.sources_for(project).load_titles()
    assert "a.txt" in titles, titles

    # within the interval an unchanged Project is not scanned again
    (folder / "b.txt").write_text("delta\n")
    await _run_indexer(env)
    assert "b.txt" not in await env.stack.sources_for(project).load_titles()

    # a changed list of folders is scanned at once; so is any Project after the interval
    env.stack._index_state[str(project.project_id)] = (-2 * INDEX_INTERVAL_S, env.stack._index_state[str(project.project_id)][1])
    await _run_indexer(env)
    assert "b.txt" in await env.stack.sources_for(project).load_titles()


async def test_a_project_without_source_folders_is_left_alone(make: Any, tmp_path: Path) -> None:
    env = await make(backend=FakeBackend())
    root = tmp_path / "plain"
    root.mkdir()
    await env.store.create(ProjectCreate(name="plain", root=str(root)))
    await _run_indexer(env)
    assert env.stack._index_state == {}


async def test_the_kiro_backend_gets_the_span_tool_and_a_private_socket_directory(make: Any, tmp_path: Path) -> None:
    env = await make(backend=None)
    gateway = env.stack.gateway
    span_dir = gateway._span_dir
    assert span_dir is not None and span_dir.is_dir() and span_dir.stat().st_mode & 0o077 == 0
    folder = tmp_path / "docs"
    folder.mkdir()
    project = await _project(env, folder)
    entry = gateway._backend._session_span_tool_server(project, uuid4())  # type: ignore[attr-defined]
    assert entry["name"] == "capme-sources"
    args = entry["args"]
    assert args[args.index("--project") + 1] == str(project.project_id)
    assert args[args.index("--data-dir") + 1] == str(tmp_path / "data")
    assert Path(args[args.index("--sink") + 1]).parent == span_dir


def _span_store(tmp_path: Path, project_id: str) -> Any:
    from capme.agent.span_tool.__main__ import SpanStore

    return SpanStore(project_id, tmp_path / "data", None)


async def test_span_tool_reads_the_snapshots_the_stack_writes(make: Any, tmp_path: Path) -> None:
    """The Span_Tool child and the stack must agree on where snapshots are (the run found them 5 times apart)."""
    env = await make(backend=FakeBackend())
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "a.txt").write_text("alpha beta gamma\n")
    project = await _project(env, folder)
    await _run_indexer(env)
    store = _span_store(tmp_path, str(project.project_id))
    listed = store.list_sources()
    assert [row["source_title"] for row in listed] == ["a.txt"]
    assert store.read_span("a.txt", 0, 5) == {"text": "alpha"}
    hits = store.search("beta", 5)
    assert hits and hits[0]["text"].strip() and hits[0]["source_title"] == "a.txt"
