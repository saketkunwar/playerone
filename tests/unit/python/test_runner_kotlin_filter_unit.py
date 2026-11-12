"""Kotlin test filter uses only the bare task id (design V-6 exception)."""
from __future__ import annotations

from pathlib import Path

from capme_verification.harness import hashes
from capme_verification.harness import runner


def _kotlin_filter(ref: str, tmp_path: Path) -> str:
    cmd, cwd = runner.command_for("kotlin", tmp_path, ref, 5, tmp_path / "j.xml")
    assert cwd == tmp_path / "src" / "android"
    i = cmd.index("--tests")
    return cmd[i + 1]


def test_engine_ref_filter_unchanged(tmp_path: Path) -> None:
    assert _kotlin_filter("24.4", tmp_path) == "capme.properties.24_4.*"


def test_namespaced_ref_uses_bare_id(tmp_path: Path) -> None:
    assert (
        _kotlin_filter("capme-agent-frontend/14.4", tmp_path)
        == "capme.properties.14_4.*"
    )


def test_typescript_and_python_commands_unchanged(tmp_path: Path) -> None:
    j = tmp_path / "j.xml"
    py, py_cwd = runner.command_for("python", tmp_path, "24.4", 5, j)
    d = tmp_path / hashes.task_dirs("24.4")["python"]
    assert py[1:4] == ["-m", "pytest", str(d)]
    assert "--hypothesis-seed=5" in py and py_cwd == tmp_path
    ts, ts_cwd = runner.command_for("typescript", tmp_path, "24.4", 5, j)
    flt = hashes.task_dirs("24.4")["typescript"].rstrip("/") + "/"
    assert ts[:5] == ["npx", "--no-install", "vitest", "run", flt]
    assert ts_cwd == tmp_path / "src" / "desktop"
