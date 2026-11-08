"""Settings (design component 20; Req 23.6, 23.7).

Secrets come only from environment variables or the git-ignored secrets file
(``CAPME_SECRETS_FILE``, default ``config/secrets.env``). Environment variables
win over the file. Errors name the failed condition, never a value.
"""

from __future__ import annotations

import os
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, SecretStr

from capme.security.redact import RedactionConfigError, validate_secret_values

MIN_TOKEN_LENGTH = 32
DEFAULT_SECRETS_FILE = "config/secrets.env"
SECRET_KEYS = (
    "CAPME_BEARER_TOKEN",
    "ANTHROPIC_API_KEY",
    "LANGFUSE_PUBLIC_KEY",
    "LANGFUSE_SECRET_KEY",
    "JEV_API_KEY",
)


class ConfigError(Exception):
    """Startup refusal. The message names the condition and never a secret value."""


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    env: Literal["dev", "test", "prod"] = "dev"
    bearer_token: SecretStr
    anthropic_api_key: SecretStr | None = None
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    jev_api_key: SecretStr | None = None
    langfuse_host: str | None = None
    llm_provider: str = "anthropic"
    llm_model: str | None = None
    llm_max_tokens: int = 4096
    ollama_host: str = "http://localhost:11434"
    jev_provider: str | None = None
    session_idle_s: int = 1800
    bind_address: str | None = None
    tls_cert: str | None = None
    tls_key: str | None = None
    user_tz: str | None = None
    secrets_file: str = DEFAULT_SECRETS_FILE

    def secret_values(self) -> tuple[str, ...]:
        """All configured secret values, for the redactor."""
        candidates = (
            self.bearer_token,
            self.anthropic_api_key,
            self.langfuse_public_key,
            self.langfuse_secret_key,
            self.jev_api_key,
        )
        return tuple(s.get_secret_value() for s in candidates if s is not None)


def parse_secrets_file(path: Path) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines; ``#`` comments, blanks, optional ``export`` and quotes."""
    result: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export "):].lstrip()
        key, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.strip()] = value
    return result


def is_tracked_by_git(path: Path, repo_dir: Path | None = None) -> bool:
    """True when ``git ls-files --error-unmatch <path>`` exits 0."""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "--error-unmatch", str(path)],
            cwd=repo_dir,
            capture_output=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0


def _int(env: Mapping[str, str], key: str, default: int) -> int:
    raw = env.get(key)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw)
    except ValueError:
        raise ConfigError(f"{key} is not an integer") from None
    if value <= 0:
        raise ConfigError(f"{key} must be positive")
    return value


def _opt(env: Mapping[str, str], key: str) -> str | None:
    raw = env.get(key)
    return raw if raw else None


def _secret(env: Mapping[str, str], key: str) -> SecretStr | None:
    raw = env.get(key)
    return SecretStr(raw) if raw else None


def load_settings(
    environ: Mapping[str, str] | None = None,
    *,
    repo_dir: Path | None = None,
    check_git: bool = True,
) -> Settings:
    """Load and validate settings; raise ``ConfigError`` on any startup refusal."""
    env_vars: Mapping[str, str] = os.environ if environ is None else environ
    secrets_path = Path(env_vars.get("CAPME_SECRETS_FILE") or DEFAULT_SECRETS_FILE)
    if repo_dir is not None and not secrets_path.is_absolute():
        secrets_path = repo_dir / secrets_path

    merged: dict[str, str] = {}
    if secrets_path.is_file():
        if check_git and is_tracked_by_git(secrets_path, repo_dir):
            raise ConfigError("secrets file is tracked by git")
        try:
            merged.update(parse_secrets_file(secrets_path))
        except (OSError, UnicodeDecodeError):
            raise ConfigError("secrets file cannot be read") from None
    # Environment variables take precedence over the secrets file.
    merged.update({k: v for k, v in env_vars.items() if v != "" or k not in merged})

    token = merged.get("CAPME_BEARER_TOKEN", "")
    if not token:
        raise ConfigError("CAPME_BEARER_TOKEN is unset or empty")
    if len(token) < MIN_TOKEN_LENGTH:
        raise ConfigError(f"CAPME_BEARER_TOKEN is shorter than {MIN_TOKEN_LENGTH} characters")

    env_name = merged.get("CAPME_ENV") or "dev"
    if env_name not in ("dev", "test", "prod"):
        raise ConfigError("CAPME_ENV must be one of dev, test, prod")

    jev_provider = _opt(merged, "JEV_PROVIDER")
    if env_name in ("dev", "test") and (
        (jev_provider is not None and jev_provider != "ollama") or merged.get("JEV_API_KEY")
    ):
        raise ConfigError("hosted Jev provider configured in dev/test")

    settings = Settings(
        env=env_name,  # type: ignore[arg-type]  # validated above
        bearer_token=SecretStr(token),
        anthropic_api_key=_secret(merged, "ANTHROPIC_API_KEY"),
        langfuse_public_key=_secret(merged, "LANGFUSE_PUBLIC_KEY"),
        langfuse_secret_key=_secret(merged, "LANGFUSE_SECRET_KEY"),
        jev_api_key=_secret(merged, "JEV_API_KEY"),
        langfuse_host=_opt(merged, "LANGFUSE_HOST"),
        llm_provider=_opt(merged, "CAPME_LLM_PROVIDER") or "anthropic",
        llm_model=_opt(merged, "CAPME_LLM_MODEL"),
        llm_max_tokens=_int(merged, "CAPME_LLM_MAX_TOKENS", 4096),
        ollama_host=_opt(merged, "OLLAMA_HOST") or "http://localhost:11434",
        jev_provider=jev_provider,
        session_idle_s=_int(merged, "CAPME_SESSION_IDLE_S", 1800),
        bind_address=_opt(merged, "CAPME_BIND_ADDRESS"),
        tls_cert=_opt(merged, "CAPME_TLS_CERT"),
        tls_key=_opt(merged, "CAPME_TLS_KEY"),
        user_tz=_opt(merged, "CAPME_USER_TZ"),
        secrets_file=str(secrets_path),
    )
    try:
        validate_secret_values(settings.secret_values())
    except RedactionConfigError as exc:
        raise ConfigError(str(exc)) from None
    return settings
