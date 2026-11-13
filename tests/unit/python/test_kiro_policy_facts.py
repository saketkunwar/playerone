"""Policy_Profile facts of `kiro-cli acp` (task 18.1; marker ``kiro``).

Each test starts a real ``kiro-cli acp`` child in a temporary git repository (uses credits) and
writes a generated profile ``capme-probe-<uuid>*.json`` to ``~/.kiro/agents/``, deleted afterwards.
Run them on their own, with a cheap model:
    CAPME_KIRO_TEST_MODEL=claude-haiku-5.5 pytest tests/unit/python/test_kiro_policy_facts.py -m kiro -s
The measured facts are printed as JSON lines (``POLICY_FACT``) and written to
``$KIROCREW_SCRATCH/policy-facts-<name>.json`` when that variable is set, for ``acp-spike.md``.
The timeout test waits ``CAPME_KIRO_PERMISSION_WAIT_S`` seconds (default 650).
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Any

import pytest

import kiro_acp_probe as base
import kiro_policy_probe as pol

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
]


def _run(name: str, coro: Any) -> Any:
    out = asyncio.run(coro)
    out.pop("_log", None)
    out.pop("stderr_tail", None)
    print("POLICY_FACT", name, json.dumps(out, default=str))
    scratch = os.environ.get("KIROCREW_SCRATCH")
    if scratch:
        Path(scratch).mkdir(parents=True, exist_ok=True)
        (Path(scratch) / f"policy-facts-{name}.json").write_text(json.dumps(out, indent=2, default=str))
    assert "error" not in out, out.get("error")
    assert out["leftover_probe_profiles"] == [], "probe profiles were not deleted"
    return out


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return base.make_repo(tmp_path / "repo")


def test_generated_json_profile_is_listed_applied_and_allow_exclude_work(repo: Path) -> None:
    out = _run("profile_rules", pol.scenario_profile_rules(repo))
    assert out["listed"]["main"] is True and out["applied"]["current"] == out["names"]["main"]
    # an allowed write arrives as tool_call events with their input and needs no permission request
    ok = out["allowed_write"]
    assert ok["permission_capabilities"] == [] and ok["exists"] is True
    assert ok["tool_calls"] and any(c["has_rawInput"] for c in ok["tool_calls"])
    # a write to an excluded path arrives as an fs_write permission request (and, rejected, is not written)
    ex = out["excluded_write"]
    assert "fs_write" in ex["permission_capabilities"] and ex["exists"] is False
    assert out["allowed_shell"]["permission_capabilities"] == []
    assert out["allowed_shell"]["tool_calls"]


def test_changed_profile_reread_on_reselect(repo: Path) -> None:
    out = _run("reread", pol.scenario_reread(repo))
    assert out["listed"] is True and out["applied"]["current"]
    assert out["v1_echo"]["permission_capabilities"] == []  # v1 allows echo
    # a changed profile is re-read: without any re-selection the next echo already asks (shell, v2 has no allow)
    assert out["v2_no_reselect"]["permission_capabilities"] == ["shell"]
    assert out["v2_after_vibe_roundtrip"]["permission_capabilities"] == ["shell"]


def test_effect_ask_rule(repo: Path) -> None:
    out = _run("effect_ask", pol.scenario_effect_ask(repo))
    assert out["listed"] is True
    assert "fs_write" in out["asked_path"]["permission_capabilities"] and out["asked_path"]["exists"] is False
    assert out["plain_path"]["permission_capabilities"] == [] and out["plain_path"]["exists"] is True


def test_unanswered_permission_request_timeout(repo: Path) -> None:
    out = _run("permission_timeout", pol.scenario_permission_timeout(repo, pol.wait_seconds()))
    assert out["request_arrived"] is True
    # recorded fact: no timeout was observed (ended_after_s is None) within the wait
