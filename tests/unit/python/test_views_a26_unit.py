from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from capme.views.catalog import build_session_catalog
from capme.views.registry import export_registry
from capme.views.routes import build_views_router
from capme.views.spec import export_schemas
from capme.views.validate import load_template, spec_or_default, validate_view_spec


def test_shipped_template_validates_and_route_serves_it(tmp_path: Path) -> None:
    template = load_template("session_summary")
    assert template is not None
    assert validate_view_spec(template, build_session_catalog({})).accepted
    app = FastAPI()
    app.include_router(build_views_router(lambda sid: {} if sid == "s1" else None))
    client = TestClient(app)
    body = client.get("/api/agent/sessions/s1/views/session_summary").json()
    assert len(body["data_sha256"]) == 64
    assert "session.checks" in body["data"]
    assert client.get("/api/agent/sessions/x/views/session_summary").status_code == 404
    assert client.get("/api/agent/sessions/s1/views/nope").status_code == 404


def test_rejected_spec_falls_back_to_default() -> None:
    spec, reason = spec_or_default({"bogus": 1}, build_session_catalog({}))
    assert reason and spec.template_id == "session_summary"


def test_exports(tmp_path: Path) -> None:
    assert len(export_schemas(tmp_path)) == 2
    assert export_registry(tmp_path / "component_registry.json").is_file()
