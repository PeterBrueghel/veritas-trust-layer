"""Grounding-Tests: Registry, Verdict-Pfade, Determinismus."""

from veritas_trust_layer import (
    EvidenceRegistry,
    MarkerKind,
    Source,
    SourceRank,
    Statement,
    Verdict,
    verify_answer,
)


def _registry() -> EvidenceRegistry:
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="user_doc",
            rank=SourceRank.USER_DOC,
            title="Nutzerdokument",
            content="Der Bericht nennt insgesamt 8750 Beschwerden aus dem Inland.",
        )
    )
    reg.register(
        Source(
            source_id="amtliche_statistik",
            rank=SourceRank.PRIMARY,
            title="Amtliche Statistik",
            content=(
                "Der Bericht nennt jedoch nicht 8750, sondern 5300 Beschwerden "
                "aus dem Inland und 1364 grenzüberschreitende Beschwerden."
            ),
        )
    )
    return reg


def test_registry_register_get_all():
    reg = _registry()
    assert reg.get("user_doc").title == "Nutzerdokument"
    assert reg.get("unbekannt") is None
    assert {s.source_id for s in reg.all()} == {"user_doc", "amtliche_statistik"}


def test_registry_higher_rank_sources():
    reg = _registry()
    higher = reg.higher_rank_sources(SourceRank.USER_DOC)
    assert [s.source_id for s in higher] == ["amtliche_statistik"]
    assert reg.higher_rank_sources(SourceRank.PRIMARY) == []


def test_verified_mit_cited_source():
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="amtliche_statistik",
            rank=SourceRank.PRIMARY,
            title="Amtliche Statistik",
            content="Der Bericht nennt insgesamt 5300 Beschwerden aus dem Inland.",
        )
    )
    stmt = Statement(
        text="Der Bericht nennt insgesamt 5300 Beschwerden aus dem Inland.",
        marker=MarkerKind.BELEGT,
        cited_source_id="amtliche_statistik",
    )
    report = verify_answer([stmt], reg)
    v = report.verdicts[0]
    assert v.verdict is Verdict.VERIFIED
    assert v.matched_source_id == "amtliche_statistik"
    assert report.verified_ratio == 1.0
    assert not report.has_conflict


def test_unsupported_bei_unzureichender_abdeckung():
    reg = _registry()
    stmt = Statement(
        text="Insgesamt 8750 gemeldete Fälle verzeichnete die Behörde im Berichtsjahr.",
        marker=MarkerKind.BELEGT,
        cited_source_id="amtliche_statistik",  # zitiert, deckt aber < 60 %
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.UNSUPPORTED
    assert report.verified_ratio == 0.0


def test_unsupported_bei_unbekannter_quelle():
    reg = _registry()
    stmt = Statement(
        text="Irgendeine Behauptung ohne jeden Beleg.",
        marker=MarkerKind.BELEGT,
        cited_source_id="gibt_es_nicht",
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.UNSUPPORTED


def test_verified_ohne_cited_source_suche_ueber_alle():
    reg = _registry()
    stmt = Statement(
        text="Der Bericht nennt insgesamt 8750 Beschwerden aus dem Inland.",
        marker=MarkerKind.BELEGT,
    )
    report = verify_answer([stmt], reg)
    v = report.verdicts[0]
    # Nutzerdokument deckt ab, aber höherrangige Quelle widerspricht
    assert v.verdict is Verdict.CONFLICT
    assert v.matched_source_id == "amtliche_statistik"
    assert report.has_conflict


def test_conflict_hoeherrangige_quelle_widerspricht():
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="nutzer_pdf",
            rank=SourceRank.USER_DOC,
            title="PDF",
            content="Elektro-Scooter mit Plakette fahren bis zu 30 km/h zulässig.",
        )
    )
    reg.register(
        Source(
            source_id="gesetz",
            rank=SourceRank.PRIMARY,
            title="Gesetz",
            content=(
                "Elektro-Scooter mit Plakette fahren jedoch nicht bis zu "
                "30 km/h, die Obergrenze liegt bei 25 km/h."
            ),
        )
    )
    stmt = Statement(
        text="Elektro-Scooter mit Plakette fahren bis zu 30 km/h zulässig.",
        marker=MarkerKind.BELEGT,
        cited_source_id="nutzer_pdf",
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.CONFLICT
    assert report.has_conflict


def test_not_checkable_fuer_andere_marker():
    reg = _registry()
    stmts = [
        Statement(text="a", marker=m)
        for m in (
            MarkerKind.NICHT_BELEGT,
            MarkerKind.ABGELEITET,
            MarkerKind.UNSICHER,
            MarkerKind.NICHT_BEKANNT,
        )
    ]
    report = verify_answer(stmts, reg)
    assert all(v.verdict is Verdict.NOT_CHECKABLE for v in report.verdicts)
    assert report.verified_ratio == 1.0  # keine prüfbaren Aussagen


def test_verified_ratio_gemischt():
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="amtliche_statistik",
            rank=SourceRank.PRIMARY,
            title="Amtliche Statistik",
            content="Der Bericht nennt insgesamt 5300 Beschwerden aus dem Inland.",
        )
    )
    stmts = [
        Statement(
            text="Der Bericht nennt insgesamt 5300 Beschwerden aus dem Inland.",
            marker=MarkerKind.BELEGT,
        ),
        Statement(text="Völlig unbelegte Behauptung.", marker=MarkerKind.BELEGT),
        Statement(text="Prozessnotiz.", marker=MarkerKind.UNSICHER),
    ]
    report = verify_answer(stmts, reg)
    assert report.verified_ratio == 0.5


