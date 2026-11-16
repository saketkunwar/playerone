"""Additional unit tests for memory tiers (task 7.2; Req 20.8, 20.9).

Adds to ``test_memory_tiers.py`` (task 7.1) without repeating it:

* Req 20.8: the home-tier table is checked against the text of Requirement 20 and against
  the real database schemas, not only against ``tiers.py`` itself.
* Req 20.9: p95 latency smoke measurements on a realistic dataset. These run on whatever
  machine runs the tests. They are NOT measurements on the reference hardware of design
  component 17 (x86-64, 8+ cores, 32 GB, NVMe, RTX 2070 SUPER). Passing here does not show
  the requirement is met on that hardware, and the phone tiers (Android L1/L2) are not
  covered at all.
* Error and edge paths of the shared store, FTS5 and L1.

Tests use ``tmp_path`` only. No network, no LLM, no ``data/`` directory.
"""
from __future__ import annotations

import ast
import asyncio
import inspect
import math
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Coroutine
from pathlib import Path
from typing import Any, TypeVar

import pytest

from capme.memory import tiers as tiers_module
from capme.memory.l1 import PkmReplica, SessionMemory
from capme.memory.l3 import L3_FILENAME, L3Store
from capme.memory.l4 import L4_FILENAME, L4Store
from capme.memory.sqlite import MemoryStoreError, SqliteStore
from capme.memory.tiers import HOME_TIER, REPLICAS, MemoryTier

T = TypeVar("T")

REPO_ROOT = Path(__file__).resolve().parents[3]
REQUIREMENTS = REPO_ROOT / ".kiro" / "specs" / "capme-engine" / "requirements.md"


def run(coro: Coroutine[Any, Any, T]) -> T:
    return asyncio.run(coro)


async def table_names(store: SqliteStore) -> set[str]:
    rows = await store.fetchall("SELECT name FROM sqlite_master WHERE type IN ('table','view')")
    return {str(r[0]) for r in rows}


def p95(samples: list[float]) -> float:
    """Nearest-rank 95th percentile."""
    ordered = sorted(samples)
    return ordered[math.ceil(0.95 * len(ordered)) - 1]


def fts_phrase(text: str) -> str:
    """Quote arbitrary text as one FTS5 phrase (double quotes doubled)."""
    return '"' + text.replace('"', '""') + '"'


# ======================================================================================
# Req 20.8: one home tier per data item, checked against the requirement text
# ======================================================================================

# (criterion, phrase quoted from that criterion, key in HOME_TIER, tier named by criterion)
REQUIREMENT_ITEMS: list[tuple[int, str, str, MemoryTier]] = [
    (1, "current CSP", "current_csp", MemoryTier.L1),
    (1, "Cognitive_Mode", "cognitive_mode", MemoryTier.L1),
    (1, "AffectEstimate", "affect_estimate", MemoryTier.L1),
    (1, "THIS_ONCE overrides", "this_once_overrides", MemoryTier.L1),
    (2, "PersonalKnowledgeModel JSON", "personal_knowledge_model", MemoryTier.L2),
    (2, "pinned ALWAYS rules", "always_rules", MemoryTier.L2),
    (6, "Continuity_Ledger", "continuity_ledger", MemoryTier.L3),
    (6, "CSP history", "csp_history", MemoryTier.L3),
    (6, "Policy_Evolution_Diff entries", "policy_evolution_diffs", MemoryTier.L3),
    (6, "staged policy changes", "staged_policy_changes", MemoryTier.L3),
    (6, "Wire_Protocol journal", "wire_journal", MemoryTier.L3),
    (7, "bi-temporal ProvenanceSpans", "provenance_spans", MemoryTier.L4),
    (7, "salience priors", "salience_priors", MemoryTier.L4),
    (7, "Jev_Core decision telemetry", "jev_decisions", MemoryTier.L4),
]

# Table in the home database for every L3/L4 item (independent of the 7.1 table sets).
ITEM_TABLE: dict[str, str] = {
    "continuity_ledger": "ledger_entries",
    "csp_history": "csp_history",
    "hitl_proposals": "hitl_proposals",
    "feedback_events": "feedback_events",
    "policy_evolution_diffs": "policy_diffs",
    "policy_entries": "policy_entries",
    "staged_policy_changes": "staged_policy_changes",
    "artifact_versions": "artifact_versions",
    "prompt_versions": "prompt_versions",
    "question_budget": "question_budget",
    "reconciliation_counters": "reconciliation_counters",
    "wire_journal": "wire_journal",
    "processed_envelopes": "processed_envelopes",
    "calibration_labels": "calibration_labels",
    "interactions": "interactions",
    "provenance_spans": "provenance_spans",
    "open_conflicts": "open_conflicts",
    "source_snapshots": "source_snapshots",
    "source_titles": "source_titles",
    "source_skips": "source_skips",
    "source_scan_state": "source_scan_state",
    "source_segments": "source_segments",
    "salience_priors": "salience_priors",
    "salience_evidence": "salience_evidence",
    "jev_decisions": "jev_decisions",
    "risk_cache": "risk_cache",
}

# L1 items and the SessionMemory attribute that holds each.
L1_ATTRIBUTE: dict[str, str] = {
    "current_csp": "current_csp",
    "cognitive_mode": "cognitive_mode",
    "affect_estimate": "affect",
    "this_once_overrides": "this_once",
    "dialogue_state": "dialogue",
    "bandit_working_state": "bandit",
}


