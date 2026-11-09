"""Throwaway pytest plugin (experiment): mutation-only Hypothesis profile 'capme-mut'.

The locked harness pins @settings(max_examples=N) on each test, which beats any profile.
So the profile alone is not enough: this plugin also caps every collected @given test's
max_examples at CAPME_MUT_EXAMPLES (default 20) at collection time.
"""
import os

import pytest
from hypothesis import settings

_EX = int(os.environ.get("CAPME_MUT_EXAMPLES", "20"))
settings.register_profile("capme-mut", max_examples=_EX, deadline=None, database=None, print_blob=True)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    if config.getoption("hypothesis_profile", default=None) != "capme-mut":
        return
    for item in items:
        fn = getattr(item, "obj", None)
        cur = getattr(fn, "_hypothesis_internal_use_settings", None)
        if cur is not None and getattr(fn, "is_hypothesis_test", False) and cur.max_examples > _EX:
            fn._hypothesis_internal_use_settings = settings(cur, max_examples=_EX)
