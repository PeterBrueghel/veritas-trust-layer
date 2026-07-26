"""Offline-Tests für den BraveSearchProvider (Sprint-4-Anbindung).

Netz wird durch Fake-urlopen ersetzt; der Key kommt aus monkeypatch,
niemals aus einer Datei oder dem Chat.
"""

from __future__ import annotations

import io
import urllib.error
from pathlib import Path

import pytest

from veritas_trust_layer.pipeline.web import search as search_mod
from veritas_trust_layer.pipeline.web.search import (
    BraveSearchProvider,
    DuckDuckGoHTMLProvider,
    SearchError,
    get_provider,
)

FIXTURE = Path(__file__).parent / "fixtures" / "web" / "brave_response.json"


class _FakeResponse:
    def __init__(self, body: bytes, headers: dict | None = None) -> None:
        self._body = body
        self.headers = headers or {}

    def read(self, n: int = -1) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _fake_urlopen(body: bytes):
    def _open(request, timeout=None, context=None):
        return _FakeResponse(body)

    return _open


def test_brave_parses_results(monkeypatch):
    monkeypatch.setenv("VERITAS_BRAVE_API_KEY", "test-key-123")
    body = FIXTURE.read_bytes()
    monkeypatch.setattr(search_mod.urllib.request, "urlopen", _fake_urlopen(body))

    provider = BraveSearchProvider()
    results = provider.search("DSB Beschwerden 2025")

    # Der ftp://-Eintrag muss verworfen werden
    assert len(results) == 2
    assert results[0].url == "https://www.dsb.gv.at/datenschutzberichte.html"
    assert "Datenschutzberichte" in results[0].title
    assert results[0].snippet
    assert results[1].url.startswith("https://ris.bka.gv.at")


def test_brave_requires_key(monkeypatch):
    monkeypatch.delenv("VERITAS_BRAVE_API_KEY", raising=False)
    with pytest.raises(SearchError, match="VERITAS_BRAVE_API_KEY"):
        BraveSearchProvider()


def test_brave_key_rejected(monkeypatch):
    def _open(request, timeout=None, context=None):
        raise urllib.error.HTTPError(
            url=request.full_url, code=401, msg="Unauthorized",
            hdrs=None, fp=io.BytesIO(b""),
        )

    monkeypatch.setattr(search_mod.urllib.request, "urlopen", _open)
    provider = BraveSearchProvider(api_key="ungueltig")
    with pytest.raises(SearchError, match="HTTP 401"):
        provider.search("irgendwas")


def test_brave_rate_limit(monkeypatch):
    def _open(request, timeout=None, context=None):
        raise urllib.error.HTTPError(
            url=request.full_url, code=429, msg="Too Many Requests",
            hdrs=None, fp=io.BytesIO(b""),
        )

    monkeypatch.setattr(search_mod.urllib.request, "urlopen", _open)
    provider = BraveSearchProvider(api_key="ok")
    with pytest.raises(SearchError, match="429"):
        provider.search("irgendwas")


def test_brave_key_never_logged(monkeypatch, caplog):
    """Der Key darf in keiner Log-Zeile auftauchen."""
    secret = "SUPER-GEHEIMER-TESTKEY"
    monkeypatch.setenv("VERITAS_BRAVE_API_KEY", secret)
    body = FIXTURE.read_bytes()
    monkeypatch.setattr(search_mod.urllib.request, "urlopen", _fake_urlopen(body))

    with caplog.at_level("DEBUG"):
        BraveSearchProvider().search("DSB Beschwerden 2025")
    assert secret not in caplog.text


def test_get_provider_prefers_brave_with_key(monkeypatch):
    monkeypatch.setenv("VERITAS_BRAVE_API_KEY", "x")
    monkeypatch.delenv("VERITAS_SEARCH_PROVIDER", raising=False)
    assert isinstance(get_provider(), BraveSearchProvider)


def test_get_provider_falls_back_to_ddg_without_key(monkeypatch):
    monkeypatch.delenv("VERITAS_BRAVE_API_KEY", raising=False)
    monkeypatch.delenv("VERITAS_SEARCH_PROVIDER", raising=False)
    assert isinstance(get_provider(), DuckDuckGoHTMLProvider)


def test_get_provider_explicit_override(monkeypatch):
    monkeypatch.setenv("VERITAS_BRAVE_API_KEY", "x")
    monkeypatch.setenv("VERITAS_SEARCH_PROVIDER", "duckduckgo")
    assert isinstance(get_provider(), DuckDuckGoHTMLProvider)
