"""Locked Hypothesis harness for task 28.2, Property A21.

Property IR
-----------
Generated inputs are timed Agent_Event milestones.  PERMISSION_REQUEST and
UNGATED are high-priority events; TURN_END, STALLED, FAILED, BUDGET_WARNING,
and BUDGET_EXHAUSTED are ordinary events; MESSAGE_CHUNK is streamed agent
text.  The oracle requires that:

* high-priority events reach ``say`` in arrival order;
* ordinary events are separated by at least 15 seconds;
* an ordinary event arriving during the quiet period replaces the previous
  pending ordinary event, and only the latest pending event is eventually
  spoken; and
* MESSAGE_CHUNK text never reaches ``say``.

The adapter below accepts the small spelling variations used by the backend
stub (``enqueue``/``schedule``/``submit`` and ``flush``/``tick``).  It does
not provide a fallback scheduler: an implementation with no scheduler API
fails the harness.
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable

from hypothesis import given, settings, strategies as st


_HIGH_PRIORITY = ("PERMISSION_REQUEST", "UNGATED")
_ORDINARY = (
    "TURN_END",
    "STALLED",
    "FAILED",
    "BUDGET_WARNING",
    "BUDGET_EXHAUSTED",
)
_KINDS = _HIGH_PRIORITY + _ORDINARY + ("MESSAGE_CHUNK",)


@dataclass(frozen=True)
class _InputEvent:
    kind: str
    text: str
    at: float


class _Clock:
    def __init__(self) -> None:
        self.value = 0.0

    def now(self) -> float:
        return self.value


class _CompletedAwaitable:
    """A result which is valid for both sync and async voice gateways."""

    def __await__(self):  # type: ignore[no-untyped-def]
        if False:
            yield None
        return None


class _VoiceSink:
    def __init__(self, clock: _Clock) -> None:
        self.clock = clock
        self.calls: list[tuple[float, str]] = []

    def say(self, *args: Any, **kwargs: Any) -> _CompletedAwaitable:
        value: Any = args[0] if args else kwargs.get("text", "")
        if not isinstance(value, str):
            value = getattr(value, "text", value)
        self.calls.append((self.clock.value, str(value)))
        return _CompletedAwaitable()

    def interrupt(self, *args: Any, **kwargs: Any) -> _CompletedAwaitable:
        return _CompletedAwaitable()


def _run(value: Any) -> Any:
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def _make_scheduler(module: Any, sink: _VoiceSink, clock: _Clock) -> Any:
    scheduler_type = getattr(module, "MilestoneScheduler", None)
    assert scheduler_type is not None, (
        "capme.agent.voice must export MilestoneScheduler"
    )

    attempts = (
        {"say": sink.say, "clock": clock.now},
        {"speak": sink.say, "clock": clock.now},
        {"voice_gateway": sink, "clock": clock.now},
        {"gateway": sink, "clock": clock.now},
        {"say": sink.say},
        {"speak": sink.say},
        {"voice_gateway": sink},
        {"gateway": sink},
    )
    errors: list[TypeError] = []
    for kwargs in attempts:
        try:
            return scheduler_type(**kwargs)
        except TypeError as error:
            errors.append(error)
    for args in ((sink.say, clock.now), (sink.say,), (sink,)):
        try:
            return scheduler_type(*args)
        except TypeError as error:
            errors.append(error)
    raise AssertionError(
        "MilestoneScheduler could not be constructed with a voice sink and "
        "clock"
    ) from errors[-1]


def _event_object(event: _InputEvent) -> SimpleNamespace:
    # Keep aliases so the locked contract remains usable with either the
    # Agent_Event vocabulary (kind) or a scheduler vocabulary (event_type).
    return SimpleNamespace(
        kind=event.kind,
        type=event.kind,
        event_type=event.kind,
        milestone_type=event.kind,
        text=event.text,
        content=event.text,
        at=event.at,
        timestamp=event.at,
    )


def _call_with_event_method(
    scheduler: Any,
    names: tuple[str, ...],
    event: _InputEvent,
    now: float,
) -> bool:
    method: Callable[..., Any] | None = None
    for name in names:
        candidate = getattr(scheduler, name, None)
        if callable(candidate):
            method = candidate
            break
    if method is None:
        return False

    signature = inspect.signature(method)
    parameters = signature.parameters
    event_value = _event_object(event)
    kwargs: dict[str, Any] = {}
    positional: list[Any] = []
    has_event_parameter = False

    for parameter in parameters.values():
        if parameter.kind in (
            inspect.Parameter.VAR_POSITIONAL,
            inspect.Parameter.VAR_KEYWORD,
        ):
            continue
        name = parameter.name.lower()
        if name in {"event", "milestone", "agent_event", "item"}:
            kwargs[parameter.name] = event_value
            has_event_parameter = True
        elif name in {"kind", "type", "event_type", "milestone_type"}:
            kwargs[parameter.name] = event.kind
        elif name in {"text", "content", "message"}:
            kwargs[parameter.name] = event.text
        elif name in {"at", "now", "timestamp", "time"}:
            kwargs[parameter.name] = now

    if not has_event_parameter and not kwargs:
        # A positional-only or unannotated one-argument API receives the
        # same event object as the named-event API.
        positional = [event_value]
    elif not has_event_parameter and not any(
        name in parameters for name in ("kind", "type", "event_type", "milestone_type")
    ):
        positional = [event_value]
        kwargs = {
            key: value
            for key, value in kwargs.items()
            if key in {"now", "at", "timestamp", "time"}
        }

    _run(method(*positional, **kwargs))
    return True


def _submit(scheduler: Any, event: _InputEvent, now: float) -> None:
    assert _call_with_event_method(
        scheduler,
        ("enqueue", "schedule", "submit", "add", "on_milestone", "handle"),
        event,
        now,
    ), "MilestoneScheduler must expose an enqueue/schedule operation"


def _flush(scheduler: Any, now: float) -> None:
    method_names = ("flush", "drain", "tick", "run_due", "process_due", "advance")
    for name in method_names:
        method = getattr(scheduler, name, None)
        if not callable(method):
            continue
        signature = inspect.signature(method)
        if any(
            parameter.name.lower() in {"now", "at", "timestamp", "time"}
            for parameter in signature.parameters.values()
        ):
            _run(method(now=now))
        else:
            _run(method())
        return
    raise AssertionError(
        "MilestoneScheduler must expose flush/tick so a deterministic clock "
        "can release the latest pending milestone"
    )


def _events() -> st.SearchStrategy[list[_InputEvent]]:
    @st.composite
    def make(draw: Callable[..., Any]) -> list[_InputEvent]:
        kinds = draw(st.lists(st.sampled_from(_KINDS), min_size=1, max_size=35))
        gaps = draw(st.lists(st.integers(min_value=0, max_value=20), min_size=len(kinds), max_size=len(kinds)))
        texts = draw(
            st.lists(
                st.text(
                    alphabet=st.characters(
                        blacklist_categories=("Cs",),
                        blacklist_characters="\x00\n\r",
                    ),
                    min_size=1,
                    max_size=24,
                ),
                min_size=len(kinds),
                max_size=len(kinds),
            )
        )
        at = 0
        result: list[_InputEvent] = []
        for index, (kind, gap, text) in enumerate(zip(kinds, gaps, texts)):
            at += gap
            # The trailing "#<index>" makes every event text unique, so the
            # text-based checks below can attribute each ``say`` call to
            # exactly one input event.  Without it, two events of different
            # kinds that share a text (for example a PERMISSION_REQUEST and
            # a MESSAGE_CHUNK both "0") make a correct scheduler look as if
            # it spoke streamed text (arbiter resolution, task 28.2).
            result.append(_InputEvent(kind, f"{text}#{index}", float(at)))
        return result

    return make()


def _oracle(events: list[_InputEvent]) -> list[tuple[float, str]]:
    result: list[tuple[float, str]] = []
    last_ordinary: float | None = None
    pending: _InputEvent | None = None

    def release(at: float) -> None:
        nonlocal last_ordinary, pending
        if pending is not None and last_ordinary is not None and at - last_ordinary >= 15:
            result.append((at, pending.text))
            last_ordinary = at
            pending = None

    for event in events:
        release(event.at)
        if event.kind in _HIGH_PRIORITY:
            result.append((event.at, event.text))
        elif event.kind in _ORDINARY:
            if last_ordinary is None or event.at - last_ordinary >= 15:
                result.append((event.at, event.text))
                last_ordinary = event.at
                pending = None
            else:
                pending = event
        # MESSAGE_CHUNK deliberately has no branch in the oracle.

    if events:
        release(events[-1].at + 15)
    return result


@settings(max_examples=60, deadline=None)
@given(_events())
def test_kinetic_milestones_follow_a21(events: list[_InputEvent]) -> None:
    """Permission/ungated priority, 15-second ordinary spacing, latest-only."""
    from capme.agent import voice

    clock = _Clock()
    sink = _VoiceSink(clock)
    scheduler = _make_scheduler(voice, sink, clock)

    for event in events:
        clock.value = event.at
        _flush(scheduler, event.at)
        _submit(scheduler, event, event.at)
        _flush(scheduler, event.at)
    clock.value = events[-1].at + 15
    _flush(scheduler, clock.value)

    expected = _oracle(events)
    assert sink.calls == expected

    ordinary_calls = [
        (at, text)
        for at, text in sink.calls
        if text in {event.text for event in events if event.kind in _ORDINARY}
    ]
    assert all(
        later_at - earlier_at >= 15
        for (earlier_at, _), (later_at, _) in zip(ordinary_calls, ordinary_calls[1:])
    )
    assert not any(
        text in {event.text for event in events if event.kind == "MESSAGE_CHUNK"}
        for _, text in sink.calls
    )