def _requirement_20_criteria() -> dict[int, str]:
    text = REQUIREMENTS.read_text(encoding="utf-8")
    start = text.index("### Requirement 20:")
    end = text.index("### Requirement 21:")
    criteria: dict[int, str] = {}
    for line in text[start:end].splitlines():
        m = re.match(r"^(\d+)\. (.*)$", line)
        if m:
            criteria[int(m.group(1))] = m.group(2)
    return criteria


def test_requirement_text_is_available() -> None:
    # Fail loudly rather than skip: the checks below depend on the real requirement text.
    assert REQUIREMENTS.is_file(), f"requirements.md not found at {REQUIREMENTS}"
    assert set(_requirement_20_criteria()) == set(range(1, 11))


@pytest.mark.parametrize(
    ("criterion", "phrase", "key", "tier"), REQUIREMENT_ITEMS, ids=[r[2] for r in REQUIREMENT_ITEMS]
)
def test_home_tier_matches_requirement_20_text(
    criterion: int, phrase: str, key: str, tier: MemoryTier
) -> None:
    text = _requirement_20_criteria()[criterion]
    assert phrase in text, f"criterion {criterion} no longer mentions {phrase!r}"
    # Criterion names exactly one tier for the items it lists (Req 20.8).
    named = set(re.findall(r"Memory_Tier (L\d)", text))
    assert named == {tier.value}
    assert HOME_TIER[key] is tier


def test_requirement_20_8_text_says_exactly_one_home_and_replica() -> None:
    text = _requirement_20_criteria()[8]
    assert "exactly one home Memory_Tier" in text
    assert "replica, not a home tier" in text


def test_home_tier_literal_has_no_duplicate_keys() -> None:
    """A dict literal silently keeps the last duplicate, which would hide a second home."""
    tree = ast.parse(inspect.getsource(tiers_module))
    dicts = [n for n in ast.walk(tree) if isinstance(n, ast.Dict)]
    assert len(dicts) == 2  # HOME_TIER and REPLICAS
    for d in dicts:
        keys = [k.value for k in d.keys if isinstance(k, ast.Constant)]
        assert len(keys) == len(d.keys)
        assert len(keys) == len(set(keys)), f"duplicate keys: {sorted(keys)}"
    assert sum(len(d.keys) for d in dicts) == len(HOME_TIER) + len(REPLICAS)


def test_tier_tables_are_read_only_and_values_are_tiers() -> None:
    assert all(isinstance(t, MemoryTier) for t in HOME_TIER.values())
    assert all(isinstance(t, MemoryTier) for t in REPLICAS.values())
    with pytest.raises(TypeError):
        HOME_TIER["x"] = MemoryTier.L1  # type: ignore[index]
    with pytest.raises(TypeError):
        REPLICAS["pkm_replica"] = MemoryTier.L4  # type: ignore[index]
    with pytest.raises(TypeError):
        del HOME_TIER["current_csp"]  # type: ignore[attr-defined]


def test_replicas_are_only_declared_replicas_of_a_home_item() -> None:
    assert set(REPLICAS) == {"pkm_replica"}  # the only replica Req 20.8 names
    for name, source_tier in REPLICAS.items():
        assert name not in HOME_TIER  # a replica is not a home tier
        assert source_tier is MemoryTier.L2
    # The replica copies L2 data and is held in L1 memory (design component 17), but no L1
    # entry or home entry may claim it.
    assert "pkm_replica" not in L1_ATTRIBUTE.values()
    assert not hasattr(SessionMemory(), "pkm")
    assert isinstance(PkmReplica().pkm.items, tuple)


def test_every_l1_item_is_held_by_session_memory() -> None:
    l1_items = {k for k, t in HOME_TIER.items() if t is MemoryTier.L1}
    assert l1_items == set(L1_ATTRIBUTE)
    mem = SessionMemory()
    for attr in L1_ATTRIBUTE.values():
        assert isinstance(getattr(mem, attr), dict)


def test_every_l3_l4_item_has_a_table_only_in_its_home_database(tmp_path: Path) -> None:
    durable = {k for k, t in HOME_TIER.items() if t in (MemoryTier.L3, MemoryTier.L4)}
    assert durable == set(ITEM_TABLE)  # no item without a table, no mapping without an item

    async def go() -> tuple[set[str], set[str]]:
        l3 = await L3Store.open(tmp_path / L3_FILENAME)
        l4 = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            return await table_names(l3), await table_names(l4)
        finally:
            await l3.close()
            await l4.close()

    l3_names, l4_names = run(go())
    for item, table in ITEM_TABLE.items():
        home = HOME_TIER[item]
        assert table in (l3_names if home is MemoryTier.L3 else l4_names), (item, table)
        assert table not in (l4_names if home is MemoryTier.L3 else l3_names), (item, table)
    # No table exists in both databases (an item stored twice would have two homes).
    assert not {n for n in l3_names & l4_names if not n.startswith(("sqlite_", "schema_"))}


def test_l2_items_and_replica_have_no_backend_table(tmp_path: Path) -> None:
    l2_names = {k for k, t in HOME_TIER.items() if t is MemoryTier.L2}
    assert l2_names == {
        "personal_knowledge_model", "always_rules", "phone_wire_journal",
        "phone_processed_envelopes",
    }

    async def go() -> set[str]:
        l3 = await L3Store.open(tmp_path / L3_FILENAME)
        l4 = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            return await table_names(l3) | await table_names(l4)
        finally:
            await l3.close()
            await l4.close()

    backend_tables = run(go())
    assert not backend_tables & (l2_names | set(REPLICAS))
    assert not {t for t in backend_tables if "pkm" in t or "always" in t}


# ======================================================================================
# Req 20.9: p95 latency smoke measurements on a realistic dataset
# ======================================================================================

