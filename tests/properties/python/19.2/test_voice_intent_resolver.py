"""Locked property harness for task 19.2, Voice_Intent_Resolver dispatch.

Property IR (Req 15.1--15.7, 15.10--15.11, 15.16):

* A classifier top probability below 0.80 never dispatches that option. It
  applies the stop matcher, then the digest matcher, then the new-request
  threshold. With neither matcher and a low new-request probability it says
  ``Say again?`` once per user turn; a classifier failure starts a new turn.
* A top probability at or above 0.80 dispatches the option. Approval and
  decline go to Mutation_Risk_Gate with the VOICE surface and never directly
  to a mutation executor.
* A new turn is routed through CSP_Pipeline, so the resolver itself never
  executes a mutation.

The injected-classifier tests use recording collaborators rather than mocks of
production resolver internals. Property 32 (real tev1 against the
kinetic_voice_intent evaluation set) is checked with task 30.1, not in this
harness (DISPUTE_RESOLUTION.md, task 19.2).
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings, strategies as st


_INTENT_MODULE = "capme.voice.intent"


class _RecordingCollaborator:
    """Permissive collaborator that records every interface call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    def __getattr__(self, name: str) -> Any:
        def record(*args: Any, **kwargs: Any) -> Any:
            self.calls.append((name, args, kwargs))
            return None

        return record

    def named_calls(self, *names: str) -> list[tuple[str, tuple[Any, ...], dict[str, Any]]]:
        return [call for call in self.calls if call[0] in names]


class _ChoiceResult(dict[str, Any]):
    def __init__(self, probabilities: Mapping[str, float]) -> None:
        super().__init__(probabilities=dict(probabilities))
        self.probabilities = dict(probabilities)

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _BoolResult(dict[str, Any]):
    def __init__(self, probability_true: float) -> None:
        super().__init__(probability_true=probability_true)
        self.probability_true = probability_true

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _BatchResult(dict[str, Any]):
    def __init__(self, probabilities: Mapping[str, float], new_request: float) -> None:
        choice = _ChoiceResult(probabilities)
        boolean = _BoolResult(new_request)
        super().__init__(
            kinetic_voice_intent=choice,
            is_new_request=boolean,
            contains_pin_memo=SimpleNamespace(value=False, probability=0.0),
            requested_mode=SimpleNamespace(choice="NONE"),
        )
        self.kinetic_voice_intent = choice
        self.is_new_request = boolean
        self.contains_pin_memo = self["contains_pin_memo"]
        self.requested_mode = self["requested_mode"]

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc


class _InjectedClassifier:
    def __init__(self, answer: Any = None, error: BaseException | None = None) -> None:
        self.answer = answer
        self.error = error
        self.calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    async def call(self, *args: Any, **kwargs: Any) -> Any:
        self.calls.append((args, kwargs))
        if self.error is not None:
            raise self.error
        return self.answer

    async def evaluate(self, *args: Any, **kwargs: Any) -> Any:
        return await self.call(*args, **kwargs)

    async def classify(self, *args: Any, **kwargs: Any) -> Any:
        return await self.call(*args, **kwargs)

    async def __call__(self, *args: Any, **kwargs: Any) -> Any:
        return await self.call(*args, **kwargs)


def _value_for_parameter(name: str, dependencies: dict[str, Any]) -> Any:
    normalized = name.lower().replace("_", "")
    aliases = {
        "jev": "classifier",
        "jevclassifier": "classifier",
        "classifier": "classifier",
        "calls": "classifier",
        "callsite": "classifier",
        "voicegateway": "voice_gateway",
        "gateway": "voice_gateway",
        "csppipeline": "csp_pipeline",
        "pipeline": "csp_pipeline",
        "mutationriskgate": "mutation_risk_gate",
        "riskgate": "mutation_risk_gate",
        "modedetector": "mode_detector",
        "feedbackrouter": "feedback_router",
        "ledger": "ledger",
        "mutationexecutor": "mutation_executor",
        "renderer": "renderer",
        "kineticrenderer": "renderer",
    }
    for alias, dependency in aliases.items():
        if normalized == alias:
            return dependencies[dependency]
    return _RecordingCollaborator()


