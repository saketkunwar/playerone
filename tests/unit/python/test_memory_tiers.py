"""Unit tests for memory tiers L1, L3, L4 (task 7.1; Req 20.1, 20.6, 20.7, 20.8, 20.9)."""
from __future__ import annotations

import asyncio
import sqlite3
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, TypeVar
from uuid import uuid4

import pytest
from pydantic import ValidationError

from capme.csp.models import CSP, AffectEstimate
from capme.memory.l1 import AlwaysRule, PkmDocument, PkmItem, PkmReplica, SessionMemory
from capme.memory.l3 import L3_FILENAME, L3Store
from capme.memory.l4 import L4_FILENAME, L4Store
from capme.memory.sqlite import MemoryStoreError, SqliteStore, split_statements
from capme.memory.tiers import HOME_TIER, REPLICAS, MemoryTier

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    return asyncio.run(coro)  # type: ignore[arg-type]


def with_store(
    cls: type[SqliteStore], tmp_path: Path, body: Callable[[Any], Awaitable[T]]
) -> T:
    async def go() -> T:
        store = await cls.open(tmp_path / "db.sqlite")
        try:
            return await body(store)
        finally:
            await store.close()

    return run(go())


async def table_names(store: SqliteStore) -> set[str]:
    rows = await store.fetchall("SELECT name FROM sqlite_master WHERE type='table'")
    return {r[0] for r in rows}


L3_TABLES = {
    "csp_history", "wire_journal", "processed_envelopes", "ledger_entries", "hitl_proposals",
    "feedback_events", "interactions", "policy_entries", "policy_diffs",
    "staged_policy_changes", "artifact_versions", "prompt_versions", "calibration_labels",
    "question_budget", "reconciliation_counters",
    "view_markers", "project_reports",
    "projects", "agent_sessions", "agent_events", "turn_record_lines", "turn_records",
    "deletion_marker", "permission_requests", "agent_actions", "ungated_actions", "work_diffs",
    "check_runs", "csp_citations", "turn_record_spans", "agent_processes", "budget_ledger",
    "budget_warnings", "turn_metrics", "permission_waits",
}
L4_TABLES = {
    "source_snapshots", "source_titles", "source_skips", "source_scan_state",
    "source_segments", "provenance_spans", "open_conflicts", "salience_priors",
    "salience_evidence", "jev_decisions", "risk_cache",
}


# ---------------------------------------------------------------- L1 (Req 20.1, 20.9)

def _affect(t: int) -> AffectEstimate:
    return AffectEstimate(
        arousal_phys=0.1, frustration_ui=0.2, urgency_task=0.3, fatigue_cog=0.4,
        confidence=0.5, updated_at=t,
    )


def test_l1_holds_session_state_separately_per_session_id() -> None:
    mem = SessionMemory()
    csp_a = CSP.model_construct()
    mem.current_csp["a"] = csp_a
    mem.cognitive_mode["a"] = "MODE_1_KINETIC"
    mem.affect["a"] = _affect(1)
    mem.this_once["a"] = {"headline_words": 3}
    mem.dialogue["a"] = {"pending": "x"}
    mem.bandit["a"] = {"arm": 2}
    mem.cognitive_mode["b"] = "MODE_3_DEEP_AUDIT"

    assert mem.current_csp.get("b") is None
    assert mem.affect.get("b") is None
    assert mem.this_once.get("b") is None
    assert mem.cognitive_mode["a"] != mem.cognitive_mode["b"]
    assert mem.session_ids() == {"a", "b"}


def test_l1_end_session_clears_that_session_only() -> None:
    mem = SessionMemory()
    for sid in ("a", "b"):
        mem.current_csp[sid] = CSP.model_construct()
        mem.cognitive_mode[sid] = "MODE_2_GLANCEABLE"
        mem.affect[sid] = _affect(1)
        mem.this_once[sid] = {"pacing": "slow"}
        mem.dialogue[sid] = {}
        mem.bandit[sid] = {}

    mem.end_session("a")

    assert mem.session_ids() == {"b"}
    assert mem.this_once == {"b": {"pacing": "slow"}}  # THIS_ONCE overrides gone with the session
    mem.end_session("a")  # unknown session: no error
    mem.end_session("never-existed")
    mem.clear()
    assert mem.session_ids() == set()


