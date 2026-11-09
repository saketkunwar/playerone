"""Loader for ``verification/pipeline.toml`` (design "Configuration", PipelineConfig).

A missing file means defaults. A file that cannot be read or does not validate raises
``PipelineConfigError``; the post gate turns that into FAILED so a broken config never weakens
the gate. No LLM calls, no secrets.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, ValidationError

PIPELINE_CONFIG_PATH = "verification/pipeline.toml"


class PipelineConfigError(Exception):
    """pipeline.toml exists but cannot be used."""


class PipelineConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    builder_model: str | None = None
    agent_model: str | None = None
    token_budget_per_task: int | None = None
    mutation_threshold: float = 0.85
    hook_timeouts_s: dict[str, int] = Field(default_factory=lambda: {"pre": 900, "post": 1800})
    price_per_mtok_usd: dict[str, tuple[float, float]] = Field(default_factory=dict)
    # Deprecated and ignored: mutation testing no longer decides PASSED/FAILED for any task.
    # Still accepted so existing pipeline.toml files keep loading (the model forbids extra keys).
    mutation_report_only_tasks: list[str] = Field(default_factory=list)
    # Used only by ``python -m capme_verification.mutation_report``.
    mutation_shards: int | None = Field(default=None, ge=1)
    mutation_shard_budget_s: int = Field(default=480, ge=1)


def load_pipeline_config(repo: Path) -> PipelineConfig:
    path = repo / PIPELINE_CONFIG_PATH
    if not path.exists():
        return PipelineConfig()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        return PipelineConfig.model_validate(data)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValidationError) as exc:
        raise PipelineConfigError(f"{PIPELINE_CONFIG_PATH}: {type(exc).__name__}") from exc
