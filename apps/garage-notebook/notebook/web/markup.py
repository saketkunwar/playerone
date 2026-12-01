"""HTML that is safe by construction.

Narrations, profile text and error messages are untrusted. Every value that goes into a page passes
through ``esc`` unless it is already ``Markup``, which only this module and the page code create from
literal templates. There is no way to put a plain string into a page without it being escaped.
"""

from __future__ import annotations

import html
from collections.abc import Iterable
from typing import Any
from urllib.parse import quote


class Markup(str):
    """HTML that has already been made safe. Plain strings are never Markup by accident."""

    __slots__ = ()


def esc(value: Any) -> Markup:
    """Escape any value for use as text or inside a quoted attribute."""
    if isinstance(value, Markup):
        return value
    return Markup(html.escape("" if value is None else str(value), quote=True))


def h(template: str, *args: Any, **kwargs: Any) -> Markup:
    """Fill a literal HTML template. Every argument is escaped unless it is Markup."""
    return Markup(template.format(*(esc(a) for a in args), **{k: esc(v) for k, v in kwargs.items()}))


def join(items: Iterable[Any], separator: str = "") -> Markup:
    return Markup(separator.join(esc(i) for i in items))


def url(path: str, **params: Any) -> Markup:
    """A link to ``path`` with escaped, percent-encoded query values. Empty values are left out."""
    query = "&".join(f"{quote(str(k), safe='')}={quote(str(v), safe='')}" for k, v in params.items() if v not in (None, ""))
    return esc(f"{path}?{query}" if query else path)


def path_part(value: Any) -> str:
    """One segment of a URL path, percent-encoded."""
    return quote(str(value), safe="")


def table(headers: list[str], rows: Iterable[list[Any]], css_class: str = "") -> Markup:
    body = join(h("<tr>{}</tr>", join(h("<td>{}</td>", cell) for cell in row)) for row in rows)
    head = join(h("<th>{}</th>", name) for name in headers)
    return h('<table class="{}"><thead><tr>{}</tr></thead><tbody>{}</tbody></table>', css_class, head, body)


def badge(text: Any, kind: str = "") -> Markup:
    allowed = {"", "ok", "warn", "bad", "info"}
    return h('<span class="badge {}">{}</span>', kind if kind in allowed else "", text)
