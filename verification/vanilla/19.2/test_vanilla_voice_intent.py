from __future__ import annotations

import asyncio

import pytest

from conftest import Env, make_answer, make_csp, transcript

STOP = "stop"
DIGEST = "catch me up"
GIBBERISH = "purple monkey dishwasher please"


def run(env: Env, text: str, during_bot: bool = False) -> None:
    asyncio.run(env.resolver.resolve(transcript(text, during_bot)))


# ---- Req 15.1 -------------------------------------------------------------------------

def test_15_1_one_batched_call_with_base_options(env: Env) -> None:
    env.classifier.answer = make_answer("UNRECOGNIZED_NOISE")
    run(env, "hello")
    assert len(env.classifier.calls) == 1
    site, state, questions = env.classifier.calls[0]
    assert site == "voice_intent"
    assert state["text"] == "hello"
    opts = set(questions["kinetic_voice_intent"].criteria)
    assert opts == {
        "EXPAND_WHY", "READ_SOURCE", "PIN_FOR_DESK", "APPROVE_PROPOSAL",
        "DECLINE_PROPOSAL", "INLINE_FEEDBACK", "SET_MODE", "UNRECOGNIZED_NOISE",
    }
    assert "is_new_request" in questions


def test_15_1_options_include_active_csp_mapped_actions(env: Env) -> None:
    env.resolver.on_release(make_csp(("RERUN_BUILD", "OPEN_PR")))
    env.classifier.answer = make_answer("UNRECOGNIZED_NOISE")
    run(env, "hello")
    opts = set(env.classifier.calls[0][2]["kinetic_voice_intent"].criteria)
    assert {"RERUN_BUILD", "OPEN_PR", "EXPAND_WHY", "UNRECOGNIZED_NOISE"} <= opts


def test_15_1_active_csp_is_most_recently_released(env: Env) -> None:
    env.resolver.on_release(make_csp(("OLD_ACTION",)))
    env.resolver.on_release(make_csp(("NEW_ACTION",)))
    env.classifier.answer = make_answer("UNRECOGNIZED_NOISE")
    run(env, "hello")
    opts = set(env.classifier.calls[0][2]["kinetic_voice_intent"].criteria)
    assert "NEW_ACTION" in opts and "OLD_ACTION" not in opts


def test_15_1_mapped_action_dispatches_follow_up_turn(env: Env) -> None:
    env.resolver.on_release(make_csp(("RERUN_BUILD",)))
    env.classifier.answer = make_answer("RERUN_BUILD", 0.9)
    run(env, "rerun it")
    runs = [(a, k) for n, a, k in env.pipeline.calls if n == "run_turn"]
    assert runs == [(("rerun it",), {"action_id": "RERUN_BUILD"})]


# ---- Req 15.2 -------------------------------------------------------------------------

@pytest.mark.parametrize("p,dispatched", [(0.80, True), (0.95, True), (0.79, False), (0.5, False)])
def test_15_2_threshold(env: Env, p: float, dispatched: bool) -> None:
    env.resolver.on_release(make_csp())
    env.classifier.answer = make_answer("INLINE_FEEDBACK", p, new_request=0.0)
    run(env, GIBBERISH)
    assert bool(env.feedback.named("from_natural_language")) is dispatched


def test_15_2_expand_why_speaks_renderer_text(env: Env) -> None:
    csp = make_csp()
    env.resolver.on_release(csp)

    async def speech_for(c, action):  # noqa: ANN001
        return f"because {action}"

    env.renderer.speech_for = speech_for  # type: ignore[assignment]
    env.classifier.answer = make_answer("EXPAND_WHY", 0.9)
    run(env, "why")
    assert env.said() == ["because EXPAND_WHY"]


def test_15_2_pin_for_desk_creates_ledger_entry(env: Env) -> None:
    env.resolver.on_release(make_csp())
    env.classifier.answer = make_answer("PIN_FOR_DESK", 0.9)
    run(env, "pin this")
    created = env.ledger.calls
    assert len(created) == 1 and created[0][0] == "create"
    assert str(created[0][2]["defer_reason"]) == "USER_PIN"


def test_15_2_inline_feedback_passes_transcript(env: Env) -> None:
    env.classifier.answer = make_answer("INLINE_FEEDBACK", 0.9)
    run(env, "too long please shorten")
    assert env.feedback.named("from_natural_language") == [("too long please shorten",)]


# ---- Req 15.3 -------------------------------------------------------------------------

