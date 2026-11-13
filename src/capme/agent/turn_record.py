"""Turn_Record (design component A5; Req 7.1 to 7.9).

A Turn_Record is a UTF-8 JSON Lines document: a header line, event/raw/decision/span lines
in append order, and a footer line written at close. ``record_sha256`` is the SHA-256 of
all bytes. The header carries ``prev_record_sha256``, so each hash covers its link to the
previous record (hash-chain invariant, Req 7.9).

The in-memory ``TurnRecord`` is synchronous. ``store_turn_record`` persists a closed record
to L3 (lines appended during the turn by ``flush_turn_record_lines``, then the
``turn_records`` row and the final mark, byte spans), registers it in the SourceStore as
``turn/<agent_session_id>/<turn_index>`` and indexes it in L4 through that registration.
Immutability after storage comes from the L3 triggers in ``migrations/l3/0002_agent.sql``.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, Protocol

from capme.memory.l3 import L3Store
from capme.security.redact import MARKER, redact_with, secret_values_in_use
from capme.sources.segments import line_segments
from capme.sources.store import LocalFileSourceStore, source_id_of

ZERO_HASH = "0" * 64
MAX_EVENT_BYTES = 1 << 20
_TRUNCATION_OVERHEAD = 64  # room for the "truncated" and "full_bytes" keys
RECORD_VERSION = 1

__all__ = [
    "MAX_EVENT_BYTES",
    "ZERO_HASH",
    "TurnRecord",
    "TurnRecordClosedError",
    "TurnRecordError",
    "canonical_line",
    "flush_turn_record_lines",
    "store_turn_record",
    "verify_hash_chain",
]


class TurnRecordError(Exception):
    """Misuse of a Turn_Record or a failed storage step."""


class TurnRecordClosedError(TurnRecordError):
    """A closed Turn_Record rejects every change (Req 7.4)."""


def canonical_line(obj: Mapping[str, Any]) -> str:
    """One canonical JSONL line, newline included."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n"


def _utf8_prefix(text: str, limit: int) -> str:
    """Longest prefix of ``text`` whose UTF-8 encoding is at most ``limit`` bytes."""
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[: max(limit, 0)].decode("utf-8", errors="ignore")


