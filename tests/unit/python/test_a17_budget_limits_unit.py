import datetime as dt
from types import SimpleNamespace

from capme.agent.budget import BudgetGuard
from capme.agent.limits import check_memory_floor, context_warning, read_mem_available, systemd_scope_prefix


def test_warning_once_then_block(tmp_path):
    notices = []
    g = BudgetGuard(tmp_path / "l3.db", {"kiro_credits_per_day": 10}, notices.append)
    day = dt.date(2025, 1, 1)
    g.record_usage("p", "KIRO_CREDITS", 8, day)
    g.record_usage("p", "KIRO_CREDITS", 1, day)
    assert [n["code"] for n in notices] == ["BUDGET_WARNING"]
    p = SimpleNamespace(id="p", budgets={"kiro_credits_per_day": 10})
    assert g.may_prompt(p, "kiro", day).allowed
    g.record_usage("p", "KIRO_CREDITS", 1, day)
    assert not g.may_prompt(p, "kiro", day).allowed
    assert notices[-1]["code"] == "BUDGET_EXHAUSTED"
    g.close()


def test_limits():
    assert read_mem_available("MemAvailable: 4 kB\n") == 4096
    assert not check_memory_floor(1, 2).allowed
    assert context_warning(80, 100) and not context_warning(79, 100)
    assert "MemorySwapMax=0" in systemd_scope_prefix("1G")
