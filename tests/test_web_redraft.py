"""Tests für Stufe 3c: Recherche-Re-Draft bei ehrlichem „nicht bekannt".

Szenario: Der Draft enthält keine [belegt]-Aussage → die Pipeline
recherchiert einmalig zur Frage, registriert die Web-Quellen und
entwirft mit ihnen neu. Alles offline (Mock-Clients, Mock-Fetcher).
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from veritas_trust_layer.evidence import EvidenceRegistry
from veritas_trust_layer.pipeline import run_pipeline
from veritas_trust_layer.pipeline.web import cache, classify
from veritas_trust_layer.pipeline.web.fetch import FetchError
from veritas_trust_layer.pipeline.web.search import SearchResult
from veritas_trust_layer.pipeline.web.verify import WebVerifier
from veritas_trust_layer.providers.mock import MockLLMClient

FIXTURES = Path(__file__).parent / "fixtures" / "web"

RULES = [
    classify.DomainRule("ris.bka.gv.at", classify.SourceRank.PRIMARY, "RIS"),
]

RIS_URL = "https://ris.bka.gv.at/norme/freibetrag"
QUESTION = "Wie hoch ist der steuerliche Freibetrag für Elektro-Scooter?"

CRITIC_OK = json.dumps({"issues": [], "revised_answer": ""})


class _MockFetcher:
    def __init__(self, mapping: dict[str, str]) -> None:
        self.mapping = mapping
        self.fetch_count = 0

    def fetch(self, url: str) -> cache.CachedFetch:
        self.fetch_count += 1
        if url not in self.mapping:
            raise FetchError(f"unbekannte URL: {url}")
        text = Path(self.mapping[url]).read_text(encoding="utf-8")
        return cache.CachedFetch(
            url=url, status=200, text=text,
            fetched_at=time.time(), content_sha256="x" * 64,
        )


class _MockProvider:
    def __init__(self, urls: list[str]) -> None:
        self.urls = urls
        self.queries: list[str] = []

    def search(self, query: str, max_results: int = 8) -> list[SearchResult]:
        self.queries.append(query)
        return [SearchResult(url=u, title=u, snippet="") for u in self.urls]


def _verifier(urls: list[str]) -> WebVerifier:
    return WebVerifier(
        fetcher=_MockFetcher({u: str(FIXTURES / "ris_freibetrag.html") for u in urls}),
        provider=_MockProvider(urls),
        rules=RULES,
    )


def _critic_for(answer: str) -> str:
    return json.dumps({"issues": [], "revised_answer": answer})


def test_redraft_after_nicht_bekannt(tmp_path):
    """Kernfall: Draft = „nicht bekannt" → Recherche → Re-Draft belegt
    die Antwort mit der gefundenen PRIMARY-Quelle."""
    claim = (
        "Der steuerliche Freibetrag für Elektro-Scooter beträgt 700 Euro "
        "pro Veranlagungsjahr. [belegt]"
    )
    draft_client = MockLLMClient(["[nicht bekannt]", claim])
    critic_client = MockLLMClient(_critic_for(claim))
    log_path = tmp_path / "session.jsonl"

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="Veritas v2.1",
        session_log_path=str(log_path),
        web_verify="auto",
        web_verifier=_verifier([RIS_URL]),
    )

    assert "700 Euro" in answer.text
    assert "Web-Recherche neu entworfen" in answer.text
    # Zwei Draft-Aufrufe: erster ohne, zweiter mit Web-Kontext
    assert len(draft_client.calls) == 2
    assert "source_id: web_ris_bka_gv_at_" in draft_client.calls[1][1]
    assert "Rang: PRIMARY" in draft_client.calls[1][1]
    # Grounding des Re-Drafts: VERIFIED via Web-Primärquelle
    verdicts = answer.grounding.verdicts
    assert any(v.verdict.value == "verified" for v in verdicts)
    # Session-Log: Recherche-Verifikation + Fetch gezählt
    entry = json.loads(log_path.read_text(encoding="utf-8").splitlines()[-1])
    assert entry["web_checks"] >= 1
    assert entry["web_fetches"] >= 1


def test_no_redraft_when_belegt_present(tmp_path):
    """Enthält der Draft eine [belegt]-Aussage, wird NICHT recherchiert
    (normales 3b-Verhalten bleibt unverändert)."""
    provider = _MockProvider([RIS_URL])
    verifier = WebVerifier(
        fetcher=_MockFetcher({RIS_URL: str(FIXTURES / "ris_freibetrag.html")}),
        provider=provider,
        rules=RULES,
    )
    claim = "Der Freibetrag beträgt 700 Euro. [belegt]"
    draft_client = MockLLMClient(claim)
    critic_client = MockLLMClient(_critic_for(claim))

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="x",
        session_log_path=str(tmp_path / "s.jsonl"),
        web_verify="auto",
        web_verifier=verifier,
    )
    # Draft war VERIFIED-fähig? Nein (leere Registry) → UNSUPPORTED →
    # 3b läuft (ein Fetch), aber KEIN Re-Draft: nur ein Draft-Aufruf.
    assert len(draft_client.calls) == 1
    assert "neu entworfen" not in answer.text


def test_redraft_disabled_by_env(tmp_path, monkeypatch):
    monkeypatch.setenv("VERITAS_WEB_REDRAFT", "0")
    provider = _MockProvider([RIS_URL])
    verifier = WebVerifier(
        fetcher=_MockFetcher({RIS_URL: str(FIXTURES / "ris_freibetrag.html")}),
        provider=provider,
        rules=RULES,
    )
    draft_client = MockLLMClient(["[nicht bekannt]", "sollte nie gebraucht werden"])
    critic_client = MockLLMClient(_critic_for("[nicht bekannt]"))

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="x",
        session_log_path=str(tmp_path / "s.jsonl"),
        web_verify="auto",
        web_verifier=verifier,
    )
    assert len(draft_client.calls) == 1
    assert provider.queries == []
    assert "neu entworfen" not in answer.text


def test_redraft_skipped_when_web_off(tmp_path):
    provider = _MockProvider([RIS_URL])
    verifier = WebVerifier(
        fetcher=_MockFetcher({RIS_URL: str(FIXTURES / "ris_freibetrag.html")}),
        provider=provider,
        rules=RULES,
    )
    draft_client = MockLLMClient("[nicht bekannt]")
    critic_client = MockLLMClient(_critic_for("[nicht bekannt]"))

    run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="x",
        session_log_path=str(tmp_path / "s.jsonl"),
        web_verify="off",
        web_verifier=verifier,
    )
    assert provider.queries == []
    assert len(draft_client.calls) == 1


def test_no_redraft_when_research_finds_nothing(tmp_path):
    """Recherche ohne Treffer → Draft bleibt, kein zweiter Draft-Aufruf."""
    verifier = WebVerifier(
        fetcher=_MockFetcher({}),
        provider=_MockProvider([]),
        rules=RULES,
    )
    draft_client = MockLLMClient("[nicht bekannt]")
    critic_client = MockLLMClient(_critic_for("[nicht bekannt]"))

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="x",
        session_log_path=str(tmp_path / "s.jsonl"),
        web_verify="auto",
        web_verifier=verifier,
    )
    assert len(draft_client.calls) == 1
    assert "neu entworfen" not in answer.text


def test_redraft_single_secondary_upgrade_refused(tmp_path):
    """Konsistenz 3b/3c: Findet die Recherche nur EINE Sekundärquelle,
    darf der Re-Draft nicht auf VERIFIED stehen bleiben — gleiche
    Upgrade-Regel wie in Stufe 3b."""
    blog_url = "https://fachblog.example/e-scooter-steuer"
    claim = (
        "Der steuerliche Freibetrag für Elektro-Scooter beträgt 700 Euro. "
        "[belegt]"
    )
    verifier = WebVerifier(
        fetcher=_MockFetcher({blog_url: str(FIXTURES / "blog_freibetrag.html")}),
        provider=_MockProvider([blog_url]),
        rules=RULES,
    )
    draft_client = MockLLMClient(["[nicht bekannt]", claim])
    critic_client = MockLLMClient(_critic_for(claim))

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        EvidenceRegistry(),
        instructions="x",
        session_log_path=str(tmp_path / "s.jsonl"),
        web_verify="auto",
        web_verifier=verifier,
    )
    verdicts = answer.grounding.verdicts
    belegt_verdicts = [
        v for v in verdicts if v.statement.marker.value == "belegt"
    ]
    assert belegt_verdicts
    assert all(v.verdict.value != "verified" for v in belegt_verdicts)
    assert any(
        "Upgrade verweigert" in v.detail for v in belegt_verdicts
    )
