"""The audit web UI routes, mounted under /admin by the notebook server.

Everything here needs the admin token, given once at /admin/login. The token comes from the
NOTEBOOK_ADMIN_TOKEN environment variable and is never stored or echoed. A session is a signed,
expiring cookie (HttpOnly, SameSite=Strict). Anything that changes state is a POST that must carry a
CSRF value derived from the session.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs

from capme.csp.validator import csp_to_json
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response

from .. import auth, dryrun, eventlog, service
from ..csp_validator import validate_csp_wrapper
from ..llm.client import LLMUnavailable
from ..profiles import DEFAULT_PROFILE_ID, MAX_PROFILE_BYTES, Profile, ProfileError, UnknownProfile, parse_profile, registry
from ..profiles.scaffold import new_profile
from ..service import DEFAULT_USER_ID
from ..llm import draft as drafting
from ..llm.approval import approve_draft
from ..storage import RunStore, StoredRun
from . import pages, session
from .markup import Markup, path_part

PAGE_SIZE = 50
MAX_FORM_BYTES = 200_000
SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    # No scripts at all. Inline style only. Forms may only post back to this site.
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}



def html_response(page: Markup, status: int = 200) -> HTMLResponse:
    return HTMLResponse(str(page), status_code=status, headers=SECURITY_HEADERS)


def redirect(location: str) -> RedirectResponse:
    return RedirectResponse(location, status_code=303, headers=SECURITY_HEADERS)


async def read_form(request: Request) -> dict[str, str]:
    """A urlencoded form body, parsed with the standard library. Oversized bodies are ignored."""
    raw = await request.body()
    if len(raw) > MAX_FORM_BYTES:
        return {}
    try:
        parsed = parse_qs(raw.decode("utf-8"), keep_blank_values=True, max_num_fields=50)
    except (UnicodeDecodeError, ValueError):
        return {}
    return {k: v[0] for k, v in parsed.items() if v}


def _store(request: Request) -> RunStore:
    store: RunStore = request.app.state.store
    return store


def _limiter(request: Request) -> session.LoginLimiter:
    limiter: session.LoginLimiter = request.app.state.admin_limiter
    return limiter


def _client_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


class AdminResponse(Exception):
    """Raised by the admin dependency to answer a request itself (log in, admin is off, bad CSRF)."""

    def __init__(self, response: Response) -> None:
        self.response = response


async def admin_context(request: Request) -> str:
    """Require admin to be on and the visitor to be logged in. Returns the page's CSRF value.

    A POST must also carry the CSRF value in its form body. The parsed form is kept on
    ``request.state.form``.
    """
    problem = auth.token_problem()
    if problem is not None:
        raise AdminResponse(html_response(pages.login_page(disabled_reason=problem), 503))
    token = auth.configured_token()
    assert token is not None
    cookie = request.cookies.get(session.COOKIE)
    if cookie is None or not session.valid_session(token, cookie):
        raise AdminResponse(redirect("/admin/login"))
    if request.method == "POST":
        form = await read_form(request)
        if not session.valid_csrf(token, cookie, form.get("csrf")):
            raise AdminResponse(html_response(pages.message_page(
                "Not allowed", "The form was missing its security value. Go back, reload the page and try again.", "bad"), 403))
        request.state.form = form
    return session.csrf_for(token, cookie)


def install(app: FastAPI) -> None:
    """Add the /admin pages to the notebook server."""
    app.state.admin_limiter = session.LoginLimiter()

    @app.exception_handler(AdminResponse)
    async def answer(request: Request, exc: AdminResponse) -> Response:
        return exc.response

    app.include_router(build_router())

    @app.get("/", include_in_schema=False)
    async def home() -> RedirectResponse:
        """The server's address on its own opens the audit dashboard."""
        return redirect("/admin")


