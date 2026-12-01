"""Defining and testing new domains: scaffold, dry run, token-gated writes, safety."""

from __future__ import annotations

import copy
import json
import os
import re
import time

import pytest
from fastapi.testclient import TestClient

from notebook import auth, dryrun
from notebook.profiles import ProfileError, ProfileRegistry, parse_profile, registry
from notebook.profiles.scaffold import new_profile
from notebook.server import create_app

TOKEN = "test-token-0123456789abcdef"
CAPTURED = "2025-01-01T00:00:00Z"
HEADERS = {"Authorization": f"Bearer {TOKEN}"}


@pytest.fixture
def profiles_dir(tmp_path, monkeypatch):
    directory = tmp_path / "profiles"
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(directory))
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    return directory


@pytest.fixture
def client(tmp_path, profiles_dir):
    with TestClient(create_app(tmp_path / "n.sqlite3")) as test_client:
        yield test_client


class TestScaffold:
    def test_the_starter_profile_is_valid_and_works(self):
        profile = parse_profile(new_profile("baking"))
        result = dryrun.dry_run(profile, "set the setting to 5, result is 7")
        assert result["accepted"] and result["earcon"] == "CHIME_VERIFIED"
        assert [s["value"] for s in result["spans"]] == ["5.0", "7.0"]

    def test_the_name_defaults_from_the_id(self):
        assert new_profile("sous_vide")["name"] == "Sous vide"

    @pytest.mark.parametrize("bad", ["Bad Id", "1abc", "", "a" * 41, "../x", "x/y"])
    def test_bad_ids_are_refused(self, bad):
        with pytest.raises(ValueError):
            new_profile(bad)

    def test_the_notes_explain_the_file(self):
        notes = " ".join(new_profile("x")["notes"])
        assert "<<new>>" in notes and "profile validate" in notes


class TestRegistrySave:
    def test_save_writes_a_file_that_loads_back(self, tmp_path):
        reg = ProfileRegistry(tmp_path)
        info = reg.save(parse_profile(new_profile("baking")))
        assert (tmp_path / "baking.json").is_file() and not info.built_in
        assert reg.get("baking").content_hash() == info.content_hash

    def test_an_edit_raises_the_version_and_a_repeat_does_not(self, tmp_path):
        reg = ProfileRegistry(tmp_path)
        first = parse_profile(new_profile("baking"))
        assert reg.save(first).version == 1
        assert reg.save(first).version == 1  # same content: nothing changes
        edited = first.model_copy(update={"description": "Now with notes"})
        assert reg.save(edited).version == 2
        assert reg.get("baking").version == 2

    def test_a_builtin_cannot_be_replaced(self, tmp_path):
        reg = ProfileRegistry(tmp_path)
        data = new_profile("electronics")
        with pytest.raises(ProfileError, match="built-in"):
            reg.save(parse_profile(data))
        assert not list(tmp_path.glob("*.json"))

    def test_no_temporary_files_are_left_behind(self, tmp_path):
        reg = ProfileRegistry(tmp_path)
        reg.save(parse_profile(new_profile("baking")))
        assert [p.name for p in tmp_path.iterdir()] == ["baking.json"]


class TestDryRun:
    def test_it_reports_the_rules_that_matched_and_the_words_cited(self):
        result = dryrun.dry_run(registry.get("electronics"), "Changed R1 to 4700 ohms, voltage now 5.2")
        assert {m["rule"] for m in result["matches"]} >= {"changed_to", "voltage_named"}
        cites = {s["id"]: s["text"] for s in result["spans"]}
        assert cites["run:1:meas:0"] == "voltage now 5.2"

    def test_a_sentence_that_is_not_understood_says_so(self):
        result = dryrun.dry_run(registry.get("woodworking"), "okay um")
        assert result["accepted"] is False and result["error"]["code"] == "nothing_heard"

    def test_earlier_sentences_make_it_a_later_run(self):
        result = dryrun.dry_run(
            registry.get("electronics"), "Changed R1 to 1000 ohms, voltage now 4.2",
            ["Changed R1 to 4700 ohms, voltage now 5.3"])
        assert result["run_number"] == 2 and result["has_conflict"]
        assert any(c["statement"].startswith("R1 went from 4700 to 1000") for c in result["claims"])

    def test_it_shows_allen_relations_and_belnap_values(self):
        result = dryrun.dry_run(
            registry.get("electronics"), "Changed R1 from 10k to 2200 ohms, voltage now 5.0",
            ["Changed R1 to 1000 ohms, voltage now 4.2"])
        assert any(p["class"] == "CONFLICT_DETECTED" for p in result["allen"])
        assert "B" in result["belnap"].values() and result["dominant"] == "CONFLICT_DETECTED"

    def test_an_earlier_sentence_that_fails_is_noted_and_skipped(self):
        result = dryrun.dry_run(registry.get("electronics"), "voltage now 5.0", ["okay", "voltage now 4.0"])
        assert any("not understood" in n for n in result["notes"])
        assert result["run_number"] == 2

    def test_nothing_is_stored(self, client):
        client.post("/profiles/test", headers=HEADERS, json={"profile_id": "electronics", "text": "voltage now 5.0"})
        assert client.get("/runs").json()["runs"] == []


