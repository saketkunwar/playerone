"""The Android client must stay thin: no CSP-building, validation or checker logic."""

from pathlib import Path

import pytest

SOURCES = Path(__file__).resolve().parent.parent / "android" / "app" / "src" / "main"

# Words that would show notebook logic leaking into the client.
FORBIDDEN = [
    "ProvenanceSpan",
    "AuditClaim",
    "EpistemicSummary",
    "VisualTopology",
    "ComparativeMatrix",
    "csp_builder",
    "build_csp",
    "validate",
    "checker",
    "tracer",
    "MULTI_HOP_INFERENCE",
    "CONFLICT_DETECTED",
]


def client_files() -> list[Path]:
    return sorted(p for p in SOURCES.rglob("*") if p.suffix in {".kt", ".xml"})


def test_client_sources_exist():
    assert any(p.suffix == ".kt" for p in client_files())


@pytest.mark.parametrize("path", client_files(), ids=lambda p: p.name)
def test_no_notebook_logic_in_client(path):
    text = path.read_text(encoding="utf-8")
    found = [word for word in FORBIDDEN if word.lower() in text.lower()]
    assert found == [], f"{path.name} mentions notebook logic: {found}"


def test_client_does_not_send_user_id():
    api = (SOURCES / "java" / "com" / "garagelab" / "notebook" / "ApiClient.kt").read_text(encoding="utf-8")
    assert "user_id" not in api
    assert "request_id" in api and "captured_at" in api


KOTLIN = SOURCES / "java" / "com" / "garagelab" / "notebook"


def source(name: str) -> str:
    return (KOTLIN / name).read_text(encoding="utf-8")


class TestNavigation:
    def test_the_timeline_screen_has_a_visible_back_button_that_closes_it(self):
        text = source("TimelineActivity.kt")
        assert '"< Back"' in text and "finish()" in text
        assert "contentDescription" in text  # readable by a screen reader

    def test_the_back_button_is_the_first_thing_in_the_bar(self):
        text = source("TimelineActivity.kt")
        assert text.index("addView(back)") < text.index("addView(titleView")


class TestProjects:
    def test_requests_carry_the_chosen_project(self):
        api = source("ApiClient.kt")
        assert '"project"' in api and "project=" in api
        for call in ("getRuns", "getDiff", "getCausal", "postSeed"):
            line = next(ln for ln in api.splitlines() if f"fun {call}" in ln)
            assert "profileQuery" in line, call

    def test_the_kind_of_project_is_sent_only_when_no_project_is_chosen(self):
        api = source("ApiClient.kt")
        assert '"profile"' in api and "profile=" in api
        assert api.index('put("project", chosen)') < api.index('put("profile", id)')

    def test_the_choice_is_stored_on_the_phone_and_chosen_from_the_servers_list(self):
        assert "project_id" in source("Prefs.kt") and "project_name" in source("Prefs.kt")
        main = source("MainActivity.kt")
        assert "getProjects()" in main and "Spinner" in main and "saveProject" in main

    def test_a_new_project_is_made_by_the_server_from_a_name_and_a_kind(self):
        main, api = source("MainActivity.kt"), source("ApiClient.kt")
        assert "New project" in main and "postProject(name, kind)" in main
        assert 'call("POST", "/projects"' in api

    def test_switching_project_drops_the_pending_question(self):
        main = source("MainActivity.kt")
        start = main.index("private fun chooseProject")
        body = main[start : main.index("\n    }\n", start)]
        assert "pendingClarifyRun = null" in body and "currentRun = null" in body

    def test_nothing_is_sent_until_a_project_is_chosen(self):
        main = source("MainActivity.kt")
        assert main.index("Pick or start a project first") < main.index("api.postNarration(text)")

    def test_the_timeline_asks_about_the_chosen_project(self):
        assert "Prefs.projectId(this)" in source("TimelineActivity.kt")


class TestAnswers:
    def test_a_question_only_reply_stores_no_run_on_the_phone(self):
        main = source("MainActivity.kt")
        assert '"answer"' in main and "if (!isAnswer) currentRun" in main

    def test_the_servers_spoken_form_is_shown_and_spoken_as_it_is(self):
        main = source("MainActivity.kt")
        assert '"spoken"' in main and "speaker.speak(it)" in main


