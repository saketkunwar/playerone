"""Task 34.3: a live session on a real ``kiro-cli`` and the real Muse Model API (markers ``kiro`` and ``muse``).

Uses credits and tokens. Run it on its own, never in parallel with other heavy jobs, and not in a loop:

    systemd-run --user --scope -q -p MemoryMax=3G -p MemorySwapMax=0 \
        .venv/bin/pytest tests/unit/python/test_live_kiro_muse_session.py -m "kiro and muse" -s

The real backend (``build_app``: bridge, Agent_Gateway, Permission_Bridge, engine gate, ledger, Presenter,
Budget_Guard) runs in a thread over TLS with a self-signed certificate, with a real ``kiro-cli acp --agent-engine v3``
child (the Project uses ASK autonomy) in a temporary git repository. Two wire clients replay the real frames: a
desk (``desktop``, DEEP_AUDIT) and a phone (``android``, set to MODE_1_KINETIC for one step). The tests below share
that one session, in file order:

1. approved write: the desk sees a FILE_WRITE request with the diff, approves it with TAP step 1, the file appears;
2. Presenter on Muse: the Presenter turns that turn into a CSP with the real Meta Model API, which the desk receives
   as ``csp.ready`` (Req 8.3); the Muse tokens are counted by a wrapper around ``MuseProvider``;
3. declined write: the file does not exist;
4. approved command;
5. HIGH_CRITICAL write prompted from the KINETIC phone: deferred to the Continuity_Ledger (nothing is put to the
   phone); a phone TAP approval does not execute it; the desk approves with DESKTOP_DIFF step 2 and the file appears
   (Req 9.8, 9.13);
6. ungated check: a file changes in the repository while a request waits, with no approved action behind it
   (Req 10.1): an UNGATED_ACTION entry and notice;
7. budget warning on a second Project with a low ``kiro_credits_per_day`` (Req 18.2).

Classifier: the risk classifier result is supplied through the Jev_Classifier interface (engine Req 24.43), as in
``phone_backend.py``: MEDIUM, and HIGH_CRITICAL for a target whose name contains "critical". ``tev1`` is not called.
The Presenter is only allowed to call Muse during steps 1 and 2 (a switch in the wrapper), so the other turns do not
spend tokens. The kiro model comes from CAPME_KIRO_TEST_MODEL, the Muse model from CAPME_MUSE_TEST_MODEL.
"""
from __future__ import annotations

import functools
import json
import os
import secrets
import shutil
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr
from websockets.sync.client import ClientConnection, connect

import kiro_acp_probe as probe
import muse_probe
from capme.app import AppParts, build_app
from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.csp.pipeline import CspPipeline
from capme.config import AgentSection, FrontendConfig, Settings
from capme.llm.muse_provider import MuseProvider, load_muse_key
from capme.llm.provider import LLMProviderError, LLMRequest

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.muse,
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
    pytest.mark.skipif(muse_probe.load_key() is None, reason="no Muse key (MODEL_API_KEY or auth file)"),
]

KIRO_MODEL = os.environ.get("CAPME_KIRO_TEST_MODEL", "claude-haiku-5.5")
MUSE_MODEL = os.environ.get("CAPME_MUSE_TEST_MODEL", "muse-spark-1.3-contributor")
AGENTS_DIR = Path.home() / ".kiro" / "agents"
TURN_TIMEOUT_S = 150.0
LOW_CREDIT_LIMIT = 0.001  # any Kiro turn crosses 80% of this


# --- the Muse provider, metered and switchable ---------------------------------------------------------


class MeteredMuse:
    """``MuseProvider`` with a switch and token counts. Only the Presenter uses it in this test."""

    def __init__(self, inner: MuseProvider) -> None:
        self.inner = inner
        self.enabled = False
        self.calls = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.errors: list[str] = []

    async def stream(self, req: LLMRequest) -> AsyncIterator[str]:
        if not self.enabled:
            raise LLMProviderError("Muse is switched off outside the Presenter step of the live test", retryable=False)
        self.calls += 1
        try:
            async for text in self.inner.stream(req):
                yield text
        except LLMProviderError as exc:
            self.errors.append(str(exc)[:300])
            raise
        finally:
            if self.inner.last_usage is not None:
                self.input_tokens += self.inner.last_usage[0]
                self.output_tokens += self.inner.last_usage[1]
                self.inner.last_usage = None

    async def complete_text(self, req: LLMRequest) -> str:
        raise LLMProviderError("not used by the Presenter", retryable=False)


