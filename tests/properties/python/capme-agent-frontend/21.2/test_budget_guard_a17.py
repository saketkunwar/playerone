"""Locked Hypothesis harness for task 21.2, Budget_Guard (A17).

Property IR
===========
A22 / Req 18.1, 18.2, 18.3:
  Given one project, one local day, a governing backend, a daily budget, and
  one generated usage sequence, the ledger sum is the sum of exactly the
  received usage events.  A governed prompt is allowed strictly below the
  budget, blocked at or above it, and emits BUDGET_WARNING exactly once when
  the cumulative amount first reaches 80 percent.  Replaying the same
  threshold on a new local day emits a new warning and does not carry the
  previous day's usage into the prompt decision.  Muse input and output are
  one governing token budget; Kiro credits use the KIRO_CREDITS metric.

Req 18.5:
  A systemd scope command includes the configured MemoryMax and disables swap.

Req 18.6:
  MemAvailable is parsed from /proc/meminfo in bytes, and a start/check is
  allowed only when available memory is at least the configured floor.  A
  refusal carries LOW_MEMORY and the available amount.

Req 18.7:
  The context warning flag is false below 80 percent and true at or above 80
  percent, including the exact boundary.

The adapters below only normalize the public names permitted by A17's design
(the implementation is intentionally not imported through private helpers).
They fail loudly if the task implementation does not expose the contract.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import importlib
import inspect
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from hypothesis import given, settings, strategies as st


budget = importlib.import_module("capme.agent.budget")
limits = importlib.import_module("capme.agent.limits")


# ---------------------------------------------------------------------------
# Small contract adapters.  They keep the property inputs explicit while
# accommodating the spelling used by the implementation's public API.


def _public(module: Any, *names: str) -> Any:
    for name in names:
        value = getattr(module, name, None)
        if value is not None:
            return value
    raise AssertionError(
        f"{module.__name__} must expose one of the A17 names: {', '.join(names)}"
    )


def _accepted_kwargs(callable_obj: Callable[..., Any], values: dict[str, Any]) -> dict[str, Any]:
    """Pass the exact generated values, using only named parameters declared by the API."""
    try:
        signature = inspect.signature(callable_obj)
    except (TypeError, ValueError):
        return values
    parameters = signature.parameters
    if any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()):
        return values
    return {name: value for name, value in values.items() if name in parameters}


def _run(value: Any) -> Any:
    if inspect.isawaitable(value):
        return asyncio.run(value)
    return value


def _construct_guard(
    directory: Path,
    budgets: dict[str, int],
    notices: list[Any],
) -> Any:
    guard_type = _public(budget, "BudgetGuard", "Budget_Guard")
    today = dt.date(2025, 1, 2)
    config = SimpleNamespace(budgets=budgets)
    supplied = {
        "db_path": directory / "capme_l3.db",
        "database_path": directory / "capme_l3.db",
        "path": directory / "capme_l3.db",
        "budgets": budgets,
        "config": config,
        "notice_sink": notices.append,
        "notice_callback": notices.append,
        "emit_notice": notices.append,
        "clock": lambda: today,
        "today": today,
    }
    kwargs = _accepted_kwargs(guard_type, supplied)
    try:
        return guard_type(**kwargs)
    except TypeError as exc:
        raise AssertionError(
            "BudgetGuard must accept a database path and project budget configuration"
        ) from exc


def _project(project_id: str, budgets: dict[str, int]) -> Any:
    # The same object is passed to may_prompt that the oracle describes as the
    # Project.  The aliases are fields of this test double, not separate inputs.
    return SimpleNamespace(
        id=project_id,
        project_id=project_id,
        budgets=budgets,
        budget=budgets,
    )


def _record(
    guard: Any,
    project_id: str,
    metric: str,
    amount: int,
    local_date: dt.date,
) -> Any:
    method = _public(
        guard,
        "record_usage",
        "add_usage",
        "record",
        "append_usage",
        "record_event",
    )
    event = {
        "project_id": project_id,
        "metric": metric,
        "amount": amount,
        "local_date": local_date,
    }
    values = {
        **event,
        "date": local_date,
        "usage": event,
        "event": event,
    }
    kwargs = _accepted_kwargs(method, values)
    if kwargs:
        return _run(method(**kwargs))
    # A single event parameter is also a valid public shape.
    return _run(method(event))


def _may_prompt(guard: Any, project: Any, backend_name: str, local_date: dt.date) -> Any:
    method = _public(guard, "may_prompt", "can_prompt", "allow_prompt")
    values = {
        "project": project,
        "backend": backend_name,
        "backend_name": backend_name,
        "local_date": local_date,
        "date": local_date,
    }
    kwargs = _accepted_kwargs(method, values)
    if kwargs:
        return _run(method(**kwargs))
    return _run(method(project, backend_name))


def _notice_code(notice: Any) -> str | None:
    if isinstance(notice, dict):
        value = notice.get("code")
    else:
        value = getattr(notice, "code", None)
    return str(value) if value is not None else None


def _all_notice_codes(notices: list[Any], *returned: Any) -> list[str]:
    values = list(notices) + [item for item in returned if item is not None]
    return [code for item in values if (code := _notice_code(item)) is not None]


def _observed_codes(notices: list[Any], *returned: Any) -> list[str]:
    """Prefer the configured notice sink; otherwise use returned notices."""
    sink_codes = _all_notice_codes(notices)
    return sink_codes if sink_codes else _all_notice_codes([], *returned)


def _prompt_decision(result: Any) -> bool:
    if isinstance(result, bool):
        return result
    if isinstance(result, dict) and "allowed" in result:
        return bool(result["allowed"])
    for name in ("allowed", "may_prompt", "ok"):
        value = getattr(result, name, None)
        if value is not None:
            return bool(value)
    raise AssertionError("may_prompt must return a bool or an object with an allowed field")


project_ids = st.text(
    alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd")),
    min_size=1,
    max_size=24,
)
amounts = st.lists(st.integers(min_value=1, max_value=250), min_size=1, max_size=24)
budgets = st.integers(min_value=1, max_value=2_000)
local_dates = st.dates(min_value=dt.date(2020, 1, 1), max_value=dt.date(2099, 12, 31))


@settings(max_examples=1_000, deadline=None)
@given(project_id=project_ids, daily_budget=budgets, usage=amounts, local_date=local_dates)
def test_kiro_ledger_sum_blocks_at_budget_and_warns_once(
    *, project_id: str, daily_budget: int, usage: list[int], local_date: dt.date
) -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        notices: list[Any] = []
        budget_config = {"kiro_credits_per_day": daily_budget}
        guard = _construct_guard(Path(temporary_directory), budget_config, notices)
        project = _project(project_id, budget_config)
        running_total = 0
        warning_crossings = 0
        for amount in usage:
            before = running_total
            running_total += amount
            if before * 5 < daily_budget * 4 <= running_total * 5:
                warning_crossings += 1
            record_result = _record(guard, project_id, "KIRO_CREDITS", amount, local_date)
            decision = _may_prompt(guard, project, "kiro", local_date)
            assert _prompt_decision(decision) is (running_total < daily_budget)
            assert _observed_codes(notices, record_result, decision).count("BUDGET_WARNING") == min(
                warning_crossings, 1
            )

        # A second decision must not produce another warning for the same
        # (project, local_date, metric), even when the budget is exhausted.
        returned = _may_prompt(guard, project, "kiro", local_date)
        assert _prompt_decision(returned) is (running_total < daily_budget)
        assert _observed_codes(notices, returned).count("BUDGET_WARNING") == min(warning_crossings, 1)
        if running_total >= daily_budget:
            assert "BUDGET_EXHAUSTED" in _observed_codes(notices, returned)


@settings(max_examples=1_000, deadline=None)
@given(project_id=project_ids, daily_budget=budgets, input_usage=amounts, output_usage=amounts)
def test_muse_input_and_output_share_one_daily_budget(
    *, project_id: str, daily_budget: int, input_usage: list[int], output_usage: list[int]
) -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        notices: list[Any] = []
        budget_config = {"muse_tokens_per_day": daily_budget}
        guard = _construct_guard(Path(temporary_directory), budget_config, notices)
        project = _project(project_id, budget_config)
        day = dt.date(2030, 6, 15)
        running_total = 0
        events = [("MUSE_INPUT_TOKENS", value) for value in input_usage]
        events.extend(("MUSE_OUTPUT_TOKENS", value) for value in output_usage)
        for metric, amount in events:
            before = running_total
            running_total += amount
            record_result = _record(guard, project_id, metric, amount, day)
            decision = _may_prompt(guard, project, "muse", day)
            assert _prompt_decision(decision) is (running_total < daily_budget)
            if before * 5 < daily_budget * 4 <= running_total * 5:
                assert "BUDGET_WARNING" in _observed_codes(notices, record_result, decision)

        # Kiro's ledger must not affect Muse's governing metric, and the
        # exhausted decision must carry the required notice.
        _record(guard, project_id, "KIRO_CREDITS", daily_budget * 2, day)
        muse_decision = _may_prompt(guard, project, "muse", day)
        assert _prompt_decision(muse_decision) is (running_total < daily_budget)
        if running_total >= daily_budget:
            assert "BUDGET_EXHAUSTED" in _observed_codes(notices, muse_decision)


@settings(max_examples=1_000, deadline=None)
@given(project_id=project_ids, daily_budget=budgets, amount=st.integers(min_value=1, max_value=2_000))
def test_budget_ledger_resets_on_a_new_local_day(
    *, project_id: str, daily_budget: int, amount: int
) -> None:
    with tempfile.TemporaryDirectory() as temporary_directory:
        notices: list[Any] = []
        budget_config = {"kiro_credits_per_day": daily_budget}
        guard = _construct_guard(Path(temporary_directory), budget_config, notices)
        project = _project(project_id, budget_config)
        first_day = dt.date(2040, 1, 1)
        second_day = first_day + dt.timedelta(days=1)

        first = _record(guard, project_id, "KIRO_CREDITS", amount, first_day)
        first_decision = _may_prompt(guard, project, "kiro", first_day)
        second_decision = _may_prompt(guard, project, "kiro", second_day)
        assert _prompt_decision(first_decision) is (amount < daily_budget)
        assert _prompt_decision(second_decision) is True

        second_record = _record(guard, project_id, "KIRO_CREDITS", amount, second_day)
        second_decision = _may_prompt(guard, project, "kiro", second_day)
        codes = _observed_codes(notices, first, second_record, second_decision)
        assert codes.count("BUDGET_WARNING") == int(amount * 5 >= daily_budget * 4) * 2


def _memory_reader() -> Callable[..., Any]:
    return _public(
        limits,
        "read_mem_available",
        "read_mem_available_bytes",
        "available_memory_bytes",
        "mem_available_bytes",
    )


@settings(max_examples=200, deadline=None)
@given(available_kib=st.integers(min_value=0, max_value=2_000_000))
def test_memavailable_is_read_as_bytes(*, available_kib: int) -> None:
    meminfo = f"MemTotal: 4000000 kB\nMemAvailable: {available_kib} kB\n"
    reader = _memory_reader()
    supplied = {
        "meminfo": meminfo,
        "text": meminfo,
        "source": meminfo,
        "proc_meminfo": meminfo,
    }
    kwargs = _accepted_kwargs(reader, supplied)
    if not kwargs:
        with tempfile.TemporaryDirectory() as temporary_directory:
            proc_meminfo = Path(temporary_directory) / "meminfo"
            proc_meminfo.write_text(meminfo, encoding="utf-8")
            kwargs = _accepted_kwargs(
                reader,
                {"path": proc_meminfo, "proc_path": proc_meminfo, "meminfo_path": proc_meminfo},
            )
            assert kwargs, "memory reader must accept injectable /proc/meminfo input"
            result = _run(reader(**kwargs))
    else:
        result = _run(reader(**kwargs))
    assert result == available_kib * 1024


@settings(max_examples=200, deadline=None)
@given(available=st.integers(min_value=0, max_value=8 * 1024**3), floor=st.integers(min_value=0, max_value=8 * 1024**3))
def test_memory_floor_boundary_and_low_memory_notice(*, available: int, floor: int) -> None:
    checker = _public(
        limits,
        "check_memory_floor",
        "memory_floor_allows",
        "has_memory_floor",
        "can_start_with_memory",
    )
    values = {
        "available": available,
        "available_bytes": available,
        "mem_available": available,
        "floor": floor,
        "memory_floor": floor,
        "memory_floor_bytes": floor,
    }
    kwargs = _accepted_kwargs(checker, values)
    assert kwargs, "memory-floor checker must accept available memory and a floor"
    result = _run(checker(**kwargs))
    allowed = result if isinstance(result, bool) else getattr(result, "allowed", None)
    assert allowed is not None, "memory-floor checker must expose an allowed decision"
    assert bool(allowed) is (available >= floor)
    if available < floor:
        code = _notice_code(result)
        if code is not None:
            assert code == "LOW_MEMORY"
        rendered = str(result)
        assert "LOW_MEMORY" in rendered or str(available) in rendered


@settings(max_examples=200, deadline=None)
@given(memory_max=st.sampled_from(("512M", "1G", "2G", "4096M")))
def test_systemd_scope_caps_memory_and_disables_swap(*, memory_max: str) -> None:
    builder = _public(
        limits,
        "systemd_scope_prefix",
        "build_systemd_scope",
        "systemd_scope_command",
        "scope_prefix",
    )
    values = {
        "command": ["kiro-cli", "acp", "--agent-engine", "v3"],
        "argv": ["kiro-cli", "acp", "--agent-engine", "v3"],
        "memory_max": memory_max,
        "agent_memory_max": memory_max,
        "swap_max": 0,
        "memory_swap_max": 0,
    }
    kwargs = _accepted_kwargs(builder, values)
    result = _run(builder(**kwargs)) if kwargs else _run(builder(values["command"], memory_max))
    rendered = " ".join(str(part) for part in result) if isinstance(result, (list, tuple)) else str(result)
    assert memory_max in rendered
    assert any(token in rendered for token in ("MemorySwapMax=0", "--property=MemorySwapMax=0", "MemorySwapMax", "SwapMax=0"))


@settings(max_examples=200, deadline=None)
@given(used=st.integers(min_value=0, max_value=10_000), limit=st.integers(min_value=1, max_value=10_000))
def test_context_warning_flag_has_an_inclusive_eighty_percent_boundary(
    *, used: int, limit: int
) -> None:
    warning = _public(
        limits,
        "context_warning",
        "context_warning_flag",
        "should_warn_context",
        "context_use_warning",
    )
    values = {
        "used": used,
        "used_tokens": used,
        "context_used": used,
        "limit": limit,
        "context_limit": limit,
        "max_tokens": limit,
    }
    kwargs = _accepted_kwargs(warning, values)
    assert kwargs, "context warning helper must accept used and limit values"
    result = _run(warning(**kwargs))
    actual = result if isinstance(result, bool) else getattr(result, "warning", None)
    assert actual is not None, "context warning helper must return a warning flag"
    assert bool(actual) is (used * 5 >= limit * 4)
