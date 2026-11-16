"""Unit tests for task 32 (A22): per-turn metrics, the metrics read side and the Doctor."""

from __future__ import annotations

import os
import stat
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from capme.agent.metrics import nearest_rank, project_metrics
from capme.agent.models import AgentEventKind
from capme.agent.turns import TurnRecorder
from capme.config import FrontendConfig, MuseSection, Settings
from capme.doctor import (
    CHECKS,
    DoctorEnv,
    check_acp,
    check_disk,
    check_memory,
    check_muse_key,
    check_projects,
    format_result,
    report_json,
    run_doctor,
)
from capme.memory.l3 import L3Store
from capme.sources.store import LocalFileSourceStore

SECRET = "doctor-secret-key-0123456789abcdef"


def test_nearest_rank_percentiles() -> None:
    values = [float(v) for v in range(1, 101)]
    assert nearest_rank(values, 50) == 50.0
    assert nearest_rank(values, 95) == 95.0
    assert nearest_rank([7.0], 95) == 7.0
    assert nearest_rank([3.0, 1.0, 2.0, 4.0], 50) == 2.0
    assert nearest_rank([], 50) is None


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000

    def __call__(self) -> int:
        return self.now


@pytest.mark.asyncio
async def test_recorder_stores_turn_metrics_and_permission_waits(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    clock = Clock()
    try:
        sources = LocalFileSourceStore("p", tmp_path / "snap", tmp_path / "l4.db", l3=l3)
        recorder = TurnRecorder(l3, lambda _p: sources, clock_ms=clock)
        runtime = SimpleNamespace(
            record=SimpleNamespace(agent_session_id="s1", backend=SimpleNamespace(value="KIRO_ACP")),
            project=None, turn=None, emit_lock=__import__("asyncio").Lock(), emit_owner=None,
        )
        await recorder.open_turn(runtime, "hello", None, None)
        t0 = clock.now
        await recorder.record_event(runtime, SimpleNamespace(seq=1), AgentEventKind.STATUS, {}, t0 + 40)
        await recorder.record_event(runtime, SimpleNamespace(seq=2), AgentEventKind.MESSAGE_CHUNK, {"text": "a"}, t0 + 90)
        await recorder.record_event(
            runtime, SimpleNamespace(seq=3), AgentEventKind.PERMISSION_REQUEST, {"request_id": 7}, t0 + 100
        )
        clock.now = t0 + 350
        await recorder.record_decision(runtime, 7, None, "DESKTOP", "allow_once")
        await recorder.record_event(
            runtime, SimpleNamespace(seq=4), AgentEventKind.USAGE,
            {"credits": 0.5, "input_tokens": 10, "output_tokens": 20}, t0 + 360,
        )
        clock.now = t0 + 500
        await recorder.finish(runtime, "end_turn")
        row = await l3.fetchone(
            "SELECT backend, first_event_ms, first_text_ms, duration_ms, presenter_ms, credits, input_tokens,"
            " output_tokens FROM turn_metrics WHERE agent_session_id = 's1' AND turn_index = 1"
        )
        assert row == ("KIRO_ACP", 40, 90, 500, None, 0.5, 10, 20)
        waits = await l3.fetchall("SELECT request_key, wait_ms FROM permission_waits")
        assert waits == [("s1:1:7", 250)]
    finally:
        await l3.close()


async def _seed(l3: L3Store, project_id: str, backend: str, sid: str, turns: list[tuple[int, int | None]]) -> None:
    await l3.execute(
        "INSERT INTO agent_sessions (agent_session_id, project_id, backend, title, status, created_at,"
        " last_activity_at) VALUES (?, ?, ?, 't', 'IDLE', 1, 1)",
        (sid, project_id, backend),
    )
    for i, (duration, presenter) in enumerate(turns, start=1):
        await l3.execute(
            "INSERT INTO turn_metrics (agent_session_id, turn_index, backend, first_event_ms, first_text_ms,"
            " duration_ms, presenter_ms, credits, input_tokens, output_tokens) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (sid, i, backend, 10, 20, duration, presenter, 1.0, 5, 6),
        )


@pytest.mark.asyncio
async def test_project_metrics_use_the_last_100_turns_per_backend(tmp_path: Path) -> None:
    l3 = await L3Store.open(tmp_path / "l3.db")
    try:
        # 150 turns on KIRO_ACP: durations 1..150; only 51..150 count. The other backend has 2 turns.
        await _seed(l3, "p1", "KIRO_ACP", "a", [(d, None) for d in range(1, 151)])
        await _seed(l3, "p1", "DIRECT", "b", [(100, 5), (300, 9)])
        await _seed(l3, "p2", "KIRO_ACP", "c", [(9999, None)])
        await l3.execute("INSERT INTO permission_waits (request_key, wait_ms) VALUES ('a:1:1', 40), ('a:2:1', 80)")
        out = await project_metrics(l3, "p1")
        assert out["window"] == 100
        assert set(out["backends"]) == {"KIRO_ACP", "DIRECT"}
        kiro = out["backends"]["KIRO_ACP"]
        assert kiro["turns"] == 100
        assert kiro["metrics"]["duration_ms"] == {"count": 100, "p50": 100.0, "p95": 145.0}
        assert kiro["metrics"]["presenter_ms"] == {"count": 0, "p50": None, "p95": None}
        assert kiro["metrics"]["permission_wait_ms"] == {"count": 2, "p50": 40.0, "p95": 80.0}
        direct = out["backends"]["DIRECT"]["metrics"]
        assert direct["presenter_ms"] == {"count": 2, "p50": 5.0, "p95": 9.0}
        assert direct["permission_wait_ms"]["count"] == 0
        assert (await project_metrics(l3, "none"))["backends"] == {}
    finally:
        await l3.close()


def _env(tmp_path: Path, **kw: Any) -> DoctorEnv:
    settings = Settings(bearer_token=SecretStr("t" * 40))
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path)}
    env.update(kw.pop("environ", {}))
    return DoctorEnv(settings, kw.pop("frontend", FrontendConfig()), tmp_path, env, **kw)


