"""Locked properties for task 11.2, Kiro_ACP_Backend (A2).

# Feature: capme-agent-frontend

The tests in this file exercise only the three properties assigned to the
locked-tests task for the backend: ACP framing, child-environment scrubbing,
and the non-privileged argv/tool table contract.
"""

from __future__ import annotations

import inspect
import os
import re
from types import SimpleNamespace
from typing import Any, Callable, Mapping

import pytest
from hypothesis import given, settings, strategies as st

from capme.agent.backends.kiro import acp, process
from capme.agent import tool_table


# ---------------------------------------------------------------------------
# Small generated JSON-RPC message model used by Property A1.

_json_scalar = st.one_of(
    st.none(),
    st.booleans(),
    st.integers(min_value=-10**9, max_value=10**9),
    st.text(max_size=80),
)
_json_value = st.recursive(
    _json_scalar,
    lambda children: st.one_of(
        st.lists(children, max_size=5),
        st.dictionaries(st.text(max_size=30), children, max_size=5),
    ),
    max_leaves=20,
)
_rpc_id = st.one_of(
    st.integers(min_value=-10**6, max_value=10**6),
    st.text(max_size=40),
)
_rpc_method = st.text(min_size=1, max_size=60)


@st.composite
def _rpc_messages(draw: st.DrawFn) -> dict[str, Any]:
    """Generate requests, success responses, and error responses."""

    message_kind = draw(st.sampled_from(("request", "result", "error")))
    common: dict[str, Any] = {"jsonrpc": "2.0", "id": draw(_rpc_id)}
    if message_kind == "request":
        common.update(
            method=draw(_rpc_method),
            params=draw(_json_value),
        )
    elif message_kind == "result":
        common["result"] = draw(_json_value)
    else:
        common["error"] = {
            "code": draw(st.integers(min_value=-32768, max_value=32767)),
            "message": draw(st.text(max_size=80)),
            "data": draw(_json_value),
        }
    return common


def _framing_function(names: tuple[str, ...]) -> Callable[[Any], Any]:
    """Return the named public framing function, failing closed if absent."""

    for name in names:
        candidate = getattr(acp, name, None)
        if callable(candidate):
            return candidate
    pytest.fail(
        "acp.py must expose one of " + ", ".join(names),
    )


# Feature: capme-agent-frontend, Property A1: ACP message round-trip
@given(_rpc_messages())
@settings(max_examples=200, deadline=None)
def test_acp_message_round_trip(message: dict[str, Any]) -> None:
    """Every emitted JSON-RPC message is one newline-free JSON value."""

    serialize = _framing_function(("serialize_message", "serialize", "dumps"))
    parse = _framing_function(("parse_message", "parse", "loads"))

    wire = serialize(message)
    assert isinstance(wire, str)
    assert "\n" not in wire
    assert parse(wire) == message


# ---------------------------------------------------------------------------
# Property A28.  The helper supports both the explicit pure-function form
# (scrubbed_env(parent_env, secrets)) and the equivalent form that obtains the
# parent environment from os.environ.  The contract being checked is the same.

_allowed_fixed_names = ("HOME", "PATH", "LANG", "LC_ALL", "TERM")
_allowed_key = st.one_of(
    st.sampled_from(_allowed_fixed_names),
    st.from_regex(r"XDG_[A-Z0-9_]{0,12}", fullmatch=True),
    st.from_regex(r"KIRO_[A-Z0-9_]{0,12}", fullmatch=True),
)
_disallowed_key = st.from_regex(
    r"(?:CAPME|AWS|SECRET|PYTHON|LD|BAD)_[A-Z0-9_]{0,12}",
    fullmatch=True,
)
_env_key = st.one_of(_allowed_key, _disallowed_key)
_env_value = st.text(alphabet=st.characters(blacklist_characters="\x00\n"), max_size=80)


@st.composite
def _parent_environment(draw: st.DrawFn) -> tuple[dict[str, str], set[str]]:
    env = draw(st.dictionaries(_env_key, _env_value, max_size=25))
    candidates = list(env.values())
    extra_secrets = draw(
        st.sets(
            st.text(
                alphabet=st.characters(blacklist_characters="\x00\n"),
                min_size=1,
                max_size=50,
            ),
            max_size=8,
        )
    )
    # Include some values from the environment so the property exercises the
    # value-based secret removal rule, not only the key allow-list.  An empty
    # string is never a configured secret (an empty secret is an unset one).
    secrets = set(extra_secrets)
    non_empty = [value for value in candidates if value]
    if non_empty:
        secrets.add(non_empty[0])
    return env, secrets


