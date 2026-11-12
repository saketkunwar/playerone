"""Gateway side of the Span_Tool sink (Req 13.5) and the ``mcpServers`` entry (Req 13.1).

The Span_Tool process writes one JSON line per returned span to a per-session Unix socket. The
socket file has mode 0600 inside a 0700 directory. Every line is checked here, not trusted: a
malformed record, a source not in the Project, or a range over 64 KiB is dropped.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SERVER_NAME = "capme-sources"
MAX_SPAN_BYTES = 64 * 1024
MAX_LINE_BYTES = 8 * 1024
_SOURCE_ID = re.compile(r"[0-9a-f]{64}")


@dataclass(frozen=True)
class SpanReport:
    source_title: str
    source_id: str
    byte_start: int
    byte_end: int


def record_span_report(record: Any, report: SpanReport) -> None:
    """Write one accepted report into an open Turn_Record (Req 13.5). Use as the sink ``on_span``."""
    record.append_span(report.source_title, report.source_id, report.byte_start, report.byte_end)


def parse_report(line: bytes) -> SpanReport | None:
    """Return the report for one sink line, or None when any check fails."""
    try:
        raw: Any = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    if not isinstance(raw, dict) or set(raw) != {"source_title", "source_id", "byte_start", "byte_end"}:
        return None
    title, sid, start, end = raw["source_title"], raw["source_id"], raw["byte_start"], raw["byte_end"]
    if not isinstance(title, str) or not title or not isinstance(sid, str) or not _SOURCE_ID.fullmatch(sid):
        return None
    for n in (start, end):
        if isinstance(n, bool) or not isinstance(n, int) or n < 0:
            return None
    if end <= start or end - start > MAX_SPAN_BYTES:
        return None
    return SpanReport(title, sid, start, end)


class SpanSink:
    """Per-session Unix socket listener. ``on_span`` receives each accepted report.

    ``is_known`` (optional) is the Project-scope check: it gets (title, source_id) and returns
    False for anything the Project does not own.
    """

    def __init__(
        self,
        path: Path,
        on_span: Callable[[SpanReport], None],
        is_known: Callable[[str, str], bool] | None = None,
    ) -> None:
        self.path = path
        self._on_span = on_span
        self._is_known = is_known
        self._server: asyncio.AbstractServer | None = None
        self.rejected = 0

    async def start(self) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path.unlink(missing_ok=True)
        old = os.umask(0o177)
        try:
            self._server = await asyncio.start_unix_server(self._handle, path=str(self.path))
        finally:
            os.umask(old)
        os.chmod(self.path, 0o600)

    async def close(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        self.path.unlink(missing_ok=True)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                try:
                    line = await asyncio.wait_for(reader.readuntil(b"\n"), timeout=5.0)
                except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, TimeoutError):
                    break
                if len(line) > MAX_LINE_BYTES:
                    self.rejected += 1
                    continue
                report = parse_report(line)
                if report is None or (self._is_known is not None and not self._is_known(report.source_title, report.source_id)):
                    self.rejected += 1
                    continue
                self._on_span(report)
        finally:
            writer.close()


def span_tool_server_entry(project_id: str, data_dir: Path, sink_path: Path) -> dict[str, Any]:
    """ACP ``mcpServers`` stdio entry for ``session/new`` and ``session/load`` (Req 13.1)."""
    return {
        "name": SERVER_NAME,
        "command": sys.executable,
        "args": [
            "-m", "capme.agent.span_tool",
            "--project", project_id,
            "--data-dir", str(data_dir),
            "--sink", str(sink_path),
        ],
        "env": [],
    }
