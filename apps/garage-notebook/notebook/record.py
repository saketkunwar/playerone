"""Record a demo: build each run in order, store it in its own database, and log it.

The recording is made under a fixed clock and fixed ids (``notebook.clock``), and with the model's
answers taken from the saved cache, so recording the same demo twice gives the same database content,
event hashes included. The database is what the static replay site is built from.

The mallet recording also holds the drafted ``grain_type`` profile and its approval, because the CAPME
audit demo shows that as its Agent_Action. The approved profile is saved to a temporary folder, not
into the owner's profiles.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import clock, demo, eventlog, service
from .llm import draft as drafting
from .llm.approval import approve_draft
from .llm.fallback import Proposer
from .profiles import PROFILES_DIR_ENV, registry
from .service import DEFAULT_USER_ID
from .storage import RunStore

RECORDED_DIR = Path(__file__).resolve().parent / "demos" / "recorded"
STARTS = {
    "joinery-mallet": datetime(2026, 1, 10, 9, 0, tzinfo=UTC),
    "joinery-gada": datetime(2026, 1, 17, 9, 0, tzinfo=UTC),
}
GRAIN_DESCRIPTION = "I also want to record the grain of the wood: straight, curly, interlocked or wavy."
GRAIN_PROFILE_ID = "joinery_grain"
DRAFT_DEMOS = ("joinery-mallet",)
LABEL = "Illustrative placeholder numbers. A recorded replay: no live model calls."


class RecordingError(Exception):
    """The recording could not be made, or did not verify."""


@dataclass(frozen=True)
class RecordResult:
    demo_id: str
    db_path: Path
    audio_manifest: Path
    runs: int
    asked: int
    accepted: int
    refused: int
    events: int
    head_hash: str
    drafted: bool


@contextmanager
def _profiles_in(directory: str) -> Iterator[None]:
    previous = os.environ.get(PROFILES_DIR_ENV)
    os.environ[PROFILES_DIR_ENV] = directory
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(PROFILES_DIR_ENV, None)
        else:
            os.environ[PROFILES_DIR_ENV] = previous


def audio_manifest(demo_id: str, narrations: list[str]) -> dict[str, object]:
    """Which audio file each run's replay looks for. A missing file is skipped. The owner records them later."""
    return {
        "demo_id": demo_id,
        "note": "Read each line aloud and save it under the file name given. The replay plays a file if it exists and skips it if not.",
        "runs": [{"run": n, "file": f"audio/{demo_id}/{n:02d}.mp3", "text": text} for n, text in enumerate(narrations, 1)],
    }


