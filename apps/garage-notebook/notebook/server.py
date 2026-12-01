"""HTTP API for the Garage Lab Notebook. All notebook logic lives in service.py."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from . import answer, auth, dryrun, eventlog, intent, parse, repair, service
from .advisor import Advisor, NullAdvisor
from .llm.fallback import Proposer
from .web import routes as web_routes
from .profiles import DEFAULT_PROFILE_ID, MAX_PROFILE_BYTES, Profile, ProfileError, UnknownProfile, parse_profile, registry
from .service import DEFAULT_USER_ID, NarrationError
from .storage import MAX_PROJECT_NAME, RunExistsError, RunStore, StoredProject

DB_PATH_ENV = "NOTEBOOK_DB_PATH"
DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "notebook.sqlite3"

RequestId = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[A-Za-z0-9_-]+$")]
ProfileId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
ProfileQuery = Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]{0,39}$")]
ProjectId = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,59}$")]
ProjectQuery = Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_-]{0,59}$")]


class NarrationRequest(BaseModel):
    """Self-contained narration request. A client-sent user_id is accepted and ignored."""

    model_config = ConfigDict(extra="ignore")

    text: str
    request_id: RequestId
    captured_at: datetime
    user_id: str | None = None
    profile: ProfileId | None = None  # the domain; the default profile when absent
    project: ProjectId | None = None  # the project; the profile's default project when absent


class ClarifyRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(max_length=service.MAX_NARRATION_CHARS)
    request_id: RequestId
    captured_at: datetime
    user_id: str | None = None
    profile: ProfileId | None = None
    project: ProjectId | None = None


class NewProject(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=MAX_PROJECT_NAME)
    profile: ProfileId = DEFAULT_PROFILE_ID


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_PROJECT_NAME)
    archived: bool | None = None


def _profile(profile_id: str | None) -> Profile:
    """The named profile, or the default one. An unknown id is a 404."""
    try:
        return registry.get(profile_id or DEFAULT_PROFILE_ID)
    except UnknownProfile as exc:
        raise _error(
            404, "unknown_profile", f"There is no profile {profile_id!r}.", "I do not know that kind of project."
        ) from exc


def _error(status: int, code: str, message: str, spoken: str) -> HTTPException:
    return HTTPException(
        status_code=status, detail={"code": code, "message": message, "spoken": spoken}
    )


def _store(request: Request) -> RunStore:
    store: RunStore = request.app.state.store
    return store


async def _resolve(store: RunStore, project_id: str | None, profile_id: str | None) -> tuple[StoredProject, Profile]:
    """The project a request is about, and its profile.

    With a project id, that project (404 if there is none) and the profile it was made with. Without
    one, the profile's default project, made on first use, so a client that knows nothing about
    projects keeps working.
    """
    if project_id is not None:
        project = await store.get_project(DEFAULT_USER_ID, project_id)
        if project is None:
            raise _error(404, "unknown_project", f"There is no project {project_id!r}.", "I cannot find that project.")
        return project, _profile(project.profile_id)
    profile = _profile(profile_id)
    return await store.ensure_default_project(DEFAULT_USER_ID, profile.id, profile.name), profile


async def _earlier_words(
    store: RunStore, profile_id: str, project_id: str, correction: repair.Correction
) -> tuple[str, str, int | None] | None:
    """The newest earlier sentence of the project that holds the wrong word, replayed with the right one.

    Earlier corrections are not candidates. The original sentence is left as it was said. Returns the
    sentence, the repaired sentence and the run it was stored as (None when it was only answered), or None
    when the repaired sentence asks nothing.
    """
    found: list[tuple[str, str, int | None]] = []  # (when, text, run)
    for run in await store.list_runs(DEFAULT_USER_ID, profile_id, project_id):
        found.append((run.captured_at, run.narration_text, run.run_number))
    for event in await store.list_answer_events():
        if event.get("project") == project_id and event.get("run") is None:  # a run is listed above
            found.append((str(event["at"]), str(event.get("narration", "")), None))
    for _, text, run_number in sorted(found, reverse=True):
        if repair.parse_correction(text) is not None:
            continue
        fixed = repair.replace_word(text, correction.wrong, correction.meant)
        if fixed is not None and intent.find_questions(fixed):
            return text, fixed, run_number
    return None


def _answer_body(project: StoredProject, profile: Profile, request_id: str, records: list[dict[str, Any]]) -> dict[str, Any]:
    """The reply to a narration that only asked questions: no run was stored."""
    spoken = " ".join(str(r["spoken"]) for r in records)
    return {
        "user_id": DEFAULT_USER_ID, "profile": profile.id, "project": project.project_id, "kind": "answer",
        "request_id": request_id, "answers": records, "bluf_headline": spoken, "earcon": None,
        "has_conflict": False, "voice_options": "", "grammar_triggers": [], "clarifying_question": None,
        "audits": [], "spans": [], "run_number": None,
    }


def _project_json(project: StoredProject, runs: int = 0, conflicts: int = 0, sessions: int = 0, last: str | None = None) -> dict[str, Any]:
    profile_name = next((i.name for i in registry.list() if i.id == project.profile_id), project.profile_id)
    return {
        "id": project.project_id,
        "name": project.name,
        "profile": project.profile_id,
        "profile_name": profile_name,
        "created_at": project.created_at,
        "archived": project.archived,
        "runs": runs,
        "conflicts": conflicts,
        "sessions": sessions,
        "last_activity": last,
    }


def create_app(db_path: Path | None = None, advisor: Advisor | None = None, proposer: Proposer | None = None) -> FastAPI:
    path = db_path or Path(os.environ.get(DB_PATH_ENV, str(DEFAULT_DB_PATH)))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.store = await RunStore.open_runs(path)
        try:
            yield
        finally:
            await app.state.store.close()

    app = FastAPI(title="Garage Lab Notebook", lifespan=lifespan)
    app.state.db_path = path
    app.state.advisor = advisor or NullAdvisor()
    # The model is used only when NOTEBOOK_LLM=on (or a proposer is passed in). Otherwise the rules alone read each run.
    app.state.proposer = proposer if proposer is not None else Proposer.from_env()
    web_routes.install(app)

    async def store_narration(
        store: RunStore, body: NarrationRequest, profile: Profile, project: StoredProject | None = None
    ) -> tuple[dict[str, Any], bool]:
        if project is None:
            project = await store.ensure_default_project(DEFAULT_USER_ID, profile.id, profile.name)
        existing = await store.get_run_by_request(DEFAULT_USER_ID, body.request_id)
        if existing is not None:
            return (
                service.entry_response(
                    DEFAULT_USER_ID, existing.run_number, body.request_id, existing.csp,
                    duplicate=True, profile_id=existing.profile_id, project_id=existing.scope,
                ),
                False,
            )
        next_run = await store.next_run_number(DEFAULT_USER_ID, profile.id, project.project_id)
        earlier = await store.list_runs(DEFAULT_USER_ID, profile.id, project.project_id)
        captured = body.captured_at.astimezone(UTC).isoformat()
        try:
            state = service.state_before(earlier, next_run, profile)
            if app.state.proposer is None:
                entry = service.build_entry(body.text, next_run, profile, state, app.state.advisor)
            else:  # a model call can take seconds, so it must not block the server's event loop
                entry = await asyncio.to_thread(
                    service.build_entry, body.text, next_run, profile, state, app.state.advisor, app.state.proposer
                )
        except NarrationError as exc:
            await store.add_rejection(
                DEFAULT_USER_ID, profile.id, body.request_id, captured, body.text, exc.code, exc.message
            )
            raise _error(422, exc.code, exc.message, exc.spoken) from exc
        try:
            await store.add_run(
                DEFAULT_USER_ID,
                entry.run_number,
                body.request_id,
                captured,
                entry.text,
                entry.csp,
                profile.id,
                profile.content_hash(),
                llm=entry.llm,
                project_id=project.project_id,
            )
        except RunExistsError as exc:
            raise _error(
                409,
                "run_exists",
                f"Run {entry.run_number} already exists.",
                f"Run {entry.run_number} is already recorded.",
            ) from exc
        return (
            service.entry_response(
                DEFAULT_USER_ID, entry.run_number, body.request_id, entry.csp, profile_id=profile.id,
                project_id=project.project_id,
            ),
            True,
        )

    def require_admin(request: Request) -> None:
        """Profile changes need the admin token as a Bearer header. 503 when none is configured."""
        try:
            allowed = auth.check_token(auth.bearer_token(request.headers.get("authorization")))
        except auth.AdminDisabled as exc:
            raise _error(503, "admin_disabled", str(exc), "Admin features are turned off.") from exc
        if not allowed:
            raise _error(401, "bad_token", "The admin token is missing or wrong.", "Not allowed.")

    async def json_body(request: Request) -> dict[str, Any]:
        raw = await request.body()
        if len(raw) > MAX_PROFILE_BYTES:
            raise _error(413, "too_large", f"The body is larger than {MAX_PROFILE_BYTES} bytes.", "That is too large.")
        try:
            body = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise _error(422, "bad_json", f"Not valid JSON: {exc}", "I could not read that.") from exc
        if not isinstance(body, dict):
            raise _error(422, "bad_json", "The body must be a JSON object.", "I could not read that.")
        return body

    @app.post("/narrations")
    async def post_narration(body: NarrationRequest, request: Request) -> JSONResponse:
        store = _store(request)
        project, profile = await _resolve(store, body.project, body.profile)
        proposer: Proposer | None = request.app.state.proposer
        questions = intent.find_questions(body.text)

        async def ask(narration: str, asked: list[intent.Question] | None = None) -> list[answer.Answer]:
            """The answers to this narration's questions. A model call takes seconds, so it runs off the event loop."""
            wanted = questions if asked is None else asked
            if proposer is None:
                return [answer.unavailable(q.text, "model_off") for q in wanted[: answer.MAX_QUESTIONS]]
            runs = await store.list_runs(DEFAULT_USER_ID, profile.id, project.project_id)
            return await asyncio.to_thread(
                answer.answer_questions, proposer, profile, project.name, runs, narration, wanted
            )

        correction = repair.parse_correction(body.text)
        if correction is not None:
            logged = await store.get_answers(body.request_id)
            if logged is not None:
                return JSONResponse(_answer_body(project, profile, body.request_id, logged["answers"]), status_code=200)
            replay = await _earlier_words(store, profile.id, project.project_id, correction)
            if replay is not None:
                said, fixed, from_run = replay
                answers = await ask(fixed, intent.find_questions(fixed))
                if any(a.kind != "unavailable" for a in answers):
                    info = {"wrong": correction.wrong, "meant": correction.meant, "run": from_run, "text": fixed}
                    for a in answers:
                        a.repaired_from = info
                    records = [a.record() for a in answers]
                    await store.add_answers(
                        DEFAULT_USER_ID, profile.id, project.project_id, body.request_id, body.text, records, None
                    )
                    return JSONResponse(_answer_body(project, profile, body.request_id, records), status_code=200)

        if questions and intent.only_questions(body.text):
            logged = await store.get_answers(body.request_id)
            if logged is not None:  # a repeated request gets the answers it already had
                return JSONResponse(_answer_body(project, profile, body.request_id, logged["answers"]), status_code=200)
            answers = await ask(body.text)
            if any(a.kind != "unavailable" for a in answers):
                records = [a.record() for a in answers]
                await store.add_answers(
                    DEFAULT_USER_ID, profile.id, project.project_id, body.request_id, body.text, records, None
                )
                return JSONResponse(_answer_body(project, profile, body.request_id, records), status_code=200)
            # The model could not be used, so the words are kept as a note, as before.
            payload, created = await store_narration(store, body, profile, project)
            payload["answers"] = [a.record() for a in answers]
            return JSONResponse(payload, status_code=201 if created else 200)

        payload, created = await store_narration(store, body, profile, project)
        if created and questions:
            answers = await ask(body.text)
            payload["answers"] = [a.record() for a in answers]
            if any(a.kind != "unavailable" for a in answers):
                await store.add_answers(
                    DEFAULT_USER_ID, profile.id, project.project_id, body.request_id, body.text,
                    payload["answers"], int(payload["run_number"]),
                )
        return JSONResponse(payload, status_code=201 if created else 200)

    @app.get("/projects")
    async def get_projects(request: Request, archived: bool = False) -> dict[str, Any]:
        """The user's projects with their run counts, conflicts, sessions and last activity."""
        store = _store(request)
        out = []
        for project in await store.list_projects(DEFAULT_USER_ID, include_archived=archived):
            runs = await store.list_runs(DEFAULT_USER_ID, project.profile_id, project.project_id)
            out.append(_project_json(
                project, len(runs),
                sum(1 for r in runs if r.csp.epistemic_summary.has_unresolved_conflict),
                len(set(service.sessions(runs).values())),
                max((r.captured_at for r in runs), default=None),
            ))
        return {"projects": out}

    @app.post("/projects")
    async def post_project(body: NewProject, request: Request) -> JSONResponse:
        """Start a project: a name and a kind of project (a profile)."""
        store = _store(request)
        profile = _profile(body.profile)
        if not body.name.strip():
            raise _error(422, "empty_name", "The project needs a name.", "Give the project a name.")
        project = await store.create_project(
            DEFAULT_USER_ID, body.name, profile.id, {i.id for i in registry.list()}
        )
        return JSONResponse(_project_json(project), status_code=201)

    @app.patch("/projects/{project_id}")
    async def patch_project(project_id: ProjectId, body: ProjectUpdate, request: Request) -> dict[str, Any]:
        updated = await _store(request).update_project(DEFAULT_USER_ID, project_id, body.name, body.archived)
        if updated is None:
            raise _error(404, "unknown_project", f"There is no project {project_id!r}.", "I cannot find that project.")
        return _project_json(updated)

    @app.get("/profiles")
    async def get_profiles() -> dict[str, Any]:
        """The domains the notebook understands, built-in and the user's own."""
        return {
            "default": DEFAULT_PROFILE_ID,
            "profiles": [
                {
                    "id": info.id,
                    "name": info.name,
                    "version": info.version,
                    "description": info.description,
                    "built_in": info.built_in,
                }
                for info in registry.list()
            ],
        }

    @app.post("/narrations/{run}/clarify")
    async def post_clarify(run: int, body: ClarifyRequest, request: Request) -> dict[str, Any]:
        store = _store(request)
        project, profile = await _resolve(store, body.project, body.profile)
        scope = project.project_id
        repeat = await store.get_clarification_by_request(DEFAULT_USER_ID, body.request_id)
        stored = await store.get_run(DEFAULT_USER_ID, run, profile.id, scope)
        if stored is None:
            raise _error(404, "run_not_found", f"Run {run} does not exist.", f"I cannot find run {run}.")
        if repeat is not None:
            reference = await store.get_run(DEFAULT_USER_ID, repeat.reference_run, profile.id, scope)
        else:
            if not service.needs_clarification(stored.csp):
                raise _error(
                    409,
                    "nothing_to_clarify",
                    f"Run {run} has no ambiguous comparison.",
                    f"Run {run} does not need a clarification.",
                )
            reference_number = service.reference_run_from_answer(body.text)
            if reference_number is None or reference_number == run:
                raise _error(
                    422,
                    "reference_run_missing",
                    "The answer must name another run, for example 'run 6'.",
                    "Which run? Say a run number.",
                )
            reference = await store.get_run(DEFAULT_USER_ID, reference_number, profile.id, scope)
            if reference is None:
                raise _error(
                    404,
                    "reference_run_not_found",
                    f"Run {reference_number} does not exist.",
                    f"I cannot find run {reference_number}.",
                )
            try:
                await store.add_clarification(
                    DEFAULT_USER_ID,
                    run,
                    body.request_id,
                    reference_number,
                    body.text.strip(),
                    body.captured_at.astimezone(UTC).isoformat(),
                    profile.id,
                    scope,
                )
            except RunExistsError as exc:
                raise _error(
                    409,
                    "already_clarified",
                    f"Run {run} is already clarified.",
                    f"Run {run} is already clarified.",
                ) from exc
        if reference is None:
            raise _error(404, "reference_run_not_found", "Reference run is missing.", "I cannot find that run.")
        comparison = service.diff_runs(DEFAULT_USER_ID, reference, stored, profile)
        return {
            "user_id": DEFAULT_USER_ID,
            "profile": profile.id,
            "run_number": run,
            "better_than_run": reference.run_number,
            "comparison": comparison["rows"],
            "duplicate": repeat is not None,
        }

    @app.get("/profiles/{profile_id}")
    async def get_profile(profile_id: ProfileId) -> dict[str, Any]:
        """One profile in full: its variables and rules."""
        profile = _profile(profile_id)
        return {
            "built_in": registry.is_built_in(profile.id),
            "content_hash": profile.content_hash(),
            "profile": profile.model_dump(mode="json", by_alias=True),
        }

    @app.put("/profiles/{profile_id}")
    async def put_profile(profile_id: ProfileId, request: Request) -> JSONResponse:
        """Create or update one of your own profiles. Needs the admin token."""
        require_admin(request)
        body = await json_body(request)
        try:
            profile = parse_profile(body, source=f"profile {profile_id}")
            if profile.id != profile_id:
                raise ProfileError(f"The id in the body ({profile.id!r}) must match the URL ({profile_id!r}).")
            existed = any(i.id == profile.id for i in registry.list())
            info = registry.save(profile)
            await _store(request).add_event(
                eventlog.PROFILE_SAVED, service.DEFAULT_USER_ID, info.id, info.id,
                {"id": info.id, "version": info.version, "content_hash": info.content_hash},
            )
        except ProfileError as exc:
            status = 403 if "built-in" in str(exc) else 422
            raise _error(status, "invalid_profile", str(exc), "That profile is not valid.") from exc
        return JSONResponse(
            {"id": info.id, "name": info.name, "version": info.version, "content_hash": info.content_hash,
             "created": not existed},
            status_code=200 if existed else 201,
        )

    @app.post("/profiles/test")
    async def post_profile_test(request: Request) -> dict[str, Any]:
        """Try a profile on a sentence without saving. Needs the admin token (it runs your patterns)."""
        require_admin(request)
        body = await json_body(request)
        text = body.get("text")
        earlier = body.get("earlier", [])
        if not isinstance(text, str) or not text.strip() or len(text) > service.MAX_NARRATION_CHARS:
            raise _error(422, "bad_text", "text must be a short non-empty string.", "I need a sentence to try.")
        if not isinstance(earlier, list) or not all(isinstance(x, str) for x in earlier) or len(earlier) > dryrun.MAX_EARLIER:
            raise _error(422, "bad_earlier", f"earlier must be a list of up to {dryrun.MAX_EARLIER} strings.", "I could not read that.")
        try:
            if isinstance(body.get("profile"), dict):
                profile = parse_profile(body["profile"], source="the profile you sent")
            else:
                profile = _profile(body.get("profile_id") if isinstance(body.get("profile_id"), str) else None)
        except ProfileError as exc:
            raise _error(422, "invalid_profile", str(exc), "That profile is not valid.") from exc
        return dryrun.dry_run(profile, text, earlier)

    @app.get("/ledger/verify")
    async def get_ledger_verify(request: Request) -> dict[str, Any]:
        """Check the event log's chain and every stored run against its event. Reads only."""
        report = await asyncio.to_thread(eventlog.verify_database, request.app.state.db_path)
        return {
            "ok": report.ok,
            "events": report.events,
            "runs_checked": report.runs_checked,
            "backfilled": report.backfilled,
            "head_hash": report.head_hash,
            "problems": [{"seq": p.seq, "message": p.message} for p in report.problems],
        }

    @app.get("/runs")
    async def get_runs(request: Request, profile: ProfileQuery = None, project: ProjectQuery = None) -> dict[str, Any]:
        store = _store(request)
        found, chosen = await _resolve(store, project, profile)
        runs = await store.list_runs(DEFAULT_USER_ID, chosen.id, found.project_id)
        return {**service.runs_response(DEFAULT_USER_ID, runs, chosen), "project": found.project_id, "project_name": found.name}

    @app.get("/runs/{run}")
    async def get_run(
        run: int, request: Request, profile: ProfileQuery = None, project: ProjectQuery = None
    ) -> dict[str, Any]:
        store = _store(request)
        found, chosen = await _resolve(store, project, profile)
        stored = await store.get_run(DEFAULT_USER_ID, run, chosen.id, found.project_id)
        if stored is None:
            raise _error(404, "run_not_found", f"Run {run} does not exist.", f"I cannot find run {run}.")
        clarification = await store.get_clarification(DEFAULT_USER_ID, run, chosen.id, found.project_id)
        return service.run_detail(stored, clarification)

    @app.get("/diff")
    async def get_diff(
        request: Request, a: int, b: int, profile: ProfileQuery = None, project: ProjectQuery = None
    ) -> dict[str, Any]:
        store = _store(request)
        scoped, chosen = await _resolve(store, project, profile)
        first = await store.get_run(DEFAULT_USER_ID, a, chosen.id, scoped.project_id)
        second = await store.get_run(DEFAULT_USER_ID, b, chosen.id, scoped.project_id)
        for number, found in ((a, first), (b, second)):
            if found is None:
                raise _error(
                    404, "run_not_found", f"Run {number} does not exist.", f"I cannot find run {number}."
                )
        assert first is not None and second is not None
        return service.diff_runs(DEFAULT_USER_ID, first, second, chosen)

    @app.get("/causal")
    async def get_causal(
        request: Request,
        metric: Annotated[str | None, Query(pattern=r"^[a-z_]{1,40}$")] = None,
        profile: ProfileQuery = None,
        project: ProjectQuery = None,
    ) -> dict[str, Any]:
        store = _store(request)
        found, chosen = await _resolve(store, project, profile)
        runs = await store.list_runs(DEFAULT_USER_ID, chosen.id, found.project_id)
        return service.causal_response(DEFAULT_USER_ID, runs, metric, chosen)

    @app.post("/demo/seed")
    async def post_demo_seed(
        request: Request, profile: ProfileQuery = None, project: ProjectQuery = None
    ) -> dict[str, Any]:
        store = _store(request)
        target, chosen = await _resolve(store, project, profile)
        if project is not None and await store.list_runs(DEFAULT_USER_ID, chosen.id, target.project_id):
            raise _error(
                409, "project_not_empty", f"Project {target.project_id!r} already has runs.",
                "Demo runs only go into an empty project. Make a new project for them.",
            )
        try:
            narrations = service.load_demo_narrations(chosen.id)
        except service.NoDemo as exc:
            raise _error(
                404, "no_demo", f"Profile {chosen.id!r} has no demo runs.", "There is no demo for that kind of project."
            ) from exc
        seeded: list[int] = []
        skipped: list[int] = []
        now = datetime.now(UTC)
        for index, line in enumerate(narrations, start=1):
            scope = target.project_id
            suffix = "" if scope == DEFAULT_PROFILE_ID else f"{scope}-"  # request ids are unique, so a project's seed is its own
            body = NarrationRequest(text=line, request_id=f"seed-{suffix}{index}", captured_at=now)
            try:
                payload, created = await store_narration(store, body, chosen, target)
            except HTTPException as exc:
                if exc.status_code != 409:
                    raise
                skipped.append(parse.find_run_number(line) or index)
                continue
            (seeded if created else skipped).append(int(payload["run_number"]))
        return {"user_id": DEFAULT_USER_ID, "profile": chosen.id, "seeded": seeded, "skipped": skipped}

    return app


app = create_app()
