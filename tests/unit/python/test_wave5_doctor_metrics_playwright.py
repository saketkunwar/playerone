"""Wave 5, task 32 (A22): the Doctor page and the Metrics page, in a real browser on the real backend.

One session runs a turn against the fake ACP agent and answers its approval request, so the backend
stores a ``turn_metrics`` row and a permission wait. The test then opens the Metrics page from the
project home and the Doctor page from the navigation bar, and checks both against ``GET /api/metrics``
data and ``GET /api/doctor`` read over HTTP. Screenshots go to ``.agents/tasks/wave5/screens/``.

The Doctor run is real: its checks hit this machine (kiro-cli is the fake agent, the Muse key is a
throwaway file, the Model API address is a closed local port). No secret value may appear in the page
or in the REST answer.
"""
from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from capme.app import build_app
from capme.config import AgentSection, FrontendConfig, MuseSection, Settings

from test_presenter_run_unit import FakeProvider
from test_wave4_wiring_playwright import (  # noqa: F401  (fixtures and helpers)
    FAKE,
    SCENARIO,
    TOKEN,
    Server,
    _free_port,
    browser,
    dist,
)

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SCREENS = REPO / ".agents" / "tasks" / "wave5" / "screens"
MUSE_SECRET = "wave5-muse-secret-" + "k" * 24
CHECK_NAMES = [
    "kiro-cli", "kiro-cli login", "ACP initialize", "Muse key", "Model API", "Ollama and tev1",
    "Memory", "Disk", "systemd user scope", "Bind address and token", "Project paths",
]


@pytest.fixture(scope="module")
def server5(tmp_path_factory: pytest.TempPathFactory, dist: Path) -> Iterator[Server]:  # noqa: F811
    import uvicorn

    if shutil.which("openssl") is None:
        pytest.skip("openssl not installed")
    tmp = tmp_path_factory.mktemp("wave5_server")
    cert, key = tmp / "c.pem", tmp / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", str(key),
         "-out", str(cert), "-days", "1", "-subj", "/CN=127.0.0.1",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )
    scenario = tmp / "scenario.json"
    scenario.write_text(json.dumps(SCENARIO))
    kiro = tmp / "kiro"
    kiro.write_text(f"#!/bin/sh\nexec {sys.executable} {FAKE} {scenario}\n")
    kiro.chmod(0o755)
    auth = tmp / "muse_auth.json"
    auth.write_text(json.dumps({"providers": {"meta": {"api_key": MUSE_SECRET}}}))
    auth.chmod(0o600)
    root = tmp / "root"
    root.mkdir()

    async def classifier_unavailable(_p: Any) -> None:
        return None

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("HOME", str(tmp / "home"))
        mp.delenv("MODEL_API_KEY", raising=False)
        mp.setattr("capme.csp.enrich.risk_answers", classifier_unavailable)
        mp.setattr("capme.agent.stack.risk_answers", classifier_unavailable)
        parts = build_app(
            Settings(bearer_token=SecretStr(TOKEN)),
            l3_path=tmp / "data" / "capme_l3.db",
            tick_interval_s=None,
            provider=FakeProvider(),  # type: ignore[arg-type]
            static_dir=dist,
            agent_enabled=True,
            frontend=FrontendConfig(
                agent=AgentSection(kiro_bin=str(kiro)),
                muse=MuseSection(auth_file=str(auth), base_url="https://127.0.0.1:1"),
            ),
        )
        port = _free_port()
        uv = uvicorn.Server(
            uvicorn.Config(parts.asgi, host="127.0.0.1", port=port, ssl_certfile=str(cert),
                           ssl_keyfile=str(key), log_level="error")
        )
        thread = threading.Thread(target=uv.run, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if uv.started:
                    break
                time.sleep(0.05)
            assert uv.started
            yield Server(parts, port, tmp, root)
        finally:
            uv.should_exit = True
            thread.join(timeout=10)


def _shot(page: Page, name: str) -> None:
    SCREENS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SCREENS / f"{name}.png"), full_page=True)


def _get(server: Server, path: str, token: str | None = TOKEN) -> tuple[int, str]:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    request = urllib.request.Request(f"{server.base}{path}")
    if token is not None:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, context=ctx, timeout=60) as response:
            return int(response.status), response.read().decode()
    except urllib.error.HTTPError as exc:
        return int(exc.code), exc.read().decode()