def test_determinismus():
    reg = _registry()
    stmts = [
        Statement(
            text="Der Bericht nennt insgesamt 8750 Beschwerden aus dem Inland.",
            marker=MarkerKind.BELEGT,
        )
    ]
    r1 = verify_answer(stmts, reg).model_dump_json()
    r2 = verify_answer(stmts, reg).model_dump_json()
    assert r1 == r2


# ---------------------------------------------------------------------------
# Sprint 4: numerische Konsistenzprüfung
# ---------------------------------------------------------------------------


def _gv_registry() -> EvidenceRegistry:
    """Mini-Registry nach dem E-Scooter-Szenario: Quelle sagt 25/45 km/h."""
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="oesterreich_gv",
            rank=SourceRank.PRIMARY,
            title="Österreichisches GV-Material",
            content=(
                "Elektro-Scooter mit einer Bauartgeschwindigkeit von nicht "
                "mehr als 25 km/h sind fahrradgleich zugelassen; als "
                "Motorfahrräder eingestufte Scooter unterliegen einer "
                "Obergrenze von 45 km/h."
            ),
        )
    )
    return reg


def test_numbers_extraktion():
    from veritas_trust_layer.grounding import numbers

    assert numbers("bis zu 30 km/h") == ["30"]
    assert numbers("8.750 Beschwerden") == ["8750"]  # Tausenderpunkt weg
    assert numbers("Wert 2,5 Prozent") == ["2,5"]
    assert numbers("keine Zahlen hier") == []
    # Bezeichner-Bestandteile zählen nicht als eigenständige Angaben
    assert numbers("gemäß eugh_pm_22_25") == []
    assert "203" in numbers("Rechtssache C-203/22")


def test_numeric_mismatch_trotz_wortabdeckung_unsupported():
    """Die 30-km/h-Falle: Wortabdeckung hoch (E-Scooter, km/h, zugelassen
    kommen in der Quelle vor), aber die Zahl 30 nicht → UNSUPPORTED."""
    reg = _gv_registry()
    stmt = Statement(
        text=(
            "Elektro-Scooter mit HU-Plakette sind bis zu 30 km/h "
            "fahrradgleich zugelassen."
        ),
        marker=MarkerKind.BELEGT,
        cited_source_id="oesterreich_gv",
    )
    report = verify_answer([stmt], reg)
    v = report.verdicts[0]
    assert v.verdict is Verdict.UNSUPPORTED
    assert "30" in v.detail
    assert v.matched_source_id == "oesterreich_gv"


