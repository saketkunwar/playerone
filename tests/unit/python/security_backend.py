"""A real CAPME backend process for the security pass (task 34.4): planted secrets, fake ACP agent, real TLS.

Run by ``test_security_pass_session.py``; not a test module. It starts the way ``capme.main`` does
(``prepare_startup`` from the environment, then ``build_app`` and uvicorn) with these differences:

* the agent is ``tests/unit/fixtures/acp/fake_agent.py`` driven by ``--scenario``, behind a wrapper that also
  writes a planted secret to its stderr;
* the Presenter LLM is the fake provider of ``phone_backend.py`` (no network) with the headline of ``--headline``;
* the risk classifier result is supplied as MEDIUM through the same interface as ``phone_backend.py``.

The logging set-up is the production one: ``prepare_startup`` and the log config of ``capme.main``
(``uvicorn_log_config``, INFO, access log on), which ``capme.main`` passes to ``uvicorn.run`` as well. With
``--verbose-logs`` the ``capme`` loggers and ``logging.lastResort`` are lowered to DEBUG so that every log call
writes a line to stderr.
Secret values come from the environment (``CAPME_BEARER_TOKEN``, ``ANTHROPIC_API_KEY``, the Muse key through
``CAPME_LLM_PROVIDER=muse`` and ``CAPME_MUSE_AUTH_FILE``); they are never printed.

Usage: python security_backend.py --workdir DIR --port N --scenario FILE --stderr-secret VALUE --headline TEXT [--verbose-logs]
"""
from __future__ import annotations

import argparse
import logging
import os
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
sys.path.insert(0, str(Path(__file__).resolve().parent))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--scenario", required=True)
    parser.add_argument("--stderr-secret", default="")
    parser.add_argument("--headline", required=True, help="the Presenter headline the fake LLM returns")
    parser.add_argument("--verbose-logs", action="store_true")
    args = parser.parse_args()
    work = Path(args.workdir).resolve()
    os.environ["HOME"] = str(work / "home")  # write_profile writes under ~/.kiro/agents
    (work / "home").mkdir(exist_ok=True)

    from capme.app import build_app
    from capme.config import AgentSection, ConfigError, FrontendConfig
    from capme.security.redact import redact
    from capme.security.startup import prepare_startup

    kiro = work / "kiro"
    kiro.write_text(
        "#!/bin/sh\n"
        f"echo 'agent stderr line {args.stderr_secret}' >&2\n"
        f"exec {sys.executable} {FAKE} {args.scenario}\n"
    )
    kiro.chmod(kiro.stat().st_mode | stat.S_IXUSR)

    try:
        plan = prepare_startup(os.environ)
    except ConfigError as exc:
        print(redact(f"startup refused: {exc}"), file=sys.stderr)
        return 1
    if args.verbose_logs:
        logging.getLogger("capme").setLevel(logging.DEBUG)
        # With no handler on the root logger, Python writes records through ``logging.lastResort``
        # (stderr, WARNING and above). Lower it so that INFO and DEBUG records are written too.
        assert logging.lastResort is not None
        logging.lastResort.setLevel(logging.DEBUG)

    import capme.agent.stack
    import capme.csp.enrich
    import phone_backend
    from phone_backend import FakeProvider, medium_risk

    phone_backend.HEADLINE = args.headline  # the desk renderer needs a longer headline than the phone one

    capme.csp.enrich.risk_answers = medium_risk  # type: ignore[assignment]
    capme.agent.stack.risk_answers = medium_risk  # type: ignore[assignment]

    settings = plan.settings
    assert settings.tls_cert is not None and settings.tls_key is not None
    parts = build_app(
        settings,
        l3_path=work / "data" / "capme_l3.db",
        tick_interval_s=None,
        provider=FakeProvider(),  # type: ignore[arg-type]
        agent_enabled=True,
        frontend=FrontendConfig(agent=AgentSection(kiro_bin=str(kiro))),
    )
    import uvicorn

    from capme.security.logconfig import uvicorn_log_config

    print(f"security backend: bind={plan.bind_host}:{args.port}", flush=True)
    uvicorn.run(
        parts.asgi, host=plan.bind_host, port=args.port,
        ssl_certfile=settings.tls_cert, ssl_keyfile=settings.tls_key,
        log_config=uvicorn_log_config(),  # as capme.main: no log_level, so INFO and the access log on
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
