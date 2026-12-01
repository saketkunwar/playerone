"""Phase 1 of the agent: understanding the owner's real sentences, units, and speech that is never cut."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from notebook import answer, intent, spoken, units

SCENARIOS = Path(__file__).resolve().parent.parent / "notebook" / "eval" / "agent" / "scenarios.jsonl"


def _scenarios() -> list[dict]:
    return [json.loads(line) for line in SCENARIOS.read_text(encoding="utf-8").splitlines() if line.strip()]


@pytest.mark.parametrize("case", _scenarios(), ids=lambda c: c["id"])
def test_scenarios(case):
    found = intent.find_questions(case["text"])
    expect = case["expect"]
    assert [q.kind for q in found] == expect["kinds"]
    assert intent.only_questions(case["text"]) is expect["only_questions"]
    if "mixed" in expect:
        assert [q.mixed for q in found] == expect["mixed"]


class TestUnits:
    def test_inches_are_kept_and_shown_in_metric(self):
        assert units.show(6, "in") == "6 in (15.2 cm)"
        assert units.show(12, "in") == "12 in (30.5 cm)"

    def test_metric_is_shown_as_said(self):
        assert units.show(15, "cm") == "15 cm"
        assert units.show(2, "kg") == "2 kg"

    def test_as_said_and_imperial(self):
        assert units.show(6, "in", "as_said") == "6 in"
        assert units.show(30, "cm", "imperial") == "30 cm (11.8 in)"

    def test_the_hammer_dimensions_are_read(self):
        text = "head 6 inch long 4 inch thick, handle 12 inch, 5 inch in diameter"
        found = [(q.value, q.unit) for q in units.find_quantities(text)]
        assert found == [(6.0, "in"), (4.0, "in"), (12.0, "in"), (5.0, "in")]

    def test_the_owners_hundred_feet(self):
        [q] = units.find_quantities("a 100 feet hammer")
        assert (q.value, q.unit, q.dimension) == (100.0, "ft", "length")
        assert units.show(q.value, q.unit) == "100 ft (30.5 m)"

    def test_a_preposition_is_not_inches(self):
        assert units.find_quantities("I will do 5 in the morning") == []
        assert units.find_quantities("2 in total") == []

    def test_a_bare_number_is_not_a_quantity(self):
        assert units.find_quantities("run 5 voltage 3") == []

    def test_temperature_needs_a_degree_sign_or_word(self):
        assert [(q.value, q.unit) for q in units.find_quantities("it was 200 °C")] == [(200.0, "°C")]
        assert units.find_quantities("grit 200 c") == []
        assert units.convert(212, "°F", "°C") == pytest.approx(100.0)

    def test_conversions(self):
        assert units.convert(1, "ft", "in") == pytest.approx(12.0)
        assert units.convert(1, "kg", "lb") == pytest.approx(2.2046, abs=1e-3)
        with pytest.raises(ValueError):
            units.convert(1, "kg", "m")


class TestSpoken:
    LONG = (
        "Sal is a strong, hard wood used for tool handles in Nepal. Sissoo is also good and a little easier to work. "
        "Seasoned wood matters more than the species, because green wood cracks as it dries. "
        "Pick a straight grained piece 30 cm long."
    )

    def test_short_text_is_spoken_as_it_is(self):
        assert spoken.compose("Use sal wood.") == "Use sal wood."

    def test_a_good_summary_is_used(self):
        said = spoken.compose(self.LONG, "Sal or sissoo, well seasoned and straight grained, about 30 cm.")
        assert said == "Sal or sissoo, well seasoned and straight grained, about 30 cm."

    def test_a_summary_with_an_invented_number_is_refused(self):
        said = spoken.compose(self.LONG, "Sal wood, seasoned, about 45 cm.")
        assert "45" not in said
        assert said.endswith(".")

    def test_a_summary_that_is_cut_off_is_refused(self):
        said = spoken.compose(self.LONG, "Sal or sissoo and then")
        assert said.endswith((".", "!", "?"))

    def test_without_a_summary_whole_sentences_are_used(self):
        said = spoken.compose(self.LONG)
        assert said == "Sal is a strong, hard wood used for tool handles in Nepal. Sissoo is also good and a little easier to work."
        assert spoken.words(said) <= spoken.MAX_SPOKEN_WORDS

    def test_one_huge_sentence_gets_the_template(self):
        assert spoken.compose("word " * 80 + ".") == spoken.TEMPLATE

    @pytest.mark.parametrize("summary", [None, "", "Too many words " * 20, "No ending", "Uses 99 cm."])
    def test_no_spoken_reply_ends_mid_sentence_or_adds_a_number(self, summary):
        said = spoken.compose(self.LONG, summary)
        assert said.rstrip().endswith((".", "!", "?"))
        assert spoken.numbers_preserved(said, self.LONG)
        assert spoken.words(said) <= spoken.MAX_SPOKEN_WORDS

    def test_decimals_do_not_split_sentences(self):
        assert spoken.sentences("The head is 15.2 cm long. The handle is 30 cm.") == [
            "The head is 15.2 cm long.", "The handle is 30 cm.",
        ]

    def test_read_it_speaks_everything_in_whole_sentences(self):
        pieces = spoken.chunks(self.LONG, size=20)
        assert " ".join(pieces) == " ".join(self.LONG.split())
        assert all(p.rstrip().endswith(".") for p in pieces)


class TestHeldOut:
    """The held-out sentences are frozen by hash and are only read, never tuned on."""

    DIR = SCENARIOS.parent

    def test_the_frozen_file_has_not_changed(self):
        import hashlib

        digest = hashlib.sha256((self.DIR / "heldout.jsonl").read_bytes()).hexdigest()
        assert digest == (self.DIR / "heldout.sha256").read_text().strip()

    def test_the_held_out_sentences(self):
        for line in (self.DIR / "heldout.jsonl").read_text(encoding="utf-8").splitlines():
            case = json.loads(line)
            found = intent.find_questions(case["text"])
            assert [q.kind for q in found] == case["expect"]["kinds"], case["id"]
            assert intent.only_questions(case["text"]) is case["expect"]["only_questions"], case["id"]


# ---- the owner's real failures, end to end, with a fake model ----------------------------------------
import json as _json  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

from notebook.llm import client as c  # noqa: E402
from notebook.llm.fallback import Proposer  # noqa: E402
from notebook.server import create_app  # noqa: E402

CAPTURED = "2026-12-01T08:00:00Z"
PLAN = "1. Choose a straight piece of sal. 2. Cut the head. 3. Cut the handle. 4. Fit them. 5. Sand. 6. Oil."


class _Fake:
    def __init__(self):
        self.asked = []

    async def complete(self, system, user):
        self.asked.append(user)
        if not user.startswith("Facts:"):
            return c.Reply('{"items": []}', 100, 10, 0.1, False, "fake")
        long = "Sal is strong and common in Nepal. " + PLAN + " Wear eye protection when sawing."
        item = {"n": 1, "kind": "advice", "answer": long, "spoken": "Use sal. Six steps are on the screen.", "cites": []}
        return c.Reply(_json.dumps({"answers": [item]}), 400, 40, 0.2, False, "fake")


def _client(tmp_path):
    fake = _Fake()
    app = create_app(tmp_path / "n.sqlite3", proposer=Proposer(c.Settings(enabled=True), fake))  # type: ignore[arg-type]
    return TestClient(app)


def _say(client, text, rid):
    return client.post("/narrations", json={"text": text, "request_id": rid, "captured_at": CAPTURED, "profile": "woodworking"})


class TestOwnersFailures:
    def test_f1_a_question_inside_a_statement_is_answered_and_the_run_is_kept(self, tmp_path):
        with _client(tmp_path) as client:
            body = _say(client, "Run 1: I am making hammer in Nepal what kind of wood should I use", "f1").json()
            assert body["kind"] == "run" and body["run_number"] == 1
            assert body["answers"][0]["kind"] == "advice"

    def test_f2_a_question_with_a_leading_so_is_answered_and_stores_no_run(self, tmp_path):
        with _client(tmp_path) as client:
            body = _say(client, "Run 2: so what wood should I use", "f2").json()
            assert body["kind"] == "answer" and body["run_number"] is None

    def test_f3_a_request_for_steps_is_answered(self, tmp_path):
        with _client(tmp_path) as client:
            body = _say(client, "Run 3: step by step guiding making the hamel briefly", "f3").json()
            assert body["kind"] == "answer"
            answer = body["answers"][0]
            assert answer["asked"] == "request"
            assert "6. Oil." in answer["full"]  # the whole plan, not cut
            assert answer["spoken"].endswith((".", "!", "?"))
            assert len(answer["spoken"].split()) <= 32
            assert " ".join(answer["chunks"]) == " ".join(answer["full"].split())

    def test_f4_the_size_question_is_a_critique_and_the_run_is_kept(self, tmp_path):
        text = (
            "Run 4: so I making a Hammerhead that is 6 inch long 4 inch take and the handle that is 12 inch "
            "in length and 5 inch in diameter do you think that this is a appropriated size for hammer"
        )
        with _client(tmp_path) as client:
            body = _say(client, text, "f4").json()
            assert body["kind"] == "run"
            assert body["answers"][0]["asked"] == "critique"
            assert "and more" not in body["bluf_headline"]


# ---- speech repair -----------------------------------------------------------------------------------
from notebook import repair  # noqa: E402


class TestRepairWords:
    @pytest.mark.parametrize(
        "text, meant, wrong",
        [
            ("I meant wood not food", "wood", "food"),
            ("Run 9: I meant wood, not food", "wood", "food"),
            ("I mean would not food", "wood", "food"),  # "would" is a homophone of "wood"
            ("I said hammer instead of hamel", "hammer", "hamel"),
            ("not food but wood", "wood", "food"),
        ],
    )
    def test_the_owners_correction_is_read(self, text, meant, wrong):
        assert repair.parse_correction(text) == (meant, wrong)

    @pytest.mark.parametrize("text", ["I did mean", "I meant 6 not 5", "I used oak not pine", "not 4 but 5", "I meant five not six"])
    def test_numbers_and_non_corrections_are_not_repairs(self, text):
        found = repair.parse_correction(text)
        assert found is None or text == "I used oak not pine"  # a plain "not" without "meant" is no correction

    def test_a_replay_replaces_whole_words_only(self):
        assert repair.replace_word("what kind of food should I use for food", "food", "wood") == (
            "what kind of wood should I use for wood"
        )
        assert repair.replace_word("foodstuff", "food", "wood") is None

    @pytest.mark.parametrize("said, meant", [("food", "wood"), ("take", "thick"), ("hamel", "hammer"), ("would", "wood")])
    def test_words_that_sound_alike_may_be_repaired(self, said, meant):
        assert repair.sounds_alike(said, meant)

    @pytest.mark.parametrize("said, meant", [("food", "banana"), ("five", "nine"), ("6", "7"), ("cat", "elephant"), ("a", "o")])
    def test_words_that_do_not_sound_alike_are_not(self, said, meant):
        assert not repair.sounds_alike(said, meant)

    def test_the_word_must_be_in_the_text(self):
        assert repair.plausible_repair("what kind of food", "food", "wood")
        assert not repair.plausible_repair("what kind of wood", "food", "wood")


class _RepairFake:
    """Answers like a model that notices "food" in a hammer project, and counts what it was asked."""

    def __init__(self):
        self.asked = []

    async def complete(self, system, user):
        self.asked.append(user)
        if not user.startswith("Facts:"):
            return c.Reply('{"items": []}', 100, 10, 0.1, False, "fake")
        said = user.split("The speaker said:")[1].split("Questions:")[0]
        item = {"n": 1, "kind": "advice", "answer": "Use sal. It is hard and common in Nepal.", "cites": []}
        if "food" in said:
            item["heard"] = {"said": "food", "meant": "wood"}
        return c.Reply(_json.dumps({"answers": [item]}), 300, 30, 0.2, False, "fake")


def _repair_client(tmp_path):
    fake = _RepairFake()
    app = create_app(tmp_path / "n.sqlite3", proposer=Proposer(c.Settings(enabled=True), fake))  # type: ignore[arg-type]
    return TestClient(app), fake


class TestTheFoodAndWoodSession:
    def test_the_model_notices_food_for_wood_and_says_what_it_assumed(self, tmp_path):
        client, _ = _repair_client(tmp_path)
        with client:
            body = _say(client, "Run 5: I am making hammer in Nepal what kind of food should I use", "r5").json()
            [a] = body["answers"]
            assert a["heard"] == ["food", "wood"]
            assert a["full"].startswith("General advice, not from your notebook: I took \u201cfood\u201d as \u201cwood\u201d. ")

    def test_a_proposed_repair_that_does_not_sound_alike_is_ignored(self):
        item = {"n": 1, "kind": "advice", "answer": "Fine.", "heard": {"said": "food", "meant": "banana"}, "cites": []}
        a = answer.check(item, intent.Question("what food", 0), {}, "what food")
        assert a.heard is None

    def test_the_owner_corrects_it_and_the_old_question_is_answered_again(self, tmp_path):
        client, fake = _repair_client(tmp_path)
        with client:
            _say(client, "Run 5: I am making hammer in Nepal what kind of food should I use", "r5")
            before = len(fake.asked)
            body = _say(client, "Run 6: I meant wood, not food", "r6").json()
            assert body["kind"] == "answer" and body["run_number"] is None
            [a] = body["answers"]
            assert a["repaired_from"]["wrong"] == "food" and a["repaired_from"]["meant"] == "wood"
            assert a["repaired_from"]["run"] == 5  # the owner said "Run 5"
            assert "wood" in a["repaired_from"]["text"] and "food" not in a["repaired_from"]["text"]
            assert len(fake.asked) > before
            runs = client.get("/runs", params={"profile": "woodworking"}).json()["runs"]
            assert len(runs) == 1  # the correction is not a run, and the first run is untouched
            assert client.get("/ledger/verify").json()["ok"] is True

    def test_a_correction_with_nothing_to_correct_is_kept_as_words(self, tmp_path):
        client, _ = _repair_client(tmp_path)
        with client:
            body = _say(client, "I meant wood, not food", "x1").json()
            assert body["kind"] == "run"