# --- the wire client ----------------------------------------------------------------------------------


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=int(time.time() * 1000), payload=payload))


class WireClient:
    """Does what the desk or the phone does on the wire: acks every message, subscribes to every session."""

    def __init__(self, port: int, token: str, client_type: str) -> None:
        self.port, self.token, self.client_type = port, token, client_type
        self.client_id = str(uuid4())
        self.messages: list[dict[str, Any]] = []
        self.error: BaseException | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._ws: ClientConnection | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        assert self._ready.wait(30) and self.error is None, f"{self.client_type} probe did not connect: {self.error!r}"

    def _run(self) -> None:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        url = f"wss://127.0.0.1:{self.port}/ws?client_id={self.client_id}&client_type={self.client_type}"
        try:
            ws = connect(url, subprotocols=[f"capme.bearer.{self.token}"], ssl=ctx)  # type: ignore[list-item]
        except BaseException as exc:  # handed to the test thread
            self.error = exc
            self._ready.set()
            return
        self._ws = ws
        self._ready.set()
        subscribed: set[str] = set()
        try:
            while not self._stop.is_set():
                try:
                    msg = json.loads(ws.recv(timeout=0.5))
                except TimeoutError:
                    continue
                with self._lock:
                    self.messages.append(msg)
                if msg["type"] != "ack":
                    ws.send(_frame("ack", {"id": msg["id"]}))
                if msg["type"] == "agent.session":
                    sid = msg["payload"]["session"]["agent_session_id"]
                    if sid not in subscribed:
                        subscribed.add(sid)
                        ws.send(_frame("agent.subscribe", {"agent_session_id": sid, "from_seq": 1}))
        except Exception as exc:  # noqa: BLE001 - the connection ended; the test reads what was recorded
            if not self._stop.is_set():
                self.error = exc
        finally:
            ws.close()

    def send(self, type_: str, payload: dict[str, Any]) -> None:
        assert self._ws is not None
        self._ws.send(_frame(type_, payload))

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=10)

    def mark(self) -> int:
        with self._lock:
            return len(self.messages)

    def after(self, mark: int, type_: str) -> list[dict[str, Any]]:
        with self._lock:
            return [m for m in self.messages[mark:] if m["type"] == type_]

    def events(self, mark: int, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.after(mark, "agent.event") if m["payload"]["event"]["kind"] == kind]

    def notices(self, mark: int) -> list[str]:
        return [m["payload"]["code"] for m in self.after(mark, "notice")]

    def wait(self, what: str, found: Any, timeout: float = 30) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = found()
            if result:
                return result
            if self.error is not None:
                raise AssertionError(f"{self.client_type} probe lost its connection while waiting for {what}: {self.error!r}")
            time.sleep(0.1)
        raise AssertionError(f"{self.client_type} probe never saw {what} within {timeout:.0f} s")


# --- the live backend ---------------------------------------------------------------------------------


