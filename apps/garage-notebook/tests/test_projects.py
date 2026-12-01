"""Projects: separate runs, numbering and checks per project, and the migration that introduced them."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notebook import eventlog, service
from notebook.server import create_app
from notebook.storage import slugify

CAPTURED = "2026-12-01T10:00:00Z"


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "n.sqlite3")) as c:
        yield c


def make(client, name, profile="woodworking"):
    response = client.post("/projects", json={"name": name, "profile": profile})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def say(client, text, request_id, project=None, **extra):
    body = {"text": text, "request_id": request_id, "captured_at": CAPTURED, **extra}
    if project:
        body["project"] = project
    return client.post("/narrations", json=body)


class TestSeparation:
    def test_two_projects_number_their_runs_separately(self, client):
        club, shelf = make(client, "Indian club"), make(client, "Bookshelf")
        assert say(client, "sanded with 120 grit", "a", club).json()["run_number"] == 1
        assert say(client, "sanded with 220 grit", "b", shelf).json()["run_number"] == 1
        assert say(client, "sanded with 150 grit", "c", club).json()["run_number"] == 2
        assert [r["run_number"] for r in client.get("/runs", params={"project": club}).json()["runs"]] == [1, 2]
        assert [r["run_number"] for r in client.get("/runs", params={"project": shelf}).json()["runs"]] == [1]

    def test_one_project_is_not_checked_against_another(self, client):
        # In one project this pair of runs is flagged: higher grit but a smoother surface got worse.
        club, shelf = make(client, "Indian club"), make(client, "Bookshelf")
        say(client, "sanded with 120 grit, smoothness is 6", "a", club)
        second = say(client, "sanded with 220 grit, smoothness is 4", "b", shelf).json()
        assert second["has_conflict"] is False
        together = make(client, "Together")
        say(client, "sanded with 120 grit, smoothness is 6", "c", together)
        assert say(client, "sanded with 220 grit, smoothness is 4", "d", together).json()["has_conflict"] is True

    def test_compare_and_cause_stay_inside_a_project(self, client):
        club, shelf = make(client, "Indian club"), make(client, "Bookshelf")
        for i, grit in enumerate((120, 150, 180)):
            say(client, f"sanded with {grit} grit, smoothness is {5 + i}", f"c{i}", club)
        say(client, "sanded with 80 grit, smoothness is 2", "s1", shelf)
        assert client.get("/diff", params={"a": 1, "b": 3, "project": club}).status_code == 200
        assert client.get("/diff", params={"a": 1, "b": 3, "project": shelf}).status_code == 404
        assert client.get("/causal", params={"project": shelf}).json()["found"] is False

    def test_an_unknown_project_is_a_404(self, client):
        response = say(client, "sanded with 120 grit", "x", "nope")
        assert response.status_code == 404 and response.json()["detail"]["code"] == "unknown_project"


class TestOlderClients:
    def test_a_request_with_no_project_uses_the_profiles_default_project(self, client):
        body = say(client, "Run 1: voltage reads 5.0", "a").json()
        assert body["project"] == "electronics" and body["run_number"] == 1
        assert [p["id"] for p in client.get("/projects").json()["projects"]] == ["electronics"]


class TestProjectApi:
    def test_ids_are_unique_and_never_a_profile_id(self, client):
        assert make(client, "Woodworking") == "woodworking-2"
        assert make(client, "Indian club") == "indian-club"
        assert make(client, "Indian club") == "indian-club-2"
        assert make(client, "***") == "project"

    def test_rename_and_archive(self, client):
        club = make(client, "Indian club")
        assert client.patch(f"/projects/{club}", json={"name": "Club v2"}).json()["name"] == "Club v2"
        assert client.patch(f"/projects/{club}", json={"archived": True}).json()["archived"] is True
        assert club not in [p["id"] for p in client.get("/projects").json()["projects"]]
        assert club in [p["id"] for p in client.get("/projects", params={"archived": "true"}).json()["projects"]]
        assert client.patch("/projects/nope", json={"name": "x"}).status_code == 404

    def test_listing_counts_runs_conflicts_and_sessions(self, client):
        club = make(client, "Indian club")
        say(client, "sanded with 120 grit, smoothness is 6", "a", club)
        listed = next(p for p in client.get("/projects").json()["projects"] if p["id"] == club)
        assert (listed["runs"], listed["conflicts"], listed["sessions"]) == (1, 0, 1)

    def test_a_project_name_is_required_and_bounded(self, client):
        assert client.post("/projects", json={"name": "", "profile": "woodworking"}).status_code == 422
        assert client.post("/projects", json={"name": "x" * 61, "profile": "woodworking"}).status_code == 422
        assert client.post("/projects", json={"name": "a", "profile": "nope"}).status_code == 404

    def test_the_event_log_stays_intact_and_records_project_changes(self, client):
        club = make(client, "Indian club")
        say(client, "sanded with 120 grit", "a", club)
        client.patch(f"/projects/{club}", json={"name": "Club v2"})
        report = client.get("/ledger/verify").json()
        assert report["ok"] and report["problems"] == []
        kinds = {row[0] for row in sqlite3.connect(client.app.state.db_path).execute("SELECT kind FROM events")}
        assert {"project_created", "project_updated", "run_stored"} <= kinds


class TestSessions:
    @staticmethod
    def stored(number, when):
        return type("R", (), {"run_number": number, "captured_at": when.isoformat()})()

    def test_a_gap_over_three_hours_starts_a_new_session(self):
        t = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
        runs = [self.stored(1, t), self.stored(2, t + timedelta(hours=2, minutes=59)),
                self.stored(3, t + timedelta(hours=6)), self.stored(4, t + timedelta(days=2))]
        assert service.sessions(runs) == {1: 1, 2: 1, 3: 2, 4: 3}  # type: ignore[arg-type]

    def test_an_unreadable_time_does_not_break_it(self):
        assert service.sessions([self.stored(1, datetime(2026, 1, 1, tzinfo=UTC))]) == {1: 1}  # type: ignore[arg-type]


def test_slugify():
    assert slugify("Indian club #2") == "indian-club-2"
    assert slugify("  ") == "project"
    assert slugify("2nd try")[0].isalpha()


class TestMigration:
    """The step from version 3: existing runs keep their numbers, event subjects and hashes."""

    def test_existing_runs_move_into_default_projects_and_the_chain_verifies(self, tmp_path):
        path = tmp_path / "old.sqlite3"
        with TestClient(create_app(path)) as c:
            say(c, "Run 1: voltage reads 5.0", "e1")
            say(c, "sanded with 120 grit", "w1", profile="woodworking")
        # Downgrade the live file to the v3 layout (no project_id, no projects) and migrate it again.
        db = sqlite3.connect(path)
        db.executescript(
            """
            ALTER TABLE runs RENAME TO runs_new;
            CREATE TABLE runs (user_id TEXT NOT NULL, profile_id TEXT NOT NULL DEFAULT 'electronics',
                run_number INTEGER NOT NULL, request_id TEXT NOT NULL, captured_at TEXT NOT NULL,
                narration_text TEXT NOT NULL, csp_json TEXT NOT NULL, stored_at TEXT NOT NULL,
                profile_hash TEXT NOT NULL DEFAULT '', PRIMARY KEY (user_id, profile_id, run_number),
                UNIQUE (user_id, request_id));
            INSERT INTO runs SELECT user_id, profile_id, run_number, request_id, captured_at, narration_text,
                csp_json, stored_at, profile_hash FROM runs_new;
            DROP TABLE runs_new;
            DROP TABLE clarifications;
            CREATE TABLE clarifications (user_id TEXT NOT NULL, profile_id TEXT NOT NULL DEFAULT 'electronics',
                run_number INTEGER NOT NULL, request_id TEXT NOT NULL, reference_run INTEGER NOT NULL,
                answer_text TEXT NOT NULL, captured_at TEXT NOT NULL, stored_at TEXT NOT NULL,
                PRIMARY KEY (user_id, profile_id, run_number), UNIQUE (user_id, request_id));
            DROP TABLE projects;
            DELETE FROM schema_migrations WHERE version = 4;
            """
        )
        db.commit()
        db.close()
        before = eventlog.verify_database(path)
        assert before.ok, before.problems
        with TestClient(create_app(path)) as c:
            projects = {p["id"]: p for p in c.get("/projects").json()["projects"]}
            assert set(projects) == {"electronics", "woodworking"}
            assert projects["woodworking"]["name"] == "Woodworking notebook" and projects["woodworking"]["runs"] == 1
            assert c.get("/runs/1", params={"profile": "electronics"}).status_code == 200
            assert c.get("/ledger/verify").json()["ok"] is True
        after = eventlog.verify_database(path)
        assert after.ok and after.runs_checked == 2 and after.head_hash == before.head_hash
