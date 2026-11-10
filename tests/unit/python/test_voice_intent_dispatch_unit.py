"""Unit tests for Voice_Intent_Resolver dispatch (Req 15)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

from capme.voice.intent import VoiceIntentResolver


class Rec:
    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        def f(*a: Any, **k: Any) -> None:
            self.calls.append((name, a, k))

        return f


def _answer(top: str, p: float, new: float = 0.0) -> dict[str, Any]:
    return {
        "kinetic_voice_intent": SimpleNamespace(probabilities={"UNRECOGNIZED_NOISE": 1 - p, top: p}),
        "is_new_request": SimpleNamespace(probability_true=new),
    }


def _make(answer: Any, **kw: Any) -> tuple[VoiceIntentResolver, dict[str, Rec]]:
    deps = {k: Rec() for k in ("gw", "pipe", "gate", "modes", "fb", "ledger")}

    async def classifier(site: str, state: Any, questions: Any) -> Any:
        if isinstance(answer, Exception):
            raise answer
        return answer

    r = VoiceIntentResolver(classifier, deps["gw"], deps["pipe"], deps["gate"],
                            deps["modes"], deps["fb"], deps["ledger"], **kw)
    return r, deps


def _run(r: VoiceIntentResolver, text: str, during_bot: bool = False) -> None:
    asyncio.run(r.resolve(SimpleNamespace(text=text, during_bot=during_bot)))


def test_nothing_pending_without_csp() -> None:  # Req 15.12
    r, d = _make(_answer("EXPAND_WHY", 0.95))
    _run(r, "why")
    say = [c for c in d["gw"].calls if c[0] == "say"]
    assert len(say) == 1 and len(say[0][1][0].split()) <= 8


def test_noise_is_silent_and_bot_time_discarded() -> None:  # Req 15.8, 15.9
    r, d = _make(_answer("UNRECOGNIZED_NOISE", 0.95))
    _run(r, "hmm")
    _run(r, "whatever", during_bot=True)
    assert not d["gw"].calls and not d["pipe"].calls


def test_failure_starts_new_turn() -> None:  # Req 15.7
    r, d = _make(RuntimeError("x"))
    _run(r, "what is the weather")
    assert [c[0] for c in d["pipe"].calls] == ["run_turn"]


def test_inline_feedback_goes_to_the_feedback_router() -> None:  # Req 15.14
    r, d = _make(_answer("INLINE_FEEDBACK", 0.95))
    _run(r, "that was too long")
    assert [(c[0], c[1]) for c in d["fb"].calls] == [("from_natural_language", ("that was too long",))]
    assert not d["pipe"].calls and not d["gate"].calls


def test_inline_feedback_below_threshold_is_not_routed() -> None:  # Req 15.2, 15.14
    r, d = _make(_answer("INLINE_FEEDBACK", 0.79))
    _run(r, "that was too long")
    assert not d["fb"].calls
