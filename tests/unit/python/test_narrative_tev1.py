"""The narrative's text check against the REAL ``tev1`` model (Req 28.7, 24.42).

Run alone, with `-m tev1`, and unload the model afterwards (memory-budget rule 5). Nothing is mocked.
The test measures what the plan marks NOT YET MEASURED: the latency of `span_entailment` for the shapes
the narrative sends, and whether `tev1` separates a supported claim from an unrelated one on log-like lines.
The numbers are printed and attached with `record_property`; they are one sample on one machine.
"""
from __future__ import annotations

import time
from typing import Any

import pytest

from capme.csp.models import AuditClaim, EpistemicDerivation, ProvenanceSpan
from capme.epistemic.derivation import CallsiteEntailment, derive
from capme.jev import callsites

from test_jev_tev1_integration import Tev1Env, jev, tev1_env  # noqa: F401  (fixtures)

pytestmark = [pytest.mark.tev1, pytest.mark.asyncio(loop_scope="session")]

LINE = '2026-01-01T10:00:00.000Z turn 1 of session "Fix"; the user asked "fix the build"; the turn ended END_TURN; changed 2 files: a.py, b.py; ran pytest -q (exit code 1)'
SPAN = {"s1": ProvenanceSpan(span_id="s1", source_title="report/p/x", byte_start=0, byte_end=len(LINE.encode()), text=LINE)}


def _claim(statement: str) -> AuditClaim:
    return AuditClaim(statement=statement, derivation=EpistemicDerivation.SPECULATIVE_EXTRAPOLATION, cited_span_ids=["s1"])


async def _timed(statement: str) -> tuple[AuditClaim, float]:
    started = time.perf_counter()
    result = await derive(_claim(statement), SPAN, CallsiteEntailment())
    return result, time.perf_counter() - started


async def test_span_entailment_latency_and_direction_on_a_digest_line(jev: Tev1Env, record_property: Any) -> None:  # noqa: F811
    callsites.configure(jev.client, "test", environ={"CAPME_JEV_TIMEOUT_SPAN_ENTAILMENT_MS": "30000"})
    supported = ["The user asked to fix the build.", "The turn ended with END_TURN.", "The command pytest -q ran."]
    unrelated = ["The agent deployed the release to production.", "The database was migrated to version 7."]
    seconds: list[float] = []
    kept_supported = kept_unrelated = 0
    for statement in supported:
        result, took = await _timed(statement)
        seconds.append(took)
        kept_supported += result.derivation in (EpistemicDerivation.DIRECT_EXTRACTION, EpistemicDerivation.MULTI_HOP_INFERENCE)
    for statement in unrelated:
        result, took = await _timed(statement)
        seconds.append(took)
        kept_unrelated += result.derivation in (EpistemicDerivation.DIRECT_EXTRACTION, EpistemicDerivation.MULTI_HOP_INFERENCE)
    ordered = sorted(seconds)
    report = {
        "supported_kept": f"{kept_supported}/{len(supported)}",
        "unrelated_kept": f"{kept_unrelated}/{len(unrelated)}",
        "latency_s_median": round(ordered[len(ordered) // 2], 3),
        "latency_s_max": round(ordered[-1], 3),
    }
    print("narrative span_entailment sample:", report)
    for key, value in report.items():
        record_property(key, value)
    # An unrelated claim must not be kept as supported. This is the property the narrative relies on.
    assert kept_unrelated == 0, report
    # Supported claims are expected to be kept, but entailment accuracy is not calibrated: do not require all.
    assert kept_supported >= 1, report