async def record_demo(demo_id: str, proposer: Proposer | None, out_dir: Path = RECORDED_DIR, with_draft: bool | None = None) -> RecordResult:
    """Record ``demo_id`` into ``out_dir/<demo_id>.sqlite3`` and write its audio manifest. Raises RecordingError."""
    if demo_id not in STARTS:
        raise RecordingError(f"{demo_id!r} is not a recordable demo. Try: {', '.join(STARTS)}")
    profile = registry.get(demo.profile_id_of(demo_id))
    narrations = service.load_demo_narrations(demo_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / f"{demo_id}.sqlite3"
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    draft_it = (demo_id in DRAFT_DEMOS and proposer is not None) if with_draft is None else with_draft
    asked = accepted = refused = 0
    start = STARTS[demo_id]
    with clock.fixed(start, timedelta(milliseconds=250), demo_id), tempfile.TemporaryDirectory() as profiles_dir, _profiles_in(profiles_dir):
        store = await RunStore.open_runs(db_path)
        try:
            for number, text in enumerate(narrations, 1):
                earlier = await store.list_runs(DEFAULT_USER_ID, profile.id)
                entry = service.build_entry(text, number, profile, service.state_before(earlier, number, profile), None, proposer)
                if entry.llm is not None:
                    asked += 1 if entry.llm.get("input_tokens") is not None else 0
                    accepted += len(entry.llm["accepted"])
                    refused += len(entry.llm["rejected"])
                captured = (start + timedelta(minutes=7 * number)).isoformat()
                await store.add_run(DEFAULT_USER_ID, entry.run_number, f"{demo_id}-{number:02d}", captured, entry.text, entry.csp,
                                    profile.id, profile.content_hash(), llm=entry.llm)
            if draft_it:
                assert proposer is not None
                made = drafting.draft_profile(registry.get(profile.id), GRAIN_PROFILE_ID, GRAIN_DESCRIPTION, proposer.ask)
                seq = await store.add_draft(DEFAULT_USER_ID, profile.id, made.payload())
                stored = await store.get_draft(seq)
                assert stored is not None
                await approve_draft(store, DEFAULT_USER_ID, stored)
        finally:
            await store.close()
    report = eventlog.verify_database(db_path)
    if not report.ok:
        raise RecordingError("the recording's event log does not verify: " + "; ".join(p.message for p in report.problems))
    _make_portable(db_path)
    manifest = out_dir / f"{demo_id}.audio.json"
    manifest.write_text(json.dumps(audio_manifest(demo_id, [t.strip() for t in narrations]), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return RecordResult(demo_id, db_path, manifest, len(narrations), asked, accepted, refused, report.events, report.head_hash, draft_it)


def _make_portable(db_path: Path) -> None:
    """Fold the write-ahead log into the file, so the recording is one self-contained file."""
    db = sqlite3.connect(db_path)
    try:
        db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        db.execute("PRAGMA journal_mode=DELETE")
    finally:
        db.close()
    for suffix in ("-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)


# ---- a whole session through the HTTP API ---------------------------------------------------------------
#
# The joinery demos above are built entry by entry. A session is recorded the way the phone uses the app:
# every sentence is posted to the server, so questions, answers, repairs and projects are all in the event
# log, and each reply (what the phone shows and says) is saved beside the database.

DEMOS_DIR = Path(__file__).resolve().parent / "demos"


@dataclass(frozen=True)
class SessionResult:
    session_id: str
    db_path: Path
    replies_path: Path
    steps: int
    runs: int
    answers: int
    events: int
    head_hash: str


def session_script(session_id: str) -> dict[str, object]:
    path = DEMOS_DIR / f"{session_id}.session.json"
    if not path.is_file():
        raise RecordingError(f"There is no session script {path.name}.")
    loaded = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(loaded, dict) or not isinstance(loaded.get("steps"), list):
        raise RecordingError(f"{path.name} must be an object with a list of steps.")
    return loaded


def record_session(session_id: str, proposer: Proposer | None, out_dir: Path = RECORDED_DIR) -> SessionResult:
    """Post each sentence of a session script to the real server and keep the database and every reply."""
    from fastapi.testclient import TestClient

    from .server import create_app

    script = session_script(session_id)
    raw_steps = script["steps"]
    assert isinstance(raw_steps, list)
    steps = [s for s in raw_steps if isinstance(s, dict)]
    start = datetime.fromisoformat(str(script["start"]))
    step = timedelta(minutes=int(str(script.get("step_minutes", 3))))
    out_dir.mkdir(parents=True, exist_ok=True)
    db_path = out_dir / f"{session_id}.sqlite3"
    for suffix in ("", "-wal", "-shm"):
        Path(f"{db_path}{suffix}").unlink(missing_ok=True)
    replies: list[dict[str, object]] = []
    with clock.fixed(start, timedelta(milliseconds=250), session_id), tempfile.TemporaryDirectory() as profiles_dir, _profiles_in(profiles_dir):
        app = create_app(db_path, proposer=proposer)
        with TestClient(app) as client:
            made = client.post("/projects", json={"name": str(script["project_name"]), "profile": str(script["profile"])})
            if made.status_code != 201:
                raise RecordingError(f"the project could not be made: {made.text}")
            project = made.json()["id"]
            for number, item in enumerate(steps, 1):
                body = {
                    "text": str(item["say"]), "request_id": f"{session_id}-{number:02d}", "profile": str(script["profile"]),
                    "project": project, "captured_at": (start + number * step).isoformat(),
                }
                response = client.post("/narrations", json=body)
                if response.status_code not in (200, 201):
                    raise RecordingError(f"step {number} was refused: {response.text[:200]}")
                replies.append({"step": number, "said": item["say"], "note": item.get("note", ""), "status": response.status_code,
                                "reply": response.json()})
    report = eventlog.verify_database(db_path)
    if not report.ok:
        raise RecordingError("the recording's event log does not verify: " + "; ".join(p.message for p in report.problems))
    _make_portable(db_path)
    replies_path = out_dir / f"{session_id}.replies.json"
    document = {"session_id": session_id, "title": script.get("title", session_id), "label": script.get("label", LABEL),
                "profile": script["profile"], "project": project, "project_name": script["project_name"], "steps": replies}
    replies_path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    bodies = [r["reply"] for r in replies if isinstance(r["reply"], dict)]
    runs = sum(1 for b in bodies if b.get("kind") == "run")
    answers = sum(len(b.get("answers") or []) for b in bodies)
    return SessionResult(session_id, db_path, replies_path, len(steps), runs, answers, report.events, report.head_hash)
