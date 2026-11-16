"""Task 34.2: the Android_App on the USB phone against a real backend and the fake ACP agent.

Marked ``phone``. It runs only with ``CAPME_PHONE_TEST=1`` and an adb device attached; the normal suite skips it.
Run it on its own, never together with other heavy jobs (memory budget):

    CAPME_PHONE_TEST=1 .venv/bin/pytest tests/unit/python/test_phone_agent_session.py -m phone -s

What it does, in order:

1. builds the debug app and the instrumentation APK (Gradle under a memory cap), unless
   ``CAPME_PHONE_SKIP_BUILD=1``, and installs both with ``adb install -r -t`` (Gradle's own install is refused by
   MIUI with INSTALL_FAILED_USER_RESTRICTED);
2. starts ``phone_backend.py`` bound to the Tailscale address with the trusted certificate, from
   ``CAPME_SECRETS_FILE`` (default ``~/.config/capme/secrets.env``);
3. connects a desktop-role probe over WSS (the desk's real frames: acks, ``agent.subscribe``), creates a Project
   through the REST call the desk uses, and keeps recording what the backend sends a desk;
4. runs ``AgentSessionPhoneTest`` with ``am instrument`` (the instrumentation taps: ``adb shell input`` is
   refused on this phone). The test joins a session, gets a MEDIUM permission request in GLANCEABLE_MOBILE,
   taps Approve, and checks PROMPT_HITL then AGENT_DONE through the app's cue log, with the Req 9.8 and 9.9 numbers;
5. checks from the probe side that the desk saw the MEDIUM request with TAP allowed, the END_TURN, and a
   ``desk.open`` for the same session and turn; and that the fake agent wrote the file only after the approval.

The bearer token is read from the secrets file into memory. It is passed to the phone as an instrumentation
argument and to the probe, and it is removed from every line this test prints. If the phone is locked or asleep,
the test fails at once and says what to do; it does not retry.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import ssl
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from uuid import uuid4

import httpx
import pytest
from websockets.sync.client import ClientConnection, connect

from capme.bridge.envelope import PROTOCOL_VERSION, Envelope, envelope_to_json
from capme.config import parse_secrets_file

REPO = Path(__file__).resolve().parents[3]
ANDROID = REPO / "src" / "android"
BACKEND_SCRIPT = REPO / "tests" / "unit" / "python" / "phone_backend.py"
HOME = Path.home()
ADB = HOME / "android" / "sdk" / "platform-tools" / "adb"
JAVA_HOME = HOME / "android" / "jdk-17.0.21+9"
ANDROID_HOME = HOME / "android" / "sdk"
SECRETS = Path(os.environ.get("CAPME_SECRETS_FILE") or HOME / ".config" / "capme" / "secrets.env")
BACKEND_URL = os.environ.get("CAPME_PHONE_BACKEND_URL", "https://pop-os.tailfe82f2.ts.net:8443")
APP_APK = ANDROID / "app" / "build" / "outputs" / "apk" / "debug" / "app-debug.apk"
TEST_APK = ANDROID / "app" / "build" / "outputs" / "apk" / "androidTest" / "debug" / "app-debug-androidTest.apk"
RUNNER = "ai.capme.android.test/androidx.test.runner.AndroidJUnitRunner"
TEST_CLASS = "com.example.capme.session.AgentSessionPhoneTest"
PROJECT_NAME = "phone-e2e"
PROMPT = "update a.txt"
MIN_AVAILABLE_KIB = 4 * 1024 * 1024

pytestmark = pytest.mark.phone


def _serial() -> str:
    if os.environ.get("CAPME_PHONE_TEST") != "1":
        pytest.skip("phone test: set CAPME_PHONE_TEST=1 to run it")
    if not ADB.is_file():
        pytest.skip(f"adb not found at {ADB}")
    out = subprocess.run([str(ADB), "devices"], capture_output=True, text=True, timeout=30, check=False).stdout
    devices = [line.split()[0] for line in out.splitlines()[1:] if line.strip().endswith("\tdevice")]
    wanted = os.environ.get("CAPME_PHONE_SERIAL")
    if wanted:
        if wanted not in devices:
            pytest.skip(f"adb device {wanted} is not attached")
        return wanted
    if not devices:
        pytest.skip("no adb device attached")
    return devices[0]


def _available_kib() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1])
    return 0


def _need_memory(job: str) -> None:
    free = _available_kib()
    assert free >= MIN_AVAILABLE_KIB, f"{job}: MemAvailable is {free // 1024} MiB, below 4096 MiB; free memory first"


class Redactor:
    def __init__(self, secret: str) -> None:
        self._secret = secret

    def __call__(self, text: str) -> str:
        return text.replace(self._secret, "***") if self._secret else text


@pytest.fixture(scope="module")
def token() -> str:
    # Skip before any fixture starts a backend (the normal suite must not start one).
    if os.environ.get("CAPME_PHONE_TEST") != "1":
        pytest.skip("phone test: set CAPME_PHONE_TEST=1 to run it")
    if not SECRETS.is_file():
        pytest.skip(f"secrets file {SECRETS} not found")
    value = parse_secrets_file(SECRETS).get("CAPME_BEARER_TOKEN", "")
    if not value:
        pytest.skip("CAPME_BEARER_TOKEN is not set in the secrets file")
    return value


@pytest.fixture(scope="module")
def scrub(token: str) -> Redactor:
    return Redactor(token)


@pytest.fixture(scope="module")
def serial() -> str:
    return _serial()


def adb(serial: str, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(ADB), "-s", serial, *args], capture_output=True, text=True, timeout=timeout, check=False)


def _phone_ready(serial: str) -> None:
    """Fail at once, with what the human must do, when the screen is off or locked."""
    power = adb(serial, "shell", "dumpsys", "power").stdout
    if "mWakefulness=Awake" not in power:
        pytest.fail("the phone screen is off: wake it, unlock it and leave it on the home screen, then run again")
    window = adb(serial, "shell", "dumpsys", "window").stdout
    if re.search(r"(isKeyguardShowing|mKeyguardShowing|showing)=true", "\n".join(
        line for line in window.splitlines() if "Keyguard" in line or "keyguard" in line
    )) or "mDreamingLockscreen=true" in window:
        pytest.fail("the phone is locked: unlock it and leave it on the home screen, then run again")


@pytest.fixture(scope="module")
def stay_awake(serial: str) -> Iterator[None]:
    """Keep the screen on while it is charging over USB; put the setting back afterwards."""
    before = adb(serial, "shell", "settings", "get", "global", "stay_on_while_plugged_in").stdout.strip()
    adb(serial, "shell", "svc", "power", "stayon", "usb")
    try:
        yield
    finally:
        if before == "0":  # the shell may not write this setting back; `svc power stayon false` is allowed
            adb(serial, "shell", "svc", "power", "stayon", "false")


@pytest.fixture(scope="module")
def apks() -> None:
    if os.environ.get("CAPME_PHONE_SKIP_BUILD") != "1":
        _need_memory("gradle build")
        for path in (JAVA_HOME, ANDROID_HOME):
            assert path.exists(), f"{path} is missing"
        env = {**os.environ, "JAVA_HOME": str(JAVA_HOME), "ANDROID_HOME": str(ANDROID_HOME)}
        cap = os.environ.get("CAPME_PHONE_GRADLE_CAP", "4G")
        cmd = ["systemd-run", "--user", "--scope", "-q", "-p", f"MemoryMax={cap}", "-p", "MemorySwapMax=0",
               "./gradlew", "--no-daemon", "-Dorg.gradle.workers.max=1", "assembleDebug", "assembleDebugAndroidTest"]
        done = subprocess.run(cmd, cwd=ANDROID, env=env, capture_output=True, text=True, timeout=1700, check=False)
        assert done.returncode != 137, "gradle was killed by the memory cap (exit 137)"
        assert done.returncode == 0, (done.stdout + done.stderr)[-3000:]
        subprocess.run([str(ANDROID / "gradlew"), "--stop"], cwd=ANDROID, env=env, capture_output=True, timeout=120, check=False)
    assert APP_APK.is_file() and TEST_APK.is_file(), "the APKs are not built"


@pytest.fixture(scope="module")
def installed(serial: str, apks: None) -> None:
    for apk in (APP_APK, TEST_APK):
        done = adb(serial, "install", "-r", "-t", str(apk), timeout=300)
        if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in done.stdout + done.stderr:
            pytest.fail(
                f"{apk.name}: the app on the phone is signed with another debug key (for example ~/.android/debug.keystore "
                "was regenerated). `adb uninstall ai.capme.android` removes it, and with it the stored connection and "
                "client id; then run again. The test does not uninstall by itself."
            )
        assert done.returncode == 0 and "Success" in done.stdout, f"install {apk.name}: {done.stdout}{done.stderr}"
    listed = adb(serial, "shell", "pm", "list", "instrumentation").stdout
    assert RUNNER.split("/")[0] in listed, listed
    pkg = adb(serial, "shell", "pm", "list", "packages", "ai.capme.android").stdout
    assert "package:ai.capme.android\n" in pkg + "\n"


class Backend:
    def __init__(self, proc: subprocess.Popen[bytes], workdir: Path) -> None:
        self.proc = proc
        self.workdir = workdir


@pytest.fixture()
def backend(tmp_path_factory: pytest.TempPathFactory, token: str) -> Iterator[Backend]:
    _need_memory("backend")
    work = tmp_path_factory.mktemp("phone_backend")
    log = (work / "backend.log").open("wb")
    env = {**os.environ, "CAPME_SECRETS_FILE": str(SECRETS)}
    cmd = ["systemd-run", "--user", "--scope", "-q", "-p", "MemoryMax=3G", "-p", "MemorySwapMax=0",
           sys.executable, str(BACKEND_SCRIPT), "--workdir", str(work)]
    proc = subprocess.Popen(cmd, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT)
    host = urlparse(BACKEND_URL).hostname
    assert host
    try:
        deadline = time.monotonic() + 60
        while True:
            assert proc.poll() is None, f"backend exited with {proc.returncode}: {(work / 'backend.log').read_text()[-1500:]}"
            try:
                httpx.get(f"{BACKEND_URL}/api/doctor", timeout=3, headers={"Authorization": f"Bearer {token}"})
                break
            except httpx.HTTPError:
                assert time.monotonic() < deadline, "backend did not answer in 60 s"
                time.sleep(0.5)
        yield Backend(proc, work)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()


def _frame(type_: str, payload: dict[str, Any]) -> str:
    return envelope_to_json(Envelope(v=PROTOCOL_VERSION, id=uuid4(), type=type_, ts=int(time.time() * 1000), payload=payload))


class WireClient:
    """A client connection that does what the desk (or the phone) does on the wire and records every message."""

    def __init__(self, token: str, client_type: str = "desktop") -> None:
        self.client_type = client_type
        self.client_id = str(uuid4())
        self.token = token
        self.messages: list[tuple[float, dict[str, Any]]] = []
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._ws: ClientConnection | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._ready = threading.Event()
        self.error: BaseException | None = None

    def start(self) -> None:
        self._thread.start()
        assert self._ready.wait(30), f"desk probe did not connect: {self.error!r}"
        assert self.error is None, repr(self.error)

    def _run(self) -> None:
        host = urlparse(BACKEND_URL)
        url = f"wss://{host.hostname}:{host.port}/ws?client_id={self.client_id}&client_type={self.client_type}"
        try:
            ws = connect(url, subprotocols=[f"capme.bearer.{self.token}"], ssl=ssl.create_default_context())  # type: ignore[list-item]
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
                    self.messages.append((time.monotonic(), msg))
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

    def of_type(self, type_: str) -> list[tuple[float, dict[str, Any]]]:
        with self._lock:
            return [(t, m) for t, m in self.messages if m["type"] == type_]

    def events(self, kind: str) -> list[tuple[float, dict[str, Any]]]:
        return [(t, m) for t, m in self.of_type("agent.event") if m["payload"]["event"]["kind"] == kind]

    def wait(self, what: str, found: Any, timeout: float = 20) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            result = found()
            if result:
                return result
            time.sleep(0.1)
        raise AssertionError(f"desk probe never saw {what} within {timeout} s (probe error: {self.error!r})")

    def create_project(self, root: Path) -> str:
        res = httpx.post(
            f"{BACKEND_URL}/api/projects",
            headers={"X-Capme-Client-Id": self.client_id, "Authorization": f"Bearer {self.token}"},
            json={"name": PROJECT_NAME, "root": str(root)},
            timeout=20,
        )
        assert res.status_code == 201, res.text
        return str(res.json()["project_id"])


def _status_lines(output: str) -> dict[str, str]:
    found: dict[str, str] = {}
    for m in re.finditer(r"^INSTRUMENTATION_STATUS: (capme_\w+)=(.*)$", output, re.MULTILINE):
        found[m.group(1)] = m.group(2)
    return found


def test_phone_approves_medium_request_hears_cues_and_opens_on_desk(
    serial: str, token: str, scrub: Redactor, stay_awake: None, installed: None, backend: Backend
) -> None:
    probe = WireClient(token)
    probe.start()
    t_start = time.monotonic()
    try:
        probe.create_project(backend.workdir / "root")
        probe.wait("the Project list", lambda: probe.of_type("project.list"))
        _phone_ready(serial)
        _need_memory("instrumentation run")

        adb(serial, "shell", "am", "force-stop", "ai.capme.android")
        pieces = ["am", "instrument", "-w", "-r", "-e", "class", TEST_CLASS,
                  "-e", "capme_address", BACKEND_URL, "-e", "capme_token", token,
                  "-e", "capme_project", PROJECT_NAME, "-e", "capme_prompt", PROMPT, RUNNER]
        t_run = time.monotonic()
        done = adb(serial, "shell", " ".join(shlex.quote(p) for p in pieces), timeout=300)
        run_s = time.monotonic() - t_run
        output = scrub(done.stdout + done.stderr)
        print(f"\n--- instrumentation output ({run_s:.1f} s) ---\n{output[-4000:]}")
        metrics = _status_lines(output)
        assert "FAILURES!!!" not in output and re.search(r"^OK \(1 test\)", output, re.MULTILINE), output[-3000:]

        # The desk side: the MEDIUM request with TAP allowed, the END_TURN, desk.open for the same session and turn.
        requests = probe.of_type("hitl.request")
        assert requests, "the desk never saw the permission request"
        request = requests[0][1]["payload"]
        assert "TAP" in request["allowed_surfaces"], request["allowed_surfaces"]
        session_id = request["agent_session_id"]
        turn_ends = [m["payload"]["event"] for _, m in probe.events("TURN_END")]
        assert any(e["payload"].get("stop_reason") == "END_TURN" for e in turn_ends), turn_ends
        opens = probe.wait("desk.open", lambda: probe.of_type("desk.open"), timeout=5)
        desk_open = opens[0][1]["payload"]
        assert desk_open["agent_session_id"] == session_id
        end_turn = [e for e in turn_ends if e["payload"].get("stop_reason") == "END_TURN"][-1]
        assert desk_open["turn_index"] == end_turn["turn_index"], (desk_open, end_turn["turn_index"])
        assert len(opens) == 1
        # The fake agent writes the file only when it got the approval.
        assert (backend.workdir / "root" / "a.txt").read_text() == "new line\n"
        results = {"instrumentation_s": round(run_s, 1), "total_s": round(time.monotonic() - t_start, 1),
                   "desk_open": {"turn_index": desk_open["turn_index"]}, **metrics}
        print("--- phone test results ---\n" + json.dumps(results, indent=2))
        out_path = os.environ.get("CAPME_PHONE_RESULTS")
        if out_path:
            Path(out_path).write_text(json.dumps(results, indent=2))
    finally:
        probe.stop()
        shutil.rmtree(backend.workdir / "home" / ".kiro", ignore_errors=True)


def test_backend_serves_the_phone_flow_without_the_phone(token: str, backend: Backend) -> None:
    """The backend half of the phone test, with a second wire client in place of the phone.

    Same messages the app sends (``SessionCommands``, ``AgentCommands``, ``DeskCommands``): start a session, prompt,
    get the MEDIUM request with TAP allowed, answer it with TAP, see END_TURN, ask to open on the desk. Needs
    ``CAPME_PHONE_TEST=1`` and the secrets file, but no phone.
    """
    if os.environ.get("CAPME_PHONE_TEST") != "1":
        pytest.skip("phone test: set CAPME_PHONE_TEST=1 to run it")
    desk = WireClient(token, "desktop")
    phone = WireClient(token, "android")
    desk.start()
    phone.start()
    try:
        project_id = desk.create_project(backend.workdir / "root")
        phone.wait("the Project list", lambda: [m for _, m in phone.of_type("project.list")
                                                if any(p["project_id"] == project_id for p in m["payload"]["projects"])])
        phone.send("agent.control", {"action": "start", "agent_session_id": None, "project_id": project_id,
                                     "backend": "KIRO_ACP", "mode": None})
        session = phone.wait("agent.session", lambda: phone.of_type("agent.session"))[0][1]["payload"]["session"]
        sid = session["agent_session_id"]
        phone.send("agent.prompt", {"agent_session_id": sid, "text": PROMPT, "input": "TEXT"})
        request = phone.wait("hitl.request", lambda: phone.of_type("hitl.request"))[0][1]["payload"]
        assert request["agent_session_id"] == sid
        assert request["allowed_surfaces"] == ["VOICE", "TAP", "DESKTOP_DIFF"], request["allowed_surfaces"]
        assert (backend.workdir / "root" / "a.txt").read_text() == "old line\n"
        phone.send("hitl.answer", {"proposal_id": request["proposal_id"], "decision": "APPROVE",
                                   "surface": "TAP", "confirmation_step": 1})
        ends = phone.wait("TURN_END", lambda: phone.events("TURN_END"))
        event = ends[0][1]["payload"]["event"]
        assert event["payload"]["stop_reason"] == "END_TURN", event
        assert (backend.workdir / "root" / "a.txt").read_text() == "new line\n"
        phone.send("desk.open.request", {"agent_session_id": sid, "turn_index": event["turn_index"]})
        opened = desk.wait("desk.open", lambda: desk.of_type("desk.open"))[0][1]["payload"]
        assert opened == {"agent_session_id": sid, "turn_index": event["turn_index"]}
        notice = phone.wait("notice DESK_OPENED", lambda: [m for _, m in phone.of_type("notice")
                                                          if m["payload"]["code"] == "DESK_OPENED"])
        assert notice
    finally:
        phone.stop()
        desk.stop()
