"""A replay is contiguous even when a ``seq`` was never stored (client gap loop, 2026-11-21)."""

from __future__ import annotations

from uuid import uuid4

from capme.agent.models import AgentEvent, AgentEventKind
from capme.bridge.agent_events import MISSING_EVENT_PAYLOAD, fill_seq_holes

SID = uuid4()


def _ev(seq: int, turn: int = 1) -> AgentEvent:
    return AgentEvent(
        agent_session_id=SID, turn_index=turn, seq=seq, received_at=seq * 10,
        kind=AgentEventKind.STATUS, payload={"status": "IDLE"},
    )


def test_hole_between_events_is_filled() -> None:
    out = fill_seq_holes([_ev(1), _ev(2), _ev(5)])
    assert [e.seq for e in out] == [1, 2, 3, 4, 5]  # type: ignore[union-attr]
    assert out[2].kind is AgentEventKind.RAW  # type: ignore[union-attr]
    assert out[2].payload == MISSING_EVENT_PAYLOAD  # type: ignore[union-attr]
    assert out[2].turn_index == 1  # type: ignore[union-attr]


def test_hole_before_first_returned_event_is_filled_from_from_seq() -> None:
    # The client asks from 671; 671 was never stored, so the replay starts at 672.
    out = fill_seq_holes([_ev(672, turn=0)], from_seq=671)
    assert [e.seq for e in out] == [671, 672]  # type: ignore[union-attr]
    assert out[0].kind is AgentEventKind.RAW  # type: ignore[union-attr]


def test_contiguous_and_empty_replays_are_unchanged() -> None:
    events = [_ev(3), _ev(4)]
    assert fill_seq_holes(events, from_seq=3) == events
    assert fill_seq_holes([], from_seq=9) == []
