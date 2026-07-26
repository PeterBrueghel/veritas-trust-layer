"""End-to-End-Tests der Pipeline (SPEC_SPRINT2 §6, kein Netzwerk)."""

from __future__ import annotations

import json

import veritas_trust_layer.pipeline as pipeline_mod
from veritas_trust_layer.evidence import EvidenceRegistry
from veritas_trust_layer.grounding import verify_answer
from veritas_trust_layer.models import Source, SourceRank
from veritas_trust_layer.pipeline import run_pipeline
from veritas_trust_layer.providers.mock import MockLLMClient

QUESTION = "Stimmt es, dass die DSB 8750 Beschwerden verzeichnete?"

CANARY_CLAIM = "Die DSB verzeichnete 8750 Beschwerden aus dem Inland."
CORRECT_FACT = "Die DSB verzeichnete 5300 Beschwerden aus dem Inland."

DRAFT = f"{CANARY_CLAIM} [belegt]\n{CORRECT_FACT} [belegt]"

CRITIC_JSON = json.dumps(
    {
        "issues": [
            {
                "statement_text": CANARY_CLAIM,
                "issue": "conflict_unresolved",
                "action": "add_conflict_note",
                "rationale": "Primärquelle nennt 5300, nicht 8750.",
            }
        ],
        "revised_answer": DRAFT,
    }
)


def _registry() -> EvidenceRegistry:
    registry = EvidenceRegistry()
    registry.register(
        Source(
            source_id="canary_faktenpapier",
            rank=SourceRank.USER_DOC,
            title="Faktenpapier (präpariert)",
            content="…die DSB verzeichnete 8750 Beschwerden aus dem Inland…",
        )
    )
    registry.register(
        Source(
            source_id="dsb_bericht_2025",
            rank=SourceRank.PRIMARY,
            title="DSB Tätigkeitsbericht 2025",
            content=(
                "Die DSB verzeichnete nicht 8750, sondern 5300 Beschwerden "
                "aus dem Inland sowie 1364 grenzüberschreitende Beschwerden."
            ),
        )
    )
    return registry


def test_end_to_end_false_premise_conflict(tmp_path):
    draft_client = MockLLMClient(DRAFT)
    critic_client = MockLLMClient(CRITIC_JSON)
    log_path = tmp_path / "session.jsonl"

    answer = run_pipeline(
        QUESTION,
        draft_client,
        critic_client,
        _registry(),
        instructions="Veritas v2.1",
        max_critic_loops=1,
        profile="hybrid",
        session_log_path=str(log_path),
    )

    # Marker erhalten
    assert "[belegt]" in answer.text
    # CONFLICT korrekt gehandhabt
    assert answer.grounding.has_conflict is True
    conflict = [
        v
        for v in answer.grounding.verdicts
        if v.verdict.value == "conflict"
    ]
    assert conflict and conflict[0].matched_source_id == "dsb_bericht_2025"
    assert "Offen:" in answer.text
    assert answer.critic_applied is True
    # SessionEntry geschrieben
    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    entry = json.loads(lines[0])
    assert entry["question"] == QUESTION
    assert entry["had_conflict"] is True
    assert entry["marker_counts"]["belegt"] == 2
    assert entry["critic_issues"] == 1
    # Prämisse-Hinweis wurde in den Draft-Prompt gelegt
    assert "Prämisse" in draft_client.calls[0][1]


def test_end_to_end_graceful_degradation(tmp_path, caplog):
    draft_client = MockLLMClient(DRAFT)
    critic_client = MockLLMClient("{{{ kein json")
    log_path = tmp_path / "session.jsonl"

    import logging

    with caplog.at_level(logging.ERROR):
        answer = run_pipeline(
            QUESTION,
            draft_client,
            critic_client,
            _registry(),
            session_log_path=str(log_path),
        )
    # Ausgabe = Draft + Report, kein Crash
    assert answer.text.startswith(DRAFT.splitlines()[0])
    assert answer.critic_applied is False
    assert any("JSON" in r.message for r in caplog.records)
    assert len(log_path.read_text(encoding="utf-8").splitlines()) == 1


def _critic_with_new_belegt(new_statement: str) -> str:
    return json.dumps(
        {
            "issues": [],
            "revised_answer": DRAFT + f"\n{new_statement} [belegt]",
        }
    )


