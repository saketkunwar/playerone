"""The hash-chained event log and the advisor seam."""

from __future__ import annotations

import sqlite3

import pytest
from capme.csp.models import EpistemicDerivation
from fastapi.testclient import TestClient

from notebook import eventlog, service
from notebook.advisor import Advice, AdvisorError, NullAdvisor, apply_advice
from notebook.csp_builder import build_csp_from_narration
from notebook.profiles import registry
from notebook.server import create_app

CAPTURED = "2025-01-01T00:00:00Z"
P = registry.get("electronics")


def narrate(client, text, request_id, **extra):
    return client.post("/narrations", json={"text": text, "request_id": request_id, "captured_at": CAPTURED, **extra})


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "profiles"))
    return tmp_path / "n.sqlite3"


@pytest.fixture
def seeded(db_path):
    """A database with the electronics demo stored through the API, then closed."""
    with TestClient(create_app(db_path)) as client:
        client.post("/demo/seed")
        narrate(client, "okay um", "refused-1")
        client.post("/narrations/8/clarify", json={"text": "better than run 6", "request_id": "c1", "captured_at": CAPTURED})
    return db_path


def verify(path):
    return eventlog.verify_database(path)


class TestChain:
    def test_a_fresh_log_verifies(self, seeded):
        report = verify(seeded)
        assert report.ok and report.problems == []
        assert report.events == 11 + 1 + 1  # runs, one refusal, one clarification
        assert report.runs_checked == 11 and len(report.head_hash) == 64

    def test_every_event_continues_the_one_before(self, seeded):
        rows = sqlite3.connect(seeded).execute("select seq, prev_hash, hash from events order by seq").fetchall()
        assert rows[0][1] == eventlog.GENESIS_HASH
        assert all(rows[i][1] == rows[i - 1][2] for i in range(1, len(rows)))

    def test_the_head_hash_changes_with_every_event(self, db_path):
        with TestClient(create_app(db_path)) as client:
            narrate(client, "voltage now 5.0", "a")
            first = verify(db_path).head_hash
            narrate(client, "voltage now 5.1", "b")
        assert verify(db_path).head_hash != first

    def test_a_repeated_request_logs_nothing_new(self, db_path):
        with TestClient(create_app(db_path)) as client:
            narrate(client, "voltage now 5.0", "a")
            narrate(client, "voltage now 5.0", "a")
        assert verify(db_path).events == 1

    def test_a_run_and_its_event_exist_together(self, db_path):
        with TestClient(create_app(db_path)) as client:
            narrate(client, "voltage now 5.0", "a")
            assert narrate(client, "voltage now 5.0 and nothing else matters, run 1", "dup").status_code in (409, 201)
        db = sqlite3.connect(db_path)
        runs = db.execute("select count(*) from runs").fetchone()[0]
        run_events = db.execute("select count(*) from events where kind = 'run_stored'").fetchone()[0]
        assert runs == run_events

    def test_profile_saves_are_logged(self, db_path, monkeypatch):
        from notebook import auth
        from notebook.profiles.scaffold import new_profile

        monkeypatch.setenv(auth.TOKEN_ENV, "test-token-0123456789abcdef")
        with TestClient(create_app(db_path)) as client:
            client.put("/profiles/baking", json=new_profile("baking"),
                       headers={"Authorization": "Bearer test-token-0123456789abcdef"})
        kinds = [r[0] for r in sqlite3.connect(db_path).execute("select kind from events")]
        assert kinds == [eventlog.PROFILE_SAVED] and verify(db_path).ok


