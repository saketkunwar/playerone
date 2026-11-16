"""Task 34.4 (1), repository part: no secret in a tracked file or in the history (engine Req 23.8, via Req 20.1).

Engine Req 23.8: every secret stays out of committed files. Two scans, both over ``git ls-files`` content (working
tree) and over every added line of ``git log -p --all``:

* secret-shaped strings: the redactor's key patterns with a realistic length, plus a few well-known credential
  shapes (cloud access key ids, GitHub tokens, private-key blocks, ``Bearer`` or ``capme.bearer.`` followed by a long
  token);
* the real values held on this machine in ``~/.config/capme/secrets.env`` and ``~/.config/muse/auth.json``. They are
  read inside the test only, never printed, never put in an assertion message. A hit is reported as file and line
  (for history: the abbreviated commit, the file and the line of the added text).

The scanner is tested on a throw-away repository first, so a clean result of the real scan is not vacuous.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterable, Iterator
from pathlib import Path
from uuid import uuid4

import pytest

REPO = Path(__file__).resolve().parents[3]

# Built at run time: this file holds no secret-shaped literal.
_SK = "sk-" + "ant-"
_AKIA = "AK" + "IA"
_GHP = "gh" + "p_"
_PEM = "-----BEGIN " + "(?:[A-Z]+ )?PRIVATE KEY-----"

SHAPES: dict[str, re.Pattern[bytes]] = {
    "anthropic key": re.compile(rb"sk-ant-[A-Za-z0-9_\-]{20,}"),
    "langfuse public key": re.compile(rb"pk-lf-[A-Za-z0-9\-]{20,}"),
    "langfuse secret key": re.compile(rb"sk-lf-[A-Za-z0-9\-]{20,}"),
    "bearer header value": re.compile(rb"Bearer\s+[A-Za-z0-9._~+/\-]{32,}={0,2}"),
    "capme bearer subprotocol": re.compile(rb"capme\.bearer\.[A-Za-z0-9._~\-]{32,}"),
    "cloud access key id": re.compile(_AKIA.encode() + rb"[0-9A-Z]{16}"),
    "github token": re.compile(_GHP.encode() + rb"[A-Za-z0-9]{36}"),
    "private key block": re.compile(_PEM.encode()),
}

_SECRET_NAME = re.compile(r"key|token|secret|passw|credential", re.IGNORECASE)
_MIN_REAL = 12  # a real credential is longer; shorter values would only produce false hits


def _real_values() -> dict[str, bytes]:
    """Label -> value of the secrets held on this machine. The label never holds a value."""
    found: dict[str, bytes] = {}
    env = Path("~/.config/capme/secrets.env").expanduser()
    if env.is_file():
        for line in env.read_text(errors="replace").splitlines():
            name, sep, value = line.strip().partition("=")
            value = value.strip().strip("'\"")
            if sep and not name.startswith("#") and len(value) >= _MIN_REAL and _SECRET_NAME.search(name):
                found[f"secrets.env:{name.strip()}"] = value.encode()
    auth = Path(os.environ.get("CAPME_MUSE_AUTH_FILE") or "~/.config/muse/auth.json").expanduser()
    if auth.is_file():
        try:
            data = json.loads(auth.read_text(errors="replace"))
        except ValueError:
            data = None

        def walk(node: object, path: str) -> Iterator[tuple[str, str]]:
            if isinstance(node, dict):
                for k, v in node.items():
                    yield from walk(v, f"{path}.{k}")
            elif isinstance(node, list):
                for i, v in enumerate(node):
                    yield from walk(v, f"{path}[{i}]")
            elif isinstance(node, str):
                yield path, node

        for path, value in walk(data, "auth.json"):
            if len(value) >= _MIN_REAL and _SECRET_NAME.search(path):
                found[path] = value.encode()
    return found


def _line_hits(data: bytes, needles: dict[str, bytes], shapes: dict[str, re.Pattern[bytes]]) -> Iterator[tuple[int, str]]:
    """(1-based line, label) of every hit in ``data``. Never yields a value."""
    for label, value in needles.items():
        start = data.find(value)
        while start != -1:
            yield data.count(b"\n", 0, start) + 1, label
            start = data.find(value, start + 1)
    for label, pattern in shapes.items():
        for m in pattern.finditer(data):
            yield data.count(b"\n", 0, m.start()) + 1, label


def scan_tree(repo: Path, needles: dict[str, bytes], shapes: dict[str, re.Pattern[bytes]]) -> list[tuple[str, int, str]]:
    listing = subprocess.run(["git", "ls-files", "-z"], cwd=repo, capture_output=True, check=True).stdout
    hits: list[tuple[str, int, str]] = []
    for name in listing.split(b"\0"):
        if not name:
            continue
        path = repo / name.decode("utf-8", "surrogateescape")
        if not path.is_file() or path.is_symlink():
            continue
        hits.extend((name.decode("utf-8", "replace"), no, label) for no, label in _line_hits(path.read_bytes(), needles, shapes))
    return hits


_HUNK = re.compile(rb"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def scan_history(repo: Path, needles: dict[str, bytes], shapes: dict[str, re.Pattern[bytes]]) -> list[tuple[str, str, int, str]]:
    """(commit, file, line, label) of every added line of ``git log -p --all`` that holds a secret or a secret shape."""
    cmd = ["git", "log", "--all", "-p", "-U0", "--no-color", "--no-ext-diff", "--text", "--format=%x00%h"]
    hits: list[tuple[str, str, int, str]] = []
    commit, name, lineno = "", "", 0
    with subprocess.Popen(cmd, cwd=repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip(b"\n")
            if line.startswith(b"\0"):
                commit, name, lineno = line[1:].decode(), "", 0
                continue
            if line.startswith(b"+++ "):
                name = line[4:].decode("utf-8", "replace").removeprefix("b/")
                continue
            m = _HUNK.match(line)
            if m:
                lineno = int(m.group(1))
                continue
            if line.startswith(b"+") and not line.startswith(b"+++"):
                hits.extend((commit, name, lineno, label) for _no, label in _line_hits(line[1:], needles, shapes))
                lineno += 1
        assert proc.wait() == 0, "git log failed"
    return hits


def _git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=repo, check=True, capture_output=True)


def test_scanner_finds_planted_values_in_files_and_in_deleted_history(tmp_path: Path) -> None:
    value = "plant34-" + uuid4().hex
    shaped = _SK + uuid4().hex + uuid4().hex
    _git(tmp_path, "init", "-q")
    (tmp_path / "keep.txt").write_text("fine\n")
    (tmp_path / "gone.txt").write_text(f"one\ntwo {value}\nthree {shaped}\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "add")
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "now.txt").write_text(f"a\nb\nc {value}\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "move")
    needles = {"planted": value.encode()}

    tree = scan_tree(tmp_path, needles, SHAPES)
    assert tree == [("now.txt", 3, "planted")]
    history = scan_history(tmp_path, needles, SHAPES)
    assert sorted((f, n, label) for _c, f, n, label in history) == [
        ("gone.txt", 2, "planted"), ("gone.txt", 3, "anthropic key"), ("now.txt", 3, "planted")
    ]
    assert all(value not in repr(h) and shaped not in repr(h) for h in tree + history)  # type: ignore[operator]


def test_scanner_is_quiet_on_a_clean_repository(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.txt").write_text("Bearer <token>\nsk-ant-xxxx\ncapme.bearer.\n")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-qm", "x")
    assert scan_tree(tmp_path, {}, SHAPES) == []
    assert scan_history(tmp_path, {}, SHAPES) == []


def _report(hits: Iterable[tuple[object, ...]]) -> str:
    return "; ".join(":".join(str(p) for p in h) for h in sorted(set(hits), key=str))


def test_tracked_files_hold_no_secret_shaped_string() -> None:
    hits = scan_tree(REPO, {}, SHAPES)
    assert not hits, f"secret-shaped string in a tracked file (file:line:kind): {_report(hits)}"


def test_tracked_files_hold_no_real_secret_value_of_this_machine() -> None:
    needles = _real_values()
    if not needles:
        pytest.skip("no secrets file and no Muse auth file on this machine")
    hits = scan_tree(REPO, needles, {})
    assert not hits, f"a real secret value is in a tracked file (file:line:which): {_report(hits)}"


def test_history_holds_no_secret_shaped_string() -> None:
    hits = scan_history(REPO, {}, SHAPES)
    assert not hits, f"secret-shaped string added in history (commit:file:line:kind): {_report(hits)}"


def test_history_holds_no_real_secret_value_of_this_machine() -> None:
    needles = _real_values()
    if not needles:
        pytest.skip("no secrets file and no Muse auth file on this machine")
    hits = scan_history(REPO, needles, {})
    assert not hits, f"a real secret value was committed (commit:file:line:which): {_report(hits)}"


def test_real_secret_files_are_not_in_the_repository() -> None:
    tracked = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True).stdout.splitlines()
    names = {Path(t).name for t in tracked}
    assert "secrets.env" not in names and "auth.json" not in names, "a secrets file is tracked"


def test_default_secrets_file_is_git_ignored() -> None:
    ignored = subprocess.run(["git", "check-ignore", "-q", "config/secrets.env"], cwd=REPO, check=False)
    assert ignored.returncode == 0, "config/secrets.env is not git-ignored"
