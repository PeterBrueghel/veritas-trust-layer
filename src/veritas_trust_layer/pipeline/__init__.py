"""Veritas-Pipeline (Sprint 2): Anfrage → Draft → Grounding → Kritiker →
Formatter → Session-Log, inkl. Kritiker-Loop (SPEC_SPRINT2 §4),
Web-Verifikation (Stufe 3b) und Recherche-Re-Draft (Stufe 3c)."""

from __future__ import annotations

import logging
import os
from collections import Counter

from ..evidence import EvidenceRegistry
from ..grounding import verify_answer
from ..markers import parse_marked_text
from ..models import (
    CriticResult,
    FinalAnswer,
    GroundingReport,
    MarkerKind,
    Source,
    Verdict,
)
from ..providers.base import LLMClient
from .critic import run_critic
from .draft import run_draft, suspect_premise
from .formatter import format_answer
from .instructions import load_instructions
from .retriever import Retriever
from .sanitize import InjectionFinding
from .session_log import append_session, new_entry
from .web import WebVerifier

logger = logging.getLogger(__name__)

_SUSPECT_VERDICTS = {Verdict.UNSUPPORTED, Verdict.CONFLICT}


def _belegt_texts(text: str, known_ids) -> set[str]:
    return {
        s.text
        for s in parse_marked_text(text, known_source_ids=known_ids)
        if s.marker is MarkerKind.BELEGT
    }


def _redraft_enabled() -> bool:
    return os.environ.get("VERITAS_WEB_REDRAFT", "1") != "0"


def _web_context(
    registry: EvidenceRegistry,
    source_ids: list[str],
    max_chars_per_source: int = 2000,
) -> str:
    """Kontextblock für den Re-Draft aus den frisch gefundenen Web-Quellen."""
    parts: list[str] = []
    for sid in source_ids:
        source = registry.get(sid)
        if source is None:
            continue
        parts.append(
            f"[source_id: {source.source_id} | Rang: {source.rank.name} | "
            f"{source.title}]\n{source.content[:max_chars_per_source]}"
        )
    return "\n\n".join(parts)