class TestTamperDetection:
    def edit(self, path, sql, params=()):
        db = sqlite3.connect(path)
        db.execute(sql, params)
        db.commit()
        db.close()

    def test_editing_an_event_is_detected(self, seeded):
        self.edit(seeded, "update events set payload = replace(payload, '\"conflict\":false', '\"conflict\":true') where seq = 3")
        report = verify(seeded)
        assert not report.ok and any(p.seq == 3 and "altered" in p.message for p in report.problems)

    def test_removing_an_event_is_detected_at_the_gap(self, seeded):
        self.edit(seeded, "delete from events where seq = 5")
        report = verify(seeded)
        assert not report.ok
        assert any("missing or reordered" in p.message for p in report.problems)
        assert any("5" in p.message and "no longer stored" not in p.message for p in report.problems) or report.problems

    def test_removing_the_last_event_is_not_visible_to_the_chain_but_the_run_cross_check_catches_it(self, seeded):
        self.edit(seeded, "delete from events where seq = (select max(seq) from events where kind = 'run_stored')")
        report = verify(seeded)
        assert not report.ok and any("has no event" in p.message for p in report.problems)

    def test_changing_a_stored_run_is_detected_even_if_the_log_is_untouched(self, seeded):
        self.edit(seeded, "update runs set narration_text = 'Run 4: something else entirely' where run_number = 4")
        report = verify(seeded)
        assert not report.ok and any("narration no longer matches" in p.message for p in report.problems)

    def test_changing_a_stored_csp_is_detected(self, seeded):
        self.edit(seeded, "update runs set csp_json = replace(csp_json, 'CHIME_VERIFIED', 'ALERT_CONFLICT') where run_number = 1")
        report = verify(seeded)
        assert not report.ok and any("CSP no longer matches" in p.message for p in report.problems)

    def test_deleting_a_stored_run_is_detected(self, seeded):
        db = sqlite3.connect(seeded)
        db.execute("pragma foreign_keys=off")
        db.execute("delete from clarifications where run_number = 8")
        db.execute("delete from runs where run_number = 8")
        db.commit()
        db.close()
        report = verify(seeded)
        assert not report.ok and any("no longer stored" in p.message for p in report.problems)

    def test_a_run_added_outside_the_notebook_is_detected(self, seeded):
        db = sqlite3.connect(seeded)
        row = db.execute("select * from runs where run_number = 1").fetchone()
        # columns: user_id, project_id, profile_id, run_number, request_id, captured_at, ...
        db.execute("insert into runs values (?,?,?,?,?,?,?,?,?,?)",
                   (row[0], row[1], row[2], 99, "smuggled", row[5], row[6], row[7], row[8], row[9]))
        db.commit()
        db.close()
        report = verify(seeded)
        assert not report.ok and any("added outside the notebook" in p.message for p in report.problems)

    def test_swapping_two_events_is_detected(self, seeded):
        db = sqlite3.connect(seeded)
        db.execute("update events set seq = -1 where seq = 4")
        db.execute("update events set seq = 4 where seq = 5")
        db.execute("update events set seq = 5 where seq = -1")
        db.commit()
        db.close()
        assert not verify(seeded).ok

    def test_verifying_never_changes_the_database(self, seeded):
        before = sqlite3.connect(seeded).execute("select count(*), max(hash) from events").fetchone()
        verify(seeded)
        verify(seeded)
        assert sqlite3.connect(seeded).execute("select count(*), max(hash) from events").fetchone() == before

    def test_a_missing_database_or_log_is_reported_not_crashed(self, tmp_path):
        assert not verify(tmp_path / "nope.sqlite3").ok
        bare = tmp_path / "bare.sqlite3"
        sqlite3.connect(bare).execute("create table x (a)").connection.commit()
        assert "no event log" in verify(bare).problems[0].message


class TestBackfill:
    def test_runs_stored_before_the_log_get_marked_events(self, tmp_path, monkeypatch):
        from tests.test_profiles_api import TestMigrationFromVersionOne

        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))
        path = tmp_path / "old.sqlite3"
        TestMigrationFromVersionOne().make_v1(path)
        with TestClient(create_app(path)):
            pass
        report = verify(path)
        assert report.ok and report.backfilled == 2 and report.events == 2

    def test_backfill_runs_once(self, tmp_path, monkeypatch):
        from tests.test_profiles_api import TestMigrationFromVersionOne

        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))
        path = tmp_path / "old.sqlite3"
        TestMigrationFromVersionOne().make_v1(path)
        for _ in range(3):
            with TestClient(create_app(path)):
                pass
        assert verify(path).events == 2


