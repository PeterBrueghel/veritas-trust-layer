"""Tests für Formatter, Session-Log und Retriever."""

from __future__ import annotations

import json
import re

from veritas_trust_layer.evidence import EvidenceRegistry
from veritas_trust_layer.models import (
    CriticIssue,
    CriticResult,
    GroundingReport,
    MarkerKind,
    SourceRank,
    Statement,
    StatementVerdict,
    Verdict,
)
from veritas_trust_layer.pipeline.formatter import format_answer
from veritas_trust_layer.pipeline.retriever import (
    Retriever,
    parse_sources_yaml,
)
from veritas_trust_layer.pipeline.session_log import append_session, new_entry


def _verdict(text, verdict, detail="d"):
    return StatementVerdict(
        statement=Statement(text=text, marker=MarkerKind.BELEGT),
        verdict=verdict,
        detail=detail,
    )


def _critic(issues=None, revised="X gilt. [belegt]", parse_ok=True):
    return CriticResult(
        issues=issues or [],
        revised_answer=revised,
        critic_model="mistral:7b",
        parse_ok=parse_ok,
    )


def test_formatter_applies_downgrade_and_open_section():
    report = GroundingReport(
        verdicts=[_verdict("X gilt", Verdict.UNSUPPORTED, "keine Quelle deckt ab")]
    )
    issue = CriticIssue(
        statement_text="X gilt",
        issue="unsupported_claim",
        action="downgrade_marker",
        rationale="Quelle fehlt",
    )
    answer = format_answer("X gilt. [belegt]", report, _critic(issues=[issue]))
    assert "[nicht belegt]" in answer.text
    assert "[belegt]" not in answer.text
    assert answer.critic_applied is True
    assert "Offen:" in answer.text
    assert answer.open_points


def test_formatter_graceful_degradation_uses_draft():
    report = GroundingReport(
        verdicts=[_verdict("X gilt", Verdict.VERIFIED)]
    )
    answer = format_answer(
        "X gilt. [belegt]",
        report,
        _critic(revised="kaputt", parse_ok=False),
    )
    assert answer.text.startswith("X gilt. [belegt]")
    assert answer.critic_applied is False


def test_formatter_conflict_note_and_confidence_qualitative():
    report = GroundingReport(
        verdicts=[_verdict("X gilt", Verdict.CONFLICT, "Quelle widerspricht")]
    )
    issue = CriticIssue(
        statement_text="X gilt",
        issue="conflict_unresolved",
        action="add_conflict_note",
        rationale="Primärquelle sagt Gegenteil",
    )
    answer = format_answer("X gilt. [belegt]", report, _critic(issues=[issue]))
    assert "Konflikt-Hinweis" in answer.text
    assert "Offen:" in answer.text
    # confidence_note: qualitativ, niemals numerisch (§6.3)
    assert not re.search(r"\d", answer.confidence_note)


def test_session_log_jsonl_append(tmp_path):
    path = tmp_path / "log.jsonl"
    entry1 = new_entry(
        profile="hybrid",
        draft_model="kimi-k3",
        critic_model="mistral:7b",
        question="Frage 1",
        marker_counts={"belegt": 2, "unsicher": 1},
        verified_ratio=0.5,
        had_conflict=True,
        critic_issues=1,
    )
    entry2 = entry1.model_copy(update={"question": "Frage 2"})
    append_session(entry1, path=path)
    append_session(entry2, path=path)
    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    parsed = [json.loads(line) for line in lines]
    assert parsed[0]["question"] == "Frage 1"
    assert parsed[1]["question"] == "Frage 2"
    assert parsed[0]["marker_counts"] == {"belegt": 2, "unsicher": 1}
    assert "T" in parsed[0]["ts"]  # ISO-8601


def test_sources_yaml_rank_declaration():
    specs = parse_sources_yaml(
        """
# Kommentar
- source_id: dsb_bericht_2025
  rank: PRIMARY
  title: DSB Tätigkeitsbericht
  url: https://example.org/dsb
  file: dsb.md
- source_id: notizen
  rank: USER_DOC
  title: Eigene Notizen
"""
    )
    assert specs[0].source_id == "dsb_bericht_2025"
    assert specs[0].rank is SourceRank.PRIMARY
    assert specs[0].url == "https://example.org/dsb"
    assert specs[1].rank is SourceRank.USER_DOC


def test_retriever_keyword_scoring_and_context(tmp_path):
    (tmp_path / "scooter.md").write_text(
        "Elektro-Scooter dürfen höchstens 25 km/h schnell sein.\n\n"
        "Scooter gelten als Kleinfahrzeuge.",
        encoding="utf-8",
    )
    (tmp_path / "datenschutz.md").write_text(
        "Die DSB bearbeitete 5300 Beschwerden aus dem Inland.",
        encoding="utf-8",
    )
    retriever = Retriever(knowledge_dir=tmp_path)
    retriever.load()
    assert len(retriever.chunks) == 3
    top = retriever.top_chunks("Wie schnell dürfen Elektro-Scooter fahren?", k=3)
    assert top[0].source_id == "scooter"
    context = retriever.build_context("Beschwerden bei der DSB?")
    assert "[source_id: datenschutz | Rang:" in context

    registry = EvidenceRegistry()
    retriever.register_into(registry)
    src = registry.get("scooter")
    assert src is not None
    assert src.rank is SourceRank.USER_DOC  # Default ohne sources.yaml


def test_retriever_sources_yaml_rank_override(tmp_path):
    (tmp_path / "dsb.md").write_text(
        "Die DSB bearbeitete 5300 Beschwerden aus dem Inland.",
        encoding="utf-8",
    )
    yaml_path = tmp_path / "sources.yaml"
    yaml_path.write_text(
        "- source_id: dsb\n  rank: PRIMARY\n  title: DSB Bericht\n",
        encoding="utf-8",
    )
    retriever = Retriever(knowledge_dir=tmp_path, sources_yaml=yaml_path)
    registry = EvidenceRegistry()
    retriever.load()
    retriever.register_into(registry)
    assert registry.get("dsb").rank is SourceRank.PRIMARY