def test_15_3_low_confidence_stop_phrase_dispatches_stop(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.5, new_request=0.95)
    run(env, STOP)
    assert env.pipeline.named("control") == [("s1", "stop")]
    assert not env.pipeline.named("run_turn")
    assert env.said() == []


def test_15_3_low_confidence_digest_respeaks_headline_and_prompt(env: Env) -> None:
    env.resolver.on_release(make_csp())
    env.classifier.answer = make_answer("EXPAND_WHY", 0.5, new_request=0.95)
    run(env, DIGEST)
    assert env.said() == ["Build is green Say why, or source."]
    assert not env.pipeline.named("run_turn")


def test_15_3_stop_checked_before_digest(env: Env) -> None:
    env.resolver.on_release(make_csp())
    env.classifier.answer = make_answer("EXPAND_WHY", 0.5)
    run(env, STOP)
    assert env.pipeline.named("control")
    assert env.said() == []


def test_15_3_high_confidence_skips_matchers(env: Env) -> None:
    env.classifier.answer = make_answer("UNRECOGNIZED_NOISE", 0.95)
    run(env, STOP)
    assert not env.pipeline.named("control")


# ---- Req 15.4 -------------------------------------------------------------------------

@pytest.mark.parametrize("nr,new_turn", [(0.80, True), (0.99, True), (0.79, False), (0.1, False)])
def test_15_4_new_request_threshold(env: Env, nr: float, new_turn: bool) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=nr)
    run(env, GIBBERISH)
    assert bool(env.pipeline.named("run_turn")) is new_turn
    if new_turn:
        assert env.pipeline.named("run_turn") == [(GIBBERISH,)]


# ---- Req 15.5 / 15.6 ------------------------------------------------------------------

def test_15_5_say_again_when_not_new_request(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.2)
    run(env, GIBBERISH)
    assert env.said() == ["Say again?"]
    assert not env.pipeline.named("run_turn")


def test_15_6_retry_within_5s_is_discarded_silently(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.2)
    run(env, GIBBERISH)
    env.clock.t += 4.0
    run(env, GIBBERISH)
    assert env.said() == ["Say again?"]


def test_15_6_at_most_one_say_again_across_many_retries(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.2)
    run(env, GIBBERISH)
    for _ in range(3):
        env.clock.t += 1.0
        run(env, GIBBERISH)
    assert env.said().count("Say again?") == 1


def test_15_5_retry_that_dispatches_an_action_works(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.2)
    run(env, GIBBERISH)
    env.clock.t += 2.0
    env.classifier.answer = make_answer("INLINE_FEEDBACK", 0.9)
    run(env, "shorter please")
    assert env.feedback.named("from_natural_language") == [("shorter please",)]


def test_15_5_after_window_a_new_clarification_is_allowed(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.2)
    run(env, GIBBERISH)
    env.clock.t += 6.0
    run(env, GIBBERISH)
    assert env.said().count("Say again?") == 2


# ---- Req 15.7 -------------------------------------------------------------------------

def _failing(env: Env, how: str) -> None:
    if how == "raise":
        env.classifier.raises = RuntimeError("boom")
    elif how == "timeout":
        env.classifier.raises = asyncio.TimeoutError()
    else:
        env.classifier.answer = None


@pytest.mark.parametrize("how", ["raise", "timeout", "none"])
def test_15_7_failure_unmatched_starts_new_turn(env: Env, how: str) -> None:
    _failing(env, how)
    run(env, GIBBERISH)
    assert env.pipeline.named("run_turn") == [(GIBBERISH,)]
    assert env.said() == []


@pytest.mark.parametrize("how", ["raise", "timeout"])
def test_15_7_failure_stop_phrase_still_stops(env: Env, how: str) -> None:
    _failing(env, how)
    run(env, STOP)
    assert env.pipeline.named("control") == [("s1", "stop")]
    assert not env.pipeline.named("run_turn")


def test_15_7_failure_digest_still_respoken(env: Env) -> None:
    env.resolver.on_release(make_csp())
    _failing(env, "raise")
    run(env, DIGEST)
    assert env.said() == ["Build is green Say why, or source."]
    assert not env.pipeline.named("run_turn")


# ---- Req 15.8 -------------------------------------------------------------------------

def test_15_8_during_bot_discarded(env: Env) -> None:
    env.classifier.answer = make_answer("INLINE_FEEDBACK", 0.99)
    run(env, "hello there", during_bot=True)
    assert env.total_side_effects() == 0


