"""Rang-Inferenz für Web-Quellen (SPEC_SPRINT3 §3).

Die Präzedenzordnung ist Betreiber-Konfiguration (domains.yaml), keine
Modellentscheidung. Unbekannte Domains sind WEB_SECONDARY — Direktive:
Web-Funde sind Zeugen, keine Urteile.
"""

from __future__ import annotations

import urllib.parse
from dataclasses import dataclass
from pathlib import Path

from ...models import SourceRank


@dataclass
class DomainRule:
    domain: str
    rank: SourceRank
    title: str


def load_domain_rules(path: str | Path) -> list[DomainRule]:
    """Liest domains.yaml (gleiches Minimal-Format wie sources.yaml)."""
    rules: list[DomainRule] = []
    current: dict[str, str] | None = None
    for raw_line in Path(path).read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- "):
            if current is not None and "domain" in current:
                rules.append(_rule_from_dict(current))
            current = {}
            stripped = stripped[2:].strip()
        if ":" in stripped and current is not None:
            key, _, value = stripped.partition(":")
            current[key.strip()] = value.strip().strip('"').strip("'")
    if current is not None and "domain" in current:
        rules.append(_rule_from_dict(current))
    return rules


def _rule_from_dict(data: dict[str, str]) -> DomainRule:
    rank_raw = data.get("rank", "WEB_SECONDARY").strip().upper()
    return DomainRule(
        domain=data["domain"].lower(),
        rank=SourceRank[rank_raw] if rank_raw in SourceRank.__members__ else SourceRank.WEB_SECONDARY,
        title=data.get("title", data["domain"]),
    )


def classify_url(url: str, rules: list[DomainRule]) -> tuple[SourceRank, str]:
    """Liefert (Rang, Titel) für eine URL. Default: WEB_SECONDARY."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    for rule in rules:
        if host == rule.domain or host.endswith("." + rule.domain):
            return rule.rank, rule.title
    return SourceRank.WEB_SECONDARY, host or "web"


def primary_domains(rules: list[DomainRule]) -> list[str]:
    """Domains mit Rang PRIMARY (für site:-restringierte Queries)."""
    return [r.domain for r in rules if r.rank is SourceRank.PRIMARY]
