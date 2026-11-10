"""Shared doubles for the vanilla Voice_Intent_Resolver tests (injected classifier, no Ollama)."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from capme.voice.intent import VoiceIntentResolver


class Clock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


class Recorder:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        async def _call(*a: Any, **k: Any) -> None:
            self.calls.append((name, a, k))

        return _call

    def named(self, name: str) -> list[tuple[Any, ...]]:
        return [a for n, a, _ in self.calls if n == name]


class Classifier:
    def __init__(self) -> None:
        self.answer: Any = None
        self.raises: BaseException | None = None
        self.calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    async def __call__(self, site: str, state: dict[str, Any], questions: dict[str, Any]) -> Any:
        self.calls.append((site, state, questions))
        if self.raises:
            raise self.raises
        return self.answer


def make_answer(
    top: str = "UNRECOGNIZED_NOISE",
    p: float = 0.95,
    new_request: float = 0.0,
    mode: str = "NONE",
    memo: float = 0.0,
) -> dict[str, Any]:
    rest = (1.0 - p) / 2
    return {
        "kinetic_voice_intent": SimpleNamespace(
            probabilities={top: p, "OTHER_A": rest, "OTHER_B": rest}, model_version="tev1"
        ),
        "is_new_request": SimpleNamespace(probability_true=new_request, model_version="tev1"),
        "requested_mode": SimpleNamespace(top_choice=mode, choice=mode, model_version="tev1"),
        "contains_pin_memo": SimpleNamespace(value=memo, model_version="tev1"),
    }


def make_csp(actions: tuple[str, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(
        message_id="m1",
        spoken_projection=SimpleNamespace(
            bluf_headline="Build is green",
            voice_options_prompt="Say why, or source.",
            grammar_triggers=[
                SimpleNamespace(phrase=f"do {a}", mapped_action_id=a) for a in actions
            ],
        ),
    )


def transcript(text: str, during_bot: bool = False) -> SimpleNamespace:
    return SimpleNamespace(text=text, during_bot=during_bot)


class Env:
    def __init__(self) -> None:
        self.clock = Clock()
        self.classifier = Classifier()
        self.gateway = Recorder()
        self.pipeline = Recorder()
        self.gate = Recorder()
        self.modes = Recorder()
        self.feedback = Recorder()
        self.ledger = Recorder()
        self.renderer = Recorder()
        self.resolver = VoiceIntentResolver(
            self.classifier,
            self.gateway,
            self.pipeline,
            self.gate,
            self.modes,
            self.feedback,
            self.ledger,
            self.renderer,
            session_id="s1",
            conn="conn",
            clock=self.clock,
        )

    def said(self) -> list[str]:
        return [a[0] for a in self.gateway.named("say")]

    def total_side_effects(self) -> int:
        return sum(
            len(r.calls)
            for r in (self.pipeline, self.gate, self.modes, self.feedback, self.ledger, self.gateway)
        )


@pytest.fixture
def env() -> Env:
    return Env()
