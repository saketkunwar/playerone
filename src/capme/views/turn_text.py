"""Reading what was asked, said and requested out of the stored lines of a turn (design A28).

Pure functions over the canonical JSON lines of a Turn_Record. Only ``event`` and ``header``/``footer`` lines
are read; ``raw`` lines and ``agent_events`` are not (they are not the redacted record).
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["clip", "dict_of", "final_message", "parse_line", "permission_requests_of"]

TOOL_EVENTS = frozenset({"TOOL_CALL", "TOOL_CALL_UPDATE", "PERMISSION_REQUEST"})


def clip(text: Any, limit: int) -> str:
    one_line = " ".join(str(text or "").split())
    return one_line if len(one_line) <= limit else one_line[: limit - 1].rstrip() + "…"


def dict_of(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def parse_line(line: Any) -> dict[str, Any] | None:
    try:
        value = json.loads(str(line))
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def final_message(tail_newest_first: list[str]) -> str:
    """The text the agent wrote after its last tool call or permission request.

    Walks the tail from its end. Trailing tool events with no text after them are skipped; once text
    has been seen, the next tool event ends the message. ``wire._message_lines`` glues the text of the
    whole turn together, so it cannot give this.
    """
    chunks: list[str] = []
    for line in tail_newest_first:
        event = parse_line(line)
        if event is None:
            continue
        kind = event.get("kind")
        if kind == "MESSAGE_CHUNK":
            payload = event.get("payload")
            if isinstance(payload, dict):
                chunks.append(str(payload.get("text", "")))
        elif kind in TOOL_EVENTS and chunks:
            break
    return "".join(reversed(chunks))


def permission_requests_of(lines: list[str]) -> list[dict[str, str]]:
    """The permission requests of a turn: the JSON-RPC id, the title, and the consent capability and resource."""
    out: list[dict[str, str]] = []
    for line in lines:
        event = parse_line(line)
        payload = event.get("payload") if event else None
        if not isinstance(payload, dict):
            continue
        call = dict_of(payload.get("tool_call"))
        consent = dict_of(dict_of(dict_of(payload.get("_meta")).get("kiro")).get("consent"))
        out.append({
            "request_id": str(payload.get("request_id", "")),
            "title": clip(call.get("title"), 120),
            "capability": clip(consent.get("capability"), 40),
            "resource": clip(consent.get("resource"), 160),
        })
    return out
