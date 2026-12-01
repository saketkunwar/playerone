"""Turn a rendered audit page into a page that works as a plain file: no form, links that point at files.

The audit UI renders pages for a server with a login. For the static replay site the same pages are
rendered once from a recording, and this module rewrites them: every ``<form>`` is dropped, every link
is rewritten by a mapper (or turned into plain text when it has no static page). The server's own
pages are never touched, so they are the same as before by construction.

The parser keeps entities and attribute order as they are, so a page with no form and no link to
rewrite comes back unchanged (see the tests).
"""

from __future__ import annotations

import html
from collections.abc import Callable
from html.parser import HTMLParser

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}

# Maps the href found in a page to the href to use, or None when there is no static page for it.
LinkMapper = Callable[[str], str | None]


class _Rewriter(HTMLParser):
    def __init__(self, mapper: LinkMapper) -> None:
        super().__init__(convert_charrefs=False)
        self.mapper = mapper
        self.out: list[str] = []
        self.form_depth = 0
        self.anchors: list[bool] = []  # per open <a>: True when it was kept as a link

    def _attrs(self, attrs: list[tuple[str, str | None]]) -> str:
        parts = []
        for name, value in attrs:
            parts.append(name if value is None else f'{name}="{html.escape(value, quote=True)}"')
        return (" " + " ".join(parts)) if parts else ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "form":
            self.form_depth += 1
            return
        if self.form_depth:
            return
        if tag == "a":
            href = next((v for n, v in attrs if n == "href"), None)
            target = self.mapper(href) if href is not None else None
            if target is None:
                self.anchors.append(False)
                self.out.append('<span class="muted">')
                return
            self.anchors.append(True)
            attrs = [(n, target if n == "href" else v) for n, v in attrs]
        self.out.append(f"<{tag}{self._attrs(attrs)}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "form" or self.form_depth:
            return
        self.out.append(f"<{tag}{self._attrs(attrs)}>")

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self.form_depth = max(self.form_depth - 1, 0)
            return
        if self.form_depth or tag in VOID:
            return
        if tag == "a":
            kept = self.anchors.pop() if self.anchors else True
            self.out.append("</a>" if kept else "</span>")
            return
        self.out.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if not self.form_depth:
            self.out.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self.form_depth:
            self.out.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        if not self.form_depth:
            self.out.append(f"&#{name};")

    def handle_decl(self, decl: str) -> None:
        self.out.append(f"<!{decl}>")

    def handle_comment(self, data: str) -> None:
        pass  # comments are not part of the page


def staticize(page: str, mapper: LinkMapper) -> str:
    """The page without its forms, with each link rewritten by ``mapper``."""
    parser = _Rewriter(mapper)
    parser.feed(page)
    parser.close()
    return "".join(parser.out)