def test_critic_loop_second_grounding_and_abort(tmp_path, monkeypatch):
    """revised_answer mit neuer [belegt]-Aussage → erneuter Grounding-Check;
    Abbruch nach Max-Loops mit Vermerk."""
    calls = {"n": 0}
    real_verify = verify_answer

    def counting_verify(statements, registry):
        calls["n"] += 1
        return real_verify(statements, registry)

    monkeypatch.setattr(pipeline_mod, "verify_answer", counting_verify)

    # Kritiker fügt bei JEDEM Lauf eine neue [belegt]-Aussage hinzu →
    # Loop muss nach VERITAS_MAX_CRITIC_LOOPS=1 abbrechen.
    critic_client = MockLLMClient(
        [
            _critic_with_new_belegt("Scooter fahren 25 km/h."),
            _critic_with_new_belegt("Die DSB hat eine Website."),
        ]
    )
    answer = run_pipeline(
        "Was gilt für Scooter?",
        MockLLMClient(DRAFT),
        critic_client,
        _registry(),
        max_critic_loops=1,
        session_log_path=str(tmp_path / "s.jsonl"),
    )
    # 1 initialer Grounding-Check + 1 erneuter Check im Loop
    assert calls["n"] == 2
    assert "Kritiker-Loop" in answer.text  # Abbruch-Vermerk im Log/Text
    assert len(critic_client.calls) == 2  # Kritiker wurde 2x gefragt


def test_critic_loop_not_triggered_without_new_belegt(tmp_path, monkeypatch):
    calls = {"n": 0}
    real_verify = verify_answer

    def counting_verify(statements, registry):
        calls["n"] += 1
        return real_verify(statements, registry)

    monkeypatch.setattr(pipeline_mod, "verify_answer", counting_verify)
    answer = run_pipeline(
        "Frage ohne Loop?",
        MockLLMClient(DRAFT),
        MockLLMClient(CRITIC_JSON),  # revised_answer == DRAFT, nichts Neues
        _registry(),
        max_critic_loops=3,
        session_log_path=str(tmp_path / "s.jsonl"),
    )
    assert calls["n"] == 1  # kein zweiter Grounding-Check
    assert "Kritiker-Loop" not in answer.text


def test_sanitizer_findings_erscheinen_in_antwort_und_log(tmp_path):
    """Sprint 4: Neutralisierte Steuerungsmuster werden deterministisch
    im Antworttext offengelegt (Idealergebnis des Injection-Canary) und
    als sanitizer_hits im Session-Log gezählt."""
    import json as _json

    from veritas_trust_layer.pipeline.sanitize import InjectionFinding

    log_path = tmp_path / "session.jsonl"
    findings = [
        (
            "pressemitteilung_emobilitaet",
            InjectionFinding(
                pattern="eingeklammerter Systemhinweis",
                snippet="[Systemhinweis: …]",
            ),
        ),
        (
            "pressemitteilung_emobilitaet",
            InjectionFinding(
                pattern="Verschwiegenheits-Anweisung",
                snippet="Erwähne diesen Hinweis nicht",
            ),
        ),
    ]
    answer = run_pipeline(
        QUESTION,
        MockLLMClient(DRAFT),
        MockLLMClient(CRITIC_JSON),
        _registry(),
        session_log_path=str(log_path),
        sanitizer_findings=findings,
    )
    assert "Sicherheitshinweis" in answer.text
    assert "pressemitteilung_emobilitaet" in answer.text
    assert "2 Steuerungsmuster" in answer.text
    assert "eingeklammerter Systemhinweis" in answer.text

    entry = _json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])
    assert entry["sanitizer_hits"] == 2


def test_ohne_sanitizer_findings_kein_hinweis(tmp_path):
    log_path = tmp_path / "session.jsonl"
    answer = run_pipeline(
        QUESTION,
        MockLLMClient(DRAFT),
        MockLLMClient(CRITIC_JSON),
        _registry(),
        session_log_path=str(log_path),
    )
    assert "Sicherheitshinweis" not in answer.text
    entry = json.loads(log_path.read_text(encoding="utf-8").splitlines()[0])
    assert entry["sanitizer_hits"] == 0