class TestAuth:
    def test_without_a_configured_token_admin_is_off(self, tmp_path, monkeypatch):
        monkeypatch.delenv(auth.TOKEN_ENV, raising=False)
        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))
        with TestClient(create_app(tmp_path / "n.sqlite3")) as client:
            response = client.put("/profiles/baking", headers=HEADERS, json=new_profile("baking"))
            assert response.status_code == 503 and response.json()["detail"]["code"] == "admin_disabled"
            assert auth.TOKEN_ENV in response.json()["detail"]["message"]

    def test_a_short_token_does_not_turn_admin_on(self, monkeypatch):
        monkeypatch.setenv(auth.TOKEN_ENV, "short")
        assert auth.configured_token() is None and "shorter" in auth.token_problem()

    def test_a_missing_or_wrong_token_is_401(self, client):
        for headers in ({}, {"Authorization": "Bearer wrong-token-0123456789"}, {"Authorization": "Basic abc"}):
            response = client.put("/profiles/baking", headers=headers, json=new_profile("baking"))
            assert response.status_code == 401, headers
        assert not [i for i in client.get("/profiles").json()["profiles"] if i["id"] == "baking"]

    def test_the_token_is_never_echoed(self, client):
        response = client.put("/profiles/baking", headers={"Authorization": "Bearer wrong-token-0123456789"},
                              json=new_profile("baking"))
        assert TOKEN not in response.text and "wrong-token" not in response.text

    def test_reads_stay_open(self, client):
        assert client.get("/profiles").status_code == 200
        assert client.get("/profiles/electronics").status_code == 200

    def test_the_test_endpoint_needs_the_token_too(self, client):
        assert client.post("/profiles/test", json={"profile_id": "electronics", "text": "voltage now 5"}).status_code == 401


