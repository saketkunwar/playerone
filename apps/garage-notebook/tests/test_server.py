"""Endpoint tests. Each test uses its own temporary SQLite file."""

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

from notebook.server import create_app

CAPTURED = "2025-01-01T00:00:00Z"


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "notebook.sqlite3"


@pytest.fixture
def client(db_path):
    with TestClient(create_app(db_path)) as test_client:
        yield test_client


def narrate(client, text, request_id, **extra):
    return client.post(
        "/narrations",
        json={"text": text, "request_id": request_id, "captured_at": CAPTURED, **extra},
    )


class TestNarrations:
    def test_new_narration_is_created(self, client):
        response = narrate(client, "Run 1: voltage reads 5.0", "req-1")
        assert response.status_code == 201
        body = response.json()
        assert body["run_number"] == 1
        assert body["earcon"] == "CHIME_VERIFIED"
        assert body["user_id"] == "default"
        assert body["duplicate"] is False
        assert body["clarifying_question"] is None

    def test_repeated_request_id_returns_stored_result_and_adds_no_run(self, client):
        first = narrate(client, "Run 1: voltage reads 5.0", "req-1")
        again = narrate(client, "Run 1: voltage reads 5.0", "req-1")
        assert again.status_code == 200
        assert again.json()["duplicate"] is True
        assert again.json()["message_id"] == first.json()["message_id"]
        assert len(client.get("/runs").json()["runs"]) == 1

    def test_missing_run_number_gets_next_run(self, client):
        narrate(client, "Run 1: voltage reads 5.0", "req-1")
        response = narrate(client, "Changed R1 to 3300 ohms, voltage reads 5.4", "req-2")
        assert response.json()["run_number"] == 2

    def test_existing_run_number_is_a_conflict(self, client):
        narrate(client, "Run 3: voltage reads 5.0", "req-1")
        response = narrate(client, "Run 3: voltage reads 5.1", "req-2")
        assert response.status_code == 409
        assert response.json()["detail"]["code"] == "run_exists"

    @pytest.mark.parametrize(
        ("text", "code"),
        [("   ", "empty_narration"), ("Run 1: " + "x" * 1000, "narration_too_long"), ("Hello", "nothing_heard")],
    )
    def test_rejected_narrations_store_nothing(self, client, text, code):
        response = narrate(client, text, "req-1")
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == code
        assert response.json()["detail"]["spoken"]
        assert client.get("/runs").json()["runs"] == []

    def test_bad_request_id_is_rejected(self, client):
        assert narrate(client, "Run 1: voltage reads 5.0", "bad id!").status_code == 422

    def test_two_changes_run_raises_conflict(self, client):
        text = "Run 7: Swapped R1 for 3300 ohms and changed capacitor C1, voltage now 5.1."
        body = narrate(client, text, "req-7").json()
        assert body["earcon"] == "ALERT_CONFLICT"
        assert body["has_conflict"] is True
        assert "C1" in body["bluf_headline"] and "R1" in body["bluf_headline"]


class TestUserId:
    def test_client_sent_user_id_is_ignored(self, client, db_path):
        response = narrate(client, "Run 1: voltage reads 5.0", "req-1", user_id="someone-else")
        assert response.json()["user_id"] == "default"
        rows = sqlite3.connect(db_path).execute("SELECT DISTINCT user_id FROM runs").fetchall()
        assert rows == [("default",)]

    def test_every_response_carries_default_user_id(self, client):
        narrate(client, "Run 1: voltage reads 5.0", "req-1")
        narrate(client, "Run 2: Changed R1 to 3300 ohms, voltage reads 5.4", "req-2")
        assert client.get("/runs").json()["user_id"] == "default"
        assert client.get("/runs/1").json()["user_id"] == "default"
        assert client.get("/diff", params={"a": 1, "b": 2}).json()["user_id"] == "default"
        assert client.get("/causal").json()["user_id"] == "default"

    def test_stored_csp_has_no_user_id(self, client, db_path):
        narrate(client, "Run 1: voltage reads 5.0", "req-1")
        (csp_json,) = sqlite3.connect(db_path).execute("SELECT csp_json FROM runs").fetchone()
        assert "user_id" not in csp_json
        assert "user_id" not in json.dumps(client.get("/runs/1").json()["csp"])


