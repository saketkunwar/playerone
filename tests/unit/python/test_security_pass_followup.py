"""Task 34.4 follow-up: uvicorn log redaction, a short Muse key, one config file for startup and app, ``scrubbed_env``.

* engine Req 23.9: every log line the production server writes passes the redactor, including uvicorn's own
  handlers (``propagate=False``), whose access lines carry the request target.
* capme-agent-frontend Req 5.6: a Muse key under the redactor's minimum refuses the start with a clean report.
* capme-agent-frontend Req 5.4: startup and ``build_app`` read the same ``[muse].auth_file``.
* capme-agent-frontend Req 3.5: ``scrubbed_env`` ignores configured secrets that are too short to be safe.
Secret values are generated at run time and never printed.
"""
from __future__ import annotations

import json
import logging
import socket
import subprocess
import sys
import time
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from capme.agent.backends.kiro.process import scrubbed_env
from capme.app import _muse_auth_file
from capme.config import DEFAULT_L3_PATH, ConfigError, Settings, frontend_config_path
from capme.main import main
from capme.security.logconfig import (
    RedactingAccessFormatter,
    RedactingDefaultFormatter,
    uvicorn_log_config,
)
from capme.security.redact import MIN_SECRET_LENGTH, configure_secrets
from capme.security.startup import muse_auth_file, prepare_startup

from test_security_auth_bind_startup import _make_cert

REPO = Path(__file__).resolve().parents[3]
TOKEN = "fu34-token-" + uuid.uuid4().hex + uuid.uuid4().hex
EXTRA = "fu34-extra-" + uuid.uuid4().hex
BEARER_SHAPED = "capme.bearer." + uuid.uuid4().hex
SHORT = "k" * (MIN_SECRET_LENGTH - 1)


@pytest.fixture(autouse=True)
def _reset_redaction() -> Iterator[None]:
    yield
    configure_secrets(())


def _env(tmp_path: Path, tls: tuple[Path, Path], **extra: str) -> dict[str, str]:
    env = {
        "CAPME_BEARER_TOKEN": TOKEN,
        "CAPME_SECRETS_FILE": str(tmp_path / "absent.env"),
        "CAPME_BIND_ADDRESS": "127.0.0.1",
        "CAPME_TLS_CERT": str(tls[0]),
        "CAPME_TLS_KEY": str(tls[1]),
    }
    env.update(extra)
    return env


def _no_tailscale() -> tuple[int, str]:
    return 1, ""


# ============================================================ (1) uvicorn log redaction


def test_uvicorn_log_config_uses_the_redacting_formatters_and_keeps_uvicorn_defaults() -> None:
    from uvicorn.config import LOGGING_CONFIG

    config = uvicorn_log_config()
    assert config["formatters"]["default"]["()"].endswith(".RedactingDefaultFormatter")
    assert config["formatters"]["access"]["()"].endswith(".RedactingAccessFormatter")
    # Same handlers, loggers and levels as uvicorn's default (INFO, access log on): only the formatters change.
    assert config["handlers"] == LOGGING_CONFIG["handlers"]
    assert config["loggers"] == LOGGING_CONFIG["loggers"]
    assert config["formatters"]["access"]["fmt"] == LOGGING_CONFIG["formatters"]["access"]["fmt"]
    assert LOGGING_CONFIG["formatters"]["access"]["()"] == "uvicorn.logging.AccessFormatter"  # the default is not changed


def test_access_formatter_redacts_the_request_target() -> None:
    configure_secrets([TOKEN])
    fmt = uvicorn_log_config()["formatters"]["access"]["fmt"]
    formatter = RedactingAccessFormatter(fmt=fmt, use_colors=False)
    target = f"/api/status?token={TOKEN}&x={BEARER_SHAPED}"
    record = logging.LogRecord(
        "uvicorn.access", logging.INFO, __file__, 1, '%s - "%s %s HTTP/%s" %d',
        ("127.0.0.1:5", "GET", target, "1.1", 401), None,
    )
    line = formatter.format(record)
    assert "GET /api/status?" in line and "401" in line
    assert "[REDACTED]" in line
    assert TOKEN not in line and BEARER_SHAPED not in line


