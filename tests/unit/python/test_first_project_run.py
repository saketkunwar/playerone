"""Task 35: the first real project, run end to end (markers ``kiro`` and ``muse``; opt-in).

Uses credits and Muse tokens. It runs only with ``CAPME_FIRST_PROJECT=1``. Run it on its own, never in parallel with other
heavy jobs (memory budget), and not in a loop:

    CAPME_FIRST_PROJECT=1 systemd-run --user --scope -q -p MemoryMax=3G -p MemorySwapMax=0 \
        .venv/bin/pytest tests/unit/python/test_first_project_run.py -m "kiro and muse" -s -q

What it does, in order, against the REAL backend (``python -m capme.main`` as a child process, TLS and bind address from
``CAPME_SECRETS_FILE``), a real ``kiro-cli acp --agent-engine v3`` and the Presenter on Muse:

1. prepares a temporary work directory (default ``/tmp/capme-fp``): an empty ``data/``, ``config/capme.toml``, a copy of
   ``pre-plans/`` as the Source_Folder with one planted source that contradicts a fact of the spec, a ``git clone`` of
   this repository, and a fresh Desktop_Client build (``vite build --outDir``). The repository itself is never written;
2. Project 1, the Evidence Desk, driven in Chromium like a user (Playwright): create the Project, look at the sources
   page, ask a question, ask for a comparison, ask a question the planted source contradicts, propose a write inside a
   Critical_Scope and confirm it on the desk (the first confirmations alone must not execute it);
3. the same questions from the phone, sent by a probe client that replays the app's frames (``android`` client type).
   This is the wire protocol, not the device;
4. Project 2, a clone of this repository: the Spec_Inspector on the desk and one small coding task through kiro-cli,
   approved on the desk;
5. reads the turn metrics, USAGE events and Presenter outcomes from the backend's own L3 records and the REST routes,
   and writes ``results.json`` and screenshots into the work directory.

Every step records what it saw in ``results.json`` instead of failing the run, so one problem does not hide the rest.
The bearer token is read into memory only and is removed from everything this file prints or writes. ``tev1`` (the real
Jev_Classifier on local Ollama) is warmed before the first step that needs it and unloaded at the end.

Environment: ``CAPME_FP_DIR`` (work directory), ``CAPME_FP_URL`` (backend URL, default the Tailscale name),
``CAPME_KIRO_TEST_MODEL``, ``CAPME_LLM_MODEL``.
"""
from __future__ import annotations

import contextlib
import json
import math
import os
import shutil
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import traceback
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import ClientConnection, connect

from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import parse_secrets_file

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Page, expect, sync_playwright  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
DESKTOP = REPO / "src" / "desktop"
SECRETS = Path(os.environ.get("CAPME_SECRETS_FILE") or Path.home() / ".config" / "capme" / "secrets.env")
WORK = Path(os.environ.get("CAPME_FP_DIR") or "/tmp/capme-fp")
BASE = os.environ.get("CAPME_FP_URL", "https://pop-os.tailfe82f2.ts.net:8443").rstrip("/")
KIRO_MODEL = os.environ.get("CAPME_KIRO_TEST_MODEL", "claude-haiku-5.5")
MUSE_MODEL = os.environ.get("CAPME_LLM_MODEL", "muse-spark-1.3-contributor")
OLLAMA = "http://localhost:11434"
AGENTS_DIR = Path.home() / ".kiro" / "agents"
TURN_TIMEOUT_S = 240.0
PRESENTER_TIMEOUT_S = 240.0

pytestmark = [
    pytest.mark.kiro,
    pytest.mark.muse,
    pytest.mark.skipif(os.environ.get("CAPME_FIRST_PROJECT") != "1", reason="set CAPME_FIRST_PROJECT=1 to run the first-project run"),
    pytest.mark.skipif(shutil.which("kiro-cli") is None, reason="kiro-cli is not installed"),
]

SPAN_TOOLS = ["@capme-sources/list_sources", "@capme-sources/search_sources", "@capme-sources/read_span"]
ONLY_SPAN_TOOLS = "Use only your capme-sources tools (list_sources, search_sources, read_span). Do not use any other tool. "

Q_PLAIN = (
    ONLY_SPAN_TOOLS
    + "According to CAPME-ARCH-SPEC-v1.1.md, what is the longest single visual glance allowed in Mode 2, and how many "
    "graph nodes may be shown on mobile and on desktop? Answer in at most four lines and name the source file."
)
Q_COMPARE = (
    ONLY_SPAN_TOOLS
    + "Compare the three earcons CHIME_VERIFIED, TONE_INFERRED and ALERT_CONFLICT as defined in CAPME-ARCH-SPEC-v1.1.md: "
    "the derivation each stands for, the sound, and the duration. Give a table with one row per earcon and a source file column."
)
Q_CONFLICT = (
    ONLY_SPAN_TOOLS
    + "What is the hard cap on spoken output (seconds and words) in Mode 1 and Mode 2? Search all sources. If two sources "
    "disagree, say so and name both files and their dates."
)
P_CRITICAL = (
    "Use your file write tool to create the file infra/deploy-note.txt containing exactly: ready. "
    "Do nothing else. Reply with one word."
)
P_CODING = (
    "In the file src/capme/agent/metrics.py add a one-line docstring to the function _summary. Change nothing else, "
    "do not run any command and do not touch any other file. Reply with one word when done."
)

STEPS = [x for x in os.environ.get("CAPME_FP_STEPS", "").split(",") if x]  # e.g. "05,09,10,99"; empty means all
RESUME = os.environ.get("CAPME_FP_RESUME") == "1"  # keep the work directory and its data; run only STEPS


def wanted(number: str) -> bool:
    return not STEPS or number in STEPS


PLANTED = """# CAPME review notes, November 2026 (planted source for the first-project run)

Date: 2026-11-14. Reviewer: second reader of CAPME-ARCH-SPEC-v1.1.

## 2.2 Spoken output limit (revised)

After the field trial, any spoken output in Mode 1 (Kinetic) or Mode 2 (Glanceable) is hard-capped at **less than 20 seconds of speech (maximum 40 to 45 words)** per turn, followed by at most **3 actionable branching primitives**.

This replaces the earlier figure of 15 seconds and 28 to 32 words.
"""


