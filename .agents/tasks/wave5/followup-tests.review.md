# Review: follow-up test fixes

Evidence: reran `pytest tests/unit/python/test_wire_protocol.py tests/unit/python/test_kiro_acp_facts.py` (4G cap, free RAM 9 GiB): 142 passed.

1. L3 migrations test: OK. Asserts shipped[:3]==[1,2,3] and versions==shipped (0001..0003 on disk). Still guards "journal adds no migration".
2. `delete` capability: test now accepts shell or fs_write and passes live. NOT DONE: the recorded fact (`.kiro/specs/capme-agent-frontend/acp-spike.md`, Delete row, line 56) still says `kind: delete`, capability `fs_write`, and no open point is recorded. The task requires both. Code: permission.py maps kind `delete` to FILE_DELETE; on 3.3.0 a delete arrives as kind `execute`/shell, so it is classified as a shell action, not FILE_DELETE. The autonomy `fs_write` critical-scope deny (autonomy.py:493) does not match it. This is the open point and is unrecorded.
3. Order dependency: builder reports a HARNESS DEFECT (title strategy allows whitespace; seed dependent, not order). Acceptable per the task; harness untouched.

Blocker: acp-spike.md not updated (builder barred from .kiro/). Apply the builder's proposed Delete row and two open points.
