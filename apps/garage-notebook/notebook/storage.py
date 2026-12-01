"""SQLite storage for runs, built on the engine's SqliteStore (WAL, one writer, migrations)."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path
from typing import Any, ClassVar, Self

from capme.csp.models import CSP
from capme.csp.validator import csp_from_json, csp_to_json
from capme.memory.sqlite import SqliteStore

from . import clock, eventlog
from .profiles import DEFAULT_PROFILE_ID

MAX_REJECTED_TEXT = 2000
MAX_PROJECT_ID = 60
MAX_PROJECT_NAME = 60


def slugify(name: str) -> str:
    """"Indian club #2" becomes "indian-club-2": lowercase letters, digits, hyphens. Starts with a letter."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:MAX_PROJECT_ID]
    slug = slug.strip("-") or "project"
    return slug if slug[0].isalpha() else f"p-{slug}"[:MAX_PROJECT_ID]


class RunExistsError(Exception):
    """A run with this number, or this request id, is already stored for the user."""


@dataclass(frozen=True)
class StoredRun:
    user_id: str
    run_number: int
    request_id: str
    captured_at: str
    narration_text: str
    csp: CSP
    profile_id: str = DEFAULT_PROFILE_ID
    profile_hash: str = ""  # empty for runs stored before profiles existed
    project_id: str = ""  # empty means the profile's default project (whose id is the profile id)

    @property
    def scope(self) -> str:
        """The key the run's number counts in: its project, or the profile for a default project."""
        return self.project_id or self.profile_id


@dataclass(frozen=True)
class StoredProject:
    user_id: str
    project_id: str
    profile_id: str
    name: str
    created_at: str
    archived: bool = False


@dataclass(frozen=True)
class StoredRejection:
    id: int
    user_id: str
    profile_id: str
    request_id: str
    captured_at: str
    narration_text: str
    error_code: str
    message: str
    stored_at: str


@dataclass(frozen=True)
class StoredDraft:
    """A profile draft, rebuilt from its events. ``status`` is pending until a decision event follows it."""

    seq: int
    at: str
    base_id: str
    new_id: str
    description: str
    diff: dict[str, Any]
    diff_sha256: str
    profile_sha256: str
    model: dict[str, Any]
    status: str = "pending"
    decided_at: str | None = None
    decision_seq: int | None = None
    event_hash: str = ""


@dataclass(frozen=True)
class StoredClarification:
    user_id: str
    run_number: int
    request_id: str
    reference_run: int
    answer_text: str
    captured_at: str
    profile_id: str = DEFAULT_PROFILE_ID
    project_id: str = ""


_RUN_COLUMNS = (
    "user_id, run_number, request_id, captured_at, narration_text, csp_json, profile_id, profile_hash, project_id"
)
_CLARIFICATION_COLUMNS = (
    "user_id, run_number, request_id, reference_run, answer_text, captured_at, profile_id, project_id"
)
_PROJECT_COLUMNS = "user_id, project_id, profile_id, name, created_at, archived"


def _now() -> str:
    return clock.now().isoformat()


def _run_from_row(row: tuple[object, ...]) -> StoredRun:
    return StoredRun(
        user_id=str(row[0]),
        run_number=int(str(row[1])),
        request_id=str(row[2]),
        captured_at=str(row[3]),
        narration_text=str(row[4]),
        csp=csp_from_json(str(row[5]).encode("utf-8")),
        profile_id=str(row[6]),
        profile_hash=str(row[7]),
        project_id=str(row[8]),
    )


def _project_from_row(row: tuple[object, ...]) -> StoredProject:
    return StoredProject(
        user_id=str(row[0]), project_id=str(row[1]), profile_id=str(row[2]), name=str(row[3]),
        created_at=str(row[4]), archived=bool(row[5]),
    )


def _clarification_from_row(row: tuple[object, ...]) -> StoredClarification:
    return StoredClarification(
        user_id=str(row[0]),
        run_number=int(str(row[1])),
        request_id=str(row[2]),
        reference_run=int(str(row[3])),
        answer_text=str(row[4]),
        captured_at=str(row[5]),
        profile_id=str(row[6]),
        project_id=str(row[7]),
    )