def _make_resolver(classifier: _InjectedClassifier) -> tuple[Any, dict[str, Any]]:
    module = __import__(_INTENT_MODULE, fromlist=["VoiceIntentResolver"])
    resolver_type = getattr(module, "VoiceIntentResolver")
    dependencies: dict[str, Any] = {
        "classifier": classifier,
        "voice_gateway": _RecordingCollaborator(),
        "csp_pipeline": _RecordingCollaborator(),
        "mutation_risk_gate": _RecordingCollaborator(),
        "mode_detector": _RecordingCollaborator(),
        "feedback_router": _RecordingCollaborator(),
        "ledger": _RecordingCollaborator(),
        "mutation_executor": _RecordingCollaborator(),
        "renderer": _RecordingCollaborator(),
    }
    signature = inspect.signature(resolver_type)
    kwargs: dict[str, Any] = {}
    for parameter in signature.parameters.values():
        if parameter.name == "self" or parameter.kind in (
            parameter.VAR_POSITIONAL,
            parameter.VAR_KEYWORD,
        ):
            continue
        if parameter.default is parameter.empty:
            kwargs[parameter.name] = _value_for_parameter(parameter.name, dependencies)
    resolver = resolver_type(**kwargs)
    for attribute in ("awaiting_proposal", "has_awaiting_proposal"):
        if hasattr(resolver, attribute):
            try:
                setattr(resolver, attribute, True)
            except (AttributeError, TypeError):
                pass
    return resolver, dependencies


def _transcript(text: str, *, during_bot: bool = False) -> Any:
    return SimpleNamespace(text=text, during_bot=during_bot)


async def _resolve(resolver: Any, transcript: Any) -> Any:
    for method_name in ("resolve", "on_transcript", "handle"):
        method = getattr(resolver, method_name, None)
        if method is None:
            continue
        signature = inspect.signature(method)
        kwargs: dict[str, Any] = {}
        positional: list[Any] = []
        for parameter in signature.parameters.values():
            if parameter.kind in (parameter.VAR_POSITIONAL, parameter.VAR_KEYWORD):
                continue
            if parameter.name in {"transcript", "t", "utterance"}:
                positional.append(transcript)
            elif parameter.name == "digest":
                kwargs[parameter.name] = False
            elif parameter.default is parameter.empty:
                positional.append(transcript)
        result = method(*positional, **kwargs)
        if inspect.isawaitable(result):
            return await result
        return result
    raise AssertionError("VoiceIntentResolver exposes no resolve/on_transcript/handle method")


def _all_call_arguments(collaborator: _RecordingCollaborator) -> list[Any]:
    values: list[Any] = []
    for _, args, kwargs in collaborator.calls:
        values.extend(args)
        values.extend(kwargs.values())
    return values


def _contains_token(value: Any, token: str) -> bool:
    if isinstance(value, str):
        return value.upper() == token.upper() or token.upper() in value.upper()
    if isinstance(value, Mapping):
        return any(
            _contains_token(key, token) or _contains_token(item, token)
            for key, item in value.items()
        )
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_contains_token(item, token) for item in value)
    return token.upper() in repr(value).upper()


@st.composite
def _threshold_cases(draw: st.DrawFn) -> tuple[float, float]:
    winner_percent = draw(st.integers(min_value=50, max_value=100))
    new_request_percent = draw(st.integers(min_value=0, max_value=79))
    return winner_percent / 100.0, new_request_percent / 100.0


@given(_threshold_cases())
@settings(max_examples=40, deadline=None)
def test_classifier_threshold_controls_dispatch(case: tuple[float, float]) -> None:
    """Property 31: only a top option at or above 0.80 is dispatched."""
    winner_probability, new_request_probability = case
    answer = _BatchResult(
        {"INLINE_FEEDBACK": winner_probability, "UNRECOGNIZED_NOISE": 1.0 - winner_probability},
        new_request_probability,
    )
    classifier = _InjectedClassifier(answer=answer)
    resolver, dependencies = _make_resolver(classifier)
    asyncio.run(_resolve(resolver, _transcript("an ambiguous utterance")))

    assert len(classifier.calls) == 1
    feedback_calls = dependencies["feedback_router"].named_calls(
        "from_natural_language", "route", "handle"
    )
    if winner_probability >= 0.80:
        assert feedback_calls, "a high-confidence INLINE_FEEDBACK must dispatch"
    else:
        assert not feedback_calls, "a low-confidence top option must not dispatch"
        say_calls = dependencies["voice_gateway"].named_calls("say", "speak")
        assert len(say_calls) == 1
        assert _contains_token(_all_call_arguments(dependencies["voice_gateway"]), "SAY AGAIN")