def _scrub_environment(
    parent: Mapping[str, str], secrets: set[str]
) -> Mapping[str, str]:
    """Call the process helper while keeping the property input explicit.

    The design specifies the operation as ``scrubbed_env`` but leaves the
    source of the parent environment to the process wrapper.  Accepting either
    public signature here keeps the locked property about the contract rather
    than a parameter spelling.
    """

    scrub = getattr(process, "scrubbed_env", None)
    if not callable(scrub):
        pytest.fail("process.py must expose scrubbed_env")

    parameters = list(inspect.signature(scrub).parameters.values())
    names = {parameter.name for parameter in parameters}
    environment_name = next(
        (name for name in ("parent_env", "env", "environ", "environment") if name in names),
        None,
    )
    secrets_name = next(
        (
            name
            for name in ("configured_secrets", "secrets", "secret_values")
            if name in names
        ),
        None,
    )

    if environment_name is not None and secrets_name is not None:
        return scrub(**{environment_name: dict(parent), secrets_name: secrets})

    # For a one-argument helper, the argument must be the configured secret
    # collection and the function reads os.environ.  Do not silently accept a
    # zero-argument helper because it would make the generated input inert.
    # A per-example MonkeyPatch context is used instead of the function-scoped
    # pytest fixture, which Hypothesis does not reset between examples.
    if len(parameters) == 1 and secrets_name is not None:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(os, "environ", dict(parent))
            return scrub(secrets)

    pytest.fail(
        "scrubbed_env must accept a parent environment and configured secrets "
        "or accept configured secrets while reading os.environ"
    )


@given(environment_and_secrets=_parent_environment())
@settings(max_examples=200, deadline=None)
def test_child_environment_is_scrubbed(
    environment_and_secrets: tuple[dict[str, str], set[str]],
) -> None:
    """Property A28: only approved names and non-secret values reach the child."""

    parent, secrets = environment_and_secrets
    child = _scrub_environment(parent, secrets)
    allowed_pattern = re.compile(r"^(?:HOME|PATH|LANG|LC_ALL|TERM|XDG_.*|KIRO_.*)$")

    assert set(child).issubset(
        name for name in parent if allowed_pattern.fullmatch(name) is not None
    )
    assert all(value not in secrets for value in child.values())


# ---------------------------------------------------------------------------
# Property A29.

_kiro_bin = st.one_of(
    st.sampled_from(("kiro-cli", "/usr/bin/kiro-cli", "custom-kiro")),
    st.from_regex(r"/opt/[a-z0-9._/-]{1,30}", fullmatch=True),
)
_project_configuration = st.builds(
    SimpleNamespace,
    kiro_mode=st.text(min_size=1, max_size=20),
    kiro_agent=st.one_of(st.none(), st.text(min_size=1, max_size=20)),
    kiro_model=st.one_of(st.none(), st.text(min_size=1, max_size=30)),
    trusted_tools=st.lists(st.text(max_size=40), max_size=5),
)


@given(_project_configuration, _kiro_bin)
@settings(max_examples=200, deadline=None)
def test_argv_never_grants_blanket_trust(
    project: SimpleNamespace, kiro_bin: str
) -> None:
    """Property A29: engine-v3 argv is constant and has no privilege flags."""

    argv_builder = getattr(process, "kiro_argv", None)
    if not callable(argv_builder):
        pytest.fail("process.py must expose kiro_argv")

    argv = argv_builder(project, kiro_bin)
    assert argv == [kiro_bin, "acp", "--agent-engine", "v3"]
    assert not {
        "--model",
        "--agent",
        "--effort",
        "--trust-tools",
        "--trust-all-tools",
        "-a",
    }.intersection(argv)


def test_read_only_tool_table_is_fixed_to_span_tools() -> None:
    """The trusted-tool allow-list contains only CAPME Span_Tool tools."""

    read_only = getattr(tool_table, "READ_ONLY_TOOLS", None)
    assert isinstance(read_only, (frozenset, set, tuple))
    assert set(read_only) == {
        "@capme-sources/list_sources",
        "@capme-sources/search_sources",
        "@capme-sources/read_span",
    }
    assert all(
        isinstance(tool, str) and tool.startswith("@capme-sources/")
        for tool in read_only
    )


def _trusted_tools_validator() -> Callable[[Any], Any]:
    """Find the validator exposed by the project/tool-table boundary."""

    for name in ("validate_trusted_tools", "validate_tools"):
        candidate = getattr(tool_table, name, None)
        if callable(candidate):
            return candidate
    try:
        from capme.agent import projects
    except ImportError:
        projects = None
    if projects is not None:
        for name in ("validate_trusted_tools", "validate_project"):
            candidate = getattr(projects, name, None)
            if callable(candidate):
                return candidate
    pytest.fail("the project/tool-table boundary must validate trusted_tools")


def _validator_accepts(validator: Callable[[Any], Any], tools: list[str]) -> bool:
    try:
        result = validator(tools)
    except (TypeError, ValueError):
        return False
    return result is not False


@given(
    st.text(min_size=1, max_size=40).filter(
        lambda value: not value.startswith("@capme-sources/")
    )
)
@settings(max_examples=200, deadline=None)
def test_project_validation_rejects_non_read_only_tools(invalid_tool: str) -> None:
    """Property A29: every trusted tool outside the fixed table is rejected."""

    validator = _trusted_tools_validator()
    try:
        result = validator([invalid_tool])
    except (TypeError, ValueError):
        return
    assert result is False, "invalid trusted_tools entry was accepted"


def test_project_validation_accepts_span_tools() -> None:
    """The three fixed Span_Tool entries remain valid trusted tools."""

    validator = _trusted_tools_validator()
    result = validator(
        [
            "@capme-sources/list_sources",
            "@capme-sources/search_sources",
            "@capme-sources/read_span",
        ]
    )
    assert result is not False
