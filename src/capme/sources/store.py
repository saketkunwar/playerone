"""LocalFileSourceStore and SyncSourceView (Req 12.1, 12.6, 12.8, 12.10).

Snapshot bytes live in ``snapshot_dir/<sha256>`` and never change. Titles, history, segments
(FTS5), skips and scan state live in the L4 database. A snapshot is deletable only when no
``source_titles`` row, ``provenance_spans`` row, ``turn_record_spans`` row, ``turn_records`` row or
``csp_citations`` row references it (Req 12.8; ``prune``).

Pass ``l4=`` (and ``l3=``) to share open stores. Without them each call opens, uses and closes the
database named by ``db_path`` (``l3_path``).
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import time
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from capme.csp.prompts import SourceSegment
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.segments import Segment, line_segments, segment_text

DEFAULT_SEARCH_LIMIT = 12
SNAPSHOT_KINDS = frozenset(
    {"TEXT", "PDF_TEXT", "TURN_RECORD", "WORK_DIFF", "CHECK_RUN", "FACTS"}
)
_WORD = re.compile(r"\w+")


class SourceStoreError(Exception):
    pass


@dataclass(frozen=True)
class SourceRecord:
    source_id: str
    title: str
    byte_length: int
    kind: str


@dataclass(frozen=True)
class Span:
    source_id: str
    byte_start: int
    byte_end: int
    text: str
    source_title: str | None = None


@dataclass(frozen=True)
class SkipRecord:
    path: str
    reason: str


@dataclass(frozen=True)
class ScanEntry:
    size: int
    mtime_ns: int
    source_id: str


def source_id_of(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def read_snapshot_range(snapshot_dir: Path, source_id: str, start: int, end: int) -> bytes:
    path = snapshot_dir / source_id
    try:
        size = path.stat().st_size
        if not 0 <= start <= end <= size:
            raise ValueError(f"range [{start}, {end}) is outside the snapshot of {size} bytes")
        with path.open("rb") as f:
            f.seek(start)
            return f.read(end - start)
    except FileNotFoundError:
        raise KeyError(source_id) from None


class SyncSourceView:
    """Synchronous ``SourceReader`` for ``validate_csp``, scoped to one project.

    Titles come from a mapping the store keeps current; snapshot bytes are read from disk.
    """

    def __init__(self, snapshot_dir: Path, titles: dict[str, str]) -> None:
        self._dir = snapshot_dir
        self._titles = titles

    def resolve(self, source_title: str) -> SourceRecord | None:
        sid = self._titles.get(source_title)
        if sid is None:
            return None
        try:
            size = self.length(sid)
        except KeyError:
            return None
        return SourceRecord(sid, source_title, size, "")

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        return read_snapshot_range(self._dir, source_id, start, end)

    def length(self, source_id: str) -> int:
        try:
            return (self._dir / source_id).stat().st_size
        except FileNotFoundError:
            raise KeyError(source_id) from None

    def table(self) -> list[SourceSegment]:
        """The segment table offered to the model: every current title and its length."""
        rows: list[SourceSegment] = []
        for title in sorted(self._titles):
            try:
                rows.append(SourceSegment(title=title, length=self.length(self._titles[title])))
            except KeyError:
                continue
        return rows


class LocalFileSourceStore:
    def __init__(
        self,
        project_id: str,
        snapshot_dir: Path,
        db_path: Path,
        *,
        l4: L4Store | None = None,
        l3: L3Store | None = None,
        l3_path: Path | None = None,
        search_limit: int = DEFAULT_SEARCH_LIMIT,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.project_id = project_id
        self.snapshot_dir = Path(snapshot_dir)
        self.db_path = Path(db_path)
        self._l4 = l4
        self._l3 = l3
        self._l3_path = l3_path
        self.search_limit = search_limit
        self._clock = clock
        self._titles: dict[str, str] = {}
        self.view = SyncSourceView(self.snapshot_dir, self._titles)

    # --- database access -------------------------------------------------------------------

    @asynccontextmanager
    async def _db(self) -> AsyncIterator[L4Store]:
        if self._l4 is not None:
            yield self._l4
            return
        db = await L4Store.open(self.db_path)
        try:
            yield db
        finally:
            await db.close()

    @asynccontextmanager
    async def _l3db(self) -> AsyncIterator[L3Store | None]:
        if self._l3 is not None:
            yield self._l3
        elif self._l3_path is not None:
            db = await L3Store.open(self._l3_path)
            try:
                yield db
            finally:
                await db.close()
        else:
            yield None

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    # --- snapshots and titles --------------------------------------------------------------

    def _write_snapshot(self, source_id: str, data: bytes) -> None:
        path = self.snapshot_dir / source_id
        if path.exists():
            return
        self.snapshot_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{source_id}.{os.getpid()}.tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)

    async def register(
        self,
        title: str,
        text: str,
        *,
        kind: str = "TEXT",
        origin_path: str | None = None,
        segments: Sequence[Segment] | None = None,
    ) -> SourceRecord:
        """Store ``text`` as an immutable snapshot and point ``title`` at it (Req 12.1, 12.7).

        ``segments`` replaces the default segmenting. A TURN_RECORD without ``segments`` is
        segmented one line per segment (DA-6).
        """
        kind = kind.upper()
        if kind not in SNAPSHOT_KINDS:
            raise SourceStoreError(f"unknown snapshot kind {kind!r}")
        if not title:
            raise SourceStoreError("source title must not be empty")
        data = text.encode("utf-8")
        sid = source_id_of(data)
        if segments is None:
            segments = line_segments(text) if kind == "TURN_RECORD" else segment_text(text)
        await asyncio.to_thread(self._write_snapshot, sid, data)
        now = self._now_ms()
        async with self._db() as db:
            async with db.write() as conn:
                await conn.execute(
                    "INSERT OR IGNORE INTO source_snapshots (source_id, byte_length, kind, created_at)"
                    " VALUES (?, ?, ?, ?)",
                    (sid, len(data), kind, now),
                )
                async with conn.execute(
                    "SELECT source_id FROM source_titles WHERE project_id = ? AND title = ?"
                    " AND to_ms IS NULL",
                    (self.project_id, title),
                ) as cur:
                    current = await cur.fetchone()
                if current is None or current[0] != sid:
                    async with conn.execute(
                        "SELECT 1 FROM source_titles WHERE project_id = ? AND source_id = ? LIMIT 1",
                        (self.project_id, sid),
                    ) as cur2:
                        indexed = await cur2.fetchone() is not None
                    if current is not None:
                        await conn.execute(
                            "UPDATE source_titles SET to_ms = ? WHERE project_id = ? AND title = ?"
                            " AND to_ms IS NULL",
                            (now, self.project_id, title),
                        )
                    await conn.execute(
                        "INSERT INTO source_titles (project_id, title, source_id, origin_path, from_ms)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (self.project_id, title, sid, origin_path, now),
                    )
                    if not indexed:
                        await conn.executemany(
                            "INSERT INTO source_segments (text, source_id, project_id, byte_start,"
                            " byte_end) VALUES (?, ?, ?, ?, ?)",
                            [
                                (s.text, sid, self.project_id, s.byte_start, s.byte_end)
                                for s in segments
                            ],
                        )
        self._titles[title] = sid
        return SourceRecord(sid, title, len(data), kind)

    async def resolve(self, title: str) -> SourceRecord | None:
        async with self._db() as db:
            row = await db.fetchone(
                "SELECT t.source_id, s.byte_length, s.kind FROM source_titles t"
                " JOIN source_snapshots s ON s.source_id = t.source_id"
                " WHERE t.project_id = ? AND t.title = ? AND t.to_ms IS NULL",
                (self.project_id, title),
            )
        if row is None:
            return None
        return SourceRecord(str(row[0]), title, int(row[1]), str(row[2]))

    async def load_titles(self) -> dict[str, str]:
        """Refresh the title map behind ``view`` from the database."""
        async with self._db() as db:
            rows = await db.fetchall(
                "SELECT title, source_id FROM source_titles WHERE project_id = ? AND to_ms IS NULL",
                (self.project_id,),
            )
        self._titles.clear()
        self._titles.update({str(t): str(s) for t, s in rows})
        return dict(self._titles)

    async def history(self, title: str) -> list[SourceRecord]:
        """Every snapshot the title has pointed at, oldest first."""
        async with self._db() as db:
            rows = await db.fetchall(
                "SELECT t.source_id, s.byte_length, s.kind FROM source_titles t"
                " JOIN source_snapshots s ON s.source_id = t.source_id"
                " WHERE t.project_id = ? AND t.title = ? ORDER BY t.from_ms, t.rowid",
                (self.project_id, title),
            )
        return [SourceRecord(str(r[0]), title, int(r[1]), str(r[2])) for r in rows]

    async def read_bytes(self, source_id: str, byte_start: int, byte_end: int) -> bytes:
        return await asyncio.to_thread(
            read_snapshot_range, self.snapshot_dir, source_id, byte_start, byte_end
        )

    async def length(self, source_id: str) -> int:
        return self.view.length(source_id)

    async def segments(self, source_id: str, limit: int = 1000) -> list[Span]:
        data = await self.read_bytes(source_id, 0, self.view.length(source_id))
        async with self._db() as db:
            row = await db.fetchone("SELECT kind FROM source_snapshots WHERE source_id = ?", (source_id,))
        text = data.decode("utf-8")
        segs = line_segments(text) if row is not None and str(row[0]) == "TURN_RECORD" else segment_text(text)
        return [Span(source_id, s.byte_start, s.byte_end, s.text) for s in segs[:limit]]

    async def search(self, query: str, limit: int | None = None) -> list[Span]:
        """Best-matching segments of the project's current sources (Req 12.6)."""
        words = _WORD.findall(query)
        if not words:
            return []
        match = " OR ".join('"' + w.replace('"', "") + '"' for w in words)
        cap = self.search_limit if limit is None else min(limit, self.search_limit)
        async with self._db() as db:
            rows = await db.fetchall(
                "SELECT t.title, g.source_id, g.byte_start, g.byte_end, g.text"
                " FROM source_segments g JOIN source_titles t ON t.source_id = g.source_id"
                " AND t.project_id = ? AND t.to_ms IS NULL"
                " WHERE source_segments MATCH ? AND g.project_id = ?"
                " ORDER BY bm25(source_segments) LIMIT ?",
                (self.project_id, match, self.project_id, cap),
            )
        return [Span(str(r[1]), int(r[2]), int(r[3]), str(r[4]), str(r[0])) for r in rows]

    # --- scan bookkeeping (used by the indexer) --------------------------------------------

    async def scan_entries(self) -> dict[str, ScanEntry]:
        async with self._db() as db:
            rows = await db.fetchall(
                "SELECT path, size, mtime_ns, source_id FROM source_scan_state WHERE project_id = ?",
                (self.project_id,),
            )
        return {str(r[0]): ScanEntry(int(r[1]), int(r[2]), str(r[3])) for r in rows}

    async def save_scan(
        self, entries: dict[str, ScanEntry], skips: Sequence[SkipRecord]
    ) -> None:
        """Replace the project's scan state and skip list with the result of one scan."""
        now = self._now_ms()
        async with self._db() as db:
            async with db.write() as conn:
                await conn.execute(
                    "DELETE FROM source_scan_state WHERE project_id = ?", (self.project_id,)
                )
                await conn.executemany(
                    "INSERT INTO source_scan_state (project_id, path, size, mtime_ns, source_id)"
                    " VALUES (?, ?, ?, ?, ?)",
                    [(self.project_id, p, e.size, e.mtime_ns, e.source_id) for p, e in entries.items()],
                )
                await conn.execute(
                    "DELETE FROM source_skips WHERE project_id = ?", (self.project_id,)
                )
                await conn.executemany(
                    "INSERT OR REPLACE INTO source_skips (project_id, path, reason, scanned_at)"
                    " VALUES (?, ?, ?, ?)",
                    [(self.project_id, s.path, s.reason, now) for s in skips],
                )

    async def skips(self) -> list[SkipRecord]:
        """Files skipped by the last scan, with the reason (Req 12.4)."""
        async with self._db() as db:
            rows = await db.fetchall(
                "SELECT path, reason FROM source_skips WHERE project_id = ? ORDER BY path",
                (self.project_id,),
            )
        return [SkipRecord(str(r[0]), str(r[1])) for r in rows]

    # --- citations and retention (Req 12.8) ------------------------------------------------

    async def cite(self, message_id: str, source_ids: Iterable[str]) -> None:
        """Record that a stored CSP cites these snapshots, so they are kept."""
        ids = sorted(set(source_ids))
        async with self._l3db() as l3:
            if l3 is None:
                raise SourceStoreError("no L3 store configured to record CSP citations")
            await l3.executemany(
                "INSERT OR IGNORE INTO csp_citations (message_id, source_id) VALUES (?, ?)",
                [(message_id, sid) for sid in ids],
            )

    async def cited_source_ids(self) -> set[str]:
        """Snapshots referenced by any stored CSP, provenance span or Turn_Record."""
        cited: set[str] = set()
        async with self._db() as db:
            rows = await db.fetchall("SELECT DISTINCT source_id FROM provenance_spans")
        cited.update(str(r[0]) for r in rows)
        async with self._l3db() as l3:
            if l3 is not None:
                for sql in (
                    "SELECT DISTINCT source_id FROM csp_citations",
                    "SELECT DISTINCT source_id FROM turn_record_spans",
                    "SELECT DISTINCT source_id FROM turn_records",
                    "SELECT DISTINCT source_id FROM work_diffs WHERE source_id IS NOT NULL",
                    "SELECT DISTINCT source_id FROM check_runs WHERE source_id IS NOT NULL",
                ):
                    cited.update(str(r[0]) for r in await l3.fetchall(sql))
        return cited

    async def forget_session(self, agent_session_id: str, extra_source_ids: Iterable[str] = ()) -> list[str]:
        """Drop one deleted session's titles and every snapshot nothing references any more (Req 17.7).

        Call after the session's L3 rows are gone. The candidates are the snapshots that the
        session's ``turn/`` and ``facts/`` titles pointed at (all history) plus ``extra_source_ids``.
        A candidate still cited by a remaining record, or still named by a title of any Project,
        is kept. Returns the removed source ids.
        """
        sid = agent_session_id
        titles = (f"turn/{sid}/%", f"facts/{sid}/%")
        candidates = {str(x) for x in extra_source_ids}
        async with self._db() as db:
            for pattern in titles:
                rows = await db.fetchall(
                    "SELECT DISTINCT source_id FROM source_titles WHERE project_id = ? AND title LIKE ?",
                    (self.project_id, pattern),
                )
                candidates.update(str(r[0]) for r in rows)
            async with db.write() as conn:
                for pattern in titles:
                    await conn.execute(
                        "DELETE FROM source_titles WHERE project_id = ? AND title LIKE ?",
                        (self.project_id, pattern),
                    )
        cited = await self.cited_source_ids()
        removed: list[str] = []
        async with self._db() as db:
            async with db.write() as conn:
                for source_id in sorted(candidates - cited):
                    async with conn.execute(
                        "SELECT 1 FROM source_titles WHERE source_id = ? LIMIT 1", (source_id,)
                    ) as cur:
                        if await cur.fetchone() is not None:
                            continue
                    await conn.execute("DELETE FROM source_segments WHERE source_id = ?", (source_id,))
                    await conn.execute("DELETE FROM source_scan_state WHERE source_id = ?", (source_id,))
                    await conn.execute("DELETE FROM source_snapshots WHERE source_id = ?", (source_id,))
                    removed.append(source_id)
        for source_id in removed:
            (self.snapshot_dir / source_id).unlink(missing_ok=True)
        await self.load_titles()
        return removed

    async def prune(self, older_than_ms: int) -> list[str]:
        """Drop superseded title history older than the cutoff and unreferenced snapshots.

        A snapshot cited by a stored CSP, provenance span or Turn_Record is never removed, and
        neither is one that a title row (current or historic) still points at.
        """
        cited = await self.cited_source_ids()
        deleted: list[str] = []
        async with self._db() as db:
            async with db.write() as conn:
                async with conn.execute(
                    "SELECT rowid, source_id FROM source_titles WHERE project_id = ?"
                    " AND to_ms IS NOT NULL AND to_ms < ?",
                    (self.project_id, older_than_ms),
                ) as cur:
                    old = [(int(r[0]), str(r[1])) for r in await cur.fetchall()]
                for rowid, sid in old:
                    if sid not in cited:
                        await conn.execute("DELETE FROM source_titles WHERE rowid = ?", (rowid,))
                await conn.execute(
                    "DELETE FROM source_segments WHERE project_id = ? AND source_id NOT IN"
                    " (SELECT source_id FROM source_titles WHERE project_id = ?)",
                    (self.project_id, self.project_id),
                )
                await conn.execute(
                    "DELETE FROM source_scan_state WHERE project_id = ? AND source_id NOT IN"
                    " (SELECT source_id FROM source_titles WHERE project_id = ?)",
                    (self.project_id, self.project_id),
                )
                async with conn.execute(
                    "SELECT source_id FROM source_snapshots WHERE source_id NOT IN"
                    " (SELECT source_id FROM source_titles)"
                ) as cur:
                    orphans = [str(r[0]) for r in await cur.fetchall()]
                for sid in orphans:
                    if sid in cited:
                        continue
                    await conn.execute("DELETE FROM source_snapshots WHERE source_id = ?", (sid,))
                    deleted.append(sid)
        for sid in deleted:
            (self.snapshot_dir / sid).unlink(missing_ok=True)
        await self.load_titles()
        return deleted
