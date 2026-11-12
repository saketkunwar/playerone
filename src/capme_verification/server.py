"""FastMCP server ``capme-verification`` (design "MCP server registration"; Req 24.1).

Thin wrappers over ``pipeline``. Registered so far: ``lock_harness``, ``run_locked_harness``,
``run_mutation_gate``, ``log_oracle_event``. Later tasks add the rest. No LLM calls (Req 24.34).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP

from capme_verification import pipeline, specs
from capme_verification.config import VerificationSettings
from capme_verification.schemas import (
    LockHarnessOut,
    LogEventOut,
    MutationOut,
    RunHarnessOut,
    ToolErrorOut,
)

SERVER_NAME = "capme-verification"


def build_server(settings: VerificationSettings, repo: Path | None = None) -> FastMCP:
    root = repo if repo is not None else Path.cwd()
    mcp = FastMCP(SERVER_NAME)

    @mcp.tool()
    def lock_harness(task_id: str, spec: str = specs.ENGINE) -> LockHarnessOut | ToolErrorOut:
        """Hash the harness files the Verifier_Compiler wrote for the task of ``spec``."""
        return pipeline.lock_harness(root, specs.ref(spec, task_id))

    @mcp.tool()
    def run_locked_harness(
        task_id: str, commit: str | None = None, spec: str = specs.ENGINE
    ) -> RunHarnessOut | ToolErrorOut:
        """Run the locked harness for the task of ``spec`` and report tampering and per-oracle results."""
        return pipeline.run_locked_harness(root, specs.ref(spec, task_id), commit)

    @mcp.tool()
    def run_mutation_gate(
        task_id: str, base: str, head: str, suite: Literal["hardened", "vanilla"],
        spec: str = specs.ENGINE,
    ) -> MutationOut | ToolErrorOut:
        """Report tool, not a gate: serial mutation test of the changed lines of base..head.

        Does not decide PASSED/FAILED and can take longer than the hook budget on wide diffs;
        `python -m capme_verification.mutation_report <task_id>` runs it sharded, with a budget.
        """
        return pipeline.run_mutation_gate(root, specs.ref(spec, task_id), base, head, suite)

    @mcp.tool()
    def log_oracle_event(event: dict[str, Any]) -> LogEventOut | ToolErrorOut:
        """Validate one event against the Verification_Log schema and append it."""
        return pipeline.log_oracle_event(settings, event)

    return mcp