class TestNoNullText:
    """org.json's optString turns a JSON null into the four letters "null". That once made every reply
    look like a clarifying question."""

    def test_fields_the_server_may_send_as_null_are_read_null_safely(self):
        main = source("MainActivity.kt")
        for field in ("clarifying_question", "earcon", "answer", "bluf_headline"):
            assert f'optString("{field}")' not in main, field
            assert f'textOrEmpty("{field}")' in main, field
        assert "isNull(name)" in main


class TestWaitingForTheModel:
    def test_the_read_timeout_is_long_enough_for_a_model_call(self):
        import re

        seconds = int(re.search(r"readTimeout = (\d[\d_]*)", source("ApiClient.kt")).group(1).replace("_", "")) / 1000
        assert seconds >= 45


class TestViewRenderer:
    def test_it_draws_the_shapes_the_server_sends(self):
        text = source("ViewRenderer.kt")
        for shape in ("metric_tiles", "timeline", "table", "graph"):
            assert f'"{shape}"' in text

    def test_an_unknown_component_falls_back_to_something_visible(self):
        text = source("ViewRenderer.kt")
        assert "byShape" in text and "else ->" in text

    def test_the_timeline_falls_back_to_a_text_list_without_a_view_document(self):
        text = source("TimelineActivity.kt")
        assert "textList(runs)" in text and 'optJSONObject("view")' in text

    def test_it_reads_only_what_the_server_sent(self):
        text = source("ViewRenderer.kt")
        assert "optJSONObject" in text and "HttpURLConnection" not in text


class TestServerContract:
    """The renderer and the server's view templates must agree."""

    CONTAINERS = {"stack", "section", "grid"}

    def test_every_component_in_the_templates_is_one_the_phone_can_draw(self):
        import json

        from notebook import views

        renderer = source("ViewRenderer.kt")
        used = set()
        for name in ("notebook_timeline", "notebook_diff"):
            spec = json.loads((views.TEMPLATE_DIR / f"{name}.json").read_text())
            stack = [spec["root"]]
            while stack:
                node = stack.pop()
                used.add(node["kind"])
                stack.extend(node.get("children", []))
        unknown = {k for k in used - self.CONTAINERS if f'"{k}"' not in renderer}
        assert unknown == set(), f"the phone cannot draw: {sorted(unknown)}"

    def test_the_data_keys_the_renderer_reads_are_the_ones_the_server_writes(self):
        from notebook import views
        from tests.test_views import RUNS

        document = views.timeline_document(RUNS).model_dump(mode="json", by_alias=True)
        renderer = source("ViewRenderer.kt")
        assert {"spec", "data"} <= set(document)
        for key in ("spec", "root", "data", "value", "tiles", "items", "columns", "rows", "cells", "nodes"):
            assert f'"{key}"' in renderer, key
        value = document["data"]["notebook.runs"]["value"]
        assert {"columns", "rows"} <= set(value) and {"key", "label", "type"} <= set(value["columns"][0])
        assert "cells" in value["rows"][0]
        assert {"label", "value"} <= set(document["data"]["notebook.summary"]["value"]["tiles"][0])
        assert {"at", "kind", "text"} <= set(document["data"]["notebook.timeline"]["value"]["items"][0])
        assert {"id", "label"} <= set(document["data"]["notebook.graph"]["value"]["nodes"][0])

    def test_the_server_sends_a_status_the_renderer_colours(self):
        from notebook import views
        from tests.test_views import RUNS

        document = views.timeline_document(RUNS).model_dump(mode="json", by_alias=True)
        statuses = {row["cells"]["status"] for row in document["data"]["notebook.runs"]["value"]["rows"]}
        renderer = source("ViewRenderer.kt")
        assert statuses <= {"ok", "warn", "fail"} and all(f'"{s}"' in renderer for s in statuses)
        kinds = {item["kind"] for item in document["data"]["notebook.timeline"]["value"]["items"]}
        assert "conflict" in kinds and '"conflict"' in renderer
