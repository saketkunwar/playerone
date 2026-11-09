"""Source access used by the validator's provenance splice (design component 1; Req 1.10-1.12).

``validate_csp`` is synchronous, so it takes this synchronous view of a SourceStore. An
asynchronous store (``LocalFileSourceStore``) is adapted by the caller, for example by
reading the cited sources before validation.
"""

from __future__ import annotations

from typing import Protocol


class SourceRef(Protocol):
    @property
    def source_id(self) -> str: ...


class SourceReader(Protocol):
    def resolve(self, source_title: str) -> SourceRef | None: ...

    def read_bytes(self, source_id: str, start: int, end: int) -> bytes: ...

    def length(self, source_id: str) -> int: ...
