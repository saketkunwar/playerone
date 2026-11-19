"""A read inside the project is not a decision: kiro's ``read`` and ``search`` calls (list a folder, read a file,
find text) are allowed without a prompt, in every autonomy level. Before, they were an "unclassified tool call",
so a harmless "List Directory" interrupted the person with a HIGH_CRITICAL request.

Fail-closed: a path outside the project, a Critical_Scope (``.env``, ``.git``, keys, secrets) or any other kind
still goes through the gate.
"""
from __future__ import annotations

from typing import Any

import pytest

from capme.agent.tool_table import project_read_paths
from capme.csp.models import RiskTier

from test_agent_stack_engine_unit import Env, make  # noqa: F401  (make is a fixture)


def call(kind: str, **raw: Any) -> dict[str, Any]:
    return {"tool_call": {"kind": kind, "rawInput": raw}}


def test_a_read_or_search_is_a_plain_read() -> None:
    assert project_read_paths(call("search", path="/p")) == ["/p"]
    assert project_read_paths(call("read", file_path="a.txt")) == ["a.txt"]
    assert project_read_paths(call("search", query="x")) == []  # no path: the project folder itself
    assert project_read_paths({"tool_call": {"kind": "read", "rawInput": {}, "locations": [{"path": "/p/a"}]}}) == ["/p/a"]


@pytest.mark.parametrize("kind", ["edit", "execute", "fetch", "delete", "other", ""])
def test_anything_else_is_not_a_read(kind: str) -> None:
    assert project_read_paths(call(kind, path="/p")) is None


def test_a_path_field_that_is_not_a_string_is_not_a_plain_read() -> None:
    assert project_read_paths(call("read", path=["/a", "/b"])) is None


@pytest.mark.asyncio
async def test_a_list_inside_the_project_needs_no_approval(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    root = str(env.tmp / "root")
    await env.request(1, "search", {"path": root, "explanation": None, "depth": None})
    await env.idle()
    assert env.be.kinds() == ["allow_once"]
    assert env.frames("hitl.request") == [] and env.frames("csp.ready") == []


@pytest.mark.asyncio
@pytest.mark.parametrize("name", [".env", ".git/config", "id_rsa.pem", "my_secret.txt"])
async def test_a_read_of_a_critical_scope_still_asks(make: Any, name: str) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    await env.request(1, "read", {"path": f"{env.tmp / 'root' / name}"})
    await env.until(lambda: env.frames("hitl.request"))
    assert env.be.answers == []
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.asyncio
async def test_a_read_outside_the_project_still_asks(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    await env.request(1, "search", {"path": "/etc"})
    await env.until(lambda: env.frames("hitl.request"))
    assert env.be.answers == []
    await env.stack.gateway.cancel(env.sid)
    await env.idle()


@pytest.mark.asyncio
async def test_a_read_that_still_asks_says_what_it_is_and_where(make: Any) -> None:  # noqa: F811
    env: Env = await make(RiskTier.LOW)
    await env.request(1, "read", {"path": "/etc/hostname"})
    await env.until(lambda: env.frames("hitl.request"))
    action = env.frames("hitl.request")[0]["payload"]["action"]
    assert action["target_resource"] == "read /etc/hostname" and action["target_scope"].startswith("outside:")
    assert action["view"]["lines"] == ["read /etc/hostname"]
    assert env.frames("csp.ready")[0]["payload"]["csp"]["spoken_projection"]["bluf_headline"] == (
        "The agent wants to read files outside your project folder."
    )
    await env.stack.gateway.cancel(env.sid)
    await env.idle()