def test_l1_p95_latency_within_5ms() -> None:
    mem = SessionMemory()
    samples = []
    for i in range(1000):
        t0 = time.perf_counter()
        mem.affect[f"s{i % 10}"] = _affect(i)
        _ = mem.affect[f"s{i % 10}"]
        samples.append((time.perf_counter() - t0) * 1000)
    samples.sort()
    assert samples[int(len(samples) * 0.95)] <= 5.0


# ---------------------------------------------------------------- PkmReplica (Req 20.8)

def _rule(value: int | str = 4) -> AlwaysRule:
    return AlwaysRule(
        rule_id=uuid4(), knob="option_count", value=value, created_at=1, source={"k": "v"}
    )


def _item(key: str) -> PkmItem:
    return PkmItem(concept_key=key, volatility_class="CORE", f0=0.5, t0_ms=1)


def test_pkm_replica_is_empty_without_snapshot() -> None:
    replica = PkmReplica()
    assert not replica.has_snapshot
    assert replica.pkm.items == ()
    assert replica.always_rules == ()


def test_pkm_replica_replaces_whole_and_is_read_only() -> None:
    replica = PkmReplica()
    replica.replace(PkmDocument(items=(_item("a"), _item("b"))), [_rule(), _rule("fast")])
    assert [i.concept_key for i in replica.pkm.items] == ["a", "b"]
    assert len(replica.always_rules) == 2

    replica.replace(PkmDocument(items=(_item("c"),)), [])
    assert [i.concept_key for i in replica.pkm.items] == ["c"]  # no merge with the old snapshot
    assert replica.always_rules == ()

    with pytest.raises(ValidationError):
        replica.pkm.items = ()  # type: ignore[misc]
    with pytest.raises(ValidationError):
        _item("x").f0 = 0.1  # type: ignore[misc]
    replica.clear()
    assert not replica.has_snapshot


def test_pkm_models_reject_bad_input() -> None:
    with pytest.raises(ValidationError):
        PkmItem(concept_key="a", volatility_class="CORE", f0=1.5, t0_ms=1)
    with pytest.raises(ValidationError):
        PkmItem.model_validate(
            {"concept_key": "a", "volatility_class": "CORE", "f0": 0.1, "t0_ms": 1, "x": 1}
        )
    with pytest.raises(ValidationError):
        AlwaysRule(rule_id="not-a-uuid", knob="pacing", value=1, created_at=1, source={})  # type: ignore[arg-type]


def test_every_data_item_has_exactly_one_home_tier() -> None:
    assert not set(HOME_TIER) & set(REPLICAS)  # replica is not a home tier
    assert REPLICAS["pkm_replica"] is MemoryTier.L2
    assert HOME_TIER["continuity_ledger"] is MemoryTier.L3
    assert HOME_TIER["provenance_spans"] is MemoryTier.L4
    assert HOME_TIER["personal_knowledge_model"] is MemoryTier.L2
    assert HOME_TIER["current_csp"] is MemoryTier.L1


def test_databases_hold_exactly_their_home_tier_tables(tmp_path: Path) -> None:
    async def l3(s: Any) -> set[str]:
        return await table_names(s)

    l3_names = with_store(L3Store, tmp_path / "x", l3)
    l4_names = with_store(L4Store, tmp_path / "y", l3)
    l3_data = {n for n in l3_names if not n.startswith(("sqlite_", "schema_"))}
    l4_data = {n for n in l4_names if not n.startswith(("sqlite_", "schema_"))}
    l4_data = {n for n in l4_data if not n.startswith("source_segments_")}  # FTS5 shadow tables

    assert l3_data == L3_TABLES
    assert l4_data == L4_TABLES
    assert not l3_data & l4_data
    assert {n for n, t in HOME_TIER.items() if t is MemoryTier.L4 and n in L3_TABLES} == set()
    for name, tier in HOME_TIER.items():
        if name in L3_TABLES or name in L4_TABLES:
            assert tier is (MemoryTier.L3 if name in L3_TABLES else MemoryTier.L4)
    # Items the design assigns to L3/L4 that have a table of the same name are stored there.
    assert {n for n, t in HOME_TIER.items() if t is MemoryTier.L3 and n in L4_TABLES} == set()