def test_doctor_and_metrics_pages(browser: Browser, server5: Server) -> None:  # noqa: F811
    server = server5
    assert _get(server, "/api/doctor", token=None)[0] == 401  # behind the bearer token

    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        expect(page.get_by_test_id("project-home")).to_be_visible(timeout=10000)

        # --- a Project, a session, one turn with one answered approval
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("demo")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_role("button", name="Save").click()
        row = page.locator("[data-project-id]")
        expect(row).to_have_count(1, timeout=10000)
        project_id = row.get_attribute("data-project-id")
        assert project_id

        # no turn yet: the Metrics page is reachable and says so
        row.locator('[data-action="metrics"]').click()
        expect(page.get_by_test_id("metrics-page")).to_be_visible(timeout=10000)
        expect(page.get_by_test_id("metrics-empty")).to_be_visible()
        _shot(page, "32_metrics_empty")
        page.locator('[data-nav="home"]').click()

        page.locator('[data-action="start-session"]').click()
        expect(page.get_by_test_id("session-view")).to_be_visible(timeout=20000)
        page.get_by_label("Prompt").fill("write a.txt")
        page.get_by_role("button", name="Send prompt").click()
        card = page.get_by_test_id("approval-card")
        expect(card).to_be_visible(timeout=15000)
        (server.root / "a.txt").write_text("hi\n")
        confirm = card.locator('[data-action="confirm"]')
        expect(confirm).to_be_enabled(timeout=6000)
        confirm.click()
        expect(page.get_by_test_id("timeline")).to_contain_text("The file is written.", timeout=15000)
        expect(page.get_by_test_id("status-label")).to_have_text("Idle", timeout=15000)

        # the metrics are stored when the turn closes
        data: dict[str, Any] = {}
        for _ in range(100):
            status, body = _get(server, f"/api/projects/{project_id}/metrics")
            assert status == 200, body
            data = json.loads(body)
            if data["backends"].get("KIRO_ACP", {}).get("turns") == 1:
                break
            time.sleep(0.2)
        kiro = data["backends"]["KIRO_ACP"]["metrics"]
        assert data["window"] == 100
        assert kiro["duration_ms"]["count"] == 1 and kiro["duration_ms"]["p50"] > 0
        assert kiro["first_event_ms"]["count"] == 1
        assert kiro["first_text_ms"]["count"] == 1
        assert kiro["permission_wait_ms"]["count"] == 1 and kiro["permission_wait_ms"]["p95"] > 0

        # --- Metrics page, from the project home
        page.locator('[data-nav="home"]').click()
        page.locator('[data-action="metrics"]').click()
        metrics = page.get_by_test_id("metrics-page")
        expect(metrics).to_be_visible(timeout=10000)
        section = metrics.locator('[data-backend="KIRO_ACP"]')
        expect(section).to_be_visible(timeout=10000)
        duration = section.locator('[data-metric="duration_ms"]')
        expect(duration.locator('[data-col="p50"]')).to_have_text(f"{kiro['duration_ms']['p50']:g} ms")
        expect(duration.locator('[data-col="p95"]')).to_have_text(f"{kiro['duration_ms']['p95']:g} ms")
        wait = section.locator('[data-metric="permission_wait_ms"]')
        expect(wait.locator('[data-col="p50"]')).to_have_text(f"{kiro['permission_wait_ms']['p50']:g} ms")
        expect(section.locator('[data-metric="presenter_ms"] [data-col="p50"]')).to_be_visible()
        _shot(page, "32_metrics_page")

        # --- Doctor page, from the navigation bar
        page.locator('[data-nav="doctor"]').click()
        doctor = page.get_by_test_id("doctor-page")
        expect(doctor).to_be_visible(timeout=120000)
        items = doctor.locator("li[data-check]")
        expect(items).to_have_count(len(CHECK_NAMES))
        shown = [items.nth(i).get_attribute("data-check") for i in range(len(CHECK_NAMES))]
        assert shown == CHECK_NAMES
        by_name = {n: items.nth(i).get_attribute("data-status") for i, n in enumerate(CHECK_NAMES)}
        assert by_name["ACP initialize"] == "PASS"  # the fake agent answers initialize
        assert by_name["Muse key"] == "PASS"
        assert by_name["Model API"] == "FAIL"  # nothing listens on the configured address
        assert by_name["Project paths"] == "PASS"
        assert by_name["Bind address and token"] == "FAIL"  # this test server has no TLS settings
        expect(doctor.locator('li[data-check="Model API"] [data-testid="doctor-fix"]')).to_be_visible()
        _shot(page, "32_doctor_page")
        assert MUSE_SECRET not in page.content() and TOKEN not in doctor.inner_text()

        # --- the REST answer: same checks, no secret value
        status, body = _get(server, "/api/doctor")
        assert status == 200
        report = json.loads(body)
        assert [c["name"] for c in report["checks"]] == CHECK_NAMES
        assert all(c["status"] in ("PASS", "FAIL") for c in report["checks"])
        assert MUSE_SECRET not in body and TOKEN not in body

        # moving straight from one data page to another shows the new page (no stale state)
        page.locator('[data-nav="home"]').click()
        page.locator('[data-action="metrics"]').click()
        expect(page.get_by_test_id("metrics-page")).to_be_visible(timeout=10000)
        page.locator('[data-nav="doctor"]').click()
        expect(page.get_by_test_id("doctor-page")).to_be_visible(timeout=120000)
        assert errors == []
    finally:
        ctx.close()
