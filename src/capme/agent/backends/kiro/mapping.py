"""Pure mapping of one upstream ACP message to an Agent_Event kind and payload (A2; Req 3.9, 3.10)."""

from __future__ import annotations

from typing import Any

from pydantic import JsonValue

from capme.agent.models import AgentEventKind, SessionStatus, StopReason

Mapped = tuple[AgentEventKind, dict[str, JsonValue]]

_FOCUS_STATUS = {
    "in_progress": SessionStatus.RUNNING,
    "waiting_on_user": SessionStatus.WAITING_ON_USER,
    "idle": SessionStatus.IDLE,
}
_USAGE_KINDS = {"turn_completion", "session_usage", "context_usage"}
_STOP_REASONS = {
    "end_turn": StopReason.END_TURN,
    "cancelled": StopReason.CANCELLED,
    "max_tokens": StopReason.MAX_TOKENS,
    "refusal": StopReason.REFUSAL,
}


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def kiro_meta(update: dict[str, Any]) -> dict[str, Any]:
    return _dict(_dict(update.get("_meta")).get("kiro"))


def is_replay(update: dict[str, Any]) -> bool:
    return kiro_meta(update).get("replay") is True


def _number(value: object) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _turn_credits(kiro: dict[str, Any]) -> int | float | None:
    """Credits of one turn from ``turn_completion``: ``promptTurnSummaries: [{unit: credit, usage: n}]``.

    ``session_usage`` carries the session total, not the turn, so it is not read here.
    """
    summaries = kiro.get("promptTurnSummaries")
    if kiro.get("kind") != "turn_completion" or not isinstance(summaries, list):
        return None
    amounts = [
        n
        for item in summaries
        if isinstance(item, dict) and item.get("unit") == "credit"
        for n in [_number(item.get("usage"))]
        if n is not None
    ]
    return sum(amounts) if amounts else None


def _usage_payload(update: dict[str, Any]) -> dict[str, JsonValue]:
    kiro = kiro_meta(update)
    usage = _dict(kiro.get("usage")) or kiro
    credits = _turn_credits(kiro)
    if credits is None:
        credits = _number(usage.get("credits"))
    inp = usage.get("input_tokens", usage.get("inputTokens"))
    out = usage.get("output_tokens", usage.get("outputTokens"))
    ctx = _number(usage.get("context_percent", usage.get("contextPercent")))
    return {
        "credits": credits,
        "input_tokens": inp if isinstance(inp, int) and not isinstance(inp, bool) else None,
        "output_tokens": out if isinstance(out, int) and not isinstance(out, bool) else None,
        "context_percent": ctx,
    }


def map_update(update: dict[str, Any]) -> Mapped:
    """Map the ``update`` of a ``session/update`` notification. Unknown kinds become RAW."""
    kind = update.get("sessionUpdate")
    if kind == "agent_message_chunk":
        content = _dict(update.get("content"))
        if content.get("type") == "text" and isinstance(content.get("text"), str):
            return AgentEventKind.MESSAGE_CHUNK, {"text": content["text"]}
    elif kind == "agent_thought_chunk":
        content = _dict(update.get("content"))
        text = content.get("text")
        return AgentEventKind.THOUGHT_CHUNK, {"text": text if isinstance(text, str) else ""}
    elif kind == "plan":
        return AgentEventKind.PLAN, {"entries": update.get("entries", [])}
    elif kind == "tool_call":
        return AgentEventKind.TOOL_CALL, {k: v for k, v in update.items() if k != "sessionUpdate"}
    elif kind == "tool_call_update":
        return AgentEventKind.TOOL_CALL_UPDATE, {
            k: v for k, v in update.items() if k != "sessionUpdate"
        }
    elif kind == "session_info_update":
        meta_kind = kiro_meta(update).get("kind")
        if meta_kind == "focus_update":
            status = _FOCUS_STATUS.get(str(kiro_meta(update).get("status")))
            if status is not None:
                return AgentEventKind.STATUS, {"status": status.value}
        elif meta_kind in _USAGE_KINDS:
            return AgentEventKind.USAGE, _usage_payload(update)
    return AgentEventKind.RAW, {"message": {"method": "session/update", "params": {"update": update}}}


def map_stop_reason(stop_reason: object) -> StopReason:
    return _STOP_REASONS.get(str(stop_reason), StopReason.BACKEND_ERROR)


def permission_payload(request_id: int | str, params: dict[str, Any]) -> dict[str, JsonValue]:
    """Payload of a PERMISSION_REQUEST event; ``_meta`` is carried unchanged (Req 3.10)."""
    tool_call = _dict(params.get("toolCall"))
    options = params.get("options")
    return {
        "request_id": request_id,
        "tool_call": {
            key: tool_call.get(key)
            for key in ("toolCallId", "title", "kind", "rawInput", "locations", "content")
        },
        "options": [
            {"optionId": o.get("optionId"), "kind": o.get("kind")}
            for o in (options if isinstance(options, list) else [])
            if isinstance(o, dict)
        ],
        "_meta": params.get("_meta"),
    }
