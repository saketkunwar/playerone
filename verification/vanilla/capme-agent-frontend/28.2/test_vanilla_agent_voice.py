"""Vanilla tests for agent voice (task 28.2, A14; Req 15.1, 15.3, 15.4)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from capme.agent.facts import ActionFact, CheckFact, FileFact, TurnFacts
from capme.agent.voice import (
    ACKS,
    MilestoneScheduler,
    ReadBackController,
    ack_for_turn,
    agent_intent,
    direct_backend_fallback,
    facts_sentence,
    permission_text,
    status_sentence,
    turn_end_text,
)


def ev(kind: str, text: str) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, text=text)


def make_sched():
    spoken: list[str] = []
    return MilestoneScheduler(say=spoken.append, clock=lambda: 0.0), spoken


# ---- acks and templates
def test_acks_cycle():
    assert [ack_for_turn(i) for i in range(4)] == ["On it.", "Working on it.", "Started.", "On it."]
    assert ACKS == ("On it.", "Working on it.", "Started.")


def test_facts_sentence_default():
    assert facts_sentence(TurnFacts(stop_reason="end")) == "Turn done. 0 files changed, 0 approvals, tests not run."


def test_facts_sentence_counts():
    f = TurnFacts(
        stop_reason="end",
        files=(FileFact("a", "M"),),
        actions=(ActionFact("ALLOWED", "x", "s"), ActionFact("REJECTED", "x", "s")),
        checks=(CheckFact("t", 0, False),),
    )
    assert facts_sentence(f) == "Turn done. 1 file changed, 1 approval, tests passing."


def test_facts_sentence_failing():
    f = TurnFacts(stop_reason="end", checks=(CheckFact("t", 1, False),))
    assert facts_sentence(f).endswith("tests failing.")


def test_permission_text():
    assert permission_text("HIGH", "run rm") == "HIGH approval: run rm"


def test_status_sentence():
    assert status_sentence("RUNNING", None) == "Session running."
    assert status_sentence("RUNNING", TurnFacts(stop_reason="e")).startswith("Session running. Turn done.")


def test_turn_end_text_headline_within_20s():
    f = TurnFacts(stop_reason="e")
    assert turn_end_text("All good", f, seconds_since_turn_end=20.0) == "All good"
    assert turn_end_text("All good", f, seconds_since_turn_end=20.1) == facts_sentence(f)
    assert turn_end_text(None, f, seconds_since_turn_end=1.0) == facts_sentence(f)


def test_agent_intent():
    assert agent_intent("status") == "status"
    assert agent_intent("Approve.") == "approve"
    assert agent_intent("decline") == "decline"
    assert agent_intent("pin for desk") == "pin"
    assert agent_intent("fix the bug") is None


# ---- milestone scheduler
def test_priority_spoken_at_once_in_order():
    s, spoken = make_sched()
    s.enqueue(ev("PERMISSION_REQUEST", "p1"), now=0)
    s.enqueue(ev("UNGATED", "u1"), now=0.1)
    s.enqueue(ev("PERMISSION_REQUEST", "p2"), now=0.2)
    assert spoken == ["p1", "u1", "p2"]


def test_first_ordinary_spoken_immediately():
    s, spoken = make_sched()
    s.enqueue(ev("TURN_END", "done"), now=100)
    assert spoken == ["done"]


def test_ordinary_spaced_and_latest_kept():
    s, spoken = make_sched()
    s.enqueue(ev("TURN_END", "a"), now=0)
    s.enqueue(ev("STALLED", "b"), now=5)
    s.enqueue(ev("FAILED", "c"), now=6)
    assert spoken == ["a"]
    assert s.pending == "c"
    assert s.next_due_at == 15
    s.flush(now=14.9)
    assert spoken == ["a"]
    s.flush(now=15)
    assert spoken == ["a", "c"]
    assert s.pending is None


def test_spacing_exactly_15_speaks():
    s, spoken = make_sched()
    s.enqueue(ev("BUDGET_WARNING", "a"), now=0)
    s.enqueue(ev("BUDGET_EXHAUSTED", "b"), now=15)
    assert spoken == ["a", "b"]


def test_priority_does_not_reset_spacing():
    s, spoken = make_sched()
    s.enqueue(ev("TURN_END", "a"), now=0)
    s.enqueue(ev("PERMISSION_REQUEST", "p"), now=10)
    s.enqueue(ev("FAILED", "f"), now=15)
    assert spoken == ["a", "p", "f"]


def test_message_chunk_never_spoken():
    s, spoken = make_sched()
    s.enqueue(ev("MESSAGE_CHUNK", "streamed"), now=0)
    s.flush(now=100)
    assert spoken == []
    assert s.pending is None


def test_chunk_does_not_disturb_pending():
    s, spoken = make_sched()
    s.enqueue(ev("TURN_END", "a"), now=0)
    s.enqueue(ev("FAILED", "b"), now=1)
    s.enqueue(ev("MESSAGE_CHUNK", "x"), now=2)
    assert s.pending == "b"
    assert spoken == ["a"]


def test_requires_sink():
    with pytest.raises(TypeError):
        MilestoneScheduler()


# ---- read-back controller
def make_ctl(turn=0):
    log: list = []

    async def say(text, key=None):
        log.append(("say", text, key))

    async def submit(p):
        log.append(("submit", p))

    sleeps: list[float] = []

    async def sleep(d):
        sleeps.append(d)

    c = ReadBackController(say=say, submit_prompt=submit, session_id="S", turn_index=lambda: turn, sleep=sleep)
    return c, log, sleeps


def test_readback_then_send_after_2s():
    c, log, sleeps = make_ctl(1)
    r = asyncio.run(c.on_transcript("fix the bug"))
    assert r == "sent"
    assert sleeps == [2.0]
    assert log == [
        ("say", "Sending: fix the bug", "readback:S"),
        ("submit", "fix the bug"),
        ("say", "Working on it.", "ack"),
    ]
    assert c.pending is None


def test_stop_without_pending_is_not_cancel():
    c, log, _ = make_ctl()
    # a stop phrase with nothing pending is treated as a normal transcript
    asyncio.run(c.on_transcript("stop"))
    assert ("say", "Cancelled.", None) not in log


def test_stop_during_delay_cancels():
    log: list = []

    async def run():
        gate = asyncio.Event()

        async def say(text, key=None):
            log.append(("say", text))

        async def submit(p):
            log.append(("submit", p))

        async def sleep(d):
            await gate.wait()

        c = ReadBackController(say=say, submit_prompt=submit, session_id="S", sleep=sleep)
        t = asyncio.create_task(c.on_transcript("do it"))
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert c.pending == "do it"
        r2 = await c.on_transcript("stop")
        gate.set()
        r1 = await t
        return r1, r2

    r1, r2 = asyncio.run(run())
    assert r2 == "cancelled"
    assert r1 == "cancelled"
    assert ("say", "Cancelled.") in log
    assert not any(x[0] == "submit" for x in log)


# ---- direct backend fallback
def test_fallback():
    calls = []

    async def direct(p, t):
        calls.append((p, t))
        return "answer"

    assert asyncio.run(direct_backend_fallback("q", session_open=False, last_project="P", direct_turn=direct)) == "answer"
    assert calls == [("P", "q")]
    assert asyncio.run(direct_backend_fallback("q", session_open=True, last_project="P", direct_turn=direct)) is None
    assert asyncio.run(direct_backend_fallback("q", session_open=False, last_project=None, direct_turn=direct)) is None