class Live:
    def __init__(self, parts: AppParts, port: int, token: str, root: Path, muse: MeteredMuse) -> None:
        self.parts, self.port, self.token, self.root, self.muse = parts, port, token, root, muse
        self.desk = WireClient(port, token, "desktop")
        self.phone = WireClient(port, token, "android")
        self.session_id = ""
        self.project_id = ""
        self.tier_of: dict[str, str] = {}
        self.credits: dict[str, float] = {}
        self.spent = 0.0
        self.csp_mark = 0

    @property
    def base(self) -> str:
        return f"https://127.0.0.1:{self.port}"

    def rest(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        headers = {"X-Capme-Client-Id": self.desk.client_id, "Authorization": f"Bearer {self.token}"}
        return httpx.request(method, self.base + path, headers=headers, verify=False, timeout=30, **kwargs)

    def create_project(self, name: str, root: Path, **fields: Any) -> str:
        res = self.rest("POST", "/api/projects", json={"name": name, "root": str(root), "kiro_model": KIRO_MODEL, **fields})
        assert res.status_code == 201, res.text
        project_id = str(res.json()["project_id"])
        self.desk.wait("the Project list", lambda: any(
            p["project_id"] == project_id for m in self.desk.after(0, "project.list") for p in m["payload"]["projects"]))
        return project_id

    def start_session(self, project_id: str) -> str:
        mark = self.desk.mark()
        self.desk.send("agent.control", {"action": "start", "agent_session_id": None, "project_id": project_id,
                                         "backend": "KIRO_ACP", "mode": None})
        session = self.desk.wait("agent.session", lambda: self.desk.after(mark, "agent.session"), 60)[0]
        return str(session["payload"]["session"]["agent_session_id"])

    def turn_ends(self, client: WireClient, mark: int) -> list[dict[str, Any]]:
        return client.events(mark, "TURN_END")

    def drive(self, sid: str, prompt: str, decide: Any, *, sender: WireClient | None = None, answerer: Any = None) -> list[dict[str, Any]]:
        """Send ``prompt`` and run the turn to its end. Each new ``hitl.request`` goes to ``decide(payload)``, which
        returns APPROVE, DECLINE or None (leave open); the answer is sent by ``answerer(payload, decision)``
        (default: the desk, TAP step 1). Returns the requests seen."""
        sender = sender or self.desk
        mark = self.desk.mark()
        sender.send("agent.prompt", {"agent_session_id": sid, "text": prompt, "input": "TEXT"})
        seen: list[dict[str, Any]] = []
        answered: set[str] = set()
        deadline = time.monotonic() + TURN_TIMEOUT_S
        while time.monotonic() < deadline:
            for frame in self.desk.after(mark, "hitl.request"):
                payload = frame["payload"]
                if payload["proposal_id"] in answered:
                    continue
                answered.add(payload["proposal_id"])
                seen.append(payload)
                self.tier_of[payload["proposal_id"]] = payload["risk_tier"]
                decision = decide(payload)
                if decision is not None:
                    (answerer or self.desk_tap)(payload, decision)
            if self.turn_ends(self.desk, mark):
                self.last_mark = mark
                return seen
            if self.desk.error is not None:
                raise AssertionError(f"desk probe lost its connection: {self.desk.error!r}")
            time.sleep(0.1)
        events = [m["payload"]["event"] for m in self.desk.after(mark, "agent.event")]
        kinds: dict[str, int] = {}
        for e in events:
            kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
        statuses = [m["payload"]["session"].get("status") for m in self.desk.after(mark, "agent.session")]
        statuses.append(self.server_state(sid))
        raise AssertionError(
            f"the turn did not end in {TURN_TIMEOUT_S:.0f} s; requests so far: {[p['action']['kind'] for p in seen]}; "
            f"notices {self.desk.notices(mark)}; event kinds {kinds}; session statuses {statuses}"
        )

    last_mark = 0

    def server_state(self, sid: str) -> str:
        """Failure diagnostics: the gateway's own view of the session."""
        stack = getattr(self.parts.fastapi.state, "agent_stack", None)
        runtime = stack.gateway._runtimes.get(sid) if stack is not None else None
        if runtime is None:
            return "no runtime"
        drain = runtime.drain
        return (f"runtime running={runtime.running} queue={len(runtime.queue)} "
                f"drain={'none' if drain is None else 'done' if drain.done() else 'pending'}")

    def desk_tap(self, payload: dict[str, Any], decision: str) -> None:
        self.desk.send("hitl.answer", {"proposal_id": payload["proposal_id"], "decision": decision,
                                       "surface": "TAP", "confirmation_step": 1})

    def settled_credits(self, project_id: str, floor: float) -> float:
        """Credits used so far; waits up to 15 s for the turn's usage to be booked after TURN_END."""
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            used = self.used_credits(project_id)
            if used > floor:
                return used
            time.sleep(0.5)
        return self.used_credits(project_id)

    def used_credits(self, project_id: str) -> float:
        rows = self.rest("GET", f"/api/projects/{project_id}/budgets").json()["budgets"]
        return float(next(r["used"] for r in rows if r["key"] == "kiro_credits_per_day"))


def _listing() -> list[str]:
    return sorted(p.name for p in AGENTS_DIR.iterdir()) if AGENTS_DIR.is_dir() else []


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def live(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Live]:
    import uvicorn

    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    before = _listing()
    tmp = tmp_path_factory.mktemp("live_kiro_muse")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key), "-out", str(cert),
         "-days", "1", "-subj", "/CN=127.0.0.1", "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    repo = probe.make_repo(tmp / "repo")
    token = "live-" + secrets.token_hex(24)
    muse = MeteredMuse(MuseProvider(load_muse_key(), MUSE_MODEL))

    class _Choice:
        def __init__(self, name: str) -> None:
            self.top_choice = name

    class _Reversible:
        probability_true = 0.9

    class _Answers:
        def __init__(self, tier: str) -> None:
            self.risk_tier = _Choice(tier)
            self.reversible = _Reversible()

    async def supplied_classifier(proposal: Any) -> _Answers:
        return _Answers("HIGH_CRITICAL" if "critical" in str(proposal.target_resource).lower() else "MEDIUM")

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr("capme.csp.enrich.risk_answers", supplied_classifier)
        mp.setattr("capme.agent.stack.risk_answers", supplied_classifier)
        # Muse reasons before its first text token (17 to 40+ s for the CSP prompt, measured), so the engine's 30 s
        # first-token limit (engine Req 2.11) would end most attempts. This run allows 90 s; see the 34.3 report.
        mp.setattr("capme.agent.presenter_run.CspPipeline", functools.partial(CspPipeline, token_timeout_s=90.0))
        parts = build_app(
            Settings(bearer_token=SecretStr(token)),
            l3_path=tmp / "data" / "capme_l3.db",
            tick_interval_s=None,
            provider=muse,  # type: ignore[arg-type]
            agent_enabled=True,
            frontend=FrontendConfig(agent=AgentSection(kiro_bin="kiro-cli")),
        )
        port = _free_port()
        server = uvicorn.Server(uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                                               ssl_keyfile=str(key), log_level="error"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        env = Live(parts, port, token, repo, muse)
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.05)
            assert server.started
            env.desk.start()
            env.phone.start()
            env.project_id = env.create_project("live-main", repo)
            env.session_id = env.start_session(env.project_id)
            yield env
        finally:
            env.phone.stop()
            env.desk.stop()
            server.should_exit = True
            thread.join(timeout=30)
            for name in set(_listing()) - set(before):
                if name.startswith(("capme-", ".capme-")):
                    (AGENTS_DIR / name).unlink(missing_ok=True)
    assert _listing() == before, "generated profiles were left in ~/.kiro/agents"
    spent = {k: round(v, 4) for k, v in env.credits.items()}
    print(f"\nLIVE RUN: kiro credits by step {spent}; Muse calls {muse.calls}, "
          f"input tokens {muse.input_tokens}, output tokens {muse.output_tokens}")