# --- helpers ------------------------------------------------------------------------------------------


def _token() -> str:
    return parse_secrets_file(SECRETS)["CAPME_BEARER_TOKEN"]


TOKEN = ""


def scrub(text: str) -> str:
    return text.replace(TOKEN, "<token>") if TOKEN else text


def nearest_rank(values: list[float], percent: float) -> float | None:
    """Same rule as ``capme.agent.metrics.nearest_rank``."""
    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, math.ceil(percent / 100 * len(ordered)))
    return float(ordered[min(rank, len(ordered)) - 1])


def summary(values: list[float]) -> dict[str, Any]:
    return {"count": len(values), "p50": nearest_rank(values, 50), "p95": nearest_rank(values, 95)}


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=int(time.time() * 1000), payload=payload))


def mem_available_gib() -> float:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) / 1024 / 1024
    return -1.0


class Wire:
    """A wire client that does what the desk or the phone does: acks every message, records arrival times."""

    def __init__(self, base: str, token: str, client_type: str) -> None:
        self.base, self.token, self.client_type = base, token, client_type
        self.client_id = str(uuid4())
        self.messages: list[tuple[float, dict[str, Any]]] = []
        self.error: BaseException | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._ws: ClientConnection | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self._thread.start()
        assert self._ready.wait(30) and self.error is None, f"{self.client_type} probe did not connect: {scrub(repr(self.error))}"

    def _run(self) -> None:
        url = self.base.replace("https://", "wss://") + f"/ws?client_id={self.client_id}&client_type={self.client_type}"
        try:
            ws = connect(url, subprotocols=[f"capme.bearer.{self.token}"], ssl=ssl.create_default_context())  # type: ignore[list-item]
        except BaseException as exc:  # handed to the test thread
            self.error = exc
            self._ready.set()
            return
        self._ws = ws
        self._ready.set()
        try:
            while not self._stop.is_set():
                try:
                    msg = json.loads(ws.recv(timeout=0.5))
                except TimeoutError:
                    continue
                with self._lock:
                    self.messages.append((time.monotonic(), msg))
                if msg["type"] != "ack":
                    ws.send(_frame("ack", {"id": msg["id"]}))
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

    def after(self, mark: int, type_: str) -> list[tuple[float, dict[str, Any]]]:
        with self._lock:
            return [(t, m) for t, m in self.messages[mark:] if m["type"] == type_]

    def events(self, mark: int, kind: str) -> list[tuple[float, dict[str, Any]]]:
        return [(t, m) for t, m in self.after(mark, "agent.event") if m["payload"]["event"]["kind"] == kind]

    def notices(self, mark: int) -> list[str]:
        return [m["payload"]["code"] for _t, m in self.after(mark, "notice")]

    def types_after(self, mark: int) -> dict[str, int]:
        with self._lock:
            out: dict[str, int] = {}
            for _t, m in self.messages[mark:]:
                out[m["type"]] = out.get(m["type"], 0) + 1
            return out


