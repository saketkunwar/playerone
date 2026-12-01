"""The audit page shows what the model proposed and what the verifier did with it."""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from fastapi.testclient import TestClient

from notebook import auth
from notebook.llm import client as c
from notebook.llm.fallback import Proposer
from notebook.server import create_app
from notebook.web import session

TOKEN = "test-token-0123456789abcdef"
FORM = {"content-type": "application/x-www-form-urlencoded"}
TEXT = "Run 1: Rough cut the head block and it came out at 640 grams."


class Fake:
    def __init__(self, text: str) -> None:
        self.text = text

    async def complete(self, system: str, user: str) -> c.Reply:
        return c.Reply(self.text, 701, 633, 4.6, True, "fake-model")


def serve(tmp_path: Any, monkeypatch: pytest.MonkeyPatch, reply: dict[str, Any] | None) -> TestClient:
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "profiles"))
    proposer = None if reply is None else Proposer(c.Settings(enabled=True, price_in=2.0, price_out=10.0), Fake(json.dumps(reply)))  # type: ignore[arg-type]
    client = TestClient(create_app(tmp_path / "n.sqlite3", proposer=proposer), follow_redirects=False)
    client.__enter__()
    response = client.post("/admin/login", content=f"token={TOKEN}", headers=FORM)
    client.cookies.clear()
    client.cookies.set(session.COOKIE, response.cookies[session.COOKIE], path="/admin")
    return client


def post_run(client: TestClient, text: str = TEXT) -> None:
    body = {"text": text, "request_id": "r1", "captured_at": "2026-01-01T00:00:00Z", "profile": "joinery"}
    assert client.post("/narrations", json=body).status_code == 201


def test_the_run_page_lists_accepted_and_refused_proposals(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    items = [
        {"kind": "measurement", "variable": "weight_g", "new": 640, "quote": "came out at 640 grams"},
        {"kind": "measurement", "variable": "weight_g", "new": 999, "quote": "<script>alert(1)</script>"},
    ]
    client = serve(tmp_path, monkeypatch, {"items": items})
    try:
        post_run(client)
        page = client.get("/admin/runs/joinery/1").text
    finally:
        client.__exit__(None, None, None)
    assert "Model proposals and the verifier" in page
    assert "fake-model" in page and "701 / 633" in page and "answered from the saved cache" in page
    assert "$0.00773" in page  # 701 tokens at 2 and 633 at 10 per million
    assert "accepted" in page and "refused: quote_not_verbatim" in page
    assert "it came out at 640 grams" in page, "the text sent to the model is shown"
    assert "from the model" in page
    assert "<script>alert(1)</script>" not in page and "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    assert re.search(r'href="#span-run:1:meas:0"', page)


def test_a_run_the_model_was_not_asked_about_has_the_page_it_always_had(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client = serve(tmp_path, monkeypatch, None)
    try:
        post_run(client, "Run 1: Sanded with 80 grit, smoothness is 3.")
        page = client.get("/admin/runs/joinery/1").text
    finally:
        client.__exit__(None, None, None)
    assert "Model proposals" not in page and "from the model" not in page


def test_the_page_says_when_the_model_could_not_be_used(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(auth.TOKEN_ENV, TOKEN)
    monkeypatch.setenv("NOTEBOOK_PROFILES_DIR", str(tmp_path / "profiles"))

    class Down:
        async def complete(self, system: str, user: str) -> c.Reply:
            raise c.LLMUnavailable("timeout")

    proposer = Proposer(c.Settings(enabled=True), Down())  # type: ignore[arg-type]
    with TestClient(create_app(tmp_path / "n.sqlite3", proposer=proposer), follow_redirects=False) as client:
        response = client.post("/admin/login", content=f"token={TOKEN}", headers=FORM)
        client.cookies.clear()
        client.cookies.set(session.COOKIE, response.cookies[session.COOKIE], path="/admin")
        post_run(client)
        page = client.get("/admin/runs/joinery/1").text
    assert "not used for this run (timeout)" in page and "no answer was received" in page
    assert "Tokens in/out: / " not in page


def test_a_run_with_nothing_left_for_the_model_says_so_quietly(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    client = serve(tmp_path, monkeypatch, {"items": []})
    try:
        post_run(client, "Run 1: Sanded with 80 grit, smoothness is 3.")
        page = client.get("/admin/runs/joinery/1").text
    finally:
        client.__exit__(None, None, None)
    assert "The model was not asked: the rules read every part of this run" in page
    assert "was not used for this run" not in page and "Tokens in/out" not in page and "proposed nothing" not in page
