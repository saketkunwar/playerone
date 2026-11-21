"""Call-site registry: timeouts, safe defaults and the single entry point ``call``.

Implements Requirements 21.5, 21.6, 21.13, 21.15, 21.16, 21.17, 21.18, 21.19 and
the degraded rule of 21.23 (design component 18). Every error, timeout, not-ready
state and invalid classifier output gives the site's safe default for every
question in the batch. A call that was sent to the classifier (answered or failed)
is queued on the optional decision log without being awaited (Req 21.18, 21.19);
a call that was not sent (not ready, degraded, no client) is not logged.

A safe default is a typed result whose ``model_version`` is
``SAFE_DEFAULT_MODEL_VERSION`` and whose ``confidence`` is 0.0. Consumers that
need a different path on failure (for example the Voice_Intent_Resolver running
its matchers, or the feedback router recording "unclassified") test
``is_safe_default`` first. Choice defaults that name no real option use
``SAFE_DEFAULT_CHOICE``. State is process-local; ``configure`` resets it.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from capme.jev import calibrated
from capme.jev.client import (
    PIN_SUPERSEDED_PATTERN,
    SAFE_DEFAULT_MODEL_VERSION,
    SPAN_ENTAILMENT_PATTERN,
    JevBoolResult,
    JevChoiceResult,
    JevClient,
    JevQuestion,
    JevResult,
    JevScoreResult,
    NotReady,
    is_safe_default,
    question_key,
    result_is_valid,
)
from capme.jev.decisionlog import JevDecisionLog, build_decision_record

_log = logging.getLogger(__name__)

SAFE_DEFAULT_CHOICE = "SAFE_DEFAULT"
ENVIRONMENTS = ("dev", "test", "prod")


def _choice(option: str) -> JevChoiceResult:
    return JevChoiceResult(
        top_choice=option,
        probabilities={option: 1.0},
        confidence=0.0,
        model_version=SAFE_DEFAULT_MODEL_VERSION,
    )


def _score(levels: int = 2) -> JevScoreResult:
    return JevScoreResult(
        value=0.0,
        level_probabilities=[1.0] + [0.0] * (levels - 1),
        confidence=0.0,
        model_version=SAFE_DEFAULT_MODEL_VERSION,
    )


def _bool(probability_true: float) -> JevBoolResult:
    return JevBoolResult(
        probability_true=probability_true,
        confidence=0.0,
        model_version=SAFE_DEFAULT_MODEL_VERSION,
    )


class UnknownCallSite(KeyError):
    """The site name is not in the registry."""


class UnknownQuestion(ValueError):
    """The site declares no safe default for the question (a programming error)."""


@dataclass(frozen=True)
class SiteDefinition:
    name: str
    timeout_ms_dev: int  # CAPME_ENV dev and test
    timeout_ms_prod: int
    safe_defaults: Mapping[str, JevResult]
    # (question-name pattern, key in safe_defaults) for per-item question names
    templates: tuple[tuple[re.Pattern[str], str], ...] = ()

    def default_for(self, question: str) -> JevResult:
        if question in self.safe_defaults:
            return self.safe_defaults[question]
        for pattern, key in self.templates:
            if pattern.match(question):
                return self.safe_defaults[key]
        raise UnknownQuestion(f"call site {self.name!r} has no safe default for {question!r}")


def _site(
    name: str,
    dev_ms: int,
    prod_ms: int,
    defaults: Mapping[str, JevResult],
    templates: tuple[tuple[re.Pattern[str], str], ...] = (),
) -> SiteDefinition:
    return SiteDefinition(name, dev_ms, prod_ms, MappingProxyType(dict(defaults)), templates)


_FEEDBACK_QUESTIONS = (
    "fb_target",
    "fb_kind",
    "fb_scope",
    "fb_strength",
    "fb_knob",
    "fb_element",
)

# Timeouts: design.md call-site table, Req 21.16. Defaults: Req 21.17.
CALL_SITES: Mapping[str, SiteDefinition] = MappingProxyType(
    {
        site.name: site
        for site in (
            _site(
                "mutation_risk",
                1000,
                150,
                {"risk_tier": _choice("HIGH_CRITICAL"), "reversible": _score()},
            ),
            _site(
                "voice_intent",
                600,
                100,
                {
                    "kinetic_voice_intent": _choice(SAFE_DEFAULT_CHOICE),
                    "is_new_request": _bool(1.0),  # no clarification; start a new turn
                    "contains_pin_memo": _score(4),  # no memo
                    "requested_mode": _choice("NONE"),
                },
            ),
            _site(
                "claim_derivation",
                1000,
                300,
                {"claim_derivation": _choice("SPECULATIVE_EXTRAPOLATION")},
            ),
            _site(
                "span_entailment",
                1000,
                300,
                {"e_0_0": _score()},  # probability 0.0: the citation is removed
                ((SPAN_ENTAILMENT_PATTERN, "e_0_0"),),
            ),
            _site("pin_memo", 1000, 300, {"contains_pin_memo": _score(4)}),
            _site(
                "pin_superseded_by_turn",
                1000,
                300,
                {"pin_superseded_by_turn": _score()},
                ((PIN_SUPERSEDED_PATTERN, "pin_superseded_by_turn"),),
            ),
            _site(
                "behavior_contradicts_preference",
                1000,
                300,
                {"behavior_contradicts_preference": _score()},
            ),
            _site(
                "feedback_classification",
                1000,
                300,
                {name: _choice(SAFE_DEFAULT_CHOICE) for name in _FEEDBACK_QUESTIONS},
            ),
            _site(
                "text_affect",
                1000,
                300,
                {
                    "is_semantic_reask": _bool(0.0),
                    "message_stance": _choice(SAFE_DEFAULT_CHOICE),  # phone estimate unchanged
                },
            ),
        )
    }
)


def site_definition(name: str) -> SiteDefinition:
    try:
        return CALL_SITES[name]
    except KeyError:
        raise UnknownCallSite(name) from None


# --- runtime state -------------------------------------------------------------


@dataclass
class _Runtime:
    client: JevClient | None
    env: str
    timeouts_ms: dict[str, int]
    decision_log: JevDecisionLog | None = None


_degraded: set[str] = set()


def _timeouts(env: str, environ: Mapping[str, str]) -> dict[str, int]:
    result: dict[str, int] = {}
    for name, site in CALL_SITES.items():
        base = site.timeout_ms_prod if env == "prod" else site.timeout_ms_dev
        variable = f"CAPME_JEV_TIMEOUT_{name.upper()}_MS"
        override = environ.get(variable)
        if override is None:
            result[name] = base
            continue
        try:
            value = int(override)
        except ValueError:
            raise ValueError(f"{variable} must be a positive integer") from None
        if value <= 0:
            raise ValueError(f"{variable} must be a positive integer")
        result[name] = value
    return result


_runtime = _Runtime(client=None, env="test", timeouts_ms=_timeouts("test", {}))

#: Monotonic clock for the latency of a classifier call; tests replace it.
_clock = time.perf_counter


def configure(
    client: JevClient | None,
    env: str = "test",
    *,
    environ: Mapping[str, str] | None = None,
    decision_log: JevDecisionLog | None = None,
) -> None:
    """Install the client and environment (dev, test or prod) for this process.

    Timeouts come from the site table for ``env`` and may be overridden by
    ``CAPME_JEV_TIMEOUT_<SITE>_MS`` (Req 21.16). Degraded questions and
    calibration maps are cleared. With ``client=None`` every call gives defaults.
    ``decision_log`` receives one entry per call sent to the classifier.
    """

    if env not in ENVIRONMENTS:
        raise ValueError(f"env must be one of {ENVIRONMENTS}")
    timeouts = _timeouts(env, os.environ if environ is None else environ)
    if decision_log is None:
        # A client that owns a decision log (OllamaJevClient) supplies it by default.
        candidate = getattr(client, "decision_log", None)
        decision_log = candidate if isinstance(candidate, JevDecisionLog) else None
    global _runtime
    _runtime = _Runtime(
        client=client, env=env, timeouts_ms=timeouts, decision_log=decision_log
    )
    _degraded.clear()
    calibrated.clear()


def classifier_ready() -> bool:
    """True when a classifier is installed and ready to answer. Callers use it to say that a check was unavailable."""

    client = _runtime.client
    return client is not None and bool(client.ready)


def timeout_ms(site: str) -> int:
    """Effective timeout of ``site`` for the configured environment."""

    site_definition(site)
    return _runtime.timeouts_ms[site]


def mark_degraded(question: str) -> None:
    """Report ``question`` degraded (Req 21.23): its safe default replaces the classifier."""

    _degraded.add(question_key(question))


def clear_degraded(question: str) -> None:
    _degraded.discard(question_key(question))


def degraded_questions() -> frozenset[str]:
    return frozenset(_degraded)


# --- the entry point -------------------------------------------------------------


async def call(
    site: str,
    state: dict[str, Any] | str,
    questions: dict[str, JevQuestion],
) -> dict[str, JevResult]:
    """Evaluate one batch at ``site``; return one result per question, in request order.

    Never raises for classifier trouble. Raises UnknownCallSite or
    UnknownQuestion for a caller bug, before any classifier call.
    """

    definition = site_definition(site)
    defaults = {name: definition.default_for(name) for name in questions}

    to_ask = {
        name: question
        for name, question in questions.items()
        if question_key(name) not in _degraded
    }
    client = _runtime.client
    if not to_ask or client is None or not client.ready:
        return defaults

    timeout_s = timeout_ms(site) / 1000.0
    started = _clock()
    try:
        raw: object = await asyncio.wait_for(
            client.evaluate(state, to_ask, timeout_s=timeout_s), timeout=timeout_s
        )
        if not isinstance(raw, Mapping):
            raise TypeError("classifier output is not a mapping")
        answers: dict[str, JevResult] = {}
        for name in to_ask:
            answer = raw.get(name)
            if not result_is_valid(answer):
                raise ValueError(f"invalid or missing classifier output for {name!r}")
            answers[name] = calibrated.apply(name, answer)
    except NotReady:
        # The client became not ready between the check above and the call: no call was sent.
        return defaults
    except Exception as error:  # noqa: BLE001 - every failure maps to the safe default
        _log.warning("jev call site %s used safe defaults: %s", site, type(error).__name__)
        _log_decision(site, state, to_ask, defaults, _clock() - started, "", client)
        return defaults

    results = {name: answers.get(name, defaults[name]) for name in questions}
    _log_decision(site, state, to_ask, results, _clock() - started, _version(answers), client)
    return results


def _version(answers: Mapping[str, JevResult]) -> str:
    for result in answers.values():
        return result.model_version
    return SAFE_DEFAULT_MODEL_VERSION


def _log_decision(
    site: str,
    state: dict[str, Any] | str,
    asked: Mapping[str, JevQuestion],
    results: Mapping[str, JevResult],
    elapsed_s: float,
    model_version: str,
    client: JevClient,
) -> None:
    """Queue the L4 decision-log entry (Req 21.18). Never blocks, never raises (Req 21.19)."""

    log = _runtime.decision_log
    if log is None:
        return
    try:
        version = model_version or str(
            getattr(client, "last_model_version", "") or SAFE_DEFAULT_MODEL_VERSION
        )
        log.record(
            build_decision_record(
                call_site=site,
                state=state,
                questions=asked,
                results=results,
                model_version=version,
                latency_ms=elapsed_s * 1000.0,
                safe_default_applied=any(is_safe_default(r) for r in results.values()),
            )
        )
    except Exception as error:  # noqa: BLE001 - logging must not change a classification
        _log.warning("jev decision log entry not queued: %s", type(error).__name__)
