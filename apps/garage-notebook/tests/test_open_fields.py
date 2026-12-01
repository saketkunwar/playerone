"""Open fields: a measurement the profile does not declare, named from the speaker's own words."""

from __future__ import annotations

import pytest

from notebook import service
from notebook.llm import client as c
from notebook.llm.fallback import Proposer
from notebook.llm.proposal import Proposal, ProposedItem
from notebook.llm.verify import MAX_OPEN_FIELDS, check_item, verify
from notebook.profiles import registry
from notebook.state import state_from_spans

WOOD = registry.get("woodworking")
ELECTRONICS = registry.get("electronics")


def item(variable, new, quote, kind="measurement", old=None):
    return ProposedItem(kind=kind, variable=variable, new=new, old=old, quote=quote)


def check(text, *args, profile=WOOD, **kw):
    result = check_item(profile, text, item(*args, **kw))
    return result if isinstance(result, str) else "accepted"


class TestVerifier:
    def test_a_described_dimension_is_accepted_as_a_measurement(self):
        text = "The head is 3 inches wide and the handle is about 12 inches long"
        assert check(text, "head_inches", 3, "head is 3 inches") == "accepted"
        assert check(text, "handle_long", 12, "handle is about 12 inches long") == "accepted"
        assert check(text, "handle_length", 12, "handle is about 12 inches long") == "accepted"

    def test_the_name_must_be_made_of_the_quotes_words(self):
        text = "the head is 3 inches wide"
        # "width" is not in the quote ("wide" is), but it is a generic descriptor; "head" is in the quote.
        assert check(text, "head_width", 3, "the head is 3 inches wide") == "accepted"
        # A descriptor alone says nothing about what was measured.
        assert check(text, "width", 3, "the head is 3 inches wide") == "variable_not_in_quote"
        assert check(text, "width_length", 3, "the head is 3 inches wide") == "variable_not_in_quote"
        assert check(text, "blade_width", 3, "the head is 3 inches wide") == "variable_not_in_quote"
        assert check(text, "head_wide", 3, "the head is 3 inches wide") == "accepted"

    def test_a_filler_name_is_refused(self):
        assert check("it is 3 inches", "value", 3, "it is 3 inches") == "bad_open_name"
        assert check("it is 3 inches", "the_thing", 3, "it is 3 inches") == "bad_open_name"

    @pytest.mark.parametrize("name", ["Head Width", "head-width", "_head", "head__w", "1head", "h"])
    def test_a_badly_formed_name_is_refused(self, name):
        assert check("the head is 3 inches", name, 3, "the head is 3 inches") == "bad_open_name"

    def test_only_a_measurement_may_be_open(self):
        assert check("changed the head to 3 inches", "head_size", 3, "changed the head to 3 inches", kind="change") \
            == "open_field_must_be_a_measurement"

    def test_the_number_must_be_in_the_quote_and_alone(self):
        assert check("the head is 3 inches", "head_inches", 4, "the head is 3 inches") == "value_not_in_quote"
        assert check("head 3 inches and 12 inches", "head_inches", 3, "head 3 inches and 12 inches") == "quote_has_other_numbers"
        assert check("the head is 3 inches", "head_inches", "three", "the head is 3 inches") == "value_not_a_number"

    def test_an_old_value_is_not_allowed(self):
        assert check("the head is 3 inches", "head_inches", 3, "the head is 3 inches", old=2) == "value_not_a_number"

    def test_a_quote_that_is_not_in_the_narration_is_refused(self):
        assert check("the head is 3 inches", "head_inches", 3, "head measures 3 inches") == "quote_not_verbatim"

    @pytest.mark.parametrize("said", ["maybe the head is 3 inches", "the head is not 3 inches", "I will make the head 3 inches"])
    def test_a_doubt_a_negation_or_a_plan_is_refused(self, said):
        assert check(said, "head_inches", 3, said) == "not_an_assertion"

    def test_a_profile_without_open_fields_refuses_unknown_names(self):
        assert check("the head is 3 inches", "head_inches", 3, "the head is 3 inches", profile=ELECTRONICS) == "unknown_variable"

    def test_a_declared_variable_still_goes_the_declared_way(self):
        assert check("moisture reads 11 percent", "moisture_pct", 11, "moisture reads 11 percent") == "accepted"
        assert check("moisture reads 11 percent", "moisture_pct", 12, "moisture reads 11 percent") == "value_not_in_quote"

    def test_at_most_six_open_fields_per_narration(self):
        names = ["alpha", "bravo", "charlie", "delta", "echo", "foxtrot", "golf"]
        text = ". ".join(f"{n} is {i + 1} inches" for i, n in enumerate(names))
        proposal = Proposal(items=[item(f"{n}_inches", i + 1, f"{n} is {i + 1} inches") for i, n in enumerate(names)])
        verdict = verify(WOOD, text, proposal)
        assert len(verdict.accepted) == MAX_OPEN_FIELDS
        assert [r.reason for r in verdict.rejected] == ["too_many_open_fields"]


class Fake:
    def __init__(self, reply):
        self.reply = reply

    async def complete(self, system, user):
        return c.Reply(self.reply, 300, 40, 0.1, False, "fake")


class TestInARun:
    def build(self, text, reply, profile=WOOD, previous=None):
        proposer = Proposer(c.Settings(enabled=True), Fake(reply))  # type: ignore[arg-type]
        return service.build_entry(text, 1, profile, previous, proposer=proposer)

    def test_an_accepted_open_field_becomes_an_ordinary_measurement_span(self):
        reply = '{"items": [{"kind": "measurement", "variable": "head_inches", "new": 3, "quote": "the head is 3 inches"}]}'
        entry = self.build("the head is 3 inches", reply)
        spans = [s for s in entry.csp.provenance_ledger if s.span_id.startswith("run:") and "meas" in s.span_id]
        assert [(s.claim_predicate, s.value, s.text.strip()) for s in spans][0][:2] == ("head_inches", "3.0")
        assert "Head inches reads 3" in entry.csp.spoken_projection.bluf_headline
        assert entry.llm is not None and entry.llm["accepted"][0]["variable"] == "head_inches"

    def test_it_is_remembered_as_a_measurement_for_the_next_run(self):
        reply = '{"items": [{"kind": "measurement", "variable": "head_inches", "new": 3, "quote": "the head is 3 inches"}]}'
        entry = self.build("the head is 3 inches", reply)
        state = state_from_spans(entry.csp.provenance_ledger, WOOD, {1: entry.text})
        assert state.measurements == {"head_inches": 3.0}

    def test_open_fields_never_raise_the_multiple_changes_conflict(self):
        reply = ('{"items": [{"kind": "measurement", "variable": "head_inches", "new": 3, "quote": "head is 3 inches"},'
                 '{"kind": "measurement", "variable": "handle_inches", "new": 12, "quote": "handle is 12 inches"}]}')
        entry = self.build("the head is 3 inches, the handle is 12 inches, sanded with 120 grit", reply)
        assert entry.csp.epistemic_summary.has_unresolved_conflict is False

    def test_the_prompt_offers_open_fields_only_to_a_profile_that_allows_them(self):
        from notebook.llm import prompt

        assert "Open fields" in prompt.system_prompt(WOOD)
        assert "Open fields" not in prompt.system_prompt(ELECTRONICS)
