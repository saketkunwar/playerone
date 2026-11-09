"""Builders and fakes shared by the vanilla 11.2 tests (no network, no LLM, no tev1)."""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from typing import Any

from capme.csp.models import (
    CSP,
    AuditClaim,
    Earcon,
    EpistemicDerivation,
    EpistemicSummary,
    NodeStatus,
    ProvenanceSpan,
    SpokenProjection,
    TopologyKind,
    TopologyNode,
    VisualTopology,
)
from capme.jev.client import JevBoolResult, JevQuestion, JevResult, NotReady

D = EpistemicDerivation
DIRECT = D.DIRECT_EXTRACTION
MULTI = D.MULTI_HOP_INFERENCE
CONFLICT = D.CONFLICT_DETECTED
SPECULATIVE = D.SPECULATIVE_EXTRAPOLATION

ALL_DERIVATIONS = (DIRECT, MULTI, CONFLICT, SPECULATIVE)


def make_claim(
    statement: str = "Alpha fact",
    derivation: EpistemicDerivation = DIRECT,
    cited: list[str] | None = None,
    confidence: float | None = None,
) -> AuditClaim:
    return AuditClaim(
        statement=statement,
        derivation=derivation,
        cited_span_ids=list(cited or []),
        confidence=confidence,
    )


def make_span(span_id: str, text: str | None = "some text") -> ProvenanceSpan:
    return ProvenanceSpan(
        span_id=span_id,
        source_title="Source",
        byte_start=0,
        byte_end=10,
        text=text,
    )


def spans_of(**texts: str | None) -> dict[str, ProvenanceSpan]:
    return {span_id: make_span(span_id, text) for span_id, text in texts.items()}


def make_node(
    node_id: str = "n1",
    epistemic_type: EpistemicDerivation = DIRECT,
    spans: list[str] | None = None,
) -> TopologyNode:
    return TopologyNode(
        id=node_id,
        status=NodeStatus.NOMINAL,
        criticality_weight=0.5,
        epistemic_type=epistemic_type,
        provenance_span_ids=list(spans or []),
    )


def make_csp(
    claims: list[AuditClaim] | None = None,
    nodes: list[TopologyNode] | None = None,
    *,
    topology: bool | None = None,
    summary_derivation: EpistemicDerivation = SPECULATIVE,
) -> CSP:
    """A valid CSP. ``topology`` defaults to "present when nodes were given"."""

    has_topology = bool(nodes) if topology is None else topology
    return CSP(
        epistemic_summary=EpistemicSummary(
            earcon_cue=Earcon.TONE_SPECULATIVE,
            dominant_derivation=summary_derivation,
            has_unresolved_conflict=False,
        ),
        spoken_projection=SpokenProjection(
            bluf_headline="headline", voice_options_prompt="", grammar_triggers=[]
        ),
        csp_version="1.0",
        message_id=uuid.uuid4(),
        provenance_ledger=[],
        audit_claims=list(claims or []),
        visual_topology=(
            VisualTopology(
                topology_kind=TopologyKind.CAUSAL_CHAIN, nodes=list(nodes or []), edges=[]
            )
            if has_topology
            else None
        ),
    )


class FakeEntailment:
    """SpanEntailmentClient fake. ``table`` maps ``e_<i>_<j>`` (or ``(i, j)``) to a value."""

    def __init__(
        self,
        table: Mapping[Any, Any] | None = None,
        *,
        default: Any = None,
        raises: BaseException | None = None,
        answer: Any = None,
    ) -> None:
        self.table = {}
        for key, value in (table or {}).items():
            self.table[f"e_{key[0]}_{key[1]}" if isinstance(key, tuple) else key] = value
        self.default = default
        self.raises = raises
        self.answer = answer  # returned verbatim when set (e.g. a non-mapping)
        self.calls: list[Mapping[str, object]] = []

    async def span_entails_claim(self, state: Mapping[str, object]) -> Any:
        self.calls.append(state)
        if self.raises is not None:
            raise self.raises
        if self.answer is not None:
            return self.answer
        out: dict[str, Any] = {}
        propositions = state["propositions"]
        spans = state["spans"]
        assert isinstance(propositions, list) and isinstance(spans, list)
        for i in range(len(propositions)):
            for j in range(len(spans)):
                key = f"e_{i}_{j}"
                if key in self.table:
                    out[key] = self.table[key]
                elif self.default is not None:
                    out[key] = self.default
        return out


def bool_result(probability: float, version: str = "fake-model") -> JevBoolResult:
    return JevBoolResult(probability_true=probability, confidence=0.9, model_version=version)


class FakeJevClient:
    """Low-level ``JevClient`` (what ``callsites.call`` talks to). Answers noul questions."""

    def __init__(
        self,
        table: Mapping[str, float] | None = None,
        *,
        default: float | None = None,
        ready: bool = True,
        raises: BaseException | None = None,
        delay_s: float = 0.0,
        override: dict[str, JevResult] | None = None,
    ) -> None:
        self.table = dict(table or {})
        self.default = default
        self._ready = ready
        self.raises = raises
        self.delay_s = delay_s
        self.override = override
        self.calls: list[tuple[Any, dict[str, JevQuestion]]] = []

    @property
    def ready(self) -> bool:
        return self._ready

    async def evaluate(
        self, state: Any, questions: dict[str, JevQuestion], *, timeout_s: float
    ) -> dict[str, JevResult]:
        import asyncio

        if not self._ready:
            raise NotReady()
        self.calls.append((state, questions))
        if self.delay_s:
            await asyncio.sleep(self.delay_s)
        if self.raises is not None:
            raise self.raises
        if self.override is not None:
            return self.override
        out: dict[str, JevResult] = {}
        for name in questions:
            if name in self.table:
                out[name] = bool_result(self.table[name])
            elif self.default is not None:
                out[name] = bool_result(self.default)
        return out
