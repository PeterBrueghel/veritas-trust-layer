"""Query-Bau aus Statements (SPEC_SPRINT3 §7).

Inhaltswörter (Sprint-1-Tokenisierung), Zahlen und Eigennamen priorisiert.
Rechtsbegriffe (§, Verordnung, EuGH, DSGVO …) triggern eine
site:-restringierte Primärquery vor der offenen Fallback-Query.
Max. 2 Queries pro Statement (verbindlich).
"""

from __future__ import annotations

import re

from ...grounding import STOPS, _TOKEN_RE, _normalize

_LEGAL_HINT_RE = re.compile(
    r"(§|art\.?|verordnung|gesetz|eugh|dsgvo|vo\s|richtlinie|beh[oö]rde"
    r"|urteil|akte[nu]zeichen|c-\d+|dsb|datenschutz)",
    re.IGNORECASE,
)

_NUMBER_RE = re.compile(r"\d[\d.,]*")
_CAPITALIZED_RE = re.compile(r"\b[A-ZÄÖÜ][a-zäöüß]{3,}\b")

MAX_QUERY_TERMS = 8


def _raw_content_words(text: str) -> list[str]:
    """Wie grounding.content_words, aber UNGESTEMMT — Suchmaschinen
    brauchen echte Wörter, keine Stämme."""
    words = _TOKEN_RE.findall(_normalize(text))
    return [
        w
        for w in dict.fromkeys(words)
        if len(w) >= 4 and w not in STOPS
    ]


def build_queries(
    statement_text: str,
    question: str,
    primary_sites: list[str] | None = None,
) -> list[str]:
    """Max. 2 Queries: primärdomänen-restringiert (falls Rechtskontext),
    dann offen als Fallback."""
    words = _raw_content_words(statement_text)
    # Zahlen und Eigennamen aus dem Rohtext priorisieren
    anchors = _NUMBER_RE.findall(statement_text)
    anchors += _CAPITALIZED_RE.findall(statement_text)[:3]
    terms: list[str] = []
    seen: set[str] = set()
    for term in anchors + words:
        key = term.lower()
        if key not in seen:
            seen.add(key)
            terms.append(term)
    terms = terms[:MAX_QUERY_TERMS]
    if not terms:
        terms = _raw_content_words(question)[:MAX_QUERY_TERMS]
    base = " ".join(terms)

    queries: list[str] = []
    if primary_sites and _LEGAL_HINT_RE.search(statement_text + " " + question):
        site_filter = " OR ".join(f"site:{d}" for d in primary_sites[:4])
        queries.append(f"{base} ({site_filter})")
    queries.append(base)
    return queries[:2]
