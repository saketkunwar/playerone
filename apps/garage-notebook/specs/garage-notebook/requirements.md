# Garage Lab Notebook - Requirements

## Overview

A voice-first lab notebook for hands-free experiment recording. Users narrate experiments (e.g., "Swapped the 10k resistor for 4.7k, output voltage now reads 3.1.") and the app structures the data, detects contradictions, and supports voice queries about causal relationships.

## Core Use Cases

1. **Narrate experiment**: User speaks experiment details hands-free
2. **Run confirmation**: Short spoken summary for each run
3. **Contradiction detection**: Automatically flag runs where:
   - Measurement doesn't fit claimed change
   - Multiple changes made in one run (cause cannot be isolated)
   - Ambiguous comparison phrase (e.g., "it's better now")
4. **Causal trace**: Answer "which change actually caused the improvement?" with run numbers and span IDs

## Constraints

- Use only the CAPME engine's data models (no new types)
- Voice-first design
- Mobile (short confirmation) and Desktop (timeline with diffs) interfaces
- Deterministic checkers (not LLM prose)
- No live LLM required for seeded demo

## Acceptance Criteria

1. Normal run: spoken confirmation with "better" metric comparison
2. Two-changes run: conflict earcon + spoken flag
3. Ambiguous "better now": clarifying question ("better than which run?")
4. Causal query: cited run numbers and span IDs