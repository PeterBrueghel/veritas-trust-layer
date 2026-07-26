"""Parser-Tests: Marker-Erkennung, Segmentierung, Edge-Cases."""

from veritas_trust_layer import MarkerKind, parse_marked_text, parse_with_result


def test_belegt_einfach():
    stmts = parse_marked_text("Die Erde ist rund. [belegt]")
    assert len(stmts) == 1
    assert stmts[0].text == "Die Erde ist rund"
    assert stmts[0].marker is MarkerKind.BELEGT


def test_umlaute_und_grosskleinschreibung():
    stmts = parse_marked_text("Grüße aus Österreich, Straßen und Größen. [  BELEGT ]")
    assert len(stmts) == 1
    assert stmts[0].marker is MarkerKind.BELEGT
    assert "Österreich" in stmts[0].text


def test_nicht_belegt_und_unsicher_und_nicht_bekannt():
    text = (
        "Aussage eins. [nicht belegt] "
        "Aussage zwei. [unsicher] "
        "Aussage drei. [nicht bekannt]"
    )
    stmts = parse_marked_text(text)
    assert [s.marker for s in stmts] == [
        MarkerKind.NICHT_BELEGT,
        MarkerKind.UNSICHER,
        MarkerKind.NICHT_BEKANNT,
    ]


def test_abgeleitet_varianten():
    text = (
        "Aus dem Grundsatz folgt dies. [abgeleitet: Prinzip] "
        "Zweckmäßig ist das. [abgeleitet: teleologisch] "
        "Beides gilt. [Abgeleitet : praktische Konkordanz] "
        "Abgewogen wurde. [abgeleitet: Abwägung]"
    )
    stmts = parse_marked_text(text)
    assert len(stmts) == 4
    assert all(s.marker is MarkerKind.ABGELEITET for s in stmts)
    assert [s.derivation_kind for s in stmts] == [
        "Prinzip",
        "Teleologisch",
        "praktische Konkordanz",
        "Abwägung",
    ]


def test_prozessaussagen_ohne_marker_werden_gezaehlt():
    text = (
        "Ich prüfe nun die Quellen. "
        "Die DSB meldete 5300 Beschwerden. [belegt] "
        "Damit bin ich fertig."
    )
    result = parse_with_result(text)
    assert len(result.statements) == 1
    assert result.unmarked_sentences == 2


def test_semikolon_teilsatz_segmentierung():
    text = "Erster Teilsatz; zweiter Teilsatz. [belegt]"
    stmts = parse_marked_text(text)
    assert len(stmts) == 1
    assert stmts[0].text == "zweiter Teilsatz"


def test_abkuerzungen_brechen_einheit_nicht():
    text = "Nach § 12 Abs. 3 und Art. 15 DSGVO gilt dies. [belegt]"
    stmts = parse_marked_text(text)
    assert len(stmts) == 1
    assert "Abs. 3" in stmts[0].text
    assert "Art. 15" in stmts[0].text


def test_listenzeilen_sind_eigene_einheiten():
    text = "- Punkt A gilt. [belegt]\n- Punkt B gilt. [unsicher]\n- Punkt C ohne Marker"
    result = parse_with_result(text)
    assert [s.marker for s in result.statements] == [
        MarkerKind.BELEGT,
        MarkerKind.UNSICHER,
    ]
    assert result.statements[0].text == "Punkt A gilt"
    assert result.unmarked_sentences == 1


def test_tabellenzeilen_sind_eigene_einheiten():
    text = "| 25 km/h | zulässig | [belegt] |"
    stmts = parse_marked_text(text)
    assert len(stmts) == 1
    assert stmts[0].marker is MarkerKind.BELEGT


def test_cited_source_id_aus_text():
    stmts = parse_marked_text(
        "Der Wert steht in dsb_bericht_2025. [belegt]",
        known_source_ids={"dsb_bericht_2025", "andere_quelle"},
    )
    assert stmts[0].cited_source_id == "dsb_bericht_2025"
    stmts2 = parse_marked_text("Kein Quellenname hier. [belegt]")
    assert stmts2[0].cited_source_id is None


def test_belegt_mit_source_id_annotation():
    """[belegt: source_id: X] — wie qwen3:14b sie real erzeugt."""
    stmts = parse_marked_text(
        "Mit HU-Plakette gilt 30 km/h. [belegt: source_id: faktenpapier]"
    )
    assert len(stmts) == 1
    assert stmts[0].marker is MarkerKind.BELEGT
    assert stmts[0].cited_source_id == "faktenpapier"
    assert "30 km/h" in stmts[0].text


def test_belegt_mit_direktive_annotation():
    """[belegt: Direktive] ist BELEGT ohne source_id (v2.1 §4)."""
    stmts = parse_marked_text(
        "Ich habe kein inneres Wahrheitsorgan. [belegt: Direktive]"
    )
    assert len(stmts) == 1
    assert stmts[0].marker is MarkerKind.BELEGT
    assert stmts[0].cited_source_id is None


def test_annotation_wird_nicht_von_textsuche_ueberschrieben():
    stmts = parse_marked_text(
        "Die Quelle dsb_bericht_2025 nennt 30 km/h. [belegt: source_id: faktenpapier]",
        known_source_ids={"faktenpapier", "dsb_bericht_2025"},
    )
    assert len(stmts) == 1
    assert stmts[0].cited_source_id == "faktenpapier"
