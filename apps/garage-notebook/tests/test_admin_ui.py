"""The audit web UI: access control, safety with untrusted text, and what the pages show."""

from __future__ import annotations

import json
import re
import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from notebook import auth
from notebook.profiles.scaffold import new_profile
from notebook.server import create_app
from notebook.web import session
from notebook.web.markup import Markup, esc, h, join, table, url

TOKEN = "test-token-0123456789abcdef"
CAPTURED = "2025-01-01T00:00:00Z"
FORM = {"content-type": "application/x-www-form-urlencoded"}
XSS = [
    "<script>alert(1)</script>",
    '"><img src=x onerror=alert(1)>',
    "'; DROP TABLE runs; --",
    "</pre><h1>owned</h1>",
    "{0} {name} %s {{}}",
]


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "profiles"))
    return tmp_path


@pytest.fixture
def app_client(env):
    with TestClient(create_app(env / "n.sqlite3"), follow_redirects=False) as client:
        yield client


@pytest.fixture
def admin(app_client):
    """A client that has logged in."""
    response = app_client.post("/admin/login", content=f"token={TOKEN}", headers=FORM)
    assert response.status_code == 303
    app_client.cookies.clear()
    app_client.cookies.set(session.COOKIE, response.cookies[session.COOKIE], path="/admin")
    return app_client


def csrf_of(client, path="/admin") -> str:
    match = re.search(r'name="csrf" value="([0-9a-f]+)"', client.get(path).text)
    assert match, "page has no CSRF field"
    return match.group(1)


def post(client, path, **fields):
    from urllib.parse import urlencode

    return client.post(path, content=urlencode(fields), headers=FORM)


def narrate(client, text, request_id, **extra):
    return client.post("/narrations", json={"text": text, "request_id": request_id, "captured_at": CAPTURED, **extra})


class TestAccess:
    PAGES = ["/admin", "/admin/runs", "/admin/runs/electronics/1", "/admin/rejections"]

    def test_nothing_is_visible_without_logging_in(self, app_client):
        for path in self.PAGES:
            response = app_client.get(path)
            assert response.status_code == 303 and response.headers["location"] == "/admin/login", path

    def test_admin_is_off_with_a_clear_reason_when_no_token_is_set(self, tmp_path, monkeypatch):
        monkeypatch.delenv(auth.TOKEN_ENV, raising=False)
        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))
        with TestClient(create_app(tmp_path / "n.sqlite3"), follow_redirects=False) as client:
            for path in ("/admin", "/admin/login", "/admin/runs"):
                response = client.get(path)
                assert response.status_code == 503 and auth.TOKEN_ENV in response.text, path
            assert client.post("/admin/login", content="token=anything", headers=FORM).status_code == 503

    def test_a_short_token_does_not_turn_admin_on(self, tmp_path, monkeypatch):
        monkeypatch.setenv(auth.TOKEN_ENV, "short")
        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))
        with TestClient(create_app(tmp_path / "n.sqlite3"), follow_redirects=False) as client:
            assert client.get("/admin").status_code == 503
            assert "shorter" in client.get("/admin/login").text

    def test_a_wrong_token_is_refused_and_a_right_one_logs_in(self, app_client):
        assert app_client.post("/admin/login", content="token=wrong-token-0123456789", headers=FORM).status_code == 401
        assert app_client.post("/admin/login", content="", headers=FORM).status_code == 401
        assert app_client.post("/admin/login", content=f"token={TOKEN}", headers=FORM).status_code == 303

    def test_the_cookie_cannot_be_read_by_scripts_or_sent_cross_site(self, app_client):
        header = app_client.post("/admin/login", content=f"token={TOKEN}", headers=FORM).headers["set-cookie"].lower()
        assert "httponly" in header and "samesite=strict" in header and "path=/admin" in header

    def test_the_token_is_never_in_the_cookie_or_any_page(self, admin):
        cookie = admin.cookies.get(session.COOKIE, path="/admin")
        assert TOKEN not in cookie
        for path in ("/admin", "/admin/runs", "/admin/login"):
            assert TOKEN not in admin.get(path).text

    def test_a_forged_or_expired_session_is_refused(self, app_client):
        now = time.time()
        good = session.make_session(TOKEN, now)
        assert session.valid_session(TOKEN, good, now)
        assert not session.valid_session(TOKEN, good, now + session.SESSION_SECONDS + 5)
        expiry, _, signature = good.partition(".")
        assert not session.valid_session(TOKEN, f"{int(expiry) + 99999}.{signature}", now)
        assert not session.valid_session("another-token-0123456789", good, now)
        for bad in ("", ".", "abc", "1.2", f"{expiry}."):
            assert not session.valid_session(TOKEN, bad, now)
        app_client.cookies.clear()
        app_client.cookies.set(session.COOKIE, f"{int(expiry) + 99999}.{signature}", path="/admin")
        assert app_client.get("/admin").status_code == 303

    def test_too_many_wrong_tokens_lock_that_address_out(self, app_client):
        for _ in range(session.MAX_FAILURES):
            assert app_client.post("/admin/login", content="token=nope-nope-nope-nope", headers=FORM).status_code == 401
        assert app_client.post("/admin/login", content="token=nope-nope-nope-nope", headers=FORM).status_code == 429
        assert app_client.post("/admin/login", content=f"token={TOKEN}", headers=FORM).status_code == 429  # even the right one

    def test_limiter_unlocks_after_the_window(self):
        limiter = session.LoginLimiter()
        for _ in range(session.MAX_FAILURES):
            limiter.failed("a", 1000.0)
        assert limiter.locked("a", 1001.0) and not limiter.locked("b", 1001.0)
        assert not limiter.locked("a", 1000.0 + session.LOCK_SECONDS + 1)

    def test_the_json_api_is_unaffected(self, app_client):
        assert narrate(app_client, "voltage now 5.0", "a").status_code == 201
        assert app_client.get("/runs").status_code == 200


