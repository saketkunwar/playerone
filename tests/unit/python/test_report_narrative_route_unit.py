"""A report with a verified narrative, end to end through the route, and reopened without a model."""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from capme.agent.presenter_run import store_released_csp
from capme.memory.l3 import L3Store
from capme.memory.l4 import L4Store
from capme.sources.store import LocalFileSourceStore
from capme.views.narrative import NarrativeEngine
from capme.views.project_records import LazyReportStore, build_report_source
from capme.views.report import build_reports_router

from test_report_briefing_unit import PROJECT, _chunk, _lines, _seed, _tool_events


class Dynamic:
    """Answers with claims that cite the digest line of turn 1, whatever its number is."""

    def __init__(self) -> None:
        self.calls = 0

    async def complete_text(self, request: Any) -> str:
        self.calls += 1
        content = request.messages[0].content
        number = int(re.search(r"L(\d+): .*turn 1 of session", content).group(1))  # type: ignore[union-attr]
        return (
            '{"provenance_ledger":[{"span_id":"s1","line":%d}],"audit_claims":['
            '{"statement":"The command pytest -q ran.","cited_span_ids":["s1"],'
            '"fact_assertion":{"kind":"COMMAND_RAN","subject":"pytest -q"}},'
            '{"statement":"The turn ended END_TURN.","cited_span_ids":["s1"]},'
            '{"statement":"The release went to production.","cited_span_ids":["s1"]}]}' % number
        )


class Entail:
    async def span_entails_claim(self, state: Any) -> Any:
        props = state["propositions"]
        return {f"e_{i}_0": 0.9 if "END_TURN" in props[i] else 0.0 for i in range(len(props))}


class Env:
    def __init__(self, l3: L3Store, store: LocalFileSourceStore) -> None:
        self.l3, self.store = l3, store

    async def store_for(self, project_id: str) -> Any:
        return self.store

    async def save(self, csp: Any, project_id: str) -> None:
        await store_released_csp(self.l3)(csp, f"report:{project_id}", "DEEP_AUDIT_DESKTOP")


@pytest.fixture()
def seeded(tmp_path: Path) -> Path:
    """An L3 file with one project, one session and one stored turn. Built before the test's event loop starts."""
    db = tmp_path / "l3.db"
    _seed(db, _lines([_chunk("Running tests."), *_tool_events()]), created_ms=int(time.time() * 1000) - 5000)
    return db


