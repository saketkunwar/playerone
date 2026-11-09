"""Shared builders for the CSP vanilla tests. No network, no LLM, no files outside tmp_path."""

from __future__ import annotations

import copy
import json
from typing import Any
from uuid import UUID

MESSAGE_ID = UUID("3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b")

HEADLINE_15 = "The deployment finished cleanly and all fifteen health checks passed on every node today again"
assert len(HEADLINE_15.split()) == 15


def words(n: int) -> str:
    """A headline of exactly ``n`` whitespace-delimited words."""
    return " ".join(f"w{i}" for i in range(n))


SOURCE_TEXT = b"The quick brown fox jumps over the lazy dog."
UNICODE_TEXT = "na\u00efve caf\u00e9 \u2014 \u65e5\u672c\u8a9e".encode("utf-8")


class FakeRef:
    def __init__(self, source_id: str) -> None:
        self._source_id = source_id

    @property
    def source_id(self) -> str:
        return self._source_id


class FakeSources:
    """In-memory SourceReader: title -> bytes. Title doubles as source_id."""

    def __init__(self, contents: dict[str, bytes] | None = None) -> None:
        self.contents = (
            {"Doc A": SOURCE_TEXT, "Unicode": UNICODE_TEXT} if contents is None else dict(contents)
        )
        self.resolved: list[str] = []

    def resolve(self, source_title: str) -> FakeRef | None:
        self.resolved.append(source_title)
        return FakeRef(source_title) if source_title in self.contents else None

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        return self.contents[source_id][start:end]

    def length(self, source_id: str) -> int:
        return len(self.contents[source_id])


class ExplodingSources(FakeSources):
    """A store whose operations raise, to model an unavailable source (Req 1.12)."""

    def __init__(self, where: str) -> None:
        super().__init__()
        self.where = where

    def resolve(self, source_title: str) -> FakeRef | None:
        if self.where == "resolve":
            raise OSError("disk gone")
        return super().resolve(source_title)

    def length(self, source_id: str) -> int:
        if self.where == "length":
            raise OSError("disk gone")
        return super().length(source_id)

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes:
        if self.where == "read_bytes":
            raise OSError("disk gone")
        return super().read_bytes(source_id, start, end)


def make_doc(**overrides: Any) -> dict[str, Any]:
    """A minimal valid CSP document (required fields only), in streaming key order."""
    doc: dict[str, Any] = {
        "epistemic_summary": {
            "earcon_cue": "CHIME_VERIFIED",
            "dominant_derivation": "DIRECT_EXTRACTION",
            "has_unresolved_conflict": False,
        },
        "spoken_projection": {
            "bluf_headline": HEADLINE_15,
            "voice_options_prompt": "Say details or approve.",
            "grammar_triggers": [{"phrase": "show details", "mapped_action_id": "details"}],
        },
        "csp_version": "1.0.0",
        "message_id": str(MESSAGE_ID),
        "provenance_ledger": [
            {"span_id": "s1", "source_title": "Doc A", "byte_start": 4, "byte_end": 9},
        ],
        "audit_claims": [
            {"statement": "The fox is quick.", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": ["s1"]},
        ],
    }
    doc.update(overrides)
    return doc


def make_full_doc() -> dict[str, Any]:
    """A valid CSP that uses every optional section."""
    doc = make_doc()
    doc["provenance_ledger"] = [
        {
            "span_id": "s1",
            "source_title": "Doc A",
            "byte_start": 4,
            "byte_end": 9,
            "entity_key": "fox",
            "claim_predicate": "speed",
            "value": "quick",
            "valid_from": "2024-01-01T00:00:00Z",
            "valid_to": "2024-06-01T00:00:00.250Z",
            "recorded_at": "2024-02-01T12:30:45.123Z",
        },
        {"span_id": "s2", "source_title": "Unicode", "byte_start": 0, "byte_end": 6},
    ]
    doc["audit_claims"] = [
        {"statement": "The fox is quick.", "derivation": "DIRECT_EXTRACTION", "cited_span_ids": ["s1"]},
        {"statement": "Naive is spelled oddly.", "derivation": "MULTI_HOP_INFERENCE", "cited_span_ids": ["s1", "s2"]},
    ]
    doc["visual_topology"] = {
        "topology_kind": "CAUSAL_CHAIN",
        "nodes": [
            {
                "id": "n1",
                "label": "Cause",
                "status": "WARNING",
                "criticality_weight": 0.7,
                "epistemic_type": "DIRECT_EXTRACTION",
                "provenance_span_ids": ["s1"],
            },
            {
                "id": "n2",
                "status": "NOMINAL",
                "criticality_weight": 0.1,
                "epistemic_type": "MULTI_HOP_INFERENCE",
                "provenance_span_ids": [],
            },
        ],
        "edges": [{"source": "n1", "target": "n2"}, {"source": "n2", "target": "n1", "weight": 0.5, "kind": "PRECEDES"}],
    }
    doc["comparative_matrix"] = {
        "entities": [
            {"entity_id": "e1", "label": "Alpha"},
            {"entity_id": "e2", "label": "Beta", "is_anomalous": True},
        ],
        "attributes": [
            {"attribute_id": "a1", "label": "Cost", "priority_rank": 1, "unit": "USD"},
            {"attribute_id": "a2", "label": "Speed", "priority_rank": 2},
        ],
        "cells": [
            {"entity_id": "e1", "attribute_id": "a1", "value": 10, "provenance_span_ids": ["s1"]},
            {"entity_id": "e1", "attribute_id": "a2", "value": "fast"},
            {"entity_id": "e2", "attribute_id": "a1", "value": 12.5},
            {"entity_id": "e2", "attribute_id": "a2", "value": None},
        ],
    }
    doc["hitl_proposal"] = {
        "target_resource": "service/payments",
        "target_scope": "prod/payments",
        "state_before": {"replicas": 2},
        "state_after": {"replicas": 4},
        "human_rationale": "Traffic doubled; scale out.",
    }
    doc["glossary"] = [{"concept_key": "replica", "definition": "A running copy of a service."}]
    return doc


def dump(doc: Any) -> str:
    return json.dumps(doc)


def clone(doc: dict[str, Any]) -> dict[str, Any]:
    return copy.deepcopy(doc)
