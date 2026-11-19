"""Voice_Intent_Resolver dispatch (design component 14, Requirements 15.1 to 15.16).

One batched Jev_Core call per Transcript (call site ``voice_intent``). The resolver compares
every threshold itself (Req 21.20). Collaborators are injected and duck-typed:

* ``classifier``: ``await classifier(site, state, questions) -> Mapping[str, result]``
  (production: ``capme.jev.callsites.call``).
* ``voice_gateway``: ``await say(text, key)``.
* ``csp_pipeline``: ``await run_turn(text, ...)`` for a new user turn (Req 15.4, 15.7, 15.16) and
  ``await control(session_id, "stop")`` for the ``control`` stop action (Req 15.3).
* ``mutation_risk_gate``: ``await on_answer(answer, conn)``. The resolver never executes a mutation.
* ``mode_detector``: ``await select_mode(conn, mode, voice=True)`` (Req 15.13).
* ``feedback_router``: ``await from_natural_language(text)`` (Req 15.14).
* ``ledger``: ``await create(...)`` with ``USER_PIN`` (Req 14.5, 14.8).
* ``renderer``: ``await speech_for(csp, action) -> str | None`` for EXPAND_WHY and READ_SOURCE.
"""

from __future__ import annotations

import inspect
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from capme.jev.client import SAFE_DEFAULT_MODEL_VERSION, JevQuestion

__all__ = [
    "BASE_OPTIONS",
    "CLARIFICATION_TEXT",
    "CONFIDENCE_THRESHOLD",
    "PIN_MEMO_THRESHOLD",
    "NOTHING_PENDING_TEXT",
    "RETRY_WINDOW_S",
    "VoiceAnswer",
    "VoiceIntentResolver",
    "is_digest_request",
    "is_stop_phrase",
]

CONFIDENCE_THRESHOLD = 0.80  # Req 15.2, 15.4
PIN_MEMO_THRESHOLD = 0.70  # Req 14.8
RETRY_WINDOW_S = 5.0  # Req 15.5
CLARIFICATION_TEXT = "Say again?"
NOTHING_PENDING_TEXT = "Nothing is pending right now."  # 5 words (Req 15.12)
CALL_SITE = "voice_intent"
SAFE_DEFAULT_OPTION = "SAFE_DEFAULT"

BASE_OPTIONS: tuple[str, ...] = (
    "EXPAND_WHY",
    "READ_SOURCE",
    "PIN_FOR_DESK",
    "APPROVE_PROPOSAL",
    "DECLINE_PROPOSAL",
    "INLINE_FEEDBACK",
    "SET_MODE",
    "UNRECOGNIZED_NOISE",
)
_NEEDS_CSP = frozenset({"EXPAND_WHY", "READ_SOURCE", "PIN_FOR_DESK"})
_NEEDS_PROPOSAL = frozenset({"APPROVE_PROPOSAL", "DECLINE_PROPOSAL"})
_MODES = frozenset({"MODE_1_KINETIC", "MODE_2_GLANCEABLE", "MODE_3_DEEP_AUDIT"})


def is_stop_phrase(text: str) -> bool:
    """The vendored stop matcher (Req 4.6, 15.3)."""
    from capme.audio.vendor_loader import import_vendored

    return bool(import_vendored("bridge.speech").is_stop_phrase(text))


def is_digest_request(text: str) -> bool:
    """The vendored digest matcher (Req 4.8, 15.3)."""
    from capme.audio.vendor_loader import import_vendored

    return bool(import_vendored("bridge.speech").is_digest_request(text))


@dataclass(frozen=True)
class VoiceAnswer:
    """A ``hitl.answer`` raised by voice. ``origin`` lets the gate accept the VOICE surface."""

    proposal_id: Any
    decision: str
    surface: str = "VOICE"
    origin: str = "INTERNAL_VOICE"
    confirmation_step: int = 1


async def _maybe_await(value: Any) -> Any:
    if inspect.isawaitable(value):
        return await value
    return value


def _get(obj: Any, name: str) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name)
    return getattr(obj, name, None)


def _name(value: Any) -> str:
    return str(getattr(value, "value", value))


