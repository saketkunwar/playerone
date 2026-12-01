"""What a model may propose: items that each carry the exact words they rest on."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictFloat, StrictInt, StrictStr

MAX_ITEMS = 12
MAX_QUOTE_CHARS = 200
MAX_WORD_CHARS = 30


class ProposedItem(BaseModel):
    """One change or measurement the model read in the narration.

    ``variable`` is a variable id of the profile. A number or a choice word goes in ``new`` (for a
    measurement, ``new`` is the measured value). ``old`` is set only when the quote states it.
    ``quote`` is copied from the narration and must appear in it exactly.
    """

    model_config = ConfigDict(extra="forbid")

    kind: Literal["change", "measurement"]
    variable: StrictStr = Field(min_length=1, max_length=40)
    new: StrictInt | StrictFloat | StrictStr
    old: StrictInt | StrictFloat | StrictStr | None = None
    quote: StrictStr = Field(min_length=1, max_length=MAX_QUOTE_CHARS)
    # Speech repair: a word of the quote that looks misheard, and the word probably meant. Code checks both.
    misheard: StrictStr | None = Field(default=None, max_length=MAX_WORD_CHARS)
    meant: StrictStr | None = Field(default=None, max_length=MAX_WORD_CHARS)


class Proposal(BaseModel):
    """The model's whole answer for one narration. An empty list is a valid answer."""

    model_config = ConfigDict(extra="forbid")

    items: list[ProposedItem] = Field(default_factory=list, max_length=MAX_ITEMS * 4)
