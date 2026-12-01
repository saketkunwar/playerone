"""Tests for the CSP builder module."""

import pytest

from notebook.csp_builder import build_csp_from_narration


class TestBuildCSPFromNarration:
    def test_normal_narration(self):
        text = "Run 1: Swapped the 10k resistor for 4.7k, output voltage now reads 5.0."
        
        csp = build_csp_from_narration(text)
        
        assert csp is not None
        assert csp.epistemic_summary.earcon_cue.name == "CHIME_VERIFIED"
        assert csp.epistemic_summary.has_unresolved_conflict is False
        assert len(csp.provenance_ledger) > 0
        assert len(csp.audit_claims) == 0  # No conflicts
    
    def test_two_changes_conflict(self):
        text = "Run 7: Swapped R1 for 3300 ohms and changed capacitor C1, voltage now 5.1."
        
        csp = build_csp_from_narration(text)
        
        assert csp is not None
        assert csp.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
        assert csp.epistemic_summary.has_unresolved_conflict is True
        assert len(csp.audit_claims) > 0
    
    def test_ambiguous_comparison(self):
        text = "Run 8: Made some changes, it's better now."
        
        csp = build_csp_from_narration(text)
        
        assert csp is not None
        assert csp.epistemic_summary.earcon_cue.name == "ALERT_CONFLICT"
        assert csp.epistemic_summary.has_unresolved_conflict is True
    
    def test_spoken_projection(self):
        text = "Run 1: Swapped the 10k resistor for 4.7k, output voltage now reads 5.0."
        
        csp = build_csp_from_narration(text)
        
        assert csp.spoken_projection.bluf_headline is not None
        assert len(csp.spoken_projection.voice_options_prompt) > 0
        assert len(csp.spoken_projection.grammar_triggers) > 0
    
    def test_visual_topology(self):
        text = "Run 1: Swapped the 10k resistor for 4.7k, output voltage now reads 5.0."
        
        csp = build_csp_from_narration(text)
        
        assert csp.visual_topology is not None
        assert csp.visual_topology.topology_kind.name == "TEMPORAL_TIMELINE"
        assert len(csp.visual_topology.nodes) > 0
    
    def test_comparative_matrix(self):
        text = "Run 1: Swapped the 10k resistor for 4.7k, output voltage now reads 5.0."
        
        csp = build_csp_from_narration(text)
        
        assert csp.comparative_matrix is not None
        assert len(csp.comparative_matrix.entities) > 0
        assert len(csp.comparative_matrix.cells) > 0
    
    def test_glossary(self):
        text = "Run 1: Swapped the 10k resistor for 4.7k, output voltage now reads 5.0."
        
        csp = build_csp_from_narration(text)
        
        assert csp.glossary is not None
        glossary_keys = [entry.concept_key for entry in csp.glossary]
        assert "run" in glossary_keys
        assert "variable" in glossary_keys
