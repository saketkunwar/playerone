"""Conventional tests for capme.bridge.agent_events (task 14.2; Req 6, 9.11, 16.3)."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest

pytestmark = [pytest.mark.filterwarnings("ignore")]
from pydantic import ValidationError

from capme.bridge import agent_events as ae

SID = uuid4()
PID = uuid4()


def ev(seq: int, kind: str = "TOOL_CALL", text: str | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {} if text is None else {"text": text}
    return {"seq": seq, "kind": kind, "payload": payload, "agent_session_id": str(SID)}


# --- registry and round trip ---------------------------------------------------------

SAMPLES: dict[str, dict[str, Any]] = {
    "project.list": {"projects": [{"id": "p"}]},
    "agent.session": {"session": {"a": 1}},
    "agent.event": {"agent_session_id": str(SID), "seq": 1, "event": {"k": "v"}},
    "agent.facts": {"agent_session_id": str(SID), "turn_index": 0, "facts": {}},
    "desk.open": {"agent_session_id": str(SID), "turn_index": 2},
    "agent.prompt": {"agent_session_id": str(SID), "text": "hi", "input": "VOICE"},
    "agent.control": {"action": "cancel", "agent_session_id": str(SID), "mode": None},
    "agent.subscribe": {"agent_session_id": str(SID), "from_seq": 3},
    "desk.open.request": {"agent_session_id": str(SID), "turn_index": 1},
}


@pytest.mark.parametrize("name", sorted(SAMPLES))
def test_registry_and_roundtrip(name: str) -> None:
    model = ae.EVENT_REGISTRY[name]
    obj = model.model_validate(SAMPLES[name])
    again = model.model_validate_json(obj.model_dump_json())
    assert again == obj


def test_registry_contains_all_types() -> None:
    for name in list(SAMPLES) + ["hitl.request", "hitl.request.withdrawn"]:
        assert name in ae.EVENT_REGISTRY
    assert ae.AGENT_INBOUND_TYPES == {
        "agent.prompt", "agent.control", "agent.subscribe", "desk.open.request"
    }


def test_extra_fields_rejected() -> None:
    with pytest.raises(ValidationError):
        ae.DeskOpen.model_validate({**SAMPLES["desk.open"], "x": 1})


def test_prompt_input_enum() -> None:
    with pytest.raises(ValidationError):
        ae.AgentPrompt.model_validate({**SAMPLES["agent.prompt"], "input": "SMS"})


def test_subscribe_from_seq_min_one() -> None:
    with pytest.raises(ValidationError):
        ae.AgentSubscribe(agent_session_id=SID, from_seq=0)


# --- agent.control ------------------------------------------------------------------


def test_control_start_valid() -> None:
    c = ae.AgentControl(action="start", project_id="proj", backend=None, mode=None)
    assert c.require_complete() is c


def test_control_start_with_session_rejected() -> None:
    with pytest.raises(ValidationError):
        ae.AgentControl(action="start", agent_session_id=SID, project_id="p", mode=None)


def test_control_project_id_on_non_start_rejected() -> None:
    with pytest.raises(ValidationError):
        ae.AgentControl(action="cancel", agent_session_id=SID, project_id="p", mode=None)


def test_control_set_mode_needs_mode() -> None:
    with pytest.raises(ValidationError):
        ae.AgentControl(action="set_mode", agent_session_id=SID, mode=None)
    ok = ae.AgentControl(action="set_mode", agent_session_id=SID, mode="MODE_1_KINETIC")
    assert ok.mode == "MODE_1_KINETIC"


def test_control_require_complete() -> None:
    with pytest.raises(ValueError):
        ae.AgentControl(action="start", mode=None).require_complete()
    with pytest.raises(ValueError):
        ae.AgentControl(action="close", mode=None).require_complete()


@pytest.mark.parametrize("action", ["cancel", "cancel_and_clear", "resume", "close"])
def test_control_other_actions(action: str) -> None:
    c = ae.AgentControl(action=action, agent_session_id=SID, mode=None)  # type: ignore[arg-type]
    c.require_complete()


# --- hitl.request -------------------------------------------------------------------


def hitl(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "proposal_id": str(PID),
        "message_id": str(uuid4()),
        "risk_tier": "LOW",
        "reversible": 0.5,
        "summary": "s",
        "allowed_surfaces": [],
    }
    base.update(kw)
    return base


def test_hitl_null_message_id_needs_session() -> None:
    with pytest.raises(ValidationError):
        ae.HitlRequestEvent.model_validate(hitl(message_id=None))
    ok = ae.HitlRequestEvent.model_validate(hitl(message_id=None, agent_session_id=str(SID)))
    assert ok.message_id is None


def test_hitl_optional_action() -> None:
    m = ae.HitlRequestEvent.model_validate(
        hitl(agent_session_id=str(SID), action={"kind": "EDIT", "view": {}})
    )
    assert m.action == {"kind": "EDIT", "view": {}}
    assert ae.HitlRequestEvent.model_validate(hitl()).action is None


def test_hitl_reversible_range() -> None:
    with pytest.raises(ValidationError):
        ae.HitlRequestEvent.model_validate(hitl(reversible=1.5))


# --- replay -------------------------------------------------------------------------


def test_replay_filters_orders_dedups() -> None:
    out = ae.replay_agent_events([ev(5), ev(2), ev(3), ev(3), ev(1)], 2)
    assert [e["seq"] for e in out] == [2, 3, 5]  # type: ignore[index]


def test_replay_empty() -> None:
    assert ae.replay_agent_events([], 1) == []
    assert ae.replay_agent_events([ev(1)], 2) == []


# --- coalescing ---------------------------------------------------------------------


def texts(events: list[Any]) -> list[str]:
    return [e["payload"].get("text", "") for e in events]


def test_coalesce_merges_consecutive_in_order() -> None:
    out = ae.coalesce_agent_events(
        [ev(1, "MESSAGE_CHUNK", "a"), ev(2, "MESSAGE_CHUNK", "b"), ev(3, "MESSAGE_CHUNK", "c")]
    )
    assert len(out) == 1
    assert out[0]["payload"]["text"] == "abc"  # type: ignore[index]
    assert out[0]["payload"]["merged_seq_to"] == 3  # type: ignore[index]
    assert out[0]["seq"] == 1  # type: ignore[index]


def test_coalesce_single_unchanged() -> None:
    e = ev(1, "MESSAGE_CHUNK", "a")
    out = ae.coalesce_agent_events([e])
    assert out == [e]
    assert "merged_seq_to" not in out[0]["payload"]  # type: ignore[index]


def test_coalesce_does_not_mix_kinds() -> None:
    out = ae.coalesce_agent_events(
        [ev(1, "MESSAGE_CHUNK", "a"), ev(2, "THOUGHT_CHUNK", "b"), ev(3, "THOUGHT_CHUNK", "c")]
    )
    assert texts(out) == ["a", "bc"]


def test_coalesce_other_kinds_never_merged() -> None:
    evs = [ev(1, "TOOL_CALL"), ev(2, "TOOL_CALL"), ev(3, "MESSAGE_CHUNK", "x"),
           ev(4, "TOOL_CALL"), ev(5, "MESSAGE_CHUNK", "y")]
    out = ae.coalesce_agent_events(evs)
    assert [e["seq"] for e in out] == [1, 2, 3, 4, 5]  # type: ignore[index]


def test_coalesce_empty() -> None:
    assert ae.coalesce_agent_events([]) == []


def test_coalesce_does_not_mutate_input() -> None:
    a, b = ev(1, "MESSAGE_CHUNK", "a"), ev(2, "MESSAGE_CHUNK", "b")
    ae.coalesce_agent_events([a, b])
    assert a["payload"] == {"text": "a"}


# --- live coalescer -----------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


@pytest.mark.asyncio
async def test_coalescer_rate_limit_and_order() -> None:
    sent: list[Any] = []

    async def send(e: Any) -> None:
        sent.append(e)

    clock = Clock()
    c = ae.ChunkCoalescer(send, interval=0.05, clock=clock)
    await c.push(ev(1, "MESSAGE_CHUNK", "a"))  # sent at once
    assert len(sent) == 1
    await c.push(ev(2, "MESSAGE_CHUNK", "b"))
    await c.push(ev(3, "MESSAGE_CHUNK", "c"))
    assert len(sent) == 1  # buffered
    await asyncio.sleep(0.15)
    assert texts(sent) == ["a", "bc"]
    await c.aclose()


@pytest.mark.asyncio
async def test_coalescer_non_chunk_flushes_buffer_first() -> None:
    sent: list[Any] = []

    async def send(e: Any) -> None:
        sent.append(e)

    clock = Clock()
    c = ae.ChunkCoalescer(send, interval=10.0, clock=clock)
    await c.push(ev(1, "MESSAGE_CHUNK", "a"))
    await c.push(ev(2, "MESSAGE_CHUNK", "b"))
    await c.push(ev(3, "TOOL_CALL"))
    assert [e["seq"] for e in sent] == [1, 2, 3]
    await c.aclose()


@pytest.mark.asyncio
async def test_coalescer_aclose_flushes() -> None:
    sent: list[Any] = []

    async def send(e: Any) -> None:
        sent.append(e)

    c = ae.ChunkCoalescer(send, interval=10.0, clock=Clock())
    await c.push(ev(1, "THOUGHT_CHUNK", "a"))
    await c.push(ev(2, "THOUGHT_CHUNK", "b"))
    await c.aclose()
    assert texts(sent) == ["a", "b"] or texts(sent) == ["ab"]
    assert "".join(texts(sent)) == "ab"


# --- agent_event_payload ------------------------------------------------------------


def test_agent_event_payload_mapping() -> None:
    p = ae.agent_event_payload(ev(4, "TOOL_CALL"))
    assert p["seq"] == 4
    assert p["agent_session_id"] == str(SID)
    assert p["event"]["kind"] == "TOOL_CALL"
    ae.AgentEventEnvelope.model_validate(p)


# --- withdrawal and desk.open -------------------------------------------------------


class FakeClient:
    def __init__(self, client_type: str, fail: bool = False) -> None:
        self.client_type = client_type
        self.fail = fail
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_event(self, type_: str, payload: dict[str, Any]) -> None:
        if self.fail:
            raise RuntimeError("down")
        self.sent.append((type_, payload))


@pytest.mark.asyncio
async def test_withdraw_skips_answerer() -> None:
    a, b, c = FakeClient("ANDROID"), FakeClient("DESKTOP"), FakeClient("DESKTOP")
    n = await ae.withdraw_hitl_request([a, b, c], answered_by=a, proposal_id=PID,
                                       agent_session_id=SID)
    assert n == 2
    assert a.sent == []
    assert b.sent[0][0] == "hitl.request.withdrawn"
    assert b.sent[0][1] == {"proposal_id": str(PID), "agent_session_id": str(SID)}


@pytest.mark.asyncio
async def test_withdraw_tolerates_failing_client() -> None:
    a, b, c = FakeClient("ANDROID"), FakeClient("DESKTOP", fail=True), FakeClient("DESKTOP")
    n = await ae.withdraw_hitl_request([a, b, c], answered_by=a, proposal_id=str(PID),
                                       agent_session_id=None)
    assert n == 1
    assert c.sent[0][1]["agent_session_id"] is None


@pytest.mark.asyncio
async def test_desk_open_only_desktops() -> None:
    phone, d1, d2 = FakeClient("ANDROID"), FakeClient("DESKTOP"), FakeClient("DESKTOP")
    req = ae.DeskOpenRequest(agent_session_id=SID, turn_index=3)
    n = await ae.open_on_desk([phone, d1, d2], req)
    assert n == 2
    assert phone.sent == []
    assert d1.sent == [("desk.open", {"agent_session_id": str(SID), "turn_index": 3})]


@pytest.mark.asyncio
async def test_desk_open_no_desktops() -> None:
    assert await ae.open_on_desk([FakeClient("ANDROID")],
                                 ae.DeskOpenRequest(agent_session_id=SID, turn_index=0)) == 0


# --- subscribe_agent_session --------------------------------------------------------


class FakeL3:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows
        self.args: tuple[Any, ...] = ()

    async def fetchall(self, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
        self.args = params
        return [r for r in self.rows if r[0] >= params[1]]


class FakeGateway:
    def __init__(self) -> None:
        self.subs: list[Any] = []
        self.unsubscribed = False

    def subscribe(self, session_id: str, subscriber: Any) -> Any:
        self.subs.append(subscriber)

        def un() -> None:
            self.unsubscribed = True

        return un


def row(seq: int, kind: str = "TOOL_CALL", payload: str = "{}") -> tuple[Any, ...]:
    return (seq, 0, kind, 1000 + seq, payload)


@pytest.mark.asyncio
async def test_subscribe_replays_from_seq_in_order_then_live() -> None:
    l3 = FakeL3([row(1), row(2), row(3)])
    gw = FakeGateway()
    sent: list[tuple[str, dict[str, Any]]] = []

    async def send(t: str, p: dict[str, Any]) -> None:
        sent.append((t, p))

    unsub, _ = await ae.subscribe_agent_session(
        l3=l3, gateway=gw, send=send, agent_session_id=str(SID), from_seq=2  # type: ignore[arg-type]
    )
    assert [p["seq"] for _, p in sent] == [2, 3]
    assert all(t == "agent.event" for t, _ in sent)
    assert len(gw.subs) == 1

    live = (await ae.load_stored_events(FakeL3([row(4)]), str(SID), 1))[0]  # type: ignore[arg-type]
    await gw.subs[0](live)
    assert [p["seq"] for _, p in sent] == [2, 3, 4]
    # duplicate of an already-sent seq is dropped
    await gw.subs[0](live)
    assert [p["seq"] for _, p in sent] == [2, 3, 4]

    await unsub()
    assert gw.unsubscribed


@pytest.mark.asyncio
async def test_load_stored_events_parses_rows() -> None:
    out = await ae.load_stored_events(
        FakeL3([row(1, "MESSAGE_CHUNK", '{"text": "hi"}')]), str(SID), 1  # type: ignore[arg-type]
    )
    assert out[0].payload == {"text": "hi"}
    assert out[0].seq == 1
    assert out[0].kind.value == "MESSAGE_CHUNK"
