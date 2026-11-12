"""Read-only tool table (capme-agent-frontend component A1; Req 3.4, design A2).

The table is fixed in code. It holds exactly the three Span_Tool tools, keyed
``@<serverName>/<toolName>``. Kiro's built-in ``read_file`` is not listed: an outside-workspace
read can reach secret files, so it always goes through the gate.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

READ_ONLY_TOOLS: frozenset[str] = frozenset(
    {
        "@capme-sources/list_sources",
        "@capme-sources/search_sources",
        "@capme-sources/read_span",
    }
)


def _dict(value: object) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def trust_key(params: Mapping[str, Any]) -> str | None:
    """Trust key of an ACP ``session/request_permission`` request, or None.

    The key is ``@{serverName}/{toolName}`` from ``_meta.kiro.mcpTool.identity``. It counts only
    when ``_meta.kiro.consent.capability == "mcp"`` and ``"@" + consent.resource`` equals it.
    """
    tool_call = _dict(params.get("toolCall"))
    kiro: dict[str, Any] = {}
    for meta in (_dict(params.get("_meta")), _dict(tool_call.get("_meta"))):
        kiro.update(_dict(meta.get("kiro")))
    identity = _dict(_dict(kiro.get("mcpTool")).get("identity"))
    server, tool = identity.get("serverName"), identity.get("toolName")
    if not isinstance(server, str) or not isinstance(tool, str) or not server or not tool:
        return None
    key = f"@{server}/{tool}"
    consent = _dict(kiro.get("consent"))
    if consent.get("capability") != "mcp":
        return None
    resource = consent.get("resource")
    if not isinstance(resource, str) or "@" + resource != key:
        return None
    return key


def is_read_only(key: str | None) -> bool:
    return key is not None and key in READ_ONLY_TOOLS


def validate_trusted_tools(tools: object) -> tuple[str, ...]:
    """Return ``tools`` as a tuple when every entry is in the read-only table (Req 3.4).

    Raises ValueError naming the first entry that is not in the table.
    """
    if isinstance(tools, str) or not isinstance(tools, (list, tuple, set, frozenset)):
        raise ValueError("trusted_tools must be a list of tool keys")
    for tool in tools:
        if not isinstance(tool, str) or tool not in READ_ONLY_TOOLS:
            raise ValueError(f"trusted tool {tool!r} is not in the read-only tool table")
    return tuple(tools)
