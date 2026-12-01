"""Answering a question the speaker asks.

Two kinds of answer, and the answer always says which:

- **notebook**: the answer rests on stored spans of this project. The model names the spans (their
  ids) and the verifier checks that the ids exist and that every number in the answer appears in
  those spans, in the question, or is a run number of a cited span. An answer that fails is not
  given as a notebook answer: it is spoken as "could not check this".
- **advice**: general knowledge from the model ("which wood in Nepal"). It cites nothing, is spoken
  with a label, is never stored as a value and cannot change a run.

The model is never asked to record anything here, and it never decides whether a run has a conflict.
With the model off or unreachable, ``unavailable`` is returned and the caller keeps the words as a note.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import repair, spoken as speech
from .intent import Question
from .llm.client import LLMUnavailable
from .llm.fallback import Proposer
from .profiles import Profile
from .state import span_kind
from .storage import StoredRun

ANSWER_PROMPT_VERSION = "answer-v3"
MAX_FACT_CHARS = 6000  # newest facts are kept when the notebook is longer
MAX_ANSWER_WORDS = 170  # the full answer; a longer one is kept only up to its last whole sentence
MAX_QUESTIONS = 4

LABELS = {
    "notebook": "From your notebook: ",
    "advice": "General advice, not from your notebook: ",
    "unverified": "I could not check this against your notebook: ",
}

_NUMBER = re.compile(r"\d+(?:\.\d+)?")

_INSTRUCTIONS = """You are the voice assistant of a workshop notebook. The speaker is building something and asked questions.
Below are the facts the notebook holds for this project, one per line, each with an id in square brackets.

Answer with one JSON object and nothing else: {"answers": [ ... ]}. Give one item per question, in order. Each item has:
  "n":      the question's number
  "kind":   "notebook" or "advice"
  "answer": the full answer in plain words, at most 150 words, no markdown. For a request for a plan
            or steps, give at most 6 short numbered steps written as "1. ... 2. ...", each with a tool or
            material when it matters, and add one short safety sentence when a step uses a sharp or powered tool.
  "spoken": a summary of the answer for the ear: at most 28 words, whole sentences, the main point first.
            Use only numbers that appear in "answer".
  "cites":  for "notebook", the ids of the facts the answer rests on; for "advice", []
  "heard":  optional, {"said": "...", "meant": "..."}. The words come from a speech recogniser, which mishears
            ("food" for "wood", "take" for "thick", "hamel" for "hammer"). If a word of the speaker's words makes no
            sense for this project but a similar sounding word does, answer for the word meant and fill "heard"
            with the word exactly as written and the word you took it as. Never use it for numbers.

Rules:
- Use "notebook" only when the answer is stated in the facts. Copy numbers exactly as the facts give them.
- If the facts do not answer it, use "advice": answer from general knowledge, briefly, and say what you assume.
- When asked whether a size or value is right, say plainly whether it is sensible, give the usual range for
  that kind of thing in metric units, say what looks wrong and what you would use instead, and name anything
  you would still need to know. Do not just say it is noted. A value far outside what is possible is a mistake: say so.
