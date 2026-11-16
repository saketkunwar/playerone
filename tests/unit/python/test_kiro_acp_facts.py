"""Facts about `kiro-cli acp` that the agent front end depends on (task 2.1; marker ``kiro``).

Each test starts a real ``kiro-cli acp`` child in a temporary git repository, so it uses credits.
Run them on their own:  pytest tests/unit/python/test_kiro_acp_facts.py -m kiro
Skipped when `kiro-cli` is not on PATH. The facts are written to
``$KIROCREW_SCRATCH/acp-facts.json`` (or the pytest tmp dir) for ``acp-spike.md``.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

import kiro_acp_probe as probe

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
]


def _run(coro: Any) -> Any:
    out = asyncio.run(coro)
    out.pop("_log", None)
    assert "error" not in out, out.get("error")
    return out


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    return probe.make_repo(tmp_path / "repo")


def test_handshake_advertises_load_session_and_modes(repo: Path) -> None:
    out = _run(probe.scenario_handshake(repo))
    caps = out["initialize"]["agentCapabilities"]
    assert caps["loadSession"] is True
    assert caps["_meta"]["kiro"]["replayMarking"] is True
    sess = out["session_new"]
    modes = [m["id"] for m in sess["modes"]["availableModes"]]
    assert {"vibe", "spec", "plan"} <= set(modes)
    assert sess["modes"]["currentModeId"] == "vibe"
    assert any(o["id"] == "mode" for o in sess["configOptions"])


def test_both_set_mode_and_set_config_option_change_the_mode(repo: Path) -> None:
    out = _run(probe.scenario_modes(repo))
    kinds = [u["kind"] for u in out["set_mode_spec"]["updates"]]
    assert any(u.get("mode") == "spec" for u in out["set_mode_spec"]["updates"]), kinds
    assert out["set_config_plan"]["currentValue"] == "plan"
    # an unknown value is not an error: the mode silently falls back to the default
    assert out["set_config_bogus"]["error"] is None and out["set_config_bogus"]["currentValue"] == "vibe"
    assert out["set_mode_bogus"] == {}


def test_write_command_delete_and_fetch_each_ask_permission_and_a_reject_blocks_them(repo: Path) -> None:
    out = _run(probe.scenario_tools(repo))
    turns = out["turns"]
    cap = {name: [p["_meta"]["kiro"]["consent"]["capability"] for p in t["permission_requests"]]
           for name, t in turns.items()}
    assert cap["execute"] == ["shell"] and cap["delete"] in (["shell"], ["fs_write"])  # 3.3.0 reports shell; older versions fs_write
    assert cap["move"] == ["shell"] and cap["fetch"] == ["web_fetch"] and cap["write"] == ["fs_write"]
    assert turns["execute"]["tool_calls"][0]["kind"] == "execute"
    assert "command" in turns["execute"]["tool_calls"][0]["rawInput"]
    # kiro-cli 3.3.0: a delete is a shell `rm` (kind execute, capability shell). Earlier versions had a
    # `delete` tool kind with a `targetFile` input and capability fs_write. Both shapes must stay gated.
    first_delete = turns["delete"]["tool_calls"][0]
    assert first_delete["kind"] in {"delete", "execute"}
    if first_delete["kind"] == "execute":
        assert "x.txt" in str(first_delete["rawInput"].get("command"))
    else:
        assert "targetFile" in first_delete["rawInput"]
    assert turns["move"]["tool_calls"][0]["kind"] == "execute"  # a move is a shell `mv`, not its own kind
    assert turns["fetch"]["tool_calls"][0]["kind"] == "fetch" and "url" in turns["fetch"]["tool_calls"][0]["rawInput"]
    diff = [c for c in turns["write"]["tool_calls"] if c.get("content") and c["content"][0].get("type") == "diff"]
    assert diff, "a rejected write still carries the diff"
    assert out["files_after"] == ["README.md", "a.txt", "x.txt"]  # nothing changed on disk


def test_cancel_stops_a_running_turn_and_a_pending_permission_without_an_answer(repo: Path) -> None:
    out = _run(probe.scenario_cancel(repo))
    assert out["running"]["stop"] == {"stopReason": "cancelled"} and out["running"]["secs_to_stop"] < 2
    assert out["permission_pending"] is True
    assert out["pending"]["stop"] == {"stopReason": "cancelled"}  # no permission answer needed
    assert out["pending_txt_exists"] is False
    assert out["after_cancel_text"].strip().lower().startswith("alive")  # session survives


def test_load_replays_history_marked_and_keeps_context(tmp_path: Path) -> None:
    out = _run(probe.scenario_load(probe.make_repo(tmp_path / "repo")))
    second = out["second_run"]
    assert second["load_session_cap"] is True
    assert second["replay_marked_count"] > 0
    assert set(second["replay_unmarked_kinds"]) <= {
        "available_commands_update", "config_option_update", "session_info_update"}
    assert second["live_marked_replay"] == 0
    assert "pineapple" in second["live_text"].lower()


def test_mcp_stdio_server_in_session_new_is_asked_about_and_output_is_in_tool_call_update(tmp_path: Path) -> None:
    repo = probe.make_repo(tmp_path / "repo")
    out = _run(probe.scenario_mcp(repo, probe.write_mcp_server(tmp_path / "mcp")))
    perm = out["permission_requests"][0]["_meta"]["kiro"]
    assert perm["consent"]["capability"] == "mcp"
    assert perm["mcpTool"]["identity"] == {"serverName": "probe", "toolName": "probe_echo"}
    assert out["marker_in_tool_updates"] is True


@pytest.mark.parametrize("flag", ["--trust-tools=x", "--model=x"])
def test_v3_engine_rejects_the_v2_only_flags(flag: str) -> None:
    import subprocess
    r = subprocess.run([*probe.ACP, flag], capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    assert r.returncode != 0


def test_systemd_run_scope_keeps_the_stdio_pipes(repo: Path) -> None:
    if shutil.which("systemd-run") is None:
        pytest.skip("systemd-run is not installed")
    out = _run(probe.scenario_scope(repo))
    assert out["initialize_ok"] is True and out["text"].strip().lower() == "ready"
    assert ".scope" in out["wrapper_pid_cgroup"]

