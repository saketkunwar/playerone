"""uvicorn entry point: startup checks, bind resolution, TLS (design: ``main.py``).

The process serves HTTPS only. Every startup refusal prints a redacted message
that names the failed condition, then exits with status 1 before any listener
is created (Req 22.2, 23.7).
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping

from capme.config import ConfigError
from capme.security.logconfig import install_app_logging, uvicorn_log_config
from capme.security.redact import redact
from capme.security.startup import prepare_startup

DEFAULT_PORT = 8443
APP_FACTORY = "capme.app:create_app"


def main(environ: Mapping[str, str] | None = None) -> int:
    env: Mapping[str, str] = os.environ if environ is None else environ
    try:
        port = int(env.get("CAPME_PORT") or DEFAULT_PORT)
        if not 0 < port < 65536:
            raise ValueError
    except ValueError:
        print(redact("startup refused: CAPME_PORT is not a valid port"), file=sys.stderr)
        return 1
    try:
        plan = prepare_startup(env)
    except ConfigError as exc:
        print(redact(f"startup refused: {exc}"), file=sys.stderr)
        return 1

    import uvicorn

    install_app_logging()
    settings = plan.settings
    assert settings.tls_cert is not None and settings.tls_key is not None  # checked by prepare_startup
    uvicorn.run(
        APP_FACTORY,
        factory=True,
        host=plan.bind_host,
        port=port,
        ssl_certfile=settings.tls_cert,
        ssl_keyfile=settings.tls_key,
        log_config=uvicorn_log_config(),  # every uvicorn line passes the redactor (Req 23.9)
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