def test_default_formatter_redacts_message_and_traceback() -> None:
    configure_secrets([EXTRA])
    formatter = RedactingDefaultFormatter(fmt=uvicorn_log_config()["formatters"]["default"]["fmt"], use_colors=False)
    try:
        raise RuntimeError("failure holding " + EXTRA)
    except RuntimeError:
        record = logging.LogRecord("uvicorn.error", logging.ERROR, __file__, 1, "bad request %s", (EXTRA,), sys.exc_info())
    line = formatter.format(record)
    assert "Traceback" in line and "failure holding" in line and "[REDACTED]" in line
    assert EXTRA not in line


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_real_capme_main_server_writes_no_secret_to_its_logs(tmp_path: Path) -> None:
    """Starts ``python -m capme.main`` (the production path, uvicorn log config included) and reads its output."""
    tls = _make_cert(tmp_path)
    port = _free_port()
    env = _env(tmp_path, tls, ANTHROPIC_API_KEY=EXTRA, CAPME_PORT=str(port), CAPME_ENV="test",
               PATH="/usr/bin:/bin:/usr/local/bin", PYTHONPATH=str(REPO / "src"), HOME=str(tmp_path))
    out_path = tmp_path / "server.log"
    base = f"https://127.0.0.1:{port}"
    planted = {"token": TOKEN, "k": EXTRA, "b": BEARER_SHAPED}
    with out_path.open("wb") as out:
        proc = subprocess.Popen([sys.executable, "-m", "capme.main"], cwd=tmp_path, env=env,
                                stdout=out, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 60
            last: object = None
            while True:
                assert proc.poll() is None, f"server exited with {proc.returncode}"
                try:
                    last = httpx.get(base + "/api/status", verify=False, timeout=5,
                                     headers={"Authorization": f"Bearer {TOKEN}"}).status_code
                    if last == 200:
                        break
                except httpx.HTTPError as exc:
                    last = type(exc).__name__
                assert time.monotonic() < deadline, f"the server did not answer 200 within 60 s: {last}"
                time.sleep(0.5)
            # A secret in the query string and in a header, with the right token (200) and a wrong one (401).
            ok = httpx.get(base + "/api/status", params=planted, verify=False, timeout=10,
                           headers={"Authorization": f"Bearer {TOKEN}", "X-Planted": EXTRA})
            assert ok.status_code == 200
            bad = httpx.get(base + "/api/status", params=planted, verify=False, timeout=10,
                            headers={"Authorization": f"Bearer {BEARER_SHAPED}", "X-Planted": TOKEN})
            assert bad.status_code == 401
        finally:
            proc.terminate()
            proc.wait(timeout=30)
    text = out_path.read_text(errors="replace")
    access = [line for line in text.splitlines() if "GET /api/status?" in line]
    assert len(access) >= 2, "no access line with the planted query: the check is vacuous"
    assert all("[REDACTED]" in line for line in access)
    for label, value in (("token", TOKEN), ("extra secret", EXTRA), ("bearer-shaped", BEARER_SHAPED)):
        assert value not in text, f"{label} is in the server output"


# ============================================================ (3) a short Muse key


def _muse_env(tmp_path: Path, tls: tuple[Path, Path], **extra: str) -> dict[str, str]:
    return _env(tmp_path, tls, CAPME_LLM_PROVIDER="muse", CAPME_LLM_MODEL="muse-test", **extra)


def test_short_muse_key_in_the_auth_file_gives_a_clean_startup_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tls = _make_cert(tmp_path)
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"providers": {"meta": {"api_key": SHORT}}}))
    path.chmod(0o600)
    env = _muse_env(tmp_path, tls, CAPME_MUSE_AUTH_FILE=str(path))
    with pytest.raises(ConfigError) as raised:
        prepare_startup(env, tailscale_runner=_no_tailscale)
    assert str(path) in str(raised.value) and f"shorter than {MIN_SECRET_LENGTH}" in str(raised.value)
    assert SHORT not in str(raised.value)
    assert main(env) == 1
    err = capsys.readouterr().err
    assert err.startswith("startup refused:") and str(path) in err
    assert "Traceback" not in err and SHORT not in err


