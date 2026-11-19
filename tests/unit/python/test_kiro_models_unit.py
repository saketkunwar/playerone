"""kiro model list parsing and the project defaults (qwen3-coder-next, medium)."""

from __future__ import annotations

from capme.agent.kiro_models import DEFAULT_KIRO_EFFORT, DEFAULT_KIRO_MODEL, parse_models


def _opts() -> list[dict[str, object]]:
    def m(v: str, mult: float, **meta: object) -> dict[str, object]:
        return {"value": v, "name": v, "_meta": {"kiro": {"rateMultiplier": mult, **meta}}}

    return [
        {"id": "mode", "options": []},
        {
            "id": "model",
            "options": [
                m("qwen3-coder-next", 0.05, hasEffort=False),
                m("claude-sonnet-5.5", 1.3, hasEffort=True, effortLevels=["low", "medium", "high"], defaultEffortLevel="high"),
                {"name": "no value"},
            ],
        },
    ]


def test_defaults() -> None:
    assert (DEFAULT_KIRO_MODEL, DEFAULT_KIRO_EFFORT) == ("qwen3-coder-next", "medium")


def test_parse_models_reads_credits_and_effort() -> None:
    qwen, sonnet = parse_models(_opts())
    assert qwen == {"id": "qwen3-coder-next", "name": "qwen3-coder-next", "credits": 0.05, "effort_levels": [], "default_effort": None}
    assert sonnet["effort_levels"] == ["low", "medium", "high"] and sonnet["default_effort"] == "high"


def test_parse_models_without_a_model_option() -> None:
    assert parse_models(None) == [] and parse_models([{"id": "mode"}]) == []
