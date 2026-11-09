"""Fixtures for the vanilla 11.2 suite. Nothing here touches the repo; no file is written."""
from __future__ import annotations

import capme
import pytest

from capme.jev import callsites


def pytest_report_header(config: pytest.Config) -> str:
    return f"capme imported from: {capme.__file__}"


@pytest.fixture(autouse=True)
def _reset_callsites():
    """The call-site registry is process-global; start and end every test unconfigured."""

    callsites.configure(None, "test", environ={})
    yield
    callsites.configure(None, "test", environ={})