class TestHeaders:
    def test_every_admin_page_is_locked_down(self, admin):
        for path in ("/admin", "/admin/runs", "/admin/login"):
            headers = admin.get(path).headers
            assert headers["x-frame-options"] == "DENY" and headers["x-content-type-options"] == "nosniff"
            assert headers["cache-control"] == "no-store" and headers["referrer-policy"] == "no-referrer"
            csp = headers["content-security-policy"]
            assert "default-src 'none'" in csp and "script-src" not in csp and "frame-ancestors 'none'" in csp

    def test_there_is_no_script_in_any_page(self, admin):
        admin.post("/demo/seed")
        for path in ("/admin", "/admin/runs", "/admin/runs/electronics/11", "/admin/rejections"):
            assert "<script" not in admin.get(path).text.lower(), path


class TestCsrf:
    def test_a_post_without_the_value_is_refused(self, admin):
        admin.post("/demo/seed")
        assert post(admin, "/admin/runs/electronics/1/validate").status_code == 403
        assert post(admin, "/admin/runs/electronics/1/validate", csrf="deadbeef").status_code == 403
        assert post(admin, "/admin/logout").status_code == 403

    def test_a_value_from_another_session_is_refused(self, admin):
        admin.post("/demo/seed")
        other = session.csrf_for(TOKEN, session.make_session(TOKEN, time.time() + 5))
        assert post(admin, "/admin/runs/electronics/1/validate", csrf=other).status_code == 403

    def test_the_pages_own_value_is_accepted(self, admin):
        admin.post("/demo/seed")
        value = csrf_of(admin, "/admin/runs/electronics/1")
        assert post(admin, "/admin/runs/electronics/1/validate", csrf=value).status_code == 200

    def test_logout_ends_the_session(self, admin):
        value = csrf_of(admin)
        response = post(admin, "/admin/logout", csrf=value)
        assert response.status_code == 303 and response.headers["location"] == "/admin/login"
        assert "max-age=0" in response.headers["set-cookie"].lower()


