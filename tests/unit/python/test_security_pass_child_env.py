"""Task 34.4 (3): the environment of the agent child (capme-agent-frontend Req 3.5).

Req 3.5: the Kiro_ACP_Backend starts the child with an environment holding only ``HOME``, ``PATH``, ``LANG``,
``LC_ALL``, ``TERM``, ``XDG_*`` and ``KIRO_*`` variables, and excludes every variable that holds a configured secret.

Both tests start the child through the real ``KiroAcpBackend`` with a parent environment full of planted secrets and
noise variables, then read the environment of the running child from ``/proc/<pid>/environ``:

* ``test_fake_agent_child_environment`` uses the fake ACP agent (always runs);
* ``test_live_kiro_child_environment`` (marker ``kiro``) uses a real ``kiro-cli acp --agent-engine v3`` child. The
  session is opened (``initialize`` and ``session/new``) and closed. No prompt is sent, so it costs no credits.
  Run it on its own:  pytest tests/unit/python/test_security_pass_child_env.py -m kiro

Planted values are built at run time and never printed: a failure names the variable, not the value.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from capme.agent.backends.kiro.backend import KiroAcpBackend
from capme.agent.backends.kiro.process import ProcessRow, scrubbed_env
from capme.agent.models import AgentEventKind
from capme.agent.projects import Project

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "acp"
FAKE = FIXTURES / "fake_agent.py"
ALLOWED = re.compile(r"^(?:HOME|PATH|LANG|LC_ALL|TERM|XDG_.*|KIRO_.*)$")

TOKEN = "env34-token-" + uuid4().hex + uuid4().hex
MUSE_KEY = "env34-muse-" + uuid4().hex
ANTHROPIC = "env34-anthropic-" + uuid4().hex
LANGFUSE = "env34-langfuse-" + uuid4().hex
SECRETS = {"bearer": TOKEN, "muse": MUSE_KEY, "anthropic": ANTHROPIC, "langfuse": LANGFUSE}


def _parent_env() -> dict[str, str]:
    """The parent environment: the real allowed names, planted secrets, secrets inside allowed names, noise."""
    env = {k: v for k, v in os.environ.items() if ALLOWED.fullmatch(k)}
    env.setdefault("LANG", "C.UTF-8")
    env.setdefault("TERM", "xterm")
    env["LC_ALL"] = env.get("LC_ALL", "C.UTF-8")
    env.update({
        # configured secrets under their own names
        "CAPME_BEARER_TOKEN": TOKEN,
        "MODEL_API_KEY": MUSE_KEY,
        "ANTHROPIC_API_KEY": ANTHROPIC,
        "LANGFUSE_SECRET_KEY": LANGFUSE,
        # a configured secret inside a variable whose name is allowed
        "KIRO_ENV34_COPY": MUSE_KEY,
        "KIRO_ENV34_HEADER": f"Authorization: Bearer {TOKEN}",
        "XDG_ENV34_NOTE": f"before {ANTHROPIC} after",
        # secrets nobody configured, and noise
        "AWS_SECRET_ACCESS_KEY": "env34-aws-" + uuid4().hex,
        "GITHUB_TOKEN": "env34-gh-" + uuid4().hex,
        "SSH_AUTH_SOCK": "/tmp/env34-ssh-agent",
        "EDITOR": "vi",
        "LC_CTYPE": "C.UTF-8",  # LC_ALL is allowed, other LC_* names are not
        "LANGUAGE": "en",
        "PYTHONPATH": "/env34/pythonpath",
        "LD_PRELOAD": "/env34/preload.so",
        "NODE_OPTIONS": "--env34",
        "HTTP_PROXY": "http://env34.invalid:3128",
        "XDG": "not-an-xdg-underscore-name",  # no underscore: not matched by XDG_*
        "KIRO": "no-underscore",  # no underscore: not matched by KIRO_*
    })
    return env


def _child_env(pid: int) -> dict[str, str]:
    raw = Path(f"/proc/{pid}/environ").read_bytes()
    out: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if item:
            name, _, value = item.decode("utf-8", "replace").partition("=")
            out[name] = value
    return out


def _assert_child_env(child: dict[str, str], parent: dict[str, str]) -> None:
    unexpected = sorted(n for n in child if not ALLOWED.fullmatch(n))
    assert not unexpected, f"names outside the allow-list in the child environment: {unexpected}"
    holders = sorted(n for n, v in child.items() if any(s in v for s in SECRETS.values()))
    assert not holders, f"variables holding a configured secret in the child environment: {holders}"
    for name in ("CAPME_BEARER_TOKEN", "MODEL_API_KEY", "ANTHROPIC_API_KEY", "LANGFUSE_SECRET_KEY",
                 "KIRO_ENV34_COPY", "KIRO_ENV34_HEADER", "XDG_ENV34_NOTE"):
        assert name not in child, f"{name} reached the child"
    # The allowed, secret-free variables are all passed on, unchanged (the child needs HOME and PATH to run).
    expected = {n: v for n, v in parent.items() if ALLOWED.fullmatch(n) and not any(s in v for s in SECRETS.values())}
    assert expected.keys() >= {"HOME", "PATH"}
    missing = sorted(n for n in expected if child.get(n) != expected[n])
    assert not missing, f"allowed variables missing or changed in the child environment: {missing}"


class Sink:
    async def emit(self, turn_index: int, kind: AgentEventKind, payload: dict[str, Any], received_at: int) -> Any:
        return None


class Rows:
    def __init__(self) -> None:
        self.rows: list[ProcessRow] = []

    async def __call__(self, row: ProcessRow) -> None:
        self.rows.append(row)


def _project(root: Path) -> Project:
    return Project(project_id=uuid4(), name="env34", root=str(root), created_at=1, updated_at=1)


def test_scrubbed_env_drops_variables_that_contain_a_secret() -> None:
    env = {"HOME": "/h", "KIRO_A": f"x{TOKEN}y", "XDG_B": TOKEN, "KIRO_C": "fine", "OTHER": "1"}
    assert scrubbed_env(env, SECRETS.values()) == {"HOME": "/h", "KIRO_C": "fine"}
    assert scrubbed_env(env, ()) == {"HOME": "/h", "KIRO_A": f"x{TOKEN}y", "XDG_B": TOKEN, "KIRO_C": "fine"}


@pytest.mark.asyncio
async def test_fake_agent_child_environment(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    scenario = tmp_path / "sc.json"
    scenario.write_text(json.dumps({}))
    launcher = tmp_path / "kiro"
    # A Python launcher, not sh: a shell adds PWD to its environment, which would hide the backend's own choice.
    launcher.write_text(
        f"#!{sys.executable}\nimport os\nos.execv({sys.executable!r}, [{sys.executable!r}, {str(FAKE)!r}, {str(scenario)!r}])\n"
    )
    launcher.chmod(0o755)
    rows = Rows()
    parent = _parent_env()
    backend = KiroAcpBackend(
        kiro_bin=str(launcher), scope_available=False, secrets=lambda: tuple(SECRETS.values()),
        recorder=rows, env=parent,
    )
    session = await backend.start_session(_project(root), Sink())
    try:
        assert len(rows.rows) == 1
        _assert_child_env(_child_env(rows.rows[0].pid), parent)
    finally:
        await backend.close_session(session)


@pytest.mark.asyncio
@pytest.mark.kiro
@pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed")
async def test_live_kiro_child_environment(tmp_path: Path) -> None:
    import kiro_acp_probe as probe

    root = probe.make_repo(tmp_path / "repo")
    rows = Rows()
    parent = _parent_env()
    backend = KiroAcpBackend(
        kiro_bin="kiro-cli", secrets=lambda: tuple(SECRETS.values()), recorder=rows, env=parent,
    )
    session = await backend.start_session(_project(root), Sink())
    try:
        assert session.backend_session_id, "the live session did not open"
        assert len(rows.rows) == 1
        pid = rows.rows[0].pid
        assert "kiro-cli" in Path(f"/proc/{pid}/cmdline").read_bytes().decode()
        _assert_child_env(_child_env(pid), parent)
    finally:
        await backend.close_session(session)
