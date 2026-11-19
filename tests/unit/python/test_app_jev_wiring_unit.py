"""The app installs the Jev_Classifier for every call site while it runs (and only then).

Without it every call site answers its safe default, so every proposal is HIGH_CRITICAL and the
Mutation_Risk_Gate sends everything to the desk.
"""
from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr
from starlette.testclient import TestClient

from capme.app import build_app
from capme.config import Settings
from capme.jev import callsites


def _settings() -> Settings:
    return Settings(bearer_token=SecretStr("t" * 32), env="test", ollama_host="http://127.0.0.1:9")


def test_classifier_is_installed_during_the_app_lifespan_only(tmp_path: Path) -> None:
    parts = build_app(_settings(), l3_path=tmp_path / "l3.db", tick_interval_s=None, jev_enabled=True)
    assert callsites._runtime.client is None
    with TestClient(parts.asgi):
        assert callsites._runtime.client is not None
    assert callsites._runtime.client is None


def test_classifier_is_not_installed_unless_enabled(tmp_path: Path) -> None:
    parts = build_app(_settings(), l3_path=tmp_path / "l3.db", tick_interval_s=None)
    with TestClient(parts.asgi):
        assert callsites._runtime.client is None
