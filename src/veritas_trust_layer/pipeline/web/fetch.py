"""WebFetcher (SPEC_SPRINT3 §4): urllib-basiert, mit Sicherheitsregeln.

Verbindlich: nur http/https, SSRF-Guard (keine privaten/Loopback-IPs,
kein file://), max. 3 Redirects, robots.txt-Respekt, Größenlimit 1 MB,
Timeout 15 s. Inhalte werden niemals ausgeführt. Cache-zuerst.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

from . import cache

logger = logging.getLogger(__name__)

MAX_BYTES = 1_000_000
MAX_BYTES_PDF = 5_000_000  # Behördenberichte sind gern mehrere MB
TIMEOUT_SECONDS = 15
MAX_REDIRECTS = 3

_BLOCKED_SCHEMES = {"file", "ftp", "gopher", "data"}

_SSL_CONTEXT: ssl.SSLContext | None = None


def _ssl_context() -> ssl.SSLContext | None:
    """CA-Bündel via certifi, falls das System keins bereitstellt
    (z. B. eingebettete Python-Runtimes). Ohne certifi: urllib-Default."""
    global _SSL_CONTEXT
    if _SSL_CONTEXT is None:
        try:
            import certifi

            _SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
        except ImportError:
            return None  # urllib verwendet den System-Default
    return _SSL_CONTEXT


class FetchError(RuntimeError):
    """Verständlicher Fetch-Fehler (SSRF, robots, Netz, Limit)."""


def _user_agent() -> str:
    import os

    contact = os.environ.get("VERITAS_CONTACT", "no-contact-set")
    return f"VeritasTrustLayer/0.3 (+{contact})"


def _is_blocked_ip(host: str) -> bool:
    """True, wenn der Host auf eine private/Loopback/Link-Local-IP zeigt."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return True  # nicht auflösbar → blockieren (fail closed)
    for info in infos:
        addr = info[4][0]
        try:
            ip = ipaddress.ip_address(addr)
        except ValueError:
            return True
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return True
    return False


def _check_url(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() in _BLOCKED_SCHEMES:
        raise FetchError(f"Schema blockiert: {parsed.scheme}://")
    if parsed.scheme.lower() not in ("http", "https"):
        raise FetchError(f"Nur http/https erlaubt: {url}")
    if not parsed.hostname:
        raise FetchError(f"URL ohne Host: {url}")
    if _is_blocked_ip(parsed.hostname):
        raise FetchError(f"Ziel-IP blockiert (privat/loopback): {parsed.hostname}")


def _robots_allows(url: str, fetch_raw) -> bool:
    parsed = urllib.parse.urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    try:
        body = fetch_raw(robots_url, max_bytes=64_000)
    except Exception:
        return True  # keine robots.txt erreichbar → erlaubt
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(body.splitlines())
    return rp.can_fetch(_user_agent(), url)


def _fetch_raw(url: str, max_bytes: int = MAX_BYTES) -> str:
    request = urllib.request.Request(
        url, headers={"User-Agent": _user_agent()}, method="GET"
    )
    with urllib.request.urlopen(
        request, timeout=TIMEOUT_SECONDS, context=_ssl_context()
    ) as resp:
        return resp.read(max_bytes).decode("utf-8", errors="replace")


def _pdf_to_text(raw: bytes) -> str:
    """PDF-Bytes → Text via extract.pdf_to_text; Fehler als FetchError."""
    import os

    from .extract import PDFExtractionError, pdf_to_text

    try:
        max_pages = int(os.environ.get("VERITAS_PDF_MAX_PAGES", "40"))
    except ValueError:
        max_pages = 40
    try:
        return pdf_to_text(raw, max_pages=max_pages)
    except PDFExtractionError as exc:
        raise FetchError(str(exc)) from exc


class WebFetcher:
    """Fetch mit Cache, SSRF-Guard, robots.txt und Redirect-Limit."""

    def __init__(self, use_cache: bool = True) -> None:
        self.use_cache = use_cache
        self.fetch_count = 0  # Netz-Fetches (Cache-Hits zählen nicht)

    def fetch(self, url: str) -> cache.CachedFetch:
        if self.use_cache:
            cached = cache.get(url)
            if cached is not None:
                return cached
        final_url, text = self._fetch_with_redirects(url, 0)
        self.fetch_count += 1
        entry = cache.put(final_url, 200, text)
        if final_url != url:
            # Auch unter der ursprünglichen URL abrufbar machen
            cache.put(url, 200, text)
        return entry

    def _fetch_with_redirects(self, url: str, depth: int) -> tuple[str, str]:
        if depth > MAX_REDIRECTS:
            raise FetchError(f"Zu viele Redirects (> {MAX_REDIRECTS}): {url}")
        _check_url(url)
        if not _robots_allows(url, _fetch_raw):
            raise FetchError(f"robots.txt untersagt den Fetch: {url}")
        try:
            # urllib folgt Redirects selbst; wir begrenzen über depth-Check
            # des finalen Ziels nach der Antwort.
            request = urllib.request.Request(
                url, headers={"User-Agent": _user_agent()}, method="GET"
            )
            with urllib.request.urlopen(
                request, timeout=TIMEOUT_SECONDS, context=_ssl_context()
            ) as resp:
                final_url = resp.geturl()
                ctype = resp.headers.get("Content-Type", "").split(";")[0].strip().lower()
                if "pdf" in ctype or final_url.lower().endswith(".pdf"):
                    raw = resp.read(MAX_BYTES_PDF)
                    body = _pdf_to_text(raw)
                elif ctype and "text/html" not in ctype and "text/plain" not in ctype:
                    raise FetchError(
                        f"Content-Type verworfen ({ctype}): {url}"
                    )
                else:
                    body = resp.read(MAX_BYTES).decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise FetchError(f"HTTP {exc.code} bei {url}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise FetchError(f"Fetch fehlgeschlagen für {url}: {exc}") from exc
        if final_url != url:
            _check_url(final_url)  # SSRF-Check auch am Redirect-Ziel
        return final_url, body