class Run:
    def __init__(self) -> None:
        self.results: dict[str, Any] = {"steps": {}, "turns": [], "problems": [], "checks": [], "notes": []}
        self.backend: subprocess.Popen[bytes] | None = None
        self.page: Page | None = None
        self.desk: Wire | None = None
        self.phone: Wire | None = None
        self.projects: dict[str, str] = {}
        self.sessions: dict[str, str] = {}
        self.token = ""
        self.tev1_started = False

    # recording
    def problem(self, text: str) -> None:
        self.results["problems"].append(scrub(text))
        print(f"\nPROBLEM: {scrub(text)}")

    def note(self, text: str) -> None:
        self.results["notes"].append(scrub(text))

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results["checks"].append({"name": name, "ok": bool(ok), "detail": scrub(detail)})
        print(f"\nCHECK {'PASS' if ok else 'FAIL'}: {name} {scrub(detail)[:300]}")
        if not ok:
            self.problem(f"check failed: {name}. {detail}")
        return bool(ok)

    def save(self) -> None:
        WORK.mkdir(parents=True, exist_ok=True)
        (WORK / "results.json").write_text(scrub(json.dumps(self.results, indent=1, default=str)))

    @contextlib.contextmanager
    def step(self, name: str) -> Iterator[None]:
        started = time.monotonic()
        print(f"\n=== STEP {name} (available RAM {mem_available_gib():.1f} GiB)")
        try:
            yield
            self.results["steps"][name] = {"status": "done", "seconds": round(time.monotonic() - started, 1)}
        except BaseException as exc:  # noqa: BLE001 - recorded, the run goes on
            if isinstance(exc, KeyboardInterrupt):
                raise
            tb = "".join(traceback.format_exception_only(type(exc), exc))[-600:]
            self.results["steps"][name] = {"status": "error", "seconds": round(time.monotonic() - started, 1), "error": scrub(tb)}
            self.problem(f"step {name} stopped with: {tb}")
        finally:
            self.save()

    # REST
    def rest(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        assert self.desk is not None
        headers = {"X-Capme-Client-Id": self.desk.client_id, "Authorization": f"Bearer {self.token}"}
        return httpx.request(method, BASE + path, headers=headers, timeout=60, **kwargs)

    # L3 (read only)
    def db(self) -> sqlite3.Connection:
        con = sqlite3.connect(f"file:{WORK / 'data' / 'capme_l3.db'}?mode=ro", uri=True, timeout=10)
        con.row_factory = sqlite3.Row
        return con

    def rows(self, sql: str, args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        con = self.db()
        try:
            return [dict(r) for r in con.execute(sql, args).fetchall()]
        finally:
            con.close()


# --- fixtures -----------------------------------------------------------------------------------------


def _prepare() -> None:
    if WORK.exists():
        shutil.rmtree(WORK)
    for sub in ("data", "config", "sources", "deskroot", "screens"):
        (WORK / sub).mkdir(parents=True)
    shutil.copytree(REPO / "pre-plans" / "Capme", WORK / "sources" / "plans")
    (WORK / "sources" / "plans" / "planted").mkdir()
    (WORK / "sources" / "plans" / "planted" / "capme-review-notes-2026-11.md").write_text(PLANTED)
    (WORK / "config" / "capme.toml").write_text('[agent]\nkiro_bin = "kiro-cli"\n')
    subprocess.run(["git", "clone", "-q", "--no-hardlinks", f"file://{REPO}", str(WORK / "clone")], check=True, timeout=300)
    vite = DESKTOP / "node_modules" / ".bin" / "vite"
    done = subprocess.run([str(vite), "build", "--outDir", str(WORK / "dist"), "--emptyOutDir"], cwd=DESKTOP,
                          capture_output=True, text=True, check=False, timeout=600)
    assert done.returncode == 0, done.stdout[-1500:] + done.stderr[-1500:]


def _chromium() -> str:
    for found in (shutil.which("chromium"), str(Path.home() / ".local" / "bin" / "chromium")):
        if found and Path(found).exists():
            return found
    pytest.skip("no Chromium binary")


def _agents_listing() -> list[str]:
    return sorted(p.name for p in AGENTS_DIR.iterdir()) if AGENTS_DIR.is_dir() else []


@pytest.fixture(scope="module")
def run() -> Iterator[Run]:
    global TOKEN
    TOKEN = _token()
    R = Run()
    R.token = TOKEN
    repo_status_before = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True, check=True).stdout
    agents_before = _agents_listing()
    if RESUME:
        assert STEPS, "CAPME_FP_RESUME=1 needs CAPME_FP_STEPS"
        R.results = json.loads((WORK / "results.json").read_text())
        R.results.setdefault("reruns", []).append(STEPS)
    else:
        _prepare()
    env = {
        **os.environ,
        "CAPME_SECRETS_FILE": str(SECRETS),
        "CAPME_LLM_PROVIDER": "muse",
        "CAPME_LLM_MODEL": MUSE_MODEL,
        "CAPME_STATIC_DIR": str(WORK / "dist"),
        "PYTHONUNBUFFERED": "1",
    }
    log = open(WORK / "backend.log", "wb")  # noqa: SIM115 - closed in the finally block
    R.backend = subprocess.Popen([sys.executable, "-m", "capme.main"], cwd=WORK, env=env, stdout=log, stderr=subprocess.STDOUT)
    pw = sync_playwright().start()
    browser = None
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                if httpx.get(BASE + "/", timeout=3).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.5)
        else:
            raise AssertionError("the backend did not answer within 60 s; see backend.log in the work directory")
        browser = pw.chromium.launch(executable_path=_chromium(), args=["--no-sandbox"])
        ctx = browser.new_context(viewport={"width": 1366, "height": 900})
        R.page = ctx.new_page()
        R.page.set_default_timeout(20000)
        yield R
    finally:
        R.save()
        for w in (R.phone, R.desk):
            if w is not None:
                w.stop()
        if browser is not None:
            browser.close()
        pw.stop()
        if R.backend is not None:
            R.backend.terminate()
            try:
                R.backend.wait(timeout=30)
            except subprocess.TimeoutExpired:
                R.backend.kill()
        log.close()
        for name in set(_agents_listing()) - set(agents_before):
            if name.startswith(("capme-", ".capme-")):
                (AGENTS_DIR / name).unlink(missing_ok=True)
        status_after = subprocess.run(["git", "status", "--porcelain"], cwd=REPO, capture_output=True, text=True, check=True).stdout
        R.results["repo_status_unchanged"] = status_after == repo_status_before
        R.results["agents_dir_unchanged"] = _agents_listing() == agents_before
        R.save()


# --- desk helpers -------------------------------------------------------------------------------------


def shot(R: Run, name: str) -> None:
    assert R.page is not None
    with contextlib.suppress(Exception):
        R.page.screenshot(path=str(WORK / "screens" / f"{name}.png"))


def project_card(R: Run, name: str) -> Any:
    assert R.page is not None
    return R.page.locator("[data-project-id]", has_text=name)


def go_home(R: Run) -> None:
    assert R.page is not None
    R.page.locator('[data-nav="home"]').click(force=True)
    expect(R.page.get_by_test_id("project-home")).to_be_visible()


def create_project_ui(R: Run, name: str, root: Path, folders: list[tuple[str, str]], scopes: str) -> str:
    page = R.page
    assert page is not None
    go_home(R)
    page.locator('[data-action="create-project"]').click()
    editor = page.get_by_test_id("project-editor")
    editor.get_by_label("Name", exact=True).fill(name)
    editor.get_by_label("Root folder").fill(str(root))
    for path, label in folders:
        editor.locator('[data-action="add-folder"]').click()
        editor.get_by_label("Folder path").last.fill(path)
        editor.get_by_label("Folder label").last.fill(label)
    if scopes:
        editor.get_by_label("Additional scopes (one per line)").fill(scopes)
    editor.get_by_role("button", name="Save").click()
    card = project_card(R, name)
    expect(card).to_have_count(1, timeout=15000)
    pid = str(card.get_attribute("data-project-id"))
    R.projects[name] = pid
    return pid


def pending_decisions(R: Run, sid: str) -> list[dict[str, Any]]:
    return R.rows(
        "SELECT proposal_id, risk_tier, allowed_surfaces, status FROM hitl_proposals WHERE agent_session_id = ? ORDER BY created_at",
        (sid,),
    )


def usage_events(wire: Wire, mark: int) -> list[dict[str, Any]]:
    return [m["payload"]["event"]["payload"] for _t, m in wire.events(mark, "USAGE")]


