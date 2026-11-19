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


def _waiting(r: VoiceIntentResolver, confirmation: str | None = None) -> None:
    r.awaiting_proposal = True
    r.pending_proposal_id = "p1"
    r.active_csp = SimpleNamespace(spoken_projection=SimpleNamespace(bluf_headline="Create a.txt", grammar_triggers=[]))
    r.confirmation = confirmation


def test_an_utterance_the_classifier_cannot_place_is_asked_again_while_a_request_waits() -> None:  # Req 15.5
    r, d = _make(RuntimeError("classifier down"))
    _waiting(r)
    _run(r, "yes")
    assert d["pipe"].calls == []  # no chat turn is started for it
    assert [c[1][0] for c in d["gw"].calls if c[0] == "say"] == ["Say again?"]


def test_without_a_waiting_request_an_unplaced_utterance_still_starts_a_turn() -> None:  # Req 15.4, 15.7
    r, d = _make(RuntimeError("classifier down"))
    _run(r, "what is the weather")
    assert [c[0] for c in d["pipe"].calls] == ["run_turn"]


def test_a_pending_read_back_is_part_of_the_state_the_classifier_sees() -> None:
    seen: list[dict[str, Any]] = []

    async def classifier(site: str, state: Any, questions: Any) -> Any:
        seen.append(state)
        return _answer("APPROVE_PROPOSAL", 0.9)

    deps = {k: Rec() for k in ("gw", "pipe", "gate", "modes", "fb", "ledger")}
    r = VoiceIntentResolver(classifier, deps["gw"], deps["pipe"], deps["gate"], deps["modes"], deps["fb"], deps["ledger"])
    _waiting(r, "Confirm: Create a.txt. Say yes again to apply.")
    _run(r, "yes")
    assert seen[0]["awaiting_confirmation"] is True
    assert seen[0]["assistant_said"] == "Confirm: Create a.txt. Say yes again to apply."
    _waiting(r, None)
    _run(r, "approve")
    assert "awaiting_confirmation" not in seen[1]
