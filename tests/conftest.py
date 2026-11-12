"""Repository-level test isolation shared by every Python test under ``tests``.

Arbiter ruling (capme-agent-frontend DISPUTE_RESOLUTION.md, cross-harness secret-registry
pollution): ``capme.security.redact`` keeps the configured secret values in one process-wide
registry. Tests that call ``configure_secrets`` (directly, or through ``prepare_startup`` or
``MuseProvider``) must not leak those values into later tests. For example, the engine 4.2
harness configures digit-only secrets, which then redact the all-zero ``prev_record_sha256`` in
a later Turn_Record and break its hash chain.

This file is not part of any locked harness. The shared locked helper is the conftest in the
Python property-harness root, and the harness hashes cover only files inside that harness tree.
"""
from __future__ import annotations

from collections.abc import Iterator

import pytest

from capme.security.redact import configure_secrets


@pytest.fixture(autouse=True)
def _reset_secret_registry() -> Iterator[None]:
    """Start and end every test with no configured secret values."""
    configure_secrets(())
    yield
    configure_secrets(())
