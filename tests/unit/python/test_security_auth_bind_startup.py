"""Task 9.1: bearer auth, bind resolution, TLS and startup checks (Req 22.1, 22.2, 23.1-23.7)."""

from __future__ import annotations

import asyncio
import datetime as dt
import secrets
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from pydantic import SecretStr

import capme.main as capme_main
import capme.security.auth as auth
from capme.config import ConfigError
from capme.security.auth import BearerAuthMiddleware, token_ok
from capme.security.bind import LOOPBACK, resolve_bind_address, tailscale_address
from capme.security.redact import MARKER, configure_secrets, redact
from capme.security.startup import load_tls_context, prepare_startup

TOKEN = secrets.token_urlsafe(36)  # generated dummy, >= 32 chars
assert len(TOKEN) >= 32


@pytest.fixture(autouse=True)
def _reset_redaction() -> Iterator[None]:
    yield
    configure_secrets(())


# ---------------------------------------------------------------- TLS fixtures


def _make_cert(tmp_path: Path, name: str = "ok") -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = dt.datetime.now(dt.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(days=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    cert_path = tmp_path / f"{name}.crt"
    key_path = tmp_path / f"{name}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


@pytest.fixture
def tls(tmp_path: Path) -> tuple[Path, Path]:
    return _make_cert(tmp_path)


def _env(tmp_path: Path, tls: tuple[Path, Path], **extra: str) -> dict[str, str]:
    env = {
        "CAPME_BEARER_TOKEN": TOKEN,
        "CAPME_SECRETS_FILE": str(tmp_path / "absent.env"),
        "CAPME_TLS_CERT": str(tls[0]),
        "CAPME_TLS_KEY": str(tls[1]),
        "CAPME_BIND_ADDRESS": "127.0.0.1",
    }
    env.update(extra)
    return env


def _no_tailscale() -> tuple[int, str]:
    return 1, ""


# ------------------------------------------------------------------ token_ok


def test_token_ok_accepts_exact_and_rejects_everything_else() -> None:
    exp = SecretStr(TOKEN)
    assert token_ok(TOKEN, exp)
    assert not token_ok(None, exp)
    assert not token_ok("", exp)
    assert not token_ok(TOKEN[:-1], exp)  # prefix
    assert not token_ok(TOKEN + "x", exp)
    assert not token_ok(TOKEN.upper(), exp)
    assert not token_ok("é" * 40, exp)  # non-ASCII must not raise


def test_token_ok_uses_hmac_compare_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    """Req 23.3: the comparison goes through hmac.compare_digest on bytes."""
    calls: list[tuple[bytes, bytes]] = []
    real = auth.hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(auth.hmac, "compare_digest", spy)
    assert token_ok(TOKEN, SecretStr(TOKEN))
    assert not token_ok("wrong", SecretStr(TOKEN))
    assert calls == [(TOKEN.encode(), TOKEN.encode()), (b"wrong", TOKEN.encode())]


def test_token_ok_does_not_short_circuit_on_equality_operator() -> None:
    """The source must not compare tokens with == or !=."""
    src = Path(auth.__file__).read_text()
    body = src.split("def token_ok", 1)[1].split("def _header", 1)[0]
    assert "==" not in body and "!=" not in body


# --------------------------------------------------------- ASGI middleware


class _Recorder:
    def __init__(self) -> None:
        self.reached = False
        self.sent: list[dict[str, Any]] = []

    async def app(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        self.reached = True
        if scope["type"] == "http":
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok"})

    async def send(self, message: dict[str, Any]) -> None:
        self.sent.append(message)


async def _noop_receive() -> dict[str, Any]:
    return {"type": "http.request", "body": b""}


def _call(
    scope: dict[str, Any],
) -> _Recorder:
    rec = _Recorder()
    mw = BearerAuthMiddleware(rec.app, SecretStr(TOKEN))
    asyncio.run(mw(scope, _noop_receive, rec.send))
    return rec


def _http(
    path: str = "/api/ledger", method: str = "GET", authorization: str | None = None
) -> dict[str, Any]:
    headers: list[tuple[bytes, bytes]] = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode()))
    return {"type": "http", "method": method, "path": path, "headers": headers}


def _ws(
    authorization: str | None = None,
    subprotocol: str | None = None,
    extensions: bool = True,
) -> dict[str, Any]:
    headers: list[tuple[bytes, bytes]] = []
    if authorization is not None:
        headers.append((b"authorization", authorization.encode()))
    if subprotocol is not None:
        headers.append((b"sec-websocket-protocol", subprotocol.encode()))
    scope: dict[str, Any] = {"type": "websocket", "path": "/ws", "headers": headers}
    if extensions:
        scope["extensions"] = {"websocket.http.response": {}}
    return scope


def _status(rec: _Recorder) -> int:
    return int(rec.sent[0]["status"])


@pytest.mark.parametrize(
    "authorization",
    [
        None,
        "",
        "Bearer",
        "Bearer ",
        "Basic " + TOKEN,
        TOKEN,  # no scheme
        "Bearer " + TOKEN[:-1],
        "Bearer wrong-token-value",
        "Bearer " + TOKEN + "x",
    ],
)
def test_http_missing_malformed_or_wrong_token_gets_401_and_no_handler(
    authorization: str | None,
) -> None:
    rec = _call(_http(authorization=authorization))
    assert not rec.reached
    assert _status(rec) == 401
    assert rec.sent[0]["type"] == "http.response.start"
    assert TOKEN not in repr(rec.sent)


def test_http_valid_token_reaches_handler() -> None:
    rec = _call(_http(authorization=f"Bearer {TOKEN}"))
    assert rec.reached and _status(rec) == 200
    assert _call(_http(authorization=f"bearer {TOKEN}")).reached  # scheme is case-insensitive


@pytest.mark.parametrize(
    "path", ["/", "/index.html", "/assets/app.js", "/assets/sub/x-1.css", "/favicon.ico"]
)
def test_static_assets_are_the_only_exemption(path: str) -> None:
    assert _call(_http(path=path)).reached


@pytest.mark.parametrize(
    ("path", "method"),
    [
        ("/api/ledger", "GET"),
        ("/api/offer", "POST"),
        ("/assets/../../etc/passwd", "GET"),
        ("/assets/", "GET"),
        ("/index.html", "POST"),
        ("/", "DELETE"),
        ("/indexXhtml", "GET"),
    ],
)
def test_non_static_requests_need_a_token(path: str, method: str) -> None:
    rec = _call(_http(path=path, method=method))
    assert not rec.reached and _status(rec) == 401


@pytest.mark.parametrize(
    ("authorization", "subprotocol"),
    [
        (None, None),
        ("Bearer nope", None),
        (None, "capme.bearer."),
        (None, "capme.bearer.nope"),
        (None, "chat, other"),
        (None, "capme.bearer." + TOKEN[:-1]),
    ],
)
def test_websocket_bad_credentials_denied_with_401_before_upgrade(
    authorization: str | None, subprotocol: str | None
) -> None:
    rec = _call(_ws(authorization, subprotocol))
    assert not rec.reached
    assert [m["type"] for m in rec.sent] == [
        "websocket.http.response.start",
        "websocket.http.response.body",
    ]
    assert _status(rec) == 401
    assert not any(m["type"] == "websocket.accept" for m in rec.sent)


def test_websocket_denial_without_extension_closes_without_accepting() -> None:
    rec = _call(_ws(extensions=False))
    assert not rec.reached
    assert rec.sent == [{"type": "websocket.close", "code": 1008}]


def test_websocket_accepts_header_or_subprotocol_token() -> None:
    assert _call(_ws(authorization=f"Bearer {TOKEN}")).reached
    assert _call(_ws(subprotocol=f"capme.bearer.{TOKEN}")).reached
    assert _call(_ws(subprotocol=f"chat, capme.bearer.{TOKEN}")).reached


def test_http_does_not_accept_subprotocol_token() -> None:
    scope = _http()
    scope["headers"].append((b"sec-websocket-protocol", f"capme.bearer.{TOKEN}".encode()))
    assert not _call(scope).reached


def test_lifespan_passes_through() -> None:
    assert _call({"type": "lifespan"}).reached


# ----------------------------------------------------------- bind (23.4, 23.5)


def test_explicit_bind_address_wins_over_tailscale() -> None:
    def runner() -> tuple[int, str]:
        raise AssertionError("tailscale must not be consulted")

    assert resolve_bind_address("192.168.1.5", runner) == "192.168.1.5"
    assert resolve_bind_address("127.0.0.1", runner) == "127.0.0.1"


def test_explicit_0_0_0_0_binds_all_interfaces() -> None:
    assert resolve_bind_address("0.0.0.0", lambda: (0, "100.101.102.103\n")) == "0.0.0.0"


def test_unset_bind_uses_tailscale_address_when_present() -> None:
    assert resolve_bind_address(None, lambda: (0, "100.101.102.103\n")) == "100.101.102.103"
    assert resolve_bind_address("", lambda: (0, "100.64.0.1\n")) == "100.64.0.1"
    assert resolve_bind_address(None, lambda: (0, "100.127.255.254\n")) == "100.127.255.254"


@pytest.mark.parametrize(
    "result",
    [
        (1, "100.101.102.103\n"),  # non-zero exit
        (0, ""),  # no address
        (0, "not an address\n"),
        (0, "192.168.1.5\n"),  # outside 100.64.0.0/10
        (0, "100.63.255.255\n"),
        (0, "100.128.0.0\n"),
        (0, "fd7a:115c:a1e0::1\n"),  # IPv6
    ],
)
def test_unset_bind_falls_back_to_loopback(result: tuple[int, str]) -> None:
    assert resolve_bind_address(None, lambda: result) == LOOPBACK


@pytest.mark.parametrize("exc", [FileNotFoundError(), subprocess.TimeoutExpired("tailscale", 2)])
def test_tailscale_missing_or_timeout_falls_back_to_loopback(exc: Exception) -> None:
    def runner() -> tuple[int, str]:
        raise exc

    assert tailscale_address(runner) is None
    assert resolve_bind_address(None, runner) == LOOPBACK


def test_invalid_configured_bind_address_is_refused() -> None:
    with pytest.raises(ConfigError, match="CAPME_BIND_ADDRESS"):
        resolve_bind_address("not-an-ip", _no_tailscale)


# ---------------------------------------------------------------- TLS (22.2)


def test_tls_loads_valid_pair(tls: tuple[Path, Path]) -> None:
    ctx = load_tls_context(str(tls[0]), str(tls[1]))
    assert ctx.minimum_version.value >= 0x0303


@pytest.mark.parametrize(
    ("cert", "key", "item"),
    [(None, "k", "CAPME_TLS_CERT"), ("c", None, "CAPME_TLS_KEY"), ("", "", "CAPME_TLS_CERT")],
)
def test_tls_unconfigured_names_item(cert: str | None, key: str | None, item: str) -> None:
    with pytest.raises(ConfigError) as ei:
        load_tls_context(cert, key)
    assert item in str(ei.value) and "not configured" in str(ei.value)


def test_tls_missing_files_name_item(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    with pytest.raises(ConfigError, match="CAPME_TLS_CERT file does not exist"):
        load_tls_context(str(tmp_path / "nope.crt"), str(tls[1]))
    with pytest.raises(ConfigError, match="CAPME_TLS_KEY file does not exist"):
        load_tls_context(str(tls[0]), str(tmp_path / "nope.key"))


def test_tls_garbage_cert_names_cert(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    bad = tmp_path / "bad.crt"
    bad.write_text("not a certificate")
    with pytest.raises(ConfigError, match="CAPME_TLS_CERT cannot be loaded"):
        load_tls_context(str(bad), str(tls[1]))


def test_tls_garbage_key_names_key(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    bad = tmp_path / "bad.key"
    bad.write_text("not a key")
    with pytest.raises(ConfigError, match="CAPME_TLS_KEY cannot be loaded"):
        load_tls_context(str(tls[0]), str(bad))


def test_tls_mismatched_key_names_key(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    _, other_key = _make_cert(tmp_path, "other")
    with pytest.raises(ConfigError, match="CAPME_TLS_KEY cannot be loaded"):
        load_tls_context(str(tls[0]), str(other_key))


def test_tls_encrypted_key_fails_without_prompting(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    key = serialization.load_pem_private_key(tls[1].read_bytes(), password=None)
    enc = tmp_path / "enc.key"
    enc.write_bytes(
        key.private_bytes(  # type: ignore[union-attr]
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b"pw-for-test-only"),
        )
    )
    with pytest.raises(ConfigError, match="CAPME_TLS_KEY cannot be loaded"):
        load_tls_context(str(tls[0]), str(enc))


# ------------------------------------------------- startup refusals (23.6, 23.7)


def test_startup_success(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    res = prepare_startup(_env(tmp_path, tls), check_git=False, tailscale_runner=_no_tailscale)
    assert res.bind_host == "127.0.0.1"
    assert res.settings.bearer_token.get_secret_value() == TOKEN
    assert redact(f"token={TOKEN}") == f"token={MARKER}"  # redaction configured


def test_startup_bind_default_is_loopback_without_tailscale(
    tmp_path: Path, tls: tuple[Path, Path]
) -> None:
    env = _env(tmp_path, tls)
    del env["CAPME_BIND_ADDRESS"]
    assert prepare_startup(env, check_git=False, tailscale_runner=_no_tailscale).bind_host == LOOPBACK
    res = prepare_startup(
        env, check_git=False, tailscale_runner=lambda: (0, "100.100.100.100\n")
    )
    assert res.bind_host == "100.100.100.100"


def _refusal(tmp_path: Path, tls: tuple[Path, Path], **extra: str) -> str:
    env = _env(tmp_path, tls, **extra)
    for k in [k for k, v in extra.items() if v == "<unset>"]:
        del env[k]
    with pytest.raises(ConfigError) as ei:
        prepare_startup(env, check_git=False, tailscale_runner=_no_tailscale)
    return str(ei.value)


def test_refuse_token_unset(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    assert "CAPME_BEARER_TOKEN is unset or empty" in _refusal(
        tmp_path, tls, CAPME_BEARER_TOKEN="<unset>"
    )


def test_refuse_token_empty(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    assert "CAPME_BEARER_TOKEN is unset or empty" in _refusal(tmp_path, tls, CAPME_BEARER_TOKEN="")


@pytest.mark.parametrize("length", [1, 31])
def test_refuse_token_shorter_than_32(tmp_path: Path, tls: tuple[Path, Path], length: int) -> None:
    weak = "w" * length
    msg = _refusal(tmp_path, tls, CAPME_BEARER_TOKEN=weak)
    assert "CAPME_BEARER_TOKEN is shorter than 32 characters" in msg
    assert weak not in msg


def test_token_of_exactly_32_chars_is_accepted(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    prepare_startup(
        _env(tmp_path, tls, CAPME_BEARER_TOKEN="a1" * 16),
        check_git=False,
        tailscale_runner=_no_tailscale,
    )


def test_refuse_secrets_file_tracked_by_git(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    secrets_file = repo / "secrets.env"
    secrets_file.write_text(f"CAPME_BEARER_TOKEN={TOKEN}\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "secrets.env"], cwd=repo, check=True)
    env = _env(tmp_path, tls, CAPME_SECRETS_FILE=str(secrets_file))
    del env["CAPME_BEARER_TOKEN"]
    with pytest.raises(ConfigError) as ei:
        prepare_startup(env, repo_dir=repo, tailscale_runner=_no_tailscale)
    assert "secrets file is tracked by git" in str(ei.value)
    assert TOKEN not in str(ei.value)


def test_untracked_secrets_file_is_read(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "secrets.env").write_text(f"CAPME_BEARER_TOKEN={TOKEN}\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    env = _env(tmp_path, tls, CAPME_SECRETS_FILE=str(repo / "secrets.env"))
    del env["CAPME_BEARER_TOKEN"]
    res = prepare_startup(env, repo_dir=repo, tailscale_runner=_no_tailscale)
    assert res.settings.bearer_token.get_secret_value() == TOKEN


def test_refuse_tls_items_through_startup(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    assert "CAPME_TLS_CERT is not configured" in _refusal(tmp_path, tls, CAPME_TLS_CERT="")
    assert "CAPME_TLS_KEY is not configured" in _refusal(tmp_path, tls, CAPME_TLS_KEY="")
    bad = tmp_path / "bad.key"
    bad.write_text("junk")
    msg = _refusal(tmp_path, tls, CAPME_TLS_KEY=str(bad))
    assert "CAPME_TLS_KEY cannot be loaded" in msg and TOKEN not in msg


def test_refuse_hosted_jev_in_dev(tmp_path: Path, tls: tuple[Path, Path]) -> None:
    key_value = "jev-" + secrets.token_hex(12)
    msg = _refusal(tmp_path, tls, JEV_PROVIDER="hosted", JEV_API_KEY=key_value)
    assert "hosted Jev provider configured in dev/test" in msg
    assert key_value not in msg and TOKEN not in msg


def test_refuse_invalid_bind_address_through_startup(
    tmp_path: Path, tls: tuple[Path, Path]
) -> None:
    assert "CAPME_BIND_ADDRESS" in _refusal(tmp_path, tls, CAPME_BIND_ADDRESS="nonsense")


def test_no_refusal_message_contains_any_secret_value(
    tmp_path: Path, tls: tuple[Path, Path]
) -> None:
    anth = "sk-ant-" + secrets.token_hex(16)
    for extra in (
        {"CAPME_TLS_CERT": ""},
        {"CAPME_BEARER_TOKEN": "y" * 10},
        {"CAPME_BIND_ADDRESS": "bad"},
    ):
        msg = _refusal(tmp_path, tls, ANTHROPIC_API_KEY=anth, **extra)
        assert anth not in msg and TOKEN not in msg


# ------------------------------------------------- main(): printing is redacted


def test_main_refusal_prints_redacted_named_condition_and_starts_nothing(
    tmp_path: Path, tls: tuple[Path, Path], capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[object] = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: started.append((a, k)))
    env = _env(tmp_path, tls, CAPME_TLS_CERT="")
    assert capme_main.main(env) == 1
    err = capsys.readouterr().err
    assert "CAPME_TLS_CERT is not configured" in err
    assert TOKEN not in err
    assert started == []


def test_main_redacts_secret_shaped_text_in_refusal(
    capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    leaked = "Bearer " + secrets.token_hex(16)

    def boom(*a: object, **k: object) -> None:
        raise ConfigError(f"odd failure {leaked}")

    monkeypatch.setattr(capme_main, "prepare_startup", boom)
    assert capme_main.main({}) == 1
    err = capsys.readouterr().err
    assert leaked not in err and MARKER in err


def test_main_invalid_port_refused(
    tmp_path: Path, tls: tuple[Path, Path], capsys: pytest.CaptureFixture[str]
) -> None:
    assert capme_main.main(_env(tmp_path, tls, CAPME_PORT="99999")) == 1
    assert "CAPME_PORT" in capsys.readouterr().err


def test_main_success_runs_uvicorn_with_tls_and_resolved_host(
    tmp_path: Path, tls: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr("uvicorn.run", lambda *a, **k: calls.append((a, k)))
    monkeypatch.setattr(
        capme_main,
        "prepare_startup",
        lambda env: prepare_startup(env, check_git=False, tailscale_runner=_no_tailscale),
    )
    assert capme_main.main(_env(tmp_path, tls, CAPME_PORT="9443")) == 0
    (args, kwargs), = calls
    assert args == (capme_main.APP_FACTORY,)
    assert kwargs["factory"] is True
    assert kwargs["host"] == "127.0.0.1" and kwargs["port"] == 9443
    assert kwargs["ssl_certfile"] == str(tls[0]) and kwargs["ssl_keyfile"] == str(tls[1])


def test_log_output_is_redacted_after_startup(
    tmp_path: Path, tls: tuple[Path, Path], caplog: pytest.LogCaptureFixture
) -> None:
    import logging

    prepare_startup(_env(tmp_path, tls), check_git=False, tailscale_runner=_no_tailscale)
    with caplog.at_level(logging.INFO):
        logging.getLogger("capme.test").info("token is %s", TOKEN)
    assert TOKEN not in caplog.text