@pytest.mark.asyncio
async def test_muse_key_check_names_the_source_and_never_the_key(tmp_path: Path) -> None:
    ok = await check_muse_key(_env(tmp_path, environ={"MODEL_API_KEY": SECRET}))
    assert ok.ok and "MODEL_API_KEY" in ok.detail and SECRET not in ok.detail
    auth = tmp_path / "auth.json"
    auth.write_text('{"providers": {"meta": {"api_key": "%s"}}}' % SECRET)
    auth.chmod(0o644)
    frontend = FrontendConfig(muse=MuseSection(auth_file=str(auth)))
    loose = await check_muse_key(_env(tmp_path, frontend=frontend))
    assert not loose.ok and "chmod 600" in loose.detail and SECRET not in loose.detail
    auth.chmod(0o600)
    good = await check_muse_key(_env(tmp_path, frontend=frontend))
    assert good.ok and "0600" in good.detail and SECRET not in good.detail
    missing = await check_muse_key(_env(tmp_path, frontend=FrontendConfig(muse=MuseSection(auth_file=str(tmp_path / "x")))))
    assert not missing.ok and missing.fix


@pytest.mark.asyncio
async def test_acp_check_with_a_fake_agent_and_without_kiro(tmp_path: Path) -> None:
    agent = tmp_path / "kiro-fake"
    agent.write_text(
        f"#!{sys.executable}\nimport sys, json\n"
        "line = sys.stdin.readline()\n"
        "print(json.dumps({'jsonrpc': '2.0', 'id': json.loads(line)['id'], 'result': {'protocolVersion': 1}}), flush=True)\n"
        "sys.stdin.read()\n"
    )
    agent.chmod(agent.stat().st_mode | stat.S_IXUSR)
    frontend = FrontendConfig(agent={"kiro_bin": str(agent)})  # type: ignore[arg-type]
    assert (await check_acp(_env(tmp_path, frontend=frontend))).ok
    none = await check_acp(_env(tmp_path, frontend=FrontendConfig(agent={"kiro_bin": "no-such-kiro-bin"})))  # type: ignore[arg-type]
    assert not none.ok and "PATH" in none.detail


@pytest.mark.asyncio
async def test_memory_disk_and_project_paths(tmp_path: Path) -> None:
    assert (await check_memory(_env(tmp_path))).detail.endswith("GiB")
    assert (await check_disk(_env(tmp_path))).name == "Disk"
    good = SimpleNamespace(name="good", root=str(tmp_path), source_folders=(), archived=False)
    gone = SimpleNamespace(name="gone", root=str(tmp_path / "missing"), source_folders=(), archived=False)
    old = SimpleNamespace(name="old", root=str(tmp_path / "missing"), source_folders=(), archived=True)

    async def one() -> list[Any]:
        return [good, old]

    async def two() -> list[Any]:
        return [good, gone]

    assert (await check_projects(_env(tmp_path, projects=one))).ok
    bad = await check_projects(_env(tmp_path, projects=two))
    assert not bad.ok and "gone" in bad.detail and "missing" in bad.detail


@pytest.mark.asyncio
async def test_run_doctor_reports_every_check_in_order_and_survives_a_crash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import capme.doctor as doctor

    async def boom(_e: DoctorEnv) -> Any:
        raise RuntimeError(f"leak {SECRET}")

    async def passing(_e: DoctorEnv) -> Any:
        return doctor.CheckResult("fine", True, "ok")

    monkeypatch.setattr(doctor, "CHECKS", (("a", boom), ("b", passing)))
    results = await run_doctor(_env(tmp_path))
    assert [r.name for r in results] == ["a", "fine"]
    assert not results[0].ok and SECRET not in results[0].detail
    assert format_result(results[1]) == "PASS fine: ok"
    assert format_result(results[0]).startswith("FAIL a: check failed: RuntimeError (fix: ")
    report = report_json(results)
    assert report["ok"] is False and report["checks"][1]["status"] == "PASS"


def test_the_check_list_covers_requirement_22_4() -> None:
    assert [name for name, _ in CHECKS] == [
        "kiro-cli", "kiro-cli login", "ACP initialize", "Muse key", "Model API", "Ollama and tev1",
        "Memory", "Disk", "systemd user scope", "Bind address and token", "Project paths",
    ]
