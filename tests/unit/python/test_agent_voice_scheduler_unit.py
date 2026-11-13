from types import SimpleNamespace

from capme.agent.voice import MilestoneScheduler, ack_for_turn, agent_intent


def _ev(kind: str, text: str) -> SimpleNamespace:
    return SimpleNamespace(kind=kind, text=text)


def test_spacing_latest_pending_and_chunks_dropped() -> None:
    spoken: list[tuple[float, str]] = []
    now = [0.0]
    s = MilestoneScheduler(lambda t, **_: spoken.append((now[0], t)), lambda: now[0])
    s.enqueue(_ev("TURN_END", "a"))
    now[0] = 5
    s.enqueue(_ev("FAILED", "b"))
    s.enqueue(_ev("STALLED", "c"))
    s.enqueue(_ev("MESSAGE_CHUNK", "x"))
    s.enqueue(_ev("PERMISSION_REQUEST", "p"))
    now[0] = 16
    s.flush()
    assert spoken == [(0.0, "a"), (5, "p"), (16, "c")]


def test_ack_cycles_and_intents() -> None:
    assert [ack_for_turn(i) for i in range(4)] == ["On it.", "Working on it.", "Started.", "On it."]
    assert agent_intent("status") == "status"
    assert agent_intent("approve") == "approve"