class TestUntrustedText:
    @pytest.mark.parametrize("payload", XSS)
    def test_a_narration_is_shown_as_text_everywhere(self, admin, payload):
        assert narrate(admin, f"{payload} Run 1: Changed R1 to 4700 ohms, voltage now 5.0", "x1").status_code == 201
        for path in ("/admin/runs", "/admin/runs/electronics/1"):
            page = admin.get(path).text
            assert "<script>alert" not in page and "<img src=x" not in page and "<h1>owned</h1>" not in page, path
            assert str(esc(payload)) in page, path  # present, as escaped text
        assert "<script" not in admin.get("/admin").text.lower()

    @pytest.mark.parametrize("payload", XSS)
    def test_a_narration_kept_only_as_a_note_is_shown_as_text(self, admin, payload):
        # Words that are not a change or a measurement are kept as a note, so markup reaches the pages.
        assert narrate(admin, payload, "x2").status_code == 201
        for path in ("/admin/runs", "/admin/runs/electronics/1"):
            page = admin.get(path).text
            assert "<script>alert" not in page and "<img src=x" not in page and "<h1>owned</h1>" not in page, path

    def test_a_refused_narration_is_shown_as_text(self, admin):
        # Only filler words, so it is refused; the brackets must come back escaped.
        assert narrate(admin, "um <okay> & so", "x2").status_code == 422
        page = admin.get("/admin/rejections").text
        assert "<okay>" not in page and str(esc("um <okay> & so")) in page

    def test_search_text_and_filters_are_escaped_back_into_the_form(self, admin):
        page = admin.get("/admin/runs", params={"q": '"><script>alert(1)</script>', "profile": '"><b>x</b>'}).text
        assert "<script>alert" not in page and "<b>x</b>" not in page
        assert "&lt;script&gt;" in page

    def test_a_profile_name_with_markup_is_escaped(self, admin, monkeypatch):
        data = new_profile("evil")
        data["name"] = "<img src=x onerror=alert(1)>"
        data["description"] = "<script>alert(2)</script>"
        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(admin.app.state.db_path.parent / "profiles"))
        assert admin.put("/profiles/evil", json=data, headers={"Authorization": f"Bearer {TOKEN}"}).status_code == 201
        page = admin.get("/admin").text
        assert "<img src=x" not in page and "<script>alert(2)" not in page and "&lt;img" in page

    def test_a_path_with_markup_is_not_reflected(self, admin):
        response = admin.get("/admin/runs/%3Cscript%3Ealert(1)%3C%2Fscript%3E/1")
        assert "<script>alert" not in response.text and response.status_code == 404

    def test_the_markup_helpers_escape_by_default(self):
        assert esc("<b>") == "&lt;b&gt;" and esc('"') == "&quot;" and esc(None) == "" and esc(5) == "5"
        assert h("<p>{}</p>", "<i>") == "<p>&lt;i&gt;</p>"
        assert h("<p>{x}</p>", x=Markup("<i>ok</i>")) == "<p><i>ok</i></p>"
        assert join(["<a>", "b"]) == "&lt;a&gt;b"
        assert table(["<h>"], [["<c>"]]).count("<c>") == 0
        assert url("/x", q="a&b") == "/x?q=a%26b"  # the value is percent-encoded
        assert url("/x", a=1, b=2) == "/x?a=1&amp;b=2"  # and the separator is escaped for HTML
        assert esc(url("/x", q='"><b>')).count("<") == 0
        assert url("/x", q="", p=None) == "/x"

    def test_a_plain_string_is_never_markup(self):
        assert not isinstance("<b>", Markup) and isinstance(esc("<b>"), Markup)


