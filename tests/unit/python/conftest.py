"""Keep every unit test away from the repository's real verification log and the user's git config.

The default ``VERIFICATION_LOG_PATH`` is relative (``verification/log/verification_log.jsonl``).
Running from the repository root would resolve it to the real log, so each test runs in
its own empty working directory and without an inherited ``VERIFICATION_LOG_PATH``.

Tests that build throwaway git repositories must not depend on the user's global git
configuration (for example ``commit.gpgsign=true``, which fails without a terminal). Every
test therefore sees a fixed global config and no system config.
"""
from __future__ import annotations

from pathlib import Path

import pytest

_HERMETIC_GITCONFIG = """\
[user]
\tname = capme-test
\temail = capme-test@example.invalid
[commit]
\tgpgsign = false
[tag]
\tgpgsign = false
[init]
\tdefaultBranch = main
"""


def pytest_configure(config: pytest.Config) -> None:
    """Register the ``tev1`` marker (no ini file at the repository root)."""
    config.addinivalue_line(
        "markers",
        "tev1: calls the real tev1 model through local Ollama (Req 24.42); never mocked or skipped",
    )
    config.addinivalue_line(
        "markers", "kiro: starts a real `kiro-cli acp` child (uses credits); run on its own, never in parallel"
    )
    config.addinivalue_line(
        "markers", "muse: calls the real Muse API (uses tokens); needs the Muse key file; run on its own"
    )
    config.addinivalue_line(
        "markers",
        "phone: drives the USB phone with adb (task 34.2); skipped unless CAPME_PHONE_TEST=1 and a device is attached; run on its own",
    )


@pytest.fixture(scope="session")
def _hermetic_gitconfig(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("gitconfig") / "gitconfig"
    path.write_text(_HERMETIC_GITCONFIG, encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _isolate_git_config(_hermetic_gitconfig: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(_hermetic_gitconfig))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for name in ("GIT_CONFIG_COUNT", "GIT_CONFIG_PARAMETERS", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _isolate_verification_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("VERIFICATION_LOG_PATH", raising=False)
    monkeypatch.chdir(tmp_path)
