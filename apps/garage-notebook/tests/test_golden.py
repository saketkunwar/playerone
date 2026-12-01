"""Characterization test: the electronics profile must reproduce what the original code produced.

tests/golden/electronics_current.json was captured before the parser became profile-driven.
Expectations that change on purpose are updated here deliberately, with the reason in the commit
message or task notes.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from notebook import service

GOLDEN = json.loads((Path(__file__).parent / "golden" / "electronics_current.json").read_text())


@pytest.mark.parametrize("case", GOLDEN, ids=[c["text"][:40] for c in GOLDEN])
def test_matches_golden(case):
    try:
        entry = service.build_entry(case["text"], 1)
    except service.NarrationError as exc:
        assert case.get("error") == exc.code
        return
    assert "error" not in case
    csp = entry.csp
    assert entry.run_number == case["run"]
    assert [[s.span_id, s.entity_key, s.claim_predicate, s.value] for s in csp.provenance_ledger] == case["spans"]
    cue = csp.epistemic_summary.earcon_cue
    assert (cue.name if cue else None) == case["earcon"]
    assert csp.epistemic_summary.has_unresolved_conflict == case["conflict"]
    assert csp.spoken_projection.bluf_headline == case["headline"]
    assert [[a.derivation.name, a.statement] for a in csp.audit_claims] == case["claims"]
