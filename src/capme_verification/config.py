"""VerificationSettings (design "Configuration"; Req 24.32, 24.33, 24.35, 24.36, 24.41).

Reads environment variable names only. Secret values are held as ``SecretStr``
and are never printed.
"""
from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

DEFAULT_LOG_PATH = Path("verification/log/verification_log.jsonl")

ModelRole = Literal["BUILDER", "VERIFIER", "ARBITER"]


class SettingsError(ValueError):
    """The verification configuration is unusable. The message names the condition, never a secret."""


class VerificationSettings(BaseSettings):
    """Environment-driven configuration of the Verification_MCP and the hooks."""

    model_config = SettingsConfigDict(env_prefix="", extra="ignore", case_sensitive=True)

    LANGFUSE_PUBLIC_KEY: SecretStr | None = None
    LANGFUSE_SECRET_KEY: SecretStr | None = None
    LANGFUSE_HOST: str | None = None
    VERIFICATION_LOG_PATH: Path = DEFAULT_LOG_PATH
    VERIFICATION_PROJECT_ID: str
    VERIFICATION_BUILDER_MODEL: str
    VERIFICATION_VERIFIER_MODEL: str
    VERIFICATION_ARBITER_MODEL: str

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Read only the mapping given to the constructor, never ``os.environ``."""
        return (init_settings,)

    @field_validator("VERIFICATION_LOG_PATH", mode="before")
    @classmethod
    def _empty_log_path_is_default(cls, v: object) -> object:
        return DEFAULT_LOG_PATH if v is None or v == "" else v

    @field_validator("LANGFUSE_HOST", mode="before")
    @classmethod
    def _empty_host_is_none(cls, v: object) -> object:
        return None if v == "" else v

    @field_validator("VERIFICATION_PROJECT_ID")
    @classmethod
    def _project_id_non_empty(cls, v: str) -> str:
        if v.strip() == "":
            raise ValueError("VERIFICATION_PROJECT_ID is not set")
        return v

    @model_validator(mode="after")
    def _models_set_and_distinct(self) -> Self:
        names = {
            "VERIFICATION_BUILDER_MODEL": self.VERIFICATION_BUILDER_MODEL,
            "VERIFICATION_VERIFIER_MODEL": self.VERIFICATION_VERIFIER_MODEL,
            "VERIFICATION_ARBITER_MODEL": self.VERIFICATION_ARBITER_MODEL,
        }
        for name, value in names.items():
            if value.strip() == "":
                raise ValueError(f"{name} is not set")
        items = list(names.items())
        for i, (n1, v1) in enumerate(items):
            for n2, v2 in items[i + 1 :]:
                if v1 == v2:
                    raise ValueError(f"{n1} and {n2} must differ")
        return self

    def model_for_role(self, role: ModelRole) -> str:
        """Declared model of a Model_Role (Req 24.36)."""
        if role == "BUILDER":
            return self.VERIFICATION_BUILDER_MODEL
        if role == "VERIFIER":
            return self.VERIFICATION_VERIFIER_MODEL
        return self.VERIFICATION_ARBITER_MODEL


def _describe(err: ValidationError) -> str:
    parts: list[str] = []
    for e in err.errors():
        loc = ".".join(str(p) for p in e["loc"])
        if e["type"] == "missing":
            parts.append(f"{loc} is not set")
        elif loc:
            parts.append(f"{loc}: {e['msg'].removeprefix('Value error, ')}")
        else:
            parts.append(e["msg"].removeprefix("Value error, "))
    return "; ".join(parts)


def load_settings(env: Mapping[str, str] | None = None) -> VerificationSettings:
    """Build settings from ``env`` (default ``os.environ``).

    Only the mapping passed in is read; ``os.environ`` is consulted only when
    ``env`` is None.

    Raises ``SettingsError`` naming the missing variable or the failed condition.
    The caller refuses to start (MCP server exit 1, PreTaskExec_Hook exit 2).
    """
    source = os.environ if env is None else env
    names = VerificationSettings.model_fields.keys()
    values: dict[str, Any] = {k: source[k] for k in names if k in source}
    try:
        return VerificationSettings(**values)
    except ValidationError as err:
        raise SettingsError(_describe(err)) from None
