"""Fixtures for the vanilla 4.2 suite. Everything is written under pytest's tmp_path."""
from __future__ import annotations

import logging
from collections.abc import Iterator
from pathlib import Path

import pytest

from capme.security import redact as redact_mod


@pytest.fixture(autouse=True)
def _clean_redaction_state() -> Iterator[None]:
    """The configured secret set is process-global; start and finish every test empty."""
    redact_mod.configure_secrets([])
    yield
    redact_mod.configure_secrets([])


@pytest.fixture(autouse=True)
def _no_project_env_leak(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests that need VERIFICATION_PROJECT_ID set it themselves."""
    monkeypatch.delenv("VERIFICATION_PROJECT_ID", raising=False)


@pytest.fixture
def log_path(tmp_path: Path) -> Path:
    """A log path inside tmp_path; never the repo's verification log."""
    return tmp_path / "log" / "verification_log.jsonl"


@pytest.fixture
def clean_root_logger() -> Iterator[logging.Logger]:
    """Snapshot and restore the root logger's handlers, filters and level."""
    root = logging.getLogger()
    handlers = list(root.handlers)
    filters = list(root.filters)
    level = root.level
    handler_filters = {h: list(h.filters) for h in handlers}
    yield root
    for h in list(root.handlers):
        if h not in handlers:
            root.removeHandler(h)
    for f in list(root.filters):
        if f not in filters:
            root.removeFilter(f)
    for h, fl in handler_filters.items():
        for f in list(h.filters):
            if f not in fl:
                h.removeFilter(f)
    root.setLevel(level)
