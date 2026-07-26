"""Suchprovider (SPEC_SPRINT3 §2/§7): Protokoll + DuckDuckGo-HTML (keylos)
+ Brave Search API (Key via ``VERITAS_BRAVE_API_KEY``).

Austauschbar über ``VERITAS_SEARCH_PROVIDER`` (``brave`` | ``duckduckgo``).
Default: Brave, wenn ein Key gesetzt ist, sonst DuckDuckGo. Der Provider
liefert nur URLs + Snippets; Bewertung und Fetch passieren in classify.py
bzw. verify.py.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from html.parser import HTMLParser

from .fetch import _ssl_context

logger = logging.getLogger(__name__)

SEARCH_TIMEOUT = 20
MAX_RESULTS = 8


@dataclass
class SearchResult:
    url: str
    title: str
    snippet: str


class SearchError(RuntimeError):
    """Verständlicher Suchfehler."""


class _DDGLinkParser(HTMLParser):
    """Extrahiert Ergebnis-Links aus der DuckDuckGo-HTML-Antwort."""

    def __init__(self) -> None:
        super().__init__()
        self.results: list[SearchResult] = []
        self._in_link = False
        self._current_url = ""
        self._current_text: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag != "a":
            return
        attr = dict(attrs)
        classes = attr.get("class", "")
        if "result__a" not in classes:
            return
        href = attr.get("href", "")
        # DDG leitet über /l/?uddg=<url> um
        if "uddg=" in href:
            parsed = urllib.parse.urlparse(href)
            qs = urllib.parse.parse_qs(parsed.query)
            href = qs.get("uddg", [href])[0]
        if href.startswith("http"):
            self._in_link = True
            self._current_url = href
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._in_link:
            self.results.append(
                SearchResult(
                    url=self._current_url,
                    title="".join(self._current_text).strip(),
                    snippet="",
                )
            )
            self._in_link = False

    def handle_data(self, data: str) -> None:
        if self._in_link:
            self._current_text.append(data)


class DuckDuckGoHTMLProvider:
    """Keylose Suche über den DuckDuckGo-HTML-Endpunkt (stdlib only)."""

    name = "duckduckgo"

    def search(self, query: str, max_results: int = MAX_RESULTS) -> list[SearchResult]:
        url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode(
            {"q": query}
        )
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "VeritasTrustLayer/0.3"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=SEARCH_TIMEOUT) as resp:
                html = resp.read(500_000).decode("utf-8", errors="replace")
        except Exception as exc:
            raise SearchError(f"Suche fehlgeschlagen: {exc}") from exc
        parser = _DDGLinkParser()
        try:
            parser.feed(html)
        except Exception:
            pass
        results = parser.results[:max_results]
        logger.info("Suche '%s' → %d Treffer", query, len(results))
        return results


class BraveSearchProvider:
    """Brave Search API (REST-JSON, stdlib only, Key via Env).

    Endpoint: https://api.search.brave.com/res/v1/web/search
    Auth: Header ``X-Subscription-Token``. Der Key wird ausschließlich
    aus ``VERITAS_BRAVE_API_KEY`` gelesen — nie als Argument, nie geloggt.
    """

    name = "brave"
    ENDPOINT = "https://api.search.brave.com/res/v1/web/search"

    def __init__(self, api_key: str | None = None) -> None:
        key = api_key or os.environ.get("VERITAS_BRAVE_API_KEY", "")
        if not key:
            raise SearchError(
                "Brave-Provider ohne Key: VERITAS_BRAVE_API_KEY nicht gesetzt."
            )
        self._key = key

    def search(self, query: str, max_results: int = MAX_RESULTS) -> list[SearchResult]:
        url = self.ENDPOINT + "?" + urllib.parse.urlencode(
            {"q": query, "count": min(max_results, 20), "safesearch": "moderate"}
        )
        request = urllib.request.Request(
            url,
            headers={
                "Accept": "application/json",
                "Accept-Encoding": "gzip",
                "X-Subscription-Token": self._key,
                "User-Agent": "VeritasTrustLayer/0.3",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=SEARCH_TIMEOUT, context=_ssl_context()
            ) as resp:
                import gzip

                raw = resp.read(1_000_000)
                if resp.headers.get("Content-Encoding") == "gzip":
                    raw = gzip.decompress(raw)
                data = json.loads(raw.decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise SearchError(
                    f"Brave-Key abgelehnt (HTTP {exc.code}) — Key prüfen."
                ) from exc
            if exc.code == 429:
                raise SearchError(
                    "Brave-Rate-Limit/Guthaben erreicht (HTTP 429)."
                ) from exc
            raise SearchError(f"Brave-Suche HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise SearchError(f"Brave-Suche fehlgeschlagen: {exc}") from exc

        results = [
            SearchResult(
                url=item.get("url", ""),
                title=item.get("title", ""),
                snippet=item.get("description", ""),
            )
            for item in (data.get("web") or {}).get("results", [])
            if item.get("url", "").startswith("http")
        ][:max_results]
        logger.info("Brave-Suche '%s' → %d Treffer", query, len(results))
        return results


def get_provider():
    """Provider-Auswahl: explizit via ``VERITAS_SEARCH_PROVIDER``
    (``brave`` | ``duckduckgo``); ohne Angabe Brave, wenn ein Key
    gesetzt ist, sonst DuckDuckGo (keylos)."""
    name = os.environ.get("VERITAS_SEARCH_PROVIDER", "").lower()
    if not name:
        name = "brave" if os.environ.get("VERITAS_BRAVE_API_KEY") else "duckduckgo"
    if name == "brave":
        return BraveSearchProvider()
    if name == "duckduckgo":
        return DuckDuckGoHTMLProvider()
    raise SearchError(f"Unbekannter Suchprovider: {name!r}")
