"""Keep every unit test away from the repository's real verification log.

The default ``VERIFICATION_LOG_PATH`` is relative (``verification/log/verification_log.jsonl``).
Running from the repository root would resolve it to the real log, so each test runs in
its own empty working directory and without an inherited ``VERIFICATION_LOG_PATH``.
"""
from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_verification_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERIFICATION_LOG_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