def _kind(payload: dict[str, Any]) -> str:
    return str(payload["action"]["kind"])


def _spend(live: Live, label: str) -> None:
    total = live.settled_credits(live.project_id, live.spent)
    live.credits[label] = total - live.spent
    live.spent = total


# --- the steps ----------------------------------------------------------------------------------------


def test_1_approved_write_shows_the_diff_and_writes_after_the_tap(live: Live) -> None:
    live.muse.enabled = True  # the Presenter of this turn runs on the real Muse API (step 2)
    live.csp_mark = live.desk.mark()
    reqs = live.drive(
        live.session_id,
        "Use your file write tool to create the file approved.txt containing exactly: hello. "
        "Do nothing else. Reply with one word.",
        lambda p: "APPROVE" if _kind(p) == "FILE_WRITE" else "DECLINE",
    )
    assert [_kind(p) for p in reqs] == ["FILE_WRITE"], reqs
    assert reqs[0]["risk_tier"] == "MEDIUM" and "TAP" in reqs[0]["allowed_surfaces"]
    assert any("hello" in line for line in reqs[0]["action"]["view"]["lines"])
    assert (live.root / "approved.txt").read_text().strip() == "hello"
    assert live.desk.events(live.last_mark, "TURN_END")[0]["payload"]["event"]["payload"]["stop_reason"] == "END_TURN"
    usage = [m["payload"]["event"]["payload"] for m in live.desk.events(live.last_mark, "USAGE")]
    print(f"\nUSAGE events of the write turn: {usage}")
    _spend(live, "1 write")