class TestSeededDemo:
    def test_seed_loads_eleven_runs_and_is_repeatable(self, client):
        first = client.post("/demo/seed").json()
        assert first["seeded"] == list(range(1, 12))
        second = client.post("/demo/seed").json()
        assert second["seeded"] == []
        assert second["skipped"] == list(range(1, 12))
        assert len(client.get("/runs").json()["runs"]) == 11

    def test_runs_1_7_and_8_give_expected_earcons_and_headlines(self, client):
        client.post("/demo/seed")
        runs = {r["run_number"]: r for r in client.get("/runs").json()["runs"]}
        assert runs[1]["earcon"] == "CHIME_VERIFIED"
        assert runs[1]["bluf_headline"].startswith("Run 1 recorded.")
        assert runs[7]["earcon"] == "ALERT_CONFLICT"
        assert "Multiple changes" in runs[7]["bluf_headline"]
        assert runs[8]["earcon"] == "ALERT_CONFLICT"
        assert "better than which run?" in runs[8]["bluf_headline"]

    def test_run_detail_has_csp_and_narration(self, client):
        client.post("/demo/seed")
        detail = client.get("/runs/4").json()
        assert detail["narration_text"].startswith("Run 4")
        assert detail["csp"]["epistemic_summary"]["earcon_cue"] == "CHIME_VERIFIED"
        assert detail["changes"][0]["value"] == "1000.0"


class TestClarify:
    def test_ambiguous_run_returns_question_then_accepts_answer(self, client):
        client.post("/demo/seed")
        body = client.get("/runs/8").json()
        assert body["has_conflict"] is True
        answer = client.post(
            "/narrations/8/clarify",
            json={"text": "better than run 6", "request_id": "clar-1", "captured_at": CAPTURED},
        )
        assert answer.status_code == 200
        assert answer.json()["better_than_run"] == 6
        assert client.get("/runs/8").json()["clarification"]["reference_run"] == 6

    def test_ambiguous_narration_response_carries_clarifying_question(self, client):
        body = narrate(client, "Run 8: Made some changes, it's better now.", "req-8").json()
        assert body["clarifying_question"] == "better than which run?"

    def test_repeated_clarify_request_is_idempotent(self, client):
        client.post("/demo/seed")
        payload = {"text": "run 6", "request_id": "clar-1", "captured_at": CAPTURED}
        client.post("/narrations/8/clarify", json=payload)
        again = client.post("/narrations/8/clarify", json=payload)
        assert again.status_code == 200
        assert again.json()["duplicate"] is True

    def test_non_ambiguous_run_has_nothing_to_clarify(self, client):
        client.post("/demo/seed")
        response = client.post(
            "/narrations/2/clarify",
            json={"text": "run 1", "request_id": "clar-2", "captured_at": CAPTURED},
        )
        assert response.status_code == 409

    def test_unknown_run_and_unknown_reference(self, client):
        client.post("/demo/seed")
        missing_run = client.post(
            "/narrations/50/clarify",
            json={"text": "run 1", "request_id": "clar-3", "captured_at": CAPTURED},
        )
        assert missing_run.status_code == 404
        missing_ref = client.post(
            "/narrations/8/clarify",
            json={"text": "run 50", "request_id": "clar-4", "captured_at": CAPTURED},
        )
        assert missing_ref.status_code == 404
        no_number = client.post(
            "/narrations/8/clarify",
            json={"text": "the last one", "request_id": "clar-5", "captured_at": CAPTURED},
        )
        assert no_number.status_code == 422


class TestDiffAndCausal:
    def test_diff_shows_changed_values(self, client):
        client.post("/demo/seed")
        rows = {r["attribute"]: r for r in client.get("/diff", params={"a": 2, "b": 3}).json()["rows"]}
        assert rows["R1"]["a"] == "4700.0" and rows["R1"]["b"] == "2200.0"
        assert rows["voltage_v"]["delta"] == pytest.approx(0.2)

    def test_diff_and_run_404(self, client):
        assert client.get("/diff", params={"a": 1, "b": 2}).status_code == 404
        assert client.get("/runs/1").status_code == 404

    def test_causal_cites_run_numbers_and_span_ids(self, client):
        client.post("/demo/seed")
        body = client.get("/causal").json()
        assert body["found"] is True
        assert body["audit"]["derivation"] == "MULTI_HOP_INFERENCE"
        first = body["traces"][0]
        assert first["run_numbers"] == [1, 2]
        assert "run:2:change:0" in first["span_ids"]
        assert body["isolated"] is False
        assert body["set_aside"] == [11]
        assert "run 11 also improved" in body["answer"].lower()
        assert body["best_runs"] == [2, 3, 4]
        assert "runs 2, 3 and 4" in body["answer"].lower()
        assert "not isolated" in body["answer"].lower()
        assert body["audit"]["confidence"] == 0.3
        assert {"run:2:change:0", "run:3:change:0", "run:4:change:0"} <= set(body["audit"]["spans"])

    def test_causal_with_no_runs(self, client):
        body = client.get("/causal").json()
        assert body["found"] is False

    def test_causal_rejects_bad_metric(self, client):
        assert client.get("/causal", params={"metric": "x; DROP TABLE runs"}).status_code == 422


class TestPersistence:
    def test_runs_survive_reopening_the_app(self, db_path):
        with TestClient(create_app(db_path)) as first:
            narrate(first, "Run 1: voltage reads 5.0", "req-1")
        with TestClient(create_app(db_path)) as second:
            runs = second.get("/runs").json()["runs"]
            assert [r["run_number"] for r in runs] == [1]