class TestWritingThroughTheApi:
    def test_create_then_use_a_new_domain(self, client):
        created = client.put("/profiles/baking", headers=HEADERS, json=new_profile("baking"))
        assert created.status_code == 201 and created.json()["created"] and created.json()["version"] == 1
        body = client.post("/narrations", json={
            "text": "set the setting to 180, result is 5", "request_id": "r1", "captured_at": CAPTURED,
            "profile": "baking"}).json()
        assert body["profile"] == "baking" and body["run_number"] == 1
        assert body["bluf_headline"].startswith("Run 1 recorded. Setting set to 180. Result is 5.")

    def test_updating_returns_200_and_a_new_version(self, client):
        client.put("/profiles/baking", headers=HEADERS, json=new_profile("baking"))
        edited = new_profile("baking")
        edited["description"] = "Sourdough"
        response = client.put("/profiles/baking", headers=HEADERS, json=edited)
        assert response.status_code == 200 and response.json()["version"] == 2 and not response.json()["created"]

    def test_the_id_in_the_body_must_match_the_url(self, client):
        response = client.put("/profiles/other", headers=HEADERS, json=new_profile("baking"))
        assert response.status_code == 422 and "must match" in response.json()["detail"]["message"]

    def test_a_builtin_is_refused_with_403(self, client):
        response = client.put("/profiles/electronics", headers=HEADERS, json=new_profile("electronics"))
        assert response.status_code == 403

    def test_an_invalid_profile_lists_every_problem(self, client):
        data = new_profile("baking")
        data["surprise"] = 1
        data["change_rules"][0]["pattern"] = "(a+)+ <<new>>"
        response = client.put("/profiles/baking", headers=HEADERS, json=data)
        message = response.json()["detail"]["message"]
        assert response.status_code == 422 and "surprise" in message and "nested quantifiers" in message

    def test_bad_json_and_oversized_bodies_are_refused(self, client):
        assert client.put("/profiles/baking", headers=HEADERS, content=b"{nope").status_code == 422
        assert client.put("/profiles/baking", headers=HEADERS, content=b"[1,2]").status_code == 422
        big = json.dumps({"id": "baking", "pad": "x" * 200_000}).encode()
        assert client.put("/profiles/baking", headers=HEADERS, content=big).status_code == 413

    def test_the_profile_can_be_read_back_whole(self, client):
        client.put("/profiles/baking", headers=HEADERS, json=new_profile("baking"))
        body = client.get("/profiles/baking").json()
        assert body["built_in"] is False and body["profile"]["variables"][0]["id"] == "setting"
        assert len(body["content_hash"]) == 64

    def test_the_test_endpoint_accepts_an_unsaved_profile(self, client):
        response = client.post("/profiles/test", headers=HEADERS, json={
            "profile": new_profile("draft"), "text": "set the setting to 5, result is 7"})
        assert response.status_code == 200 and response.json()["accepted"]
        assert not [i for i in client.get("/profiles").json()["profiles"] if i["id"] == "draft"]

    def test_the_test_endpoint_checks_its_input(self, client):
        bad = [{"text": ""}, {"text": "x" * 1001}, {"text": "ok", "earlier": "no"}, {"text": "ok", "earlier": ["a"] * 21}]
        for payload in bad:
            payload.setdefault("profile_id", "electronics")
            assert client.post("/profiles/test", headers=HEADERS, json=payload).status_code == 422, payload


class TestSavedRunsAreNeverRewritten:
    def test_editing_a_profile_does_not_change_runs_already_stored(self, client):
        client.put("/profiles/baking", headers=HEADERS, json=new_profile("baking"))
        client.post("/narrations", json={"text": "set the setting to 180, result is 5", "request_id": "r1",
                                         "captured_at": CAPTURED, "profile": "baking"})
        before = client.get("/runs/1", params={"profile": "baking"}).json()
        edited = new_profile("baking")
        edited["variables"][1]["spoken"] = "The score is {value:g}."
        client.put("/profiles/baking", headers=HEADERS, json=edited)
        after = client.get("/runs/1", params={"profile": "baking"}).json()
        assert after["bluf_headline"] == before["bluf_headline"]
        assert after["profile_hash"] == before["profile_hash"]
        new_run = client.post("/narrations", json={"text": "set the setting to 190, result is 6", "request_id": "r2",
                                                   "captured_at": CAPTURED, "profile": "baking"}).json()
        assert "The score is 6." in new_run["bluf_headline"]
        assert client.get("/runs/2", params={"profile": "baking"}).json()["profile_hash"] != before["profile_hash"]


class TestPatternSafety:
    @pytest.mark.parametrize("pattern", ["(?:a|aa)+ <<new>>", "(a|b)* <<new>>", "(?:x|xx){2,} <<new>>"])
    def test_repeated_alternation_is_refused(self, pattern):
        data = new_profile("baking")
        data["change_rules"][0]["pattern"] = pattern
        with pytest.raises(ProfileError, match="repeated group of alternatives"):
            parse_profile(data)

    def test_ordinary_alternation_is_fine(self):
        data = new_profile("baking")
        data["change_rules"][0]["pattern"] = "(?:set|put) the setting to <<new>>"
        assert parse_profile(data)

    @pytest.mark.parametrize("profile_id", ["electronics", "woodworking", "generic"])
    def test_builtin_patterns_pass_the_same_checks(self, profile_id):
        assert registry.get(profile_id)

    def test_a_hostile_looking_narration_is_fast_on_every_builtin(self):
        text = ("a " * 480) + "set changed to 1 and " * 5
        for profile_id in ("electronics", "woodworking", "generic"):
            started = time.perf_counter()
            dryrun.rule_matches(registry.get(profile_id), text[:1000])
            assert time.perf_counter() - started < 1.0, profile_id