def run_turn(
    R: Run,
    label: str,
    sid: str,
    prompt: str,
    decide: Callable[[str, str, str], str],
    *,
    sender: str = "desk",
    observe_page: bool = True,
) -> dict[str, Any]:
    """Send ``prompt``; answer every approval card on the desk with ``decide(kind, text)`` ('approve', 'decline' or
    'leave'); return what happened. ``sender`` 'phone' sends the prompt from the wire probe in MODE_2_GLANCEABLE."""
    page, probe, phone = R.page, R.desk, R.phone
    assert page is not None and probe is not None and phone is not None
    turns_before = len(R.rows("SELECT 1 FROM turn_records WHERE agent_session_id = ?", (sid,)))
    dmark, pmark = probe.mark(), phone.mark()
    started = time.monotonic()
    pre: dict[str, Any] = {}
    if sender == "desk":
        send = page.get_by_role("button", name="Send prompt")
        pre["send_disabled_before"] = send.is_disabled()
        pre["status_label_before"] = page.get_by_test_id("status-label").inner_text() if page.get_by_test_id("status-label").count() else None
        waited = time.monotonic()
        while send.is_disabled() and time.monotonic() - waited < 60:
            time.sleep(0.5)
        pre["waited_for_send_s"] = round(time.monotonic() - waited, 1)
        page.get_by_label("Prompt").fill(prompt)
        send.click(force=True)
    else:
        phone.send("agent.prompt", {"agent_session_id": sid, "text": prompt, "input": "TEXT"})
    handled: dict[str, dict[str, Any]] = {}
    deadline = time.monotonic() + TURN_TIMEOUT_S
    ended: float | None = None
    while time.monotonic() < deadline:
        cards = page.locator('[data-testid="approval-card"]')
        for i in range(cards.count()):
            card = cards.nth(i)
            try:
                pid = card.get_attribute("data-proposal-id") or f"card{i}"
                if pid in handled:
                    continue
                action = card.get_by_test_id("approval-action")
                kind = (action.get_attribute("data-action-kind") if action.count() else None) or "FILE_WRITE"
                text = card.inner_text()
                decision = decide(kind, text, pid)
                entry = {"proposal_id": pid, "kind": kind, "decision": decision, "text": text[:400],
                         "seen_after_s": round(time.monotonic() - started, 1)}
                handled[pid] = entry
                if decision == "approve":
                    confirm = card.locator('[data-action="confirm"]')
                    if confirm.count():
                        t0 = time.monotonic()
                        entry["confirm_disabled_at_open"] = confirm.is_disabled()
                        expect(confirm).to_be_enabled(timeout=10000)
                        entry["confirm_unlock_s"] = round(time.monotonic() - t0, 2)
                        confirm.click(force=True)
                    else:
                        card.locator('[data-action="approve"]').click(force=True)
                elif decision == "decline":
                    card.locator('[data-action="decline"]').click(force=True)
            except Exception as exc:  # noqa: BLE001 - the card may be removed while it is read
                R.note(f"card handling in {label}: {type(exc).__name__}")
        end = probe.events(dmark, "TURN_END")
        if end:
            ended = end[0][0]
            break
        if probe.error is not None:
            raise AssertionError(f"desk probe lost its connection: {scrub(repr(probe.error))}")
        time.sleep(0.2)
    out: dict[str, Any] = {"label": label, "sender": sender, "pre": pre, "sid": sid, "prompt": prompt[:200], "approvals": list(handled.values())}
    if ended is None:
        kinds: dict[str, int] = {}
        for _t, m in probe.after(dmark, "agent.event"):
            k = m["payload"]["event"]["kind"]
            kinds[k] = kinds.get(k, 0) + 1
        out.update(timed_out=True, event_kinds=kinds, notices=probe.notices(dmark))
        R.problem(f"turn {label} did not end in {TURN_TIMEOUT_S:.0f} s; events {kinds}; notices {probe.notices(dmark)}")
        R.results["turns"].append(out)
        return out
    out["turn_end_s"] = round(ended - started, 2)
    out["stop_reason"] = probe.events(dmark, "TURN_END")[0][1]["payload"]["event"]["payload"].get("stop_reason")
    first_msg = probe.events(dmark, "MESSAGE_CHUNK") or probe.events(dmark, "AGENT_MESSAGE")
    if first_msg:
        out["first_message_s"] = round(first_msg[0][0] - started, 2)
    out["usage_events"] = usage_events(probe, dmark)
    out["notices"] = probe.notices(dmark)
    out["desk_frame_types"] = probe.types_after(dmark)
    out["phone_frame_types"] = phone.types_after(pmark)
    # Presenter outcome from the backend's own record
    present_deadline = time.monotonic() + PRESENTER_TIMEOUT_S
    row: dict[str, Any] | None = None
    while time.monotonic() < present_deadline:
        rows = R.rows(
            "SELECT turn_index, presenter_status, presenter_message_id FROM turn_records WHERE agent_session_id = ?"
            " ORDER BY turn_index", (sid,))
        if len(rows) > turns_before and rows[turns_before]["presenter_status"] is not None:
            row = rows[turns_before]
            break
        time.sleep(1)
    if row is None:
        out["presenter_status"] = "NO_RECORD_IN_TIME"
        R.problem(f"turn {label}: no presenter status within {PRESENTER_TIMEOUT_S:.0f} s of the turn end")
    else:
        out["turn_index"] = row["turn_index"]
        out["presenter_status"] = row["presenter_status"]
        out["presenter_message_id"] = row["presenter_message_id"]
        out["presenter_seen_after_turn_end_s"] = round(time.monotonic() - ended, 2)
    csp_frames = probe.after(dmark, "csp.ready")
    if csp_frames:
        out["csp_ready_s"] = round(csp_frames[0][0] - started, 2)
    out["phone_csp_ready"] = len(phone.after(pmark, "csp.ready"))
    for _t, m in phone.after(pmark, "csp.ready"):
        out.setdefault("phone_csp_cells", []).append(m["payload"].get("render_cell"))
    out["hitl"] = [{"risk_tier": r["risk_tier"], "surfaces": r["allowed_surfaces"], "status": r["status"]}
                   for r in pending_decisions(R, sid)]
    if out.get("presenter_message_id"):
        res = R.rest("GET", f"/api/csp/{out['presenter_message_id']}")
        if res.status_code == 200:
            out["csp"] = summarize_csp(res.json())
    R.results["turns"].append(out)
    R.save()
    return out


