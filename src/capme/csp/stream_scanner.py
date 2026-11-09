"""Incremental scanner for the LLM's CSP stream (design component 2, D-3; Req 2.4-2.7).

A character state machine tracks string and escape state, bracket nesting, and the layout of
the root object (key, colon, value, comma). It is chunking-invariant: feeding a document in
any consecutive pieces yields the same events.

Event contents:
    FIELD_COMPLETE: ``key`` and ``raw`` (raw JSON text of the completed top-level value).
    DRAFT_EARCON: ``key`` is ``earcon_cue`` and ``raw`` is the decoded Earcon name.
    DOCUMENT_COMPLETE: the root object closed. Only whitespace and one closing fence may follow.
    SCAN_ERROR: ``raw`` is the reason. The scanner then ignores all input.
"""

from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from capme.csp.models import Earcon
from capme.csp.validator import FENCE

_FIRST_CUE = re.compile(r'\{\s*"earcon_cue"\s*:\s*("(?:[^"\\]|\\.)*")')
_OPENERS = {"}": "{", "]": "["}
_WS = " \t\n\r"
_CLOSING_FENCE = "```"

# Phases of the scanner.
_HEAD, _FIRST_KEY, _KEY, _COLON, _VALUE, _TAIL, _DONE = range(7)


class ScanEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: Literal["DRAFT_EARCON", "FIELD_COMPLETE", "DOCUMENT_COMPLETE", "SCAN_ERROR"]
    key: str | None = None
    raw: str | None = None


class CspStreamScanner:
    def __init__(self) -> None:
        self._phase = _HEAD
        self._text = ""  # text before the root object, or after it
        self._stack: list[str] = []
        self._in_string = False
        self._escaped = False
        self._is_key = False
        self._chars: list[str] = []  # characters of the current string
        self._key = ""  # key of the top-level value being collected
        self._raw: list[str] = []  # raw text of that value
        self._fields = 0
        self._draft_possible = False

    def feed(self, delta: str) -> list[ScanEvent]:
        events: list[ScanEvent] = []
        for char in delta:
            if self._phase == _DONE:
                break
            self._step(char, events)
        return events

    def finish(self) -> list[ScanEvent]:
        events: list[ScanEvent] = []
        if self._phase == _TAIL and self._text.strip(_WS) in ("", _CLOSING_FENCE):
            self._phase = _DONE
        elif self._phase != _DONE:
            self._fail("incomplete document", events)
        return events

    def _fail(self, reason: str, events: list[ScanEvent]) -> None:
        self._phase = _DONE
        events.append(ScanEvent(kind="SCAN_ERROR", raw=reason))

    def _step(self, char: str, events: list[ScanEvent]) -> None:
        if self._phase == _HEAD:
            self._head(char, events)
        elif self._phase == _TAIL:
            self._tail(char, events)
        elif self._in_string:
            self._string_char(char, events)
        elif self._phase == _VALUE:
            self._value_char(char, events)
        else:
            self._member_char(char, events)

    def _head(self, char: str, events: list[ScanEvent]) -> None:
        if char != "{":
            self._text += char
        elif self._text.strip(_WS) in ("", FENCE):
            self._phase = _FIRST_KEY
            self._stack.append(char)
        else:
            self._fail("text before the JSON object", events)

    def _tail(self, char: str, events: list[ScanEvent]) -> None:
        self._text += char
        if not _CLOSING_FENCE.startswith(self._text.strip(_WS)):
            self._fail("text after the JSON object", events)

    def _begin_string(self, is_key: bool) -> None:
        self._in_string = True
        self._is_key = is_key
        self._chars = []

    def _member_char(self, char: str, events: list[ScanEvent]) -> None:
        """Between members: expecting a key, a colon, or the end of an empty object."""
        if char in _WS:
            return
        if char == '"' and self._phase in (_FIRST_KEY, _KEY):
            self._begin_string(is_key=True)
        elif char == ":" and self._phase == _COLON:
            self._phase = _VALUE
            self._raw = []
            self._draft_possible = self._fields == 0 and self._key == "epistemic_summary"
        elif char == "}" and self._phase == _FIRST_KEY:
            self._complete(events)
        else:
            self._fail("unexpected character", events)

    def _complete(self, events: list[ScanEvent]) -> None:
        self._phase = _TAIL
        self._text = ""
        events.append(ScanEvent(kind="DOCUMENT_COMPLETE"))

    def _value_char(self, char: str, events: list[ScanEvent]) -> None:
        if len(self._stack) == 1 and char in ",}":
            self._end_field(char, events)
            return
        self._raw.append(char)
        if char == '"':
            self._begin_string(is_key=False)
        elif char in "{[":
            self._stack.append(char)
        elif char in _OPENERS and self._stack.pop() != _OPENERS[char]:
            self._fail("mismatched bracket", events)

    def _end_field(self, char: str, events: list[ScanEvent]) -> None:
        raw = "".join(self._raw).strip(_WS)
        if not raw:
            self._fail("missing value", events)
            return
        events.append(ScanEvent(kind="FIELD_COMPLETE", key=self._key, raw=raw))
        self._fields += 1
        self._draft_possible = False
        if char == ",":
            self._phase = _KEY
        else:
            self._complete(events)

    def _string_char(self, char: str, events: list[ScanEvent]) -> None:
        if not self._is_key:
            self._raw.append(char)
        if self._escaped or char != '"':
            self._escaped = not self._escaped and char == "\\"
            self._chars.append(char)
            return
        self._in_string = False
        if self._is_key:
            self._end_key(events)
        elif self._draft_possible and len(self._stack) == 2:
            self._check_draft(events)

    def _end_key(self, events: list[ScanEvent]) -> None:
        try:
            self._key = json.loads('"' + "".join(self._chars) + '"')
        except ValueError:
            self._fail("invalid key", events)
            return
        self._phase = _COLON

    def _check_draft(self, events: list[ScanEvent]) -> None:
        """Called when a string closes at depth 2 inside the first top-level value."""
        so_far = "".join(self._raw).strip(_WS)
        match = _FIRST_CUE.fullmatch(so_far)
        if match is None:
            self._draft_possible = ":" not in so_far
            return
        self._draft_possible = False
        try:
            cue = Earcon(json.loads(match[1]))
        except ValueError:
            return
        events.append(ScanEvent(kind="DRAFT_EARCON", key="earcon_cue", raw=cue.value))
