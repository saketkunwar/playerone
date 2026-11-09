"""L1 session memory (design component 17; Req 20.1, 20.4, 20.5, 20.9).

In-process dicts keyed by ``session_id``. Everything here is cleared when the session
ends (``SessionMemory.end_session``). All methods are synchronous and do no I/O, so
they stay far inside the 5 ms p95 budget.

``PkmReplica`` is the backend's read-only copy of the Android L2 PersonalKnowledgeModel
and ALWAYS rules. It is a replica, not a home tier (Req 20.8).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Literal

from pydantic import UUID4, BaseModel, ConfigDict, Field, JsonValue, StrictInt, StrictStr

from capme.csp.models import CSP, AffectEstimate


class SessionMemory:
    """Per-session L1 state. The dicts are public; the key is always ``session_id``."""

    def __init__(self) -> None:
        self.current_csp: dict[str, CSP] = {}
        self.cognitive_mode: dict[str, str] = {}  # CognitiveMode value
        self.affect: dict[str, AffectEstimate] = {}
        self.this_once: dict[str, dict[str, JsonValue]] = {}  # knob -> THIS_ONCE override
        self.dialogue: dict[str, dict[str, Any]] = {}
        self.bandit: dict[str, dict[str, Any]] = {}

    def _tables(self) -> tuple[dict[str, Any], ...]:
        return (
            self.current_csp,
            self.cognitive_mode,
            self.affect,
            self.this_once,
            self.dialogue,
            self.bandit,
        )

    def session_ids(self) -> set[str]:
        return {sid for table in self._tables() for sid in table}

    def end_session(self, session_id: str) -> None:
        """Drop every L1 item of one session; other sessions are untouched."""
        for table in self._tables():
            table.pop(session_id, None)

    def clear(self) -> None:
        for table in self._tables():
            table.clear()


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PkmItem(_Frozen):
    concept_key: Annotated[str, Field(min_length=1, max_length=200)]
    aliases: tuple[str, ...] = ()
    volatility_class: Literal["CORE", "ARCH", "TRANSIENT"]
    f0: Annotated[float, Field(ge=0, le=1)]
    t0_ms: StrictInt


class PkmDocument(_Frozen):
    schema_version: Literal[1] = 1
    items: tuple[PkmItem, ...] = ()


class AlwaysRule(_Frozen):
    rule_id: UUID4
    knob: Literal["headline_words", "option_count", "detail_depth", "pacing"]
    value: StrictInt | StrictStr
    created_at: StrictInt
    source: dict[str, str]


class PkmReplica:
    """Read-only replica of the L2 PKM and ALWAYS rules, replaced whole by each snapshot."""

    def __init__(self) -> None:
        self._pkm: PkmDocument | None = None
        self._rules: tuple[AlwaysRule, ...] = ()

    def replace(self, pkm: PkmDocument, always_rules: Sequence[AlwaysRule]) -> None:
        self._pkm = pkm
        self._rules = tuple(always_rules)

    def clear(self) -> None:
        self._pkm = None
        self._rules = ()

    @property
    def has_snapshot(self) -> bool:
        return self._pkm is not None

    @property
    def pkm(self) -> PkmDocument:
        """The latest snapshot, or an empty PKM when none was received (Req 20.5)."""
        return self._pkm if self._pkm is not None else PkmDocument()

    @property
    def always_rules(self) -> tuple[AlwaysRule, ...]:
        return self._rules
