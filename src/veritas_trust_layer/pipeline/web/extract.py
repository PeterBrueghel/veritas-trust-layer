"""HTML→Text-Extraktion (SPEC_SPRINT3 §2/§4).

Reine stdlib-Lösung (html.parser): entfernt script/style/head, löst
Entities auf, normalisiert Whitespace. Kein JS, kein externer Parser,
keine Code-Ausführung.
"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser

from ..sanitize import sanitize_document

_SKIP_TAGS = {"script", "style", "head", "noscript", "template", "svg"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag in _SKIP_TAGS:
            self._skip_depth += 1
        elif tag in ("p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "section", "article"):
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0:
            self.parts.append(data)


_WS_RE = re.compile(r"[ \t]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


def html_to_text(html: str, max_chars: int = 100_000) -> str:
    """Extrahiert lesbaren Text aus HTML (gekappt bei max_chars).

    Läuft durch den Sanitizer: Steuerungsmuster in Web-Funden (Rang 4)
    werden neutralisiert, bevor sie als Evidence oder Draft-Kontext
    landen.
    """
    parser = _TextExtractor()
    try:
        parser.feed(html[:500_000])
    except Exception:
        # Kaputtes HTML darf die Verifikation nicht kippen
        pass
    text = unescape("".join(parser.parts))
    lines = [_WS_RE.sub(" ", line).strip() for line in text.splitlines()]
    text = "\n".join(line for line in lines if line)
    text = _BLANK_LINES_RE.sub("\n\n", text)
    return sanitize_document(text, source_id="web").text[:max_chars]


class PDFExtractionError(RuntimeError):
    """Verständlicher PDF-Fehler (kein pypdf, kaputtes PDF, verschlüsselt)."""


def pdf_to_text(
    data: bytes, max_pages: int = 40, max_chars: int = 100_000
) -> str:
    """Extrahiert Text aus einem PDF via pypdf (erste max_pages Seiten).

    Wirft PDFExtractionError bei fehlendem pypdf oder unlesbarem PDF.
    """
    import io

    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise PDFExtractionError(
            "pypdf nicht installiert — PDF-Support nicht verfügbar."
        ) from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PDFExtractionError("PDF ist verschlüsselt.")
        parts: list[str] = []
        for page in reader.pages[:max_pages]:
            parts.append(page.extract_text() or "")
        text = "\n\n".join(p for p in parts if p.strip())
    except PDFExtractionError:
        raise
    except Exception as exc:
        raise PDFExtractionError(f"PDF nicht lesbar: {exc}") from exc
    return sanitize_document(text, source_id="web-pdf").text[:max_chars]
