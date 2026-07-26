"""Web-Verifikation (SPEC_SPRINT3 §1/§5): Orchestrierung der Stufe 3b.

Nur für UNSUPPORTED/CONFLICT-Verdachtsfälle: Query-Bau → Suche
(primärdomänen-first) → Fetch → Klassifikation → Registry-Erweiterung →
Re-Grounding NUR der Verdachts-Statements. Harte Budgets, keine Schleife.

Provenienz-Lite: Dokumente mit >= 80 % Token-Overlap gelten als ein
Beleg. VERIFIED-Upgrade nur via PRIMARY-Quelle oder zwei unabhängige
(verschiedene Domains, nicht-duplizierte) WEB_SECONDARY-Quellen.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import urllib.parse
from pathlib import Path

from ...evidence import EvidenceRegistry
from ...grounding import (
    _conflicting_sentence,
    content_words,
    coverage,
    verify_answer,
)
from ...models import (
    Source,
    SourceRank,
    StatementVerdict,
    Verdict,
    WebVerification,
)
from . import cache, classify, extract, queries as query_builder
from .fetch import FetchError, WebFetcher
from .search import SearchError, get_provider

logger = logging.getLogger(__name__)

_SUSPECT_VERDICTS = {Verdict.UNSUPPORTED, Verdict.CONFLICT}
_NEAR_DUP_THRESHOLD = 0.8
_UPGRADE_COVERAGE = 0.6

_DOMAIN_FILE_CANDIDATES = ("domains.yaml",)


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except ValueError:
        return default


def _token_set(text: str) -> set[str]:
    return set(content_words(text))


def _overlap(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def _domain_of(url: str) -> str:
    host = (urllib.parse.urlparse(url).hostname or "web").lower()
    return re.sub(r"[^a-z0-9]+", "_", host).strip("_") or "web"


class WebVerifier:
    """Stufe 3b: gezielte Web-Nachrecherche für Verdachts-Statements."""

    def __init__(
        self,
        fetcher=None,
        provider=None,
        rules: list[classify.DomainRule] | None = None,
        max_statements: int | None = None,
        max_fetches: int | None = None,
    ) -> None:
        self.fetcher = fetcher if fetcher is not None else WebFetcher()
        self.provider = provider if provider is not None else get_provider()
        if rules is None:
            rules = self._load_rules()
        self.rules = rules
        self.max_statements = max_statements or _env_int(
            "VERITAS_WEB_MAX_STATEMENTS", 3
        )
        self.max_fetches = max_fetches or _env_int("VERITAS_WEB_MAX_FETCHES", 6)

    @staticmethod
    def _load_rules() -> list[classify.DomainRule]:
        knowledge_dir = Path(
            os.environ.get("VERITAS_KNOWLEDGE_DIR", "./knowledge")
        )
        for name in _DOMAIN_FILE_CANDIDATES:
            path = knowledge_dir / name
            if path.exists():
                return classify.load_domain_rules(path)
        return []

    def verify_suspects(
        self,
        verdicts: list[StatementVerdict],
        registry: EvidenceRegistry,
        question: str,
    ) -> tuple[list[StatementVerdict], list[WebVerification]]:
        """Erweitert die Registry um Web-Quellen und prüft Verdachtsfälle
        erneut. Gibt (neue_verdicts, web_verifications) zurück."""
        suspects = [v for v in verdicts if v.verdict in _SUSPECT_VERDICTS]
        budget_exhausted = len(suspects) > self.max_statements
        suspects = suspects[: self.max_statements]

        primary_sites = classify.primary_domains(self.rules)
        new_verdicts = list(verdicts)
        verifications: list[WebVerification] = []

        for suspect in suspects:
            verification, new_v = self._verify_one(
                suspect, registry, question, primary_sites
            )
            verifications.append(verification)
            idx = new_verdicts.index(suspect)
            new_verdicts[idx] = new_v

        if budget_exhausted and verifications:
            verifications[-1].budget_exhausted = True
        return new_verdicts, verifications

    def _verify_one(
        self,
        suspect: StatementVerdict,
        registry: EvidenceRegistry,
        question: str,
        primary_sites: list[str],
    ) -> tuple[WebVerification, StatementVerdict]:
        statement = suspect.statement
        queries = query_builder.build_queries(
            statement.text, question, primary_sites
        )
        fetched_urls, new_source_ids = self._fetch_for_queries(
            queries, registry
        )

        # Re-Grounding nur dieses Statements gegen die erweiterte Registry
        regrounded = verify_answer([statement], registry).verdicts[0]
        final = self._apply_upgrade_rule(regrounded, registry, new_source_ids)
        final = self._conflict_check_matched(final, registry)

        return (
            WebVerification(
                statement_text=statement.text,
                queries=queries,
                fetched_urls=fetched_urls,
                new_source_ids=new_source_ids,
                verdict_before=suspect.verdict,
                verdict_after=final.verdict,
            ),
            final,
        )

    def research(
        self, question: str, registry: EvidenceRegistry
    ) -> WebVerification:
        """Stufe 3c: Recherche bei ehrlichem „nicht bekannt".

        Der Draft enthält keine prüfbare Behauptung → Quellen zur FRAGE
        selbst suchen und registrieren, damit die Pipeline einmalig mit
        diesen Quellen neu entwerfen kann. Gleiche Budgets, gleiche
        Sicherheitsregeln wie Stufe 3b.
        """
        primary_sites = classify.primary_domains(self.rules)
        queries = query_builder.build_queries(question, question, primary_sites)
        fetched_urls, new_source_ids = self._fetch_for_queries(
            queries, registry
        )
        return WebVerification(
            statement_text=f"[recherche] {question}",
            queries=queries,
            fetched_urls=fetched_urls,
            new_source_ids=new_source_ids,
            verdict_before=Verdict.UNSUPPORTED,
            verdict_after=Verdict.UNSUPPORTED,
        )

    def _fetch_for_queries(
        self, queries: list[str], registry: EvidenceRegistry
    ) -> tuple[list[str], list[str]]:
        """Sucht und fetcht für eine Query-Liste, registriert Quellen.
        Gibt (fetched_urls, new_source_ids) zurück."""
        fetched_urls: list[str] = []
        new_source_ids: list[str] = []
        added_token_sets: list[set[str]] = []

        for query in queries:
            if len(fetched_urls) >= self.max_fetches:
                break
            try:
                results = self.provider.search(query)
            except SearchError as exc:
                logger.warning("Suche fehlgeschlagen: %s", exc)
                continue
            for result in results:
                if len(fetched_urls) >= self.max_fetches:
                    break
                if result.url in fetched_urls:
                    continue
                source = self._fetch_as_source(result.url, added_token_sets)
                if source is None:
                    continue
                fetched_urls.append(result.url)
                new_source_ids.append(source.source_id)
                added_token_sets.append(_token_set(source.content))
                registry.register(source)
        return fetched_urls, new_source_ids

    def _fetch_as_source(
        self, url: str, added_token_sets: list[set[str]]
    ) -> Source | None:
        try:
            fetched = self.fetcher.fetch(url)
        except FetchError as exc:
            logger.info("Fetch verworfen (%s): %s", url, exc)
            return None
        text = extract.html_to_text(fetched.text)
        if len(text) < 100:
            return None

        # Provenienz-Lite: Near-Duplicates zählen nicht als neuer Beleg
        tokens = _token_set(text)
        for existing in added_token_sets:
            if _overlap(tokens, existing) >= _NEAR_DUP_THRESHOLD:
                logger.info("Near-Duplicate verworfen: %s", url)
                return None

        rank, title = classify.classify_url(url, self.rules)
        source_id = f"web_{_domain_of(url)}_{hashlib.sha256(url.encode()).hexdigest()[:6]}"
        return Source(
            source_id=source_id,
            rank=rank,
            title=f"{title} (Web: {url})",
            url=url,
            content=text,
            fetched_at=str(int(fetched.fetched_at)),
            content_sha256=fetched.content_sha256,
        )

    def enforce_upgrade_rule(
        self,
        verdicts: list[StatementVerdict],
        registry: EvidenceRegistry,
        new_source_ids: list[str],
    ) -> list[StatementVerdict]:
        """Wendet die Upgrade-Regel auf bereits ge-groundete Verdicts an
        (Stufe 3c, Re-Draft nach Recherche): VERIFIED via Web nur mit
        PRIMARY-Deckung oder zwei unabhängigen Sekundärquellen.

        Der Negations-Widerspruchs-Check bleibt Stufe 3b vorbehalten —
        bei „nicht X, sondern Y"-Konstruktionen, die das Statement
        BESTÄTIGEN, erzeugt er sonst falsche Konflikte.
        """
        return [
            self._apply_upgrade_rule(v, registry, new_source_ids)
            for v in verdicts
        ]

    @staticmethod
    def _conflict_check_matched(
        verdict: StatementVerdict, registry: EvidenceRegistry
    ) -> StatementVerdict:
        """Widerspruchs-Check gegen die gematchte Quelle selbst.

        Sprint 1 prüft CONFLICT nur gegen höherrangige Quellen als die
        gematchte — eine PRIMARY-Quelle, die das Statement token-abdeckt,
        aber inhaltlich widerspricht (Negationspaar), würde sonst als
        VERIFIED durchgehen (Kanarien-Falle aus dem Faktenpapier).
        """
        if verdict.verdict is not Verdict.VERIFIED or not verdict.matched_source_id:
            return verdict
        matched = registry.get(verdict.matched_source_id)
        if matched is None:
            return verdict
        contra = _conflicting_sentence(verdict.statement.text, matched.content)
        if contra is None:
            return verdict
        return verdict.model_copy(
            update={
                "verdict": Verdict.CONFLICT,
                "detail": (
                    f"Quelle '{matched.source_id}' deckt das Statement ab, "
                    f"widerspricht aber: \"{contra}\""
                ),
            }
        )

    def _apply_upgrade_rule(
        self,
        regrounded: StatementVerdict,
        registry: EvidenceRegistry,
        new_source_ids: list[str],
    ) -> StatementVerdict:
        """VERIFIED durch Web-Fund nur via PRIMARY oder zwei unabhängige
        WEB_SECONDARY-Quellen (SPEC_SPRINT3 §5)."""
        if regrounded.verdict is not Verdict.VERIFIED:
            return regrounded
        matched = (
            registry.get(regrounded.matched_source_id)
            if regrounded.matched_source_id
            else None
        )
        if matched is None:
            return regrounded
        if matched.rank is SourceRank.PRIMARY:
            return regrounded
        if matched.rank is SourceRank.WEB_SECONDARY:
            # Zähle unabhängige sekundäre Web-Quellen mit >= 60 % Abdeckung
            independent: set[str] = set()
            for sid in new_source_ids:
                source = registry.get(sid)
                if source is None or source.rank is not SourceRank.WEB_SECONDARY:
                    continue
                cov, _ = coverage(regrounded.statement.text, source.content)
                if cov >= _UPGRADE_COVERAGE and source.url:
                    independent.add(urllib.parse.urlparse(source.url).hostname)
            if len(independent) >= 2:
                return regrounded
            # Nur eine sekundäre Quelle → kein Upgrade (Zeuge, kein Urteil)
            return regrounded.model_copy(
                update={
                    "verdict": Verdict.UNSUPPORTED,
                    "detail": (
                        "Web-Upgrade verweigert: nur eine unabhängige "
                        "Sekundärquelle (kein PRIMARY, keine zwei "
                        f"unabhängigen Sekundärquellen). {regrounded.detail}"
                    ),
                }
            )
        return regrounded