def _json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def _truncate_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Cut an oversized payload to 1 MiB and add ``truncated`` and ``full_bytes`` (Req 7.7)."""
    total = _json_size(payload)
    if total <= MAX_EVENT_BYTES:
        return payload
    strings = {k: v for k, v in payload.items() if isinstance(v, str)}
    if not strings:
        text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        strings = {"text": text}
        payload = {}
    key = max(strings, key=lambda k: len(strings[k].encode("utf-8")))
    original = strings[key]
    full_bytes = len(original.encode("utf-8"))
    rest = {k: v for k, v in payload.items() if k != key}
    rest[key] = ""
    budget = MAX_EVENT_BYTES - _json_size(rest) - _TRUNCATION_OVERHEAD
    prefix = _utf8_prefix(original, budget)
    # JSON escaping can make the prefix longer than its raw bytes; shrink until it fits.
    while prefix and _json_size(prefix) - 2 > budget:
        excess = _json_size(prefix) - 2 - budget
        prefix = _utf8_prefix(prefix, max(len(prefix.encode("utf-8")) - excess, 0))
    out = {k: v for k, v in payload.items() if k != key}
    out[key] = prefix
    out["truncated"] = True
    out["full_bytes"] = full_bytes
    return out


class TurnRecord:
    """An open-then-closed Turn_Record. Lines are redacted and truncated as they are added."""

    def __init__(
        self,
        agent_session_id: str,
        turn_index: int,
        prompt: str,
        device_class: str,
        started_at: str,
        prev_record_sha256: str = ZERO_HASH,
        *,
        input: str = "text",
        secret_values: Iterable[str] = (),
    ) -> None:
        if turn_index < 1:
            raise TurnRecordError("turn_index starts at 1")
        self.agent_session_id = agent_session_id
        self.turn_index = turn_index
        self.prev_record_sha256 = prev_record_sha256
        self._secrets = tuple(secret_values)
        self._lines: list[str] = []
        self._flushed = 0
        self._closed = False
        self._canonical: bytes | None = None
        self._add(
            {
                "type": "header",
                "v": RECORD_VERSION,
                "agent_session_id": agent_session_id,
                "turn_index": turn_index,
                "prompt": prompt,
                "input": input,
                "device_class": device_class,
                "started_at": started_at,
                "prev_record_sha256": prev_record_sha256,
            }
        )

    # --- redaction and line building -----------------------------------------------------

    def _values(self) -> tuple[str, ...]:
        return (*self._secrets, *secret_values_in_use())

    def _redact_value(self, value: Any) -> Any:
        if isinstance(value, str):
            return redact_with(value, self._values())
        if isinstance(value, Mapping):
            return {self._redact_value(str(k)): self._redact_value(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._redact_value(v) for v in value]
        return value

    def _add(self, obj: Mapping[str, Any]) -> None:
        redacted = self._redact_value(dict(obj))
        line = canonical_line(redacted)
        # Guard: a secret that collides with structure (a key or a type name) is still removed.
        line = redact_with(line, self._values())
        self._lines.append(line)

    def _require_open(self) -> None:
        if self._closed:
            raise TurnRecordClosedError("turn record is closed and immutable")

    # --- appends -------------------------------------------------------------------------

    def append_event(
        self,
        seq: int,
        kind: str | None = None,
        received_at: str | None = None,
        payload: Mapping[str, Any] | None = None,
    ) -> None:
        """Append one Agent_Event (Req 7.2). A mapping with the same keys is also accepted."""
        self._require_open()
        if isinstance(seq, Mapping):
            data = dict(seq)
            seq, kind = data["seq"], data["kind"]
            received_at, payload = data["received_at"], data.get("payload")
        if kind is None or received_at is None:
            raise TypeError("append_event needs seq, kind, received_at and payload")
        body = self._redact_value(dict(payload or {}))
        self._add(
            {
                "type": "event",
                "seq": seq,
                "kind": kind,
                "received_at": received_at,
                "payload": _truncate_payload(body),
            }
        )

    def append_raw(self, received_at: str | Mapping[str, Any], message: Mapping[str, Any] | None = None) -> None:
        """Append one raw upstream message (Req 7.2)."""
        self._require_open()
        if message is None:
            if not isinstance(received_at, Mapping):
                raise TypeError("append_raw needs received_at and message")
            message, received_at = received_at, ""
        self._add({"type": "raw", "received_at": received_at, "message": dict(message)})

    def append_decision(
        self,
        request_id: str,
        proposal_id: str | None,
        surface: str,
        option_kind: str,
        at: str,
    ) -> None:
        """Append one permission decision (Req 7.2)."""
        self._require_open()
        self._add(
            {
                "type": "decision",
                "request_id": request_id,
                "proposal_id": proposal_id,
                "surface": surface,
                "option_kind": option_kind,
                "at": at,
            }
        )

    def append_autonomy(
        self,
        request_id: str,
        autonomy: str,
        profile_sha256: str,
        decision: str,
        rule: str,
        at: str,
    ) -> None:
        """Append one Autonomy_Policy decision used in the turn (Req 25.7)."""
        self._require_open()
        self._add(
            {
                "type": "autonomy",
                "request_id": request_id,
                "autonomy": autonomy,
                "profile_sha256": profile_sha256,
                "decision": decision,
                "rule": rule,
                "at": at,
            }
        )

    def append_classification(self, tool_call_id: str, classification: str, at: str) -> None:
        """Append the end-of-turn classification of one completed tool call (Req 25.8)."""
        self._require_open()
        self._add(
            {
                "type": "classification",
                "tool_call_id": tool_call_id,
                "classification": classification,
                "at": at,
            }
        )

    def append_span(self, source_title: str, source_id: str, byte_start: int, byte_end: int) -> None:
        """Append one span the Span_Tool returned, so the Presenter can cite it (Req 13.5)."""
        self._require_open()
        self._add(
            {
                "type": "span",
                "source_title": source_title,
                "source_id": source_id,
                "byte_start": byte_start,
                "byte_end": byte_end,
            }
        )

    def close(
        self,
        stop_reason: str = "completed",
        ended_at: str = "",
        usage: Mapping[str, Any] | None = None,
    ) -> None:
        """Write the footer and fix the canonical bytes and hash (Req 7.3)."""
        self._require_open()
        self._add(
            {
                "type": "footer",
                "stop_reason": stop_reason,
                "ended_at": ended_at,
                "usage": dict(usage or {}),
            }
        )
        self._closed = True
        self._canonical = "".join(self._lines).encode("utf-8")

    # --- read side -----------------------------------------------------------------------

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def lines(self) -> tuple[str, ...]:
        return tuple(self._lines)

    def canonical_bytes(self) -> bytes:
        if self._canonical is None:
            raise TurnRecordError("turn record is not closed")
        return self._canonical

    @property
    def record_sha256(self) -> str | None:
        if self._canonical is None:
            return None
        return hashlib.sha256(self._canonical).hexdigest()

    @property
    def title(self) -> str:
        return f"turn/{self.agent_session_id}/{self.turn_index}"

    def unflushed_lines(self) -> list[tuple[int, str]]:
        """``(line_no, line)`` for lines not yet appended to L3 (line_no starts at 1)."""
        return [(n, self._lines[n - 1]) for n in range(self._flushed + 1, len(self._lines) + 1)]

    def mark_flushed(self, count: int) -> None:
        """Record that lines up to ``count`` are in L3."""
        self._flushed = max(self._flushed, min(count, len(self._lines)))

    def line_spans(self) -> list[tuple[int, int]]:
        """Byte range ``[start, end)`` of each line in the canonical bytes."""
        spans: list[tuple[int, int]] = []
        pos = 0
        for line in self._lines:
            size = len(line.encode("utf-8"))
            spans.append((pos, pos + size))
            pos += size
        return spans


class _Verifiable(Protocol):
    def canonical_bytes(self) -> bytes: ...


def _as_bytes(item: bytes | str | _Verifiable) -> bytes:
    if isinstance(item, bytes):
        return item
    if isinstance(item, str):
        return item.encode("utf-8")
    return item.canonical_bytes()


def _parse(data: bytes) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Return ``(header, footer)`` if ``data`` is a well-formed record, else ``None``."""
    try:
        text = data.decode("utf-8")
        lines = text.split("\n")
        if len(lines) < 3 or lines[-1] != "":
            return None
        docs = [json.loads(line) for line in lines[:-1]]
    except (UnicodeDecodeError, ValueError):
        return None
    if not all(isinstance(d, dict) for d in docs):
        return None
    header, footer = docs[0], docs[-1]
    if header.get("type") != "header" or footer.get("type") != "footer":
        return None
    if any(d.get("type") in {"header", "footer"} for d in docs[1:-1]):
        return None
    if "\n".join(canonical_line(d).rstrip("\n") for d in docs) + "\n" != text:
        return None
    return header, footer


