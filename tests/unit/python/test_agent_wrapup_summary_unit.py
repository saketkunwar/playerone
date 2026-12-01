"""The agent's end-of-turn summary: the instruction, the extraction and the catch-up entry (Req 28.4)."""

from __future__ import annotations

from capme.agent.wrapup import SUMMARY_CHARS, SUMMARY_MARKER, WRAP_UP_INSTRUCTION, extract_summary, with_wrap_up
from capme.views.project_catalog import ENTRIES, agent_summary


def test_the_instruction_follows_the_prompt_and_names_the_marker() -> None:
    sent = with_wrap_up("build the notebook")
    assert sent.startswith("build the notebook\n\n---\n")
    assert sent.endswith(WRAP_UP_INSTRUCTION)
    assert SUMMARY_MARKER in WRAP_UP_INSTRUCTION


def test_the_text_after_the_last_marker_is_the_summary() -> None:
    message = (
        "Ran the tests.\n\nSummary for the catch-up:\nI built the parser. pytest passed.\n\nThe demo needs PYTHONPATH."
    )
    assert extract_summary(message) == "I built the parser. pytest passed.\n\nThe demo needs PYTHONPATH."
    # Markdown around the marker, and only the last marker counts.
    styled = "**Summary for the catch-up:** old\n\n## Summary for the catch-up\nnew text"
    assert extract_summary(styled) == "new text"


def test_no_marker_or_no_text_gives_no_summary_and_long_text_is_clipped() -> None:
    assert extract_summary(None) is None
    assert extract_summary("Done. All tests pass.") is None
    assert extract_summary("Summary for the catch-up:   \n") is None
    long = extract_summary("Summary for the catch-up: " + "word " * 1000)
    assert long is not None and long.endswith(" ...") and len(long) <= SUMMARY_CHARS + 4


def _turn(idx: int, ended: str, summary: str | None) -> dict[str, object]:
    return {"kind": "turn_detail", "id": f"s:{idx}", "session_id": "s", "session_title": "Notebook",
            "ended_at": ended, "summary": summary}


def test_the_catch_up_shows_the_latest_summary_as_agent_text() -> None:
    rows = [
        _turn(1, "2026-11-27T05:00:00.000Z", "First version."),
        _turn(2, "2026-11-27T06:00:00.000Z", "Second version, tests pass."),
        _turn(3, "2026-11-27T07:00:00.000Z", None),
    ]
    value = agent_summary(rows)["value"]
    assert value["author"] == "AGENT"
    assert value["markdown"] == 'Second version, tests pass.\n\nFrom turn 2 of session "Notebook", 2026-11-27 06:00 UTC.'
    assert "project.agent_summary" in ENTRIES


def test_without_a_summary_the_entry_says_so_as_capme() -> None:
    entry = agent_summary([_turn(1, "2026-11-27T05:00:00.000Z", None)])
    assert entry["shape"] == "text"
    assert entry["value"]["author"] == "CAPME"
    assert entry["value"]["markdown"].startswith("No agent summary in this window.")
