"""``python -m capme_verification`` starts the MCP server over stdio (Req 24.1)."""
from __future__ import annotations

import sys

from capme_verification.config import SettingsError, load_settings
from capme_verification.server import build_server


def main() -> int:
    try:
        settings = load_settings()
    except SettingsError as err:
        print(str(err), file=sys.stderr)  # stdout carries the stdio protocol
        return 1
    build_server(settings).run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