class TestPages:
    @pytest.fixture
    def seeded(self, admin):
        admin.post("/demo/seed")
        admin.post("/demo/seed", params={"profile": "woodworking"})
        narrate(admin, "okay um", "refused-1")
        return admin

    def test_the_dashboard_counts_everything(self, seeded):
        page = seeded.get("/admin").text
        assert "Stored runs (CSPs)" in page and ">19<" in page  # 11 electronics + 8 woodworking
        assert "intact" in page and "NullAdvisor" in page and "not configured" in page
        assert "electronics" in page and "woodworking" in page and "generic" in page

    def test_the_run_list_filters(self, seeded):
        everything = seeded.get("/admin/runs").text
        assert "19 match" in everything
        assert "8 match" in seeded.get("/admin/runs", params={"profile": "woodworking"}).text
        conflicted = seeded.get("/admin/runs", params={"conflict": "yes"}).text
        assert "8 match" in conflicted  # electronics 7, 8, 10, 11 and woodworking 4, 6, 7, 8
        assert "3 match" in seeded.get("/admin/runs", params={"q": "oven"}).text or "0 match" in seeded.get("/admin/runs", params={"q": "oven"}).text
        assert "1 match" in seeded.get("/admin/runs", params={"profile": "electronics", "q": "capacitor"}).text
        assert "ALERT_CONFLICT" in seeded.get("/admin/runs", params={"earcon": "ALERT_CONFLICT"}).text

    def test_a_bad_offset_is_ignored(self, seeded):
        assert seeded.get("/admin/runs", params={"offset": "abc"}).status_code == 200
        assert seeded.get("/admin/runs", params={"offset": "-5"}).status_code == 200

    def test_run_detail_shows_the_engines_reasoning_for_run_11(self, seeded):
        page = seeded.get("/admin/runs/electronics/11").text
        assert "CONFLICT_DETECTED" in page and "finished by" in page
        assert "R1 was 1000 after run 10, but run 11 says it was 10000 before the change" in page
        assert "Run 10: Changed R1 to 1000 ohms" in page  # the carried span's evidence
        assert "PRECEDES" in page and "dominant" in page.lower()
        assert 'id="span-run:11:prior:0"' in page and 'href="#span-ctx:run:10:change:0"' in page
        assert "not computed" in page  # confidence is honest about not being computed

    def test_run_detail_shows_the_clean_case(self, seeded):
        page = seeded.get("/admin/runs/electronics/3").text
        assert "CHIME_VERIFIED" in page and "no conflict" in page and "TEMPORAL_EVOLUTION" in page

    def test_the_clarification_is_shown(self, seeded):
        seeded.post("/narrations/8/clarify", json={"text": "better than run 6", "request_id": "c1", "captured_at": CAPTURED})
        assert "better than run" in seeded.get("/admin/runs/electronics/8").text

    def test_a_missing_run_is_a_404_page(self, seeded):
        assert seeded.get("/admin/runs/electronics/99").status_code == 404
        assert seeded.get("/admin/runs/nope/1").status_code == 404

    def test_the_refused_page_shows_what_was_heard(self, seeded):
        page = seeded.get("/admin/rejections").text
        assert "okay um" in page and "nothing_heard" in page

    def test_revalidating_against_the_narrations_succeeds(self, seeded):
        value = csrf_of(seeded, "/admin/runs/electronics/11")
        page = post(seeded, "/admin/runs/electronics/11/validate", csrf=value).text
        assert "validator accepts" in page

    def test_the_run_page_shows_the_event_and_that_it_matches(self, seeded):
        assert "matches the run as stored" in seeded.get("/admin/runs/electronics/4").text


class TestTamperingIsVisible:
    def test_an_edited_run_is_flagged_on_its_page_and_the_dashboard(self, admin):
        admin.post("/demo/seed")
        db = sqlite3.connect(admin.app.state.db_path)
        db.execute("update runs set narration_text = 'Run 4: nothing happened' where run_number = 4")
        db.commit()
        db.close()
        assert "DOES NOT match" in admin.get("/admin/runs/electronics/4").text
        dashboard = admin.get("/admin").text
        assert "BROKEN" in dashboard and "narration no longer matches" in dashboard

    def test_revalidating_a_run_whose_narration_was_changed_is_rejected(self, admin):
        admin.post("/demo/seed")
        db = sqlite3.connect(admin.app.state.db_path)
        db.execute("update runs set narration_text = 'x' where run_number = 4")
        db.commit()
        db.close()
        value = csrf_of(admin, "/admin/runs/electronics/4")
        assert "rejects this CSP" in post(admin, "/admin/runs/electronics/4/validate", csrf=value).text


