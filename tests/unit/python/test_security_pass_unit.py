"""Task 34.4 (2) and (4), and the log path of (1): bind and bearer token, the Muse auth file, redaction of log lines.

Engine Req 23 (via capme-agent-frontend Req 20.1):
* 23.1, 23.2: every REST request and every WebSocket connection needs a valid bearer token, a missing or invalid
  one gets HTTP 401 and no part of the request is processed; only the static Desktop_Client assets are exempt.
  Checked on every route of the real application (enumerated from the router, so a new endpoint is covered) and on
  ``/ws`` of a real uvicorn server.
* 23.4, 23.5: unset bind address: the Tailscale address if the host has one, else 127.0.0.1; ``0.0.0.0`` only when
  configured. The spec does not forbid other explicit addresses. TLS is mandatory for every bind (engine Req 22.2):
  the process refuses to start without a certificate and key, whatever the address.
* 23.7: a token that is unset, empty or shorter than 32 characters refuses the start without printing a value.
* 23.9: a log line is redacted, whichever handler writes it.

capme-agent-frontend Req 5.6: with ``CAPME_LLM_PROVIDER=muse`` the start is refused when no key is found, the Muse
auth file cannot be parsed, or it is accessible by group or others. The message names the condition and the path and
never the key. Temporary files with dummy content only; the real file's mode is checked without reading it.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr
from websockets.exceptions import InvalidStatus
from websockets.sync.client import connect

from capme.app import build_app
from capme.config import ConfigError, Settings
from capme.security.redact import configure_secrets, redact, secret_values_in_use
from capme.security.startup import prepare_startup

from test_security_auth_bind_startup import _make_cert

REPO = Path(__file__).resolve().parents[3]
TOKEN = secrets.token_urlsafe(36)
assert len(TOKEN) >= 32
WRONG = "x" * len(TOKEN)
MUSE_KEY = "dummy-muse-" + uuid.uuid4().hex


@pytest.fixture(autouse=True)
def _reset_redaction() -> Iterator[None]:
    yield
    configure_secrets(())


@pytest.fixture
def tls(tmp_path: Path) -> tuple[Path, Path]:
    return _make_cert(tmp_path)


def _env(tmp_path: Path, tls: tuple[Path, Path] | None, **extra: str) -> dict[str, str]:
    env = {
        "CAPME_BEARER_TOKEN": TOKEN,
        "CAPME_SECRETS_FILE": str(tmp_path / "absent.env"),
        "CAPME_BIND_ADDRESS": "127.0.0.1",
    }
    if tls is not None:
        env["CAPME_TLS_CERT"] = str(tls[0])
        env["CAPME_TLS_KEY"] = str(tls[1])
    env.update(extra)
    return env


def _no_tailscale() -> tuple[int, str]:
    return 1, ""


# ============================================================ (2) bind and token


@pytest.mark.parametrize("bind", [None, "127.0.0.1", "0.0.0.0", "192.168.1.20", "100.101.102.103", "::1"])
def test_no_bind_without_tls(tmp_path: Path, bind: str | None, capsys: pytest.CaptureFixture[str],
                             monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever the address, no TLS material means no listener (engine Req 22.2); the message names the item."""
    import uvicorn

    from capme.main import main

    env = _env(tmp_path, None)
    if bind is None:
        del env["CAPME_BIND_ADDRESS"]
    else:
        env["CAPME_BIND_ADDRESS"] = bind

    def no_listener(*_a: Any, **_k: Any) -> None:
        raise AssertionError("uvicorn.run was called without TLS material")

    monkeypatch.setattr(uvicorn, "run", no_listener)
    with pytest.raises(ConfigError, match="CAPME_TLS_CERT"):
        prepare_startup(env, tailscale_runner=_no_tailscale)
    assert main(env) == 1
    err = capsys.readouterr().err
    assert "CAPME_TLS_CERT" in err and TOKEN not in err


