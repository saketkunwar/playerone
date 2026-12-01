"""One source of time and of message ids, so a demo can be recorded the same way every time.

Normally ``now`` is the real time and ``new_uuid`` is random. ``fixed`` swaps in a clock that starts
at a given moment and moves forward one step per call, and ids made from a name and a counter. A
recording made under ``fixed`` from saved model answers is identical every time it is made.
"""

from __future__ import annotations

import hashlib
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

_now: Callable[[], datetime] = lambda: datetime.now(UTC)  # noqa: E731
_new_uuid: Callable[[], uuid.UUID] = uuid.uuid4


def now() -> datetime:
    return _now()


def new_uuid() -> uuid.UUID:
    return _new_uuid()


@contextmanager
def fixed(start: datetime, step: timedelta, namespace: str) -> Iterator[None]:
    """Time that starts at ``start`` and advances ``step`` per call; version 4 ids derived from ``namespace``."""
    global _now, _new_uuid
    lock = threading.Lock()
    ticks = 0
    made = 0

    def tick() -> datetime:
        nonlocal ticks
        with lock:
            moment = start + ticks * step
            ticks += 1
        return moment

    def next_uuid() -> uuid.UUID:
        nonlocal made
        with lock:
            made += 1
            digest = hashlib.sha256(f"{namespace}:{made}".encode()).digest()
        return uuid.UUID(bytes=digest[:16], version=4)  # the engine accepts only version 4 ids

    saved = (_now, _new_uuid)
    _now, _new_uuid = tick, next_uuid
    try:
        yield
    finally:
        _now, _new_uuid = saved
