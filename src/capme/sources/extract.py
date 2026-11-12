"""Turn file bytes into snapshot text (Req 12.2, 12.4).

Text files must be valid UTF-8. A PDF becomes its extracted text with a ``[page N]`` marker
line before each page. ``SkipFile`` carries the reason shown on the Project's source page.
"""

from __future__ import annotations

import io
from dataclasses import dataclass

REASON_NOT_UTF8 = "not valid UTF-8"
REASON_NO_TEXT = "no extractable text"
REASON_TOO_LARGE = "exceeds the per-file limit"
REASON_PROJECT_FULL = "would exceed the project source limit"
REASON_UNREADABLE = "unreadable"
REASON_SYMLINK = "symlink"

TEXT_EXTENSIONS = frozenset(
    {".txt", ".md", ".markdown", ".rst", ".csv", ".json", ".yaml", ".yml", ".toml"}
)
PDF_EXTENSION = ".pdf"
DEFAULT_CODE_EXTENSIONS = frozenset(
    {
        ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".rs", ".c", ".h",
        ".cpp", ".hpp", ".cs", ".rb", ".sh", ".sql", ".html", ".css",
    }
)  # fmt: skip


class SkipFile(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class Extracted:
    text: str
    kind: str  # 'TEXT' or 'PDF_TEXT'


def page_marker(number: int) -> str:
    return f"[page {number}]"


def extract_pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as exc:
        raise SkipFile(REASON_NO_TEXT) from exc
    if not any(p.strip() for p in pages):
        raise SkipFile(REASON_NO_TEXT)
    return "".join(f"{page_marker(n)}\n{body}\n" for n, body in enumerate(pages, start=1))


def extract(data: bytes, extension: str) -> Extracted:
    """Extract snapshot text from ``data``; raise ``SkipFile`` with the reason if impossible."""
    ext = extension.lower()
    if ext == PDF_EXTENSION:
        text = extract_pdf_text(data)
        kind = "PDF_TEXT"
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SkipFile(REASON_NOT_UTF8) from exc
        kind = "TEXT"
    if not text.strip():
        raise SkipFile(REASON_NO_TEXT)
    return Extracted(text, kind)
