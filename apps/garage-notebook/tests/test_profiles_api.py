"""Profiles through the API and the database: selection, numbering per profile, migration, rejections."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notebook.profiles import registry
from notebook.server import create_app

CAPTURED = "2025-01-01T00:00:00Z"
MIGRATIONS = Path(__file__).resolve().parent.parent / "notebook" / "migrations"

BAKING = {
    "id": "baking", "name": "Baking",
    "variables": [
        {"id": "oven_temp_c", "label": "Oven temperature", "kind": "parameter", "unit": "C",
         "spoken_change": "Oven set to {value:g} degrees."},
        {"id": "crumb_score", "label": "Crumb score", "kind": "measurement", "better": "higher",
         "spoken": "Crumb score is {value:g}."},
    ],
    "change_rules": [
        {"id": "set_oven", "variable": "oven_temp_c", "entity": "oven", "pattern": "set the oven to <<new>>"},
    ],
    "measurement_rules": [
        {"id": "crumb", "variable": "crumb_score", "pattern": "crumb(?: score)?\\s*<<filler>><<value>>"},
    ],
    "metric": "crumb_score",
}


@pytest.fixture
def profiles_dir(tmp_path, monkeypatch):
    directory = tmp_path / "profiles"
    directory.mkdir()
    (directory / "baking.json").write_text(json.dumps(BAKING), encoding="utf-8")
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(directory))
    return directory


@pytest.fixture
def client(tmp_path, profiles_dir):
    with TestClient(create_app(tmp_path / "notebook.sqlite3")) as test_client:
        yield test_client


def narrate(client, text, request_id, **extra):
    return client.post(
        "/narrations", json={"text": text, "request_id": request_id, "captured_at": CAPTURED, **extra}
    )


class TestSelection:
    def test_profiles_are_listed(self, client):
        body = client.get("/profiles").json()
        assert body["default"] == "electronics"
        assert {p["id"]: p["built_in"] for p in body["profiles"]} == {
            "electronics": True, "generic": True, "joinery": True, "woodworking": True, "baking": False}

    def test_a_request_without_a_profile_is_electronics(self, client):
        body = narrate(client, "Run 1: voltage now 5.0", "a").json()
        assert body["profile"] == "electronics"

    def test_the_profile_decides_how_the_narration_is_read(self, client):
        body = narrate(client, "Set the oven to 200, crumb score now 7", "a", profile="baking").json()
        assert body["profile"] == "baking"
        assert body["bluf_headline"].startswith("Run 1 recorded. Oven set to 200 degrees. Crumb score is 7.")
        assert {s["predicate"] for s in body["spans"] if s["kind"] in ("change", "meas")} == {
            "oven_temp_c", "crumb_score"}

    def test_electronics_words_are_only_notes_in_another_profile(self, client):
        response = narrate(client, "Run 1: swapped the 10k resistor for 4.7k, voltage now 5.2", "a", profile="baking")
        assert response.status_code == 201
        assert {s["kind"] for s in response.json()["spans"]} == {"note"}

    def test_unknown_profile_is_a_404_with_a_spoken_message(self, client):
        response = narrate(client, "Run 1: voltage now 5.0", "a", profile="nope")
        assert response.status_code == 404
        assert response.json()["detail"]["code"] == "unknown_profile"
        assert "spoken" in response.json()["detail"]
        assert client.get("/runs", params={"profile": "nope"}).status_code == 404

    def test_bad_profile_id_is_rejected_before_any_lookup(self, client):
        assert client.get("/runs", params={"profile": "../etc"}).status_code == 422
        assert narrate(client, "Run 1: voltage now 5.0", "a", profile="Bad Id").status_code == 422


class TestNumberingPerProfile:
    def test_each_profile_counts_its_own_runs(self, client):
        assert narrate(client, "voltage now 5.0", "e1").json()["run_number"] == 1
        assert narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking").json()["run_number"] == 1
        assert narrate(client, "voltage now 5.2", "e2").json()["run_number"] == 2
        assert narrate(client, "set the oven to 200, crumb now 7", "b2", profile="baking").json()["run_number"] == 2

    def test_runs_are_listed_per_profile(self, client):
        narrate(client, "voltage now 5.0", "e1")
        narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking")
        assert [r["run_number"] for r in client.get("/runs").json()["runs"]] == [1]
        baking = client.get("/runs", params={"profile": "baking"}).json()
        assert baking["profile"] == "baking" and [r["profile"] for r in baking["runs"]] == ["baking"]

    def test_run_detail_and_diff_stay_inside_their_profile(self, client):
        narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking")
        narrate(client, "set the oven to 200, crumb now 7", "b2", profile="baking")
        assert client.get("/runs/1").status_code == 404  # electronics has no run 1
        assert client.get("/runs/1", params={"profile": "baking"}).status_code == 200
        diff = client.get("/diff", params={"a": 1, "b": 2, "profile": "baking"}).json()
        rows = {r["cells"]["attribute"]: r["cells"] for r in diff["view"]["data"]["notebook.diff"]["value"]["rows"]}
        assert rows["Crumb score"]["delta"] == 2
        assert rows["Crumb score"]["a"] == "5" and rows["Crumb score"]["b"] == "7"
        assert diff["profile"] == "baking"

    def test_a_clarification_belongs_to_the_run_in_its_profile(self, client):
        narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking")
        narrate(client, "set the oven to 200, crumb now 7, it's better now", "b2", profile="baking")
        answer = client.post("/narrations/2/clarify", json={
            "text": "better than run 1", "request_id": "c1", "captured_at": CAPTURED, "profile": "baking"})
        assert answer.status_code == 200 and answer.json()["better_than_run"] == 1
        assert client.get("/runs/2", params={"profile": "baking"}).json()["clarification"]["reference_run"] == 1

    def test_causal_uses_the_profiles_metric(self, client):
        narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking")
        narrate(client, "set the oven to 200, crumb now 7", "b2", profile="baking")
        body = client.get("/causal", params={"profile": "baking"}).json()
        assert body["found"] and body["metric"] == "crumb_score" and body["isolated"]

    def test_request_ids_are_idempotent_across_profiles(self, client):
        first = narrate(client, "set the oven to 180, crumb now 5", "same", profile="baking")
        again = narrate(client, "set the oven to 180, crumb now 5", "same", profile="baking")
        assert first.status_code == 201 and again.status_code == 200 and again.json()["duplicate"]
        assert again.json()["run_number"] == 1 and again.json()["profile"] == "baking"

    def test_the_profile_and_its_hash_are_stored_with_the_run(self, client):
        narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking")
        detail = client.get("/runs/1", params={"profile": "baking"}).json()
        assert detail["profile"] == "baking"
        assert detail["profile_hash"] == registry.get("baking").content_hash()

    def test_each_profile_checks_against_its_own_earlier_runs(self, client):
        # Electronics run 1 sets R1 high. A baking run must not see it, nor the other way round.
        narrate(client, "Run 1: Changed R1 to 4700 ohms, voltage now 5.0", "e1")
        body = narrate(client, "Run 2: Changed R1 to 1000 ohms, voltage now 4.2", "e2").json()
        assert body["has_conflict"]  # electronics: lower resistance, lower voltage
        baking = narrate(client, "set the oven to 180, crumb now 5", "b1", profile="baking").json()
        assert not baking["has_conflict"]


class TestSeed:
    def test_a_profile_without_a_demo_is_a_404(self, client):
        response = client.post("/demo/seed", params={"profile": "baking"})
        assert response.status_code == 404 and response.json()["detail"]["code"] == "no_demo"

    def test_electronics_seed_is_unchanged(self, client):
        body = client.post("/demo/seed").json()
        assert body["profile"] == "electronics" and body["seeded"] == list(range(1, 12))


class TestRejections:
    def test_a_refused_narration_is_remembered(self, tmp_path, profiles_dir):
        path = tmp_path / "rej.sqlite3"
        with TestClient(create_app(path)) as client:
            assert narrate(client, "okay um", "r1").status_code == 422
        rows = sqlite3.connect(path).execute(
            "select profile_id, request_id, narration_text, error_code from rejections").fetchall()
        assert rows == [("electronics", "r1", "okay um", "nothing_heard")]

    def test_a_repeated_request_id_is_stored_once(self, tmp_path, profiles_dir):
        path = tmp_path / "rej.sqlite3"
        with TestClient(create_app(path)) as client:
            narrate(client, "okay um", "r1")
            narrate(client, "okay um", "r1")
        assert sqlite3.connect(path).execute("select count(*) from rejections").fetchone() == (1,)

    def test_a_good_narration_leaves_no_rejection(self, tmp_path, profiles_dir):
        path = tmp_path / "rej.sqlite3"
        with TestClient(create_app(path)) as client:
            narrate(client, "voltage now 5.0", "ok")
        assert sqlite3.connect(path).execute("select count(*) from rejections").fetchone() == (0,)

    def test_long_text_is_cut_when_remembered(self, tmp_path, profiles_dir):
        path = tmp_path / "rej.sqlite3"
        with TestClient(create_app(path)) as client:
            narrate(client, "blah " * 600, "long")  # over the 1000 character limit
        text = sqlite3.connect(path).execute("select narration_text from rejections").fetchone()[0]
        assert len(text) <= 2000


class TestMigrationFromVersionOne:
    """A database written before profiles existed must open, keep its runs, and keep working."""

    def make_v1(self, path: Path) -> None:
        from notebook import service

        entry = service.build_entry("Run 1: Changed R1 to 4700 ohms, voltage now 5.0", 1)
        from capme.csp.validator import csp_to_json

        db = sqlite3.connect(path)
        db.executescript((MIGRATIONS / "0001_runs.sql").read_text())
        db.execute("create table schema_migrations (version integer primary key, name text not null, applied_at integer not null)")
        db.execute("insert into schema_migrations values (1, '0001_runs.sql', ?)", (int(time.time() * 1000),))
        db.execute("insert into runs values ('default', 1, 'old-1', ?, ?, ?, ?)",
                   (CAPTURED, entry.text, csp_to_json(entry.csp).decode(), CAPTURED))
        entry2 = service.build_entry("Run 2: made some changes, it's better now", 2)
        db.execute("insert into runs values ('default', 2, 'old-2', ?, ?, ?, ?)",
                   (CAPTURED, entry2.text, csp_to_json(entry2.csp).decode(), CAPTURED))
        db.execute("insert into clarifications values ('default', 2, 'old-c', 1, 'better than run 1', ?, ?)",
                   (CAPTURED, CAPTURED))
        db.commit()
        db.close()

    def test_old_rows_become_electronics_and_keep_everything(self, tmp_path, profiles_dir):
        path = tmp_path / "old.sqlite3"
        self.make_v1(path)
        with TestClient(create_app(path)) as client:
            runs = client.get("/runs").json()["runs"]
            assert [(r["run_number"], r["profile"]) for r in runs] == [(1, "electronics"), (2, "electronics")]
            detail = client.get("/runs/2").json()
            assert detail["clarification"]["reference_run"] == 1
            assert detail["profile_hash"] == ""  # not recorded before profiles
            assert client.get("/runs/1").json()["narration_text"].startswith("Run 1: Changed R1")

    def test_new_runs_continue_the_old_numbering(self, tmp_path, profiles_dir):
        path = tmp_path / "old.sqlite3"
        self.make_v1(path)
        with TestClient(create_app(path)) as client:
            body = narrate(client, "Changed R1 to 2200 ohms, voltage now 5.4", "new-1").json()
            assert body["run_number"] == 3
            assert client.get("/runs").json()["runs"][-1]["profile"] == "electronics"

    def test_the_migration_records_itself_and_is_idempotent(self, tmp_path, profiles_dir):
        path = tmp_path / "old.sqlite3"
        self.make_v1(path)
        for _ in range(2):
            with TestClient(create_app(path)):
                pass
        versions = sqlite3.connect(path).execute("select version from schema_migrations order by 1").fetchall()
        assert versions == [(1,), (2,), (3,), (4,)]
        assert sqlite3.connect(path).execute("select count(*) from runs").fetchone() == (2,)
        # every profile with runs got a default project whose id is the profile id
        assert sqlite3.connect(path).execute(
            "select project_id, profile_id, name from projects").fetchall() == [
            ("electronics", "electronics", "Electronics notebook")]
        assert sqlite3.connect(path).execute("pragma foreign_key_check").fetchall() == []