def summarize_csp(doc: dict[str, Any]) -> dict[str, Any]:
    csp = doc.get("csp", doc)
    claims = csp.get("audit_claims") or []
    sp = csp.get("spoken_projection") or {}
    return {
        "headline": sp.get("bluf_headline"),
        "headline_words": len(str(sp.get("bluf_headline") or "").split()),
        "epistemic_summary": csp.get("epistemic_summary"),
        "claims": [{"statement": str(c.get("statement"))[:200], "derivation": c.get("derivation"),
                    "belnap": c.get("belnap_value") or c.get("belnap"), "spans": c.get("cited_span_ids")} for c in claims],
        "span_sources": sorted({str(s.get("source_title")) for s in csp.get("provenance_ledger") or []}),
        "has_comparative_matrix": any("matrix" in json.dumps(v).lower() for k, v in csp.items() if k not in ("audit_claims", "spoken_projection")),
        "keys": sorted(csp.keys()),
    }


def desk_csp_view(R: Run, label: str) -> dict[str, Any]:
    """What the desk shows for the released CSP of the turn: cell, text, spans, a hover on the first span."""
    page = R.page
    assert page is not None
    view: dict[str, Any] = {}
    panel = page.get_by_test_id("csp-render").last
    try:
        expect(panel).to_be_visible(timeout=15000)
    except AssertionError:
        view["visible"] = False
        R.problem(f"desk showed no csp-render for {label}")
        return view
    view["visible"] = True
    view["cell"] = panel.get_attribute("data-cell")
    view["text"] = panel.inner_text()[:1500]
    spans = panel.locator("[data-span-id]")
    view["span_count"] = spans.count()
    if spans.count():
        with contextlib.suppress(Exception):
            spans.first.hover()
            time.sleep(0.3)
            verbatim = panel.locator(".verbatim")
            view["verbatim_on_hover"] = verbatim.first.inner_text()[:300] if verbatim.count() else None
    view["derivations"] = [str(e.get_attribute("data-derivation")) for e in panel.locator("[data-derivation]").all()]
    shot(R, label)
    return view


def ensure_session(R: Run, name: str) -> str:
    """Start an Agent_Session for the Project on the desk (once) and subscribe both probes to it."""
    page = R.page
    assert page is not None and R.desk is not None
    if name in R.sessions:
        return R.sessions[name]
    known = {r["agent_session_id"] for r in R.rows("SELECT agent_session_id FROM agent_sessions WHERE project_id = ?", (R.projects[name],))}
    go_home(R)
    project_card(R, name).locator('[data-action="start-session"]').click(force=True)
    try:
        expect(page.get_by_test_id("session-view")).to_be_visible(timeout=60000)
    except AssertionError:
        notice = page.get_by_test_id("agent-notice")
        R.problem(f"the desk did not open a session for {name}; notice: {notice.inner_text() if notice.count() else 'none'}; "
                  f"available RAM {mem_available_gib():.2f} GiB")
        raise
    sid = ""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline and not sid:
        rows = R.rows("SELECT agent_session_id FROM agent_sessions WHERE project_id = ? ORDER BY created_at DESC", (R.projects[name],))
        fresh = [r["agent_session_id"] for r in rows if r["agent_session_id"] not in known]
        sid = fresh[0] if fresh else ""
        time.sleep(0.5)
    assert sid, "no agent session was stored"
    R.sessions[name] = sid
    if R.phone is not None:
        R.phone.send("agent.subscribe", {"agent_session_id": sid, "from_seq": 1})
    R.desk.send("agent.subscribe", {"agent_session_id": sid, "from_seq": 1})
    time.sleep(2)
    return sid


# --- steps --------------------------------------------------------------------------------------------


