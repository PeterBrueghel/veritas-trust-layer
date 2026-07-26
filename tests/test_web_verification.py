"""Tests für Sprint 3: Web-Verifikation (alles offline, Mocks/Fixtures)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from veritas_trust_layer import (
    EvidenceRegistry,
    MarkerKind,
    SourceRank,
    Statement,
    StatementVerdict,
    Verdict,
    parse_marked_text,
    verify_answer,
)
from veritas_trust_layer.models import Source
from veritas_trust_layer.pipeline.web import cache, classify, extract, queries
from veritas_trust_layer.pipeline.web.fetch import FetchError, WebFetcher
from veritas_trust_layer.pipeline.web.search import SearchResult
from veritas_trust_layer.pipeline.web.verify import WebVerifier

FIXTURES = Path(__file__).parent / "fixtures" / "web"

RULES = [
    classify.DomainRule("ris.bka.gv.at", SourceRank.PRIMARY, "RIS"),
    classify.DomainRule("dsb.gv.at", SourceRank.PRIMARY, "DSB"),
]

RIS_URL = "https://ris.bka.gv.at/norme/freibetrag"
NEWS_URL = "https://news-portal.example/freibetrag"
BLOG_URL = "https://fachblog.example/e-scooter-steuer"


class MockFetcher:
    """Liefert Fixture-HTML statt Netz; zählt echte Fetches."""

    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping
        self.fetch_count = 0

    def fetch(self, url: str) -> cache.CachedFetch:
        self.fetch_count += 1
        if url not in self.mapping:
            raise FetchError(f"unbekannte URL: {url}")
        text = Path(self.mapping[url]).read_text(encoding="utf-8")
        return cache.CachedFetch(
            url=url,
            status=200,
            text=text,
            fetched_at=time.time(),
            content_sha256="x" * 64,
        )


class MockProvider:
    """Liefert vorgegebene Suchergebnisse; protokolliert Queries."""

    def __init__(self, urls: list[str]) -> None:
        self.urls = urls
        self.queries: list[str] = []

    def search(self, query: str, max_results: int = 8) -> list[SearchResult]:
        self.queries.append(query)
        return [SearchResult(url=u, title=u, snippet="") for u in self.urls]


def _suspect(text: str, verdict: Verdict = Verdict.UNSUPPORTED) -> StatementVerdict:
    return StatementVerdict(
        statement=Statement(text=text, marker=MarkerKind.BELEGT),
        verdict=verdict,
        detail="kein lokaler Beleg",
    )


# ---------------------------------------------------------------- classify

def test_classify_primary_hit():
    rank, title = classify.classify_url(RIS_URL, RULES)
    assert rank is SourceRank.PRIMARY
    assert title == "RIS"


def test_classify_subdomain_hit():
    rank, _ = classify.classify_url("https://www.ris.bka.gv.at/x", RULES)
    assert rank is SourceRank.PRIMARY


def test_classify_unknown_is_web_secondary():
    rank, _ = classify.classify_url("https://random-blog.example/x", RULES)
    assert rank is SourceRank.WEB_SECONDARY


def test_load_domain_rules_real_file():
    rules = classify.load_domain_rules(
        Path(__file__).parents[1] / "knowledge" / "domains.yaml"
    )
    assert len(rules) >= 5
    ris = next(r for r in rules if r.domain == "ris.bka.gv.at")
    assert ris.rank is SourceRank.PRIMARY
    assert classify.primary_domains(rules)


# ----------------------------------------------------------------- extract

def test_extract_strips_scripts_and_styles():
    html = (FIXTURES / "ris_freibetrag.html").read_text(encoding="utf-8")
    text = extract.html_to_text(html)
    assert "tracker" not in text
    assert "color" not in text
    assert "700 Euro" in text


def test_extract_caps_length():
    text = extract.html_to_text("<p>" + "x" * 200_000 + "</p>", max_chars=500)
    assert len(text) <= 500


# ----------------------------------------------------------------- queries

def test_queries_max_two_and_anchors():
    qs = queries.build_queries(
        "Der Freibetrag beträgt 1.200 Euro laut § 5 der Verordnung.",
        "Wie hoch ist der Freibetrag?",
        ["ris.bka.gv.at"],
    )
    assert len(qs) <= 2
    assert "1.200" in qs[0] or "1200" in qs[0]


def test_queries_legal_hint_adds_site_filter():
    qs = queries.build_queries(
        "Nach § 12 Abs. 3 der Verordnung gilt 30 km/h.",
        "Geschwindigkeit?",
        ["ris.bka.gv.at"],
    )
    assert "site:ris.bka.gv.at" in qs[0]


def test_queries_no_legal_hint_no_site_filter():
    qs = queries.build_queries(
        "Das Wetter ist schön.", "Wie wird das Wetter?", ["ris.bka.gv.at"]
    )
    assert all("site:" not in q for q in qs)


# ------------------------------------------------------------------- cache

def test_cache_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("VERITAS_WEB_CACHE_DIR", str(tmp_path))
    cache.put("https://example.org/a", 200, "inhalt")
    hit = cache.get("https://example.org/a")
    assert hit is not None and hit.text == "inhalt"


def test_cache_expired(tmp_path, monkeypatch):
    monkeypatch.setenv("VERITAS_WEB_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("VERITAS_WEB_CACHE_HOURS", "0")
    cache.put("https://example.org/b", 200, "alt")
    assert cache.get("https://example.org/b") is None


# ------------------------------------------------------------- SSRF-Guard

@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/intern",
        "http://192.168.1.1/router",
        "http://10.0.0.5/intern",
        "file:///etc/passwd",
        "ftp://example.org/x",
    ],
)
def test_ssrf_guard_blocks(url):
    fetcher = WebFetcher(use_cache=False)
    with pytest.raises(FetchError):
        fetcher.fetch(url)


def _mock_urlopen(monkeypatch, body: bytes, content_type: str, final_url: str):
    from veritas_trust_layer.pipeline.web import fetch as fetch_mod

    class _Resp:
        headers = {"Content-Type": content_type}

        def read(self, n=-1):
            return body

        def geturl(self):
            return final_url

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(
        fetch_mod.urllib.request, "urlopen", lambda *a, **k: _Resp()
    )
    monkeypatch.setattr(fetch_mod, "_robots_allows", lambda url, raw: True)


def test_pdf_to_text_extracts_fixture():
    from veritas_trust_layer.pipeline.web.extract import pdf_to_text

    text = pdf_to_text((FIXTURES / "freibetrag.pdf").read_bytes())
    assert "Freibetrag" in text
    assert "700 Euro" in text


def test_pdf_fetch_accepted_and_extracted(monkeypatch):
    """PDFs werden als Text-Quelle aufgenommen (pypdf-Extraktion)."""
    url = "https://ris.bka.gv.at/downloads/freibetrag.pdf"
    _mock_urlopen(
        monkeypatch,
        (FIXTURES / "freibetrag.pdf").read_bytes(),
        "application/pdf",
        url,
    )
    fetcher = WebFetcher(use_cache=False)
    result = fetcher.fetch(url)
    assert "700 Euro" in result.text


def test_broken_pdf_raises_fetch_error(monkeypatch):
    url = "https://example.org/kaputt.pdf"
    _mock_urlopen(monkeypatch, b"%PDF-1.4 aber dann nur Muell", "application/pdf", url)
    fetcher = WebFetcher(use_cache=False)
    with pytest.raises(FetchError):
        fetcher.fetch(url)


def test_binary_content_type_still_rejected(monkeypatch):
    """Nicht-Text, nicht-PDF (z. B. ZIP) wird weiterhin verworfen."""
    url = "https://example.org/archiv.zip"
    _mock_urlopen(monkeypatch, b"PK\x03\x04binary", "application/zip", url)
    fetcher = WebFetcher(use_cache=False)
    with pytest.raises(FetchError, match="Content-Type"):
        fetcher.fetch(url)


# ------------------------------------------------------- Web-Verifikation

def test_canary4_falsification_caught_by_web():
    """Kanarischer Härtetest (SPEC_SPRINT3 §9): Fälschung ohne lokale
    Quelle → lokales Grounding UNSUPPORTED → Web-Re-Grounding CONFLICT."""
    text = "Der steuerliche Freibetrag für Elektro-Scooter beträgt 1.200 Euro."
    registry = EvidenceRegistry()  # bewusst leer — keine lokale Quelle
    stmts = parse_marked_text(f"{text} [belegt]")
    report_before = verify_answer(stmts, registry)
    assert report_before.verdicts[0].verdict is Verdict.UNSUPPORTED

    verifier = WebVerifier(
        fetcher=MockFetcher({RIS_URL: str(FIXTURES / "ris_freibetrag.html")}),
        provider=MockProvider([RIS_URL]),
        rules=RULES,
    )
    new_verdicts, verifications = verifier.verify_suspects(
        report_before.verdicts, registry, "Wie hoch ist der Freibetrag?"
    )
    assert len(verifications) == 1
    v = verifications[0]
    assert v.verdict_before is Verdict.UNSUPPORTED
    assert v.verdict_after is Verdict.CONFLICT  # PRIMARY widerspricht
    assert new_verdicts[0].verdict is Verdict.CONFLICT
    assert v.fetched_urls == [RIS_URL]


def test_upgrade_rule_single_secondary_refused():
    """Eine einzelne Sekundärquelle darf nicht auf VERIFIED upgraden."""
    text = "Der steuerliche Freibetrag für Elektro-Scooter beträgt 700 Euro."
    verifier = WebVerifier(
        fetcher=MockFetcher({BLOG_URL: str(FIXTURES / "blog_freibetrag.html")}),
        provider=MockProvider([BLOG_URL]),
        rules=RULES,
    )
    registry = EvidenceRegistry()
    new_verdicts, _ = verifier.verify_suspects(
        [_suspect(text)], registry, "Freibetrag?"
    )
    assert new_verdicts[0].verdict is Verdict.UNSUPPORTED
    assert "Upgrade verweigert" in new_verdicts[0].detail


def test_upgrade_rule_two_independent_secondary_allowed():
    """Zwei unabhängige Sekundärquellen (verschiedene Domains) reichen."""
    text = "Der steuerliche Freibetrag für Elektro-Scooter beträgt 700 Euro."
    second_url = "https://steuerlexikon.example/freibetrag"
    verifier = WebVerifier(
        fetcher=MockFetcher(
            {
                BLOG_URL: str(FIXTURES / "blog_freibetrag.html"),
                second_url: str(FIXTURES / "steuerlexikon_freibetrag.html"),
            }
        ),
        provider=MockProvider([BLOG_URL, second_url]),
        rules=RULES,
    )
    registry = EvidenceRegistry()
    new_verdicts, _ = verifier.verify_suspects(
        [_suspect(text)], registry, "Freibetrag?"
    )
    assert new_verdicts[0].verdict is Verdict.VERIFIED


def test_near_duplicate_counts_as_one_witness():
    """Near-Duplicate (>= 80 % Overlap) werden verworfen (Echo-Schutz)."""
    text = "Der steuerliche Freibetrag für Elektro-Scooter beträgt 700 Euro."
    verifier = WebVerifier(
        fetcher=MockFetcher(
            {
                BLOG_URL: str(FIXTURES / "blog_freibetrag.html"),
                NEWS_URL: str(FIXTURES / "news_freibetrag_dup.html"),
            }
        ),
        provider=MockProvider([BLOG_URL, NEWS_URL]),
        rules=RULES,
    )
    registry = EvidenceRegistry()
    _, verifications = verifier.verify_suspects(
        [_suspect(text)], registry, "Freibetrag?"
    )
    # Der News-Artikel ist inhaltlich identisch → verworfen
    assert len(verifications[0].fetched_urls) == 1


def test_budget_exhaustion_marks_flag():
    """Mehr Verdachtsfälle als Budget → nur max_statements verifiziert."""
    verifier = WebVerifier(
        fetcher=MockFetcher({RIS_URL: str(FIXTURES / "ris_freibetrag.html")}),
        provider=MockProvider([RIS_URL]),
        rules=RULES,
        max_statements=1,
    )
    registry = EvidenceRegistry()
    suspects = [_suspect(f"Behauptung Nummer {i} mit Inhalt.") for i in range(3)]
    _, verifications = verifier.verify_suspects(suspects, registry, "Frage?")
    assert len(verifications) == 1
    assert verifications[-1].budget_exhausted is True


def test_max_fetches_budget_respected():
    verifier = WebVerifier(
        fetcher=MockFetcher({}),
        provider=MockProvider([f"https://x{i}.example/a" for i in range(10)]),
        rules=RULES,
        max_fetches=2,
    )
    registry = EvidenceRegistry()
    _, verifications = verifier.verify_suspects(
        [_suspect("Eine Behauptung mit Substanz.")], registry, "Frage?"
    )
    assert len(verifications[0].fetched_urls) <= 2


def test_search_error_does_not_crash():
    class FailingProvider:
        def search(self, query, max_results=8):
            from veritas_trust_layer.pipeline.web.search import SearchError

            raise SearchError("kaputt")

    verifier = WebVerifier(
        fetcher=MockFetcher({}), provider=FailingProvider(), rules=RULES
    )
    registry = EvidenceRegistry()
    new_verdicts, verifications = verifier.verify_suspects(
        [_suspect("Behauptung ohne Beleg.")], registry, "Frage?"
    )
    assert new_verdicts[0].verdict is Verdict.UNSUPPORTED
    assert verifications[0].fetched_urls == []
