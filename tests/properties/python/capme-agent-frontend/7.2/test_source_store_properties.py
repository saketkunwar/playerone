"""Locked Hypothesis harness for task 7.2, SourceStore (A9).

Property IR
===========

A15 / Span fidelity
    Given any UTF-8 source text, including multi-byte characters and page-marker
    text, every span emitted by SourceStore segmentation has UTF-8 character
    boundary offsets.  Reading the snapshot bytes at those offsets decodes to
    exactly the span text.

A16 / Immutable snapshots keep old offsets valid
    Given a source title and any sequence of edits, each changed content gets
    its content-addressed snapshot.  The title resolves to the newest snapshot,
    while every span obtained from an earlier snapshot continues to read the
    original bytes.  Earlier snapshots remain readable after later edits.

The small signature adapters below only accommodate the storage-plumbing
choices allowed by the A9 protocol (for example, whether a project id is held
by the store or passed to ``register``).  The assertions exercise the required
observable protocol, rather than a particular database implementation.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import tempfile
from collections.abc import AsyncIterable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st


PROJECT_ID = "00000000-0000-4000-8000-000000000007"


@contextmanager
def _fresh_dir() -> Iterator[Path]:
    """A new empty directory per generated example.

    pytest's ``tmp_path`` is function-scoped and is shared by every example of a
    ``@given`` test, which Hypothesis rejects (FailedHealthCheck) and which would
    leak store state between examples.  Arbiter fix, DISPUTE_RESOLUTION.md 7.2.
    """

    with tempfile.TemporaryDirectory(prefix="capme-a9-") as name:
        yield Path(name)


@st.composite
def utf8_documents(draw: st.DrawFn) -> str:
    """Generate prose that exercises UTF-8 boundaries and page markers."""

    atoms = st.sampled_from(
        [
            "alpha",
            "beta",
            "café",
            "naïve",
            "東京",
            "данные",
            "🙂",
            " . ",
            "? ",
            "! ",
            "\n\n",
            "\n",
            "\f[page 1]\n",
            "\f[page 2]\n",
        ]
    )
    suffix = draw(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=80))
    body = "".join(draw(st.lists(atoms, min_size=1, max_size=35)))
    # Keep the generated input non-empty and ensure at least one segment-shaped
    # boundary even when the random list contains only whitespace or markers.
    return f"Source sentence. {body} {suffix} Final sentence."


def _run(value: Any) -> Any:
    """Resolve an async protocol result without imposing an event-loop fixture."""

    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def _materialize(value: Any) -> list[Any]:
    """Materialize list-like, async-iterable, and awaitable protocol results."""

    value = _run(value)
    if isinstance(value, AsyncIterable):
        async def collect() -> list[Any]:
            return [item async for item in value]

        return asyncio.run(collect())
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes, Mapping)):
        return list(value)
    return [value]


def _field(value: Any, *names: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        for name in names:
            if name in value:
                return value[name]
    for name in names:
        if hasattr(value, name):
            return getattr(value, name)
    return default


def _source_id(value: Any) -> str:
    result = _field(value, "source_id", "id")
    if result is None and isinstance(value, (str, bytes)):
        result = value.decode() if isinstance(value, bytes) else value
    assert result is not None, f"register/resolve result has no source_id: {value!r}"
    return str(result)


def _span(value: Any, fallback_source_id: str) -> tuple[str, int, int, str]:
    """Normalize the documented span row into source id/start/end/text."""

    source_id = _field(value, "source_id", default=fallback_source_id)
    start = _field(value, "byte_start", "start")
    end = _field(value, "byte_end", "end")
    text = _field(value, "text", "span_text", "value")
    if isinstance(value, (tuple, list)):
        if len(value) == 4:
            source_id, start, end, text = value
        elif len(value) == 3:
            if isinstance(value[0], int):
                start, end, text = value
            else:
                text, start, end = value
    assert isinstance(start, int) and isinstance(end, int), f"invalid span offsets: {value!r}"
    assert isinstance(text, str), f"invalid span text: {value!r}"
    return str(source_id), start, end, text


def _new_store(tmp_path: Path) -> Any:
    from capme.sources.store import LocalFileSourceStore

    # A9 leaves the persistence objects as implementation details.  Supply
    # only the documented path/project concepts, and fail loudly for a new
    # required constructor concept rather than silently weakening the test.
    signature = inspect.signature(LocalFileSourceStore)
    values: dict[str, Any] = {
        "project_id": PROJECT_ID,
        "data_dir": tmp_path / "data",
        "snapshot_dir": tmp_path / "data" / "sources",
        "sources_dir": tmp_path / "data" / "sources",
        "db_path": tmp_path / "capme_l4.db",
        "l4_path": tmp_path / "capme_l4.db",
    }
    kwargs: dict[str, Any] = {}
    for name, parameter in signature.parameters.items():
        if name in values:
            kwargs[name] = values[name]
        elif (
            parameter.default is inspect.Parameter.empty
            and parameter.kind
            in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
        ):
            raise AssertionError(
                f"LocalFileSourceStore has undocumented required constructor parameter {name!r}"
            )
    try:
        return LocalFileSourceStore(**kwargs)
    except TypeError:
        # A positional root/data-dir constructor is also compatible with the
        # storage protocol and is kept as a strict fallback for that shape.
        return LocalFileSourceStore(tmp_path / "data")


def _register(store: Any, title: str, text: str) -> str:
    method = getattr(store, "register")
    signature = inspect.signature(method)
    values: dict[str, Any] = {
        "project_id": PROJECT_ID,
        "project": PROJECT_ID,
        "title": title,
        "source_title": title,
        "text": text,
        "content": text,
        "body": text,
        "kind": "text",
        "origin_path": "notes.txt",
        "path": "notes.txt",
    }
    kwargs: dict[str, Any] = {}
    for name, parameter in signature.parameters.items():
        if name in values:
            kwargs[name] = values[name]
        elif parameter.default is inspect.Parameter.empty:
            raise AssertionError(f"register has undocumented required parameter {name!r}")
    return _source_id(_run(method(**kwargs)))


def _resolve(store: Any, title: str) -> str:
    method = getattr(store, "resolve")
    signature = inspect.signature(method)
    values = {
        "project_id": PROJECT_ID,
        "project": PROJECT_ID,
        "title": title,
        "source_title": title,
    }
    kwargs = {name: values[name] for name in signature.parameters if name in values}
    result = _run(method(**kwargs))
    return _source_id(result)


def _read(store: Any, source_id: str, start: int, end: int) -> bytes:
    method = getattr(store, "read_bytes")
    signature = inspect.signature(method)
    values = {
        "source_id": source_id,
        "id": source_id,
        "byte_start": start,
        "start": start,
        "byte_end": end,
        "end": end,
    }
    kwargs = {name: values[name] for name in signature.parameters if name in values}
    result = _run(method(**kwargs))
    assert isinstance(result, bytes), f"read_bytes must return bytes, got {type(result)!r}"
    return result


def _segments(store: Any, source_id: str) -> list[Any]:
    method = getattr(store, "segments")
    signature = inspect.signature(method)
    values = {
        "source_id": source_id,
        "id": source_id,
        "limit": 1000,
    }
    kwargs = {name: values[name] for name in signature.parameters if name in values}
    return _materialize(method(**kwargs))


@settings(max_examples=80, deadline=None)
@given(document=utf8_documents())
def test_a15_every_segment_has_faithful_utf8_offsets(document: str) -> None:
    """A15: all segmented spans round-trip through immutable snapshot bytes."""

    with _fresh_dir() as tmp_path:
        _check_a15(tmp_path, document)


def _check_a15(tmp_path: Path, document: str) -> None:
    store = _new_store(tmp_path)
    source_id = _register(store, "notes.txt", document)
    raw = document.encode("utf-8")
    spans = [_span(row, source_id) for row in _segments(store, source_id)]
    assert spans, "a non-empty registered document must produce at least one segment"

    for returned_source_id, start, end, span_text in spans:
        assert returned_source_id == source_id
        assert 0 <= start <= end <= len(raw)
        selected = _read(store, returned_source_id, start, end)
        assert selected.decode("utf-8") == span_text
        assert selected == raw[start:end]
        # Decoding both prefixes proves that neither offset splits a UTF-8
        # code point.  The complete range check above proves span fidelity.
        raw[:start].decode("utf-8")
        raw[:end].decode("utf-8")


@settings(max_examples=60, deadline=None)
@given(edits=st.lists(utf8_documents(), min_size=2, max_size=5, unique=True))
def test_a16_edits_keep_prior_snapshot_spans_readable(edits: list[str]) -> None:
    """A16: title moves forward while source-id-addressed history is stable."""

    with _fresh_dir() as tmp_path:
        _check_a16(tmp_path, edits)


def _check_a16(tmp_path: Path, edits: list[str]) -> None:
    store = _new_store(tmp_path)
    title = "notes.txt"
    history: list[tuple[str, bytes, list[tuple[str, int, int, str]]]] = []

    for document in edits:
        source_id = _register(store, title, document)
        raw = document.encode("utf-8")
        spans = [_span(row, source_id) for row in _segments(store, source_id)]
        assert spans
        history.append((source_id, raw, spans))

        # Source ids are content addressed, not edit/version counters.
        assert source_id == hashlib.sha256(raw).hexdigest()
        assert _resolve(store, title) == source_id

        for old_source_id, old_raw, old_spans in history:
            for returned_source_id, start, end, span_text in old_spans:
                assert returned_source_id == old_source_id
                assert _read(store, old_source_id, start, end) == old_raw[start:end]
                assert _read(store, old_source_id, start, end).decode("utf-8") == span_text

    assert len({source_id for source_id, _, _ in history}) == len(history)
