"""Mutation executors (design component 12)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from capme.csp.models import HitlProposal


class ExecutionResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ok: bool
    detail: str = ""


class MutationExecutor(Protocol):
    async def execute(self, p: HitlProposal) -> ExecutionResult: ...


class ExecutorRegistry:
    """Dispatches by ``target_resource`` prefix; the longest registered prefix wins."""

    def __init__(self) -> None:
        self._executors: dict[str, MutationExecutor] = {}

    def register(self, prefix: str, ex: MutationExecutor) -> None:
        self._executors[prefix] = ex

    def resolve(self, target_resource: str) -> MutationExecutor | None:
        matches = [k for k in self._executors if target_resource.startswith(k)]
        if not matches:
            return None
        return self._executors[max(matches, key=len)]

    async def execute(self, p: HitlProposal) -> ExecutionResult:
        ex = self.resolve(p.target_resource)
        if ex is None:
            return ExecutionResult(ok=False, detail="no executor registered")
        return await ex.execute(p)


class RecordOnlyExecutor:
    """v1 default: records the approved change and returns ok."""

    def __init__(self, sink: Callable[[HitlProposal], None] | None = None) -> None:
        self.records: list[HitlProposal] = []
        self._sink = sink

    async def execute(self, p: HitlProposal) -> ExecutionResult:
        self.records.append(p)
        if self._sink is not None:
            self._sink(p)
        return ExecutionResult(ok=True)
