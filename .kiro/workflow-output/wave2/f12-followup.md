# f12 follow-up (tasks 12.1-12.3, capme-agent-frontend)

Gate: 12.2 PASSED (gate.json and verification/gate_status.json, ts 2026-11-12T09:41:30Z). No task ARBITRATING. No rerun needed.

Criteria only in 12.2 (b) vs 12.1 (a): 7.1, 7.2, 7.5, 7.8.
Existing unit tests: tests/unit/python/test_turn_record_store_unit_l3_sources.py (2 tests) covers 7.5 (resolve turn/s1/1), 7.8 (sources.search finds text), plus part of 7.3/7.4 (row hashes, UPDATE/DELETE rejected).
Builder 'not done' notes for f12: none found (no f12 builder output exists under .kiro/workflow-output). Vanilla 'not covered' notes: none in the vanilla file.

Vanilla suite verification/vanilla/capme-agent-frontend/12.2/: 31 passed, 0 failed (one capped run).

## Work list for Builder (src/ and tests/unit/ only)
Add unit tests in tests/unit/python/ (new file, distinctive basename, e.g. test_turn_record_open_append_unit.py):
1. Req 7.1: TurnRecord opens with agent_session_id, turn_index (1 per session start), prompt, input kind, device class, started_at; these appear in the stored record.
2. Req 7.2: append_event order by seq, append_raw (raw upstream message) and append_decision (proposal id, surface, option) are all stored in line order.
3. Req 7.5/7.8 separately: stored title is exactly turn/<session>/<index>; L4 FTS search across two sessions of one project finds both.
(Optional, already in harness: 7.6 redaction, 7.7 1 MiB truncation marker with full byte length, 7.9 tamper detection.)
Fix src/capme/agent/turn_record.py only if a new test shows a spec failure.
