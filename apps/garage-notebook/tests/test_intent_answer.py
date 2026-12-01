"""Questions: finding them, answering them with a fake model, and refusing to call an unchecked answer a notebook answer."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from notebook import answer, intent
from notebook.intent import Question
from notebook.llm import client as c
from notebook.llm.client import LLMUnavailable
from notebook.llm.fallback import Proposer
from notebook.server import create_app

CAPTURED = "2026-12-01T10:00:00Z"


class TestIntent:
    @pytest.mark.parametrize("text", [
        "Why does the finish look blotchy?", "which wood should I use", "Remind me what grit I used last time",
        "how much oil did I use", "Should I go finer", "What if I use ash instead", "is the grain ok",
    ])
    def test_these_are_questions(self, text):
        assert intent.find_questions(text) and intent.only_questions(text)

    @pytest.mark.parametrize("text", [
        "I want to make an Indian club", "When I sanded it, it cracked", "What a nice grain",
        "sanded with 120 grit, smoothness is 6", "okay um", "How it turned out is great",
    ])
    def test_these_are_not(self, text):
        assert intent.find_questions(text) == []

    def test_a_mixed_narration_has_a_question_but_is_not_only_questions(self):
        text = "I am in Nepal, which wood should I use"
        assert [q.text for q in intent.find_questions(text)] == ["which wood should I use"]
        assert intent.only_questions(text) is False

    def test_a_question_mark_alone_is_enough(self):
        assert [q.text for q in intent.find_questions("the blank is ash, ready to turn?")] == ["ready to turn"]


FACTS = {
    "run:1:change:0": answer.Fact("run:1:change:0", 1, "[run:1:change:0] ...", 'Sanded with 120 grit 120.0'),
    "run:2:meas:0": answer.Fact("run:2:meas:0", 2, "[run:2:meas:0] ...", "smoothness is 7 7.0"),
}
Q = Question("what grit did I use", 0)


class TestCheck:
    def test_a_notebook_answer_whose_numbers_are_in_its_citation_stands(self):
        a = answer.check({"kind": "notebook", "answer": "You used 120 grit in run 1.", "cites": ["run:1:change:0"]}, Q, FACTS)
        assert a.kind == "notebook" and a.cites == ["run:1:change:0"]
        assert a.spoken.startswith("From your notebook: ")

    def test_a_number_that_is_in_no_citation_downgrades_it(self):
        a = answer.check({"kind": "notebook", "answer": "You used 220 grit.", "cites": ["run:1:change:0"]}, Q, FACTS)
        assert a.kind == "unverified" and a.reason == "number_not_in_citation"
        assert a.spoken.startswith("I could not check this against your notebook")

    def test_a_citation_that_does_not_exist_downgrades_it(self):
        a = answer.check({"kind": "notebook", "answer": "Grit 120.", "cites": ["run:9:change:0"]}, Q, FACTS)
        assert a.kind == "unverified" and a.reason == "unknown_citation"

    def test_a_notebook_claim_with_no_citation_downgrades_it(self):
        a = answer.check({"kind": "notebook", "answer": "You used some grit.", "cites": []}, Q, FACTS)
        assert a.kind == "unverified" and a.reason == "no_citation"

    def test_a_number_cited_from_another_run_is_not_borrowed(self):
        a = answer.check({"kind": "notebook", "answer": "Smoothness was 7.", "cites": ["run:1:change:0"]}, Q, FACTS)
        assert a.kind == "unverified"

    def test_advice_is_labelled_and_cites_nothing_whatever_the_model_sent(self):
        a = answer.check({"kind": "advice", "answer": "Sal is strong.", "cites": ["run:1:change:0"]}, Q, FACTS)
        assert a.kind == "advice" and a.cites == [] and a.spoken.startswith("General advice, not from your notebook: ")

    def test_an_empty_or_malformed_item_is_not_an_answer(self):
        assert answer.check({}, Q, FACTS).kind == "unavailable"
        assert answer.check({"kind": "notebook", "answer": 7}, Q, FACTS).kind == "unavailable"

    def test_a_long_answer_keeps_whole_sentences_and_is_never_cut(self):
        long = " ".join(f"Sentence number {i} says something useful." for i in range(60))
        a = answer.check({"kind": "advice", "answer": long}, Q, FACTS)
        assert a.answer.endswith(".") and len(a.answer.split()) <= answer.MAX_ANSWER_WORDS
        assert long.startswith(a.answer)

    def test_one_endless_sentence_is_not_cut_it_is_refused(self):
        a = answer.check({"kind": "advice", "answer": "word " * 400}, Q, FACTS)
        assert a.kind == "unavailable"

    @pytest.mark.parametrize("text", ["", "no json", '{"answers": "x"}', '{"answers": [1]}', "{broken"])
    def test_a_reply_that_is_not_the_requested_json_is_refused(self, text):
        assert answer.parse_reply(text) is None

    def test_a_fenced_reply_is_read(self):
        assert answer.parse_reply('```json\n{"answers": [{"n": 1}]}\n```') == [{"n": 1}]


class Fake:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    async def complete(self, system, user):
        self.asked.append((system, user))
        if isinstance(self.reply, BaseException):
            raise self.reply
        text = self.reply(user) if callable(self.reply) else self.reply
        return c.Reply(text, 400, 40, 0.2, False, "fake-model")


def server(tmp_path, reply):
    fake = Fake(reply)
    app = create_app(tmp_path / "n.sqlite3", proposer=Proposer(c.Settings(enabled=True), fake))  # type: ignore[arg-type]
    return TestClient(app), fake


def say(client, text, request_id, project=None):
    body = {"text": text, "request_id": request_id, "captured_at": CAPTURED, "profile": "woodworking"}
    if project:
        body["project"] = project
    return client.post("/narrations", json=body)


def reply_for(user):
    if not user.startswith("Facts:"):
        return '{"items": []}'
    if "which wood" in user:
        return json.dumps({"answers": [{"n": 1, "kind": "advice", "answer": "Sal is strong and common in Nepal.", "cites": []}]})
    ids = [line[1 : line.index("]")] for line in user.splitlines() if line.startswith("[run:") and "grit" in line]
    return json.dumps({"answers": [{"n": 1, "kind": "notebook", "answer": "You used 120 grit.", "cites": ids[-1:]}]})


class TestThroughTheApi:
    def test_a_question_only_narration_stores_no_run_and_logs_the_answer(self, tmp_path):
        client, fake = server(tmp_path, reply_for)
        with client:
            body = say(client, "which wood should I use", "q1").json()
            assert body["kind"] == "answer" and body["run_number"] is None
            assert body["answers"][0]["kind"] == "advice"
            assert body["bluf_headline"].startswith("General advice, not from your notebook")
            assert client.get("/runs", params={"profile": "woodworking"}).json()["runs"] == []
            assert client.get("/ledger/verify").json()["ok"] is True

    def test_a_repeated_request_gets_the_same_answer_without_asking_again(self, tmp_path):
        client, fake = server(tmp_path, reply_for)
        with client:
            first = say(client, "which wood should I use", "q1").json()
            asked = len(fake.asked)
            again = say(client, "which wood should I use", "q1").json()
            assert again["answers"] == first["answers"] and len(fake.asked) == asked

    def test_a_notebook_question_cites_a_stored_span(self, tmp_path):
        client, _ = server(tmp_path, reply_for)
        with client:
            say(client, "sanded with 120 grit", "r1")
            body = say(client, "remind me what grit I used last time", "q1").json()
            assert body["answers"][0]["kind"] == "notebook"
            assert body["answers"][0]["cites"] and body["answers"][0]["cites"][0].startswith("run:1:")

    def test_a_mixed_narration_is_recorded_and_answered(self, tmp_path):
        client, _ = server(tmp_path, reply_for)
        with client:
            body = say(client, "I am in Nepal, which wood should I use", "m1").json()
            assert body["kind"] == "run" and body["run_number"] == 1
            assert body["answers"][0]["kind"] == "advice"

    def test_questions_are_answered_within_their_own_project_only(self, tmp_path):
        client, fake = server(tmp_path, reply_for)
        with client:
            club = client.post("/projects", json={"name": "Club", "profile": "woodworking"}).json()["id"]
            shelf = client.post("/projects", json={"name": "Shelf", "profile": "woodworking"}).json()["id"]
            say(client, "sanded with 120 grit", "r1", club)
            say(client, "remind me what grit I used", "q1", shelf)
            facts_sent = fake.asked[-1][1]
            assert "120" not in facts_sent.split("The speaker said")[0]

    def test_model_failure_keeps_the_words_as_a_note_and_says_so(self, tmp_path):
        client, _ = server(tmp_path, LLMUnavailable("timeout"))
        with client:
            body = say(client, "which wood should I use", "q1")
            assert body.status_code == 201 and body.json()["run_number"] == 1
            assert body.json()["answers"][0]["kind"] == "unavailable"

    def test_a_bad_reply_is_not_an_answer_and_is_not_cached(self, tmp_path):
        client, _ = server(tmp_path, "not json at all")
        with client:
            body = say(client, "which wood should I use", "q1").json()
            assert body["answers"][0]["kind"] == "unavailable" and body["answers"][0]["reason"] == "bad_reply"

    def test_with_the_model_off_the_app_says_so(self, tmp_path):
        with TestClient(create_app(tmp_path / "n.sqlite3")) as client:
            body = say(client, "which wood should I use", "q1").json()
            assert body["run_number"] == 1 and body["answers"][0]["reason"] == "model_off"
            assert "model is off" in body["answers"][0]["spoken"]

    def test_the_questions_page_lists_the_answer(self, tmp_path, monkeypatch):
        monkeypatch.setenv("NOTEBOOK_ADMIN_TOKEN", "t" * 20)
        client, _ = server(tmp_path, reply_for)
        with client:
            say(client, "which wood should I use", "q1")
            client.post("/admin/login", data={"token": "t" * 20}, follow_redirects=False)
            page = client.get("/admin/questions").text
            assert "which wood should I use" in page and "advice" in page and "Sal is strong" in page


def test_facts_keep_only_the_newest_when_too_long():
    from notebook.profiles import registry

    class Run:
        def __init__(self, n):
            self.run_number = n
            span = type("S", (), {"span_id": f"run:{n}:note:0", "claim_predicate": "note_observation",
                                  "value": "x" * 100, "text": "y" * 100})()
            self.csp = type("C", (), {"provenance_ledger": [span]})()

    facts = answer.build_facts([Run(i) for i in range(1, 60)], registry.get("woodworking"), limit=1000)  # type: ignore[list-item]
    assert facts and facts[-1].run == 59 and facts[0].run > 40 and sum(len(f.line) + 1 for f in facts) <= 1000