L1_LIMIT_MS = 5.0    # Req 20.9, backend L1
L3_LIMIT_MS = 50.0   # Req 20.9, L3
L4_LIMIT_MS = 200.0  # Req 20.9, L4
WARMUP = 50
SAMPLES = 400
L3_ROWS = 10_000
L4_SEGMENTS = 5_000

SMOKE_NOTE = (
    "smoke measurement on this machine, not on the RTX 2070 SUPER / NVMe reference hardware"
)


async def _measure(op: Callable[[int], Coroutine[Any, Any, object]]) -> float:
    for i in range(WARMUP):
        await op(-1 - i)
    samples: list[float] = []
    for i in range(SAMPLES):
        t0 = time.perf_counter()
        await op(i)
        samples.append((time.perf_counter() - t0) * 1000)
    return p95(samples)


def _report(
    record_property: Callable[[str, object], None], tier: str, results: dict[str, float],
    limit: float,
) -> None:
    for name, value in results.items():
        record_property(f"p95_ms[{tier}:{name}]", round(value, 3))
        print(f"LATENCY_SMOKE {tier} {name}: p95={value:.3f} ms (limit {limit} ms; {SMOKE_NOTE})")
    over = {k: round(v, 3) for k, v in results.items() if v > limit}
    assert not over, (
        f"{tier} p95 over the Req 20.9 limit of {limit} ms ({SMOKE_NOTE}): {over}"
    )


