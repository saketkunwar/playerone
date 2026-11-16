"""``python -m capme.agent.span_tool``: the ``capme-sources`` stdio MCP server (Req 13).

Read-only: the L4 database is opened with ``mode=ro`` and snapshots are opened for reading. It
makes no network request and no model call. It serves only the bound Project's titles.
"""

from __future__ import annotations

import argparse
import json
import re
import socket
import sqlite3
from pathlib import Path
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent

from capme.agent.span_tool.sink import MAX_SPAN_BYTES, SERVER_NAME

MAX_SEARCH_LIMIT = 20


def _result(payload: Any) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))])


class SpanStore:
    def __init__(self, project_id: str, data_dir: Path, sink: Path | None) -> None:
        self.project_id = project_id
        self.sources = data_dir / "sources"
        self.sink = sink
        self.db = sqlite3.connect(f"file:{data_dir / 'capme_l4.db'}?mode=ro", uri=True)
        self.db.execute("PRAGMA query_only = ON")

    def list_sources(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT t.title, t.source_id, s.byte_length FROM source_titles t"
            " JOIN source_snapshots s ON s.source_id = t.source_id"
            " WHERE t.project_id = ? AND t.to_ms IS NULL ORDER BY t.title",
            (self.project_id,),
        ).fetchall()
        return [{"source_title": t, "source_id": i, "bytes": n} for t, i, n in rows]

    def _resolve(self, title: str) -> tuple[str, int]:
        row = self.db.execute(
            "SELECT t.source_id, s.byte_length FROM source_titles t"
            " JOIN source_snapshots s ON s.source_id = t.source_id"
            " WHERE t.project_id = ? AND t.title = ? AND t.to_ms IS NULL",
            (self.project_id, title),
        ).fetchone()
        if row is None:
            raise ToolError(f"unknown source title: {title}")
        return str(row[0]), int(row[1])

    def _slice(self, source_id: str, start: int, end: int) -> str:
        # The stack keeps a Project's snapshots in ``sources/<project_id>/<source_id>`` (stack.sources_for);
        # ``sources/<source_id>`` is the flat layout of the design. Look in the Project directory first.
        path = self.sources / self.project_id / source_id
        if not path.is_file():
            path = self.sources / source_id
        with open(path, "rb") as fh:
            fh.seek(start)
            data = fh.read(end - start)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise ToolError("range does not fall on UTF-8 character boundaries") from None

    def read_span(self, title: str, start: int, end: int) -> dict[str, Any]:
        if start < 0 or end <= start:
            raise ToolError("byte range must satisfy 0 <= byte_start < byte_end")
        if end - start > MAX_SPAN_BYTES:
            raise ToolError(f"range longer than {MAX_SPAN_BYTES} bytes")
        source_id, length = self._resolve(title)
        if end > length:
            raise ToolError("byte_end is past the end of the source")
        text = self._slice(source_id, start, end)
        self.report(title, source_id, start, end)
        return {"text": text}

    def search(self, query: str, limit: int) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or limit < 1 or limit > MAX_SEARCH_LIMIT:
            raise ToolError(f"limit must be between 1 and {MAX_SEARCH_LIMIT}")
        tokens = re.findall(r"\w+", query)
        if not tokens:
            return []
        match = " ".join('"' + t + '"' for t in tokens)
        rows = self.db.execute(
            "SELECT t.title, g.source_id, g.byte_start, g.byte_end FROM source_segments g"
            " JOIN source_titles t ON t.source_id = g.source_id"
            " WHERE source_segments MATCH ? AND t.project_id = ? AND t.to_ms IS NULL"
            " ORDER BY bm25(source_segments) LIMIT ?",
            (match, self.project_id, limit),
        ).fetchall()
        out: list[dict[str, Any]] = []
        for title, sid, start, end in rows:
            start, end = int(start), int(end)
            if end - start > MAX_SPAN_BYTES:
                end = start + MAX_SPAN_BYTES
                while end > start:
                    try:
                        text = self._slice(sid, start, end)
                        break
                    except ToolError:
                        end -= 1
                else:
                    continue
            else:
                text = self._slice(sid, start, end)
            out.append({"source_title": title, "source_id": sid, "byte_start": start, "byte_end": end, "text": text})
            self.report(title, sid, start, end)
        return out

    def report(self, title: str, source_id: str, start: int, end: int) -> None:
        """Best-effort one-line report to the gateway sink (Req 13.5)."""
        if self.sink is None:
            return
        line = json.dumps(
            {"source_title": title, "source_id": source_id, "byte_start": start, "byte_end": end},
            ensure_ascii=False,
        ).encode("utf-8") + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(1.0)
                s.connect(str(self.sink))
                s.sendall(line)
        except OSError:
            pass


def build_server(store: SpanStore) -> FastMCP:
    mcp = FastMCP(SERVER_NAME)

    @mcp.tool()
    def list_sources() -> CallToolResult:
        """List the Project's source titles with source_id and size in bytes."""
        return _result(store.list_sources())

    @mcp.tool()
    def search_sources(query: str, limit: int = 10) -> CallToolResult:
        """Search the Project's sources; returns spans with exact byte coordinates (limit <= 20)."""
        return _result(store.search(query, limit))

    @mcp.tool()
    def read_span(source_title: str, byte_start: int, byte_end: int) -> CallToolResult:
        """Read bytes [byte_start, byte_end) of a source (at most 64 KiB, UTF-8 boundaries)."""
        return _result(store.read_span(source_title, byte_start, byte_end))

    return mcp


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="capme.agent.span_tool")
    parser.add_argument("--project", required=True)
    parser.add_argument("--data-dir", required=True, type=Path)
    parser.add_argument("--sink", type=Path, default=None)
    args = parser.parse_args(argv)
    build_server(SpanStore(args.project, args.data_dir, args.sink)).run("stdio")


if __name__ == "__main__":
    main()
