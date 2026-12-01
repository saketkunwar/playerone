"""A hash-chained log of what the notebook did, and a way to check it was not changed.

Every stored run, refused narration, clarification and profile save appends one event. An event
holds the SHA-256 of the previous event, so editing or removing any row breaks the chain from that
row on. A run's event also records a hash of the run's CSP and narration, so changing a stored run
is detected even if the log itself is left alone.

What this does not do: it cannot tell that the newest events were cut off the end, or that the whole
database was swapped for another consistent one. Note the ``head_hash`` somewhere else (it is printed
by ``ledger verify``) to catch that.

This is not the engine's ``capme/ledger``, which tracks pinned and resolved decisions.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from . import clock

GENESIS_HASH = "0" * 64

RUN_STORED = "run_stored"
NARRATION_REJECTED = "narration_rejected"
CLARIFICATION_STORED = "clarification_stored"
PROFILE_SAVED = "profile_saved"
PROFILE_DRAFTED = "profile_drafted"  # the model drafted new variables; nothing is saved yet
PROFILE_DRAFT_DECIDED = "profile_draft_decided"  # the owner approved or rejected a draft
PROJECT_CREATED = "project_created"
PROJECT_UPDATED = "project_updated"  # renamed or archived
QUESTION_ANSWERED = "question_answered"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def canonical(payload: dict[str, Any]) -> str:
    """The one JSON form a payload is hashed in: sorted keys, no spaces."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_hash(seq: int, at: str, kind: str, subject: str, prev_hash: str, payload_text: str) -> str:
    material = "\n".join([str(seq), at, kind, subject, prev_hash, payload_text])
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


class _Cursor(Protocol):
    async def fetchone(self) -> Any: ...


class _Connection(Protocol):
    def execute(self, sql: str, params: Any = ...) -> Any: ...


async def append_event(
    conn: _Connection,
    kind: str,
    user_id: str,
    profile_id: str,
    subject: str,
    payload: dict[str, Any],
) -> int:
    """Add one event inside the caller's write transaction. Returns its sequence number."""
    async with conn.execute("SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1") as cur:
        row = await cur.fetchone()
    seq = int(row[0]) + 1 if row else 1
    prev_hash = str(row[1]) if row else GENESIS_HASH
    at = clock.now().isoformat()
    payload_text = canonical(payload)
    digest = compute_hash(seq, at, kind, subject, prev_hash, payload_text)
    await conn.execute(
        "INSERT INTO events (seq, at, kind, user_id, profile_id, subject, payload, prev_hash, hash)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (seq, at, kind, user_id, profile_id, subject, payload_text, prev_hash, digest),
    )
    return seq


def run_payload(
    run_number: int,
    request_id: str,
    csp_json: str,
    narration_text: str,
    message_id: str,
    earcon: str | None,
    has_conflict: bool,
    profile_hash: str,
    backfilled: bool = False,
    llm: dict[str, Any] | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run": run_number,
        "request_id": request_id,
        "message_id": message_id,
        "csp_sha256": sha256_text(csp_json),
        "narration_sha256": sha256_text(narration_text),
        "earcon": earcon,
        "conflict": has_conflict,
        "profile_hash": profile_hash,
    }
    if backfilled:
        payload["backfilled"] = True
    if llm is not None:
        payload["llm"] = llm  # what the model proposed and what the verifier did with it
    if project is not None:
        payload["project"] = project  # only when it differs from the profile, so old hashes are unchanged
    return payload


@dataclass(frozen=True)
class Problem:
    seq: int | None
    message: str


@dataclass
class VerifyReport:
    ok: bool = True
    events: int = 0
    head_hash: str = GENESIS_HASH
    runs_checked: int = 0
    backfilled: int = 0
    problems: list[Problem] = field(default_factory=list)

    def fail(self, seq: int | None, message: str) -> None:
        self.ok = False
        self.problems.append(Problem(seq, message))


def verify_connection(db: sqlite3.Connection) -> VerifyReport:
    """Check the chain and cross-check every stored run against its event."""
    report = VerifyReport()
    previous_hash = GENESIS_HASH
    expected_seq = 1
    run_events: dict[str, tuple[int, dict[str, Any]]] = {}

    rows = db.execute(
        "SELECT seq, at, kind, user_id, profile_id, subject, payload, prev_hash, hash FROM events ORDER BY seq"
    ).fetchall()
    for seq, at, kind, _user, profile_id, subject, payload_text, prev_hash, digest in rows:
        report.events += 1
        if seq != expected_seq:
            report.fail(seq, f"event {seq} follows event {expected_seq - 1}: events are missing or reordered")
            expected_seq = seq
        if prev_hash != previous_hash:
            report.fail(seq, f"event {seq} does not continue the chain: an earlier event was changed or removed")
        if compute_hash(seq, at, kind, subject, prev_hash, payload_text) != digest:
            report.fail(seq, f"event {seq} was altered: its contents do not match its hash")
        previous_hash = digest
        expected_seq += 1
        if kind == RUN_STORED:
            try:
                payload = json.loads(payload_text)
                run_events[subject] = (seq, payload)
                report.backfilled += 1 if payload.get("backfilled") else 0
            except (ValueError, KeyError, TypeError):
                report.fail(seq, f"event {seq} has an unreadable payload")
    report.head_hash = previous_hash

    # A database made before projects existed has no project_id column: its runs are in the
    # profile's default project, whose id is the profile id.
    columns = {row[1] for row in db.execute("PRAGMA table_info(runs)")}
    scope_column = "project_id" if "project_id" in columns else "profile_id"
    stored = db.execute(
        f"SELECT {scope_column}, run_number, csp_json, narration_text FROM runs ORDER BY {scope_column}, run_number"
    ).fetchall()
    seen: set[str] = set()
    for profile_id, run_number, csp_json, narration_text in stored:  # profile_id here is the project id
        report.runs_checked += 1
        key = f"{profile_id}:{int(run_number)}"
        seen.add(key)
        found = run_events.get(key)
        if found is None:
            report.fail(None, f"run {run_number} ({profile_id}) is stored but has no event: it was added outside the notebook")
            continue
        seq, payload = found
        if payload.get("csp_sha256") != sha256_text(csp_json):
            report.fail(seq, f"run {run_number} ({profile_id}) was changed after it was logged (event {seq}): its CSP no longer matches")
        if payload.get("narration_sha256") != sha256_text(narration_text):
            report.fail(seq, f"run {run_number} ({profile_id}) was changed after it was logged (event {seq}): its narration no longer matches")
    for key, (seq, _payload) in run_events.items():
        if key not in seen:
            scope_name, _, run_text = key.rpartition(":")
            report.fail(seq, f"run {run_text} ({scope_name}) was logged in event {seq} but is no longer stored")
    return report


def verify_database(path: Path) -> VerifyReport:
    """Verify a database file. Opened read-only, so checking never changes anything."""
    if not path.is_file():
        report = VerifyReport()
        report.fail(None, f"no database at {path}")
        return report
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "events" not in tables:
            report = VerifyReport()
            report.fail(None, "this database has no event log yet (it has not been opened by the current notebook)")
            return report
        return verify_connection(db)
    finally:
        db.close()