def test_l3_p95_within_50ms_on_10k_rows(
    tmp_path: Path, record_property: Callable[[str, object], None]
) -> None:
    """Req 20.9 L3 ≤ 50 ms p95, read and write paths, 10,000 rows per hot table. Smoke only."""

    async def go() -> dict[str, float]:
        s = await L3Store.open(tmp_path / L3_FILENAME)
        try:
            async with s.write() as conn:
                await conn.executemany(
                    "INSERT INTO csp_history VALUES (?,?,?,?,?,?)",
                    [(f"m{i}", f"s{i % 50}", i, "turn", '{"k":' + str(i) + "}", "cell")
                     for i in range(L3_ROWS)],
                )
                await conn.executemany(
                    "INSERT INTO wire_journal VALUES (?,?,?,?,?)",
                    [(f"e{i}", f"c{i % 10}", i // 10, "{}", i) for i in range(L3_ROWS)],
                )
                await conn.executemany(
                    "INSERT INTO ledger_entries (entry_id, message_id, bluf_headline, csp_ref,"
                    " status, defer_reason, created_at, resolved_at) VALUES (?,?,?,?,?,?,?,?)",
                    [
                        (f"l{i}", f"lm{i}", "h", "r", "PINNED_UNRESOLVED", "USER_PIN", i, None)
                        if i % 100 == 0
                        else (f"l{i}", f"lm{i}", "h", "r", "RESOLVED", None, i, i + 1)
                        for i in range(L3_ROWS)
                    ],
                )
            assert await s.fetchone("SELECT COUNT(*) FROM csp_history") == (L3_ROWS,)

            async def write_csp(i: int) -> object:
                return await s.execute(
                    "INSERT INTO csp_history VALUES (?,?,?,?,?,?)",
                    (f"w{i}", "s1", 10_000_000 + i, "t", '{"x":1}', "cell"),
                )

            async def write_journal(i: int) -> object:
                return await s.execute(
                    "INSERT INTO wire_journal VALUES (?,?,?,?,?)",
                    (f"we{i}", "cw", i + 100, "{}", i),
                )

            async def update_ledger(i: int) -> object:
                return await s.execute(
                    "UPDATE ledger_entries SET status='RESOLVED', resolved_at=? "
                    "WHERE entry_id=? AND status='PINNED_UNRESOLVED'",
                    (i + 1, f"l{(abs(i) % 100) * 100}"),
                )

            async def read_csp(i: int) -> object:
                return await s.fetchone(
                    "SELECT csp_json FROM csp_history WHERE message_id=?", (f"m{abs(i) * 7 % L3_ROWS}",)
                )

            async def read_hydration(i: int) -> object:
                return await s.fetchall(
                    "SELECT entry_id, bluf_headline FROM ledger_entries "
                    "WHERE status='PINNED_UNRESOLVED' AND defer_reason='USER_PIN' "
                    "ORDER BY created_at"
                )

            async def read_replay(i: int) -> object:
                return await s.fetchall(
                    "SELECT envelope_json FROM wire_journal WHERE client_id=? AND seq>? "
                    "ORDER BY seq LIMIT 100",
                    (f"c{abs(i) % 10}", 900),
                )

            return {
                "write csp_history": await _measure(write_csp),
                "write wire_journal": await _measure(write_journal),
                "update ledger status": await _measure(update_ledger),
                "read csp by message_id": await _measure(read_csp),
                "read ledger hydration": await _measure(read_hydration),
                "read journal replay": await _measure(read_replay),
            }
        finally:
            await s.close()

    _report(record_property, "L3", run(go()), L3_LIMIT_MS)


def test_l4_p95_within_200ms_on_5k_segments(
    tmp_path: Path, record_property: Callable[[str, object], None]
) -> None:
    """Req 20.9 L4 ≤ 200 ms p95, FTS5 and relational paths, 5,000 segments. Smoke only."""
    words = [f"term{i}" for i in range(200)]

    async def go() -> dict[str, float]:
        s = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            async with s.write() as conn:
                await conn.executemany(
                    "INSERT INTO source_segments (text, source_id, byte_start, byte_end)"
                    " VALUES (?,?,?,?)",
                    [
                        (
                            f"segment {i} covers {words[i % 200]} and {words[(i * 7) % 200]} "
                            + "filler text " * 20,
                            f"src{i % 25}", i * 100, i * 100 + 99,
                        )
                        for i in range(L4_SEGMENTS)
                    ],
                )
                await conn.executemany(
                    "INSERT INTO provenance_spans (message_id, span_id, source_id, source_title,"
                    " byte_start, byte_end, entity_key, claim_predicate, value, tx_from_ms)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(f"m{i // 5}", f"sp{i % 5}", "s", "t", 0, 5, f"ent{i % 500}", "p", "v", i)
                     for i in range(L4_SEGMENTS)],
                )
                await conn.executemany(
                    "INSERT INTO jev_decisions VALUES (?,?,?,?,?,?,?,?)",
                    [(f"d{i}", "site", "h", "{}", "tev1", 1.0, 0, i) for i in range(L4_SEGMENTS)],
                )
                await conn.executemany(
                    "INSERT INTO risk_cache VALUES (?,?,?,?,?)",
                    [(f"p{i}", "LOW", 1.0, "tev1", i) for i in range(L4_SEGMENTS)],
                )

            async def search(i: int) -> object:
                return await s.fetchall(
                    "SELECT source_id, byte_start, byte_end FROM source_segments "
                    "WHERE source_segments MATCH ? ORDER BY bm25(source_segments) LIMIT 5",
                    (words[abs(i) * 13 % 200],),
                )

            async def search_phrase(i: int) -> object:
                return await s.fetchall(
                    "SELECT byte_start FROM source_segments WHERE source_segments MATCH ? LIMIT 5",
                    (fts_phrase(f"segment {abs(i) % L4_SEGMENTS} covers"),),
                )

            async def write_segment(i: int) -> object:
                return await s.execute(
                    "INSERT INTO source_segments (text, source_id, byte_start, byte_end)"
                    " VALUES (?,?,?,?)",
                    (f"new segment {i} about {words[abs(i) % 200]}", "new", i, i + 1),
                )

            async def read_spans(i: int) -> object:
                return await s.fetchall(
                    "SELECT span_id, source_id, byte_start FROM provenance_spans "
                    "WHERE entity_key=? AND claim_predicate='p' AND tx_to_ms IS NULL",
                    (f"ent{abs(i) % 500}",),
                )

            async def write_decision(i: int) -> object:
                return await s.execute(
                    "INSERT INTO jev_decisions VALUES (?,?,?,?,?,?,?,?)",
                    (f"wd{i}", "site", "h", "{}", "tev1", 1.0, 0, 20_000 + i),
                )

            async def read_risk_cache(i: int) -> object:
                return await s.fetchone(
                    "SELECT risk_tier, reversible FROM risk_cache WHERE proposal_sha256=?",
                    (f"p{abs(i) * 11 % L4_SEGMENTS}",),
                )

            async def upsert_prior(i: int) -> object:
                return await s.execute(
                    "INSERT INTO salience_priors VALUES (?,?,1,?) ON CONFLICT(concept_key) "
                    "DO UPDATE SET delta=excluded.delta, version=version+1",
                    (f"c{abs(i) % 50}", 0.1, i),
                )

            return {
                "read fts5 bm25 top5": await _measure(search),
                "read fts5 phrase": await _measure(search_phrase),
                "write fts5 segment": await _measure(write_segment),
                "read spans by entity": await _measure(read_spans),
                "write jev decision": await _measure(write_decision),
                "read risk cache": await _measure(read_risk_cache),
                "upsert salience prior": await _measure(upsert_prior),
            }
        finally:
            await s.close()

    _report(record_property, "L4", run(go()), L4_LIMIT_MS)


def test_l1_p95_within_5ms_with_10k_sessions(
    record_property: Callable[[str, object], None]
) -> None:
    """Req 20.9 backend L1 ≤ 5 ms p95 with 10,000 live sessions. Smoke only."""
    mem = SessionMemory()
    for i in range(10_000):
        sid = f"s{i}"
        mem.cognitive_mode[sid] = "MODE_2_GLANCEABLE"
        mem.this_once[sid] = {"pacing": "slow"}
        mem.dialogue[sid] = {"turn": i}

    async def read(i: int) -> object:
        return mem.this_once[f"s{abs(i) * 31 % 10_000}"]

    async def write(i: int) -> object:
        mem.dialogue[f"s{abs(i) * 17 % 10_000}"] = {"turn": i, "pending": ["a"] * 10}
        return None

    async def end_and_recreate(i: int) -> object:
        sid = f"s{abs(i) * 3 % 10_000}"
        mem.end_session(sid)
        mem.cognitive_mode[sid] = "MODE_1_KINETIC"
        return None

    async def go() -> dict[str, float]:
        return {
            "read this_once": await _measure(read),
            "write dialogue": await _measure(write),
            "end_session + recreate": await _measure(end_and_recreate),
        }

    _report(record_property, "L1", run(go()), L1_LIMIT_MS)


def test_latency_smoke_notes_say_not_reference_hardware() -> None:
    assert "not on the RTX 2070 SUPER" in SMOKE_NOTE
    assert (L1_LIMIT_MS, L3_LIMIT_MS, L4_LIMIT_MS) == (5.0, 50.0, 200.0)  # Req 20.9 numbers


# ======================================================================================
# Error and edge paths of the store
# ======================================================================================

def test_corrupt_database_file_fails_open_cleanly(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME
    garbage = b"this is definitely not a sqlite database\n" * 200
    path.write_bytes(garbage)
    threads_before = threading.active_count()

    with pytest.raises(sqlite3.DatabaseError):
        run(L3Store.open(path))

    assert path.read_bytes() == garbage  # the file is not overwritten
    assert threading.active_count() == threads_before  # no leaked connection threads


def test_database_with_damaged_header_fails_open(tmp_path: Path) -> None:
    path = tmp_path / L4_FILENAME

    async def create() -> None:
        s = await L4Store.open(path)
        await s.close()

    run(create())
    raw = bytearray(path.read_bytes())
    raw[:16] = b"NOT A SQLITE HDR"  # destroy the magic string
    path.write_bytes(bytes(raw))
    with pytest.raises(sqlite3.DatabaseError):
        run(L4Store.open(path))


def test_empty_file_is_treated_as_a_new_database(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME
    path.write_bytes(b"")

    async def go() -> list[int]:
        s = await L3Store.open(path)
        try:
            return await s.applied_migrations()
        finally:
            await s.close()

    assert run(go()) == [1, 2, 3]


def test_write_lock_held_by_another_connection_times_out_then_recovers(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME

    async def go() -> float:
        s = await L3Store.open(path)
        await s.execute("INSERT INTO question_budget VALUES ('d0', 1)")
        blocker = sqlite3.connect(path, isolation_level=None)
        try:
            blocker.execute("BEGIN IMMEDIATE")
            blocker.execute("INSERT INTO question_budget VALUES ('d1', 1)")
            # WAL: readers are not blocked and do not see the uncommitted row.
            assert await s.fetchall("SELECT local_date FROM question_budget") == [("d0",)]
            t0 = time.perf_counter()
            with pytest.raises(sqlite3.OperationalError, match="locked"):
                await s.execute("INSERT INTO question_budget VALUES ('d2', 1)")
            waited = time.perf_counter() - t0
            blocker.execute("COMMIT")
        finally:
            blocker.close()
        # the failed write released the store's own lock and left no transaction open
        await s.execute("INSERT INTO question_budget VALUES ('d3', 1)")
        rows = await s.fetchall("SELECT local_date FROM question_budget ORDER BY local_date")
        assert rows == [("d0",), ("d1",), ("d3",)]
        await s.close()
        return waited

    waited = run(go())
    assert 1.5 <= waited < 10.0  # busy_timeout=2000 ms


def test_open_fails_when_another_connection_holds_the_write_lock(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME

    async def create() -> None:
        s = await L3Store.open(path)
        await s.close()

    run(create())
    blocker = sqlite3.connect(path, isolation_level=None)
    threads_before = threading.active_count()
    try:
        blocker.execute("BEGIN IMMEDIATE")
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            run(L3Store.open(path))  # migration bookkeeping needs the write lock
        blocker.execute("ROLLBACK")
    finally:
        blocker.close()
    assert threading.active_count() == threads_before
    run(create())  # works once the lock is gone


@pytest.mark.skipif(
    os.name != "posix" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="permission bits are not enforced for root or off POSIX",
)
def test_read_only_directory_fails_open_without_creating_files(tmp_path: Path) -> None:
    ro = tmp_path / "ro"
    ro.mkdir()
    ro.chmod(0o555)
    try:
        threads_before = threading.active_count()
        with pytest.raises((sqlite3.OperationalError, OSError)):
            run(L3Store.open(ro / L3_FILENAME))
        assert list(ro.iterdir()) == []
        assert threading.active_count() == threads_before
        with pytest.raises(OSError):  # parent must be created but cannot be
            run(L3Store.open(ro / "sub" / L3_FILENAME))
    finally:
        ro.chmod(0o755)


def test_failed_first_migration_leaves_no_trace_and_real_schema_applies_later(
    tmp_path: Path,
) -> None:
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "0001_bad.sql").write_text(
        "CREATE TABLE csp_history (x INTEGER);\nCREATE TABLE csp_history (y INTEGER);\n",
        encoding="utf-8",
    )
    path = tmp_path / L3_FILENAME
    threads_before = threading.active_count()
    for _ in range(2):  # repeated failure is stable and does not wedge the file
        with pytest.raises(sqlite3.OperationalError):
            run(L3Store.open(path, migrations=bad))
    assert threading.active_count() == threads_before

    raw = sqlite3.connect(path)
    try:
        tables = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        recorded = list(raw.execute("SELECT version FROM schema_migrations"))
    finally:
        raw.close()
    assert tables == {"schema_migrations"}  # the half-applied CREATE TABLE was rolled back
    assert recorded == []

    async def real() -> list[int]:
        s = await L3Store.open(path)  # the packaged migrations apply on the same file
        try:
            assert "csp_history" in await table_names(s)
            return await s.applied_migrations()
        finally:
            await s.close()

    assert run(real()) == [1, 2, 3]


def test_reopen_after_failure_in_later_migration_does_not_rerun_applied_ones(
    tmp_path: Path,
) -> None:
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_a.sql").write_text(
        "CREATE TABLE a (x INTEGER);\nINSERT INTO a VALUES (1);\n", encoding="utf-8"
    )
    (mig / "0002_bad.sql").write_text("ALTER TABLE nope ADD COLUMN y;\n", encoding="utf-8")
    path = tmp_path / "db.sqlite"
    for _ in range(3):
        with pytest.raises(sqlite3.OperationalError):
            run(L3Store.open(path, migrations=mig))
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT COUNT(*) FROM a").fetchone() == (1,)  # not inserted again
    finally:
        raw.close()


def test_write_cancelled_midway_rolls_back_and_releases_lock(tmp_path: Path) -> None:
    async def go() -> None:
        s = await L3Store.open(tmp_path / L3_FILENAME)
        try:
            started = asyncio.Event()

            async def writer() -> None:
                async with s.write() as conn:
                    await conn.execute("INSERT INTO question_budget VALUES ('gone', 1)")
                    started.set()
                    await asyncio.sleep(30)

            task = asyncio.create_task(writer())
            await started.wait()
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert await s.fetchall("SELECT * FROM question_budget") == []
            await asyncio.wait_for(
                s.execute("INSERT INTO question_budget VALUES ('kept', 1)"), timeout=5
            )
            assert await s.fetchall("SELECT * FROM question_budget") == [("kept", 1)]
        finally:
            await s.close()

    run(go())


def test_readers_are_not_blocked_by_an_open_write_and_see_only_committed_rows(
    tmp_path: Path,
) -> None:
    async def go() -> None:
        s = await L3Store.open(tmp_path / L3_FILENAME)
        try:
            await s.executemany(
                "INSERT INTO question_budget VALUES (?, ?)", [(f"d{i}", i) for i in range(10)]
            )
            in_tx = asyncio.Event()
            release = asyncio.Event()

            async def writer() -> None:
                async with s.write() as conn:
                    await conn.executemany(
                        "INSERT INTO question_budget VALUES (?, ?)",
                        [(f"n{i}", i) for i in range(100)],
                    )
                    in_tx.set()
                    await release.wait()

            wtask = asyncio.create_task(writer())
            await in_tx.wait()
            t0 = time.perf_counter()
            counts = await asyncio.gather(
                *(s.fetchone("SELECT COUNT(*) FROM question_budget") for _ in range(20))
            )
            assert time.perf_counter() - t0 < 1.0  # no wait on the writer
            assert counts == [(10,)] * 20  # uncommitted rows invisible
            release.set()
            await wtask
            assert await s.fetchone("SELECT COUNT(*) FROM question_budget") == (110,)
        finally:
            await s.close()

    run(go())


def test_reader_pool_sizes_and_concurrency_beyond_pool(tmp_path: Path) -> None:
    async def go() -> None:
        for readers in (0, 1, 5):  # 0 is clamped to one reader
            s = await L3Store.open(tmp_path / f"r{readers}.db", readers=readers)
            try:
                results = await asyncio.gather(*(s.fetchone("SELECT 1") for _ in range(30)))
                assert results == [(1,)] * 30  # more waiters than pooled readers
            finally:
                await s.close()

    run(go())


def test_reader_connection_is_returned_to_pool_after_a_failed_query(tmp_path: Path) -> None:
    async def go() -> None:
        s = await L3Store.open(tmp_path / L3_FILENAME, readers=1)
        try:
            for _ in range(3):
                with pytest.raises(sqlite3.OperationalError):
                    await s.fetchall("SELECT * FROM no_such_table")
            assert await s.fetchone("SELECT 1") == (1,)  # single reader was not leaked
        finally:
            await s.close()

    run(go())


@pytest.mark.parametrize("cls", [L3Store, L4Store])
def test_closing_twice_and_using_after_close(tmp_path: Path, cls: type[SqliteStore]) -> None:
    async def go() -> None:
        s = await cls.open(tmp_path / "db.sqlite")
        await s.close()
        await s.close()
        await asyncio.gather(s.close(), s.close())
        with pytest.raises(MemoryStoreError, match="closed"):
            await s.fetchone("SELECT 1")
        with pytest.raises(MemoryStoreError, match="closed"):
            await s.executemany("SELECT 1", [()])
        with pytest.raises(MemoryStoreError, match="closed"):
            async with s.write():
                pass  # pragma: no cover
        with pytest.raises(MemoryStoreError, match="closed"):
            await s.applied_migrations()
        # a new store on the same file works after the old one closed
        again = await cls.open(tmp_path / "db.sqlite")
        assert await again.applied_migrations() == ([1, 2, 3] if cls is L3Store else [1, 2])
        await again.close()

    run(go())


def test_close_after_failed_write_leaves_database_consistent(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME

    async def go() -> None:
        s = await L3Store.open(path)
        with pytest.raises(sqlite3.IntegrityError):
            await s.executemany(
                "INSERT INTO question_budget VALUES (?, ?)", [("d", 1), ("d", 2)]
            )
        await s.close()

    run(go())
    raw = sqlite3.connect(path)
    try:
        assert raw.execute("SELECT COUNT(*) FROM question_budget").fetchone() == (0,)
        assert raw.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    finally:
        raw.close()


# ======================================================================================
# Payloads and unicode
# ======================================================================================

def test_l3_large_payloads_round_trip(tmp_path: Path) -> None:
    big_json = '{"blob":"' + ("x" * (8 * 1024 * 1024)) + '"}'
    big_bytes = os.urandom(4 * 1024 * 1024)

    async def go() -> None:
        s = await L3Store.open(tmp_path / L3_FILENAME)
        try:
            await s.execute(
                "INSERT INTO csp_history VALUES ('big','s',1,NULL,?,'cell')", (big_json,)
            )
            await s.execute(
                "INSERT INTO artifact_versions VALUES ('a',1,'L1',?,NULL,1,'ACTIVE')",
                (big_bytes,),
            )
            row = await s.fetchone("SELECT csp_json, length(csp_json) FROM csp_history")
            assert row == (big_json, len(big_json))
            blob = await s.fetchone("SELECT blob FROM artifact_versions")
            assert blob == (big_bytes,)
        finally:
            await s.close()

    run(go())


def test_l4_large_segment_is_searchable_at_its_end(tmp_path: Path) -> None:
    text = ("lorem ipsum " * 150_000) + " zyxwvuniquetail"  # about 1.8 MB

    async def go() -> None:
        s = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            await s.execute(
                "INSERT INTO source_segments (text, source_id, byte_start, byte_end)"
                " VALUES (?,?,?,?)",
                (text, "src", 0, len(text.encode())),
            )
            rows = await s.fetchall(
                "SELECT source_id, byte_end FROM source_segments WHERE source_segments MATCH ?",
                ("zyxwvuniquetail",),
            )
            assert rows == [("src", len(text.encode()))]
        finally:
            await s.close()

    run(go())


UNICODE_TEXTS = [
    "café au lait",
    "naïve Zürich",
    "日本語のテキスト",
    "emoji 🎉 party",
    "ΑΒΓ greek",
    "e\u0301clair combining",  # e + combining acute
    "שלום rtl עולם",
]


def test_l3_unicode_round_trips_exactly(tmp_path: Path) -> None:
    async def go() -> None:
        s = await L3Store.open(tmp_path / L3_FILENAME)
        try:
            for i, text in enumerate(UNICODE_TEXTS):
                await s.execute(
                    "INSERT INTO csp_history VALUES (?,?,?,?,?,?)",
                    (f"m{i}", "s", i, text, '{"t":"' + text + '"}', "cell"),
                )
            rows = await s.fetchall("SELECT turn_text FROM csp_history ORDER BY created_at")
            assert [r[0] for r in rows] == UNICODE_TEXTS  # no normalization of stored text
        finally:
            await s.close()

    run(go())


def _insert_segments(texts: list[str]) -> list[tuple[str, str, int, int]]:
    return [(t, "src", i * 1000, i * 1000 + len(t.encode())) for i, t in enumerate(texts)]


def test_l4_fts5_unicode_search(tmp_path: Path) -> None:
    async def go() -> None:
        s = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            await s.executemany(
                "INSERT INTO source_segments (text, source_id, byte_start, byte_end)"
                " VALUES (?,?,?,?)",
                _insert_segments(UNICODE_TEXTS),
            )

            async def starts(query: str) -> list[int]:
                rows = await s.fetchall(
                    "SELECT byte_start FROM source_segments WHERE source_segments MATCH ?"
                    " ORDER BY rowid",
                    (query,),
                )
                return [int(r[0]) for r in rows]

            assert await starts("cafe") == [0]  # unicode61 folds diacritics
            assert await starts("café") == [0]
            assert await starts("zurich") == [1000]
            assert await starts("日本語のテキスト") == [2000]
            assert await starts("party") == [3000]  # emoji is a separator
            assert await starts("αβγ") == [4000]  # case folding for Greek
            assert await starts("eclair") == [5000]  # combining mark folded
            assert await starts("עולם") == [6000]
            # stored text and offsets come back unchanged
            row = await s.fetchone(
                "SELECT text, byte_end FROM source_segments WHERE byte_start = 2000"
            )
            assert row == ("日本語のテキスト", 2000 + len("日本語のテキスト".encode()))
        finally:
            await s.close()

    run(go())


# ======================================================================================
# FTS5 query escaping, empty queries, BM25 ordering
# ======================================================================================

SPECIAL_SEGMENTS = [
    "error: foo-bar (baz) failed",
    "the word AND is reserved",
    'she said "hello world" twice',
    "NEAR(x) is a function",
    "rate 50% * 2",
]
SPECIAL_QUERIES = [
    ("foo-bar", 0),
    ("AND", 1),
    ('"hello world"', 2),
    ("NEAR(x)", 3),
    ("50% * 2", 4),
]


def _with_l4(tmp_path: Path, texts: list[str], body: Callable[[L4Store], Coroutine[Any, Any, T]]) -> T:
    async def go() -> T:
        s = await L4Store.open(tmp_path / L4_FILENAME)
        try:
            await s.executemany(
                "INSERT INTO source_segments (text, source_id, byte_start, byte_end)"
                " VALUES (?,?,?,?)",
                _insert_segments(texts),
            )
            return await body(s)
        finally:
            await s.close()

    return run(go())


def test_fts5_quoted_phrase_escaping_handles_special_characters(tmp_path: Path) -> None:
    async def body(s: L4Store) -> None:
        for query, expected_index in SPECIAL_QUERIES:
            rows = await s.fetchall(
                "SELECT byte_start FROM source_segments WHERE source_segments MATCH ?",
                (fts_phrase(query),),
            )
            assert rows == [(expected_index * 1000,)], query

    _with_l4(tmp_path, SPECIAL_SEGMENTS, body)


def test_fts5_raw_syntax_errors_surface_as_operational_error_not_wrong_rows(
    tmp_path: Path,
) -> None:
    """Unescaped operators are the caller's problem; the store must not hide the error."""

    async def body(s: L4Store) -> None:
        for bad in ('"unterminated', "foo AND", "(", "NEAR(", "col:"):
            try:
                rows = await s.fetchall(
                    "SELECT byte_start FROM source_segments WHERE source_segments MATCH ?", (bad,)
                )
            except sqlite3.OperationalError:
                pass
            else:
                assert len(rows) < len(SPECIAL_SEGMENTS)  # never "match everything"
        # the reader connection still works after the errors
        assert await s.fetchone("SELECT COUNT(*) FROM source_segments") == (5,)

    _with_l4(tmp_path, SPECIAL_SEGMENTS, body)


def test_fts5_injection_text_is_inert_as_a_bound_parameter(tmp_path: Path) -> None:
    attack = "x'); DROP TABLE source_snapshots; --"

    async def body(s: L4Store) -> None:
        await s.execute("INSERT INTO source_snapshots VALUES ('h',1,'TEXT',1)")
        rows = await s.fetchall(
            "SELECT 1 FROM source_segments WHERE source_segments MATCH ?", (fts_phrase(attack),)
        )
        assert rows == []
        try:
            await s.fetchall(
                "SELECT 1 FROM source_segments WHERE source_segments MATCH ?", (attack,)
            )
        except sqlite3.OperationalError:
            pass
        assert await s.fetchone("SELECT COUNT(*) FROM source_snapshots") == (1,)

    _with_l4(tmp_path, SPECIAL_SEGMENTS, body)


def test_fts5_empty_and_blank_queries_never_return_every_segment(tmp_path: Path) -> None:
    async def body(s: L4Store) -> None:
        for q in ("", "   ", '""', fts_phrase(""), fts_phrase("   "), fts_phrase("!!!")):
            try:
                rows = await s.fetchall(
                    "SELECT byte_start FROM source_segments WHERE source_segments MATCH ?", (q,)
                )
            except sqlite3.OperationalError:
                continue
            assert rows == [], repr(q)

    _with_l4(tmp_path, SPECIAL_SEGMENTS, body)


def test_fts5_bm25_ties_have_equal_scores_and_rowid_breaks_them_stably(tmp_path: Path) -> None:
    texts = [
        "alpha beta gamma",       # 0 tie group
        "unrelated words here",   # 1 no match
        "alpha beta gamma",       # 2 tie group
        "alpha beta gamma",       # 3 tie group
        "alpha alpha alpha",      # 4 same length, more occurrences: best
        "alpha " + "pad " * 40,   # 5 long document: worst
    ]

    async def body(s: L4Store) -> None:
        sql = (
            "SELECT byte_start, bm25(source_segments) FROM source_segments "
            "WHERE source_segments MATCH 'alpha' ORDER BY bm25(source_segments), rowid"
        )
        first = await s.fetchall(sql)
        for _ in range(5):
            assert await s.fetchall(sql) == first  # deterministic
        order = [int(r[0]) // 1000 for r in first]
        assert order == [4, 0, 2, 3, 5]
        scores = {int(r[0]) // 1000: float(r[1]) for r in first}
        assert scores[0] == scores[2] == scores[3]  # exact ties
        assert scores[4] < scores[0] < scores[5]  # lower bm25 = better match in FTS5
        assert 1 not in scores

    _with_l4(tmp_path, texts, body)


def test_fts5_bm25_with_all_documents_tied_orders_by_insertion(tmp_path: Path) -> None:
    texts = ["same words"] * 25

    async def body(s: L4Store) -> None:
        rows = await s.fetchall(
            "SELECT byte_start FROM source_segments WHERE source_segments MATCH 'same' "
            "ORDER BY bm25(source_segments), rowid"
        )
        assert [int(r[0]) // 1000 for r in rows] == list(range(25))

    _with_l4(tmp_path, texts, body)


# ======================================================================================
# L1 isolation under interleaved asyncio tasks
# ======================================================================================

def test_l1_isolation_under_interleaved_asyncio_tasks() -> None:
    mem = SessionMemory()
    n = 60
    ended = {i for i in range(n) if i % 3 == 0}

    async def session(i: int) -> None:
        sid = f"s{i}"  # "s1" is a string prefix of "s10".."s19"
        for step in range(6):
            mem.cognitive_mode[sid] = f"MODE_{i}_{step}"
            mem.this_once.setdefault(sid, {})[f"k{step}"] = i * 100 + step
            mem.dialogue[sid] = {"owner": i, "step": step}
            await asyncio.sleep(0)  # interleave with every other session
            assert mem.cognitive_mode[sid] == f"MODE_{i}_{step}"
            assert mem.dialogue[sid] == {"owner": i, "step": step}
            assert mem.this_once[sid] == {f"k{j}": i * 100 + j for j in range(step + 1)}
            if i in ended and step == 3:
                mem.end_session(sid)
                assert sid not in mem.session_ids()
                return

    async def go() -> None:
        await asyncio.gather(*(session(i) for i in range(n)))

    run(go())
    assert mem.session_ids() == {f"s{i}" for i in range(n) if i not in ended}
    for i in range(n):
        if i not in ended:
            assert mem.this_once[f"s{i}"] == {f"k{j}": i * 100 + j for j in range(6)}
            assert mem.bandit.get(f"s{i}") is None


def test_l1_end_session_does_not_touch_prefix_or_similar_ids() -> None:
    mem = SessionMemory()
    for sid in ("s1", "s10", "s1 ", "S1", "", "s1\n"):
        mem.cognitive_mode[sid] = "MODE_1_KINETIC"
        mem.this_once[sid] = {"pacing": sid}
    mem.end_session("s1")
    assert mem.session_ids() == {"s10", "s1 ", "S1", "", "s1\n"}
    mem.end_session("")
    assert "" not in mem.session_ids() and "s10" in mem.session_ids()


def test_l1_large_values_and_many_sessions_clear_completely() -> None:
    mem = SessionMemory()
    big = {"payload": "x" * 5_000_000, "items": list(range(100_000))}
    mem.dialogue["big"] = big
    for i in range(5_000):
        mem.bandit[f"s{i}"] = {"arm": i}
    assert mem.dialogue["big"] is big
    mem.end_session("big")
    assert "big" not in mem.session_ids()
    assert len(mem.session_ids()) == 5_000
    mem.clear()
    mem.clear()  # clearing twice is harmless
    assert mem.session_ids() == set()
