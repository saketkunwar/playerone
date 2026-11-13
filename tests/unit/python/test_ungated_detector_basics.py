from capme.agent import ungated


class _Policy:
    def decide(self, call):  # type: ignore[no-untyped-def]
        return "ALLOW" if call["tool_call_id"] == "p" else "ASK"


def _call(i: str, kind: str = "edit", status: str = "completed") -> dict[str, str]:
    return {"tool_call_id": i, "kind": kind, "status": status, "target": i}


def test_classifies_each_completed_mutating_call() -> None:
    r = ungated.detect_ungated_actions(
        tool_calls=[_call("a"), _call("p"), _call("u"), _call("r", "read"), _call("f", status="failed")],
        decisions=[{"tool_call_id": "a", "decision": "ALLOWED", "action_kind": "FILE_WRITE", "target": "a"}],
        work_diff=[],
        project={"autonomy": "ROUTINE"},
        policy=_Policy(),
    )
    assert {c.tool_call_id: c.classification for c in r.classifications} == {
        "a": "BRIDGE_APPROVED", "p": "POLICY_ALLOWED", "u": "UNGATED"}
    assert [u.tool_call_id for u in r.ungated] == ["u"]  # type: ignore[union-attr]


def test_turn_end_notice_and_time_limit() -> None:
    n = ungated.turn_end_notice(autonomy="YOLO", stop_reason="END_TURN", queue_empty=True, final_message="ok\nDone?\n")
    assert n == {"code": "RUN_NEEDS_YOU", "reason": "AGENT_QUESTION"}
    assert not ungated.turn_time_exceeded(autonomy="ROUTINE", elapsed_s=400, waiting_on_user_s=200, max_turn_min=5)
    assert ungated.turn_time_exceeded(autonomy="ROUTINE", elapsed_s=400, waiting_on_user_s=0, max_turn_min=5)
