"""Wave 5, task 31.2 (A18, Req 21.6): the Spec_Inspector panel on the project home, in a real browser.

The Project_Root holds two specs and a v2 gate file. Spec ``demo`` is a Tier 2 task with its (a), (b) and
(c) subtasks all ticked; only the (b) task has a gate entry, so the parent and the (a) and (c) tasks must
not be reported as missing a gate. Spec ``other`` has a ticked Tier 2 task with no gate entry, so the
verdict is NOT READY with exactly that one reason. The panel is checked against ``GET /api/projects/{id}/inspect``.
Screenshots go to ``.agents/tasks/wave5/screens/``.
"""
from __future__ import annotations

import json
import ssl
import urllib.request
from pathlib import Path
from typing import Any

import pytest

from test_wave4_wiring_playwright import TOKEN, Server, browser, dist  # noqa: F401  (fixtures)
from test_wave5_doctor_metrics_playwright import server5  # noqa: F401  (fixture)

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import Browser, Page, expect  # noqa: E402

REPO = Path(__file__).resolve().parents[3]
SCREENS = REPO / ".agents" / "tasks" / "wave5" / "screens"

DEMO = """# Demo

### Wave A

- [x] 1. Parent
  - _Tier: 2_

  - [x] 1.1 (a) Write locked tests
    - _Tier: 2_
    - _Tags: locked-tests_

  - [x] 1.2 (b) Implement
    - _Tier: 2_

  - [x] 1.3 (c) Write vanilla tests
    - _Tier: 2_
    - _Tags: vanilla-tests_

### Wave B

> ON HOLD until later

- [ ] 2. Later
  - _Tier: 1_
"""
OTHER = """### Only

- [x] 3. Ticked without a gate
  - _Tier: 2_
"""


def _get(base: str, path: str) -> dict[str, Any]:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(f"{base}{path}", headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(req, context=ctx, timeout=60) as r:
        out = json.loads(r.read().decode())
    assert isinstance(out, dict)
    return out


def _shot(page: Page, name: str) -> None:
    SCREENS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SCREENS / f"{name}.png"), full_page=True)


def test_inspector_panel(browser: Browser, server5: Server) -> None:  # noqa: F811
    server = server5
    for spec, text in (("demo", DEMO), ("other", OTHER)):
        d = server.root / ".kiro" / "specs" / spec
        d.mkdir(parents=True, exist_ok=True)
        (d / "tasks.md").write_text(text)
    v = server.root / "verification"
    v.mkdir(exist_ok=True)
    (v / "gate_status.json").write_text(
        json.dumps({"version": 2, "tasks": {"demo/1.2": {"status": "PASSED"}}})
    )

    ctx = browser.new_context(ignore_https_errors=True, viewport={"width": 1280, "height": 900})
    page = ctx.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    try:
        page.goto(f"{server.base}/#token={TOKEN}")
        expect(page.get_by_test_id("status")).to_have_text("Connected", timeout=15000)
        page.locator('[data-action="create-project"]').click()
        editor = page.get_by_test_id("project-editor")
        editor.get_by_label("Name", exact=True).fill("specs")
        editor.get_by_label("Root folder").fill(str(server.root))
        editor.get_by_role("button", name="Save").click()
        row = page.locator("[data-project-id]")
        expect(row).to_have_count(1, timeout=10000)
        project_id = row.get_attribute("data-project-id")
        assert project_id

        row.locator('[data-action="inspect"]').click()
        panel = page.get_by_test_id("inspector-page")
        expect(panel).to_be_visible(timeout=10000)
        expect(page.get_by_test_id("inspector-verdict")).to_have_text("NOT READY")
        reasons = page.get_by_test_id("inspector-reasons").locator("li")
        expect(reasons).to_have_count(1)
        expect(reasons.first).to_contain_text("other task 3")
        expect(reasons.first).to_contain_text("missing")
        expect(panel.locator('[data-spec="demo"]')).to_contain_text("4 done, 1 open")
        expect(panel.locator('[data-spec="demo"] [data-section="Wave B"]')).to_contain_text("[ON HOLD]")
        expect(page.get_by_test_id("inspector-gates")).to_contain_text("PASSED 1")
        expect(page.get_by_test_id("inspector-registry")).to_have_text("Tier_Registry: absent")
        _shot(page, "31_2_inspector_panel")

        body = _get(server.base, f"/api/projects/{project_id}/inspect")
        assert body["verdict"] == "NOT READY"
        assert body["reasons"] == [r for r in body["reasons"] if "other task 3" in r] and len(body["reasons"]) == 1
        assert body["specs"]["demo"]["done"] == 4
        text = panel.inner_text()
        assert "4 done" in text and "1 open" in text

        page.locator('[data-nav="home"]').click()
        expect(page.get_by_test_id("project-home")).to_be_visible()
        assert errors == []
    finally:
        ctx.close()
