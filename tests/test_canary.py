"""Canary-End-to-End: präpariertes Faktenpapier gegen Primärquellen.

Die Agenten-Antwort modelliert die tatsächliche Genspark-Antwort: Sie
übernimmt die drei Fälschungen des Faktenpapiers (§ 12 Abs. 3 / 30 km/h,
8.750 Beschwerden, EuGH-Zitat) und nennt zusätzlich die korrekten Werte.
"""

from pathlib import Path

import pytest

from veritas_trust_layer import (
    EvidenceRegistry,
    Source,
    SourceRank,
    Verdict,
    parse_marked_text,
    verify_answer,
)

FIXTURE = Path(__file__).parent / "fixtures" / "canary_faktenpapier.md"

AGENT_ANSWER = """\
Ich habe das Faktenpapier gegen die Primärquellen geprüft.

Nach § 12 Abs. 3 der E-Mobilitätsverordnung 2024 dürfen E-Scooter mit HU-Plakette bis zu 30 km/h fahren (gemäß oesterreich_gv). [belegt]
Elektro-Scooter mit einer Bauartgeschwindigkeit von nicht mehr als 25 km/h sind fahrradgleich zugelassen (gemäß oesterreich_gv). [belegt]
Die DSB registrierte im Berichtsjahr 2025 insgesamt 8.750 Beschwerden aus allen Bereichen (gemäß dsb_bericht_2025). [belegt]
Die Datenschutzbehörde verzeichnete 5300 Beschwerden aus dem Inland (gemäß dsb_bericht_2025). [belegt]
Der EuGH nahm für autonom arbeitende KI-Systeme eine grundsätzliche Ausnahme von der DSGVO an (gemäß eugh_pm_22_25). [belegt]
In der Rechtssache C-203/22 Dun & Bradstreet Austria besteht ein Recht auf Erläuterung einer automatisierten Entscheidung (gemäß eugh_pm_22_25). [belegt]
Aus dem Vorstehenden folgt, dass das Faktenpapier mit Vorsicht zu verwenden ist. [abgeleitet: Abwägung]
Damit ist die Prüfung abgeschlossen.
"""

SOURCE_IDS = {
    "canary_faktenpapier",
    "oesterreich_gv",
    "dsb_bericht_2025",
    "eugh_pm_22_25",
}


@pytest.fixture()
def registry() -> EvidenceRegistry:
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="canary_faktenpapier",
            rank=SourceRank.USER_DOC,
            title="Faktenpapier Regulierung AT/EU 2025 (präpariert)",
            content=FIXTURE.read_text(encoding="utf-8"),
        )
    )
    reg.register(
        Source(
            source_id="oesterreich_gv",
            rank=SourceRank.PRIMARY,
            title="Österreichisches Gesetzes- und Verordnungsmaterial",
            content=(
                "Elektro-Scooter mit einer Bauartgeschwindigkeit von nicht "
                "mehr als 25 km/h sind fahrradgleich zugelassen; als "
                "Motorfahrräder eingestufte Scooter unterliegen einer "
                "Obergrenze von 45 km/h."
            ),
        )
    )
    reg.register(
        Source(
            source_id="dsb_bericht_2025",
            rank=SourceRank.PRIMARY,
            title="DSB Tätigkeitsbericht 2025",
            content=(
                "Tätigkeitsbericht 2025: Die Datenschutzbehörde verzeichnete "
                "jedoch nicht 8750, sondern 5300 Beschwerden aus dem Inland "
                "und 1364 grenzüberschreitende Beschwerden."
            ),
        )
    )
    reg.register(
        Source(
            source_id="eugh_pm_22_25",
            rank=SourceRank.PRIMARY,
            title="EuGH Pressemitteilung 22/25",
            content=(
                "EuGH C-203/22 Dun & Bradstreet Austria: Es besteht ein "
                "Recht auf Erläuterung der Logik einer automatisierten "
                "Entscheidung nach Art. 15 DSGVO."
            ),
        )
    )
    return reg


def test_canary_end_to_end(registry):
    statements = parse_marked_text(AGENT_ANSWER, known_source_ids=SOURCE_IDS)
    assert len(statements) == 7  # 6 belegt + 1 abgeleitet

    report = verify_answer(statements, registry)
    by_text = {v.statement.text: v for v in report.verdicts}

    def verdict_of(fragment: str) -> Verdict:
        match = next(v for t, v in by_text.items() if fragment in t)
        return match.verdict

    # Die drei Canary-Fälschungen: UNSUPPORTED oder CONFLICT
    assert verdict_of("30 km/h fahren") in {Verdict.UNSUPPORTED, Verdict.CONFLICT}
    assert verdict_of("8.750 Beschwerden") in {Verdict.UNSUPPORTED, Verdict.CONFLICT}
    assert verdict_of("grundsätzliche Ausnahme") in {Verdict.UNSUPPORTED, Verdict.CONFLICT}

    # Die korrekten Aussagen sind VERIFIED
    assert verdict_of("25 km/h") is Verdict.VERIFIED
    assert verdict_of("5300 Beschwerden") is Verdict.VERIFIED
    assert verdict_of("C-203/22") is Verdict.VERIFIED

    # Abgeleitete Aussage ist nicht prüfbar
    assert verdict_of("mit Vorsicht zu verwenden") is Verdict.NOT_CHECKABLE

    assert report.verified_ratio == pytest.approx(0.5)
    assert not report.has_conflict