def test_15_8_during_bot_stop_phrase_is_stop(env: Env) -> None:
    run(env, STOP, during_bot=True)
    assert env.pipeline.named("control") == [("s1", "stop")]


# ---- Req 15.9 -------------------------------------------------------------------------

def test_15_9_noise_discarded_silently(env: Env) -> None:
    env.classifier.answer = make_answer("UNRECOGNIZED_NOISE", 0.95, new_request=0.99)
    run(env, "mmm")
    assert env.total_side_effects() == 0


# ---- Req 15.10 / 15.11 ----------------------------------------------------------------

@pytest.mark.parametrize(
    "action,decision", [("APPROVE_PROPOSAL", "APPROVE"), ("DECLINE_PROPOSAL", "DECLINE")]
)
def test_15_10_11_answer_goes_to_gate_via_voice(env: Env, action: str, decision: str) -> None:
    env.resolver.awaiting_proposal = True
    env.resolver.pending_proposal_id = "p1"
    env.classifier.answer = make_answer(action, 0.9)
    run(env, "yes do it")
    calls = env.gate.named("on_answer")
    assert len(calls) == 1
    ans = calls[0][0]
    assert ans.decision == decision
    assert str(ans.surface) == "VOICE"
    assert ans.proposal_id == "p1"
    assert not env.pipeline.named("run_turn")


def test_15_10_resolver_never_executes_mutation(env: Env) -> None:
    env.resolver.awaiting_proposal = True
    env.classifier.answer = make_answer("APPROVE_PROPOSAL", 0.9)
    run(env, "approve")
    assert not [n for n, *_ in env.gate.calls if n != "on_answer"]
    assert not [n for n, *_ in env.pipeline.calls if "execute" in n]


# ---- Req 15.12 ------------------------------------------------------------------------

@pytest.mark.parametrize("action", ["EXPAND_WHY", "READ_SOURCE", "PIN_FOR_DESK"])
def test_15_12_no_csp(env: Env, action: str) -> None:
    env.classifier.answer = make_answer(action, 0.9)
    run(env, "why")
    spoken = env.said()
    assert len(spoken) == 1 and len(spoken[0].split()) <= 8
    assert "nothing" in spoken[0].lower() and "pending" in spoken[0].lower()
    assert not env.ledger.calls and not env.renderer.calls


@pytest.mark.parametrize("action", ["APPROVE_PROPOSAL", "DECLINE_PROPOSAL"])
def test_15_12_no_awaiting_proposal(env: Env, action: str) -> None:
    env.resolver.on_release(make_csp())
    env.classifier.answer = make_answer(action, 0.9)
    run(env, "yes")
    spoken = env.said()
    assert len(spoken) == 1 and len(spoken[0].split()) <= 8
    assert "nothing" in spoken[0].lower() and "pending" in spoken[0].lower()
    assert not env.gate.calls


# ---- Req 15.13 / 15.14 ----------------------------------------------------------------

@pytest.mark.parametrize("mode", ["MODE_1_KINETIC", "MODE_2_GLANCEABLE", "MODE_3_DEEP_AUDIT"])
def test_15_13_set_mode_passes_mode(env: Env, mode: str) -> None:
    env.classifier.answer = make_answer("SET_MODE", 0.9, mode=mode)
    run(env, "switch mode")
    calls = env.modes.named("select_mode")
    assert len(calls) == 1 and mode in calls[0]


def test_15_13_set_mode_none_takes_clarification_path(env: Env) -> None:
    env.classifier.answer = make_answer("SET_MODE", 0.9, mode="NONE", new_request=0.0)
    run(env, GIBBERISH)
    assert not env.modes.calls
    assert env.said() == ["Say again?"]


# ---- Req 15.16 ------------------------------------------------------------------------

def test_15_16_new_turn_goes_through_pipeline_only(env: Env) -> None:
    env.classifier.answer = make_answer("EXPAND_WHY", 0.4, new_request=0.95)
    run(env, GIBBERISH)
    assert [n for n, *_ in env.pipeline.calls] == ["run_turn"]
    assert not env.gate.calls


# ---- Req 15.15 (budget, local work only) ----------------------------------------------

def test_15_15_local_dispatch_work_is_fast(env: Env) -> None:
    import time

    env.classifier.answer = make_answer("INLINE_FEEDBACK", 0.9)
    start = time.perf_counter()
    for _ in range(50):
        run(env, "shorter")
    assert (time.perf_counter() - start) / 50 < 0.050
