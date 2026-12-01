"""Notebook views through the engine's view system, and the multi-run comparative matrix."""

from __future__ import annotations

import copy
import json

import pytest
from capme.views.spec import ViewDocument
from capme.views.validate import validate_view_spec

from notebook import service, views
from notebook.csp_validator import validate_csp_wrapper
from notebook.storage import StoredRun
from tests.test_engine_reasoning import DEMO, DEMO_CSPS, DEMO_TEXTS


def stored(number: int) -> StoredRun:
    return StoredRun(
        user_id="default", run_number=number, request_id=f"r{number}", captured_at="2026-11-27T10:00:00+00:00",
        narration_text=DEMO[number - 1], csp=DEMO_CSPS[number - 1],
    )


RUNS = [stored(n) for n in range(1, 12)]


class TestTemplates:
    def test_templates_pass_the_engines_view_validator(self):
        assert validate_view_spec(
            json.loads((views.TEMPLATE_DIR / "notebook_timeline.json").read_text()), views.TIMELINE_SCOPE).accepted
        assert validate_view_spec(
            json.loads((views.TEMPLATE_DIR / "notebook_diff.json").read_text()), views.DIFF_SCOPE).accepted

    def test_the_engine_rejects_a_component_that_cannot_show_its_data(self):
        spec = json.loads((views.TEMPLATE_DIR / "notebook_timeline.json").read_text())
        broken = copy.deepcopy(spec)
        broken["root"]["children"][2]["bind"] = "notebook.timeline"  # a table cannot show a timeline
        result = validate_view_spec(broken, views.TIMELINE_SCOPE)
        assert not result.accepted and "does not accept shape" in (result.reason or "")

    def test_the_engine_rejects_a_bind_that_does_not_exist(self):
        spec = json.loads((views.TEMPLATE_DIR / "notebook_timeline.json").read_text())
        spec["root"]["children"][0]["bind"] = "notebook.nothing"
        assert not validate_view_spec(spec, views.TIMELINE_SCOPE).accepted


class TestTimelineDocument:
    def test_it_is_a_valid_engine_view_document(self):
        document = views.timeline_document(RUNS)
        again = ViewDocument.model_validate(document.model_dump(mode="json", by_alias=True))
        assert again.data_sha256 == document.data_sha256

    def test_it_lists_every_run_with_conflicts_marked(self):
        document = views.timeline_document(RUNS)
        table = document.data["notebook.runs"].value
        statuses = {row.cells["run"]: row.cells["status"] for row in table.rows}
        assert [n for n, s in statuses.items() if s == "warn"] == [7, 8, 10, 11]
        assert len(table.rows) == 11

    def test_summary_tiles_count_runs_and_conflicts(self):
        tiles = {t.label: t for t in views.timeline_document(RUNS).data["notebook.summary"].value.tiles}
        assert tiles["Runs"].value == 11
        assert tiles["Conflicts"].value == 4 and tiles["Conflicts"].status == "warn"
        assert tiles["Latest output voltage"].value == "5"

    def test_the_graph_chains_the_runs_in_order(self):
        graph = views.timeline_document(RUNS).data["notebook.graph"].value
        assert [(e.from_, e.to) for e in graph.edges][:2] == [("run:1", "run:2"), ("run:2", "run:3")]
        assert len(graph.nodes) == 11

    def test_the_hash_changes_when_the_data_changes(self):
        assert views.timeline_document(RUNS).data_sha256 != views.timeline_document(RUNS[:5]).data_sha256

    def test_no_runs_is_fine(self):
        document = views.timeline_document([])
        assert document.data["notebook.runs"].value.rows == []


class TestDiffAndMatrix:
    def test_diff_response_carries_a_view_and_a_matrix(self):
        body = service.diff_runs("default", stored(2), stored(3))
        assert body["view"]["spec"]["template_id"] == "notebook_diff"
        rows = body["view"]["data"]["notebook.diff"]["value"]["rows"]
        what = {r["cells"]["attribute"]: r["cells"] for r in rows}
        assert what["R1"]["a"] == "4700" and what["R1"]["b"] == "2200"
        assert what["Output voltage"]["delta"] == pytest.approx(0.2)

    def test_the_matrix_compares_two_runs_with_cited_cells(self):
        body = service.diff_runs("default", stored(2), stored(3))
        matrix = body["matrix"]
        assert [e["entity_id"] for e in matrix["entities"]] == ["run:2", "run:3"]
        cells = {(c["entity_id"], c["attribute_id"]): c for c in matrix["cells"]}
        assert cells[("run:3", "voltage_v")]["value"] == 5.4
        assert cells[("run:3", "voltage_v")]["provenance_span_ids"] == ["run:3:meas:0"]
        assert {a["unit"] for a in matrix["attributes"]} == {"Ω", "V"}

    def test_matrix_is_a_valid_engine_model(self):
        from capme.csp.models import ComparativeMatrix

        matrix = views.comparison_matrix(stored(2), stored(3))
        assert ComparativeMatrix.model_validate(matrix.model_dump(mode="json")) == matrix

    def test_a_run_with_nothing_to_compare_gives_no_matrix(self):
        assert views.comparison_matrix(stored(8), stored(8)) is None


def test_stored_runs_still_validate_with_their_narrations():
    for run in RUNS:
        earlier = {n: t for n, t in DEMO_TEXTS.items() if n != run.run_number}
        assert validate_csp_wrapper(run.csp, run.narration_text, run.run_number, earlier)
