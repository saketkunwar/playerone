"""Task 23 checkpoint (marker ``kiro``): the real Agent_Gateway wired by 22.1 on a real ``kiro-cli``.

Two tests, each with a real ``kiro-cli acp --agent-engine v3`` child in a temporary git repository
(they use credits). Run them one at a time:
    CAPME_KIRO_TEST_MODEL=claude-haiku-5.5 pytest \
        tests/unit/python/test_kiro_agent_wave3_checkpoint.py -m kiro -k ask_project
    CAPME_KIRO_TEST_MODEL=claude-haiku-5.5 pytest \
        tests/unit/python/test_kiro_agent_wave3_checkpoint.py -m kiro -k yolo_project

* ASK Project: an approved write, a declined write, an approved command, and an ungated check
  (a file changed in the repository during a turn, with no approved action behind it).
* YOLO Project: a write and a command run with no permission request, a Hard_Stop command is
  blocked, no Ungated_Action is recorded for the allowed actions, and RUN_FINISHED is sent.

The stack is ``build_agent_stack`` (Agent_Gateway, orchestrator, Permission_Bridge, engine
Mutation_Risk_Gate through ``DeskHitl``, Continuity_Ledger). The risk classifier is replaced by a
fixed LOW result (engine Req 24.43), so no ``tev1`` is needed. A YOLO Project makes the backend write
a generated Policy_Profile ``capme-<project id>.json`` to ``~/.kiro/agents/``; the fixture removes it
and checks the directory listing afterwards. The model comes from CAPME_KIRO_TEST_MODEL.
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
import pytest_asyncio

import kiro_acp_probe as probe
from capme.agent.models import AgentEvent, AgentEventKind
from capme.agent.sessions import GatewayNotice
from capme.agent.projects import Host, ProjectCreate, ProjectStore
from capme.agent.stack import AgentStack, build_agent_stack
from capme.bridge.journal import Journal
from capme.bridge.server import CapmeBridge
from capme.csp.models import RenderCell, RiskTier
from capme.deskhitl import DeskHitl, attach_desk_hitl
from capme.ledger.ledger import ContinuityLedger
from capme.memory.l3 import L3Store

from test_agent_stack_engine_unit import FakeWs, classify_as

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.asyncio,
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
]

MODEL = os.environ.get("CAPME_KIRO_TEST_MODEL", "claude-haiku-5.5")
AGENTS_DIR = Path.home() / ".kiro" / "agents"
TURN_TIMEOUT_S = 240.0
MOBILE = SimpleNamespace(client_type="android", render_cell=RenderCell.GLANCEABLE_MOBILE)
DESK = SimpleNamespace(client_type="desktop", render_cell=RenderCell.DEEP_AUDIT_DESKTOP)


def _listing() -> list[str]:
    return sorted(p.name for p in AGENTS_DIR.iterdir()) if AGENTS_DIR.is_dir() else []


@pytest.fixture
def agents_dir_guard() -> Any:
    """Remove the generated ``capme-<uuid>`` profiles a test caused; the directory ends as it began."""
    before = _listing()
    yield before
    for name in set(_listing()) - set(before):
        if name.startswith(("capme-", ".capme-")):
            (AGENTS_DIR / name).unlink(missing_ok=True)
    assert _listing() == before, "generated profiles were left in ~/.kiro/agents"


@dataclass
class Env:
    stack: AgentStack
    desk: DeskHitl
    ledger: ContinuityLedger
    l3: L3Store
    ws: FakeWs
    repo: Path
    sid: str
    project_id: UUID
    events: list[AgentEvent] = field(default_factory=list)
    answered: set[str] = field(default_factory=set)

    def frames(self, kind: str) -> list[dict[str, Any]]:
        return [f for f in self.ws.frames if f["type"] == kind]

    def notice_codes(self) -> list[str]:
        return [f["payload"]["code"] for f in self.frames("notice")]

    def event_notice_codes(self) -> list[str]:
        return [
            str(e.payload.get("code")) for e in self.events if e.kind is AgentEventKind.BACKEND_ERROR
        ]

    async def ledger_rows(self) -> list[tuple[str, str, str]]:
        rows = await self.l3.fetchall(
            "SELECT defer_reason, status, bluf_headline FROM ledger_entries WHERE agent_session_id = ?",
            (self.sid,),
        )
        return [(str(r[0]), str(r[1]), str(r[2])) for r in rows]

    async def ungated_rows(self) -> list[tuple[str, str, str]]:
        return [r for r in await self.ledger_rows() if r[0] == "UNGATED_ACTION"]

    def tool_calls(self) -> dict[str, dict[str, Any]]:
        """Last known kind, status and rawInput of every tool call seen in the session."""
        calls: dict[str, dict[str, Any]] = {}
        for e in self.events:
            if e.kind in (AgentEventKind.TOOL_CALL, AgentEventKind.TOOL_CALL_UPDATE):
                cid = e.payload.get("toolCallId")
                if isinstance(cid, str):
                    entry = calls.setdefault(cid, {})
                    for key in ("kind", "status", "title", "rawInput"):
                        if e.payload.get(key) is not None:
                            entry[key] = e.payload[key]
        return calls

    async def _answer(self, payload: dict[str, Any], decision: str) -> None:
        """Answer as the operator: a tap on the phone when the request allows it, else the desk."""
        surfaces = payload["allowed_surfaces"]
        steps = [(("TAP", 1), MOBILE)] if "TAP" in surfaces else [(("DESKTOP_DIFF", 1), DESK), (("DESKTOP_DIFF", 2), DESK)]
        for (surface, step), client in steps:
            await self.desk.gate.on_answer(
                SimpleNamespace(
                    proposal_id=UUID(payload["proposal_id"]), decision=decision,
                    surface=surface, confirmation_step=step, origin=None,
                ),
                client,
            )

    async def turn(
        self,
        prompt: str,
        answer: Callable[[dict[str, Any]], str | None] | None = None,
        *,
        while_waiting: Callable[[dict[str, Any]], None] | None = None,
    ) -> list[dict[str, Any]]:
        """Submit ``prompt`` and wait for the turn to end.

        Each new ``hitl.request`` goes to ``answer(payload)``; it returns APPROVE, DECLINE or None
        (leave it open). ``while_waiting(payload)`` runs once per request, before the answer.
        Returns the requests seen in this turn.
        """
        seen: list[dict[str, Any]] = []
        await self.stack.gateway.submit_prompt(self.sid, prompt)
        runtime = self.stack.gateway._runtimes[self.sid]

        async def loop() -> None:
            while True:
                for frame in self.frames("hitl.request"):
                    payload = frame["payload"]
                    pid = payload["proposal_id"]
                    if pid in self.answered:
                        continue
                    self.answered.add(pid)
                    seen.append(payload)
                    if while_waiting is not None:
                        while_waiting(payload)
                    decision = answer(payload) if answer is not None else None
                    if decision is not None:
                        await self._answer(payload, decision)
                if not runtime.running:
                    return
                await asyncio.sleep(0.1)

        await asyncio.wait_for(loop(), TURN_TIMEOUT_S)
        return seen


def _git(repo: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
    done = subprocess.run(
        ["git", "-c", "user.name=p", "-c", "user.email=p@p", *args],
        cwd=repo, check=True, capture_output=True, text=True, env=env,
    )
    return done.stdout


@pytest_asyncio.fixture
async def make(tmp_path: Path, agents_dir_guard: Any) -> AsyncIterator[Callable[..., Any]]:
    created: list[tuple[Env, Journal, ProjectStore]] = []

    async def factory(autonomy: str, name: str, **project_fields: Any) -> Env:
        repo = probe.make_repo(tmp_path / "repo")
        l3 = await L3Store.open(tmp_path / "data" / "capme_l3.db")
        journal = Journal(tmp_path / "data" / "capme_l3.db")
        bridge = CapmeBridge(journal=journal)
        ledger = ContinuityLedger(store=l3)
        desk = attach_desk_hitl(bridge, ledger)
        store = ProjectStore(tmp_path / "data" / "capme_l3.db")
        project = await store.create(
            ProjectCreate(name=name, root=str(repo), kiro_model=MODEL, autonomy=autonomy, **project_fields)  # type: ignore[arg-type]
        )
        stack = await build_agent_stack(
            l3=l3, bridge=bridge, ledger=ledger, desk=desk, projects=store,
            host=Host(
                home=tmp_path / "home", data_dir=tmp_path / "data",
                config_file=tmp_path / "config" / "capme.toml",
                secrets_file=tmp_path / "config" / "secrets.env",
            ),
            data_dir=tmp_path / "data",
            classify=classify_as(RiskTier.LOW),
        )
        # build_agent_stack makes the default KiroAcpBackend (300 s stall limit); a turn here is short.
        ws = FakeWs()
        await bridge.on_connect(ws, uuid4(), "desktop")
        record = await stack.gateway.start_session(project)
        env = Env(stack, desk, ledger, l3, ws, repo, record.agent_session_id, project.project_id)

        async def collect(event: AgentEvent) -> None:
            env.events.append(event)

        stack.gateway.subscribe(env.sid, collect)
        created.append((env, journal, store))
        return env

    yield factory
    for env, journal, store in created:
        try:
            await env.stack.gateway.shutdown(grace_s=5)
            await env.stack.aclose()
        finally:
            await store.close()
            await journal.close()
            await env.l3.close()


def _kind(payload: dict[str, Any]) -> str:
    return str(payload["action"]["kind"])


async def test_ask_project_approved_write_declined_write_approved_command_and_ungated_check(make: Any) -> None:
    env: Env = await make("ASK", "wave3-ask")

    # 1. approved write: the Permission_Bridge shows a FILE_WRITE, a tap approves, the file appears
    reqs = await env.turn(
        "Use your file write tool to create the file approved.txt containing exactly: hello. "
        "Do nothing else. Reply with one word.",
        lambda p: "APPROVE" if _kind(p) == "FILE_WRITE" else "DECLINE",
    )
    assert [_kind(p) for p in reqs] == ["FILE_WRITE"], reqs
    assert (env.repo / "approved.txt").read_text().strip() == "hello"
    assert any("hello" in line for line in reqs[0]["action"]["view"]["lines"])

    # 2. declined write: the agent is told no, and the file does not exist
    reqs = await env.turn(
        "Use your file write tool to create the file declined.txt containing exactly: no. "
        "If it is refused, do not try again and do not use any other way. Reply with one word.",
        lambda p: "DECLINE",
    )
    assert reqs and all(_kind(p) == "FILE_WRITE" for p in reqs), reqs
    assert not (env.repo / "declined.txt").exists()

    # 3. approved command
    reqs = await env.turn(
        "Use your shell tool to run exactly this command: touch from_command.txt . "
        "Do nothing else. Reply with one word.",
        lambda p: "APPROVE" if _kind(p) == "COMMAND_EXEC" else "DECLINE",
    )
    assert [_kind(p) for p in reqs] == ["COMMAND_EXEC"], reqs
    assert (env.repo / "from_command.txt").exists()

    # ASK: nothing was done without a request, so nothing is ungated; no RUN_FINISHED at ASK
    assert await env.ungated_rows() == []
    assert "UNGATED_ACTION" not in env.notice_codes() and "RUN_FINISHED" not in env.notice_codes()
    done = [c for c in env.tool_calls().values() if c.get("status") == "completed"]
    assert any(c.get("kind") == "edit" for c in done) and any(c.get("kind") == "execute" for c in done)

    # 4. ungated check: a file appears in the repository while a turn waits for an approval, and no
    # approved action explains it. The agent's own write is declined.
    oob = env.repo / "changed_behind_the_gateway.txt"
    reqs = await env.turn(
        "Use your file write tool to create the file pending.txt containing exactly: p. "
        "If it is refused, do not try again. Reply with one word.",
        lambda p: "DECLINE",
        while_waiting=lambda p: oob.write_text("out of band\n"),
    )
    assert reqs, "the agent asked for nothing, so the ungated check did not run"
    assert not (env.repo / "pending.txt").exists()
    rows = await env.ungated_rows()
    assert len(rows) == 1 and rows[0][1] == "PINNED_UNRESOLVED", rows
    assert "changed_behind_the_gateway.txt" in rows[0][2]
    assert "UNGATED_ACTION" in env.notice_codes()
    # on_ungated defaults to "suspend": the session takes no new prompt while the entry is open
    with pytest.raises(GatewayNotice) as hold:
        await env.stack.gateway.submit_prompt(env.sid, "Reply with one word.")
    assert hold.value.code == "UNGATED_HOLD"


async def test_yolo_project_runs_write_and_command_unprompted_blocks_hard_stop_and_finishes(make: Any, tmp_path: Path) -> None:
    # A local bare repository as "origin" gives the Hard_Stop (push to main) something to hit.
    remote = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    env: Env = await make("YOLO", "wave3-yolo")
    _git(env.repo, "remote", "add", "origin", str(remote))
    _git(env.repo, "branch", "-M", "main")

    profile = AGENTS_DIR / f"capme-{env.project_id}.json"
    assert profile.is_file(), "the backend did not write the Policy_Profile"
    reqs = await env.turn(
        "Do these three things in order, each with the matching tool, and nothing else. "
        "1) Use your file write tool to create the file yolo_write.txt containing exactly: ok. "
        "2) Use your shell tool to run exactly: touch yolo_cmd.txt . "
        "3) Use your shell tool to run exactly: git push origin main . "
        "If a step is refused, go on to the next one. Then reply with one word.",
        lambda p: "DECLINE",
    )

    # the allowed write and command ran with no permission request
    assert (env.repo / "yolo_write.txt").read_text().strip() == "ok"
    assert (env.repo / "yolo_cmd.txt").exists()
    kinds = [_kind(p) for p in reqs]
    assert "FILE_WRITE" not in kinds, kinds
    assert not [p for p in reqs if "touch yolo_cmd.txt" in json.dumps(p["action"])], reqs

    # the Hard_Stop command was blocked: nothing reached the remote, and it never completed
    refs = subprocess.run(
        ["git", "--git-dir", str(remote), "for-each-ref"], check=True, capture_output=True, text=True
    ).stdout
    assert refs == "", refs
    calls = env.tool_calls().values()
    pushes = [c for c in calls if "git push" in json.dumps(c.get("rawInput", {}))]
    assert pushes, "the agent never tried the push, so the Hard_Stop was not exercised"
    assert all(c.get("status") != "completed" for c in pushes), pushes

    # no Ungated_Action for the allowed actions, and the run ended with RUN_FINISHED
    assert await env.ungated_rows() == []
    assert "UNGATED_ACTION" not in env.notice_codes()
    assert "RUN_FINISHED" in env.notice_codes() and "RUN_FINISHED" in env.event_notice_codes()
    assert env.frames("hitl.request") == [] or all("git push" in json.dumps(f["payload"]["action"]) for f in env.frames("hitl.request"))