# ---------------------------------------------------------------- migrations and WAL (Req 20.6, 20.7)

@pytest.mark.parametrize(
    ("cls", "tables", "filename"),
    [(L3Store, L3_TABLES, L3_FILENAME), (L4Store, L4_TABLES, L4_FILENAME)],
)
def test_migrations_apply_and_are_idempotent(
    tmp_path: Path, cls: type[SqliteStore], tables: set[str], filename: str
) -> None:
    path = tmp_path / "data" / filename  # parent directory does not exist yet

    async def go() -> None:
        store = await cls.open(path)
        assert tables <= await table_names(store)
        assert await store.applied_migrations() == ([1, 2, 3] if cls is L3Store else [1, 2])
        await store.close()

        again = await cls.open(path)  # second open: nothing re-applied, no error
        assert await again.applied_migrations() == ([1, 2, 3] if cls is L3Store else [1, 2])
        count = await again.fetchone("SELECT COUNT(*) FROM schema_migrations")
        assert count == ((3,) if cls is L3Store else (2,))
        await again.close()

    run(go())
    assert path.exists()


def test_data_survives_reopen(tmp_path: Path) -> None:
    path = tmp_path / L3_FILENAME

    async def go() -> None:
        s = await L3Store.open(path)
        await s.execute("INSERT INTO question_budget VALUES (?, ?)", ("2025-01-01", 2))
        await s.close()
        s2 = await L3Store.open(path)
        assert await s2.fetchall("SELECT * FROM question_budget") == [("2025-01-01", 2)]
        await s2.close()

    run(go())


@pytest.mark.parametrize("cls", [L3Store, L4Store])
def test_wal_mode_and_pragmas(tmp_path: Path, cls: type[SqliteStore]) -> None:
    async def body(store: SqliteStore) -> None:
        assert await store.fetchone("PRAGMA journal_mode") == ("wal",)
        assert await store.fetchone("PRAGMA busy_timeout") == (2000,)
        assert await store.fetchone("PRAGMA synchronous") == (1,)  # NORMAL
        async with store.write() as conn:
            async with conn.execute("PRAGMA journal_mode") as cur:
                assert await cur.fetchone() == ("wal",)

    with_store(cls, tmp_path, body)
    raw = sqlite3.connect(tmp_path / "db.sqlite")
    try:
        assert raw.execute("PRAGMA journal_mode").fetchone() == ("wal",)  # persisted in the file
    finally:
        raw.close()


def test_failed_migration_rolls_back_and_is_not_recorded(tmp_path: Path) -> None:
    mig = tmp_path / "mig"
    mig.mkdir()
    (mig / "0001_ok.sql").write_text("CREATE TABLE a (x INTEGER);\n", encoding="utf-8")
    (mig / "0002_bad.sql").write_text(
        "CREATE TABLE b (x INTEGER);\nINSERT INTO missing_table VALUES (1);\n", encoding="utf-8"
    )
    path = tmp_path / "db.sqlite"

    with pytest.raises(sqlite3.OperationalError):
        run(L3Store.open(path, migrations=mig))

    raw = sqlite3.connect(path)
    try:
        names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        versions = [r[0] for r in raw.execute("SELECT version FROM schema_migrations")]
    finally:
        raw.close()
    assert "a" in names and "b" not in names  # 0002 rolled back whole
    assert versions == [1]

    (mig / "0002_bad.sql").write_text("CREATE TABLE b (x INTEGER);\n", encoding="utf-8")

    async def retry() -> list[int]:
        s = await L3Store.open(path, migrations=mig)
        try:
            return await s.applied_migrations()
        finally:
            await s.close()

    assert run(retry()) == [1, 2]  # a fixed migration applies on the next open