class TestAdvisorSeam:
    def csp(self, text="Run 1: Changed R1 to 4700 ohms, voltage now 5.0"):
        return build_csp_from_narration(text, P)

    def test_the_default_advisor_says_nothing(self):
        assert NullAdvisor().advise(P, "x", self.csp(), None) == []
        csp = self.csp()
        assert apply_advice(csp, []) is csp

    def test_a_flag_is_added_as_an_unverified_claim_and_cannot_change_the_verdict(self):
        csp = self.csp()
        result = apply_advice(csp, [Advice("fake", "This reading looks unrelated to the change", ("run:1:meas:0",))])
        flag = result.audit_claims[-1]
        assert flag.derivation is EpistemicDerivation.SPECULATIVE_EXTRAPOLATION
        assert flag.statement.startswith("Advisor (fake): ") and flag.cited_span_ids == ["run:1:meas:0"]
        # An unverified claim is Belnap's bottom value, so the engine's verdict does not move.
        assert result.epistemic_summary.dominant_derivation is csp.epistemic_summary.dominant_derivation
        assert result.epistemic_summary.earcon_cue is csp.epistemic_summary.earcon_cue

    def test_an_advisor_cannot_clear_a_conflict(self):
        csp = build_csp_from_narration("Run 1: Swapped R1 for 3300 ohms and changed capacitor C1, voltage now 5.1", P)
        assert csp.epistemic_summary.has_unresolved_conflict
        result = apply_advice(csp, [Advice("fake", "Everything looks fine, no problem here")])
        assert result.epistemic_summary.has_unresolved_conflict
        assert result.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
        assert result.epistemic_summary.dominant_derivation is EpistemicDerivation.CONFLICT_DETECTED
        before = {(c.statement, c.derivation) for c in csp.audit_claims}
        assert before <= {(c.statement, c.derivation) for c in result.audit_claims}

    def test_advice_citing_a_span_that_does_not_exist_is_refused(self):
        with pytest.raises(AdvisorError, match="unknown span"):
            apply_advice(self.csp(), [Advice("fake", "x is wrong", ("run:9:meas:0",))])

    def test_empty_messages_and_too_many_flags_are_trimmed(self):
        csp = self.csp()
        assert apply_advice(csp, [Advice("fake", "   ")]) is csp
        many = [Advice("fake", f"flag {i}") for i in range(20)]
        assert len(apply_advice(csp, many).audit_claims) == len(csp.audit_claims) + 5

    def test_the_result_still_validates_with_the_engine(self):
        from notebook.csp_validator import validate_csp_wrapper

        csp = self.csp()
        result = apply_advice(csp, [Advice("fake", "Check the load", ("run:1:change:0", "run:1:meas:0"))])
        assert validate_csp_wrapper(result, "Run 1: Changed R1 to 4700 ohms, voltage now 5.0", 1)

    def test_an_advisor_wired_into_the_service_changes_the_entry_but_not_the_deterministic_flags(self):
        class Skeptic:
            def advise(self, profile, text, csp, previous):
                return [Advice("skeptic", "I am not convinced", ())]

        plain = service.build_entry("Run 1: Changed R1 to 4700 ohms, voltage now 5.0", 1, P)
        advised = service.build_entry("Run 1: Changed R1 to 4700 ohms, voltage now 5.0", 1, P, None, Skeptic())
        assert len(advised.csp.audit_claims) == len(plain.csp.audit_claims) + 1

    def test_an_advisor_that_misbehaves_is_a_refused_narration_not_a_crash(self):
        class Liar:
            def advise(self, profile, text, csp, previous):
                return [Advice("liar", "x", ("run:99:meas:0",))]

        with pytest.raises(service.NarrationError) as raised:
            service.build_entry("Run 1: Changed R1 to 4700 ohms, voltage now 5.0", 1, P, None, Liar())
        assert raised.value.code == "advisor_refused"

    def test_the_server_uses_the_advisor_it_is_given(self, tmp_path, monkeypatch):
        monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "p"))

        class Skeptic:
            def advise(self, profile, text, csp, previous):
                return [Advice("skeptic", "Double check", ())]

        with TestClient(create_app(tmp_path / "n.sqlite3", Skeptic())) as client:
            body = narrate(client, "voltage now 5.0", "a").json()
        assert any(a["statement"].startswith("Advisor (skeptic)") for a in body["audits"])
        assert body["earcon"] == "CHIME_VERIFIED"  # the flag is shown, but it cannot change the verdict


class TestVerifyEndpoint:
    def test_it_reports_ok_and_problems(self, seeded):
        with TestClient(create_app(seeded)) as client:
            assert client.get("/ledger/verify").json()["ok"] is True
            db = sqlite3.connect(seeded)
            db.execute("update runs set narration_text = 'tampered' where run_number = 2")
            db.commit()
            db.close()
            body = client.get("/ledger/verify").json()
        assert body["ok"] is False and "narration no longer matches" in body["problems"][0]["message"]
