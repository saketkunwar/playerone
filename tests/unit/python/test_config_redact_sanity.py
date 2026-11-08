from pathlib import Path

import pytest

from capme.config import ConfigError, load_settings
from capme.security.redact import redact_with

TOKEN = "t" * 40


def test_weak_token_refused() -> None:
    with pytest.raises(ConfigError) as ei:
        load_settings({"CAPME_BEARER_TOKEN": "short-secret"}, check_git=False)
    assert "short-secret" not in str(ei.value)


def test_unset_token_refused() -> None:
    with pytest.raises(ConfigError):
        load_settings({"CAPME_SECRETS_FILE": "/nonexistent"}, check_git=False)


def test_secrets_file_and_env_precedence(tmp_path: Path) -> None:
    f = tmp_path / "s.env"
    f.write_text(f"CAPME_BEARER_TOKEN={TOKEN}\nCAPME_LLM_MODEL=m1\n")
    s = load_settings({"CAPME_SECRETS_FILE": str(f), "CAPME_LLM_MODEL": "m2"}, check_git=False)
    assert s.bearer_token.get_secret_value() == TOKEN
    assert s.llm_model == "m2"
    assert s.llm_max_tokens == 4096 and s.session_idle_s == 1800


def test_redaction_invariant() -> None:
    a, b = "abcdefgh12345", "12345xyzxyz99"
    out = redact_with(f"x {a}{b} y Bearer zzz", [a, b])
    assert a not in out and b not in out and "zzz" not in out
