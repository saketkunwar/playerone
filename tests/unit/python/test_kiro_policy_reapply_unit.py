"""Task 22.1: leaving ROUTINE or YOLO must never leave the permissive Policy_Profile active."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from capme.agent.backends.kiro.acp import RpcError
from capme.agent.backends.kiro.backend import AGENT_MODE_UNAVAILABLE, BackendFailed, KiroAcpBackend

pytestmark = pytest.mark.asyncio


def _state(modes: list[str], *, applied: str | None = "abc") -> Any:
    project = SimpleNamespace(autonomy="ASK", kiro_agent=None, kiro_mode="vibe")
    return SimpleNamespace(
        project=project, applied_policy=applied, session=SimpleNamespace(available_modes=modes)
    )


def _backend(applied: list[str], *, fail_apply: int = 0) -> tuple[KiroAcpBackend, list[str]]:
    be = KiroAcpBackend(kiro_bin="unused", scope_available=False)
    failures: list[str] = []
    remaining = {"n": fail_apply}

    async def apply_mode(st: Any, mode: str) -> None:
        if remaining["n"] > 0:
            remaining["n"] -= 1
            raise RpcError(-32000, "boom")
        applied.append(mode)

    async def fail(st: Any, code: str, message: str) -> BackendFailed:
        failures.append(code)
        return BackendFailed(code, message)

    be._apply_mode = apply_mode  # type: ignore[method-assign]
    be._fail = fail  # type: ignore[method-assign]
    return be, failures


async def test_downgrade_to_ask_reverts_the_mode_then_clears_the_applied_profile() -> None:
    applied: list[str] = []
    be, failures = _backend(applied)
    st = _state(["vibe", "spec"])
    await be._ensure_policy(st)
    assert applied == ["vibe"] and st.applied_policy is None and failures == []


async def test_downgrade_with_an_unadvertised_mode_fails_the_turn_and_keeps_the_profile_recorded() -> None:
    applied: list[str] = []
    be, failures = _backend(applied)
    st = _state(["spec"])
    with pytest.raises(BackendFailed) as info:
        await be._ensure_policy(st)
    assert info.value.code == AGENT_MODE_UNAVAILABLE == failures[0]
    assert applied == [] and st.applied_policy == "abc"


async def test_downgrade_where_the_mode_call_fails_is_retried_on_the_next_turn() -> None:
    applied: list[str] = []
    be, failures = _backend(applied, fail_apply=1)
    st = _state(["vibe"])
    with pytest.raises(BackendFailed):
        await be._ensure_policy(st)
    assert failures == [AGENT_MODE_UNAVAILABLE] and st.applied_policy == "abc"
    await be._ensure_policy(st)  # the next turn tries again and succeeds
    assert applied == ["vibe"] and st.applied_policy is None


async def test_ask_project_that_never_had_a_profile_does_nothing() -> None:
    applied: list[str] = []
    be, failures = _backend(applied)
    st = _state([], applied=None)
    await be._ensure_policy(st)
    assert applied == [] and failures == []
