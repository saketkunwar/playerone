"""Profile drafting: the model proposes variables, templates make the rules, the owner approves."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient

from notebook import auth, eventlog, parse
from notebook.llm import client as c
from notebook.llm import draft as d
from notebook.llm.fallback import Proposer
from notebook.profiles import ProfileError, registry
from notebook.server import create_app
from notebook.web import session

TOKEN = "test-token-0123456789abcdef"
FORM = {"content-type": "application/x-www-form-urlencoded"}
GRAIN: dict[str, Any] = {"id": "grain_type", "label": "Grain type", "kind": "choice", "allowed": ["straight", "curly", "interlocked", "wavy"],
                         "aliases": ["grain", "wood grain"]}
DESCRIPTION = "I also want to record the grain of the wood: straight, curly, interlocked or wavy."


def reply_of(*variables: dict[str, Any]) -> c.Reply:
    return c.Reply(json.dumps({"variables": list(variables)}), 444, 1041, 5.1, False, "fake-model")


def ask_with(*variables: dict[str, Any]) -> Any:
    return lambda system, user: reply_of(*variables)


BASE = registry.get("joinery")


# ---- building a draft ------------------------------------------------------------------------------------


def test_a_choice_draft_makes_rules_that_read_the_new_word() -> None:
    draft = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with(GRAIN))
    profile = d.apply_diff(BASE, "joinery_grain", draft.diff)
    assert profile.variable("grain_type") is not None and profile.id == "joinery_grain"
    assert len(profile.variables) == len(BASE.variables) + 1
    narration = parse.parse_narration("Run 1: Wood grain is curly.", profile)
    assert narration is not None
    assert [(c_.entity_key, c_.predicate, c_.new_value) for c_ in narration.changes] == [("grain_type", "grain_type", "curly")]
    again = parse.parse_narration("Run 2: Grain went from curly to wavy.", profile)
    assert again is not None and [(c_.old_value, c_.new_value) for c_ in again.changes] == [("curly", "wavy")]
    assert profile.variable("grain_type").spoken_change == "Grain type is {value}."  # type: ignore[union-attr]


def test_the_old_profile_still_reads_what_it_read() -> None:
    draft = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with(GRAIN))
    extended = d.apply_diff(BASE, "joinery_grain", draft.diff)
    for text in ("Run 1: Sanded with 80 grit, smoothness is 3.", "Run 2: Switched the finish from oil to wax.", "Run 3: Weight is 640 grams."):
        before, after = parse.parse_narration(text, BASE), parse.parse_narration(text, extended)
        assert before is not None and after is not None
        assert (before.changes, before.measurements) == (after.changes, after.measurements)


def test_a_number_and_a_measurement_draft() -> None:
    extra = [
        {"id": "plane_depth", "label": "Plane depth", "kind": "parameter", "unit": "mm", "unit_words": ["millimetres"], "aliases": ["depth"]},
        {"id": "gloss", "label": "Gloss", "kind": "measurement", "unit": "/10", "aliases": ["shine"], "better": "higher"},
    ]
    draft = d.draft_profile(BASE, "joinery_more", "plane depth and gloss", ask_with(*extra))
    profile = d.apply_diff(BASE, "joinery_more", draft.diff)
    narration = parse.parse_narration("Run 1: Plane depth now 2 millimetres, gloss is 7.", profile)
    assert narration is not None
    assert [(x.predicate, x.new_value) for x in narration.changes] == [("plane_depth", 2.0)]
    assert [(m.predicate, m.value) for m in narration.measurements] == [("gloss", 7.0)]


def test_the_draft_and_its_hash_are_deterministic_and_change_with_the_diff() -> None:
    one = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with(GRAIN))
    two = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with(GRAIN))
    assert (one.diff, one.diff_sha256, one.profile_sha256) == (two.diff, two.diff_sha256, two.profile_sha256)
    other = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with({**GRAIN, "allowed": ["straight", "curly"]}))
    assert other.diff_sha256 != one.diff_sha256 and other.profile_sha256 != one.profile_sha256
    assert d.diff_hash(one.diff) == one.diff_sha256


def test_allowed_words_are_lower_cased_and_sorted() -> None:
    draft = d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with({**GRAIN, "allowed": ["Wavy", "Straight", "curly"]}))
    assert draft.diff["variables"][0]["allowed"] == ["curly", "straight", "wavy"]


def test_building_a_draft_never_changes_the_base_profile() -> None:
    before = BASE.content_hash()
    d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask_with(GRAIN))
    assert BASE.content_hash() == before and BASE.variable("grain_type") is None


@pytest.mark.parametrize("variable,message", [
    ({**GRAIN, "id": "weight_g"}, "already used"),
    ({**GRAIN, "id": "Grain"}, "not in the requested form"),
    ({**GRAIN, "label": "Grain {x}"}, "label"),
    ({**GRAIN, "label": "Grain\nnewline"}, "label"),
    ({**GRAIN, "aliases": ["a.*b"]}, "letters, spaces and hyphens"),
    ({**GRAIN, "aliases": ["(?:x|y)+"]}, "letters, spaces and hyphens"),
    ({**GRAIN, "aliases": []}, "at least one word"),
    ({**GRAIN, "allowed": ["straight"]}, "2 to 12"),
    ({**GRAIN, "unit": "mm"}, "no unit"),
    ({"id": "depth", "label": "Depth", "kind": "parameter", "aliases": ["depth"]}, "needs a unit word"),
    ({"id": "depth", "label": "Depth", "kind": "parameter", "unit": "mm", "unit_words": ["mm"], "aliases": ["depth"], "allowed": ["a", "b"]}, "only a choice"),
    ({**GRAIN, "surprise": 1}, "not in the requested form"),
])
def test_a_draft_the_templates_cannot_make_safely_is_refused(variable: dict[str, Any], message: str) -> None:
    with pytest.raises((d.DraftError, ProfileError), match=message):
        d.draft_profile(BASE, "joinery_x", DESCRIPTION, ask_with(variable))


def test_the_same_id_twice_and_too_many_variables_are_refused() -> None:
    with pytest.raises(d.DraftError, match="already used"):
        d.draft_profile(BASE, "joinery_x", DESCRIPTION, ask_with(GRAIN, GRAIN))
    many = [{**GRAIN, "id": f"grain_{n}"} for n in range(d.MAX_NEW_VARIABLES + 1)]
    with pytest.raises(d.DraftError, match="requested form"):
        d.draft_profile(BASE, "joinery_x", DESCRIPTION, ask_with(*many))


@pytest.mark.parametrize("text", ["", "no json at all", '{"variables": "x"}', '{"variables": [], "extra": 1}'])
def test_an_unusable_reply_is_refused(text: str) -> None:
    with pytest.raises(d.DraftError):
        d.draft_profile(BASE, "joinery_x", DESCRIPTION, lambda s, u: c.Reply(text, 1, 1, 0.1, False, "m"))


def test_an_empty_answer_is_not_a_draft() -> None:
    with pytest.raises(d.DraftError, match="no new variables"):
        d.draft_profile(BASE, "joinery_x", DESCRIPTION, ask_with())


@pytest.mark.parametrize("new_id,description", [("Bad Id", DESCRIPTION), ("ok_id", ""), ("ok_id", "   "), ("ok_id", "x" * 1001)])
def test_the_id_and_the_description_are_checked_before_the_model_is_asked(new_id: str, description: str) -> None:
    def never(system: str, user: str) -> c.Reply:
        raise AssertionError("the model must not be asked")

    with pytest.raises(d.DraftError):
        d.draft_profile(BASE, new_id, description, never)


def test_the_model_is_sent_the_description_and_the_existing_ids_only() -> None:
    seen: list[str] = []

    def ask(system: str, user: str) -> c.Reply:
        seen.extend([system, user])
        return reply_of(GRAIN)

    d.draft_profile(BASE, "joinery_grain", DESCRIPTION, ask)
    assert DESCRIPTION in seen[1] and "weight_g" in seen[0] and "Rules" not in seen[1]
    assert "Do not write rules or patterns" in seen[0]


# ---- the audit UI: nothing is saved until the owner approves --------------------------------------------------


class FakeCompleter:
    def __init__(self, *variables: dict[str, Any]) -> None:
        self.variables = variables
        self.asked = 0

    async def complete(self, system: str, user: str) -> c.Reply:
        self.asked += 1
        return reply_of(*self.variables)


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "profiles"))
    return tmp_path


def login(client: TestClient) -> None:
    response = client.post("/admin/login", content=f"token={TOKEN}", headers=FORM)
    client.cookies.clear()
    client.cookies.set(session.COOKIE, response.cookies[session.COOKIE], path="/admin")


def csrf_of(client: TestClient, path: str = "/admin/drafts") -> str:
    match = re.search(r'name="csrf" value="([0-9a-f]+)"', client.get(path).text)
    assert match
    return match.group(1)


def post(client: TestClient, path: str, **fields: str) -> Any:
    return client.post(path, content=urlencode(fields), headers=FORM)


def app_with(env: Path, *variables: dict[str, Any]) -> tuple[TestClient, FakeCompleter]:
    fake = FakeCompleter(*variables)
    proposer = Proposer(c.Settings(enabled=True), fake)  # type: ignore[arg-type]
    client = TestClient(create_app(env / "n.sqlite3", proposer=proposer), follow_redirects=False)
    client.__enter__()
    login(client)
    return client, fake


def make(client: TestClient, new_id: str = "joinery_grain", description: str = DESCRIPTION, base: str = "joinery") -> Any:
    return post(client, "/admin/drafts/new", csrf=csrf_of(client, "/admin/drafts/new"), base=base, new_id=new_id, description=description)


def test_a_draft_is_pending_and_saves_nothing_until_approved(env: Path) -> None:
    client, fake = app_with(env, GRAIN)
    try:
        response = make(client)
        assert response.status_code == 303 and response.headers["location"].startswith("/admin/drafts/")
        page = client.get(response.headers["location"]).text
        assert "pending" in page and "Approve and save as joinery_grain" in page and "wood grain" in page
        assert fake.asked == 1
        assert not any(i.id == "joinery_grain" for i in registry.list()), "nothing is saved before approval"
        assert not (env / "profiles" / "joinery_grain.json").exists()
    finally:
        client.__exit__(None, None, None)


def test_approving_saves_exactly_the_profile_that_was_shown_and_logs_the_diff_hash(env: Path) -> None:
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client).headers["location"]
        seq = int(location.rsplit("/", 1)[1])
        shown = client.get(location).text
        shown_hash = re.search(r"SHA-256 of this diff: <code>([0-9a-f]{64})</code>", shown).group(1)  # type: ignore[union-attr]
        done = post(client, f"{location}/approve", csrf=csrf_of(client, location))
        assert done.status_code == 200 and "Approved. Saved as the profile" in done.text
        saved = registry.get("joinery_grain")
        assert saved.variable("grain_type") is not None and not registry.is_built_in("joinery_grain")
        draft = d.build_draft(BASE, "joinery_grain", DESCRIPTION, [d.DraftedVariable(**GRAIN)])
        assert saved.content_hash() == draft.profile_sha256 and shown_hash == draft.diff_sha256
        events = [json.loads(row[0]) for row in __import__("sqlite3").connect(env / "n.sqlite3").execute(
            "SELECT payload FROM events WHERE kind = ? ORDER BY seq", (eventlog.PROFILE_DRAFT_DECIDED,))]
        assert events == [{"draft_seq": seq, "decision": "approved", "diff_sha256": shown_hash, "profile_sha256": saved.content_hash(),
                           "new_id": "joinery_grain", "version": 1, "content_hash": saved.content_hash()}]
        assert eventlog.verify_database(env / "n.sqlite3").ok
        assert "approved" in client.get("/admin/drafts").text
    finally:
        client.__exit__(None, None, None)


def test_a_rejected_draft_saves_nothing_and_cannot_be_approved_later(env: Path) -> None:
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client).headers["location"]
        rejected = post(client, f"{location}/reject", csrf=csrf_of(client, location))
        assert rejected.status_code == 200 and "Rejected. Nothing was saved." in rejected.text
        assert not any(i.id == "joinery_grain" for i in registry.list())
        again = post(client, f"{location}/approve", csrf=csrf_of(client, location))
        assert again.status_code == 409 and "already rejected" in again.text
        assert not any(i.id == "joinery_grain" for i in registry.list())
    finally:
        client.__exit__(None, None, None)


def test_a_draft_is_decided_once(env: Path) -> None:
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client).headers["location"]
        assert post(client, f"{location}/approve", csrf=csrf_of(client, location)).status_code == 200
        assert post(client, f"{location}/approve", csrf=csrf_of(client, location)).status_code == 409
        assert post(client, f"{location}/reject", csrf=csrf_of(client, location)).status_code == 409
        assert registry.get("joinery_grain").version == 1
    finally:
        client.__exit__(None, None, None)


def test_decisions_need_the_security_value_and_a_login(env: Path) -> None:
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client).headers["location"]
        assert post(client, f"{location}/approve", csrf="wrong").status_code == 403
        assert client.post(f"{location}/approve").status_code == 403
        assert not any(i.id == "joinery_grain" for i in registry.list())
        client.cookies.clear()
        assert client.get("/admin/drafts").status_code == 303
        assert client.post(f"{location}/approve", content="csrf=x", headers=FORM).status_code == 303
    finally:
        client.__exit__(None, None, None)


def test_a_base_profile_that_changed_blocks_approval(env: Path) -> None:
    from notebook.profiles import parse_profile

    registry.save(parse_profile({**BASE.model_dump(mode="json", by_alias=True), "id": "mybase"}))
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client, base="mybase").headers["location"]
        edited = {**registry.get("mybase").model_dump(mode="json", by_alias=True), "description": "changed after the draft"}
        registry.save(parse_profile(edited))
        done = post(client, f"{location}/approve", csrf=csrf_of(client, location))
        assert done.status_code == 422 and "has changed since the draft" in done.text
        assert not any(i.id == "joinery_grain" for i in registry.list())
    finally:
        client.__exit__(None, None, None)


def test_the_form_checks_its_input(env: Path) -> None:
    client, fake = app_with(env, GRAIN)
    try:
        assert make(client, base="nope").status_code == 422
        assert make(client, new_id="joinery").status_code == 422
        assert make(client, new_id="Bad Id").status_code == 422
        assert make(client, description="").status_code == 422
        assert fake.asked == 0, "every one of these is refused before the model is asked"
        assert "No drafts yet" in client.get("/admin/drafts").text
    finally:
        client.__exit__(None, None, None)


def test_untrusted_text_is_escaped(env: Path) -> None:
    client, _ = app_with(env, {**GRAIN, "label": "Grain type"})
    try:
        evil = "<script>alert(1)</script> grain straight or curly"
        location = make(client, description=evil).headers["location"]
        page = client.get(location).text
        assert "<script>alert(1)</script>" not in page and "&lt;script&gt;" in page
    finally:
        client.__exit__(None, None, None)


def test_without_a_model_no_draft_can_be_made(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NOTEBOOK_LLM", raising=False)
    with TestClient(create_app(env / "n.sqlite3"), follow_redirects=False) as client:
        login(client)
        assert "The model is off" in client.get("/admin/drafts").text
        response = post(client, "/admin/drafts/new", csrf=csrf_of(client, "/admin/drafts/new"), base="joinery", new_id="x_y", description="grain")
        assert response.status_code == 503 and "The model is off" in response.text


def test_a_failed_model_call_is_reported_and_drafts_nothing(env: Path) -> None:
    class Down:
        async def complete(self, system: str, user: str) -> c.Reply:
            raise c.LLMUnavailable("timeout")

    proposer = Proposer(c.Settings(enabled=True), Down())  # type: ignore[arg-type]
    with TestClient(create_app(env / "n.sqlite3", proposer=proposer), follow_redirects=False) as client:
        login(client)
        response = make(client)
        assert response.status_code == 503 and "could not be used (timeout)" in response.text
        assert "No drafts yet" in client.get("/admin/drafts").text


def test_the_draft_events_are_in_the_hash_chain(env: Path) -> None:
    client, _ = app_with(env, GRAIN)
    try:
        location = make(client).headers["location"]
        post(client, f"{location}/approve", csrf=csrf_of(client, location))
    finally:
        client.__exit__(None, None, None)
    path = env / "n.sqlite3"
    kinds = [row[0] for row in __import__("sqlite3").connect(path).execute("SELECT kind FROM events ORDER BY seq")]
    assert kinds == [eventlog.PROFILE_DRAFTED, eventlog.PROFILE_SAVED, eventlog.PROFILE_DRAFT_DECIDED]
    assert eventlog.verify_database(path).ok
    import sqlite3

    db = sqlite3.connect(path)
    db.execute("UPDATE events SET payload = replace(payload, 'curly', 'CURLY') WHERE kind = ?", (eventlog.PROFILE_DRAFTED,))
    db.commit()
    db.close()
    assert not eventlog.verify_database(path).ok, "changing a logged draft breaks the chain"
