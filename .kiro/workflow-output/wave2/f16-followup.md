# f16 follow-up: task 16.2 (b) vs 16.1 (a)

Gate: 16.2 PASSED (attempt 5, consecutive_failures 0, no task ARBITRATING).
Vanilla 16.2 (`verification/vanilla/capme-agent-frontend/16.2/test_span_tool_vanilla.py`): 61/61 pass, no failing tests.
Builder "not done" notes: none found for 16.x in `.kiro/workflow-output/wave2/`.

(b)-only criteria: 13.1, 13.5, 13.6.

## Gaps

1. Req 13.1 (mcpServers on every session/new and session/load): NO unit test.
   - `src/capme/agent/backends/kiro/backend.py:341-342` passes `mcpServers`, built from the optional `span_tool_server` callable, to both calls.
   - `tests/unit/python/test_span_tool_sink_gateway_unit.py::test_server_entry_names_capme_sources` only checks the entry shape.
   - `tests/unit/python/test_kiro_backend_criteria_unit.py` (load test, ~line 431) never asserts `params.mcpServers`.
   - Needed: a test with the fake agent that builds the backend with `span_tool_server` and asserts `mcpServers` has the `capme-sources` entry in both `session/new` and `session/load`.
2. Req 13.5 (Agent_Gateway records returned span in the Turn_Record): NOT wired and NOT tested.
   - `SpanSink` and `SpanReport` are used only in `src/capme/agent/span_tool/`. No code in `src/capme/agent/` outside `span_tool/` and `backends/kiro/backend.py` references `SpanSink`.
   - The only test (`test_sink_is_0600_and_filters_reports`) exercises the sink alone, in-process.
   - Vanilla also lists the sink as in-process only.
   - Needed (Builder, src/ + tests/unit/): start the sink in the gateway or backend, route accepted reports into the Turn_Record spans (`turn_record.py:403`, `turn_record_spans`), and add a unit test of report -> Turn_Record span. If this wiring belongs to a later task, confirm that with the user.
3. Req 13.6 (read-only tool table lists the three Span_Tool tools): COVERED.
   - `test_agent_models_backend_fakeagent_unit.py::test_read_only_table_is_exactly_the_three_span_tools` and `test_is_read_only`.

## Vanilla "not covered" (informational, not failing)
13.3 for Work_Diffs and Check_Runs; a real stdio MCP subprocess; the sink line timeout; multi-version titles; search on segments over 64 KiB that split a UTF-8 character.
