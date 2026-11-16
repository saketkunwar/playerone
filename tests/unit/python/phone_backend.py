"""A real CAPME backend for the phone test (task 34.2): fake ACP agent, MEDIUM-risk approvals, real TLS.

Run by ``test_phone_agent_session.py``; not a test module. It starts the backend the way ``capme.main`` does
(``prepare_startup``: secrets file, TLS certificate and key, bind address) with three differences:

* the agent is ``tests/unit/fixtures/acp/fake_agent.py``, driven by a scenario that asks one file-write
  permission and then ends the turn with ``end_turn``;
* the LLM is a fake provider (no network, no key);
* the risk classifier result is supplied as MEDIUM, as a generated Jev_Classifier result through the same
  interface (testing conventions, Req 24.43). Nothing else of the approval path is replaced. The tev1 model is
  not called. MEDIUM allows VOICE, TAP and DESKTOP_DIFF, which is what puts Approve on the phone.

Settings come from ``CAPME_SECRETS_FILE`` (``CAPME_BEARER_TOKEN``, ``CAPME_BIND_ADDRESS``, ``CAPME_TLS_CERT``,
``CAPME_TLS_KEY``). The token value is never printed. ``HOME`` and all data go under ``--workdir``.

Usage: python phone_backend.py --workdir DIR [--port 8443]
"""
from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
FAKE = REPO / "tests" / "unit" / "fixtures" / "acp" / "fake_agent.py"
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
HEADLINE = "The agent wrote a.txt after you approved it on the phone"
OLD_TEXT = "old line\n"
NEW_TEXT = "new line\n"


def scenario(target: Path) -> dict[str, Any]:
    raw_input = {"path": str(target), "text": NEW_TEXT}
    return {"prompts": [{"steps": [
        {"update": {"sessionUpdate": "agent_message_chunk",
                    "content": {"type": "text", "text": "I will update a.txt."}}},
        {"update": {"sessionUpdate": "tool_call", "toolCallId": "tc-1", "title": "Write a.txt", "kind": "edit",
                    "status": "pending", "rawInput": raw_input, "locations": [{"path": str(target)}]}},
        {"permission": {
            "sessionId": "fake-session-1",
            "toolCall": {"toolCallId": "tc-1", "kind": "edit", "status": "pending",
                         "rawInput": raw_input, "locations": [{"path": str(target)}]},
            "options": [
                {"optionId": "accept", "name": "Yes", "kind": "allow_once"},
                {"optionId": "reject", "name": "No", "kind": "reject_once"},
            ],
            "_meta": {"kiro": {"consent": {"capability": "fs_write", "resource": str(target)}}},
        }, "expect": {"outcome": "selected", "optionId": "accept"}},
        {"write_file": {"path": str(target), "text": NEW_TEXT, "if_selected": "accept"}},
        {"update": {"sessionUpdate": "tool_call_update", "toolCallId": "tc-1", "status": "completed"}},
        {"update": {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": " The file is written."}}},
    ], "stop_reason": "end_turn"}]}


class _Choice:
    top_choice = "MEDIUM"


class _Reversible:
    probability_true = 0.9


class _Answers:
    risk_tier = _Choice()
    reversible = _Reversible()


async def medium_risk(_proposal: Any) -> _Answers:
    return _Answers()


class FakeProvider:
    """A Presenter CSP with a headline and no claims, as in the wave 4 wiring test."""

    async def stream(self, req: Any) -> AsyncIterator[str]:
        match = UUID_RE.search(req.system)
        assert match is not None
        doc: dict[str, Any] = {
            "epistemic_summary": {
                "earcon_cue": "CHIME_VERIFIED",
                "dominant_derivation": "DIRECT_EXTRACTION",
                "has_unresolved_conflict": False,
            },
            "spoken_projection": {"bluf_headline": HEADLINE, "voice_options_prompt": "", "grammar_triggers": []},
            "csp_version": "1.0.0",
            "message_id": match.group(0),
            "provenance_ledger": [],
            "audit_claims": [],
        }
        text = json.dumps(doc)
        yield text[:40]
        yield text[40:]

    async def complete_text(self, req: Any) -> str:
        return "plain"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--port", type=int, default=8443)
    args = parser.parse_args()
    work = Path(args.workdir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(work / "home")  # write_profile writes under ~/.kiro/agents
    (work / "home").mkdir(exist_ok=True)

    from capme.app import build_app
    from capme.config import AgentSection, ConfigError, FrontendConfig
    from capme.security.redact import redact
    from capme.security.startup import prepare_startup

    root = work / "root"
    root.mkdir(exist_ok=True)
    target = root / "a.txt"
    target.write_text(OLD_TEXT)
    scenario_path = work / "scenario.json"
    scenario_path.write_text(json.dumps(scenario(target)))
    kiro = work / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario_path}\n")
    kiro.chmod(kiro.stat().st_mode | stat.S_IXUSR)

    try:
        plan = prepare_startup(os.environ)
    except ConfigError as exc:
        print(redact(f"startup refused: {exc}"), file=sys.stderr)
        return 1

    import capme.agent.stack
    import capme.csp.enrich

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

    print(f"phone backend: root={root} bind={plan.bind_host}:{args.port}", flush=True)
    uvicorn.run(
        parts.asgi, host=plan.bind_host, port=args.port,
        ssl_certfile=settings.tls_cert, ssl_keyfile=settings.tls_key, log_level="warning",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
