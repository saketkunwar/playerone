"""The model fallback inside build_entry, with a fake model. No network."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from notebook import eventlog, service
from notebook.eval import run as evaluation
from notebook.llm import client as c
from notebook.llm.fallback import Proposer, gap_ranges, worth_asking
from notebook.profiles import registry
from notebook.server import create_app
from notebook.state import state_from_spans
from notebook.storage import RunStore

PROFILE = registry.get("joinery")


class FakeCompleter:
    """Stands in for the cached Muse client. ``answer`` maps the user prompt to the reply text, or raises."""

    def __init__(self, answer: Callable[[str], str] | BaseException | str) -> None:
        self.answer = answer
        self.asked: list[str] = []

    async def complete(self, system: str, user: str) -> c.Reply:
        self.asked.append(user)
        if isinstance(self.answer, BaseException):
            raise self.answer
        text = self.answer if isinstance(self.answer, str) else self.answer(user)
        return c.Reply(text, 700, 60, 0.25, False, "fake-model")


def proposer(answer: Callable[[str], str] | BaseException | str) -> tuple[Proposer, FakeCompleter]:
    fake = FakeCompleter(answer)
    return Proposer(c.Settings(enabled=True, price_in=1.0, price_out=2.0), fake), fake  # type: ignore[arg-type]


def reply(*items: dict[str, Any]) -> str:
    return json.dumps({"items": list(items)})


def normalized(csp: Any) -> str:
    """The CSP as JSON without the fields that differ on every build (ids and times)."""
    from capme.csp.validator import csp_to_json

    text = csp_to_json(csp).decode("utf-8")
    text = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "U", text)
    return re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d)?", "T", text)


def build_all(demo_id: str, prop: Proposer | None) -> list[service.BuiltEntry]:
    profile = registry.get(evaluation.load_demo(demo_id)["profile"]) if evaluation.DEMOS_DIR.joinpath(f"{demo_id}.expected.json").is_file() else registry.get(demo_id)
    entries: list[service.BuiltEntry] = []
    for text in service.load_demo_narrations(demo_id):
        spans = [s for e in entries for s in e.csp.provenance_ledger]
        previous = state_from_spans(spans, profile, {e.run_number: e.text for e in entries})
        entries.append(service.build_entry(text, len(entries) + 1, profile, previous, None, prop))
    return entries


MALLET_3 = "Run 3: Rough cut the head block and it came out at 640 grams."


# ---- the model changes nothing unless its answer verifies ---------------------------------------------


@pytest.mark.parametrize("demo_id", ["electronics", "woodworking", "generic", "joinery-mallet", "joinery-gada"])
def test_a_model_that_cannot_be_reached_leaves_every_demo_exactly_as_the_rules_read_it(demo_id: str) -> None:
    prop, _ = proposer(c.LLMUnavailable("timeout"))
    plain = build_all(demo_id, None)
    with_model = build_all(demo_id, prop)
    assert [normalized(e.csp) for e in plain] == [normalized(e.csp) for e in with_model]
    assert all(e.llm is None for e in plain)


def test_a_model_that_answers_nothing_changes_nothing() -> None:
    prop, _ = proposer(reply())
    assert [normalized(e.csp) for e in build_all("joinery-mallet", None)] == [normalized(e.csp) for e in build_all("joinery-mallet", prop)]


def test_a_correct_proposal_becomes_an_ordinary_span_with_its_quote() -> None:
    prop, fake = proposer(reply({"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "came out at 640 grams"}))
    entry = service.build_entry(MALLET_3, 3, PROFILE, None, None, prop)
    spans = [s for s in entry.csp.provenance_ledger if s.span_id.startswith("run:3:meas")]
    assert [(s.span_id, s.claim_predicate, s.value) for s in spans] == [("run:3:meas:0", "weight_g", "640.0")]
    assert "Weight is 640 grams" in entry.csp.spoken_projection.bluf_headline
    assert entry.llm is not None and entry.llm["accepted"] == [
        {"span_id": "run:3:meas:0", "variable": "weight_g", "old": None, "new": 640.0, "quote": "came out at 640 grams"}]
    assert entry.llm["input_tokens"] == 700 and entry.llm["cost"] == pytest.approx((700 * 1.0 + 60 * 2.0) / 1e6)
    assert "Rough cut the head block" not in fake.asked[0], "text with no value is not sent"
    assert fake.asked == ["Text:\nit came out at 640 grams"]


def test_a_choice_proposal_with_old_and_new_words() -> None:
    prop, _ = proposer(reply({"kind": "change", "variable": "finish_type", "old": "oil", "new": "shellac", "quote": "finish over from oil to shellac"}))
    text = "Run 13: Moved the finish over from oil to shellac, weight is 2040 grams."
    entry = service.build_entry(text, 13, PROFILE, None, None, prop)
    values = {s.span_id: (s.claim_predicate, s.value) for s in entry.csp.provenance_ledger if s.span_id.startswith("run:13")}
    assert values["run:13:change:0"] == ("finish_type", "shellac") and values["run:13:prior:0"] == ("finish_type", "oil")
    assert "Finish is shellac" in entry.csp.spoken_projection.bluf_headline


def test_a_wrong_or_invented_proposal_is_refused_and_logged() -> None:
    prop, _ = proposer(reply(
        {"kind": "measurement", "variable": "weight_g", "new": 460, "quote": "came out at 640 grams"},
        {"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "weighs 640 grams"},
        {"kind": "change", "variable": "head_wood", "new": "sissoo", "quote": "sissoo"},
        {"kind": "change", "variable": "not_a_variable", "new": 1, "quote": "640 grams"},
    ))
    entry = service.build_entry(MALLET_3, 3, PROFILE, None, None, prop)
    rules_only = service.build_entry(MALLET_3, 3, PROFILE, None, None, None)
    assert normalized(entry.csp) == normalized(rules_only.csp)
    assert entry.llm is not None and entry.llm["accepted"] == []
    assert [r["reason"] for r in entry.llm["rejected"]] == ["value_not_in_quote", "quote_not_verbatim", "quote_not_verbatim", "unknown_variable"]


def test_the_rules_result_is_never_replaced_by_the_model() -> None:
    text = "Run 5: Sanded with 80 grit, smoothness is 3, and then it came out at 640 grams."
    prop, fake = proposer(reply(
        {"kind": "change", "variable": "grit", "new": 150, "quote": "80 grit"},
        {"kind": "change", "variable": "grit", "new": 80, "quote": "80 grit"},
        {"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "came out at 640 grams"},
    ))
    entry = service.build_entry(text, 5, PROFILE, None, None, prop)
    values = {s.claim_predicate: s.value for s in entry.csp.provenance_ledger if s.span_id.startswith("run:5:") and "note" not in s.span_id}
    assert values["grit"] == "80.0" and values["weight_g"] == "640.0"
    assert fake.asked and "80 grit" not in fake.asked[0]
    assert entry.llm is not None
    assert [(r["variable"], r["reason"]) for r in entry.llm["rejected"]] == [("grit", "value_not_in_quote"), ("grit", "already_read_by_rules")]


def test_an_item_already_read_by_the_rules_is_not_added_twice() -> None:
    text = "Run 5: Sanded with 80 grit, then did another pass at 120 grit."
    prop, _ = proposer(reply({"kind": "change", "variable": "grit", "new": 120, "quote": "pass at 120 grit"}))
    entry = service.build_entry(text, 5, PROFILE, None, None, prop)
    grit = [s.value for s in entry.csp.provenance_ledger if s.claim_predicate == "grit" and s.span_id.startswith("run:5:change")]
    assert grit == ["80.0"]


def test_text_with_no_value_in_it_is_never_sent() -> None:
    prop, fake = proposer(reply())
    entry = service.build_entry("Run 4: The joint feels tight and it wobbles.", 4, PROFILE, None, None, prop)
    assert fake.asked == [] and entry.llm is not None and entry.llm["error"] == "nothing_to_ask"


@pytest.mark.parametrize("answer,code", [
    (c.LLMUnavailable("timeout"), "timeout"), (c.LLMUnavailable("session_cap"), "session_cap"),
    (c.LLMUnavailable("cache_miss"), "cache_miss"), ("I cannot help with that", "bad_reply"), ('{"items": "x"}', "bad_reply"),
])
def test_a_failed_model_leaves_the_rules_only_result_and_says_why(answer: Any, code: str) -> None:
    prop, _ = proposer(answer)
    entry = service.build_entry(MALLET_3, 3, PROFILE, None, None, prop)
    assert normalized(entry.csp) == normalized(service.build_entry(MALLET_3, 3, PROFILE, None, None, None).csp)
    assert entry.llm is not None and entry.llm["error"] == code and entry.llm["accepted"] == []


def test_the_conflict_the_engine_finds_after_a_model_item_is_still_found() -> None:
    """Gada run 11 says 'Applied oil, 2 coats'. The rules miss '2 coats'. With it read, two things changed."""
    prop, _ = proposer(reply({"kind": "change", "variable": "finish_coats", "new": 2, "quote": "2 coats"}))
    entries = build_all("joinery-gada", prop)
    run11 = entries[10]
    assert run11.csp.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"  # type: ignore[union-attr]
    assert "Multiple changes in run 11: coats, finish" in run11.csp.spoken_projection.bluf_headline


def test_gap_helpers() -> None:
    from notebook import parse

    narration = parse.parse_narration("Run 16: Buffed it out, it weighs 585 grams and the balance point sits about 14 centimetres from the grip.", PROFILE)
    assert narration is not None
    texts = [narration.raw_text[a:b].strip() for a, b in gap_ranges(narration)]
    assert any("balance point sits" in t for t in texts) and not any("weighs 585" in t for t in texts)
    assert worth_asking("put in a wedged tenon", PROFILE) and worth_asking("about nine hundred", PROFILE)
    assert not worth_asking("it feels tight", PROFILE)
    assert not worth_asking("nicer than run 17", PROFILE)


# ---- whatever the model says, a stored run is valid ---------------------------------------------------------


def proposals() -> st.SearchStrategy[list[dict[str, Any]]]:
    variable = st.sampled_from([v.id for v in PROFILE.variables] + ["bogus"])
    value = st.one_of(st.integers(-5, 4000), st.floats(0, 4000, allow_nan=False), st.sampled_from(["oak", "wax", "sissoo", "wedged", "none"]))
    return st.lists(st.fixed_dictionaries({"kind": st.sampled_from(["change", "measurement"]), "variable": variable, "new": value,
                                           "quote": st.text(min_size=1, max_size=40)}), max_size=6)


@settings(max_examples=60, deadline=None)
@given(data=st.data())
def test_no_proposal_can_make_a_run_that_fails_the_engine_validator(data: st.DataObject) -> None:
    demo_id = data.draw(st.sampled_from(["joinery-mallet", "joinery-gada"]))
    texts = service.load_demo_narrations(demo_id)
    index = data.draw(st.integers(0, len(texts) - 1))
    items = data.draw(proposals())
    # half the time, quote real words from the narration, so some items verify
    if data.draw(st.booleans()):
        words = texts[index].split()
        for item in items:
            start = data.draw(st.integers(0, len(words) - 1))
            item["quote"] = " ".join(words[start:start + data.draw(st.integers(1, 5))]).strip(",.")
    prop, _ = proposer(reply(*items))
    entry = service.build_entry(texts[index], index + 1, PROFILE, None, None, prop)  # raises if the engine rejects the CSP
    assert entry.llm is not None
    for accepted in entry.llm["accepted"]:
        span = next(s for s in entry.csp.provenance_ledger if s.span_id == accepted["span_id"])
        assert span.claim_predicate == accepted["variable"]
        assert accepted["quote"] in entry.text


# ---- the event log and the server ----------------------------------------------------------------------------------


def test_the_model_record_is_part_of_the_hash_chained_event(tmp_path: Path) -> None:
    prop, _ = proposer(reply({"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "came out at 640 grams"}))
    entry = service.build_entry(MALLET_3, 3, PROFILE, None, None, prop)

    async def go() -> dict[str, object] | None:
        store = await RunStore.open_runs(tmp_path / "n.sqlite3")
        try:
            await store.add_run("default", 3, "req-1", "2026-01-01T00:00:00+00:00", entry.text, entry.csp, "joinery", PROFILE.content_hash(), llm=entry.llm)
            return await store.get_run_event("joinery", 3)
        finally:
            await store.close()

    event = asyncio.run(go())
    assert event is not None
    payload = json.loads(str(event["payload"]))
    assert payload["llm"]["accepted"][0]["span_id"] == "run:3:meas:0" and payload["llm"]["model"] == "fake-model"
    assert eventlog.verify_database(tmp_path / "n.sqlite3").ok


def test_a_run_without_a_model_has_the_event_it_always_had(tmp_path: Path) -> None:
    entry = service.build_entry(MALLET_3, 3, PROFILE, None, None, None)

    async def go() -> dict[str, object] | None:
        store = await RunStore.open_runs(tmp_path / "n.sqlite3")
        try:
            await store.add_run("default", 3, "req-1", "2026-01-01T00:00:00+00:00", entry.text, entry.csp, "joinery", PROFILE.content_hash(), llm=entry.llm)
            return await store.get_run_event("joinery", 3)
        finally:
            await store.close()

    event = asyncio.run(go())
    assert event is not None and "llm" not in json.loads(str(event["payload"]))


def test_the_server_uses_the_model_only_when_given_one(tmp_path: Path) -> None:
    body = {"text": MALLET_3, "request_id": "r1", "captured_at": "2026-01-01T00:00:00Z", "profile": "joinery"}
    prop, fake = proposer(reply({"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "came out at 640 grams"}))
    with TestClient(create_app(tmp_path / "b.sqlite3", proposer=prop)) as client:
        assert client.post("/narrations", json=body).status_code == 201
        assert len(fake.asked) == 1
    db_events = eventlog.verify_database(tmp_path / "b.sqlite3")
    assert db_events.ok and db_events.runs_checked == 1
