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
# Single source of the Muse defaults (design A19, Req 5.7); the provider imports these.
DEFAULT_MUSE_BASE_URL = "https://api.meta.ai"
DEFAULT_MUSE_AUTH_FILE = "~/.config/muse/auth.json"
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


# ---------------------------------------------------------------------------
# Agent front end sections (capme-agent-frontend A23; Req 23.1 to 23.4)
# ---------------------------------------------------------------------------

import re  # noqa: E402
import tomllib  # noqa: E402
from typing import Annotated, Any  # noqa: E402

from pydantic import Field, ValidationError, field_validator  # noqa: E402

_SIZE_RE = re.compile(r"^(\d+)([KMGT]?)$")
_SIZE_UNITS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}


def parse_size(value: str) -> int:
    """Parse ``"2G"``, ``"512M"``, ``"20M"`` or a plain byte count into bytes."""
    m = _SIZE_RE.match(value.strip().upper())
    if m is None:
        raise ValueError("size must look like 512M, 2G or a byte count")
    return int(m.group(1)) * _SIZE_UNITS[m.group(2)]


def _size_field(value: object, lo: int, hi: int) -> str:
    if not isinstance(value, str):
        raise ValueError("size must be a string such as '2G'")
    n = parse_size(value)
    if not lo <= n <= hi:
        raise ValueError(f"size must be between {lo} and {hi} bytes")
    return value


_MIB = 1024**2
_GIB = 1024**3


class AgentSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kiro_bin: str = Field(default="kiro-cli", min_length=1)
    default_mode: str = "vibe"
    idle_timeout_min: int = Field(default=15, ge=1, le=240)
    stall_timeout_s: int = Field(default=300, ge=30, le=3600)
    max_hold_min: int = Field(default=30, ge=1, le=240)
    prompt_queue_max: int = Field(default=5, ge=5, le=5)
    presenter: Literal["always", "on_demand"] = "always"
    presenter_provider: Literal["muse", "anthropic"] = "muse"
    on_ungated: Literal["suspend", "alert"] = "suspend"


class MuseSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    auth_file: str = Field(default=DEFAULT_MUSE_AUTH_FILE, min_length=1)
    base_url: str = Field(default=DEFAULT_MUSE_BASE_URL, min_length=1)
    model: str = Field(default="muse-spark-1.3-contributor", min_length=1)


class BudgetsSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kiro_credits_per_day: Annotated[float, Field(gt=0, le=1_000_000)] | Literal["unlimited"] = 50.0
    muse_tokens_per_day: Annotated[int, Field(ge=1, le=10**10)] | Literal["unlimited"] = 2_000_000


class LimitsSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_agent_processes: int = Field(default=2, ge=1, le=5)  # user decision: range 1 to 5 (spec says 1 to 4)
    agent_memory_max: str = "2G"
    check_memory_max: str = "4G"
    memory_floor: str = "2G"
    source_file_max: str = "20M"
    project_source_max: str = "2G"
    worktree_file_limit: int = Field(default=20000, ge=1, le=10_000_000)
    worktree_byte_limit: str = "512M"

    @field_validator("agent_memory_max", "check_memory_max")
    @classmethod
    def _mem(cls, v: object) -> str:
        return _size_field(v, 256 * _MIB, 64 * _GIB)

    @field_validator("memory_floor")
    @classmethod
    def _floor(cls, v: object) -> str:
        return _size_field(v, 256 * _MIB, 64 * _GIB)

    @field_validator("source_file_max")
    @classmethod
    def _src(cls, v: object) -> str:
        return _size_field(v, 1024, 1 * _GIB)

    @field_validator("project_source_max")
    @classmethod
    def _proj(cls, v: object) -> str:
        return _size_field(v, _MIB, 1024 * _GIB)

    @field_validator("worktree_byte_limit")
    @classmethod
    def _wt(cls, v: object) -> str:
        return _size_field(v, _MIB, 1024 * _GIB)


class FrontendConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agent: AgentSection = AgentSection()
    muse: MuseSection = MuseSection()
    budgets: BudgetsSection = BudgetsSection()
    limits: LimitsSection = LimitsSection()


FRONTEND_SECTIONS = ("agent", "muse", "budgets", "limits")


def _key_lines(text: str) -> dict[tuple[str, str], int]:
    """Map (section, key) to the 1-based line of its ``key =`` occurrence."""
    out: dict[tuple[str, str], int] = {}
    section = ""
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("[") and not line.startswith("[["):
            section = line.split("]", 1)[0].lstrip("[").strip()
            out.setdefault((section, ""), no)
        elif "=" in line and not line.startswith("#"):
            key = line.split("=", 1)[0].strip().strip('"')
            out.setdefault((section, key), no)
    return out


def _fmt(path: str, key: str, line: int | None, why: str) -> ConfigError:
    where = f"line {line}" if line is not None else "line unknown"
    return ConfigError(f"{path}: key '{key}' ({where}): {why}")


MUSE_ENV_OVERRIDES = (("CAPME_MUSE_AUTH_FILE", "auth_file"), ("CAPME_MUSE_BASE_URL", "base_url"))


def load_frontend_config(path: Path, environ: Mapping[str, str] | None = None) -> FrontendConfig:
    """Read ``[agent]``, ``[muse]``, ``[budgets]``, ``[limits]`` from ``path``.

    The environment variables ``CAPME_MUSE_AUTH_FILE`` and ``CAPME_MUSE_BASE_URL``, when set and
    non-empty, override ``[muse].auth_file`` and ``[muse].base_url`` (Req 5.4, 5.7).

    A missing file gives the defaults. Unknown keys, unknown sections among the
    four, and out-of-range values raise ``ConfigError`` naming key and line.
    Other top-level tables are left to the engine loader.
    """
    env_vars: Mapping[str, str] = os.environ if environ is None else environ
    overrides = {key: env_vars[var] for var, key in MUSE_ENV_OVERRIDES if env_vars.get(var)}
    if not path.exists():
        return FrontendConfig(muse=MuseSection(**overrides)) if overrides else FrontendConfig()
    text = path.read_text(encoding="utf-8")
    name = str(path)
    try:
        data: dict[str, Any] = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        m = re.search(r"line (\d+)", str(exc))
        raise ConfigError(
            f"{name}: key '(syntax)' (line {m.group(1) if m else 'unknown'}): invalid TOML"
        ) from exc
    lines = _key_lines(text)
    picked: dict[str, Any] = {}
    for sec in FRONTEND_SECTIONS:
        if sec not in data:
            continue
        if not isinstance(data[sec], dict):
            raise _fmt(name, sec, lines.get((sec, "")), "must be a table")
        picked[sec] = data[sec]
    if overrides:
        picked["muse"] = {**picked.get("muse", {}), **overrides}
    try:
        return FrontendConfig.model_validate(picked)
    except ValidationError as exc:
        err = exc.errors()[0]
        loc = [str(p) for p in err["loc"]]
        sec = loc[0]
        key = loc[1] if len(loc) > 1 else ""
        full = f"{sec}.{key}" if key else sec
        line = lines.get((sec, key)) or lines.get((sec, ""))
        if err["type"] == "extra_forbidden":
            why = "unknown key"
        else:
            why = str(err["msg"])
        raise _fmt(name, full, line, why) from None


DEFAULT_L3_PATH = "data/capme_l3.db"


def frontend_config_path(l3_path: str | Path = DEFAULT_L3_PATH) -> Path:
    """``config/capme.toml`` next to the ``data/`` directory that holds the L3 database.

    Startup (``prepare_startup``) and the app (``build_app``) both resolve the file through this
    function, so they read the same ``[muse].auth_file``.
    """
    return Path(l3_path).resolve().parent.parent / "config" / "capme.toml"
