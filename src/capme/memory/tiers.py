"""Home Memory_Tier of every data item (design component 17; Req 20.8).

A dict key can appear only once, so each item has exactly one home tier. The backend
copy of the PersonalKnowledgeModel and ALWAYS rules is a replica, not a home tier.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType


class MemoryTier(StrEnum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"


HOME_TIER: Mapping[str, MemoryTier] = MappingProxyType(
    {
        # L1: per session, backend and phone held separately (cleared at session end)
        "current_csp": MemoryTier.L1,
        "cognitive_mode": MemoryTier.L1,
        "affect_estimate": MemoryTier.L1,
        "this_once_overrides": MemoryTier.L1,
        "dialogue_state": MemoryTier.L1,
        "bandit_working_state": MemoryTier.L1,
        # L2: Android Room
        "personal_knowledge_model": MemoryTier.L2,
        "always_rules": MemoryTier.L2,
        "phone_wire_journal": MemoryTier.L2,
        "phone_processed_envelopes": MemoryTier.L2,
        # L3: data/capme_l3.db
        "continuity_ledger": MemoryTier.L3,
        "csp_history": MemoryTier.L3,
        "hitl_proposals": MemoryTier.L3,
        "feedback_events": MemoryTier.L3,
        "policy_evolution_diffs": MemoryTier.L3,
        "policy_entries": MemoryTier.L3,
        "staged_policy_changes": MemoryTier.L3,
        "artifact_versions": MemoryTier.L3,
        "prompt_versions": MemoryTier.L3,
        "question_budget": MemoryTier.L3,
        "reconciliation_counters": MemoryTier.L3,
        "wire_journal": MemoryTier.L3,
        "processed_envelopes": MemoryTier.L3,
        "calibration_labels": MemoryTier.L3,
        "interactions": MemoryTier.L3,
        # L4: data/capme_l4.db
        "provenance_spans": MemoryTier.L4,
        "open_conflicts": MemoryTier.L4,
        "source_snapshots": MemoryTier.L4,
        "source_titles": MemoryTier.L4,
        "source_skips": MemoryTier.L4,
        "source_scan_state": MemoryTier.L4,
        "source_segments": MemoryTier.L4,
        "salience_priors": MemoryTier.L4,
        "salience_evidence": MemoryTier.L4,
        "jev_decisions": MemoryTier.L4,
        "risk_cache": MemoryTier.L4,
    }
)

# Replicas of another tier's data. They are not home tiers.
REPLICAS: Mapping[str, MemoryTier] = MappingProxyType({"pkm_replica": MemoryTier.L2})
