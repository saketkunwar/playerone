"""Vanilla tests for ungated detection (A7; Req 10.1, 10.2, 10.4, 25.8)."""

from __future__ import annotations

from capme.agent import ungated


class Policy:
    """Policy double: ALLOW for ids in `allow`, DENY for hard stops, ASK otherwise (Req 25.3, 25.12)."""

    def __init__(self, allow=(), hard=()):  # type: ignore[no-untyped-def]
        self.allow, self.hard = set(allow), set(hard)

    def decide(self, call):  # type: ignore[no-untyped-def]
        i = call["tool_call_id"]
        if i in self.hard:
            return "DENY"
        return "ALLOW" if i in self.allow else "ASK"

    def is_hard_stop(self, call):  # type: ignore[no-untyped-def]
        return call["tool_call_id"] in self.hard


def call(i, kind="edit", status="completed", target=None):  # type: ignore[no-untyped-def]
    return {"tool_call_id": i, "kind": kind, "status": status, "target": target or i}


def dec(i, kind="FILE_WRITE", target=None, decision="ALLOWED"):  # type: ignore[no-untyped-def]
    return {"tool_call_id": i, "decision": decision, "action_kind": kind, "target": target or i}


def run(calls=(), decisions=(), diff=(), autonomy="ASK", policy=None, **project):  # type: ignore[no-untyped-def]
    return ungated.detect_ungated_actions(
        tool_calls=list(calls),
        decisions=list(decisions),
        work_diff=[{"path": p, "change": "modified"} for p in diff],
        project={"autonomy": autonomy, **project},
        policy=policy or Policy(),
    )


def cls(r):  # type: ignore[no-untyped-def]
    return {c.tool_call_id: c.classification for c in r.classifications}


def tc_ids(r):  # type: ignore[no-untyped-def]
    return sorted(u.tool_call_id for u in r.ungated if u.source == "tool_call")


def paths(r):  # type: ignore[no-untyped-def]
    return sorted(u.path for u in r.ungated if u.source == "work_diff")


# ---- Req 10.1 tool-call check -------------------------------------------------

def test_every_mutating_kind_without_approval_is_ungated_at_ask():
    kinds = ["edit", "delete", "move", "execute", "fetch"]
    r = run([call(k, k) for k in kinds])
    assert tc_ids(r) == sorted(kinds)
    assert set(cls(r).values()) == {"UNGATED"}


def test_non_mutating_kinds_and_non_completed_calls_ignored():
    r = run([call("r", "read"), call("s", "search"), call("t", "think"),
             call("f", status="failed"), call("p", status="pending"), call("g", status="in_progress")])
    assert r.classifications == [] and r.ungated == []


def test_allowed_decision_makes_bridge_approved_not_ungated():
    r = run([call("a")], [dec("a")])
    assert cls(r) == {"a": "BRIDGE_APPROVED"}
    assert r.ungated == []


def test_denied_decision_does_not_approve():
    r = run([call("a")], [dec("a", decision="DENIED")])
    assert cls(r) == {"a": "UNGATED"}
    assert tc_ids(r) == ["a"]


def test_decision_for_other_call_does_not_approve():
    r = run([call("a"), call("b")], [dec("b")])
    assert cls(r) == {"a": "UNGATED", "b": "BRIDGE_APPROVED"}


def test_ask_policy_is_not_consulted_at_ask_autonomy():
    r = run([call("p")], autonomy="ASK", policy=Policy(allow={"p"}))
    assert cls(r) == {"p": "UNGATED"}
    assert tc_ids(r) == ["p"]


def test_policy_allowed_at_routine_and_yolo():
    for level in ("ROUTINE", "YOLO"):
        r = run([call("p")], autonomy=level, policy=Policy(allow={"p"}))
        assert cls(r) == {"p": "POLICY_ALLOWED"}
        assert r.ungated == []


def test_policy_ask_at_routine_is_ungated():
    r = run([call("u")], autonomy="ROUTINE")
    assert cls(r) == {"u": "UNGATED"}
    assert tc_ids(r) == ["u"]


def test_bridge_approval_wins_over_policy_allow():
    r = run([call("a")], [dec("a")], autonomy="YOLO", policy=Policy(allow={"a"}))
    assert cls(r) == {"a": "BRIDGE_APPROVED"}


def test_one_classification_per_call():
    calls = [call("a"), call("p"), call("u"), call("h", "execute")]
    r = run(calls, [dec("a"), dec("h", "COMMAND_EXEC")], autonomy="ROUTINE",
            policy=Policy(allow={"p"}, hard={"h"}))
    assert sorted(c.tool_call_id for c in r.classifications) == ["a", "h", "p", "u"]


# ---- Req 25.8 hard stops -----------------------------------------------------

def test_hard_stop_ungated_call_recorded_once_with_hard_stop_or_ungated_reason():
    r = run([call("h", "execute")], autonomy="ROUTINE", policy=Policy(hard={"h"}))
    assert cls(r) == {"h": "UNGATED"}
    assert tc_ids(r) == ["h"]


def test_hard_stop_bridge_approved_is_recorded_and_stays_bridge_approved():
    for level in ("ROUTINE", "YOLO"):
        r = run([call("h", "execute")], [dec("h", "COMMAND_EXEC")], autonomy=level,
                policy=Policy(hard={"h"}))
        assert cls(r) == {"h": "BRIDGE_APPROVED"}
        assert tc_ids(r) == ["h"]
        assert [u.reason for u in r.ungated] == ["HARD_STOP"]


def test_hard_stop_is_never_policy_allowed():
    r = run([call("h", "delete")], autonomy="YOLO", policy=Policy(hard={"h"}))
    assert cls(r)["h"] != "POLICY_ALLOWED"


