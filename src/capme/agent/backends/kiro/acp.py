"""ACP JSON-RPC framing and connection (component A2; Req 3.11, 3.13, 3.15).

Newline-delimited JSON objects. Outgoing requests get integer ids from a per-connection counter.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from capme.security.redact import redact

log = logging.getLogger(__name__)

Message = dict[str, Any]

MAX_CONSECUTIVE_INVALID = 20  # Req 3.13
STREAM_LIMIT = 8 * 1024 * 1024  # bytes per stdout line


def serialize_message(message: Message) -> str:
    """One newline-free JSON value."""
    return json.dumps(message, ensure_ascii=False, separators=(",", ":"))


def parse_message(line: str | bytes) -> Message:
    """Parse one line. Raises ValueError when it is not a JSON object."""
    value = json.loads(line)
    if not isinstance(value, dict):
        raise ValueError("an ACP message must be a JSON object")
    return value


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ConnectionClosed(Exception):
    """The child's stdout ended or the child was declared crashed."""


class Writer(Protocol):
    def write(self, data: bytes) -> object: ...

    async def drain(self) -> None: ...


class Reader(Protocol):
    async def readline(self) -> bytes: ...


RequestHandler = Callable[[Message], Awaitable[None]]
NotificationHandler = Callable[[Message], None]


class AcpConnection:
    def __init__(
        self,
        reader: Reader,
        writer: Writer,
        *,
        on_request: RequestHandler | None = None,
        on_notification: NotificationHandler | None = None,
        on_activity: Callable[[], None] | None = None,
        on_closed: Callable[[bool], None] | None = None,
        on_message: NotificationHandler | None = None,
    ) -> None:
        self._reader = reader
        self._writer = writer
        self._on_request = on_request
        self._on_notification = on_notification
        self._on_activity = on_activity
        self._on_closed = on_closed
        self._on_message = on_message
        self._next_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._task: asyncio.Task[None] | None = None
        self._consecutive_invalid = 0
        self.closed = False
        self.crashed_on_garbage = False

    def start(self) -> None:
        self._task = asyncio.create_task(self._read_loop())

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        self._fail_pending()

    # ------------------------------------------------------------------ output
    async def send(self, message: Message) -> None:
        if self.closed:
            raise ConnectionClosed("the connection is closed")
        try:
            self._writer.write((serialize_message(message) + "\n").encode("utf-8"))
            await self._writer.drain()
        except (BrokenPipeError, ConnectionResetError) as exc:
            raise ConnectionClosed(str(exc)) from exc

    async def request(
        self, method: str, params: Message, timeout: float | None = None
    ) -> Any:
        """Send a request and return its ``result``. Raises RpcError, TimeoutError, ConnectionClosed."""
        if self.closed:
            raise ConnectionClosed("the connection is closed")
        self._next_id += 1
        rid = self._next_id
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[rid] = future
        try:
            await self.send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            return await asyncio.wait_for(future, timeout)
        finally:
            self._pending.pop(rid, None)

    async def notify(self, method: str, params: Message) -> None:
        await self.send({"jsonrpc": "2.0", "method": method, "params": params})

    async def respond(self, request_id: int | str, result: Any) -> None:
        await self.send({"jsonrpc": "2.0", "id": request_id, "result": result})

    async def respond_error(self, request_id: int | str, code: int, message: str) -> None:
        await self.send(
            {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}
        )

    # ------------------------------------------------------------------- input
    def _fail_pending(self) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionClosed("the child closed the connection"))
        self._pending.clear()

    def _close(self, garbage: bool) -> None:
        if self.closed:
            return
        self.closed = True
        self.crashed_on_garbage = garbage
        self._fail_pending()
        if self._on_closed is not None:
            self._on_closed(garbage)

    def _invalid(self, raw: bytes | str) -> bool:
        """Count a bad line; True when the child must be treated as crashed (Req 3.13)."""
        text = raw if isinstance(raw, str) else raw[:500].decode("utf-8", "replace")
        log.warning("non-JSON line from child: %s", redact(text.rstrip()[:500]))
        self._consecutive_invalid += 1
        return self._consecutive_invalid >= MAX_CONSECUTIVE_INVALID

    async def _read_loop(self) -> None:
        while True:
            try:
                raw = await self._reader.readline()
            except (ValueError, asyncio.LimitOverrunError):
                # A line longer than the stream limit is a framing error (Req 3.13).
                if self._invalid("<line over the size limit>"):
                    self._close(True)
                    return
                continue
            except (ConnectionError, OSError):
                self._close(False)
                return
            if not raw:
                self._close(False)
                return
            if self._on_activity is not None:
                self._on_activity()
            if not raw.strip():
                continue
            try:
                message = parse_message(raw)
            except ValueError:
                if self._invalid(raw):
                    self._close(True)
                    return
                continue
            self._consecutive_invalid = 0
            if self._on_message is not None:
                try:
                    self._on_message(message)  # raw tap: every parsed upstream message
                except Exception:
                    log.exception("ACP raw-message handler failed")
            await self._dispatch(message)

    async def _dispatch(self, message: Message) -> None:
        has_id = "id" in message
        if "method" in message:
            if has_id:
                if self._on_request is not None:
                    try:
                        await self._on_request(message)
                    except ConnectionClosed:
                        pass
                    except Exception:  # a handler bug must not kill the reader
                        log.exception("ACP request handler failed")
            elif self._on_notification is not None:
                try:
                    self._on_notification(message)
                except Exception:
                    log.exception("ACP notification handler failed")
            return
        if has_id:
            future = self._pending.get(message["id"]) if isinstance(message["id"], int) else None
            if future is None or future.done():
                return
            error = message.get("error")
            if isinstance(error, dict):
                future.set_exception(
                    RpcError(
                        int(error.get("code", -32603)),
                        str(error.get("message", "")),
                        error.get("data"),
                    )
                )
            else:
                future.set_result(message.get("result"))
