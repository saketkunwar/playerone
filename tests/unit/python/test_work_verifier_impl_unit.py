from pathlib import Path

from capme.agent.work.checks import is_check_stale, run_check
from capme.agent.work.diff import compute_work_diff, snapshot


def test_nongit_diff(tmp_path: Path) -> None:
    (tmp_path / "a.txt").write_text("x\n")
    (tmp_path / "b.txt").write_text("y\n")
    before = snapshot(tmp_path)
    (tmp_path / "a.txt").write_text("z\n")
    (tmp_path / "b.txt").unlink()
    (tmp_path / "c.txt").write_text("n\n")
    d = compute_work_diff(before, tmp_path)
    assert d.paths == {"a.txt", "b.txt", "c.txt"}
    assert "+z" in d.unified_diff


def test_limit(tmp_path: Path) -> None:
    for n in "abc":
        (tmp_path / n).write_text(n)
    assert snapshot(tmp_path, file_limit=2).available is False


def test_stale() -> None:
    ev = [{"session_id": "s", "at": 5, "kind": "FILE_WRITE", "decision": "ALLOWED"}]
    assert is_check_stale(4, "s", ev)
    assert not is_check_stale(5, "s", ev)
    assert not is_check_stale(4, "t", ev)


def test_run_check_passes_uncapped(tmp_path: Path) -> None:
    import asyncio

    r = asyncio.run(run_check(["true"], root=tmp_path, allow_uncapped=True))
    assert r.status == "PASSED"