class VoiceIntentResolver:
    def __init__(
        self,
        classifier: Callable[..., Any],
        voice_gateway: Any,
        csp_pipeline: Any,
        mutation_risk_gate: Any,
        mode_detector: Any,
        feedback_router: Any,
        ledger: Any,
        renderer: Any = None,
        *,
        session_id: Any = None,
        conn: Any = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._classifier = classifier
        self._gateway = voice_gateway
        self._pipeline = csp_pipeline
        self._gate = mutation_risk_gate
        self._modes = mode_detector
        self._feedback = feedback_router
        self._ledger = ledger
        self._renderer = renderer
        self.session_id = session_id
        self.conn = conn
        self._clock = clock
        self.active_csp: Any = None  # most recently released CSP of the session (Req 15.1)
        self.awaiting_proposal: bool = False
        self.pending_proposal_id: Any = None
        #: The read-back a spoken approve is waiting to be confirmed against (Req 13.11), or None.
        self.confirmation: str | None = None
        self.previous_turns: list[str] = []
        self._clarification_ended_at: float | None = None
        self._retry_used = False

    # --- session state -------------------------------------------------------------------

    def on_release(self, csp: Any) -> None:
        """Record the most recently released CSP (Req 15.1)."""
        self.active_csp = csp

    def _actions(self) -> list[str]:
        csp = self.active_csp
        if csp is None:
            return []
        triggers = _get(_get(csp, "spoken_projection"), "grammar_triggers") or []
        found: list[str] = []
        for trigger in triggers:
            action = _get(trigger, "mapped_action_id")
            if action is not None and action not in BASE_OPTIONS and action not in found:
                found.append(str(action))
        return found

    def _state(self, text: str) -> dict[str, Any]:
        projection = _get(self.active_csp, "spoken_projection") if self.active_csp else None
        active: dict[str, Any] | None = None
        if projection is not None:
            active = {
                "bluf_headline": _get(projection, "bluf_headline"),
                "grammar_triggers": [
                    {"phrase": _get(t, "phrase"), "mapped_action_id": _get(t, "mapped_action_id")}
                    for t in (_get(projection, "grammar_triggers") or [])
                ],
            }
        state: dict[str, Any] = {
            "text": text,
            "previous_turns": self.previous_turns[-3:],
            "active_csp": active,
            "awaiting_proposal": self.awaiting_proposal,
        }
        if self.confirmation is not None:
            # A bare "yes" answers a read-back; without this the classifier scores it 0.35 to 0.68.
            state["awaiting_confirmation"] = True
            state["assistant_said"] = self.confirmation
        return state

    def _questions(self) -> dict[str, JevQuestion]:
        options: dict[str, str | None] = {name: None for name in (*BASE_OPTIONS, *self._actions())}
        return {
            "kinetic_voice_intent": JevQuestion(
                type="choice",
                instructions="Which action does the user's utterance request?",
                criteria=options,
            ),
            "is_new_request": JevQuestion(
                type="noul",
                instructions="Is the utterance a new question or request rather than a command?",
            ),
            "contains_pin_memo": JevQuestion(
                type="score",
                instructions="How much memo content does the utterance contain?",
                criteria=["no memo", "a few words of context", "a clear note", "a detailed note"],
            ),
            "requested_mode": JevQuestion(
                type="choice",
                instructions="Which cognitive mode does the user request?",
                criteria={
                    "MODE_1_KINETIC": None,
                    "MODE_2_GLANCEABLE": None,
                    "MODE_3_DEEP_AUDIT": None,
                    "NONE": None,
                },
            ),
        }

    # --- entry point ---------------------------------------------------------------------

    async def resolve(self, transcript: Any) -> None:
        text: str = transcript.text
        if bool(getattr(transcript, "during_bot", False)):
            # Req 15.8: stops were handled by the AudioAdapter (Req 4.6); discard the rest.
            if is_stop_phrase(text):
                await _maybe_await(self._pipeline.control(self.session_id, "stop"))
            return

        now = self._clock()
        ended = self._clarification_ended_at
        retry = ended is not None and now <= ended + RETRY_WINDOW_S
        if ended is not None and not retry:
            self._clarification_ended_at = None  # window lapsed: a fresh user turn

        answer = await self._ask(text)
        state = self._state(text)
        self.previous_turns = [*self.previous_turns, text][-3:]

        if answer is not None:
            top, probability = self._top(answer)
            if top is not None and probability >= CONFIDENCE_THRESHOLD:
                if await self._dispatch(top, text, answer, state):
                    self._reset_turn()
                    return
        if is_stop_phrase(text):  # Req 15.3
            await _maybe_await(self._pipeline.control(self.session_id, "stop"))
            self._reset_turn()
            return
        if is_digest_request(text):
            await self._say_digest()
            self._reset_turn()
            return
        no_answer_to_a_waiting_proposal = answer is None and self.awaiting_proposal
        if not no_answer_to_a_waiting_proposal and (
            answer is None or self._new_request_probability(answer) >= CONFIDENCE_THRESHOLD
        ):
            self._reset_turn()
            await _maybe_await(self._new_turn(text))  # Req 15.4, 15.7
            return
        # With a request waiting for its answer, an utterance the classifier could not place is asked
        # again (Req 15.5); it does not start a chat turn that would never have been meant as one.
        if retry:
            self._retry_used = True  # Req 15.6: discard silently
            return
        await self._clarify()

    # Aliases used by the VoiceGateway callback wiring.
    async def on_transcript(self, transcript: Any) -> None:
        await self.resolve(transcript)

    # --- classifier ----------------------------------------------------------------------

    async def _ask(self, text: str) -> Mapping[str, Any] | None:
        try:
            raw = await self._classifier(CALL_SITE, self._state(text), self._questions())
        except Exception:  # noqa: BLE001 - any classifier failure takes the Req 15.7 path
            return None
        if not isinstance(raw, Mapping):
            return None
        intent = raw.get("kinetic_voice_intent")
        if intent is None or getattr(intent, "model_version", None) == SAFE_DEFAULT_MODEL_VERSION:
            return None  # a call-site safe default stands for an error or timeout
        return raw

    @staticmethod
    def _top(answer: Mapping[str, Any]) -> tuple[str | None, float]:
        probabilities = _get(answer["kinetic_voice_intent"], "probabilities")
        if not probabilities:
            return None, 0.0
        top = max(probabilities, key=lambda k: float(probabilities[k]))
        if top == SAFE_DEFAULT_OPTION:
            return None, 0.0
        return str(top), float(probabilities[top])

    @staticmethod
    def _new_request_probability(answer: Mapping[str, Any]) -> float:
        value = _get(answer.get("is_new_request"), "probability_true")
        return float(value) if value is not None else 0.0

    # --- dispatch ------------------------------------------------------------------------

    async def _dispatch(
        self, action: str, text: str, answer: Mapping[str, Any], state: dict[str, Any]
    ) -> bool:
        """Dispatch ``action``. False when SET_MODE names no mode (clarification path)."""
        if action == "UNRECOGNIZED_NOISE":  # Req 15.9
            return True
        if (action in _NEEDS_CSP and self.active_csp is None) or (
            action in _NEEDS_PROPOSAL and not self.awaiting_proposal
        ):
            await self._say(NOTHING_PENDING_TEXT, "nothing_pending")  # Req 15.12
            return True
        if action in ("APPROVE_PROPOSAL", "DECLINE_PROPOSAL"):  # Req 15.10, 15.11
            decision = "APPROVE" if action == "APPROVE_PROPOSAL" else "DECLINE"
            voice_answer = VoiceAnswer(proposal_id=self.pending_proposal_id, decision=decision)
            await _maybe_await(self._gate.on_answer(voice_answer, self.conn))
        elif action in ("EXPAND_WHY", "READ_SOURCE"):
            if self._renderer is not None:
                speech = await _maybe_await(self._renderer.speech_for(self.active_csp, action))
                if isinstance(speech, str) and speech:
                    await self._say(speech, action.lower())
        elif action == "PIN_FOR_DESK":
            await self._pin(text, answer)
        elif action == "INLINE_FEEDBACK":  # Req 15.14
            await _maybe_await(self._feedback.from_natural_language(text))
        elif action == "SET_MODE":  # Req 15.13
            mode = _name(_get(answer.get("requested_mode"), "top_choice") or
                         _get(answer.get("requested_mode"), "choice") or "NONE")
            if mode not in _MODES:
                return False
            await _maybe_await(self._modes.select_mode(self.conn, mode, voice=True))
        else:  # a mapped_action_id of the active CSP (Req 15.1)
            await _maybe_await(self._pipeline.run_turn(text, action_id=action))
        return True

    async def _pin(self, text: str, answer: Mapping[str, Any]) -> None:
        from capme.ledger.ledger import DeferReason

        csp = self.active_csp
        value = _get(answer.get("contains_pin_memo"), "value")
        memo = text if isinstance(value, int | float) and value >= PIN_MEMO_THRESHOLD else None
        await _maybe_await(
            self._ledger.create(
                message_id=_get(csp, "message_id"),
                proposal_id=self.pending_proposal_id if self.awaiting_proposal else None,
                bluf_headline=_get(_get(csp, "spoken_projection"), "bluf_headline"),
                csp_ref=str(_get(csp, "message_id")),
                defer_reason=DeferReason.USER_PIN,
                voice_note_transcript=memo,
            )
        )

    # --- speech and turns ----------------------------------------------------------------

    async def _say(self, text: str, key: str) -> None:
        await _maybe_await(self._gateway.say(text, key))

    async def _say_digest(self) -> None:
        projection = _get(self.active_csp, "spoken_projection") if self.active_csp else None
        if projection is None:
            await self._say(NOTHING_PENDING_TEXT, "nothing_pending")
            return
        text = f"{_get(projection, 'bluf_headline')} {_get(projection, 'voice_options_prompt')}"
        await self._say(text, "digest")

    async def _clarify(self) -> None:
        await self._say(CLARIFICATION_TEXT, "clarification")  # Req 15.5
        self._clarification_ended_at = self._clock()
        self._retry_used = False

    def _new_turn(self, text: str) -> Any:
        return self._pipeline.run_turn(text)

    def _reset_turn(self) -> None:
        self._clarification_ended_at = None
        self._retry_used = False