def test_bad_migration_files_are_rejected(tmp_path: Path) -> None:
    unnumbered = tmp_path / "m1"
    unnumbered.mkdir()
    (unnumbered / "init.sql").write_text("CREATE TABLE a (x);", encoding="utf-8")
    with pytest.raises(MemoryStoreError, match="numeric prefix"):
        run(L3Store.open(tmp_path / "a.db", migrations=unnumbered))

    dup = tmp_path / "m2"
    dup.mkdir()
    (dup / "0001_a.sql").write_text("CREATE TABLE a (x);", encoding="utf-8")
    (dup / "0001_b.sql").write_text("CREATE TABLE b (x);", encoding="utf-8")
    with pytest.raises(MemoryStoreError, match="share a version"):
        run(L3Store.open(tmp_path / "b.db", migrations=dup))

    incomplete = tmp_path / "m3"
    incomplete.mkdir()
    (incomplete / "0001_a.sql").write_text("CREATE TABLE a (x", encoding="utf-8")
    with pytest.raises(MemoryStoreError, match="incomplete"):
        run(L3Store.open(tmp_path / "c.db", migrations=incomplete))


def test_split_statements_handles_comments_and_trailing_comment() -> None:
    script = "-- head\nCREATE TABLE t (a INTEGER); -- tail\n\nINSERT INTO t VALUES (1);\n-- end\n"
    assert split_statements(script) == [
        "-- head\nCREATE TABLE t (a INTEGER); -- tail",
        "INSERT INTO t VALUES (1);",
    ]


# ---------------------------------------------------------------- store behaviour

def test_write_transaction_rolls_back_on_error(tmp_path: Path) -> None:
    async def body(store: L3Store) -> None:
        with pytest.raises(RuntimeError):
            async with store.write() as conn:
                await conn.execute("INSERT INTO question_budget VALUES ('d', 1)")
                raise RuntimeError("boom")
        assert await store.fetchall("SELECT * FROM question_budget") == []
        await store.execute("INSERT INTO question_budget VALUES ('d', 2)")  # lock was released
        assert await store.fetchall("SELECT * FROM question_budget") == [("d", 2)]

    with_store(L3Store, tmp_path, body)


def test_concurrent_writes_are_serialized_and_readers_see_them(tmp_path: Path) -> None:
    async def body(store: L3Store) -> None:
        await asyncio.gather(
            *(
                store.execute("INSERT INTO question_budget VALUES (?, ?)", (f"d{i}", i))
                for i in range(40)
            ),
            *(store.fetchall("SELECT COUNT(*) FROM question_budget") for _ in range(10)),
        )
        assert await store.fetchone("SELECT COUNT(*), SUM(asked_count) FROM question_budget") == (
            40, sum(range(40)),
        )

    with_store(L3Store, tmp_path, body)


def test_reader_connections_cannot_write(tmp_path: Path) -> None:
    async def body(store: L3Store) -> None:
        with pytest.raises(sqlite3.OperationalError):
            await store.fetchall("INSERT INTO question_budget VALUES ('d', 1)")

    with_store(L3Store, tmp_path, body)


def test_closed_store_raises(tmp_path: Path) -> None:
    async def go() -> None:
        store = await L3Store.open(tmp_path / "x.db")
        await store.close()
        await store.close()  # idempotent
        with pytest.raises(MemoryStoreError, match="closed"):
            await store.fetchall("SELECT 1")
        with pytest.raises(MemoryStoreError, match="closed"):
            await store.execute("SELECT 1")

    run(go())


def test_open_fails_on_unusable_path(tmp_path: Path) -> None:
    blocker = tmp_path / "file"
    blocker.write_text("not a directory", encoding="utf-8")
    with pytest.raises(OSError):
        run(L3Store.open(blocker / "sub" / "db.sqlite"))


# ---------------------------------------------------------------- L3 constraints (Req 20.6)

