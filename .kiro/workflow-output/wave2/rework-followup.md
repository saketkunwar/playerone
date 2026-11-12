# Wave 2 rework follow-up

## 11.2 failing vanilla tests

Suite: verification/vanilla/capme-agent-frontend/11.2/ (test_kiro_acp_vanilla.py, fake_kiro.py).
Command, run 3 times one after another, each under `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 .venv/bin/pytest <dir> -q -p no:cacheprovider --tb=short`:

- Run 1: 66 passed in 7.72s
- Run 2: 66 passed in 7.68s
- Run 3: 66 passed in 7.73s

No failing tests, no flakiness across the 3 runs. Only a pytest-asyncio deprecation warning (asyncio_default_fixture_loop_scope unset). Exit code 0 each time. Available RAM before the runs was 9.8 GiB. No tev1 was loaded.

## 12.2 gaps

Both Builder gaps are real deviations from design.md "A5. Turn_Record" (Req 7.1-7.9). Close-only storage is NOT intended by the design.

1. Lines written only in the close transaction. design.md A5 says:
   > "While the turn runs, lines are appended to L3 `turn_record_lines` (`agent_session_id`, `turn_index`, `line_no`, `line`). At turn end one transaction writes `turn_records` (`record_sha256`, `prev_record_sha256`, `byte_length`, `created_at`) and marks the lines final."

   So lines must be appended to `turn_record_lines` as the turn runs. Only the `turn_records` row and the "final" marking belong to the close transaction. Writing all lines at close loses the lines of a turn that crashes or is killed before close, and does not match the final-marking design. Redaction (`security.redact`) must run on each line before it is stored, which is also per line, at append time.

2. SourceStore registration. design.md A5 says:
   > "After commit, the record bytes are registered in the SourceStore as `turn/<sid>/<turn>` and each line is one segment (DA-6)."

   DA-6: "Turn_Records are canonical JSON Lines (one header line, one line per entry, one footer line). Each line is a SourceStore segment with exact offsets", so that the LLM can copy offsets for retrieval. Current code registers with default segmenting and keeps per-line byte spans in `turn_record_spans` on the side. The fix is to register with line segments, one per line, so SourceStore offsets are the line offsets and `turn_record_spans` is not the source of truth.

Suggested Builder follow-up (src/ and tests/unit/ only): append lines to `turn_record_lines` during the turn (redacted, truncated at 1 MiB), keep the `turn_records` write and the final marking in the close transaction, and register the record in the SourceStore with a line-segmenter. Then rerun the 12.2 gate and the vanilla suite.