@pytest.mark.asyncio
async def test_a_report_carries_the_checked_narrative_and_reopens_without_a_model(tmp_path: Path, seeded: Path) -> None:
    db = seeded
    l3 = await L3Store.open(db)
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        store = LocalFileSourceStore(PROJECT, tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        model = Dynamic()
        engine = NarrativeEngine(model, Env(l3, store), classifier_ready=lambda: True, entail=Entail())
        app = FastAPI()
        app.include_router(build_reports_router(
            build_report_source(db), store=LazyReportStore(db), provider=None, narrate=engine.narrate))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
            res = await client.post(
                f"/api/projects/{PROJECT}/reports",
                json={"client_id": "c", "window": "since_marker", "template_id": "catch_up"},
            )
            assert res.status_code == 200, res.text
            report = res.json()
            assert model.calls == 1
            data = report["data"]
            verified = data["narrative.verified"]["value"]["items"]
            checked = data["narrative.model_checked"]["value"]["items"]
            assert [i["text"] for i in verified] == ["The command pytest -q ran."]
            assert [i["text"] for i in checked] == ["The turn ended END_TURN."]
            assert data["narrative.contradicted"]["value"]["items"] == []
            summary = data["narrative.summary"]["value"]["items"][0]["text"]
            assert summary == "Checked against stored records. 2 kept, 1 statement removed."
            assert "The release went to production." not in str(data)  # the unsupported claim is not shown
            keys = [c["key"] for c in report["spec"]["root"]["children"]]
            assert "narrative" in keys
            # each item links to its claim in the stored CSP
            ref = verified[0]["ref"]
            assert ref["kind"] == "CSP" and ref["id"].endswith("#0")
            message_id = ref["id"].split("#")[0]
            stored = await l3.fetchone("SELECT csp_json FROM csp_history WHERE message_id = ?", (message_id,))
            assert stored is not None and "The command pytest -q ran." in stored[0]

            reopened = await client.get(f"/api/reports/{report['report_id']}")
            assert reopened.status_code == 200 and reopened.json()["data"] == report["data"]
            assert model.calls == 1  # reopening calls no model
    finally:
        await l3.close()
        await l4.close()


@pytest.mark.asyncio
async def test_without_a_model_the_report_says_so_and_still_generates(seeded: Path) -> None:
    db = seeded
    app = FastAPI()
    app.include_router(build_reports_router(
        build_report_source(db), store=LazyReportStore(db), provider=None,
        narrate=NarrativeEngine(None, None).narrate))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        res = await client.post(
            f"/api/projects/{PROJECT}/reports",
            json={"client_id": "c", "window": "since_marker", "template_id": "catch_up"},
        )
    assert res.status_code == 200, res.text
    items = res.json()["data"]["narrative.summary"]["value"]["items"]
    assert items[0]["text"] == "No narrative: no model is configured."


@pytest.mark.asyncio
async def test_a_claim_opens_through_the_audit_routes_to_the_bytes_of_its_line(tmp_path: Path, seeded: Path) -> None:
    from types import SimpleNamespace
    from uuid import UUID

    from capme.audit.rest import build_audit_router

    db = seeded
    l3 = await L3Store.open(db)
    l4 = await L4Store.open(tmp_path / "l4.db")
    try:
        store = LocalFileSourceStore(PROJECT, tmp_path / "snap", tmp_path / "l4.db", l4=l4, l3=l3)
        engine = NarrativeEngine(Dynamic(), Env(l3, store), classifier_ready=lambda: True, entail=Entail())
        reports = FastAPI()
        reports.include_router(build_reports_router(
            build_report_source(db), store=LazyReportStore(db), provider=None, narrate=engine.narrate))

        async def get(pid: UUID) -> Any:
            return SimpleNamespace(project_id=pid)

        async def projects() -> list[Any]:
            return [SimpleNamespace(project_id=UUID(PROJECT))]

        stack = SimpleNamespace(l3=l3, projects=SimpleNamespace(get=get, list=projects), sources_for=lambda p: store)
        audit_app = FastAPI()
        audit_app.include_router(build_audit_router(lambda: stack, tmp_path / "exports"))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=reports), base_url="http://t") as client:
            res = await client.post(
                f"/api/projects/{PROJECT}/reports",
                json={"client_id": "c", "window": "since_marker", "template_id": "catch_up"},
            )
        ref = res.json()["data"]["narrative.verified"]["value"]["items"][0]["ref"]
        message_id, index = ref["id"].split("#")
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=audit_app), base_url="http://t") as client:
            csp = (await client.get(f"/api/csp/{message_id}")).json()
            claim = csp["claims"][int(index)]
            assert claim["statement"] == "The command pytest -q ran."
            span = next(s for s in csp["spans"] if s["span_id"] == claim["cited_span_ids"][0])
            assert span["source_id"] is not None and "pytest -q" in span["text"]
            raw = await client.get(f"/api/sources/{span['source_id']}/bytes", params={"start": span["start"], "end": span["end"]})
            assert raw.status_code == 200 and raw.text == span["text"]
    finally:
        await l3.close()
        await l4.close()


@pytest.mark.asyncio
async def test_a_template_without_a_narrative_does_not_call_the_model(seeded: Path) -> None:
    db = seeded
    model = Dynamic()
    app = FastAPI()
    app.include_router(build_reports_router(
        build_report_source(db), store=LazyReportStore(db), provider=None,
        narrate=NarrativeEngine(model, None).narrate))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as client:
        for template in ("cost", "failures_and_fixes", "what_changed"):
            res = await client.post(
                f"/api/projects/{PROJECT}/reports",
                json={"client_id": "c", "window": "since_marker", "template_id": template},
            )
            assert res.status_code == 200, res.text
    assert model.calls == 0