def test_l3_ledger_and_journal_constraints(tmp_path: Path) -> None:
    async def body(s: L3Store) -> None:
        await s.execute(
            "INSERT INTO ledger_entries (entry_id, message_id, bluf_headline, csp_ref, status,"
            " defer_reason, created_at, resolved_at) VALUES ('e1','m1','h','r','PINNED_UNRESOLVED',"
            "'USER_PIN',1,NULL)"
        )
        with pytest.raises(sqlite3.IntegrityError):  # one open entry per message
            await s.execute(
                "INSERT INTO ledger_entries (entry_id, message_id, bluf_headline, csp_ref, status,"
                " created_at) VALUES ('e2','m1','h','r','PINNED_UNRESOLVED',1)"
            )
        with pytest.raises(sqlite3.IntegrityError):  # status CHECK
            await s.execute(
                "INSERT INTO ledger_entries (entry_id, message_id, bluf_headline, csp_ref, status,"
                " created_at, resolved_at) VALUES ('e3','m3','h','r','BOGUS',1,1)"
            )
        with pytest.raises(sqlite3.IntegrityError):  # calibration question needs NULL message_id
            await s.execute(
                "INSERT INTO ledger_entries (entry_id, message_id, bluf_headline, status,"
                " defer_reason, created_at) VALUES ('e4','m4','h','PINNED_UNRESOLVED',"
                "'CALIBRATION_QUESTION',1)"
            )
        await s.execute(
            "INSERT INTO ledger_entries (entry_id, bluf_headline, status, defer_reason, created_at)"
            " VALUES ('e5','h','PINNED_UNRESOLVED','CALIBRATION_QUESTION',1)"
        )
        await s.execute(
            "INSERT INTO wire_journal VALUES ('env1','c1',1,'{}',1)"
        )
        with pytest.raises(sqlite3.IntegrityError):  # (client_id, seq) unique
            await s.execute("INSERT INTO wire_journal VALUES ('env2','c1',1,'{}',1)")
        await s.execute("INSERT INTO wire_journal VALUES ('env3','c2',1,'{}',1)")

    with_store(L3Store, tmp_path, body)


def test_l3_calibration_label_source_kind_is_restricted(tmp_path: Path) -> None:
    async def body(s: L3Store) -> None:
        for kind in ("WRONG_WITH_CORRECTION", "INCIDENT", "ROLLBACK"):
            await s.execute(
                "INSERT INTO calibration_labels VALUES (?, 'q', 0.5, 1, ?, 'ref', 1)",
                (f"l-{kind}", kind),
            )
        for kind in ("APPROVE", "DECLINE", "PRESENTATION_FEEDBACK"):  # Req 18.13
            with pytest.raises(sqlite3.IntegrityError):
                await s.execute(
                    "INSERT INTO calibration_labels VALUES (?, 'q', 0.5, 1, ?, 'ref', 1)",
                    (f"x-{kind}", kind),
                )

    with_store(L3Store, tmp_path, body)


def test_l3_one_active_artifact_version(tmp_path: Path) -> None:
    async def body(s: L3Store) -> None:
        await s.execute("INSERT INTO artifact_versions VALUES ('a',1,'L1',x'00',NULL,1,'ACTIVE')")
        with pytest.raises(sqlite3.IntegrityError):
            await s.execute(
                "INSERT INTO artifact_versions VALUES ('a',2,'L1',x'00',NULL,1,'ACTIVE')"
            )
        await s.execute("INSERT INTO artifact_versions VALUES ('a',2,'L1',x'00',NULL,1,'CANDIDATE')")

    with_store(L3Store, tmp_path, body)


def test_l3_p95_latency_within_50ms(tmp_path: Path) -> None:
    async def body(s: L3Store) -> list[float]:
        samples = []
        for i in range(200):
            t0 = time.perf_counter()
            await s.execute("INSERT INTO question_budget VALUES (?, ?)", (f"d{i}", i))
            await s.fetchone("SELECT asked_count FROM question_budget WHERE local_date = ?", (f"d{i}",))
            samples.append((time.perf_counter() - t0) * 1000)
        return sorted(samples)

    samples = with_store(L3Store, tmp_path, body)
    assert samples[int(len(samples) * 0.95)] <= 50.0


