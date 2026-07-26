"""Tests für Instructions-Extraktion, Draft-Typisierung und Kritiker."""

from __future__ import annotations

import pytest

from veritas_trust_layer.models import (
    GroundingReport,
    Statement,
    StatementVerdict,
    MarkerKind,
    Verdict,
)
from veritas_trust_layer.pipeline.critic import run_critic
from veritas_trust_layer.pipeline.draft import run_draft, suspect_premise
from veritas_trust_layer.pipeline.instructions import (
    InstructionsError,
    extract_instruction_section,
    load_instructions,
)
from veritas_trust_layer.providers.mock import MockLLMClient

from pathlib import Path

REAL_DIRECTIVE = str(
    Path(__file__).resolve().parents[2] / "VERITAS_DIREKTIVE_V2_1_PHRONESIS.md"
)


def test_instructions_real_directive_section_only():
    text = load_instructions(REAL_DIRECTIVE)
    assert text.startswith("# VERITAS")
    assert "Custom-Agent-Instructions" not in text  # Vorspann abgeschnitten
    assert "Changelog" not in text  # Nachspann abgeschnitten


def test_instructions_requires_two_separators():
    with pytest.raises(InstructionsError):
        extract_instruction_section("kein Trenner hier")


def test_suspect_premise():
    assert suspect_premise("Stimmt es, dass KI immer Recht hat?")
    assert suspect_premise("Warum ist X besser als Y?")
    assert not suspect_premise("Was regelt der AI Act?")


def test_run_draft_adds_premise_hint_and_context():
    client = MockLLMClient("Entwurf. [belegt]")
    result = run_draft(
        "Stimmt es, dass X gilt?",
        client,
        "INSTRUCTIONS",
        context="[source_id: q1]\nInhalt",
    )
    assert result == "Entwurf. [belegt]"
    system, prompt = client.calls[0]
    assert system == "INSTRUCTIONS"
    assert "Prämisse" in prompt
    assert "q1" in prompt


def _report() -> GroundingReport:
    return GroundingReport(
        verdicts=[
            StatementVerdict(
                statement=Statement(text="X gilt.", marker=MarkerKind.BELEGT),
                verdict=Verdict.UNSUPPORTED,
                detail="keine Quelle",
            )
        ]
    )


def test_critic_valid_json():
    payload = (
        '{"issues": [{"statement_text": "X gilt.",'
        ' "issue": "unsupported_claim", "action": "downgrade_marker",'
        ' "rationale": "nicht gedeckt"}],'
        ' "revised_answer": "X gilt möglicherweise. [nicht belegt]"}'
    )
    client = MockLLMClient(payload)
    result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is True
    assert result.issues[0].action == "downgrade_marker"
    assert result.critic_model == "unknown"  # MockLLMClient hat kein model-Attribut


def test_critic_broken_json_graceful(caplog):
    client = MockLLMClient("das ist kein JSON {{{")
    with caplog.at_level("ERROR"):
        result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is False
    assert result.revised_answer == "X gilt. [belegt]"
    assert result.issues == []
    assert any("JSON" in r.message for r in caplog.records)


def test_critic_schema_violation_graceful(caplog):
    client = MockLLMClient('{"issues": [{"bad": true}], "revised_answer": "y"}')
    with caplog.at_level("ERROR"):
        result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is False


def test_critic_client_error_graceful():
    class FailingClient:
        def complete(self, system, prompt):
            raise RuntimeError("Endpunkt down")

    result = run_critic("X gilt. [belegt]", _report(), "Frage?", FailingClient())
    assert result.parse_ok is False


def test_critic_json_with_control_chars_recovered():
    """Rohe Newlines in JSON-Strings (typisch bei lokalen Modellen) werden
    sanitisiert statt die Kritik zu verlieren."""
    payload = (
        '{"issues": [{"statement_text": "X gilt.",'
        ' "issue": "unsupported_claim", "action": "keep",'
        ' "rationale": "Zeile1\nZeile2"}],'
        ' "revised_answer": "Y. [nicht belegt]"}'
    )
    # \n als rohes Steuerzeichen im String (ungültiges JSON)
    payload = payload.replace("\\n", "\n")
    client = MockLLMClient(payload)
    result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is True
    assert result.revised_answer == "Y. [nicht belegt]"


def test_critic_missing_rationale_repaired(caplog):
    """Lokale 7B-Modelle lassen das Pflichtfeld 'rationale' gern weg.
    Statt die komplette Kritik zu verwerfen (parse_ok=False), wird ein
    Platzhalter ergänzt und eine Warnung geloggt."""
    payload = (
        '{"issues": [{"statement_text": "X gilt.",'
        ' "issue": "unsupported_claim", "action": "keep"},'
        ' {"statement_text": "Y gilt.",'
        ' "issue": "overconfidence", "action": "keep", "rationale": ""}],'
        ' "revised_answer": "X gilt. [nicht belegt]"}'
    )
    client = MockLLMClient(payload)
    with caplog.at_level("WARNING"):
        result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is True
    assert len(result.issues) == 2
    assert all(i.rationale for i in result.issues)  # keine leeren rationale
    assert any("rationale" in r.message for r in caplog.records)


def test_critic_other_missing_fields_still_graceful(caplog):
    """Nur 'rationale' wird repariert — fehlen andere Pflichtfelder,
    bleibt es bei Graceful Degradation."""
    payload = (
        '{"issues": [{"action": "keep", "rationale": "ok"}],'
        ' "revised_answer": "y"}'
    )
    client = MockLLMClient(payload)
    with caplog.at_level("ERROR"):
        result = run_critic("X gilt. [belegt]", _report(), "Frage?", client)
    assert result.parse_ok is False


def test_critic_system_prompt_has_rationale_example():
    """Der Systemprompt führt rationale als Pflichtfeld mit Beispiel —
    kleine lokale Modelle folgen Beispielen zuverlässiger als Schemas."""
    from veritas_trust_layer.pipeline.critic import _SYSTEM

    assert "PFLICHTFELD" in _SYSTEM
    assert '"rationale"' in _SYSTEM
    assert "Beispiel" in _SYSTEM


def test_critic_placeholder_revised_answer_falls_back_to_draft(caplog):
    """Kopiert das Modell den Platzhalter aus dem Prompt-Beispiel
    (»<unveränderter Entwurf>«), wird der Original-Draft verwendet."""
    payload = (
        '{"issues": [], "revised_answer": "<unveränderter Entwurf>"}'
    )
    client = MockLLMClient(payload)
    with caplog.at_level("WARNING"):
        result = run_critic(
            "E-Scooter sind bis 25 km/h zugelassen. [belegt]",
            _report(),
            "Frage?",
            client,
        )
    assert result.parse_ok is True
    assert result.revised_answer == (
        "E-Scooter sind bis 25 km/h zugelassen. [belegt]"
    )
    assert any("Platzhalter" in r.message for r in caplog.records)


def test_critic_real_text_with_marker_words_not_mistaken():
    """Ein echter Entwurf, der zufaellig Worte wie 'Entwurf' enthaelt,
    gilt nicht als Platzhalter (hohe Wortüberlappung)."""
    draft = "Der Entwurf der Verordnung sieht 25 km/h vor. [belegt]"
    payload = (
        '{"issues": [], "revised_answer": '
        '"Der Entwurf der Verordnung sieht 25 km/h vor. [belegt]"}'
    )
    client = MockLLMClient(payload)
    result = run_critic(draft, _report(), "Frage?", client)
    assert result.parse_ok is True
    assert result.revised_answer == draft
