"""Pytest plugin for the locked Python property harness (design "Python telemetry plugin").

Load it with ``-p capme_verification.pytest_capme``. It exists because pytest parses
``--hypothesis-profile=capme-gate`` before it imports any harness module, so the profile
must already be registered when pytest starts. It also records Hypothesis_Telemetry per
test to ``$CAPME_TELEMETRY_PATH`` and turns a skipped ``tev1`` test into a failure (Req 24.42).

The same behavior is in ``harness/templates/conftest.py.tmpl`` (the shared locked helper,
installed only when the pipeline writes a harness). When that locked ``conftest.py`` (the one
in the Python harness root) is loaded, this plugin keeps its profiles and does nothing else,
so telemetry is written once.

Differences from the template: the property ID is also read from ``property_<n>`` in a test
name (the first locked harness names its tests that way). No LLM calls.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.request
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import settings
from hypothesis.internal.observability import (
    add_observability_callback,
    remove_observability_callback,
)

_COMMON: dict[str, Any] = {"max_examples": 200, "deadline": None, "print_blob": True}
settings.register_profile("capme", **_COMMON)
settings.register_profile("capme-gate", database=None, **_COMMON)  # stored examples never decide
settings.load_profile("capme")

_MARKER = "[REDACTED]"
_STATE_KEY = pytest.StashKey[dict[str, Any]]()
_LOCKED_CONFTEST_SUFFIX = ("properties", "python", "conftest.py")
_PROPERTY_ID = re.compile(r"(?:[Pp]|property_)(\d+)")


def _locked_conftest_active(config: pytest.Config) -> bool:
    """True when the shared locked Python-harness ``conftest.py`` is loaded."""
    for plugin in config.pluginmanager.get_plugins():
        file = getattr(plugin, "__file__", None)
        if isinstance(file, str) and Path(file).parts[-3:] == _LOCKED_CONFTEST_SUFFIX:
            return True
    return False


def _redaction() -> tuple[list[str], list[re.Pattern[str]]]:
    path = os.environ.get("CAPME_REDACT_JSON")
    if not path or not Path(path).is_file():
        return [], []
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        values = [v for v in data.get("secret_values", []) if isinstance(v, str) and v]
        pats = [re.compile(p) for p in data.get("secret_patterns", []) if isinstance(p, str)]
    except (OSError, ValueError, re.error):
        return [], []
    return sorted(values, key=lambda s: (-len(s), s)), pats


def _redact(text: str) -> str:
    values, pats = _redaction()
    while True:
        prev = text
        for v in values:
            text = text.replace(v, _MARKER)
        for p in pats:
            text = p.sub(_MARKER, text)
        if text == prev:
            return text


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "tev1: calls the real tev1 model through local Ollama")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if item.get_closest_marker("tev1") is not None:
            item.add_marker(pytest.mark.usefixtures("tev1_warmup"))


@pytest.fixture(scope="session")
def tev1_warmup() -> None:
    """Warm ``tev1`` once per session so cold-load time is excluded (Req 24.42)."""
    host = os.environ.get("OLLAMA_HOST", "http://localhost:11434").rstrip("/")
    body = json.dumps({"model": "tev1", "prompt": "", "keep_alive": "30m", "stream": False})
    req = urllib.request.Request(
        f"{host}/api/generate", data=body.encode(), headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:  # noqa: S310
            resp.read()
    except Exception as err:  # a missing tev1 is a failure, never a skip
        pytest.fail(f"tev1 warm-up failed: {type(err).__name__}")


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item: pytest.Item) -> None:
    if _locked_conftest_active(item.config):
        return
    state: dict[str, Any] = {
        "examples": 0, "shrinks": 0, "counterexample": None, "seen": False, "start": time.time(),
    }

    def callback(obs: Any) -> None:
        if getattr(obs, "type", None) != "test_case":
            return
        status = getattr(obs, "status", None)
        how = str(getattr(obs, "how_generated", "") or "")
        phase = getattr(getattr(obs, "metadata", None), "phase", None)
        state["seen"] = True
        if status in ("passed", "failed"):
            state["examples"] += 1
        if "shrink" in how or phase == "shrink":
            state["shrinks"] += 1
        if status == "failed" and how == "minimal failing test case":
            state["counterexample"] = str(getattr(obs, "representation", ""))

    state["callback"] = callback
    item.stash[_STATE_KEY] = state
    add_observability_callback(callback)


def _write(item: pytest.Item, outcome: str, duration_s: float) -> None:
    path = os.environ.get("CAPME_TELEMETRY_PATH")
    state = item.stash.get(_STATE_KEY, None)
    if not path or state is None:
        return
    match = _PROPERTY_ID.search(item.name)
    cex = state["counterexample"]
    row = {
        "language": "python",
        "oracle_name": item.name,
        "property_id": int(match.group(1)) if match else 0,
        "examples_tried": state["examples"] if state["seen"] else None,
        "shrink_steps": state["shrinks"] if state["seen"] else None,
        "counterexample": _redact(cex) if cex is not None else None,
        "seed": os.environ.get("CAPME_SEED"),
        "wall_clock_ms": int(duration_s * 1000),
        "outcome": outcome,
    }
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]) -> Generator[None, Any, None]:
    outcome = yield
    if _locked_conftest_active(item.config):
        return
    rep = outcome.get_result()
    if rep.skipped and not hasattr(rep, "wasxfail"):
        lr = rep.longrepr
        reason = str(lr[2] if isinstance(lr, tuple) and len(lr) == 3 else lr)
        if item.get_closest_marker("tev1") is not None or "tev1" in reason.lower():
            rep.outcome = "failed"
            rep.longrepr = f"tev1 test skipped, which is a failure at the gate: {reason}"
    if rep.when == "call":
        _write(item, "PASSED" if rep.passed else "FAILED", rep.duration)
    elif rep.when == "setup" and not rep.passed:
        _write(item, "ERROR", rep.duration)


@pytest.hookimpl(trylast=True)
def pytest_runtest_teardown(item: pytest.Item) -> None:
    state = item.stash.get(_STATE_KEY, None)
    if state is not None:
        try:
            remove_observability_callback(state["callback"])
        except Exception:  # callback already gone
            pass