def build_router() -> APIRouter:
    router = APIRouter(prefix="/admin")

    @router.get("/login")
    async def login_form(request: Request) -> Response:
        problem = auth.token_problem()
        if problem is not None:
            return html_response(pages.login_page(disabled_reason=problem), 503)
        return html_response(pages.login_page())

    @router.post("/login")
    async def login(request: Request) -> Response:
        problem = auth.token_problem()
        if problem is not None:
            return html_response(pages.login_page(disabled_reason=problem), 503)
        key = _client_key(request)
        if _limiter(request).locked(key):
            return html_response(pages.login_page(error="Too many wrong tokens. Wait two minutes and try again."), 429)
        form = await read_form(request)
        if not auth.check_token(form.get("token")):
            _limiter(request).failed(key)
            return html_response(pages.login_page(error="That is not the admin token."), 401)
        _limiter(request).succeeded(key)
        token = auth.configured_token()
        assert token is not None
        response = redirect("/admin")
        response.set_cookie(
            session.COOKIE, session.make_session(token), max_age=session.SESSION_SECONDS,
            httponly=True, samesite="strict", path="/admin",
        )
        return response

    @router.post("/logout")
    async def logout(request: Request, csrf: str = Depends(admin_context)) -> Response:
        response = redirect("/admin/login")
        response.delete_cookie(session.COOKIE, path="/admin")
        return response

    @router.get("")
    async def dashboard(request: Request, csrf: str = Depends(admin_context)) -> Response:
        from importlib.metadata import version

        from ..csp_builder import CSP_VERSION

        store = _store(request)
        runs = await store.list_runs(DEFAULT_USER_ID, None)
        report = await asyncio.to_thread(eventlog.verify_database, request.app.state.db_path)
        by_profile: dict[str, int] = {}
        conflicts: dict[str, int] = {}
        for run in runs:
            by_profile[run.scope] = by_profile.get(run.scope, 0) + 1
            if run.csp.epistemic_summary.has_unresolved_conflict:
                conflicts[run.scope] = conflicts.get(run.scope, 0) + 1
        data = pages.DashboardData(
            runs_by_profile=by_profile,
            conflicts_by_profile=conflicts,
            rejections=len(await store.list_rejections(DEFAULT_USER_ID, 10_000)),
            events=report.events,
            verify_ok=report.ok,
            verify_problems=[p.message for p in report.problems],
            head_hash=report.head_hash,
            backfilled=report.backfilled,
            profiles=[(i.id, i.name, i.version, i.built_in) for i in registry.list()],
            profile_problems=registry.problems(),
            advisor=type(request.app.state.advisor).__name__,
            engine_version=version("capme"),
            csp_version=CSP_VERSION,
            db_path=str(request.app.state.db_path),
        )
        return html_response(pages.dashboard(data, csrf))

    @router.get("/runs")
    async def runs_list(request: Request, csrf: str = Depends(admin_context)) -> Response:
        params = request.query_params
        profile = params.get("profile") or None
        conflict = params.get("conflict", "")
        earcon = params.get("earcon", "")
        query = params.get("q", "")[:100]
        try:
            offset = max(int(params.get("offset", "0")), 0)
        except ValueError:
            offset = 0
        runs = await _store(request).list_runs(DEFAULT_USER_ID, None)
        matches: list[StoredRun] = []
        for run in runs:
            summary = run.csp.epistemic_summary
            if profile and run.scope != profile:
                continue
            if conflict == "yes" and not summary.has_unresolved_conflict:
                continue
            if conflict == "no" and summary.has_unresolved_conflict:
                continue
            if earcon and (summary.earcon_cue is None or summary.earcon_cue.name != earcon):
                continue
            if query and query.lower() not in run.narration_text.lower():
                continue
            matches.append(run)
        matches.sort(key=lambda r: (r.captured_at, r.scope, r.run_number), reverse=True)
        page = matches[offset : offset + PAGE_SIZE]
        profiles = sorted({r.scope for r in runs})
        return html_response(pages.runs_list(page, profiles, profile, conflict, earcon, query, offset, PAGE_SIZE, len(matches), csrf))

    async def load_run(request: Request, project_id: str, run_number: int) -> StoredRun | None:
        """The address names a project (for a default project that is the profile id, as before)."""
        return await _store(request).get_run(DEFAULT_USER_ID, run_number, project_id, project_id)

    async def run_page(request: Request, run: StoredRun, csrf: str, banner: tuple[str, str] | None = None) -> Response:
        store = _store(request)
        event = await store.get_run_event(run.scope, run.run_number)
        matches: bool | None = None
        if event is not None:
            payload = json.loads(str(event["payload"]))
            matches = (
                payload.get("csp_sha256") == eventlog.sha256_text(csp_to_json(run.csp).decode("utf-8"))
                and payload.get("narration_sha256") == eventlog.sha256_text(run.narration_text)
            )
        clarification = await store.get_clarification(DEFAULT_USER_ID, run.run_number, run.profile_id, run.scope)
        return html_response(pages.run_detail(run, event, matches, clarification, banner, csrf))

    @router.get("/runs/{profile_id}/{run_number}")
    async def run_view(
        request: Request, profile_id: str, run_number: int, csrf: str = Depends(admin_context)
    ) -> Response:
        run = await load_run(request, profile_id, run_number)
        if run is None:
            return html_response(pages.message_page("No such run", f"There is no run {run_number} in profile {profile_id}.", "warn"), 404)
        return await run_page(request, run, csrf)

    @router.post("/runs/{profile_id}/{run_number}/validate")
    async def run_validate(
        request: Request, profile_id: str, run_number: int, csrf: str = Depends(admin_context)
    ) -> Response:
        run = await load_run(request, profile_id, run_number)
        if run is None:
            return html_response(pages.message_page("No such run", f"There is no run {run_number} in profile {profile_id}.", "warn"), 404)
        earlier = {r.run_number: r.narration_text for r in await _store(request).list_runs(DEFAULT_USER_ID, None, run.scope)
                   if r.run_number < run_number}
        try:
            validate_csp_wrapper(run.csp, run.narration_text, run_number, earlier)
            banner = ("ok", "The engine's validator accepts this CSP against the narrations it cites.")
        except ValueError as exc:
            banner = ("bad", f"The engine's validator rejects this CSP: {exc}")
        return await run_page(request, run, csrf, banner)

    @router.get("/projects")
    async def projects(request: Request, csrf: str = Depends(admin_context)) -> Response:
        store = _store(request)
        rows = []
        for project in await store.list_projects(DEFAULT_USER_ID, include_archived=True):
            runs = await store.list_runs(DEFAULT_USER_ID, None, project.project_id)
            numbered = service.sessions(runs)
            rows.append({
                "id": project.project_id, "name": project.name, "profile": project.profile_id,
                "archived": project.archived, "created": project.created_at, "runs": len(runs),
                "conflicts": sum(1 for r in runs if r.csp.epistemic_summary.has_unresolved_conflict),
                "sessions": len(set(numbered.values())),
                "last": max((r.captured_at for r in runs), default=""),
            })
        return html_response(pages.projects_page(rows, csrf))

    @router.get("/questions")
    async def questions(request: Request, csrf: str = Depends(admin_context)) -> Response:
        return html_response(pages.questions_page(await _store(request).list_answer_events(), csrf))

    @router.get("/rejections")
    async def rejections(request: Request, csrf: str = Depends(admin_context)) -> Response:
        return html_response(pages.rejections_page(await _store(request).list_rejections(DEFAULT_USER_ID, 500), csrf))

    # ---- compare and cause ----------------------------------------------------------------

    async def project_choice(request: Request, requested: str | None) -> tuple[list[str], str, Profile]:
        """The projects to pick from, the chosen one (the most recently active by default) and its profile."""
        store = _store(request)
        projects = await store.list_projects(DEFAULT_USER_ID, include_archived=True)
        known = [p.project_id for p in projects]
        if requested in known:
            chosen = str(requested)
        else:
            counts = await store.count_runs_by_project(DEFAULT_USER_ID)
            chosen = max(known, key=lambda k: (counts.get(k, 0) > 0, k == DEFAULT_PROFILE_ID), default=DEFAULT_PROFILE_ID)
        project = next((p for p in projects if p.project_id == chosen), None)
        return known or [DEFAULT_PROFILE_ID], chosen, registry.get(project.profile_id if project else DEFAULT_PROFILE_ID)

    @router.get("/compare")
    async def compare(request: Request, csrf: str = Depends(admin_context)) -> Response:
        params = request.query_params
        profiles, profile_id, profile = await project_choice(request, params.get("profile"))
        runs = await _store(request).list_runs(DEFAULT_USER_ID, None, profile_id)
        a = _int(params.get("a"))
        b = _int(params.get("b"))
        result: dict[str, Any] | None = None
        error: str | None = None
        if a is not None and b is not None:
            first = next((r for r in runs if r.run_number == a), None)
            second = next((r for r in runs if r.run_number == b), None)
            if first is None or second is None:
                error = f"Run {a if first is None else b} does not exist in project {profile_id}."
            else:
                result = service.diff_runs(DEFAULT_USER_ID, first, second, profile)
        return html_response(pages.compare_page(profiles, profile_id, runs, a, b, result, error, csrf))

    @router.get("/causal")
    async def causal(request: Request, csrf: str = Depends(admin_context)) -> Response:
        params = request.query_params
        profiles, profile_id, profile = await project_choice(request, params.get("profile"))
        metric = params.get("metric", "").strip()[:40]
        if metric and not all(ch.islower() or ch.isdigit() or ch == "_" for ch in metric):
            metric = ""
        runs = await _store(request).list_runs(DEFAULT_USER_ID, None, profile_id)
        result = service.causal_response(DEFAULT_USER_ID, runs, metric or None, profile)
        return html_response(pages.causal_page(profiles, profile_id, metric, result, csrf))

    # ---- event log ------------------------------------------------------------------------

    @router.get("/events")
    async def events(request: Request, csrf: str = Depends(admin_context)) -> Response:
        offset = max(_int(request.query_params.get("offset")) or 0, 0)
        limit = 100
        report = await asyncio.to_thread(eventlog.verify_database, request.app.state.db_path)
        rows = await _store(request).list_events(limit, offset)
        return html_response(pages.events_page(rows, report, offset, limit, csrf))

    # ---- profiles ---------------------------------------------------------------------------

    def profile_text(profile: Profile) -> str:
        return json.dumps(profile.model_dump(mode="json", by_alias=True), indent=2, ensure_ascii=False)

    def editor_page(
        profile_id: str, text: str, version: int | None, sentence: str, earlier: str,
        banner: tuple[str, str] | None, result: dict[str, Any] | None, is_new: bool, csrf: str, status: int = 200,
    ) -> Response:
        return html_response(pages.profile_editor(
            profile_id, registry.is_built_in(profile_id), text, version, sentence, earlier, banner, result, is_new, csrf), status)

    @router.get("/profiles")
    async def profiles_list(request: Request, csrf: str = Depends(admin_context)) -> Response:
        return html_response(pages.profiles_page(registry.list(), registry.problems(), csrf))

    @router.get("/profiles/new")
    async def profile_new(request: Request, csrf: str = Depends(admin_context)) -> Response:
        profile_id = request.query_params.get("id", "")
        try:
            data = new_profile(profile_id)
        except ValueError as exc:
            return html_response(pages.message_page("Not a valid id", str(exc), "warn"), 422)
        if any(i.id == profile_id for i in registry.list()):
            return redirect(f"/admin/profiles/{path_part(profile_id)}")
        return editor_page(profile_id, json.dumps(data, indent=2, ensure_ascii=False), None, "", "", None, None, True, csrf)

    @router.get("/profiles/{profile_id}")
    async def profile_view(request: Request, profile_id: str, csrf: str = Depends(admin_context)) -> Response:
        try:
            profile = registry.get(profile_id)
        except UnknownProfile:
            return html_response(pages.message_page("No such profile", f"There is no profile {profile_id!r}.", "warn"), 404)
        return editor_page(profile_id, profile_text(profile), profile.version, "", "", None, None, False, csrf)

    def read_profile(form: dict[str, str], profile_id: str) -> Profile:
        raw = form.get("profile", "")
        if len(raw.encode("utf-8")) > MAX_PROFILE_BYTES:
            raise ProfileError(f"The profile is larger than {MAX_PROFILE_BYTES} bytes.")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ProfileError(f"This is not valid JSON: {exc}") from exc
        profile = parse_profile(data, source="the profile")
        if profile.id != profile_id:
            raise ProfileError(f"The id inside the profile ({profile.id!r}) must be {profile_id!r}, the one in the address.")
        return profile

    @router.post("/profiles/{profile_id}/test")
    async def profile_test(request: Request, profile_id: str, csrf: str = Depends(admin_context)) -> Response:
        form: dict[str, str] = request.state.form
        sentence = form.get("sentence", "")[:service.MAX_NARRATION_CHARS]
        earlier = form.get("earlier", "")[:20_000]
        text = form.get("profile", "")
        is_new = not any(i.id == profile_id for i in registry.list())
        try:
            profile = read_profile(form, profile_id)
        except ProfileError as exc:
            return editor_page(profile_id, text, None, sentence, earlier, ("bad", str(exc)), None, is_new, csrf, 422)
        if not sentence.strip():
            return editor_page(profile_id, text, profile.version, sentence, earlier, ("warn", "The profile is valid. Type a sentence to try it on."), None, is_new, csrf)
        lines = [ln for ln in earlier.splitlines() if ln.strip()][: dryrun.MAX_EARLIER]
        result = dryrun.dry_run(profile, sentence, lines)
        return editor_page(profile_id, text, profile.version, sentence, earlier, ("ok", "The profile is valid. Nothing was saved."), result, is_new, csrf)

    @router.post("/profiles/{profile_id}/save")
    async def profile_save(request: Request, profile_id: str, csrf: str = Depends(admin_context)) -> Response:
        form: dict[str, str] = request.state.form
        text = form.get("profile", "")
        sentence = form.get("sentence", "")
        earlier = form.get("earlier", "")
        is_new = not any(i.id == profile_id for i in registry.list())
        try:
            profile = read_profile(form, profile_id)
            info = registry.save(profile)
        except ProfileError as exc:
            status = 403 if "built-in" in str(exc) else 422
            return editor_page(profile_id, text, None, sentence, earlier, ("bad", str(exc)), None, is_new, csrf, status)
        await _store(request).add_event(
            eventlog.PROFILE_SAVED, DEFAULT_USER_ID, info.id, info.id,
            {"id": info.id, "version": info.version, "content_hash": info.content_hash},
        )
        saved = registry.get(profile_id)
        return editor_page(profile_id, profile_text(saved), saved.version, sentence, earlier,
                           ("ok", f"Saved as version {info.version}. Runs already stored keep the version they were made with."), None, False, csrf)

    # ---- profile drafts: the model drafts vocabulary, the owner approves --------------------------------------

    def model_on(request: Request) -> bool:
        return getattr(request.app.state, "proposer", None) is not None

    def base_profile_ids() -> list[str]:
        return sorted(i.id for i in registry.list())

    @router.get("/drafts")
    async def drafts_list(request: Request, csrf: str = Depends(admin_context)) -> Response:
        return html_response(pages.drafts_page(await _store(request).list_drafts(), model_on(request), csrf))

    @router.get("/drafts/new")
    async def draft_form(request: Request, csrf: str = Depends(admin_context)) -> Response:
        return html_response(pages.draft_new_page(base_profile_ids(), model_on(request), {"base": DEFAULT_PROFILE_ID}, None, csrf))

    @router.post("/drafts/new")
    async def draft_make(request: Request, csrf: str = Depends(admin_context)) -> Response:
        form: dict[str, str] = request.state.form
        values = {"base": form.get("base", ""), "new_id": form.get("new_id", "").strip(), "description": form.get("description", "")}

        def again(message: str, status: int) -> Response:
            return html_response(pages.draft_new_page(base_profile_ids(), model_on(request), values, ("bad", message), csrf), status)

        proposer = getattr(request.app.state, "proposer", None)
        if proposer is None:
            return again("The model is off, so no draft can be made.", 503)
        try:
            base = registry.get(values["base"])
        except UnknownProfile:
            return again("Pick one of the existing profiles to start from.", 422)
        if any(i.id == values["new_id"] for i in registry.list()):
            return again(f"A profile named {values['new_id']!r} already exists. Pick another name.", 422)
        try:
            draft = await asyncio.to_thread(drafting.draft_profile, base, values["new_id"], values["description"], proposer.ask)
        except (drafting.DraftError, ProfileError) as exc:
            return again(str(exc), 422)
        except LLMUnavailable as exc:
            return again(f"The model could not be used ({exc.code}). Nothing was drafted.", 503)
        seq = await _store(request).add_draft(DEFAULT_USER_ID, base.id, draft.payload())
        return redirect(f"/admin/drafts/{seq}")

    async def draft_page(request: Request, seq: int, csrf: str, banner: tuple[str, str] | None = None, status: int = 200) -> Response:
        draft = await _store(request).get_draft(seq)
        if draft is None:
            return html_response(pages.message_page("No such draft", f"There is no draft {seq}.", "warn"), 404)
        base_ok = False
        try:
            base_ok = drafting.apply_diff(registry.get(draft.base_id), draft.new_id, draft.diff).content_hash() == draft.profile_sha256
        except (UnknownProfile, ProfileError):
            pass
        return html_response(pages.draft_detail(draft, base_ok, banner, csrf), status)

    @router.get("/drafts/{seq}")
    async def draft_view(request: Request, seq: int, csrf: str = Depends(admin_context)) -> Response:
        return await draft_page(request, seq, csrf)

    @router.post("/drafts/{seq}/approve")
    async def draft_approve(request: Request, seq: int, csrf: str = Depends(admin_context)) -> Response:
        store = _store(request)
        draft = await store.get_draft(seq)
        if draft is None:
            return await draft_page(request, seq, csrf)
        if draft.status != "pending":
            return await draft_page(request, seq, csrf, ("warn", f"This draft was already {draft.status}."), 409)
        try:
            info = await approve_draft(store, DEFAULT_USER_ID, draft)
        except (ProfileError, UnknownProfile) as exc:
            return await draft_page(request, seq, csrf, ("bad", f"Not saved: {exc}"), 422)
        return await draft_page(request, seq, csrf, ("ok", f"Approved. Saved as the profile {info.id!r}, version {info.version}."))

    @router.post("/drafts/{seq}/reject")
    async def draft_reject(request: Request, seq: int, csrf: str = Depends(admin_context)) -> Response:
        store = _store(request)
        draft = await store.get_draft(seq)
        if draft is None:
            return await draft_page(request, seq, csrf)
        if draft.status != "pending":
            return await draft_page(request, seq, csrf, ("warn", f"This draft was already {draft.status}."), 409)
        await store.decide_draft(DEFAULT_USER_ID, draft, "rejected")
        return await draft_page(request, seq, csrf, ("ok", "Rejected. Nothing was saved."))

    return router


def _int(value: str | None) -> int | None:
    try:
        return int(value) if value is not None else None
    except ValueError:
        return None