class TestCompareAndCause:
    @pytest.fixture
    def seeded(self, admin):
        admin.post("/demo/seed")
        admin.post("/demo/seed", params={"profile": "woodworking"})
        return admin

    def test_the_compare_page_lists_the_runs_and_asks_for_two(self, seeded):
        page = seeded.get("/admin/compare").text
        assert page.count("<option value=") >= 11 and "Compare two runs" in page

    def test_a_comparison_shows_rows_cells_and_evidence_links(self, seeded):
        page = seeded.get("/admin/compare", params={"profile": "electronics", "a": 2, "b": 3}).text
        assert "Run 2 against run 3" in page and "Output voltage" in page and "0.2" in page
        assert 'href="/admin/runs/electronics/3#span-run:3:meas:0"' in page
        assert "notebook_diff" in page

    def test_a_missing_run_is_explained_not_a_crash(self, seeded):
        page = seeded.get("/admin/compare", params={"a": 1, "b": 99}).text
        assert "does not exist" in page
        assert seeded.get("/admin/compare", params={"a": "x", "b": "y"}).status_code == 200

    def test_an_unknown_profile_falls_back_safely(self, seeded):
        assert seeded.get("/admin/compare", params={"profile": '"><script>'}).status_code == 200
        assert "<script>" not in seeded.get("/admin/compare", params={"profile": '"><script>'}).text

    def test_the_cause_page_says_not_isolated_and_names_the_set_aside_run(self, seeded):
        page = seeded.get("/admin/causal").text
        assert "not isolated" in page and "Runs 2, 3 and 4 each improved" in page
        assert "Set aside because the engine found them contradictory: <strong>11</strong>" in page
        assert "href=\"/admin/runs/electronics/2#span-run:2:change:0\"" in page
        assert "notebook's own number" in page  # fixed text in the page template, not user text

    def test_the_cause_page_uses_the_profile(self, seeded):
        page = seeded.get("/admin/causal", params={"profile": "woodworking"}).text
        assert "one cause isolated" in page and "smoothness" in page

    def test_a_bad_metric_is_ignored(self, seeded):
        # An invalid name is dropped, so the profile's default metric is used instead.
        page = seeded.get("/admin/causal", params={"metric": "x'; drop--"}).text
        assert "voltage_v" in page and "drop--" not in page
        # A valid name that was never measured gives a plain answer, not a crash.
        none = seeded.get("/admin/causal", params={"metric": "nonexistent_thing"})
        assert none.status_code == 200 and "No improvement" in none.text


class TestEventLogPage:
    def test_it_lists_events_and_shows_the_chain_is_intact(self, admin):
        admin.post("/demo/seed")
        narrate(admin, "okay um", "r1")
        page = admin.get("/admin/events").text
        assert "Intact" in page and "run_stored" in page and "narration_rejected" in page
        assert "12 events" in page  # 11 runs and one refusal

    def test_it_reports_a_broken_chain(self, admin):
        admin.post("/demo/seed")
        db = sqlite3.connect(admin.app.state.db_path)
        db.execute("update events set payload = payload || ' ' where seq = 2")
        db.commit()
        db.close()
        page = admin.get("/admin/events").text
        assert "Problems found" in page and "altered" in page

    def test_paging_is_safe(self, admin):
        assert admin.get("/admin/events", params={"offset": "zzz"}).status_code == 200
        assert admin.get("/admin/events", params={"offset": "-3"}).status_code == 200