class RunStore(SqliteStore):
    """Runs and clarifications. Every query filters on user_id and uses bound parameters."""

    migrations_name: ClassVar[str] = "runs"

    @classmethod
    async def open_runs(cls, path: Path) -> Self:
        store = await cls.open(path, migrations=resources.files("notebook").joinpath("migrations"))
        try:
            await store._backfill_events()
        except BaseException:
            await store.close()
            raise
        return store

    async def _backfill_events(self) -> None:
        """Log runs stored before the event log existed, marked as backfilled.

        They can only be protected from this moment on. If one was altered earlier, the log cannot
        know. A run that already has an event is left alone.
        """
        async with self.write() as conn:
            async with conn.execute(
                "SELECT r.user_id, r.profile_id, r.run_number, r.request_id, r.narration_text, r.csp_json,"
                " r.profile_hash, r.project_id FROM runs r WHERE NOT EXISTS (SELECT 1 FROM events e WHERE e.kind = ?"
                " AND e.subject = r.project_id || ':' || r.run_number)"
                " ORDER BY r.stored_at, r.project_id, r.run_number",
                (eventlog.RUN_STORED,),
            ) as cur:
                missing = list(await cur.fetchall())
            for user_id, profile_id, run_number, request_id, narration, csp_json, profile_hash, project_id in missing:
                csp = csp_from_json(str(csp_json).encode("utf-8"))
                cue = csp.epistemic_summary.earcon_cue
                await eventlog.append_event(
                    conn, eventlog.RUN_STORED, str(user_id), str(profile_id), f"{project_id}:{run_number}",
                    eventlog.run_payload(
                        int(run_number), str(request_id), str(csp_json), str(narration), str(csp.message_id),
                        cue.name if cue else None, csp.epistemic_summary.has_unresolved_conflict,
                        str(profile_hash), backfilled=True,
                        project=None if project_id == profile_id else str(project_id),
                    ),
                )

    async def add_run(
        self,
        user_id: str,
        run_number: int,
        request_id: str,
        captured_at: str,
        narration_text: str,
        csp: CSP,
        profile_id: str = DEFAULT_PROFILE_ID,
        profile_hash: str = "",
        llm: dict[str, object] | None = None,
        project_id: str | None = None,
    ) -> None:
        """Store a run and log it in the same transaction, so neither exists without the other.

        ``llm`` is what the model did for this run, when it was asked. It goes into the run's event.
        ``project_id`` defaults to the profile's default project.
        """
        scope = project_id or profile_id
        csp_json = csp_to_json(csp).decode("utf-8")
        cue = csp.epistemic_summary.earcon_cue
        try:
            async with self.write() as conn:
                await conn.execute(
                    "INSERT INTO runs (user_id, project_id, profile_id, run_number, request_id, captured_at,"
                    " narration_text, csp_json, stored_at, profile_hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, scope, profile_id, run_number, request_id, captured_at, narration_text, csp_json,
                     _now(), profile_hash),
                )
                await eventlog.append_event(
                    conn, eventlog.RUN_STORED, user_id, profile_id, f"{scope}:{run_number}",
                    eventlog.run_payload(
                        run_number, request_id, csp_json, narration_text, str(csp.message_id),
                        cue.name if cue else None, csp.epistemic_summary.has_unresolved_conflict, profile_hash,
                        llm=llm, project=None if scope == profile_id else scope,
                    ),
                )
        except sqlite3.IntegrityError as exc:
            raise RunExistsError(f"run {run_number} or request {request_id} already stored") from exc

    async def get_run(
        self, user_id: str, run_number: int, profile_id: str = DEFAULT_PROFILE_ID, project_id: str | None = None
    ) -> StoredRun | None:
        row = await self.fetchone(
            f"SELECT {_RUN_COLUMNS} FROM runs WHERE user_id = ? AND project_id = ? AND run_number = ?",
            (user_id, project_id or profile_id, run_number),
        )
        return _run_from_row(row) if row else None

    async def get_run_by_request(self, user_id: str, request_id: str) -> StoredRun | None:
        row = await self.fetchone(
            f"SELECT {_RUN_COLUMNS} FROM runs WHERE user_id = ? AND request_id = ?",
            (user_id, request_id),
        )
        return _run_from_row(row) if row else None

    async def list_runs(
        self, user_id: str, profile_id: str | None = DEFAULT_PROFILE_ID, project_id: str | None = None
    ) -> list[StoredRun]:
        """The user's runs in order. One project's when ``project_id`` is given, else one profile's
        (every project of it), else with ``profile_id=None`` every run."""
        if project_id is not None:
            rows = await self.fetchall(
                f"SELECT {_RUN_COLUMNS} FROM runs WHERE user_id = ? AND project_id = ? ORDER BY run_number",
                (user_id, project_id),
            )
        elif profile_id is None:
            rows = await self.fetchall(
                f"SELECT {_RUN_COLUMNS} FROM runs WHERE user_id = ? ORDER BY project_id, run_number",
                (user_id,),
            )
        else:
            rows = await self.fetchall(
                f"SELECT {_RUN_COLUMNS} FROM runs WHERE user_id = ? AND profile_id = ? ORDER BY run_number",
                (user_id, profile_id),
            )
        return [_run_from_row(r) for r in rows]

    async def next_run_number(
        self, user_id: str, profile_id: str = DEFAULT_PROFILE_ID, project_id: str | None = None
    ) -> int:
        row = await self.fetchone(
            "SELECT COALESCE(MAX(run_number), 0) + 1 FROM runs WHERE user_id = ? AND project_id = ?",
            (user_id, project_id or profile_id),
        )
        return int(str(row[0])) if row else 1

    async def count_runs_by_profile(self, user_id: str) -> dict[str, int]:
        rows = await self.fetchall(
            "SELECT profile_id, COUNT(*) FROM runs WHERE user_id = ? GROUP BY profile_id ORDER BY profile_id",
            (user_id,),
        )
        return {str(r[0]): int(str(r[1])) for r in rows}

    async def add_rejection(
        self,
        user_id: str,
        profile_id: str,
        request_id: str,
        captured_at: str,
        narration_text: str,
        error_code: str,
        message: str,
    ) -> None:
        """Remember a refused narration and log it. A repeated request id is stored once."""
        async with self.write() as conn:
            cur = await conn.execute(
                "INSERT OR IGNORE INTO rejections (user_id, profile_id, request_id, captured_at,"
                " narration_text, error_code, message, stored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (user_id, profile_id, request_id, captured_at, narration_text[:MAX_REJECTED_TEXT],
                 error_code, message[:500], _now()),
            )
            if cur.rowcount > 0:
                await eventlog.append_event(
                    conn, eventlog.NARRATION_REJECTED, user_id, profile_id, request_id,
                    {"request_id": request_id, "error_code": error_code,
                     "narration_sha256": eventlog.sha256_text(narration_text[:MAX_REJECTED_TEXT])},
                )

    async def add_event(
        self, kind: str, user_id: str, profile_id: str, subject: str, payload: dict[str, object]
    ) -> int:
        """Append one event on its own (for things that are not a stored run, such as a profile save)."""
        async with self.write() as conn:
            return await eventlog.append_event(conn, kind, user_id, profile_id, subject, dict(payload))

    async def add_draft(self, user_id: str, base_id: str, payload: dict[str, Any]) -> int:
        """Log a drafted profile. It is pending until ``decide_draft`` follows it."""
        return await self.add_event(eventlog.PROFILE_DRAFTED, user_id, base_id, f"draft:{payload['new_id']}", payload)

    async def decide_draft(self, user_id: str, draft: StoredDraft, decision: str, extra: dict[str, Any] | None = None) -> int:
        """Log the owner's decision on a draft. The event names the draft and the hash of the diff the owner saw."""
        payload = {"draft_seq": draft.seq, "decision": decision, "diff_sha256": draft.diff_sha256,
                   "profile_sha256": draft.profile_sha256, "new_id": draft.new_id, **(extra or {})}
        return await self.add_event(eventlog.PROFILE_DRAFT_DECIDED, user_id, draft.base_id, f"draft:{draft.new_id}", payload)

    async def list_drafts(self) -> list[StoredDraft]:
        """Every draft, newest first, with its status taken from the decision events."""
        rows = await self.fetchall(
            "SELECT seq, at, kind, payload, hash FROM events WHERE kind IN (?, ?) ORDER BY seq",
            (eventlog.PROFILE_DRAFTED, eventlog.PROFILE_DRAFT_DECIDED),
        )
        drafts: dict[int, StoredDraft] = {}
        for seq, at, kind, payload_text, digest in rows:
            try:
                payload = json.loads(str(payload_text))
                if kind == eventlog.PROFILE_DRAFTED:
                    drafts[int(str(seq))] = StoredDraft(
                        int(str(seq)), str(at), str(payload["base"]), str(payload["new_id"]), str(payload["description"]),
                        dict(payload["diff"]), str(payload["diff_sha256"]), str(payload["profile_sha256"]),
                        dict(payload.get("model", {})), event_hash=str(digest))
                else:
                    target = int(payload["draft_seq"])
                    if target in drafts and drafts[target].status == "pending":
                        drafts[target] = replace(drafts[target], status=str(payload["decision"]), decided_at=str(at),
                                                 decision_seq=int(str(seq)))
            except (ValueError, KeyError, TypeError):
                continue  # an event that is not a draft record is not a draft
        return sorted(drafts.values(), key=lambda d: d.seq, reverse=True)

    async def get_draft(self, seq: int) -> StoredDraft | None:
        return next((d for d in await self.list_drafts() if d.seq == seq), None)

    async def get_run_event(self, scope: str, run_number: int) -> dict[str, object] | None:
        """The event that logged a run (``scope`` is its project id), or None if the run has none."""
        row = await self.fetchone(
            "SELECT seq, at, kind, payload, hash FROM events WHERE kind = ? AND subject = ?"
            " ORDER BY seq LIMIT 1",
            (eventlog.RUN_STORED, f"{scope}:{run_number}"),
        )
        if row is None:
            return None
        return {"seq": int(str(row[0])), "at": row[1], "kind": row[2], "payload": row[3], "hash": row[4]}

    async def list_events(self, limit: int = 200, offset: int = 0) -> list[dict[str, object]]:
        rows = await self.fetchall(
            "SELECT seq, at, kind, user_id, profile_id, subject, payload, prev_hash, hash FROM events"
            " ORDER BY seq DESC LIMIT ? OFFSET ?",
            (limit, offset),
        )
        return [
            {"seq": int(str(r[0])), "at": r[1], "kind": r[2], "user_id": r[3], "profile_id": r[4],
             "subject": r[5], "payload": r[6], "prev_hash": r[7], "hash": r[8]}
            for r in rows
        ]

    async def list_rejections(self, user_id: str, limit: int = 200) -> list[StoredRejection]:
        rows = await self.fetchall(
            "SELECT id, user_id, profile_id, request_id, captured_at, narration_text, error_code,"
            " message, stored_at FROM rejections WHERE user_id = ? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
        return [
            StoredRejection(int(str(r[0])), str(r[1]), str(r[2]), str(r[3]), str(r[4]), str(r[5]),
                            str(r[6]), str(r[7]), str(r[8]))
            for r in rows
        ]

    async def add_clarification(
        self,
        user_id: str,
        run_number: int,
        request_id: str,
        reference_run: int,
        answer_text: str,
        captured_at: str,
        profile_id: str = DEFAULT_PROFILE_ID,
        project_id: str | None = None,
    ) -> None:
        scope = project_id or profile_id
        try:
            async with self.write() as conn:
                await conn.execute(
                    "INSERT INTO clarifications (user_id, project_id, profile_id, run_number, request_id,"
                    " reference_run, answer_text, captured_at, stored_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (user_id, scope, profile_id, run_number, request_id, reference_run, answer_text, captured_at,
                     _now()),
                )
                await eventlog.append_event(
                    conn, eventlog.CLARIFICATION_STORED, user_id, profile_id, f"{scope}:{run_number}",
                    {"run": run_number, "request_id": request_id, "reference_run": reference_run,
                     "answer_sha256": eventlog.sha256_text(answer_text)},
                )
        except sqlite3.IntegrityError as exc:
            raise RunExistsError(f"run {run_number} is already clarified") from exc

    async def get_clarification(
        self, user_id: str, run_number: int, profile_id: str = DEFAULT_PROFILE_ID, project_id: str | None = None
    ) -> StoredClarification | None:
        row = await self.fetchone(
            f"SELECT {_CLARIFICATION_COLUMNS} FROM clarifications"
            " WHERE user_id = ? AND project_id = ? AND run_number = ?",
            (user_id, project_id or profile_id, run_number),
        )
        return _clarification_from_row(row) if row else None

    async def get_clarification_by_request(
        self, user_id: str, request_id: str
    ) -> StoredClarification | None:
        row = await self.fetchone(
            f"SELECT {_CLARIFICATION_COLUMNS} FROM clarifications"
            " WHERE user_id = ? AND request_id = ?",
            (user_id, request_id),
        )
        return _clarification_from_row(row) if row else None

    # ---- answers ---------------------------------------------------------------------------

    async def add_answers(
        self, user_id: str, profile_id: str, project_id: str, request_id: str, narration: str,
        answers: list[dict[str, Any]], run_number: int | None,
    ) -> None:
        """Log the answers given to one narration. The event is how a repeated request gets the same answers."""
        await self.add_event(
            eventlog.QUESTION_ANSWERED, user_id, profile_id, request_id,
            {"project": project_id, "request_id": request_id, "narration": narration[:MAX_REJECTED_TEXT],
             "run": run_number, "answers": answers},
        )

    async def get_answers(self, request_id: str) -> dict[str, Any] | None:
        """The logged answers for a request id, or None."""
        row = await self.fetchone(
            "SELECT payload FROM events WHERE kind = ? AND subject = ? ORDER BY seq LIMIT 1",
            (eventlog.QUESTION_ANSWERED, request_id),
        )
        if row is None:
            return None
        try:
            loaded = json.loads(str(row[0]))
        except ValueError:
            return None
        return loaded if isinstance(loaded, dict) else None

    async def list_answer_events(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = await self.fetchall(
            "SELECT seq, at, profile_id, payload FROM events WHERE kind = ? ORDER BY seq DESC LIMIT ?",
            (eventlog.QUESTION_ANSWERED, limit),
        )
        out: list[dict[str, Any]] = []
        for seq, at, profile_id, payload in rows:
            try:
                data = json.loads(str(payload))
            except ValueError:
                continue
            if isinstance(data, dict):
                out.append({"seq": int(str(seq)), "at": str(at), "profile": str(profile_id), **data})
        return out

    # ---- projects --------------------------------------------------------------------------

    async def count_runs_by_project(self, user_id: str) -> dict[str, int]:
        rows = await self.fetchall(
            "SELECT project_id, COUNT(*) FROM runs WHERE user_id = ? GROUP BY project_id", (user_id,)
        )
        return {str(r[0]): int(str(r[1])) for r in rows}

    async def get_project(self, user_id: str, project_id: str) -> StoredProject | None:
        row = await self.fetchone(
            f"SELECT {_PROJECT_COLUMNS} FROM projects WHERE user_id = ? AND project_id = ?", (user_id, project_id)
        )
        return _project_from_row(row) if row else None

    async def list_projects(self, user_id: str, include_archived: bool = False) -> list[StoredProject]:
        rows = await self.fetchall(
            f"SELECT {_PROJECT_COLUMNS} FROM projects WHERE user_id = ?"
            + ("" if include_archived else " AND archived = 0") + " ORDER BY created_at, project_id",
            (user_id,),
        )
        return [_project_from_row(r) for r in rows]

    async def ensure_default_project(self, user_id: str, profile_id: str, profile_name: str) -> StoredProject:
        """The profile's default project (id equal to the profile id), made on first use."""
        found = await self.get_project(user_id, profile_id)
        if found is not None:
            return found
        project = StoredProject(user_id, profile_id, profile_id, f"{profile_name} notebook", _now())
        await self._insert_project(project, log=False)  # not something the user did, so no event
        return project

    async def create_project(self, user_id: str, name: str, profile_id: str, reserved: set[str]) -> StoredProject:
        """Make a project. Its id is a slug of the name, made unique, and never a profile id."""
        taken = {p.project_id for p in await self.list_projects(user_id, include_archived=True)} | reserved
        base = slugify(name)
        project_id, n = base, 1
        while project_id in taken:
            n += 1
            project_id = f"{base[:MAX_PROJECT_ID - 4]}-{n}"
        project = StoredProject(user_id, project_id, profile_id, name.strip(), _now())
        await self._insert_project(project)
        return project

    async def _insert_project(self, project: StoredProject, log: bool = True) -> None:
        async with self.write() as conn:
            await conn.execute(
                "INSERT OR IGNORE INTO projects (user_id, project_id, profile_id, name, created_at, archived)"
                " VALUES (?, ?, ?, ?, ?, 0)",
                (project.user_id, project.project_id, project.profile_id, project.name, project.created_at),
            )
            if log:
                await eventlog.append_event(
                    conn, eventlog.PROJECT_CREATED, project.user_id, project.profile_id, project.project_id,
                    {"project": project.project_id, "profile": project.profile_id, "name": project.name},
                )

    async def update_project(
        self, user_id: str, project_id: str, name: str | None = None, archived: bool | None = None
    ) -> StoredProject | None:
        current = await self.get_project(user_id, project_id)
        if current is None:
            return None
        new_name = current.name if name is None else name.strip()
        new_archived = current.archived if archived is None else archived
        async with self.write() as conn:
            await conn.execute(
                "UPDATE projects SET name = ?, archived = ? WHERE user_id = ? AND project_id = ?",
                (new_name, int(new_archived), user_id, project_id),
            )
            await eventlog.append_event(
                conn, eventlog.PROJECT_UPDATED, user_id, current.profile_id, project_id,
                {"project": project_id, "name": new_name, "archived": new_archived},
            )
        return StoredProject(user_id, project_id, current.profile_id, new_name, current.created_at, new_archived)