def test_cert_without_key_and_key_without_cert_refuse(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    for drop, item in (("CAPME_TLS_KEY", "CAPME_TLS_KEY"), ("CAPME_TLS_CERT", "CAPME_TLS_CERT")):
        env = _env(tmp_path, tls)
        del env[drop]
        with pytest.raises(ConfigError, match=item):
            prepare_startup(env, tailscale_runner=_no_tailscale)


@pytest.mark.parametrize(
    ("configured", "tailscale", "expected"),
    [
        (None, (0, "100.101.102.103\n"), "100.101.102.103"),
        (None, (0, "192.168.1.20\n"), "127.0.0.1"),  # a LAN address is not a Tailscale address
        (None, (0, "8.8.8.8\n"), "127.0.0.1"),
        (None, (1, ""), "127.0.0.1"),
        ("0.0.0.0", (0, "100.101.102.103\n"), "0.0.0.0"),
        ("127.0.0.1", (0, "100.101.102.103\n"), "127.0.0.1"),
    ],
)
def test_bind_address_rules(tmp_path: Path, tls: tuple[Path, Path], configured: str | None,
                            tailscale: tuple[int, str], expected: str) -> None:
    env = _env(tmp_path, tls)
    if configured is None:
        del env["CAPME_BIND_ADDRESS"]
    else:
        env["CAPME_BIND_ADDRESS"] = configured
    assert prepare_startup(env, tailscale_runner=lambda: tailscale).bind_host == expected


@pytest.mark.parametrize("token", [None, "", "Zq9#", "Zq9#" * 7 + "Zq9"])
def test_short_empty_or_unset_token_refuses_without_printing_it(
    tmp_path: Path, tls: tuple[Path, Path], token: str | None, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uvicorn

    from capme.main import main

    env = _env(tmp_path, tls)
    if token is None:
        del env["CAPME_BEARER_TOKEN"]
    else:
        env["CAPME_BEARER_TOKEN"] = token

    def no_listener(*_a: Any, **_k: Any) -> None:
        raise AssertionError("uvicorn.run was called with a bad token")

    monkeypatch.setattr(uvicorn, "run", no_listener)
    assert main(env) == 1
    err = capsys.readouterr().err
    assert "CAPME_BEARER_TOKEN" in err
    if token:
        assert token not in err.replace("CAPME_BEARER_TOKEN", "")


def test_token_of_32_characters_starts(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    env = _env(tmp_path, tls, CAPME_BEARER_TOKEN="t" * 32)
    assert prepare_startup(env, tailscale_runner=_no_tailscale).bind_host == "127.0.0.1"


# ---------------------------------------------------------------- every route, over ASGI


def _app(tmp_path: Path, with_static: bool = True) -> Any:
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>desk</html>")
    (static / "assets" / "app.js").write_text("console.log(1)")
    (static / "secret.txt").write_text("not a public asset")
    return build_app(
        Settings(bearer_token=SecretStr(TOKEN)),
        l3_path=tmp_path / "data" / "capme_l3.db",
        tick_interval_s=None,
        static_dir=static if with_static else None,
    )


def _routes(parts: Any) -> list[tuple[str, str]]:
    """(method, path) of every HTTP route of the application, with path parameters filled in.

    Read from the OpenAPI document (every included router) plus the top-level routes (FastAPI's own pages).
    """
    found: set[tuple[str, str]] = set()
    for path, operations in parts.fastapi.openapi()["paths"].items():
        found.update((m.upper(), path) for m in operations if m.upper() not in ("HEAD", "OPTIONS"))
    for route in parts.fastapi.routes:
        methods, path = getattr(route, "methods", None), getattr(route, "path", None)
        if methods and path is not None:
            found.update((m, path) for m in methods if m not in ("HEAD", "OPTIONS"))
    return sorted((m, re.sub(r"\{[^}]+\}", str(uuid.uuid4()), p)) for m, p in found)


@pytest_asyncio.fixture
async def app(tmp_path: Path) -> AsyncIterator[Any]:
    """The application with its lifespan running; the shutdown closes every database.

    An aiosqlite connection left open keeps a non-daemon thread alive, and pytest then never exits.
    """
    parts = _app(tmp_path)
    async with parts.fastapi.router.lifespan_context(parts.fastapi):
        yield parts


async def _call(parts: Any, method: str, path: str, headers: dict[str, str]) -> httpx.Response:
    transport = httpx.ASGITransport(app=parts.asgi, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://capme.test") as client:
        return await client.request(method, path, headers=headers, json={})


BAD_CREDENTIALS = {
    "missing": {},
    "wrong token": {"Authorization": f"Bearer {WRONG}"},
    "token one character short": {"Authorization": f"Bearer {TOKEN[:-1]}"},
    "token with a suffix": {"Authorization": f"Bearer {TOKEN}x"},
    "empty bearer": {"Authorization": "Bearer "},
    "wrong scheme": {"Authorization": f"Basic {TOKEN}"},
    "bare token": {"Authorization": TOKEN},
    "subprotocol only (HTTP)": {"Sec-WebSocket-Protocol": f"capme.bearer.{TOKEN}"},
}


@pytest.mark.asyncio
async def test_every_http_route_needs_the_token(app: Any) -> None:
    parts = app
    routes = _routes(parts)
    paths = {p for _, p in routes}
    assert len(routes) >= 20, routes
    assert {"/openapi.json", "/docs"} <= paths  # FastAPI's own pages are not exempt either
    assert any(p.startswith("/api/agent/") for p in paths) and any(p.startswith("/api/projects") for p in paths)
    wrong: list[str] = []
    leaked: list[str] = []
    for method, path in routes:
        for label, headers in BAD_CREDENTIALS.items():
            res = await _call(parts, method, path, headers)
            if res.status_code != 401:
                wrong.append(f"{method} {path} [{label}] -> {res.status_code}")
            if TOKEN in res.text:
                leaked.append(f"{method} {path} [{label}]")
        # the token in the query string is no credential
        res = await _call(parts, method, f"{path}?token={TOKEN}&access_token={TOKEN}", {})
        if res.status_code != 401:
            wrong.append(f"{method} {path} [query token] -> {res.status_code}")
    assert not wrong, wrong
    assert not leaked, leaked


# The doctor runs live checks (Ollama, the Muse API, the network) and so cannot run in a unit test. A request that
# the handler is still working on after a few seconds has passed authentication, which is all this test asks.
NOT_RUN_WITH_THE_RIGHT_TOKEN = {"/api/doctor"}


@pytest.mark.asyncio
async def test_the_right_token_is_never_answered_with_401(
    app: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    parts = app
    rejected = []
    for method, path in _routes(parts):
        if path in NOT_RUN_WITH_THE_RIGHT_TOKEN:
            continue
        try:
            res = await asyncio.wait_for(_call(parts, method, path, {"Authorization": f"Bearer {TOKEN}"}), 5)
        except TimeoutError:
            continue
        if res.status_code == 401:
            rejected.append(f"{method} {path}")
    assert not rejected, rejected
    res = await _call(parts, "GET", "/api/status", {"Authorization": f"Bearer {TOKEN}"})
    assert res.status_code == 200
    # a bad request is not processed: the handler's own validation answer (422/403) never appears without a token
    res = await _call(parts, "POST", "/api/projects", {})
    assert res.status_code == 401 and res.text == "unauthorized"


@pytest.mark.asyncio
async def test_only_static_desktop_assets_are_exempt(app: Any) -> None:
    parts = app
    for path in ("/", "/index.html", "/assets/app.js"):
        assert (await _call(parts, "GET", path, {})).status_code != 401, path
    assert (await _call(parts, "GET", "/favicon.ico", {})).status_code != 401  # 404 here: no icon in the test directory
    for method, path in (
        ("GET", "/secret.txt"),
        ("GET", "/assets/"),
        ("GET", "/assets/%2e%2e/secret.txt"),
        ("GET", "/assets/..%2fsecret.txt"),
        ("POST", "/"),
        ("DELETE", "/assets/app.js"),
        ("GET", "/api/status"),
    ):
        res = await _call(parts, method, path, {})
        assert res.status_code == 401, (method, path, res.status_code)
        assert "not a public asset" not in res.text


# ---------------------------------------------------------------- the wire, over a real server


@pytest.fixture
def server(tmp_path: Path) -> Iterator[int]:
    import socket

    import uvicorn

    parts = _app(tmp_path, with_static=False)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])
    uv = uvicorn.Server(uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    for _ in range(200):
        if uv.started:
            break
        time.sleep(0.05)
    assert uv.started
    try:
        yield port
    finally:
        uv.should_exit = True
        thread.join(timeout=10)


def _ws_url(port: int, suffix: str = "") -> str:
    return f"ws://127.0.0.1:{port}/ws?client_id={uuid.uuid4()}&client_type=desktop{suffix}"


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"subprotocols": [f"capme.bearer.{WRONG}"]},
        {"subprotocols": [f"capme.bearer.{TOKEN[:-1]}"]},
        {"additional_headers": {"Authorization": f"Bearer {WRONG}"}},
        {"additional_headers": {"Authorization": f"Basic {TOKEN}"}},
        {"subprotocols": ["capme.bearer."]},
    ],
    ids=["missing", "wrong subprotocol", "short subprotocol", "wrong header", "wrong scheme", "empty subprotocol"],
)
def test_websocket_without_a_valid_token_gets_http_401(server: int, kwargs: dict[str, Any]) -> None:
    with pytest.raises(InvalidStatus) as raised:
        connect(_ws_url(server), **kwargs)
    assert raised.value.response.status_code == 401
    assert TOKEN.encode() not in raised.value.response.body


def test_websocket_token_in_the_query_string_is_no_credential(server: int) -> None:
    with pytest.raises(InvalidStatus) as raised:
        connect(_ws_url(server, f"&token={TOKEN}&access_token={TOKEN}"))
    assert raised.value.response.status_code == 401


@pytest.mark.parametrize("how", ["subprotocol", "header"])
def test_websocket_with_the_right_token_is_accepted(server: int, how: str) -> None:
    kwargs: dict[str, Any] = (
        {"subprotocols": [f"capme.bearer.{TOKEN}"]} if how == "subprotocol"
        else {"additional_headers": {"Authorization": f"Bearer {TOKEN}"}}
    )
    with connect(_ws_url(server), **kwargs) as ws:
        first = json.loads(ws.recv(timeout=10))
        assert first["type"] in {"mode.state", "project.list"}


# ============================================================ (4) Muse auth file


def _muse_env(tmp_path: Path, tls: tuple[Path, Path], path: Path, **extra: str) -> dict[str, str]:
    return _env(
        tmp_path, tls, CAPME_LLM_PROVIDER="muse", CAPME_LLM_MODEL="muse-test", CAPME_MUSE_AUTH_FILE=str(path), **extra
    )


def _auth_file(tmp_path: Path, mode: int, content: str | None = None, name: str = "auth.json") -> Path:
    path = tmp_path / name
    path.write_text(
        content if content is not None
        else json.dumps({"access_token": "dummy-access", "providers": {"meta": {"api_key": MUSE_KEY}}})
    )
    path.chmod(mode)
    return path


@pytest.mark.parametrize("mode", [0o640, 0o604, 0o644, 0o660, 0o606, 0o666, 0o440, 0o404])
def test_muse_auth_file_readable_by_group_or_others_refuses(
    tmp_path: Path, tls: tuple[Path, Path], mode: int, capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import uvicorn

    from capme.main import main

    path = _auth_file(tmp_path, mode)

    def no_listener(*_a: Any, **_k: Any) -> None:
        raise AssertionError("uvicorn.run was called")

    monkeypatch.setattr(uvicorn, "run", no_listener)
    env = _muse_env(tmp_path, tls, path)
    with pytest.raises(ConfigError) as raised:
        prepare_startup(env, tailscale_runner=_no_tailscale)
    message = str(raised.value)
    assert str(path) in message and "group or others" in message
    assert MUSE_KEY not in message and "dummy-access" not in message
    assert main(env) == 1
    err = capsys.readouterr().err
    assert str(path) in err and "group or others" in err
    assert MUSE_KEY not in err and "dummy-access" not in err and TOKEN not in err


@pytest.mark.parametrize(
    ("what", "content", "mode"),
    [
        ("unparsable", "{not json", 0o600),
        ("empty file", "", 0o600),
        ("not an object", "[1, 2]", 0o600),
        ("no providers.meta.api_key", json.dumps({"access_token": "dummy-access", "providers": {}}), 0o600),
        ("empty api_key", json.dumps({"providers": {"meta": {"api_key": ""}}}), 0o600),
        ("only access_token", json.dumps({"access_token": "dummy-access"}), 0o600),
    ],
)
def test_muse_auth_file_unparsable_or_without_key_refuses(
    tmp_path: Path, tls: tuple[Path, Path], what: str, content: str, mode: int
) -> None:
    path = _auth_file(tmp_path, mode, content)
    with pytest.raises(ConfigError) as raised:
        prepare_startup(_muse_env(tmp_path, tls, path), tailscale_runner=_no_tailscale)
    assert str(path) in str(raised.value), what
    assert "dummy-access" not in str(raised.value)


def test_muse_auth_file_missing_refuses_and_names_the_path(
    tmp_path: Path, tls: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    from capme.main import main

    path = tmp_path / "nowhere" / "auth.json"
    env = _muse_env(tmp_path, tls, path)
    with pytest.raises(ConfigError, match="no Muse API key") as raised:
        prepare_startup(env, tailscale_runner=_no_tailscale)
    assert str(path) in str(raised.value)
    assert main(env) == 1
    assert str(path) in capsys.readouterr().err


def test_muse_auth_file_with_mode_0600_starts_and_registers_the_key(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    path = _auth_file(tmp_path, 0o600)
    plan = prepare_startup(_muse_env(tmp_path, tls, path), tailscale_runner=_no_tailscale)
    assert plan.bind_host == "127.0.0.1"
    # Req 5.10: the key is a configured secret from the start, so nothing logged before the provider is built leaks it.
    assert MUSE_KEY in secret_values_in_use()
    assert redact(f"key={MUSE_KEY}") == "key=[REDACTED]"


def test_muse_environment_key_needs_no_auth_file(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    env = _muse_env(tmp_path, tls, tmp_path / "nowhere.json", MODEL_API_KEY=MUSE_KEY)
    prepare_startup(env, tailscale_runner=_no_tailscale)
    assert MUSE_KEY in secret_values_in_use()


def test_other_providers_do_not_read_the_muse_file(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    path = _auth_file(tmp_path, 0o644)
    env = _env(tmp_path, tls, CAPME_MUSE_AUTH_FILE=str(path))
    assert prepare_startup(env, tailscale_runner=_no_tailscale).settings.llm_provider == "anthropic"


def test_muse_auth_file_of_the_config_file_is_checked_and_used(
    tmp_path: Path, tls: tuple[Path, Path]
) -> None:
    """``[muse].auth_file`` in config/capme.toml names the file that is checked and the one the provider reads."""
    from capme.config import MuseSection
    from capme.llm.provider import get_provider

    bad = _auth_file(tmp_path, 0o644, name="from_config.json")
    config = tmp_path / "config"
    config.mkdir()
    (config / "capme.toml").write_text(f'[muse]\nauth_file = "{bad}"\n')
    env = _env(tmp_path, tls, CAPME_LLM_PROVIDER="muse", CAPME_LLM_MODEL="muse-test")
    with pytest.raises(ConfigError) as raised:
        prepare_startup(env, repo_dir=tmp_path, tailscale_runner=_no_tailscale)
    assert str(bad) in str(raised.value)
    bad.chmod(0o600)
    plan = prepare_startup(env, repo_dir=tmp_path, tailscale_runner=_no_tailscale)
    assert MuseSection(auth_file=str(bad)).auth_file == str(bad)
    # the provider built from the same settings reads that file too
    provider = get_provider(plan.settings, str(bad))
    assert type(provider).__name__ == "MuseProvider"


def test_real_muse_auth_file_is_not_readable_by_group_or_others() -> None:
    """Mode only: the content of the real file is never opened."""
    real = Path(os.environ.get("CAPME_MUSE_AUTH_FILE") or "~/.config/muse/auth.json").expanduser()
    if not real.exists():
        pytest.skip("no Muse auth file on this machine")
    mode = stat.S_IMODE(real.stat().st_mode)
    assert mode & (stat.S_IRWXG | stat.S_IRWXO) == 0, f"{real} has mode {mode:04o}"
    assert mode == 0o600, f"{real} has mode {mode:04o}"


def test_real_capme_secrets_file_is_private_and_not_in_the_repository() -> None:
    real = Path("~/.config/capme/secrets.env").expanduser()
    if not real.exists():
        pytest.skip("no secrets file on this machine")
    assert stat.S_IMODE(real.stat().st_mode) & (stat.S_IRWXG | stat.S_IRWXO) == 0
    tracked = subprocess.run(["git", "ls-files", "--error-unmatch", str(real)], cwd=REPO,
                             capture_output=True, check=False)
    assert tracked.returncode != 0


# ============================================================ (1) log lines are redacted whichever handler writes them

_LOG_PROBE = r"""
import logging, os, sys
from capme.security.startup import prepare_startup
prepare_startup(os.environ)
token = os.environ["CAPME_BEARER_TOKEN"]
log = logging.getLogger("capme.probe")
log.warning("plain %s and again %s", token, "Bearer " + "q" * 24)
try:
    raise RuntimeError("failure holding " + token)
except RuntimeError:
    log.exception("handler failed for %s", token)
logging.getLogger("capme.agent.backends.kiro.process").error("child said: %s", token)
"""


def test_log_lines_are_redacted_when_no_handler_is_configured(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    """The production set-up: nothing configures logging except ``prepare_startup``.

    With no handler on the root logger, Python writes through ``logging.lastResort``, which the filter of
    ``install_log_filter`` did not reach, so WARNING and ERROR lines (and tracebacks) carried the token.
    """
    env = {**_env(tmp_path, tls), "PATH": os.environ.get("PATH", ""), "PYTHONPATH": str(REPO / "src")}
    done = subprocess.run([sys.executable, "-c", _LOG_PROBE], env=env, cwd=tmp_path, capture_output=True,
                          text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr[-500:].replace(TOKEN, "<token>")
    output = done.stdout + done.stderr
    assert "[REDACTED]" in output, "the probe wrote no log line: the check is vacuous"
    assert "Traceback" in output and "failure holding" in output
    assert TOKEN not in output
    assert "q" * 24 not in output