def verify_hash_chain(records: Sequence[bytes | str | _Verifiable]) -> bool:
    """Check a session's records in order (Req 7.9).

    Each record must be well formed and canonical, the first must link to 64 zeros, and each
    later record must carry the SHA-256 of the previous record's bytes. A changed, removed or
    reordered record breaks one of these checks. Edits to the last record are detected only if
    they break its structure, because no later record holds its hash; compare the last hash
    with the stored ``turn_records`` row to cover that case.
    """
    previous = ZERO_HASH
    expected_index: int | None = None
    for item in records:
        data = _as_bytes(item)
        parsed = _parse(data)
        if parsed is None:
            return False
        header, _footer = parsed
        if header.get("prev_record_sha256") != previous:
            return False
        index = header.get("turn_index")
        if not isinstance(index, int) or (expected_index is not None and index != expected_index):
            return False
        expected_index = index + 1
        previous = hashlib.sha256(data).hexdigest()
    return True


async def flush_turn_record_lines(record: TurnRecord, l3: L3Store) -> int:
    """Append the lines added since the last flush to ``turn_record_lines`` as non-final rows.

    Call while the turn runs (design A5). Lines are already redacted and truncated. Returns
    the number of lines written.
    """
    pending = record.unflushed_lines()
    if not pending:
        return 0
    sid, idx = record.agent_session_id, record.turn_index
    async with l3.write() as conn:
        await conn.executemany(
            "INSERT INTO turn_record_lines (agent_session_id, turn_index, line_no, line, final)"
            " VALUES (?, ?, ?, ?, 0)",
            [(sid, idx, n, line) for n, line in pending],
        )
    record.mark_flushed(pending[-1][0])
    return len(pending)


async def store_turn_record(
    record: TurnRecord,
    l3: L3Store,
    sources: LocalFileSourceStore,
    *,
    clock_ms: int | None = None,
) -> str:
    """Persist a closed record and register it as a source. Returns ``record_sha256``.

    Lines not yet appended are flushed first. One L3 transaction marks the lines final and
    writes the ``turn_records`` row. After commit the canonical text is registered (one segment
    per line) as ``turn/<agent_session_id>/<turn_index>`` (which indexes it
    in L4 FTS) and one span row per line is added.
    """
    if not record.closed:
        raise TurnRecordError("only a closed turn record can be stored")
    data = record.canonical_bytes()
    digest = hashlib.sha256(data).hexdigest()
    now = clock_ms if clock_ms is not None else int(time.time() * 1000)
    sid, idx = record.agent_session_id, record.turn_index
    await flush_turn_record_lines(record, l3)
    async with l3.write() as conn:
        await conn.execute(
            "UPDATE turn_record_lines SET final = 1 WHERE agent_session_id = ? AND turn_index = ?"
            " AND final = 0",
            (sid, idx),
        )
        await conn.execute(
            "INSERT INTO turn_records (agent_session_id, turn_index, record_sha256,"
            " prev_record_sha256, byte_length, source_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sid, idx, digest, record.prev_record_sha256, len(data), source_id_of(data), now),
        )
    text = data.decode("utf-8")
    rec = await sources.register(
        record.title, text, kind="TURN_RECORD", segments=line_segments(text)
    )
    async with l3.write() as conn:
        await conn.executemany(
            "INSERT INTO turn_record_spans (agent_session_id, turn_index, source_id, byte_start,"
            " byte_end) VALUES (?, ?, ?, ?, ?)",
            [(sid, idx, rec.source_id, a, b) for a, b in record.line_spans()],
        )
    return digest


_ = MARKER  # re-exported for callers that assert on the redaction marker