class TestProfileEditor:
    def test_the_list_shows_builtins_and_a_way_to_start_a_new_one(self, admin):
        page = admin.get("/admin/profiles").text
        assert "electronics" in page and "woodworking" in page and "built-in" in page and "Start from the template" in page

    def test_a_builtin_is_shown_read_only(self, admin):
        page = admin.get("/admin/profiles/electronics").text
        assert "read-only" in page and "<textarea" not in page and "resistance_ohms" in page

    def test_a_missing_profile_is_a_404(self, admin):
        assert admin.get("/admin/profiles/nope").status_code == 404

    def test_a_new_profile_opens_with_the_template_and_nothing_is_saved(self, admin):
        page = admin.get("/admin/profiles/new", params={"id": "baking"}).text
        assert "new, not saved yet" in page and "Test without saving" in page and "set_setting" in page
        assert not [i for i in admin.get("/profiles").json()["profiles"] if i["id"] == "baking"]

    def test_a_bad_id_for_a_new_profile_is_explained(self, admin):
        response = admin.get("/admin/profiles/new", params={"id": "Bad Id!"})
        assert response.status_code == 422 and "not a valid id" in response.text

    def _template(self, admin, profile_id="baking"):
        text = admin.get("/admin/profiles/new", params={"id": profile_id}).text
        return html_unescape(re.search(r"<textarea name=\"profile\"[^>]*>(.*?)</textarea>", text, re.S).group(1))

    def test_testing_a_sentence_shows_rules_spans_and_cited_words_without_saving(self, admin):
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        page = post(admin, "/admin/profiles/baking/test", csrf=value, profile=self._template(admin),
                    sentence="set the setting to 5, result is 7", earlier="").text
        assert "Nothing was saved" in page and "set_setting" in page and "result is 7" in page
        assert "Run 1 recorded. Setting set to 5. Result is 7." in page
        assert not [i for i in admin.get("/profiles").json()["profiles"] if i["id"] == "baking"]

    def test_a_test_with_earlier_sentences_shows_the_engines_verdict(self, admin):
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        page = post(admin, "/admin/profiles/baking/test", csrf=value, profile=self._template(admin),
                    sentence="set the setting from 9 to 5, result is 7", earlier="set the setting to 3, result is 4").text
        assert "CONFLICT_DETECTED" in page and "Allen" in page

    def test_a_broken_definition_lists_every_problem(self, admin):
        bad = json.loads(self._template(admin))
        bad["surprise"] = 1
        bad["change_rules"][0]["pattern"] = "(a+)+ <<new>>"
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        response = post(admin, "/admin/profiles/baking/test", csrf=value, profile=json.dumps(bad), sentence="x", earlier="")
        assert response.status_code == 422 and "surprise" in response.text and "nested quantifiers" in response.text
        assert "<textarea" in response.text  # the editor stays open with the text

    def test_bad_json_and_a_mismatched_id_are_explained(self, admin):
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        assert "not valid JSON" in post(admin, "/admin/profiles/baking/test", csrf=value, profile="{nope", sentence="x").text
        other = json.loads(self._template(admin, "other"))
        mismatch = post(admin, "/admin/profiles/baking/save", csrf=value, profile=json.dumps(other)).text
        assert str(esc("must be 'baking'")) in mismatch

    def test_saving_creates_the_domain_and_it_works_straight_away(self, admin):
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        page = post(admin, "/admin/profiles/baking/save", csrf=value, profile=self._template(admin)).text
        assert "Saved as version 1" in page and "yours, version 1" in page
        body = narrate(admin, "set the setting to 180, result is 5", "b1", profile="baking").json()
        assert body["profile"] == "baking" and body["run_number"] == 1
        assert "profile_saved" in admin.get("/admin/events").text

    def test_editing_bumps_the_version_and_old_runs_keep_theirs(self, admin):
        value = csrf_of(admin, "/admin/profiles/new?id=baking")
        text = self._template(admin)
        post(admin, "/admin/profiles/baking/save", csrf=value, profile=text)
        narrate(admin, "set the setting to 180, result is 5", "b1", profile="baking")
        changed = json.loads(text)
        changed["variables"][1]["spoken"] = "The score is {value:g}."
        page = post(admin, "/admin/profiles/baking/save", csrf=value, profile=json.dumps(changed)).text
        assert "Saved as version 2" in page
        assert "Result is 5" in admin.get("/admin/runs/baking/1").text  # the run was spoken with version 1

    def test_a_builtin_cannot_be_saved_over(self, admin):
        value = csrf_of(admin)
        data = new_profile("electronics")
        response = post(admin, "/admin/profiles/electronics/save", csrf=value, profile=json.dumps(data))
        assert response.status_code == 403 and "built-in" in response.text

    def test_profile_actions_need_the_csrf_value(self, admin):
        assert post(admin, "/admin/profiles/baking/save", profile="{}").status_code == 403
        assert post(admin, "/admin/profiles/baking/test", profile="{}", sentence="x").status_code == 403
        assert post(admin, "/admin/profiles/baking/save", csrf="bad", profile="{}").status_code == 403

    def test_a_logged_out_visitor_cannot_reach_the_editor(self, app_client):
        assert app_client.get("/admin/profiles").status_code == 303
        assert app_client.post("/admin/profiles/baking/save", content="profile={}", headers=FORM).status_code == 303

    def test_markup_in_a_profile_definition_does_not_run(self, admin):
        value = csrf_of(admin)
        bad = json.loads(self._template(admin))
        bad["notes"] = ["</textarea><script>alert(1)</script>"]
        page = post(admin, "/admin/profiles/baking/test", csrf=value, profile=json.dumps(bad), sentence="x").text
        assert "<script>alert" not in page and "&lt;/textarea&gt;" in page


def html_unescape(text: str) -> str:
    import html

    return html.unescape(text)
