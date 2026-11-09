"""Optional pytest plugin for ``mutation_report --profile capme-mut`` (report only, never the gate).

The locked harness pins ``@settings(max_examples=N)`` on each test, which beats any profile, so
registering a profile is not enough: this plugin also caps every collected ``@given`` test at
``$CAPME_MUT_EXAMPLES`` examples (default 20) when the ``capme-mut`` profile is selected.
It is a top-level module on purpose: the report command puts its directory on ``PYTHONPATH`` so
the plugin loads even when the mutated worktree has no copy of this package. No LLM calls.
"""
from __future__ import annotations

import os
from typing import Any

import pytest
from hypothesis import settings

PROFILE = "capme-mut"
_EXAMPLES = int(os.environ.get("CAPME_MUT_EXAMPLES", "20"))
settings.register_profile(PROFILE, max_examples=_EXAMPLES, deadline=None, database=None, print_blob=True)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config: pytest.Config, items: list[Any]) -> None:
    if config.getoption("hypothesis_profile", default=None) != PROFILE:
        return
    for item in items:
        fn = getattr(item, "obj", None)
        cur = getattr(fn, "_hypothesis_internal_use_settings", None)
        if cur is not None and getattr(fn, "is_hypothesis_test", False) and cur.max_examples > _EXAMPLES:
            setattr(fn, "_hypothesis_internal_use_settings", settings(cur, max_examples=_EXAMPLES))