def test_no_hard_stop_record_at_ask():
    r = run([call("h", "execute")], [dec("h", "COMMAND_EXEC")], autonomy="ASK", policy=Policy(hard={"h"}))
    assert cls(r) == {"h": "BRIDGE_APPROVED"}
    assert r.ungated == []


def test_hard_stop_detected_via_deny_without_is_hard_stop_method():
    class DenyOnly:
        def decide(self, c):  # type: ignore[no-untyped-def]
            return "DENY"

    r = run([call("h", "execute")], [dec("h", "COMMAND_EXEC")], autonomy="ROUTINE", policy=DenyOnly())
    assert tc_ids(r) == ["h"]


# ---- Req 10.2 diff check -----------------------------------------------------

def test_diff_path_with_no_explanation_is_ungated():
    r = run(diff=["a.py", "b.py"])
    assert paths(r) == ["a.py", "b.py"]
    assert all(u.source == "work_diff" for u in r.ungated)


def test_approved_file_actions_cover_their_targets():
    for kind in ("FILE_WRITE", "FILE_DELETE", "FILE_MOVE"):
        r = run([call("a")], [dec("a", kind, "x.py")], diff=["x.py", "y.py"])
        assert paths(r) == ["y.py"]


def test_denied_file_decision_does_not_cover_path():
    r = run(decisions=[dec("a", "FILE_WRITE", "x.py", decision="DENIED")], diff=["x.py"])
    assert paths(r) == ["x.py"]


def test_policy_allowed_file_targets_cover_diff_paths_at_routine_and_yolo():
    for level in ("ROUTINE", "YOLO"):
        for kind in ("edit", "delete", "move"):
            r = run([call("p", kind, target="x.py")], autonomy=level, policy=Policy(allow={"p"}),
                    diff=["x.py", "y.py"])
            assert paths(r) == ["y.py"], (level, kind)


def test_policy_allowed_target_does_not_cover_at_ask():
    r = run([call("p", target="x.py")], autonomy="ASK", policy=Policy(allow={"p"}), diff=["x.py"])
    assert paths(r) == ["x.py"]


def test_approved_command_covers_any_path_at_ask():
    r = run([call("c", "execute")], [dec("c", "COMMAND_EXEC", "make")], diff=["a", "b/c"])
    assert paths(r) == []


def test_non_command_decision_does_not_explain_other_paths():
    r = run([call("a")], [dec("a", "FILE_WRITE", "x")], diff=["other"])
    assert paths(r) == ["other"]


def test_policy_allowed_command_covers_paths_at_routine():
    r = run([call("c", "execute")], autonomy="ROUTINE", policy=Policy(allow={"c"}), diff=["a", "b"])
    assert paths(r) == []


def test_policy_allowed_command_does_not_cover_at_ask():
    r = run([call("c", "execute")], autonomy="ASK", policy=Policy(allow={"c"}), diff=["a"])
    assert paths(r) == ["a"]


def test_non_allowed_command_does_not_cover():
    r = run([call("c", "execute")], autonomy="ROUTINE", diff=["a"])
    assert paths(r) == ["a"]


def test_diff_ignore_patterns_cover_paths():
    r = run(diff=["build/a.o", "keep.py", "x.pyc"], diff_ignore=["build/*", "*.pyc"])
    assert paths(r) == ["keep.py"]


def test_empty_inputs():
    r = run()
    assert r.classifications == [] and r.ungated == []


# ---- Req 25.8 critical scopes ------------------------------------------------

def test_critical_scope_path_ungated_despite_policy_allowed_command():
    r = run([call("c", "execute")], autonomy="ROUTINE", policy=Policy(allow={"c"}),
            diff=["secrets/k", "ok.txt"], critical_scopes=["secrets/*"])
    assert paths(r) == ["secrets/k"]
    assert [u.reason for u in r.ungated if u.source == "work_diff"] == ["CRITICAL_SCOPE"]


def test_critical_scope_path_covered_by_approved_file_action():
    r = run([call("a")], [dec("a", "FILE_WRITE", "secrets/k")], autonomy="ROUTINE",
            diff=["secrets/k"], critical_scopes=["secrets/*"])
    assert paths(r) == []


def test_critical_scope_path_covered_by_policy_allowed_file_action():
    r = run([call("p", target="secrets/k")], autonomy="YOLO", policy=Policy(allow={"p"}),
            diff=["secrets/k"], critical_scopes=["secrets/*"])
    assert paths(r) == []


def test_critical_scope_ignored_at_ask():
    r = run([call("c", "execute")], [dec("c", "COMMAND_EXEC", "make")], autonomy="ASK",
            diff=["secrets/k"], critical_scopes=["secrets/*"])
    assert paths(r) == []


# ---- Req 10.4 suspension -----------------------------------------------------

def test_suspend_is_default_and_alert_disables():
    assert ungated.should_suspend({})
    assert ungated.should_suspend({"on_ungated": "suspend"})
    assert not ungated.should_suspend({"on_ungated": "alert"})


def test_prompts_blocked_until_entries_resolved():
    assert ungated.prompts_blocked(1, {})
    assert not ungated.prompts_blocked(0, {})
    assert not ungated.prompts_blocked(3, {"on_ungated": "alert"})


# ---- record shape (Req 10.3) -------------------------------------------------

def test_record_fields():
    r = run([call("u")], diff=["z"])
    for u in r.ungated:
        assert u.defer_reason == "UNGATED_ACTION"
        assert u.ledger_status == "PINNED_UNRESOLVED"
        assert u.notice_code == "UNGATED_ACTION"
        assert u.earcon == "ALERT_CONFLICT"
