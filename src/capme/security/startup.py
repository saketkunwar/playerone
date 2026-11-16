"""Startup checks (design component 20; Req 22.1, 22.2, 23.6, 23.7).

``prepare_startup`` loads settings (token, secrets file, hosted-Jev checks live in
``capme.config``), loads the TLS material into an ``ssl.SSLContext``, resolves the
bind address, and configures redaction. Any failure raises ``ConfigError`` naming
the failed item and never a secret value.
"""

from __future__ import annotations

import os
import ssl
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from capme.config import (
    DEFAULT_L3_PATH,
    ConfigError,
    Settings,
    frontend_config_path,
    load_frontend_config,
    load_settings,
)
from capme.llm.muse_provider import load_muse_key, muse_auth_path
from capme.security.bind import TailscaleRunner, resolve_bind_address, run_tailscale_ip
from capme.security.redact import (
    MIN_SECRET_LENGTH,
    RedactionConfigError,
    configure_secrets,
    install_log_filter,
)


@dataclass(frozen=True)
class StartupResult:
    settings: Settings
    bind_host: str
    ssl_context: ssl.SSLContext


def _readable(path: str, item: str) -> None:
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"{item} file does not exist")
    try:
        with p.open("rb") as fh:
            fh.read(1)
    except OSError:
        raise ConfigError(f"{item} file cannot be read") from None


def load_tls_context(cert: str | None, key: str | None) -> ssl.SSLContext:
    """Load the certificate and key (Req 22.2). Names the failing item; no plain-HTTP fallback."""
    if not cert:
        raise ConfigError("CAPME_TLS_CERT is not configured")
    if not key:
        raise ConfigError("CAPME_TLS_KEY is not configured")
    _readable(cert, "CAPME_TLS_CERT")
    _readable(key, "CAPME_TLS_KEY")

    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        # A password callback that yields nothing makes an encrypted key fail
        # instead of prompting on the terminal.
        ctx.load_cert_chain(cert, key, password=lambda: b"")
    except (ssl.SSLError, OSError, ValueError):
        # Tell the certificate apart from the key: the certificate alone must parse.
        probe = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        try:
            probe.load_verify_locations(cafile=cert)
        except (ssl.SSLError, OSError, ValueError):
            raise ConfigError("CAPME_TLS_CERT cannot be loaded") from None
        raise ConfigError(
            "CAPME_TLS_KEY cannot be loaded or does not match CAPME_TLS_CERT"
        ) from None
    return ctx


def muse_auth_file(repo_dir: Path | None) -> str | None:
    """``[muse].auth_file`` of ``config/capme.toml``; None (the default path) when the file is unusable."""
    try:
        # The same resolution as build_app (frontend_config_path of the default L3 path under the same root).
        root = repo_dir or Path.cwd()
        return load_frontend_config(frontend_config_path(root / DEFAULT_L3_PATH)).muse.auth_file
    except ConfigError:
        return None  # the app also falls back to the defaults for an invalid frontend config


def prepare_startup(
    environ: Mapping[str, str] | None = None,
    *,
    repo_dir: Path | None = None,
    check_git: bool = True,
    tailscale_runner: TailscaleRunner = run_tailscale_ip,
) -> StartupResult:
    """Run every startup check; raise ``ConfigError`` on the first refusal."""
    settings = load_settings(environ, repo_dir=repo_dir, check_git=check_git)
    ctx = load_tls_context(settings.tls_cert, settings.tls_key)
    host = resolve_bind_address(settings.bind_address, tailscale_runner)
    secrets = list(settings.secret_values())
    if (settings.llm_provider or "").strip().lower() == "muse":
        # Req 5.6: no key, an unparsable auth file or a group/other-readable one refuses the start.
        # The key is registered for redaction here, before anything can log it (Req 5.10).
        auth_file = muse_auth_file(repo_dir)
        key = load_muse_key(environ, auth_file).get_secret_value()
        if len(key) < MIN_SECRET_LENGTH:
            # Too short to redact safely. Name the condition and the source, never the value.
            source = "MODEL_API_KEY" if (environ if environ is not None else os.environ).get("MODEL_API_KEY") else str(
                muse_auth_path(environ, auth_file)
            )
            raise ConfigError(f"Muse API key from {source} is shorter than {MIN_SECRET_LENGTH} characters")
        secrets.append(key)
    try:
        configure_secrets(secrets)
    except RedactionConfigError as exc:
        raise ConfigError(f"secret cannot be redacted safely: {exc}") from None
    install_log_filter()
    return StartupResult(settings=settings, bind_host=host, ssl_context=ctx)
