"""Split snapshot text into citable segments with UTF-8 byte offsets (Req 12.6, 12.10).

Segments are sentences and paragraphs, cut at sentence-ending punctuation followed by white
space, at blank lines and at form feeds, and capped at ``MAX_SEGMENT_CHARS`` characters. All
cuts are made on ``str`` indices, so every byte offset falls on a UTF-8 character boundary.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_SEGMENT_CHARS = 800

_BOUNDARY = re.compile(r"(?<=[.!?])[ \t\r\n\f\v]+|\n[ \t\r]*\n[ \t\r\n]*|\f")


@dataclass(frozen=True)
class Segment:
    byte_start: int
    byte_end: int
    text: str


def _units(text: str) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    pos = 0
    for m in _BOUNDARY.finditer(text):
        out.append((pos, m.start()))
        pos = m.end()
    out.append((pos, len(text)))
    return out


def segment_text(text: str, *, max_chars: int = MAX_SEGMENT_CHARS) -> list[Segment]:
    """Segments of ``text`` in document order; offsets index ``text.encode("utf-8")``."""
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    pieces: list[tuple[int, int]] = []
    for a, b in _units(text):
        chunk = text[a:b]
        lead = len(chunk) - len(chunk.lstrip())
        a += lead
        b = a + len(chunk.strip())
        while a < b:
            end = min(b, a + max_chars)
            pieces.append((a, end))
            a = end
    out: list[Segment] = []
    last_idx = 0
    last_byte = 0
    for a, b in pieces:
        start_byte = last_byte + len(text[last_idx:a].encode("utf-8"))
        end_byte = start_byte + len(text[a:b].encode("utf-8"))
        out.append(Segment(start_byte, end_byte, text[a:b]))
        last_idx, last_byte = b, end_byte
    return out


def line_segments(text: str) -> list[Segment]:
    """One segment per line, newline included, with exact UTF-8 byte offsets (DA-6)."""
    out: list[Segment] = []
    pos = 0
    for line in text.splitlines(keepends=True):
        size = len(line.encode("utf-8"))
        out.append(Segment(pos, pos + size, line))
        pos += size
    return out