@given(st.integers(min_value=1, max_value=6))
@settings(max_examples=20, deadline=None)
def test_ambiguous_retries_speak_clarification_at_most_once(retry_count: int) -> None:
    """Property 31: one user turn receives at most one clarification."""
    answer = _BatchResult({"INLINE_FEEDBACK": 0.60, "UNRECOGNIZED_NOISE": 0.40}, 0.20)
    classifier = _InjectedClassifier(answer=answer)
    resolver, dependencies = _make_resolver(classifier)

    for index in range(retry_count):
        asyncio.run(_resolve(resolver, _transcript(f"unclear {index}")))

    say_calls = dependencies["voice_gateway"].named_calls("say", "speak")
    assert len(say_calls) <= 1
    assert not dependencies["csp_pipeline"].named_calls("run_turn", "start_turn")


def test_stop_and_digest_matchers_precede_new_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """Property 31: low classifier confidence checks stop, then digest."""
    module = __import__(_INTENT_MODULE, fromlist=["is_stop_phrase", "is_digest_request"])
    monkeypatch.setattr(module, "is_stop_phrase", lambda text: text == "stop", raising=False)
    monkeypatch.setattr(module, "is_digest_request", lambda text: text == "digest", raising=False)

    answer = _BatchResult({"INLINE_FEEDBACK": 0.60, "UNRECOGNIZED_NOISE": 0.40}, 0.95)
    for text in ("stop", "digest"):
        classifier = _InjectedClassifier(answer=answer)
        resolver, dependencies = _make_resolver(classifier)
        asyncio.run(_resolve(resolver, _transcript(text)))
        if text == "stop":
            assert any(
                _contains_token(item, "STOP")
                for item in _all_call_arguments(dependencies["csp_pipeline"])
            )
        else:
            assert dependencies["voice_gateway"].named_calls("say", "speak")
        assert not dependencies["csp_pipeline"].named_calls("run_turn", "start_turn")


def test_classifier_failure_starts_a_new_turn_without_mutating() -> None:
    """Property 31: classifier failure uses the safe new-turn outcome."""
    classifier = _InjectedClassifier(error=RuntimeError("classifier unavailable"))
    resolver, dependencies = _make_resolver(classifier)
    asyncio.run(_resolve(resolver, _transcript("a new question")))

    assert dependencies["csp_pipeline"].named_calls("run_turn", "start_turn")
    assert not dependencies["mutation_executor"].calls


@pytest.mark.parametrize(
    "decision, option",
    [("APPROVE", "APPROVE_PROPOSAL"), ("DECLINE", "DECLINE_PROPOSAL")],
)
def test_proposal_decisions_reach_risk_gate_without_direct_execution(
    decision: str, option: str
) -> None:
    """Property 31: proposal decisions use the VOICE risk-gate path."""
    classifier = _InjectedClassifier(
        answer=_BatchResult({option: 0.95, "UNRECOGNIZED_NOISE": 0.05}, 0.0)
    )
    resolver, dependencies = _make_resolver(classifier)
    asyncio.run(_resolve(resolver, _transcript("proposal response")))

    gate_calls = dependencies["mutation_risk_gate"].named_calls("on_answer", "answer")
    assert gate_calls, "proposal decisions must be handed to Mutation_Risk_Gate"
    assert _contains_token(_all_call_arguments(dependencies["mutation_risk_gate"]), decision)
    assert _contains_token(_all_call_arguments(dependencies["mutation_risk_gate"]), "VOICE")
    assert not dependencies["mutation_executor"].calls