# ---------------------------------------------------------------- L4 (Req 20.7)

def test_l4_fts5_segments_search_with_bm25(tmp_path: Path) -> None:
    async def body(s: L4Store) -> None:
        await s.executemany(
            "INSERT INTO source_segments (text, source_id, byte_start, byte_end) VALUES (?,?,?,?)",
            [
                ("the prod rollout finished on Tuesday", "s1", 0, 36),
                ("rollout rollout rollout notes", "s1", 37, 66),
                ("unrelated gardening text", "s2", 0, 24),
            ],
        )
        rows = await s.fetchall(
            "SELECT source_id, byte_start, byte_end FROM source_segments"
            " WHERE source_segments MATCH ? ORDER BY bm25(source_segments)",
            ("rollout",),
        )
        assert [(r[0], int(r[1])) for r in rows] == [("s1", 37), ("s1", 0)]
        assert await s.fetchall(
            "SELECT 1 FROM source_segments WHERE source_segments MATCH 'nonexistentword'"
        ) == []
        # unicode61 tokenizer folds case
        assert len(await s.fetchall(
            "SELECT 1 FROM source_segments WHERE source_segments MATCH 'TUESDAY'")) == 1

    with_store(L4Store, tmp_path, body)


def test_l4_constraints(tmp_path: Path) -> None:
    span = (
        "INSERT INTO provenance_spans (message_id, span_id, source_id, source_title, byte_start,"
        " byte_end, tx_from_ms) VALUES (?, ?, 's', 't', 0, 5, 1)"
    )

    async def body(s: L4Store) -> None:
        await s.execute(span, ("m1", "sp1"))
        with pytest.raises(sqlite3.IntegrityError):  # UNIQUE (message_id, span_id)
            await s.execute(span, ("m1", "sp1"))
        await s.execute(span, ("m1", "sp2"))
        row = await s.fetchone("SELECT valid_from_ms, valid_to_ms, tx_to_ms FROM provenance_spans")
        assert row == (None, None, None)  # NULL = unbounded / current

        await s.execute("INSERT INTO salience_priors VALUES ('c', 0.3, 1, 1)")
        with pytest.raises(sqlite3.IntegrityError):
            await s.execute("INSERT INTO salience_priors VALUES ('d', 0.31, 1, 1)")
        with pytest.raises(sqlite3.IntegrityError):
            await s.execute("INSERT INTO salience_priors VALUES ('e', -0.31, 1, 1)")
        with pytest.raises(sqlite3.IntegrityError):
            await s.execute("INSERT INTO salience_evidence VALUES ('v','c','m','OTHER',1.0,1)")
        await s.execute("INSERT INTO source_snapshots VALUES ('h1',3,'TEXT',1)")
        await s.execute("INSERT INTO source_snapshots VALUES ('h2',3,'TEXT',1)")
        await s.execute("INSERT INTO source_titles VALUES ('p','Title','h1','/p',1,NULL)")
        with pytest.raises(sqlite3.IntegrityError):  # current title unique per project
            await s.execute("INSERT INTO source_titles VALUES ('p','Title','h2','/q',2,NULL)")

    with_store(L4Store, tmp_path, body)


def test_l4_p95_latency_within_200ms(tmp_path: Path) -> None:
    async def body(s: L4Store) -> list[float]:
        await s.executemany(
            "INSERT INTO source_segments (text, source_id, byte_start, byte_end) VALUES (?,?,?,?)",
            [(f"segment {i} about topic{i % 20}", "s", i, i + 1) for i in range(500)],
        )
        samples = []
        for i in range(100):
            t0 = time.perf_counter()
            await s.fetchall(
                "SELECT byte_start FROM source_segments WHERE source_segments MATCH ? LIMIT 5",
                (f"topic{i % 20}",),
            )
            samples.append((time.perf_counter() - t0) * 1000)
        return sorted(samples)

    samples = with_store(L4Store, tmp_path, body)
    assert samples[int(len(samples) * 0.95)] <= 200.0
