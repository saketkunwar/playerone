"""derive: Allen conflict input and precedence (Req 11.1, 11.2, 11.5)."""
from __future__ import annotations

import asyncio

import pytest

from capme.epistemic.derivation import derive

from helpers import CONFLICT, DIRECT, MULTI, SPECULATIVE, FakeEntailment, make_claim, spans_of


def run(claim, spans, client, **kwargs):
    return asyncio.run(derive(claim, spans, client, **kwargs))


def test_allen_conflict_defaults_to_false():
    claim = make_claim("Alpha fact", SPECULATIVE, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}))
    assert out.derivation is DIRECT


def test_allen_conflict_is_keyword_only():
    claim = make_claim("Alpha fact", SPECULATIVE, ["s1"])
    with pytest.raises(TypeError):
        asyncio.run(derive(claim, spans_of(s1="t"), FakeEntailment(), True))  # type: ignore[misc]


def test_conflict_over_direct():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}), allen_conflict=True)
    assert out.derivation is CONFLICT


def test_conflict_over_multi_hop():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["a", "b"])
    out = run(
        claim,
        spans_of(a="1", b="2"),
        FakeEntailment({(0, 0): 0.9, (1, 1): 0.9}),
        allen_conflict=True,
    )
    assert out.derivation is CONFLICT


def test_conflict_over_speculative_partial_overlap():
    claim = make_claim("Alpha fact. Beta fact.", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}), allen_conflict=True)
    assert out.derivation is CONFLICT


def test_conflict_over_no_remaining_citation():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.1}), allen_conflict=True)
    assert out.derivation is CONFLICT
    assert out.cited_span_ids == []


def test_conflict_over_no_citations_at_all():
    out = run(make_claim("Alpha fact", DIRECT, []), {}, FakeEntailment(), allen_conflict=True)
    assert out.derivation is CONFLICT


def test_conflict_with_unverifiable_citation():
    out = run(make_claim("Alpha fact", DIRECT, ["ghost"]), {}, FakeEntailment(), allen_conflict=True)
    assert out.derivation is CONFLICT
    assert out.cited_span_ids == []


def test_conflict_still_removes_low_entailment_citations():
    claim = make_claim("Alpha fact", DIRECT, ["good", "bad"])
    out = run(
        claim,
        spans_of(good="a", bad="b"),
        FakeEntailment({(0, 0): 0.9, (0, 1): 0.1}),
        allen_conflict=True,
    )
    assert out.derivation is CONFLICT
    assert out.cited_span_ids == ["good"]


def test_conflict_does_not_skip_the_classifier_call():
    client = FakeEntailment({(0, 0): 0.9})
    run(make_claim("Alpha fact", DIRECT, ["s1"]), spans_of(s1="t"), client, allen_conflict=True)
    assert len(client.calls) == 1


@pytest.mark.parametrize("incoming", [DIRECT, MULTI, SPECULATIVE, CONFLICT])
def test_conflict_replaces_any_drafted_derivation(incoming):
    claim = make_claim("Alpha fact", incoming, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.9}), allen_conflict=True)
    assert out.derivation is CONFLICT


def test_no_allen_conflict_never_yields_conflict():
    scenarios = [
        (["s1"], {(0, 0): 0.9}),
        (["s1"], {(0, 0): 0.1}),
        ([], {}),
        (["ghost"], {}),
    ]
    for cited, table in scenarios:
        out = run(make_claim("Alpha fact", CONFLICT, cited), spans_of(s1="t"), FakeEntailment(table))
        assert out.derivation is not CONFLICT


def test_conflict_keeps_statement_and_computes_confidence():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    out = run(claim, spans_of(s1="t"), FakeEntailment({(0, 0): 0.75}), allen_conflict=True)
    assert out.statement == "Alpha fact"
    assert out.confidence == pytest.approx(0.75)


def test_conflict_input_is_per_call():
    claim = make_claim("Alpha fact", DIRECT, ["s1"])
    spans = spans_of(s1="t")
    client = FakeEntailment({(0, 0): 0.9})
    assert run(claim, spans, client, allen_conflict=True).derivation is CONFLICT
    assert run(claim, spans, client).derivation is DIRECT