def test_short_muse_key_in_the_environment_gives_a_clean_startup_refusal(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tls = _make_cert(tmp_path)
    env = _muse_env(tmp_path, tls, MODEL_API_KEY=SHORT)
    with pytest.raises(ConfigError, match="MODEL_API_KEY") as raised:
        prepare_startup(env, tailscale_runner=_no_tailscale)
    assert SHORT not in str(raised.value)
    assert main(env) == 1
    err = capsys.readouterr().err
    assert "startup refused:" in err and "MODEL_API_KEY" in err and "Traceback" not in err and SHORT not in err


def test_any_short_configured_secret_is_a_startup_refusal_not_a_traceback(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    tls = _make_cert(tmp_path)
    env = _env(tmp_path, tls, ANTHROPIC_API_KEY=SHORT)
    assert main(env) == 1
    err = capsys.readouterr().err
    assert "startup refused:" in err and "Traceback" not in err and SHORT not in err


# ============================================================ (4) one config file for startup and app


def _write_muse_config(root: Path, auth: Path) -> None:
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / "config" / "capme.toml").write_text(f'[muse]\nauth_file = "{auth}"\n')


def test_startup_and_build_app_resolve_the_same_config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert frontend_config_path(tmp_path / DEFAULT_L3_PATH) == tmp_path / "config" / "capme.toml"
    monkeypatch.delenv("CAPME_MUSE_AUTH_FILE", raising=False)
    other = tmp_path / "elsewhere"
    other.mkdir()
    auth = tmp_path / "named_in_config.json"
    _write_muse_config(tmp_path, auth)
    settings = Settings(bearer_token=TOKEN, llm_provider="muse", llm_model="muse-test")  # type: ignore[call-arg]
    # Started from the repository (cwd): startup and the app agree.
    monkeypatch.chdir(tmp_path)
    assert muse_auth_file(None) == str(auth)
    assert _muse_auth_file(settings, DEFAULT_L3_PATH, None) == str(auth)
    # Started from elsewhere with repo_dir: startup reads the file of that directory, as the app does for its data/.
    monkeypatch.chdir(other)
    assert muse_auth_file(tmp_path) == str(auth)
    assert _muse_auth_file(settings, tmp_path / DEFAULT_L3_PATH, None) == str(auth)
    # No config file under ``other``: both fall back to the default, not to the file of ``tmp_path``.
    assert muse_auth_file(None) == _muse_auth_file(settings, DEFAULT_L3_PATH, None) != str(auth)


def test_startup_checks_the_file_that_the_app_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A group-readable file named in config/capme.toml is refused at startup; the app resolves the same path."""
    monkeypatch.delenv("CAPME_MUSE_AUTH_FILE", raising=False)
    tls = _make_cert(tmp_path)
    auth = tmp_path / "from_config.json"
    auth.write_text(json.dumps({"providers": {"meta": {"api_key": "fu34-muse-" + uuid.uuid4().hex}}}))
    auth.chmod(0o644)
    _write_muse_config(tmp_path, auth)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigError) as raised:
        prepare_startup(_muse_env(tmp_path, tls), tailscale_runner=_no_tailscale)
    assert str(auth) in str(raised.value)
    settings = Settings(bearer_token=TOKEN, llm_provider="muse", llm_model="muse-test")  # type: ignore[call-arg]
    assert _muse_auth_file(settings, DEFAULT_L3_PATH, None) == str(auth)


# ============================================================ (5) scrubbed_env and short secrets


@pytest.mark.parametrize("short", ["a", "ab", "/", SHORT])
def test_scrubbed_env_ignores_secrets_below_the_redactor_minimum(short: str) -> None:
    parent = {"HOME": "/home/u", "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "TERM": "xterm", "KIRO_HOME": "/k"}
    assert scrubbed_env(parent, [short]) == parent


def test_scrubbed_env_still_drops_variables_that_hold_a_long_enough_secret() -> None:
    parent = {"HOME": "/home/u", "PATH": "/usr/bin:/bin", "KIRO_X": "Bearer " + TOKEN, "KIRO_Y": EXTRA, "LANG": "C"}
    assert scrubbed_env(parent, [TOKEN, EXTRA, "a"]) == {"HOME": "/home/u", "PATH": "/usr/bin:/bin", "LANG": "C"}


def test_scrubbed_env_keeps_a_secret_of_exactly_the_minimum_length_out() -> None:
    secret = "s" * MIN_SECRET_LENGTH
    parent = {"HOME": "/home/u", "KIRO_Z": "x" + secret}
    assert scrubbed_env(parent, [secret]) == {"HOME": "/home/u"}
