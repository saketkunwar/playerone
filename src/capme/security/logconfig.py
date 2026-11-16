"""uvicorn log configuration that redacts every line it writes (engine Req 23.9).

uvicorn's default log config gives ``uvicorn``, ``uvicorn.error`` and ``uvicorn.access`` their own handlers
and sets ``propagate=False``, so the handlers that ``install_log_filter`` guards on the root logger never see
those records. The access line carries the request target (``GET /api/status?token=...``), and
``uvicorn.error`` carries the traceback of an unhandled application error.

The formatters below redact the final text of the line, after the request line and any traceback have been
added. That does not depend on the shape of the record or its arguments, so it holds for every record the
two handlers emit. ``uvicorn_log_config`` is the config ``capme.main`` hands to ``uvicorn.run``.
"""

from __future__ import annotations

import copy
import logging
from typing import Any

from uvicorn.config import LOGGING_CONFIG
from uvicorn.logging import AccessFormatter, DefaultFormatter

from capme.security.redact import redact


class RedactingDefaultFormatter(DefaultFormatter):
    """``uvicorn.logging.DefaultFormatter`` whose output passes through ``redact``."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


class RedactingAccessFormatter(AccessFormatter):
    """``uvicorn.logging.AccessFormatter`` whose output passes through ``redact``."""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def uvicorn_log_config() -> dict[str, Any]:
    """uvicorn's default log config (INFO, access log on) with redacting formatters on both handlers."""
    config: dict[str, Any] = copy.deepcopy(LOGGING_CONFIG)
    config["formatters"]["default"]["()"] = f"{__name__}.RedactingDefaultFormatter"
    config["formatters"]["access"]["()"] = f"{__name__}.RedactingAccessFormatter"
    return config
