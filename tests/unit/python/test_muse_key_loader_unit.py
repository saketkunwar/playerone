"""Unit tests for the Muse key loader and the provider factory (capme-agent-frontend 5.2)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capme.config import ConfigError
from capme.llm.muse_provider import load_muse_key
from capme.security.redact import redact


def _auth(tmp_path: Path, mode: int = 0o600) -> Path:
    path = tmp_path / "auth.json"
    path.write_text(json.dumps({"access_token": "tok-not-used", "providers": {"meta": {"api_key": "file-key-123"}}}))
    path.chmod(mode)
    return path


def test_env_key_wins(tmp_path: Path) -> None:
    env = {"MODEL_API_KEY": "env-key-1234", "CAPME_MUSE_AUTH_FILE": str(_auth(tmp_path))}
    assert load_muse_key(env).get_secret_value() == "env-key-1234"


def test_file_key_used_and_access_token_ignored(tmp_path: Path) -> None:
    assert load_muse_key({"CAPME_MUSE_AUTH_FILE": str(_auth(tmp_path))}).get_secret_value() == "file-key-123"


def test_group_readable_file_refused(tmp_path: Path) -> None:
    path = _auth(tmp_path, 0o640)
    with pytest.raises(ConfigError) as raised:
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(path)})
    assert str(path) in str(raised.value)
    assert "file-key-123" not in str(raised.value)


def test_missing_and_unparseable_refused(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(tmp_path / "none.json")})
    bad = tmp_path / "bad.json"
    bad.write_text("{")
    bad.chmod(0o600)
    with pytest.raises(ConfigError):
        load_muse_key({"CAPME_MUSE_AUTH_FILE": str(bad)})


def test_provider_registers_key_for_redaction() -> None:
    from pydantic import SecretStr

    from capme.llm.muse_provider import MuseProvider

    MuseProvider(SecretStr("redact-me-key-1"), "m", "https://x.test", client=object())
    assert "redact-me-key-1" not in redact("hello redact-me-key-1")