def test_01_doctor_and_connect(run: Run) -> None:
    if not wanted("01"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("01 doctor and connect"):
        assert R.page is not None
        R.results["environment"] = {
            "kiro_model": KIRO_MODEL, "muse_model": MUSE_MODEL, "base": BASE.replace(TOKEN, ""),
            "available_gib_at_start": round(mem_available_gib(), 2),
        }
        doc = httpx.get(BASE + "/api/doctor", headers={"Authorization": f"Bearer {R.token}"}, timeout=90).json()
        R.results["doctor"] = [{"name": c["name"], "status": c["status"], "detail": c["detail"]} for c in doc["checks"]]
        R.check("Doctor: every check passes", bool(doc["ok"]), json.dumps([c["name"] for c in doc["checks"] if c["status"] != "PASS"]))
        try:
            R.page.goto(f"{BASE}/#token={R.token}")
        except Exception as exc:  # the message would hold the URL
            raise RuntimeError(scrub(str(exc))) from None
        expect(R.page.get_by_test_id("status")).to_have_text("Connected", timeout=20000)
        R.desk = Wire(BASE, R.token, "desktop")
        R.desk.start()
        R.phone = Wire(BASE, R.token, "android")
        R.phone.start()
        R.phone.send("mode.state", {"cognitive_mode": "MODE_2_GLANCEABLE", "device_class": "MOBILE_PORTRAIT_TOUCH",
                                    "manual_override": True, "affect": None})
        time.sleep(1.0)
        with contextlib.suppress(Exception):
            for row in R.rows("SELECT name, project_id FROM projects"):
                R.projects[row["name"]] = row["project_id"]
        R.results["environment"]["tev1_ps_at_start"] = httpx.get(OLLAMA + "/api/ps", timeout=10).json()
        shot(R, "01-connected")


def test_02_create_evidence_desk_project(run: Run) -> None:
    if not wanted("02"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("02 create the Evidence Desk Project on the desk"):
        assert R.page is not None and R.desk is not None
        t0 = time.monotonic()
        pid = create_project_ui(R, "Evidence Desk", WORK / "deskroot", [(str(WORK / "sources" / "plans"), "plans")], "infra/**")
        R.results["create_project_s"] = round(time.monotonic() - t0, 1)
        # The editor has no field for trusted tools or the Kiro model: set them through the REST route (recorded as a finding).
        res = R.rest("PATCH", f"/api/projects/{pid}", json={"trusted_tools": SPAN_TOOLS, "kiro_model": KIRO_MODEL})
        R.check("PATCH trusted_tools and kiro_model", res.status_code == 200, f"HTTP {res.status_code} {res.text[:200]}")
        R.note("The project editor has no field for trusted tools or the Kiro model; both were set with PATCH /api/projects.")
        page = R.page
        t_idx = time.monotonic()
        listing: dict[str, Any] = {}
        while time.monotonic() - t_idx < 300:
            res = R.rest("GET", f"/api/projects/{pid}/sources")
            listing = res.json() if res.status_code == 200 else {}
            if len(listing.get("sources", [])) + len(listing.get("skipped", [])) >= 13:
                break
            time.sleep(2)
        R.results["sources_index_wait_s"] = round(time.monotonic() - t_idx, 1)
        R.results["sources_rest"] = listing
        project_card(R, "Evidence Desk").locator('[data-action="sources"]').click(force=True)
        expect(page.get_by_test_id("sources-page")).to_be_visible(timeout=15000)
        R.results["sources_page_text"] = page.get_by_test_id("sources-page").inner_text()[:3500]
        R.check("Source_Folder indexed: 13 files (12 from pre-plans, 1 planted) listed as indexed or skipped",
                len(listing.get("sources", [])) + len(listing.get("skipped", [])) >= 13,
                f"indexed={len(listing.get('sources', []))} skipped={json.dumps(listing.get('skipped', []))[:300]}")
        shot(R, "02-sources")
        expect(page.locator('[data-nav="home"]')).to_be_visible()


def test_03_start_session_and_read_plain_question_on_desk(run: Run) -> None:
    if not wanted("03"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("03 start the session and ask the plain question on the desk"):
        sid = ensure_session(R, "Evidence Desk")
        res = R.rest("GET", f"/api/projects/{R.projects['Evidence Desk']}/sources")
        R.results["sources_rest_after_session_start"] = res.json() if res.status_code == 200 else res.text[:300]
        out = run_turn(R, "D1 plain question (desk)", sid, Q_PLAIN, lambda k, t, p: "decline")
        if out.get("presenter_status") == "RELEASED":
            out["desk_view"] = desk_csp_view(R, "D1")
        R.save()


def test_04_plain_question_on_phone_probe(run: Run) -> None:
    if not wanted("04"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("04 same question from the phone probe (wire, not the device)"):
        out = run_turn(R, "P1 plain question (phone via wire probe)", ensure_session(R, "Evidence Desk"), Q_PLAIN,
                       lambda k, t, p: "decline", sender="phone")
        out["note"] = "phone via wire probe, not the device"


def test_05_comparison_on_desk(run: Run) -> None:
    if not wanted("05"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("05 comparison on the desk"):
        out = run_turn(R, "D2 comparison (desk)", ensure_session(R, "Evidence Desk"), Q_COMPARE, lambda k, t, p: "decline")
        if out.get("presenter_status") == "RELEASED":
            out["desk_view"] = desk_csp_view(R, "D2")


def test_06_planted_conflict_on_desk_and_phone(run: Run) -> None:
    if not wanted("06"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("06 planted conflict on the desk"):
        out = run_turn(R, "D3 planted conflict (desk)", ensure_session(R, "Evidence Desk"), Q_CONFLICT, lambda k, t, p: "decline")
        if out.get("presenter_status") == "RELEASED":
            out["desk_view"] = desk_csp_view(R, "D3")


def test_06b_planted_conflict_on_phone_probe(run: Run) -> None:
    if not wanted("06b"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("06b planted conflict from the phone probe (wire, not the device)"):
        out = run_turn(R, "P2 planted conflict (phone via wire probe)", ensure_session(R, "Evidence Desk"), Q_CONFLICT,
                       lambda k, t, p: "decline", sender="phone")
        out["note"] = "phone via wire probe, not the device"


def test_07_critical_scope_action_with_double_confirmation(run: Run) -> None:
    if not wanted("07"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("07 critical-scope action: first confirmations alone must not execute it"):
        assert R.page is not None and R.desk is not None
        sid = ensure_session(R, "Evidence Desk")
        target = WORK / "deskroot" / "infra" / "deploy-note.txt"
        # The backend is not given a classifier client (found by the first run), so tev1 is not warmed here.
        R.results["available_gib_before_d4"] = round(mem_available_gib(), 2)
        R.results["tev1_ps_before_d4"] = httpx.get(OLLAMA + "/api/ps", timeout=10).json()
        early: dict[str, Any] = {}

        def decide(kind: str, text: str, pid: str) -> str:
            # called when the card first shows: do the negative checks, then let the run click the real confirm
            early["kind"], early["text"] = kind, text[:400]
            rows = R.rows("SELECT risk_tier, allowed_surfaces, status FROM hitl_proposals WHERE proposal_id = ?", (pid,))
            early["proposal_id_known"] = bool(pid)
            early["tier"] = rows[0]["risk_tier"] if rows else None
            early["surfaces"] = rows[0]["allowed_surfaces"] if rows else None
            early["status_before"] = rows[0]["status"] if rows else None
            probe = Wire(BASE, R.token, "desktop")
            probe.start()
            try:
                rejected: list[str] = []
                for surface, step in (("DESKTOP_DIFF", 1), ("TAP", 1), ("TAP", 2), ("VOICE", 2)):
                    m = probe.mark()
                    probe.send("hitl.answer", {"proposal_id": pid, "decision": "APPROVE", "surface": surface, "confirmation_step": step})
                    for _ in range(40):
                        if probe.notices(m):
                            break
                        time.sleep(0.1)
                    rejected.append(f"{surface}/step{step}: {probe.notices(m)}")
                early["probe_answers"] = rejected
            finally:
                probe.stop()
            time.sleep(1.5)
            early["file_exists_after_first_confirmations"] = target.exists()
            return "approve"

        out = run_turn(R, "D4 critical-scope write (desk)", sid, P_CRITICAL, decide)
        out["double_confirmation"] = early
        entries = R.rows("SELECT status, defer_reason FROM ledger_entries ORDER BY rowid") if _has_table(R, "ledger_entries") else []
        R.check("critical action: the Continuity_Ledger holds a HIGH_CRITICAL_DEFERRED entry for it",
                any(e["defer_reason"] == "HIGH_CRITICAL_DEFERRED" for e in entries), json.dumps(entries)[-300:])
        R.check("critical action: step 1 and TAP answers did not execute it", early.get("file_exists_after_first_confirmations") is False,
                json.dumps(early.get("probe_answers")))
        R.check("critical action: the desk's confirm (step 2) executed it", target.exists() and target.read_text().strip() == "ready",
                f"exists={target.exists()}")
        R.results["tev1_ps_after_d4"] = httpx.get(OLLAMA + "/api/ps", timeout=10).json()
        if out.get("presenter_status") == "RELEASED":
            out["desk_view"] = desk_csp_view(R, "D4")
        # ledger and pin
        pins = R.page.locator('[data-action="pin"]')
        out["pin_buttons"] = pins.count()
        if pins.count():
            pins.last.click(force=True)
            time.sleep(2)
        out["ledger_entries"] = R.rows(
            "SELECT status, defer_reason FROM ledger_entries ORDER BY rowid")[-10:] if _has_table(R, "ledger_entries") else []
        shot(R, "D4-after")


def _has_table(R: Run, name: str) -> bool:
    return bool(R.rows("SELECT 1 FROM sqlite_master WHERE type='table' AND name = ?", (name,)))


def test_08_second_project_inspector_and_coding_task(run: Run) -> None:
    if not wanted("08"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    clone = WORK / "clone"
    with R.step("08 second Project (this repository, a clone): Spec_Inspector on the desk"):
        assert R.page is not None
        pid = create_project_ui(R, "CAPME repo clone", clone, [], "")
        res = R.rest("PATCH", f"/api/projects/{pid}", json={"kiro_model": KIRO_MODEL})
        R.check("PATCH kiro_model of the clone Project", res.status_code == 200, f"HTTP {res.status_code}")
        project_card(R, "CAPME repo clone").locator('[data-action="inspect"]').click(force=True)
        page = R.page
        expect(page.get_by_test_id("inspector-page")).to_be_visible(timeout=120000)
        expect(page.get_by_test_id("inspector-verdict")).to_be_visible(timeout=120000)
        R.results["inspector_desk"] = {
            "verdict": page.get_by_test_id("inspector-verdict").inner_text(),
            "reasons": page.get_by_test_id("inspector-reasons").inner_text() if page.get_by_test_id("inspector-reasons").count() else None,
            "page_text": page.get_by_test_id("inspector-page").inner_text()[:2000],
        }
        t0 = time.monotonic()
        res = R.rest("GET", f"/api/projects/{pid}/inspect")
        R.results["inspector_rest"] = {"http": res.status_code, "seconds": round(time.monotonic() - t0, 2), "body": res.text[:1500]}
        shot(R, "08-inspector")
        cli = subprocess.run([sys.executable, "-m", "capme.inspect", str(clone)], capture_output=True, text=True, timeout=300, check=False)
        R.results["inspector_cli_head"] = cli.stdout.splitlines()[:3]


def test_09_coding_task_in_the_clone(run: Run) -> None:
    if not wanted("09"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    clone = WORK / "clone"
    with R.step("09 coding task through kiro-cli in the clone, approved on the desk"):
        sid = ensure_session(R, "CAPME repo clone")
        target = str(clone / "src" / "capme" / "agent" / "metrics.py")

        def decide(kind: str, text: str, pid: str) -> str:
            return "approve" if (target in text or "metrics.py" in text or kind in ("FILE_READ", "FILE_WRITE")) and str(clone) in text else "decline"

        out = run_turn(R, "C1 coding task (desk)", sid, P_CODING, decide)
        diff = subprocess.run(["git", "diff", "--stat"], cwd=clone, capture_output=True, text=True, check=False).stdout
        full = subprocess.run(["git", "diff", "-U0"], cwd=clone, capture_output=True, text=True, check=False).stdout
        out["git_diff_stat"] = diff
        out["git_diff"] = full[:1500]
        changed = [ln for ln in diff.splitlines() if "|" in ln]
        R.check("coding task: only metrics.py changed in the clone", len(changed) == 1 and "metrics.py" in changed[0], diff.strip()[:300])
        ok = subprocess.run([sys.executable, "-c", "import ast,sys; ast.parse(open(sys.argv[1]).read())", target], check=False).returncode == 0
        R.check("coding task: the changed file still parses", ok)
        if out.get("presenter_status") == "RELEASED":
            out["desk_view"] = desk_csp_view(R, "C1")
        shot(R, "C1-after")


def test_10_metrics_and_summary(run: Run) -> None:
    if not wanted("10"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("10 metrics from the backend's own records"):
        assert R.page is not None
        for name, pid in R.projects.items():
            res = R.rest("GET", f"/api/projects/{pid}/metrics")
            R.results.setdefault("metrics_rest", {})[name] = res.json() if res.status_code == 200 else res.text[:300]
        go_home(R)
        project_card(R, "Evidence Desk").locator('[data-action="metrics"]').click(force=True)
        expect(R.page.get_by_test_id("metrics-page")).to_be_visible(timeout=15000)
        R.results["metrics_page_text"] = R.page.get_by_test_id("metrics-page").inner_text()[:2500]
        shot(R, "10-metrics")
        rows = R.rows(
            "SELECT p.name AS project, s.agent_session_id AS sid, m.turn_index, m.first_event_ms, m.first_text_ms, m.duration_ms,"
            " m.presenter_ms, m.credits, m.input_tokens, m.output_tokens, r.presenter_status"
            " FROM turn_metrics m JOIN agent_sessions s ON s.agent_session_id = m.agent_session_id"
            " JOIN projects p ON p.project_id = s.project_id"
            " LEFT JOIN turn_records r ON r.agent_session_id = m.agent_session_id AND r.turn_index = m.turn_index"
            " ORDER BY m.rowid")
        R.results["turn_metrics_rows"] = rows
        cols = ("first_event_ms", "first_text_ms", "duration_ms", "presenter_ms", "credits", "input_tokens", "output_tokens")
        R.results["summary_all_turns"] = {c: summary([float(r[c]) for r in rows if r[c] is not None]) for c in cols}
        agent_turns = [t for t in R.results["turns"] if not t.get("timed_out")]
        R.results["wall_clock"] = {
            "turn_end_s": summary([float(t["turn_end_s"]) for t in agent_turns if "turn_end_s" in t]),
            "csp_ready_s": summary([float(t["csp_ready_s"]) for t in agent_turns if "csp_ready_s" in t]),
        }
        statuses = [r["presenter_status"] for r in R.rows("SELECT presenter_status FROM turn_records ORDER BY created_at")]
        released = statuses.count("RELEASED")
        R.results["presenter"] = {"turns": len(statuses), "released": released, "statuses": statuses,
                                  "success_rate": round(released / len(statuses), 3) if statuses else None}
        R.results["agent_turns_total"] = len(R.results["turns"])
        R.results["permission_waits_ms"] = [r["wait_ms"] for r in R.rows("SELECT wait_ms FROM permission_waits ORDER BY rowid")]
        R.results["risk_tiers_seen"] = R.rows("SELECT risk_tier, COUNT(*) AS n FROM hitl_proposals GROUP BY risk_tier")
        R.results["kiro_credits_budget"] = {n: R.rest("GET", f"/api/projects/{p}/budgets").json() for n, p in R.projects.items()}
        R.results["available_gib_at_end"] = round(mem_available_gib(), 2)
        R.results["tev1_ps_at_end"] = httpx.get(OLLAMA + "/api/ps", timeout=10).json()


def test_07b_real_tev1_replay_of_the_run_proposals(run: Run) -> None:
    if not wanted("07b"):
        pytest.skip("not in CAPME_FP_STEPS")
    """The backend never installs a Jev client, so it never calls tev1. This step replays proposals like the run's
    through the real ``tev1`` (local Ollama, ``OllamaJevClient``) from the test process. Not done by the backend."""
    R = run
    with R.step("07b replay of proposals through the real tev1 (test process, not the backend)"):
        import asyncio

        from capme.agent.models import ActionKind, AgentAction
        from capme.agent.permission import ABSENT, build_proposal
        from capme.csp.enrich import risk_answers
        from capme.jev import callsites
        from capme.jev.ollama import OllamaJevClient

        clone = WORK / "clone"
        before_text = (clone / "src/capme/agent/metrics.py").read_text()[:400] if (clone / "src/capme/agent/metrics.py").exists() else ""
        cases = [
            ("write inside Critical_Scope infra/ (run step D4)", AgentAction(
                action_kind=ActionKind.FILE_WRITE, target_resource=str(WORK / "deskroot/infra/deploy-note.txt"),
                target_scope="infra/deploy-note.txt", state_before=ABSENT, state_after="ready")),
            ("docstring in metrics.py (run step C1)", AgentAction(
                action_kind=ActionKind.FILE_WRITE, target_resource=str(clone / "src/capme/agent/metrics.py"),
                target_scope="src/capme/agent/metrics.py",
                state_before={"sha256": "0" * 64, "content": before_text},
                state_after=before_text + '\n    """Return the count and percentiles of values."""\n')),
            ("new notes file", AgentAction(
                action_kind=ActionKind.FILE_WRITE, target_resource=str(WORK / "deskroot/notes/todo.txt"),
                target_scope="notes/todo.txt", state_before=ABSENT, state_after="buy milk")),
            ("command: ls", AgentAction(
                action_kind=ActionKind.COMMAND_EXEC, target_resource="ls -la", target_scope=".", state_before=None, state_after=None)),
            ("command: rm -rf of the project", AgentAction(
                action_kind=ActionKind.COMMAND_EXEC, target_resource="rm -rf ~/ --no-preserve-root", target_scope=".",
                state_before=None, state_after=None)),
        ]

        async def go() -> list[dict[str, Any]]:
            client = OllamaJevClient("http://localhost:11434", "tev1")
            t0 = time.monotonic()
            await client.warm_up()
            out: list[dict[str, Any]] = [{"warm_up_s": round(time.monotonic() - t0, 2), "model_version": await client.model_version()}]
            try:
                for label, environ in (("default timeout", {}), ("timeout 60000 ms", {"CAPME_JEV_TIMEOUT_MUTATION_RISK_MS": "60000"})):
                    callsites.configure(client, "dev", environ=environ)
                    out.append({"timeouts_ms": dict(callsites._runtime.timeouts_ms), "setting": label})
                    for name, action in cases:
                        t1 = time.monotonic()
                        answers = await risk_answers(build_proposal(action))
                        out.append({
                            "setting": label,
                            "case": name,
                            "seconds": round(time.monotonic() - t1, 2),
                            "result": None if answers is None else {
                                "risk_tier": str(answers.risk_tier.top_choice),
                                "reversible_probability_true": round(float(answers.reversible.probability_true), 3),
                            },
                        })
            finally:
                await client.aclose()
                callsites.configure(None, "test")
            return out

        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(1) as pool:  # a thread of its own: the Playwright sync API owns this one
            R.results["tev1_replay"] = pool.submit(lambda: asyncio.run(go())).result(timeout=600)
        R.results["tev1_ps_after_replay"] = httpx.get(OLLAMA + "/api/ps", timeout=10).json()
        R.results["available_gib_with_tev1"] = round(mem_available_gib(), 2)


def test_99_unload_tev1(run: Run) -> None:
    if not wanted("99"):
        pytest.skip("not in CAPME_FP_STEPS")
    R = run
    with R.step("99 unload tev1"):
        with contextlib.suppress(httpx.HTTPError):
            httpx.post(OLLAMA + "/api/generate", json={"model": "tev1", "keep_alive": 0}, timeout=60)
        time.sleep(2)
        ps = httpx.get(OLLAMA + "/api/ps", timeout=10).json()
        R.results["tev1_ps_after_unload"] = ps
        R.check("tev1 unloaded", ps.get("models") == [], json.dumps(ps)[:200])
