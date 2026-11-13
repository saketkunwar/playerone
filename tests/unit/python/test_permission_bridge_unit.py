from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from capme.agent.models import Selected
from capme.agent.permission import (
    ActionKind, PermissionBridge, RiskTier, agent_floor, build_action, clip300, resolve_option,
)


class _Fs:
    realpath = staticmethod(lambda p: str(Path(p).resolve()))
    exists = staticmethod(lambda p: Path(p).exists())
    is_file = staticmethod(lambda p: Path(p).is_file())
    read_bytes = staticmethod(lambda p: Path(p).read_bytes())


def _req(kind: str, raw: dict[str, Any]) -> Any:
    return SimpleNamespace(tool_call=SimpleNamespace(kind=kind, raw_input=raw, locations=[], _meta={}), _meta={})


def test_action_kinds_and_outside(tmp_path: Path) -> None:
    a = build_action(_req("edit", {"path": "/etc/x", "text": "t"}), tmp_path, _Fs())
    assert a.action_kind is ActionKind.FILE_WRITE and a.target_scope.startswith("outside:")
    assert a.state_before == "ABSENT"
    assert build_action(_req("edit", {}), tmp_path, _Fs()).action_kind is ActionKind.OTHER


def test_floor_and_options() -> None:
    assert agent_floor(ActionKind.FILE_WRITE, False, RiskTier.LOW) == RiskTier.LOW
    assert agent_floor(ActionKind.NETWORK, False, RiskTier.NONE) == RiskTier.MEDIUM
    assert agent_floor(ActionKind.FILE_WRITE, True, RiskTier.NONE) == RiskTier.HIGH_CRITICAL
    assert resolve_option("bogus") == "reject_once"
    assert len(clip300("x" * 500)) == 300


def test_answer_at_most_once(tmp_path: Path) -> None:
    sent: list[Any] = []

    class Gw:
        async def answer_permission(self, s: str, r: Any, o: Any, **kw: Any) -> None:
            sent.append(o)

    async def noop(*a: Any) -> None:
        return None

    async def submit(p: Any, f: Any) -> None:
        return None

    b = PermissionBridge(Gw(), noop, submit, noop, noop, lambda: [], lambda: 0.0)
    async def run() -> None:
        await b.handle_request("s", 1, _req("delete", {"path": "a"}), tmp_path, _Fs())
        e = b._entries[("s", 1)]
        assert await b._answer(e, Selected(option_kind="reject_once"))
        assert not await b._answer(e, Selected(option_kind="allow_once"))
    asyncio.run(run())
    assert len(sent) == 1
