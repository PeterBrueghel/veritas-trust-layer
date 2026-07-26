"""Datenmodelle des Veritas Trust Layer (Sprint 1, pydantic v2)."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel


class MarkerKind(str, Enum):
    BELEGT = "belegt"
    NICHT_BELEGT = "nicht belegt"
    ABGELEITET = "abgeleitet"
    UNSICHER = "unsicher"
    NICHT_BEKANNT = "nicht bekannt"


class SourceRank(int, Enum):  # Präzedenzordnung §5 der Direktive
    PRIMARY = 1  # Gesetz, Urteil, amtliche Statistik
    USER_DOC = 2  # Schicht C
    DIRECTIVE = 3  # Schicht A/B
    WEB_SECONDARY = 4


class Source(BaseModel):
    source_id: str  # z.B. "dsb_bericht_2025", "canary_faktenpapier"
    rank: SourceRank
    title: str
    url: str | None = None
    content: str  # Volltext oder relevanter Auszug, gegen den geprüft wird
    fetched_at: str | None = None  # ISO-8601, bei Web-Quellen (Sprint 3)
    content_sha256: str | None = None  # Provenienz/Cache (Sprint 3)


class Statement(BaseModel):
    text: str  # Aussagentext ohne Marker
    marker: MarkerKind
    derivation_kind: str | None = None  # bei ABGELEITET: "Prinzip"|"teleologisch"|"praktische Konkordanz"|"Abwägung"
    cited_source_id: str | None = None  # falls im Text eine Quelle benannt wurde


class Verdict(str, Enum):
    VERIFIED = "verified"  # Beleg vorhanden und stützt die Aussage
    UNSUPPORTED = "unsupported"  # [belegt], aber kein passender Beleg in Registry
    CONFLICT = "conflict"  # höherrangige Quelle widerspricht
    NOT_CHECKABLE = "not_checkable"  # Marker != belegt → keine Prüfung nötig


class StatementVerdict(BaseModel):
    statement: Statement
    verdict: Verdict
    matched_source_id: str | None = None
    detail: str


class GroundingReport(BaseModel):
    verdicts: list[StatementVerdict]
    web_verifications: list["WebVerification"] = []  # Sprint 3

    @property
    def verified_ratio(self) -> float:
        """verified / (verified+unsupported+conflict); 1.0 wenn keine prüfbaren Aussagen."""
        checkable = [
            v
            for v in self.verdicts
            if v.verdict in (Verdict.VERIFIED, Verdict.UNSUPPORTED, Verdict.CONFLICT)
        ]
        if not checkable:
            return 1.0
        verified = sum(1 for v in checkable if v.verdict is Verdict.VERIFIED)
        return verified / len(checkable)

    @property
    def has_conflict(self) -> bool:
        return any(v.verdict is Verdict.CONFLICT for v in self.verdicts)


class WebVerification(BaseModel):
    """Eine durchgeführte Web-Nachrecherche zu einem Statement (Sprint 3)."""

    statement_text: str
    queries: list[str]
    fetched_urls: list[str]
    new_source_ids: list[str]
    verdict_before: Verdict
    verdict_after: Verdict
    budget_exhausted: bool = False


# ---------------------------------------------------------------------------
# Sprint 2: Pipeline-Modelle (abwärtskompatibel angehängt)
# ---------------------------------------------------------------------------


class CriticIssue(BaseModel):
    statement_text: str
    issue: Literal[
        "unsupported_claim",
        "conflict_unresolved",
        "marker_misuse",
        "sycophancy_risk",
        "overconfidence",
    ]
    action: Literal[
        "downgrade_marker", "add_conflict_note", "rewrite_statement", "keep"
    ]
    rationale: str


class CriticResult(BaseModel):
    issues: list[CriticIssue]
    revised_answer: str  # Kritiker-überarbeitete Antwort (Marker beibehalten)
    critic_model: str
    parse_ok: bool  # False → Formatter nutzt Draft + GroundingReport


class FinalAnswer(BaseModel):
    text: str
    grounding: GroundingReport
    critic_applied: bool
    open_points: list[str]  # "offen"-Sektion, Pflicht
    confidence_note: str  # qualitativ, NIEMALS numerisch (§6.3 Direktive)


class SessionEntry(BaseModel):
    ts: str  # ISO-8601
    profile: str
    draft_model: str
    critic_model: str
    question: str
    marker_counts: dict[str, int]  # pro MarkerKind
    verified_ratio: float
    had_conflict: bool
    critic_issues: int
    web_checks: int = 0  # Sprint 3: durchgeführte Web-Verifikationen
    web_fetches: int = 0  # Sprint 3: gefetchte URLs
    sanitizer_hits: int = 0  # Sprint 4: neutralisierte Steuerungsmuster


# Forward-Referenz GroundingReport.web_verifications auflösen
GroundingReport.model_rebuild()