- Never claim the speaker did or measured something that no fact says.
- Do not change, add or correct facts. You only answer."""


@dataclass(frozen=True)
class Fact:
    id: str
    run: int
    line: str  # what the model is shown
    text: str  # the speaker's words and the stored value, for checking numbers


@dataclass
class Answer:
    question: str
    kind: str  # notebook, advice, unverified or unavailable
    answer: str
    cites: list[str] = field(default_factory=list)
    reason: str | None = None  # why it is unverified or unavailable
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_s: float | None = None
    cached: bool | None = None
    summary: str | None = None  # the model's short spoken version of ``answer``
    heard: tuple[str, str] | None = None  # (said, meant): a word taken as another one, checked by code
    repaired_from: dict[str, Any] | None = None  # set when the owner corrected an earlier sentence
    kind_asked: str = "question"  # question, request or critique

    @property
    def full(self) -> str:
        """The whole answer with its label: what the screen shows."""
        if self.kind == "unavailable":
            return self.answer
        return LABELS[self.kind] + self._took() + self.answer

    def _took(self, short: bool = False) -> str:
        """The note that a word was repaired. ``short`` is the form that is said aloud."""
        if self.repaired_from:
            fixed = self.repaired_from
            if short:
                return f"Using \u201c{fixed['meant']}\u201d for \u201c{fixed['wrong']}\u201d. "
            return f"Replaying your earlier question with \u201c{fixed['meant']}\u201d for \u201c{fixed['wrong']}\u201d. "
        if self.heard:
            return f"I took \u201c{self.heard[0]}\u201d as \u201c{self.heard[1]}\u201d. "
        return ""

    @property
    def spoken(self) -> str:
        """What is said aloud: the label and a summary, never the answer cut off."""
        if self.kind == "unavailable":
            return self.answer
        lead = LABELS[self.kind] + self._took(short=True)
        room = speech.MAX_SPOKEN_WORDS - speech.words(lead)
        return lead + speech.compose(self.answer, self.summary, max(room, 12))

    def record(self) -> dict[str, Any]:
        """The JSON form: what the app shows and what the event log keeps."""
        return {
            "question": self.question, "kind": self.kind, "asked": self.kind_asked, "answer": self.answer,
            "heard": list(self.heard) if self.heard else None, "repaired_from": self.repaired_from,
            "full": self.full, "spoken": self.spoken, "chunks": speech.chunks(self.full),
            "cites": self.cites, "reason": self.reason, "model": self.model,
            "input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
            "latency_s": None if self.latency_s is None else round(self.latency_s, 3), "cached": self.cached,
        }


def unavailable(question: str, reason: str) -> Answer:
    said = (
        "I cannot answer questions right now because the model is off."
        if reason == "model_off"
        else "I could not reach the model, so I did not answer."
    )
    return Answer(question, "unavailable", f"{said} I kept your words as a note.", reason=reason)


# ---- the facts the model is shown -------------------------------------------------------------------


def build_facts(runs: list[StoredRun], profile: Profile, limit: int = MAX_FACT_CHARS) -> list[Fact]:
    """Every stated change, measurement and note of the project's runs, oldest first.

    When the notebook is longer than ``limit`` characters the oldest facts are left out, so the model
    is shown the most recent work.
    """
    facts: list[Fact] = []
    for run in sorted(runs, key=lambda r: r.run_number):
        for span in run.csp.provenance_ledger:
            kind = span_kind(span)
            if kind not in ("change", "meas", "note") or span.value is None:
                continue
            said = " ".join((span.text or "").split())
            if kind == "note":
                what = f"note ({(span.claim_predicate or '').removeprefix('note_')})"
                value = span.value
            else:
                variable = profile.variable(span.claim_predicate or "")
                label = variable.label if variable else (span.claim_predicate or "value").replace("_", " ")
                unit = f" {variable.unit}" if variable and variable.unit else ""
                what = f"{'set' if kind == 'change' else 'measured'} {label} = {_plain(span.value)}{unit}"
                value = span.value
            line = f'[{span.span_id}] run {run.run_number}: {what}; said: "{said[:160]}"'
            facts.append(Fact(span.span_id, run.run_number, line, f"{said} {value}"))
    total, kept = 0, []
    for fact in reversed(facts):
        total += len(fact.line) + 1
        if total > limit:
            break
        kept.append(fact)
    return list(reversed(kept))


def _plain(value: str) -> str:
    try:
        number = float(value)
    except ValueError:
        return value
    return f"{number:g}"


def system_prompt(profile: Profile, project_name: str) -> str:
    return (
        f"{_INSTRUCTIONS}\n\nProject: {project_name}. Kind of project: {profile.name}. {profile.description}".strip()
        + f"\n(prompt {ANSWER_PROMPT_VERSION})"
    )


def user_prompt(facts: list[Fact], narration: str, questions: list[Question]) -> str:
    listed = "\n".join(f"{i}. {q.text}" for i, q in enumerate(questions, start=1))
    held = "\n".join(f.line for f in facts) or "(the notebook is empty)"
    return f"Facts:\n{held}\n\nThe speaker said: {narration.strip()}\n\nQuestions:\n{listed}"


# ---- reading and checking the model's reply ---------------------------------------------------------


def parse_reply(text: str) -> list[dict[str, Any]] | None:
    body = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", body, re.DOTALL)
    if fenced:
        body = fenced.group(1).strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        return None
    try:
        data = json.loads(body[start : end + 1])
    except ValueError:
        return None
    items = data.get("answers") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        return None
    return list(items)


def _whole(text: str) -> str:
    """The text, or when it is too long its leading whole sentences. It is never cut mid-sentence."""
    if speech.words(text) <= MAX_ANSWER_WORDS:
        return text
    return speech.whole_sentences(text, MAX_ANSWER_WORDS)


def _numbers(text: str) -> set[float]:
    return {float(m) for m in _NUMBER.findall(text)}


def _heard(item: dict[str, Any], words: str) -> tuple[str, str] | None:
    """The model's "I took X as Y", kept only when X is in the speaker's words and sounds like Y."""
    claim = item.get("heard")
    if not isinstance(claim, dict):
        return None
    said, meant = claim.get("said"), claim.get("meant")
    if isinstance(said, str) and isinstance(meant, str) and repair.plausible_repair(words, said.strip(), meant.strip()):
        return said.strip(), meant.strip()
    return None


def _made(question: Question, summary: str | None, heard: tuple[str, str] | None) -> Callable[..., Answer]:
    def make(kind: str, answer: str, cites: list[str] | None = None, reason: str | None = None) -> Answer:
        return Answer(
            question.text, kind, answer, cites or [], reason, summary=summary, kind_asked=question.kind, heard=heard
        )

    return make


def check(item: dict[str, Any], question: Question, facts: dict[str, Fact], narration: str = "") -> Answer:
    """One model item as an answer of a kind the notebook stands behind (or says it cannot)."""
    raw = item.get("answer")
    answer = _whole(" ".join(raw.split())) if isinstance(raw, str) else ""
    said = item.get("spoken")
    summary = " ".join(said.split()) if isinstance(said, str) and said.strip() else None
    if not answer:
        return Answer(question.text, "unavailable", "I did not get an answer to that.", reason="empty_answer")
    kind = item.get("kind")
    sent = item.get("cites")
    cites: list[Any] = sent if isinstance(sent, list) else []
    made = _made(question, summary, _heard(item, f"{question.text} {narration}"))
    if kind != "notebook":
        return made("advice", answer)  # advice cites nothing, whatever the model sent
    ids = [c for c in cites if isinstance(c, str)]
    if not ids:
        return made("unverified", answer, reason="no_citation")
    unknown = [c for c in ids if c not in facts]
    if unknown:
        return made("unverified", answer, reason="unknown_citation")
    allowed = _numbers(question.text)
    for cited in ids:
        allowed |= _numbers(facts[cited].text)
        allowed.add(float(facts[cited].run))
    stray = _numbers(answer) - allowed
    if stray:
        return made("unverified", answer, ids, reason="number_not_in_citation")
    return made("notebook", answer, ids)


def answer_questions(
    proposer: Proposer, profile: Profile, project_name: str, runs: list[StoredRun], narration: str,
    questions: list[Question],
) -> list[Answer]:
    """Ask the model once about all the questions of a narration. Never raises."""
    questions = questions[:MAX_QUESTIONS]
    facts = build_facts(runs, profile)
    by_id = {f.id: f for f in facts}
    system, user = system_prompt(profile, project_name), user_prompt(facts, narration, questions)
    try:
        reply = proposer.ask(system, user)
    except LLMUnavailable as exc:
        return [unavailable(q.text, exc.code) for q in questions]
    parsed = parse_reply(reply.text)
    if parsed is None:
        forget = getattr(proposer.completer, "forget", None)
        if forget is not None:  # a reply that is not the requested JSON is not worth keeping
            forget(system, user)
        return [unavailable(q.text, "bad_reply") for q in questions]
    items: list[dict[str, Any]] = parsed
    answers: list[Answer] = []
    for index, question in enumerate(questions, start=1):
        item = next((i for i in items if i.get("n") == index), items[index - 1] if index <= len(items) else {})
        found = check(item, question, by_id, narration)
        found.model, found.cached = reply.model, reply.cached
        found.input_tokens, found.output_tokens, found.latency_s = reply.input_tokens, reply.output_tokens, reply.latency_s
        answers.append(found)
    return answers
