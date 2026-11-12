"""Span_Tool (capme-agent-frontend component A10; Req 13).

``capme-sources`` is a stdio MCP server that serves one Project's sources and records read-only.
``sink`` is the gateway side of the per-session Unix socket that carries returned spans back to
the Agent_Gateway.
"""

from __future__ import annotations

from capme.agent.span_tool.sink import SpanReport, SpanSink, span_tool_server_entry

__all__ = ["SpanReport", "SpanSink", "span_tool_server_entry"]