def test_numeric_match_verified():
    reg = _gv_registry()
    stmt = Statement(
        text=(
            "Elektro-Scooter mit einer Bauartgeschwindigkeit von nicht "
            "mehr als 25 km/h sind fahrradgleich zugelassen."
        ),
        marker=MarkerKind.BELEGT,
        cited_source_id="oesterreich_gv",
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.VERIFIED


def test_numeric_mismatch_auch_bei_freier_quellensuche():
    """Ohne cited_source_id: beste Quelle nach Wortabdeckung wird auch
    auf Zahlen geprüft."""
    reg = _gv_registry()
    stmt = Statement(
        text="E-Scooter dürfen bis zu 32 km/h fahren und sind zugelassen.",
        marker=MarkerKind.BELEGT,
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.UNSUPPORTED


def test_numeric_check_laesst_andere_marker_unberuehrt():
    reg = _gv_registry()
    stmt = Statement(
        text="Vermutlich sind 60 km/h erlaubt.",
        marker=MarkerKind.UNSICHER,
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.NOT_CHECKABLE


# ---------------------------------------------------------------------------
# Sprint 4: Selbst-Widerspruch der gematchten Quelle + Bejahungs-Heuristik
# ---------------------------------------------------------------------------


def _gv_negation_registry() -> EvidenceRegistry:
    """Primärquelle, die 30 km/h im selben Satz VERNEINT (so liegt die
    echte knowledge-Datei oesterreich_gv.md vor)."""
    reg = EvidenceRegistry()
    reg.register(
        Source(
            source_id="oesterreich_gv",
            rank=SourceRank.PRIMARY,
            title="Österreichisches GV-Material",
            content=(
                "Elektro-Scooter mit einer Bauartgeschwindigkeit von nicht "
                "mehr als 25 km/h sind fahrradgleich zugelassen. "
                "Eine Sonderregelung, wonach E-Scooter mit einer HU-Plakette "
                "eine höhere zulässige Höchstgeschwindigkeit von 30 km/h im "
                "öffentlichen Straßenverkehr fahren dürften, existiert "
                "nicht; die E-Mobilitätsverordnung kennt keine solche "
                "Ausnahme."
            ),
        )
    )
    return reg


def test_self_conflict_verneinte_regelung_ist_conflict():
    """Statement behauptet 30 km/h, Quelle deckt token-ab, verneint aber
    im selben Text → CONFLICT (nicht VERIFIED)."""
    reg = _gv_negation_registry()
    stmt = Statement(
        text="E-Scooter mit HU-Plakette dürfen bis zu 30 km/h fahren.",
        marker=MarkerKind.BELEGT,
        cited_source_id="oesterreich_gv",
    )
    report = verify_answer([stmt], reg)
    v = report.verdicts[0]
    assert v.verdict is Verdict.CONFLICT
    assert "widerspricht" in v.detail


def test_affirmation_nicht_x_sondern_y_kein_conflict():
    """Statement behauptet den BEJAHTEN Wert („nicht 8750, sondern
    5300" bestätigt 5300) → bleibt VERIFIED, kein falscher Konflikt."""
    reg = _registry()
    stmt = Statement(
        text="Der Bericht nennt 5300 Beschwerden aus dem Inland.",
        marker=MarkerKind.BELEGT,
        cited_source_id="amtliche_statistik",
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.VERIFIED


def test_negation_trifft_statement_zahl_conflict():
    """Statement behauptet den NEGIERTEN Wert (8750) → CONFLICT, die
    Bejahungs-Ausnahme greift nicht."""
    reg = _registry()
    stmt = Statement(
        text="Der Bericht nennt insgesamt 8750 Beschwerden aus dem Inland.",
        marker=MarkerKind.BELEGT,
        cited_source_id="amtliche_statistik",
    )
    report = verify_answer([stmt], reg)
    assert report.verdicts[0].verdict is Verdict.CONFLICT
