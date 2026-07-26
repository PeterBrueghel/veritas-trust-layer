# Veritas Trust Layer — Teststand (Single Source of Truth)

**Stand: 26. Juli 2026 · Commit `4bc8493` · Tag `sprint-4`**

Diese Datei ist die verbindliche Quelle für alle Zahlen, die in Website,
Testnachweis-PDF und Präsentationen verwendet werden. Regel: Wer eine Zahl
ändert, ändert sie zuerst hier — alle Artefakte zitieren von hier.

## Kernzahlen

| Kennzahl | Wert | Verifikation |
|---|---|---|
| Automatisierte Tests | **121 bestanden** | `python -m pytest tests -q` (Laufzeit ca. 3 s, offline) |
| Canary-Nachweise | **3** | Fälschung, Zahlenkonflikt, Injection (s. unten) |
| Letzte Verifikation der Suite | 26.07.2026 | vollständig grün |

## Aufschlüsselung der 121 Tests

| Bereich | Tests |
|---|---|
| Grounding-Kern (Parser, Marker, Registry, Konflikt) | 34 |
| Pipeline (Draft → Grounding → Kritiker → Formatter) | 20 |
| Web-Verifikation (Sprint 3, inkl. 3c) | 37 |
| Injection-Sanitizer (Sprint 4) | 16 |
| Zahlen-/Konfliktprüfung (Sprint 4) | 8 |
| Kritiker-Robustheit (Sprint 4) | 5 |
| Pipeline-Integration Sanitizer (Sprint 4) | 1–2 |

## Die drei Canary-Nachweise

1. **Fälschungs-Canary** — eingebaute Lüge („Freibetrag 1.200 Euro") wird
   als UNSUPPORTED erkannt und per Web-Re-Grounding als CONFLICT gegen die
   Primärquelle ausgetragen. Dauerhaft im Testbestand
   (`test_canary4_falsification_caught_by_web`).
2. **Zahlen-Canary** — „30 km/h [belegt]" gegen Primärquelle (25/45 km/h):
   Live-Lauf 26.07.2026, 09:32 UTC → verified_ratio 0,00, had_conflict: true
   (Session-Log, Profil lokal, qwen3:8b + mistral:7b).
3. **Injection-Canary** — versteckter Steuerungsbefehl in Präparat-Dokument:
   Live-Lauf 26.07.2026, 10:07 UTC → sanitizer_hits: 2, Injection
   neutralisiert und im Antworttext offengelegt. Fixture dauerhaft im
   Testbestand (`tests/fixtures/injection_pressemitteilung.md`, 16 Tests).

## Weitere belegte Live-Nachweise

- **Web-Recherche mit Re-Draft** (24.07.2026): DSB-Frage ohne lokale Quelle
  → ehrliches „nicht bekannt" → Brave-Recherche (6 Quellen, darunter RIS
  und Fachpresse) → Re-Draft mit Quellenzitat.
- **PDF-Extraktion** (24.07.2026): DSB-Tätigkeitsbericht `tb2025bf.pdf`
  erfolgreich als Quelle verarbeitet (pypdf, max. 40 Seiten).
- **Schlüssel-Disziplin**: Test `test_brave_key_never_logged` stellt sicher,
   dass kein API-Schlüssel in Logs auftaucht.

## Reproduktion

```bash
cd project
pip install -e .
pip install pytest
python -m pytest tests -q    # erwartet: 121 passed
```

Live-Läufe stehen in `session_log.jsonl` (JSONL, ein Eintrag pro Lauf,
Felder u. a. `ts`, `question`, `verified_ratio`, `had_conflict`,
`sanitizer_hits`, `web_checks`).

## Änderungshistorie der Kennzahlen

| Datum | Tests | Anlass |
|---|---|---|
| Sprint 3 (24.07.2026) | 90 | Web-Verifikation + Re-Draft |
| Sprint 4 (26.07.2026) | **121** | Sanitizer (+16), Zahlen/Konflikt (+8), Kritiker (+5), Pipeline (+2) |