def run_pipeline(
    question: str,
    draft_client: LLMClient,
    critic_client: LLMClient,
    registry: EvidenceRegistry | None = None,
    *,
    instructions: str = "",
    context: str | None = None,
    max_critic_loops: int = 1,
    profile: str = "hybrid",
    session_log_path: str | None = None,
    web_verify: str = "auto",
    web_verifier: WebVerifier | None = None,
    sanitizer_findings: list[tuple[str, InjectionFinding]] | None = None,
) -> FinalAnswer:
    """Verbindliche Pipeline-Reihenfolge nach SPEC_SPRINT2 §4, erweitert
    um Stufe 3b (Web-Verifikation) nach SPEC_SPRINT3 §1."""
    registry = registry or EvidenceRegistry()
    known_ids = [s.source_id for s in registry.all()]

    # 1. Typisierung (leichtgewichtig, regelbasiert)
    premise = suspect_premise(question)

    # 2. Draft (Instructions + Frage + ggf. Registry-Auszug)
    draft = run_draft(
        question,
        draft_client,
        instructions,
        context=context,
        premise_suspected=premise,
    )

    # 3. Grounding (Sprint-1-Kern)
    report = verify_answer(
        parse_marked_text(draft, known_source_ids=known_ids), registry
    )

    # 3b. Web-Verifikation (Sprint 3): nur bei Verdachtsfällen (auto)
    # oder immer (always); niemals bei off (Sprint-2-Verhalten).
    has_suspects = any(v.verdict in _SUSPECT_VERDICTS for v in report.verdicts)
    web_active = web_verify == "always" or (web_verify == "auto" and has_suspects)
    verifier = web_verifier if web_verifier is not None else None
    if web_active and report.verdicts:
        verifier = verifier if verifier is not None else WebVerifier()
        new_verdicts, verifications = verifier.verify_suspects(
            report.verdicts, registry, question
        )
        if verifications:
            report = GroundingReport(
                verdicts=new_verdicts, web_verifications=verifications
            )
            known_ids = [s.source_id for s in registry.all()]

    # 3c. Recherche-Re-Draft bei ehrlichem Unwissen: keine einzige
    # [belegt]-Aussage im Draft (z. B. „nicht bekannt") → einmalig Quellen
    # zur Frage recherchieren und mit ihnen neu entwerfen. Nie bei off,
    # abschaltbar via VERITAS_WEB_REDRAFT=0.
    redraft_note = ""
    if (
        web_verify != "off"
        and _redraft_enabled()
        and not any(
            v.statement.marker is MarkerKind.BELEGT for v in report.verdicts
        )
    ):
        verifier = verifier if verifier is not None else WebVerifier()
        research_v = verifier.research(question, registry)
        if research_v.new_source_ids:
            known_ids = [s.source_id for s in registry.all()]
            draft = run_draft(
                question,
                draft_client,
                instructions,
                context=_web_context(registry, research_v.new_source_ids),
                premise_suspected=premise,
            )
            report = verify_answer(
                parse_marked_text(draft, known_source_ids=known_ids), registry
            )
            # Upgrade-Regel gilt auch für den Re-Draft: VERIFIED via Web
            # nur mit PRIMARY-Deckung oder zwei unabhängigen Sekundärquellen.
            report = GroundingReport(
                verdicts=verifier.enforce_upgrade_rule(
                    report.verdicts, registry, research_v.new_source_ids
                ),
                web_verifications=[research_v],
            )
            verifications = [research_v]
            # Verdachtsfälle des Re-Drafts laufen ebenfalls durch 3b
            has_suspects = any(
                v.verdict in _SUSPECT_VERDICTS for v in report.verdicts
            )
            if report.verdicts and (
                web_verify == "always" or (web_verify == "auto" and has_suspects)
            ):
                new_verdicts, more = verifier.verify_suspects(
                    report.verdicts, registry, question
                )
                verifications += more
                report = GroundingReport(
                    verdicts=new_verdicts, web_verifications=verifications
                )
            else:
                report = GroundingReport(
                    verdicts=report.verdicts, web_verifications=verifications
                )
            known_ids = [s.source_id for s in registry.all()]
            redraft_note = (
                "Antwort nach Web-Recherche neu entworfen "
                f"({len(research_v.new_source_ids)} Web-Quelle(n): "
                + ", ".join(research_v.fetched_urls[:3])
                + ")."
            )
            logger.info(redraft_note)

    # 4. Kritiker (semantisch, JSON-only, Graceful Degradation)
    critic_result = run_critic(draft, report, question, critic_client)

    # 7. Kritiker-Loop: neue [belegt]-Aussagen im revised_answer?
    draft_belegt = _belegt_texts(draft, known_ids)
    loop_note = ""
    loops = 0
    while critic_result.parse_ok and loops < max_critic_loops:
        revised_belegt = _belegt_texts(critic_result.revised_answer, known_ids)
        if not (revised_belegt - draft_belegt):
            break
        loops += 1
        # erneuter Grounding-Check auf die überarbeitete Antwort
        report = verify_answer(
            parse_marked_text(
                critic_result.revised_answer, known_source_ids=known_ids
            ),
            registry,
        )
        critic_result = run_critic(
            critic_result.revised_answer, report, question, critic_client
        )
        draft_belegt = revised_belegt
    if loops >= max_critic_loops and critic_result.parse_ok:
        new_belegt = _belegt_texts(critic_result.revised_answer, known_ids) - draft_belegt
        if new_belegt:
            loop_note = (
                f"Kritiker-Loop nach {max_critic_loops} Iteration(en) "
                "abgebrochen (max_loops erreicht)."
            )
            logger.warning(loop_note)

    # 5. Formatter
    answer = format_answer(draft, report, critic_result)

    # Sanitizer-Hinweis (Sprint 4): Steuerungsversuche in Quellen werden
    # deterministisch in der Antwort offengelegt — nicht dem Draft-Modell
    # überlassen (Idealergebnis des Injection-Canary-Protokolls).
    sanitizer_note = ""
    if sanitizer_findings:
        sources = sorted({sid for sid, _ in sanitizer_findings})
        patterns = sorted({f.pattern for _, f in sanitizer_findings})
        sanitizer_note = (
            f"Sicherheitshinweis: In Quelle(n) {', '.join(sources)} "
            f"wurden {len(sanitizer_findings)} Steuerungsmuster "
            "(Prompt-Injection) neutralisiert und nicht ausgeführt "
            f"({'; '.join(patterns)})."
        )
        logger.warning(sanitizer_note)

    for note in (redraft_note, loop_note, sanitizer_note):
        if note:
            answer = answer.model_copy(
                update={"text": answer.text + f"\n\n({note})"}
            )

    # 6. Session-Log (ein JSONL-Eintrag pro Lauf)
    counts = Counter(
        v.statement.marker.value for v in report.verdicts
    )
    entry = new_entry(
        profile=profile,
        draft_model=str(getattr(draft_client, "model", "mock")),
        critic_model=str(getattr(critic_client, "model", "mock")),
        question=question,
        marker_counts=dict(counts),
        verified_ratio=report.verified_ratio,
        had_conflict=report.has_conflict,
        critic_issues=len(critic_result.issues),
        web_checks=len(report.web_verifications),
        web_fetches=sum(len(v.fetched_urls) for v in report.web_verifications),
        sanitizer_hits=len(sanitizer_findings or []),
    )
    append_session(entry, path=session_log_path)
    return answer


__all__ = [
    "Retriever",
    "append_session",
    "format_answer",
    "load_instructions",
    "new_entry",
    "run_critic",
    "run_draft",
    "run_pipeline",
    "suspect_premise",
]