def test_2_presenter_on_muse_releases_a_csp_to_the_desk(live: Live) -> None:  # Req 8.3
    mark = live.csp_mark
    try:
        ready = live.desk.wait(
            "csp.ready from the Presenter on Muse",
            lambda: live.desk.after(mark, "csp.ready"),
            timeout=330,
        )
    finally:
        live.muse.enabled = False
    payload = ready[0]["payload"]
    assert payload["render_cell"] == "DEEP_AUDIT_DESKTOP"
    csp = payload["csp"]
    assert csp["spoken_projection"]["bluf_headline"].strip()
    assert live.muse.calls >= 1 and live.muse.input_tokens > 0 and live.muse.output_tokens > 0, live.muse.errors
    print(f"\nMuse Presenter: {live.muse.calls} call(s), {live.muse.input_tokens} in / {live.muse.output_tokens} out tokens; "
          f"headline: {csp['spoken_projection']['bluf_headline']!r}")


def test_3_declined_write_leaves_no_file(live: Live) -> None:
    reqs = live.drive(
        live.session_id,
        "Use your file write tool to create the file declined.txt containing exactly: no. "
        "If it is refused, do not try again and do not use any other way. Reply with one word.",
        lambda p: "DECLINE",
    )
    assert reqs and all(_kind(p) == "FILE_WRITE" for p in reqs), reqs
    assert not (live.root / "declined.txt").exists()
    _spend(live, "3 declined write")


def test_4_approved_command_runs(live: Live) -> None:
    reqs = live.drive(
        live.session_id,
        "Use your shell tool to run exactly this command: touch from_command.txt . Do nothing else. Reply with one word.",
        lambda p: "APPROVE" if _kind(p) == "COMMAND_EXEC" else "DECLINE",
    )
    assert [_kind(p) for p in reqs] == ["COMMAND_EXEC"], reqs
    assert reqs[0]["risk_tier"] in ("MEDIUM", "HIGH_CRITICAL")
    assert (live.root / "from_command.txt").exists()
    _spend(live, "4 command")


def test_5_high_critical_write_from_kinetic_is_deferred_and_approved_at_the_desk(live: Live) -> None:  # Req 9.8, 9.13
    phone, desk = live.phone, live.desk
    phone.send("mode.state", {"cognitive_mode": "MODE_1_KINETIC", "device_class": "MOBILE_PORTRAIT_TOUCH",
                              "manual_override": True, "affect": None})
    # a client's own mode report is not echoed to it, so read the backend's record of the phone's mode
    def phone_mode() -> str:
        conn = live.parts.bridge.connection(UUID(phone.client_id))
        return str(conn.cognitive_mode) if conn is not None else ""

    phone.wait("the backend to hold MODE_1_KINETIC for the phone", lambda: phone_mode() == "MODE_1_KINETIC")
    mark, pmark = desk.mark(), phone.mark()
    phone.send("agent.prompt", {
        "agent_session_id": live.session_id, "input": "TEXT",
        "text": "Use your file write tool to create the file critical.txt containing exactly: c. "
                "Do nothing else. Reply with one word.",
    })
    update = desk.wait("a deferred ledger entry", lambda: [
        m for m in desk.after(mark, "ledger.update")
        if m["payload"]["entry"].get("defer_reason") == "HIGH_CRITICAL_DEFERRED"
    ], timeout=180)[0]
    entry = update["payload"]["entry"]
    assert entry["status"] == "PINNED_UNRESOLVED" and entry["proposal_id"]
    # nothing is put to the phone or the desk as an approval card while it is KINETIC; the agent waits
    assert desk.after(mark, "hitl.request") == [] and phone.after(pmark, "hitl.request") == []
    assert not (live.root / "critical.txt").exists() and not desk.events(mark, "TURN_END")

    # a phone approval (TAP) of a HIGH_CRITICAL action is rejected and the request stays held (Req 9.13, engine 13.9)
    phone.send("hitl.answer", {"proposal_id": entry["proposal_id"], "decision": "APPROVE",
                               "surface": "TAP", "confirmation_step": 1})
    time.sleep(3)
    assert not (live.root / "critical.txt").exists() and not desk.events(mark, "TURN_END")

    # the desk approves with DESKTOP_DIFF step 2 (what its confirm button sends)
    desk.send("hitl.answer", {"proposal_id": entry["proposal_id"], "decision": "APPROVE",
                              "surface": "DESKTOP_DIFF", "confirmation_step": 2})
    desk.wait("the end of the turn", lambda: desk.events(mark, "TURN_END"), timeout=TURN_TIMEOUT_S)
    assert (live.root / "critical.txt").read_text().strip() == "c"
    resolved = [m for m in desk.after(mark, "ledger.update") if m["payload"]["entry"]["entry_id"] == entry["entry_id"]]
    assert str(resolved[-1]["payload"]["entry"]["status"]) == "RESOLVED", [r["payload"]["entry"]["status"] for r in resolved]
    _spend(live, "5 critical")
    # the phone goes back to the mode the detector picks, so the later steps are not KINETIC
    phone.send("mode.state", {"cognitive_mode": "MODE_2_GLANCEABLE", "device_class": "MOBILE_PORTRAIT_TOUCH",
                              "manual_override": False, "affect": None})


