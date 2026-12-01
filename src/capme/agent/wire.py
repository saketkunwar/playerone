"""Agent messages on the Wire_Protocol (Wave 4 wiring; Req 2.8, 6, 8.1, 9.11, 16.3, 18.3).

``AgentWire`` registers the inbound agent messages on the bridge (``agent.control``,
``agent.prompt``, ``agent.subscribe``, ``desk.open.request``), sends ``agent.session`` (with the
backend capabilities), ``agent.event`` and ``agent.facts``, runs the Presenter after the turn's
record is stored, and fans out ``hitl.request.withdrawn`` after an agent proposal was decided.

OPEN POINTS (the spec is silent; the choices are recorded in the task notes):
* W1 inbound agent types are registered through ``CapmeBridge.register(..., event_type=...)``.
* W2 ``agent.session.session`` is ``SessionRecord`` JSON plus ``capabilities`` (null when unknown).
* W3 ``agent.control start`` replies with ``agent.session`` and subscribes the sender from seq 1.
* W4 refusals are ``notice`` events (``GatewayNotice`` codes, ``PROJECT_NOT_FOUND``,
  ``PROJECT_ARCHIVED``, ``AGENT_START_FAILED``, ``INVALID_PAYLOAD``).
* W5/W6 ``agent.facts`` is sent at turn end and again after the Presenter ran; on subscribe it is
  recomputed from L3 for every stored turn.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from capme.agent.facts import TurnFacts, compute_facts, facts_title, render_facts_text
from capme.agent.models import AgentEvent, AgentEventKind
from capme.agent.orchestrator import TurnGuard
from capme.agent.presenter import PresenterStatus
from capme.agent.presenter_run import PresenterRunner
from capme.agent.projects import Backend, ProjectNotFound, ProjectStore
from capme.agent.session_state import (
    facts_payload,
    load_turn_facts,
    stored_session,
    stored_sessions,
)
from capme.agent.sessions import GatewayNotice, SessionRecord
from capme.agent.ungated import ToolCallUngated
from capme.bridge.agent_events import (
    EVENT_REGISTRY,
    AgentControl,
    AgentPrompt,
    AgentSubscribe,
    DeskOpenRequest,
    open_on_desk,
    subscribe_agent_session,
    withdraw_hitl_request,
)
from capme.bridge.events import HitlAnswer, Notice
from capme.bridge.mode_detector import render_cell_for
from capme.bridge.server import CapmeBridge, ClientConnection
from capme.csp.models import RenderCell
from capme.memory.l3 import L3Store
from capme.sources.store import LocalFileSourceStore

log = logging.getLogger(__name__)

NO_PRESENTER = "SKIPPED"


class _Adapter:
    """What ``agent_events`` expects of a client: ``send_event`` and an upper-case ``client_type``."""

    def __init__(self, bridge: CapmeBridge, conn: ClientConnection) -> None:
        self._bridge = bridge
        self.conn = conn
        self.client_type = conn.client_type.upper()

    async def send_event(self, type_: str, payload: dict[str, Any]) -> None:
        await _send(self._bridge, self.conn, type_, payload)


async def _send(bridge: CapmeBridge, conn: ClientConnection, type_: str, payload: dict[str, Any]) -> None:
    model = EVENT_REGISTRY[type_].model_validate(payload)
    await bridge.send(conn, type_, model)


class _NoLive:
    """``Subscribable`` for a stored session that has no running runtime: replay only."""

    def subscribe(self, session_id: str, subscriber: Any) -> Callable[[], None]:
        return lambda: None


def _message_lines(lines: tuple[str, ...]) -> list[str]:
    text = ""
    for line in lines:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("kind") == "MESSAGE_CHUNK":
            payload = obj.get("payload")
            if isinstance(payload, dict):
                text += str(payload.get("text", ""))
    return text.splitlines()


@dataclass(frozen=True)
class PromptOrigin:
    """Who sent a prompt: the client id and the Render_Cell it had at that moment."""

    client_id: UUID
    cell: RenderCell


class AgentWire:
    def __init__(
        self,
        *,
        bridge: CapmeBridge,
        gateway: Any,
        projects: ProjectStore,
        l3: L3Store,
        sources_for: Callable[[Any], LocalFileSourceStore],
        presenter: PresenterRunner | None = None,
    ) -> None:
        self._bridge = bridge
        self._gateway = gateway
        self._projects = projects
        self._l3 = l3
        self._sources_for = sources_for
        self.presenter = presenter
        self._caps: Any = None
        self._caps_known = False
        self._subs: dict[tuple[UUID, str], Callable[[], Any]] = {}
        self._status_unsub: dict[str, Callable[[], None]] = {}
        self._facts: dict[tuple[str, int], TurnFacts] = {}
        self._tasks: set[asyncio.Task[None]] = set()
        #: Prompts waiting for their turn to be stored, per session, oldest first (turns finish in order).
        self._questions: dict[str, list[str]] = {}
        self._desk_proposals: dict[UUID, Any] = {}

    def origin_cell(self, session_id: str) -> RenderCell | None:
        """Render_Cell a request of the session's running turn is routed from, or None between turns.

        The origin is the client that sent the prompt of the running turn (the gateway sets it when
        that turn starts). While that client is connected its CURRENT cell is used: engine Req 13.8
        defers WHILE the Cognitive_Mode is KINETIC or GLANCEABLE, when the request arrives. When it is
        gone (disconnected, or reconnected under a new client id) the cell it had at prompt time is
        used, so the routing does not depend on the connection.
        """
        origin = self._gateway.origin_of(session_id)
        if not isinstance(origin, PromptOrigin):
            return None
        conn = self._bridge.connection(origin.client_id)
        if conn is None:
            return origin.cell
        return render_cell_for(conn.cognitive_mode, conn.device_class)

    def voice_submitter(self, conn: ClientConnection, session_id: str) -> Callable[[str], Any]:
        """``submit_prompt`` callable for a ``ReadBackController``: sends a voice prompt with its origin."""

        async def submit(text: str) -> None:
            try:
                await self._submit(conn, session_id, text, "voice")
            except GatewayNotice as notice:
                await self._notice(conn, notice.code, notice.message)

        return submit

    async def _ensure_loaded(self, session_id: str) -> None:
        """Load a session stored by an earlier backend process, so that it can be prompted, resumed or closed.

        Without this a restart leaves every stored session unusable (SESSION_NOT_FOUND). An unknown id,
        or a session whose Project is gone, is left to the gateway, which answers with its notice.
        """
        gw = self._gateway
        if gw.knows(session_id):
            return
        record = await stored_session(self._l3, session_id)
        if record is None:
            return
        try:
            project = await self._projects.get(UUID(record.project_id))
        except ProjectNotFound:
            return
        row = await self._l3.fetchone("SELECT COALESCE(MAX(seq), 0) FROM agent_events WHERE agent_session_id = ?", (session_id,))
        await gw.adopt_stored(record, project, int(row[0]) if row else 0)
        self._watch_status(session_id)

    async def _submit(self, conn: ClientConnection, session_id: str, text: str, input_kind: str) -> None:
        await self._ensure_loaded(session_id)
        origin = PromptOrigin(conn.client_id, render_cell_for(conn.cognitive_mode, conn.device_class))
        self._questions.setdefault(session_id, []).append(text)
        await self._gateway.submit_prompt(
            session_id,
            text,
            client_id=str(conn.client_id),
            input_kind=input_kind,
            device_class=conn.device_class.value,
            origin=origin,
        )

    # ----- install -----

    def install(self, desk: Any, orchestrator: Any) -> None:
        bridge = self._bridge
        bridge.register(AgentControl, self.on_control, "agent.control")
        bridge.register(AgentPrompt, self.on_prompt, "agent.prompt")
        bridge.register(AgentSubscribe, self.on_subscribe, "agent.subscribe")
        bridge.register(DeskOpenRequest, self.on_desk_open, "desk.open.request")
        bridge.connect_hooks.append(self.on_connect)
        bridge.disconnect_hooks.append(self.on_disconnect)
        self._desk_proposals = desk.proposals
        desk.answer_hooks.append(self.on_answered)
        orchestrator.turn_hook = self.on_turn_end
        orchestrator.stored_hook = self.on_turn_stored

    async def aclose(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for unsub in list(self._status_unsub.values()):
            unsub()
        self._status_unsub.clear()
        for key in list(self._subs):
            await self._drop(key)

    async def idle(self) -> None:
        """Wait for the Presenter tasks (tests and shutdown)."""
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    # ----- notices and sessions -----

    async def _notice(self, conn: ClientConnection, code: str, text: str = "") -> None:
        with contextlib.suppress(Exception):
            await self._bridge.send(conn, "notice", Notice(code=code, text=text))

    async def capabilities(self) -> dict[str, Any] | None:
        """Capabilities of the backend (Req 2.8); cached after the first answer. None when unknown."""
        if not self._caps_known:
            try:
                caps = await self._gateway._backend.capabilities()
                self._caps = caps.model_dump() if isinstance(caps, BaseModel) else None
            except Exception:
                log.warning("backend capabilities unavailable", exc_info=True)
                self._caps = None
            self._caps_known = True
        return self._caps  # type: ignore[no-any-return]

    async def open_holds(self, agent_session_id: str) -> int:
        """Unresolved Ungated_Actions of a session. While there are any, the session accepts no new prompt."""
        row = await self._l3.fetchone(
            "SELECT COUNT(*) FROM ledger_entries WHERE agent_session_id = ? "
            "AND status = 'PINNED_UNRESOLVED' AND defer_reason = 'UNGATED_ACTION'",
            (agent_session_id,),
        )
        return int(row[0]) if row else 0

    async def session_payload(self, record: SessionRecord) -> dict[str, Any]:
        return {
            "session": {
                **record.model_dump(mode="json"),
                "capabilities": await self.capabilities(),
                "hold": await self.open_holds(record.agent_session_id),
            }
        }

    async def on_ledger_entry(self, entry: Any) -> None:
        """A ledger entry of a session changed: send every client the session again, so a hold shows or clears."""
        sid = getattr(entry, "agent_session_id", None)
        if not sid:
            return
        with contextlib.suppress(Exception):
            await self.broadcast_session(self._gateway.get(str(sid)))

    async def _send_session(self, conn: ClientConnection, record: SessionRecord) -> None:
        with contextlib.suppress(Exception):
            await _send(self._bridge, conn, "agent.session", await self.session_payload(record))

    async def broadcast_session(self, record: SessionRecord) -> None:
        for conn in self._bridge.connections():
            await self._send_session(conn, record)

    async def on_connect(self, conn: ClientConnection) -> None:
        for record in reversed(await stored_sessions(self._l3)):
            await self._send_session(conn, record)

    async def on_disconnect(self, conn: ClientConnection) -> None:
        for key in [k for k in self._subs if k[0] == conn.client_id]:
            await self._drop(key)

    # ----- agent.control -----

    async def on_control(self, conn: ClientConnection, ctrl: AgentControl) -> None:
        try:
            ctrl.require_complete()
        except ValueError as exc:
            await self._notice(conn, "INVALID_PAYLOAD", str(exc))
            return
        try:
            if ctrl.action == "start":
                await self._start(conn, ctrl)
                return
            sid = str(ctrl.agent_session_id)
            gw = self._gateway
            await self._ensure_loaded(sid)
            if ctrl.action == "cancel":
                await gw.cancel(sid)
            elif ctrl.action == "cancel_and_clear":
                await gw.cancel(sid, clear=True)
            elif ctrl.action == "set_mode":
                assert ctrl.mode is not None
                await gw.set_mode(sid, ctrl.mode)
            elif ctrl.action == "resume":
                runtime = gw._runtime(sid)
                project = await self._projects.get(UUID(runtime.record.project_id))
                await gw.resume_session(sid, project=project)
                self._watch_status(sid)
            elif ctrl.action == "close":
                await gw.close_session(sid)
            await self.broadcast_session(gw.get(sid))
        except GatewayNotice as notice:
            await self._notice(conn, notice.code, notice.message)
        except ProjectNotFound as exc:
            await self._notice(conn, "PROJECT_NOT_FOUND", exc.reason)
        except Exception as exc:  # noqa: BLE001 - a failed control must not drop the socket
            log.exception("agent.control %s failed", ctrl.action)
            await self._notice(conn, "AGENT_CONTROL_FAILED", type(exc).__name__)

    async def _start(self, conn: ClientConnection, ctrl: AgentControl) -> None:
        assert ctrl.project_id is not None
        try:
            project = await self._projects.get(UUID(ctrl.project_id))
        except (ValueError, ProjectNotFound):
            await self._notice(conn, "PROJECT_NOT_FOUND", ctrl.project_id)
            return
        if project.archived:
            await self._notice(conn, "PROJECT_ARCHIVED", project.name)
            return
        if ctrl.backend is not None and ctrl.backend is Backend.DIRECT and project.default_backend is not Backend.DIRECT:
            await self._notice(conn, "AGENT_START_FAILED", "the DIRECT backend is not available")
            return
        try:
            record = await self._gateway.start_session(project, mode=ctrl.mode)
        except GatewayNotice as notice:
            await self._notice(conn, notice.code, notice.message)
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("could not start an agent session")
            await self._notice(conn, "AGENT_START_FAILED", type(exc).__name__)
            return
        self._watch_status(record.agent_session_id)
        await self.broadcast_session(record)
        await self._subscribe(conn, record.agent_session_id, 1)

    def _watch_status(self, sid: str) -> None:
        """Re-send ``agent.session`` on every STATUS event of the session (W2)."""
        if sid in self._status_unsub:
            return

        async def on_event(event: AgentEvent) -> None:
            if event.kind is AgentEventKind.STATUS:
                await self.broadcast_session(self._gateway.get(sid))

        self._status_unsub[sid] = self._gateway.subscribe(sid, on_event)

    # ----- agent.prompt, agent.subscribe, desk.open.request -----

    async def on_prompt(self, conn: ClientConnection, prompt: AgentPrompt) -> None:
        try:
            await self._submit(conn, str(prompt.agent_session_id), prompt.text, prompt.input.lower())
        except GatewayNotice as notice:
            await self._notice(conn, notice.code, notice.message)

    async def on_subscribe(self, conn: ClientConnection, sub: AgentSubscribe) -> None:
        await self._subscribe(conn, str(sub.agent_session_id), sub.from_seq, replay_facts=True)

    async def on_desk_open(self, conn: ClientConnection, req: DeskOpenRequest) -> None:
        sent = await open_on_desk([_Adapter(self._bridge, c) for c in self._bridge.connections()], req)
        # Feedback for the requester: the phone shows "Sent to desk" or "No desk connected".
        await self._notice(conn, "DESK_OPENED" if sent else "NO_DESK_CONNECTED")

    async def _drop(self, key: tuple[UUID, str]) -> None:
        unsub = self._subs.pop(key, None)
        if unsub is not None:
            with contextlib.suppress(Exception):
                result = unsub()
                if hasattr(result, "__await__"):
                    await result

    async def _subscribe(
        self, conn: ClientConnection, sid: str, from_seq: int, *, replay_facts: bool = False
    ) -> None:
        key = (conn.client_id, sid)
        await self._drop(key)
        if sid not in self._gateway._runtimes and not await self._stored(sid):
            await self._notice(conn, "SESSION_NOT_FOUND", sid)
            return
        live: Any = self._gateway if sid in self._gateway._runtimes else _NoLive()

        async def send(type_: str, payload: dict[str, Any]) -> None:
            await _send(self._bridge, conn, type_, payload)

        unsubscribe, _ = await subscribe_agent_session(
            l3=self._l3, gateway=live, send=send, agent_session_id=sid, from_seq=from_seq
        )
        self._subs[key] = unsubscribe
        if replay_facts:
            for turn in await load_turn_facts(self._l3, sid):
                await self._send_facts(conn, sid, turn.turn_index, turn.facts, turn.presenter_status, turn.presenter_message_id)

    async def _stored(self, sid: str) -> bool:
        row = await self._l3.fetchone("SELECT 1 FROM agent_sessions WHERE agent_session_id = ?", (sid,))
        return row is not None

    # ----- facts -----

    async def _send_facts(
        self,
        conn: ClientConnection,
        sid: str,
        turn_index: int,
        facts: TurnFacts,
        status: str | None,
        message_id: str | None,
    ) -> None:
        with contextlib.suppress(Exception):
            await _send(
                self._bridge,
                conn,
                "agent.facts",
                {
                    "agent_session_id": sid,
                    "turn_index": turn_index,
                    "facts": facts_payload(facts, status, message_id),
                },
            )

    async def _fan_facts(
        self, sid: str, turn_index: int, facts: TurnFacts, status: str | None, message_id: str | None
    ) -> None:
        for (client_id, session_id) in list(self._subs):
            if session_id != sid:
                continue
            conn = self._bridge.connection(client_id)
            if conn is not None:
                await self._send_facts(conn, sid, turn_index, facts, status, message_id)

    async def on_turn_end(self, runtime: Any, guard: TurnGuard, stop: str) -> None:
        """Compute and send the Turn_Facts right after the Work_Diff (Req 8.1). No model call."""
        turn = runtime.turn
        if turn is None:
            return
        sid = runtime.record.agent_session_id
        index = int(turn.record.turn_index)
        ungated: list[dict[str, Any]] = []
        for item in guard.ungated:
            if isinstance(item, ToolCallUngated):
                call = guard.tool_calls.get(item.tool_call_id, {})
                ungated.append(
                    {
                        "source": "tool_call",
                        "action_kind": str(call.get("kind", "tool")),
                        "command": str(call.get("title") or ""),
                        "status": "PINNED_UNRESOLVED",
                    }
                )
            else:
                ungated.append(
                    {
                        "source": "work_diff",
                        "action_kind": "work_diff",
                        "path": item.path,
                        "status": "PINNED_UNRESOLVED",
                    }
                )
        decisions = [
            {
                "outcome": str(d.get("decision", "")),
                "action_kind": str(d.get("action_kind", "")),
                "summary": str(d.get("target", "")),
            }
            for d in guard.decisions
        ]
        work_diff = {
            "available": guard.work_diff_available,
            "files": [{"path": e["path"], "change_type": e["change"]} for e in guard.work_diff],
        }
        facts = compute_facts(turn.record.lines, work_diff, [], decisions, ungated)
        self._facts[(sid, index)] = facts
        await self._persist_turn_state(sid, index, guard, ungated, decisions)
        status = PresenterStatus.SKIPPED.value if self.presenter is None else None
        await self._fan_facts(sid, index, facts, status, None)

    async def _persist_turn_state(
        self,
        sid: str,
        index: int,
        guard: TurnGuard,
        ungated: list[dict[str, Any]],
        decisions: list[dict[str, str]],
    ) -> None:
        try:
            await self._l3.execute(
                "INSERT OR REPLACE INTO work_diffs (agent_session_id, turn_index, available,"
                " entries_json, source_id) VALUES (?,?,?,?,NULL)",
                (sid, index, int(guard.work_diff_available),
                    json.dumps({"entries": guard.work_diff, "decisions": decisions}),
                ),
            )
            await self._l3.execute(
                "DELETE FROM ungated_actions WHERE agent_session_id = ? AND turn_index = ?", (sid, index)
            )
            now = int(time.time() * 1000)
            for item in ungated:
                await self._l3.execute(
                    "INSERT INTO ungated_actions (ungated_id, agent_session_id, turn_index, source,"
                    " detail_json, ledger_entry_id, created_at) VALUES (?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), sid, index, item["source"], json.dumps(item), "", now),
                )
        except Exception:
            log.exception("could not store the turn state of %s turn %s", sid, index)

    async def on_turn_stored(self, runtime: Any, turn_index: int) -> None:
        """The record is in L3: register the ``facts/`` source and run the Presenter (W7)."""
        sid = runtime.record.agent_session_id
        facts = self._facts.pop((sid, turn_index), None)
        if facts is None:
            return
        try:
            store = self._sources_for(runtime.project)
            await store.register(facts_title(sid, turn_index), render_facts_text(facts), kind="FACTS")
        except Exception:
            log.exception("could not register the facts source for %s turn %s", sid, turn_index)
        lines = await self._record_lines(sid, turn_index)
        pending = self._questions.get(sid)
        question = pending.pop(0) if pending else None
        task = asyncio.get_running_loop().create_task(
            self._present(runtime.project, sid, turn_index, facts, _message_lines(tuple(lines)), question)
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _record_lines(self, sid: str, turn_index: int) -> list[str]:
        rows = await self._l3.fetchall(
            "SELECT line FROM turn_record_lines WHERE agent_session_id = ? AND turn_index = ?"
            " ORDER BY line_no",
            (sid, turn_index),
        )
        return [str(r[0]) for r in rows]

    async def _present(
        self, project: Any, sid: str, turn_index: int, facts: TurnFacts, message_lines: list[str],
        question: str | None = None,
    ) -> None:
        message_id: str | None = None
        if self.presenter is None:
            status = PresenterStatus.SKIPPED
        else:
            status, message_id = await self.presenter.run(
                project=project,
                agent_session_id=sid,
                turn_index=turn_index,
                facts=facts,
                message_lines=message_lines,
                question=question,
            )
        try:
            await self._l3.execute(
                "UPDATE turn_records SET presenter_status = ?, presenter_message_id = ?"
                " WHERE agent_session_id = ? AND turn_index = ?",
                (status.value, message_id, sid, turn_index),
            )
        except Exception:
            log.exception("could not store the presenter status for %s turn %s", sid, turn_index)
        await self._fan_facts(sid, turn_index, facts, status.value, message_id)

    # ----- approvals -----

    async def on_answered(self, conn: ClientConnection, answer: HitlAnswer) -> None:
        """After a decided agent proposal, withdraw the card from the other clients (Req 9.11)."""
        record = self._desk_proposals.get(answer.proposal_id)
        if record is None or getattr(record, "agent_session_id", None) is None:
            return
        if str(getattr(record.status, "value", record.status)) in ("AWAITING", "DEFERRED"):
            return  # the answer was refused or needs step 2; the request stays open
        adapters = [_Adapter(self._bridge, c) for c in self._bridge.connections()]
        answerer = next((a for a in adapters if a.conn.client_id == conn.client_id), None)
        # A tap or a desk click removes the card on the client that answered; a spoken answer does not, so that
        # client is told too.
        by_voice = str(getattr(answer, "surface", "")).endswith("VOICE")
        if answerer is None and not by_voice:
            return
        await withdraw_hitl_request(
            adapters,
            answered_by=None if by_voice else answerer,
            proposal_id=answer.proposal_id,
            agent_session_id=record.agent_session_id,
        )
