"""Vanilla tests for Budget_Guard and limits (Req 18.1, 18.2, 18.3, 18.5, 18.6, 18.7)."""
import datetime as dt
from types import SimpleNamespace

import pytest

from capme.agent.budget import (
    BUDGET_EXHAUSTED, BUDGET_WARNING, KIRO_CREDITS, MUSE_INPUT_TOKENS, MUSE_OUTPUT_TOKENS, BudgetGuard,
)
from capme.agent.limits import (
    check_memory_floor, context_warning, parse_mem_available, read_mem_available, scoped_command,
)

DAY = dt.date(2026, 1, 10)
P = SimpleNamespace(id="p1")


def make(tmp_path, budgets=None, sink=None):
    return BudgetGuard(tmp_path / "b.db", budgets or {}, sink, clock=lambda: DAY)


def test_usage_sums_per_project_and_day(tmp_path):
    g = make(tmp_path)
    g.record_usage("p1", KIRO_CREDITS, 3)
    g.record_usage("p1", KIRO_CREDITS, 4)
    g.record_usage("p2", KIRO_CREDITS, 100)
    g.record_usage("p1", KIRO_CREDITS, 50, dt.date(2026, 1, 9))
    assert g.usage("p1", DAY, (KIRO_CREDITS,)) == 7


def test_muse_tokens_sum_input_and_output(tmp_path):
    g = make(tmp_path)
    g.record_usage("p1", MUSE_INPUT_TOKENS, 10)
    g.record_usage("p1", MUSE_OUTPUT_TOKENS, 5)
    assert g.usage("p1", DAY, (MUSE_INPUT_TOKENS, MUSE_OUTPUT_TOKENS)) == 15


def test_warning_at_80_percent_once_per_day(tmp_path):
    seen = []
    g = make(tmp_path, {"kiro_credits_per_day": 100}, seen.append)
    assert g.record_usage("p1", KIRO_CREDITS, 79) is None
    n = g.record_usage("p1", KIRO_CREDITS, 1)
    assert n["code"] == BUDGET_WARNING
    assert g.record_usage("p1", KIRO_CREDITS, 5) is None
    assert [x["code"] for x in seen] == [BUDGET_WARNING]
    # next day warns again
    nxt = dt.date(2026, 1, 11)
    assert g.record_usage("p1", KIRO_CREDITS, 90, nxt)["code"] == BUDGET_WARNING


def test_warning_per_budget_and_project(tmp_path):
    g = make(tmp_path, {"kiro_credits_per_day": 10, "muse_tokens_per_day": 10})
    assert g.record_usage("p1", KIRO_CREDITS, 9)
    assert g.record_usage("p1", MUSE_INPUT_TOKENS, 9)
    assert g.record_usage("p2", KIRO_CREDITS, 9)


def test_no_warning_when_unlimited(tmp_path):
    g = make(tmp_path)
    assert g.record_usage("p1", KIRO_CREDITS, 10**9) is None


def test_may_prompt_blocks_at_budget_kiro(tmp_path):
    seen = []
    g = make(tmp_path, {"kiro_credits_per_day": 10}, seen.append)
    g.record_usage("p1", KIRO_CREDITS, 9)
    assert g.may_prompt(P, "kiro")
    g.record_usage("p1", KIRO_CREDITS, 1)
    d = g.may_prompt(P, "kiro")
    assert not d and d.code == BUDGET_EXHAUSTED
    assert seen[-1]["code"] == BUDGET_EXHAUSTED


@pytest.mark.parametrize("backend", ["muse", "presenter", "direct", "Presenter"])
def test_muse_family_blocked_by_token_budget(tmp_path, backend):
    g = make(tmp_path, {"muse_tokens_per_day": 10})
    g.record_usage("p1", MUSE_INPUT_TOKENS, 6)
    g.record_usage("p1", MUSE_OUTPUT_TOKENS, 4)
    assert not g.may_prompt(P, backend)
    assert g.may_prompt(P, "kiro")


def test_kiro_budget_does_not_block_muse(tmp_path):
    g = make(tmp_path, {"kiro_credits_per_day": 1})
    g.record_usage("p1", KIRO_CREDITS, 5)
    assert g.may_prompt(P, "muse")


def test_unblocked_next_day_and_other_project(tmp_path):
    g = make(tmp_path, {"kiro_credits_per_day": 1})
    g.record_usage("p1", KIRO_CREDITS, 5)
    assert not g.may_prompt(P, "kiro")
    assert g.may_prompt(P, "kiro", dt.date(2026, 1, 11))
    assert g.may_prompt(SimpleNamespace(id="p2"), "kiro")


def test_raising_budget_unblocks(tmp_path):
    g = make(tmp_path, {"kiro_credits_per_day": 1})
    g.record_usage("p1", KIRO_CREDITS, 5)
    assert not g.may_prompt(P, "kiro")
    proj = SimpleNamespace(id="p1", budgets={"kiro_credits_per_day": 50})
    assert g.may_prompt(proj, "kiro")


def test_null_budget_unlimited_and_unknown_backend(tmp_path):
    g = make(tmp_path)
    g.record_usage("p1", KIRO_CREDITS, 10**6)
    assert g.may_prompt(P, "kiro")
    assert g.may_prompt(P, "other")


def test_persists_across_instances(tmp_path):
    g = make(tmp_path, {"kiro_credits_per_day": 5})
    g.record_usage("p1", KIRO_CREDITS, 5)
    g.close()
    assert not make(tmp_path, {"kiro_credits_per_day": 5}).may_prompt(P, "kiro")


# limits
MEMINFO = "MemTotal:       16000000 kB\nMemFree:  100 kB\nMemAvailable:    4096 kB\nBuffers: 1 kB\n"


def test_parse_mem_available():
    assert parse_mem_available(MEMINFO) == 4096 * 1024


def test_parse_mem_available_missing():
    with pytest.raises(ValueError):
        parse_mem_available("MemTotal: 1 kB\n")


def test_read_from_text_and_file(tmp_path):
    assert read_mem_available(MEMINFO) == 4096 * 1024
    f = tmp_path / "meminfo"
    f.write_text(MEMINFO)
    assert read_mem_available(path=f) == 4096 * 1024


def test_memory_floor():
    floor = 2 * 1024**3
    assert check_memory_floor(floor, floor).allowed
    d = check_memory_floor(floor - 1, floor)
    assert not d and d.code == "LOW_MEMORY" and d.available == floor - 1
    assert str(floor - 1) in d.message
    assert check_memory_floor(floor).allowed


def test_scoped_command():
    cmd = scoped_command(["kiro-cli", "acp"])
    assert cmd[:3] == ["systemd-run", "--user", "--scope"]
    assert "MemoryMax=2G" in cmd and "MemorySwapMax=0" in cmd
    assert cmd[-2:] == ["kiro-cli", "acp"]
    assert "MemoryMax=3G" in scoped_command(["x"], "3G")


@pytest.mark.parametrize("used,limit,expected", [(79, 100, False), (80, 100, True), (100, 100, True), (1, 0, False)])
def test_context_warning(used, limit, expected):
    assert context_warning(used, limit) is expected