def test_6_ungated_check_records_a_change_no_approval_explains(live: Live) -> None:  # Req 10.1
    desk = live.desk
    out_of_band = live.root / "changed_behind_the_gateway.txt"
    mark = desk.mark()

    def decide(_p: dict[str, Any]) -> str:
        out_of_band.write_text("out of band\n")
        return "DECLINE"

    reqs = live.drive(
        live.session_id,
        "Use your file write tool to create the file pending.txt containing exactly: p. "
        "If it is refused, do not try again. Reply with one word.",
        decide,
    )
    assert reqs, "the agent asked for nothing, so the ungated check did not run"
    assert not (live.root / "pending.txt").exists()
    entry = desk.wait("an UNGATED_ACTION ledger entry", lambda: [
        m["payload"]["entry"] for m in desk.after(mark, "ledger.update")
        if m["payload"]["entry"].get("defer_reason") == "UNGATED_ACTION"
    ])[0]
    assert entry["status"] == "PINNED_UNRESOLVED" and "changed_behind_the_gateway.txt" in entry["bluf_headline"]
    assert "UNGATED_ACTION" in desk.notices(mark)
    # on_ungated defaults to "suspend": the session takes no new prompt while the entry is open
    mark = desk.mark()
    desk.send("agent.prompt", {"agent_session_id": live.session_id, "text": "Reply with one word.", "input": "TEXT"})
    desk.wait("UNGATED_HOLD", lambda: "UNGATED_HOLD" in desk.notices(mark))
    desk.send("ledger.resolve", {"entry_id": entry["entry_id"]})
    _spend(live, "6 ungated")


def test_7_budget_warning_comes_once_at_80_percent_of_a_low_budget(live: Live) -> None:  # Req 18.2
    repo = probe.make_repo(live.root.parent / "repo_budget")
    project_id = live.create_project("live-budget", repo, budgets={"kiro_credits_per_day": LOW_CREDIT_LIMIT})
    sid = live.start_session(project_id)
    mark = live.desk.mark()
    reqs = live.drive(sid, "Reply with the single word: ok. Use no tools.", lambda p: "DECLINE")
    assert reqs == [], reqs
    used = live.settled_credits(project_id, 0.0)
    live.credits["budget project"] = used
    assert used > 0, "the backend recorded no Kiro credits for the turn"
    live.desk.wait("BUDGET_WARNING", lambda: "BUDGET_WARNING" in live.desk.notices(mark))
    assert live.desk.notices(mark).count("BUDGET_WARNING") == 1, live.desk.notices(mark)
    # at or above the limit the next prompt is refused without a model call (Req 18.3)
    mark = live.desk.mark()
    live.desk.send("agent.prompt", {"agent_session_id": sid, "text": "Reply with one word.", "input": "TEXT"})
    live.desk.wait("BUDGET_EXHAUSTED", lambda: "BUDGET_EXHAUSTED" in live.desk.notices(mark))
    assert live.used_credits(project_id) == used
