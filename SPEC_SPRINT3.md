# SPEC_SPRINT3.md — Veritas Trust Layer, Sprint 3 (Web-Verifikation)
**Baut auf Sprint 1+2 auf. Bestehende Schnittstellen bleiben unverändert (SPEC.md, SPEC_SPRINT2.md gelten fort). Neue Schnittstellen hier sind verbindlich.**

## 0. Ziel und Motivation

Sprint 1+2 prüfen `[belegt]`-Aussagen gegen die **lokale** Registry (`knowledge/`). Damit bleibt eine Fälschungsklasse unentdeckt: Behauptungen, zu denen **keine lokale Primärquelle** registriert ist — sie werden UNSUPPORTED (nicht falsifiziert) oder schlimmer: bei Treffer im Schicht-C-Dokument VERIFIED, obwohl sie falsch sind. Das ist der vom v2.1-Changelog geforderte **vierte Canary**.

Sprint 3 schließt die Lücke: UNSUPPORTED- und CONFLICT-Verdachtsfälle lösen eine **gezielte Web-Nachrecherche gegen Primärquellen** aus. Die Pipeline verlässt dabei nicht ihr Grundprinzip: *Jede Verifikation, die deterministisch möglich ist, ist Code — nicht Modell.*

**Kernprinzipien (aus Direktive v2.1 §5 und der 7-Stufen-Architektur):**
1. Primärquelle zuerst: Die Suche zielt auf Gesetzestext, amtliche Statistik, Gerichtsentscheidung — nicht auf News.
2. Provenienz vor Mehrheit: Zwei unabhängige Primärquellen schlagen zehn voneinander abschreibende Sekundärquellen (Epistemic-Echo-Schutz).
3. Offline-Tests: Kein Netz in `pytest`. Web-Zugriffe sind in Tests durch Fixtures/Mocks ersetzt.
4. Keys weiterhin nur via Env. Die Suche funktioniert ohne Key (DuckDuckGo-HTML), Key-gestützte Provider sind optional.

## 1. Architektur: neue Pipeline-Position

Sprint-2-Fluss bleibt. Neu ist Stufe **3b** zwischen Grounding und Kritiker:

```
[1] Typisierung → [2] Draft → [3] Grounding (lokale Registry)
                                 │
                    UNSUPPORTED / CONFLICT vorhanden?
                                 │ ja
                                 ▼
              [3b] WEB-VERIFIKATION (neu, nur für Verdachtsfälle)
                   pro Statement: Query-Bau → Suche (primärdomänen-first)
                   → Fetch → Klassifikation (Rang) → Registry-Erweiterung
                   → Re-Grounding NUR der Verdachts-Statements
                                 │
                                 ▼
              [4] Kritiker → [5] Formatter → [6] Session-Log
```

- Web-Verifikation läuft **nicht** bei jeder Anfrage, sondern nur, wenn der GroundingReport UNSUPPORTED- oder CONFLICT-Verdicts enthält (`VERITAS_WEB_VERIFY=auto|always|off`, Default `auto`).
- **Abbruchkriterium (verbindlich):** max. `VERITAS_WEB_MAX_STATEMENTS` (Default 3) Statements pro Lauf, max. `VERITAS_WEB_MAX_FETCHES` (Default 6) Fetches pro Statement, 1 Re-Grounding-Durchlauf. Keine Iterationsschleife. Bei Budget-Erschöpfung: Vermerk im Log, Statements behalten ihr ursprüngliches Verdict.

## 2. Neue Module

```
pipeline/
├── web/
│   ├── __init__.py
│   ├── queries.py        # Query-Bau aus Statement (Inhaltswörter + Domänen-Hints)
│   ├── search.py         # SearchProvider-Protokoll + DuckDuckGoHTMLProvider (stdlib, keylos)
│   ├── fetch.py          # WebFetcher: urllib, robots.txt, Timeouts, Größenlimit, Cache
│   ├── extract.py        # HTML→Text (stdlib html.parser), kein JS, kein externer Parser
│   ├── classify.py       # Rang-Inferenz anhand domains.yaml + Inhaltssignalen
│   ├── verify.py         # Orchestrierung: Statement → neue Sources → Re-Grounding
│   └── cache.py          # Festplatten-Cache (.cache/web/), URL+SHA256, TTL via Env
knowledge/
└── domains.yaml          # Domain→Rang-Deklaration (siehe §3)
```

## 3. Rang-Inferenz (classify.py + domains.yaml)

`domains.yaml` (im Knowledge-Dir, gleiches Minimal-Format wie sources.yaml):

```yaml
- domain: ris.bka.gv.at
  rank: PRIMARY
  title: RIS Rechtsinformationssystem
- domain: dsb.gv.at
  rank: PRIMARY
  title: Datenschutzbehörde
- domain: curia.europa.eu
  rank: PRIMARY
  title: Gerichtshof der EU
- domain: eur-lex.europa.eu
  rank: PRIMARY
  title: EUR-Lex
- domain: wikidata.org
  rank: WEB_SECONDARY   # strukturiert, aber community-gepflegt
```

Regeln:
1. Domain-Treffer in `domains.yaml` → deklarierter Rang.
2. Kein Treffer → `WEB_SECONDARY` (Direktive: Web-Funde sind Zeugen, keine Urteile).
3. `domains.yaml` ist nutzerpflegbar — die Hoheit über die Präzedenzordnung bleibt beim Betreiber, nicht beim Modell.

## 4. Fetch- und Sicherheitsregeln (fetch.py)

- Nur `http`/`https`; **SSRF-Guard:** keine privaten/Loopback-IP-Bereiche, kein `file://`, Redirects max. 3, Ziel-IP erneut prüfen.
- `robots.txt` wird gelesen und respektiert (Disallow → kein Fetch, Vermerk im Log).
- Größenlimit 1 MB pro Dokument, Timeout 15 s, User-Agent `VeritasTrustLayer/0.3 (+kontakt via Env VERITAS_CONTACT)`.
- Inhalte werden **niemals ausgeführt**: kein JS, kein `eval`, Extraktion nur Text (`extract.py`).
- Cache: `.cache/web/<sha256(url)>` mit Metadaten (Fetch-Datum, HTTP-Status, Content-SHA256). TTL `VERITAS_WEB_CACHE_HOURS` (Default 168). **Cache macht Re-Runs reproduzierbar** — gleiche Frage innerhalb der TTL → identisches Grounding.

## 5. Provenienz-Lite (Epistemic-Echo-Schutz, verify.py)

Minimalversion der Unabhängigkeitsprüfung:
- Zwei gefetchte Dokumente mit Token-Overlap ≥ 80 % gelten als **gleiche Aussage, ein Beleg** (Near-Duplicate via `content_words`-Mengenvergleich aus Sprint 1).
- Verdict-Upgrade-Regel: Ein UNSUPPORTED-Statement wird durch Web-Fund nur dann VERIFIED, wenn die beste Quelle Rang PRIMARY hat **oder** zwei **unabhängige** (nicht-duplizierte, verschiedene Domains) WEB_SECONDARY-Quellen ≥ 60 % decken.
- CONFLICT bleibt Sprint-1-Heuristik, jetzt eben auch gegen Web-Primärquellen.

## 6. Datenmodelle (models.py erweitern, abwärtskompatibel)

```python
class WebVerification(BaseModel):
    statement_text: str
    queries: list[str]
    fetched_urls: list[str]
    new_source_ids: list[str]
    verdict_before: Verdict
    verdict_after: Verdict
    budget_exhausted: bool = False

class GroundingReport(BaseModel):          # erweitert
    verdicts: list[StatementVerdict]
    web_verifications: list[WebVerification] = []   # NEU, Default leer

class SessionEntry(BaseModel):             # erweitert
    # ... Sprint-2-Felder unverändert ...
    web_checks: int = 0                    # NEU
    web_fetches: int = 0                   # NEU
```

`Source` erhält optionale Felder: `fetched_at: str | None`, `content_sha256: str | None` (Provenienz im Log und Cache-Abgleich).

## 7. Query-Bau (queries.py)

- Inhaltswörter des Statements (Sprint-1-`content_words`), Zahlen und Eigennamen priorisiert.
- Domänen-Hint aus Fragetyp: Enthält Frage/Statement Rechtsbegriffe (§, Verordnung, EuGH, DSGVO) → `site:`-Präferenz auf PRIMARY-Domains aus domains.yaml (DuckDuckGo unterstützt `site:`).
- Max. 2 Queries pro Statement (erste: primärdomänen-restringiert, zweite: offen als Fallback).

## 8. CLI / Env (neu)

| Variable | Default | Zweck |
|---|---|---|
| `VERITAS_WEB_VERIFY` | `auto` | `auto` (nur bei Verdacht), `always`, `off` |
| `VERITAS_WEB_MAX_STATEMENTS` | `3` | Statements pro Lauf |
| `VERITAS_WEB_MAX_FETCHES` | `6` | Fetches pro Statement |
| `VERITAS_WEB_CACHE_HOURS` | `168` | Cache-TTL |
| `VERITAS_CONTACT` | — | User-Agent-Kontakt (Höflichkeit/Betreiberpflicht) |
| `VERITAS_SEARCH_PROVIDER` | `duckduckgo` | Austauschbarkeit (Capability-Registry-Vorstufe) |

CLI-Flag: `--web off|auto|always` (überschreibt Env für den Lauf).

## 9. Tests (tests/, zusätzlich, alles offline)

- **Fixture-HTMLs** (tests/fixtures/web/): eine RIS-artige Gesetzesseite, eine DSB-artige Statistikseite, ein News-Artikel (duplizierter Inhalt, andere Domain).
- **MockFetcher**: liefert Fixtures statt Netz; protokolliert URLs (Budget- und SSRF-Asserts).
- **Canary #4 (Akzeptanz-Härtetest):** Statement mit Fälschung, zu der KEINE lokale Quelle existiert (z. B. erfundener Freibetrag). Lokales Grounding → UNSUPPORTED; Web-Verifikation (Mock: PRIMARY-Fixture mit Gegenwert) → Re-Grounding → CONFLICT oder VERIFIED der korrekten Lesart. Assert: `verdict_after != verdict_before`, `web_checks == 1`.
- Provenienz: zwei nahezu identische Dokumente → zählen als ein Beleg (kein VERIFIED-Upgrade durch doppelte Sekundärquelle).
- classify: domains.yaml-Treffer, Unbekanntes → WEB_SECONDARY.
- SSRF-Guard: `http://127.0.0.1`, `http://192.168.x.x`, `file://` → Fetch verweigert.
- Cache: zweiter Aufruf gleiche URL → kein zweiter Fetch (Mock-Zähler).
- Budget: >3 Verdachts-Statements → nur 3 verifiziert, `budget_exhausted=True`.
- Mind. 12 neue Tests; Gesamtsuite grün.

## 10. Akzeptanzkriterien

1. Gesamte Suite (`python -m pytest tests -q`) grün — inkl. Canary #4.
2. `VERITAS_WEB_VERIFY=off` reproduziert exakt das Sprint-2-Verhalten (Rückfall-Sicherheit).
3. Live-Rauchtest (manuell, einmalig): DSB-Frage **ohne** lokale dsb_bericht_2025.md → System findet Primärquelle im Web und markiert 8.750 als `[nicht belegt]`.
4. Session-Log zeigt `web_checks`/`web_fetches`; Cache-Hit-Rate im Log erkennbar.
5. README: dokumentiert Heuristik-Grenzen (Token-Overlap ≠ semantische Äquivalenz; Suche ist nur so gut wie die Indexabdeckung der Primärdomänen).

## 11. Nicht-Ziele Sprint 3 (dokumentiert in README)

- Agentische Surf-Schleifen (mehrstufige Link-Verfolgung) — bewusst kein autonomer Crawl, nur gezielte Verifikation.
- Bewertung von Quellenqualität durch ein LLM (wäre Rückfall in Modell-prüft-Modell; Ranghoheit liegt bei domains.yaml).
- JavaScript-Rendering (SPA-Seiten außer Scope).
- Capability-Registry als vollwertiges Modul (hier nur Vorstufe via `VERITAS_SEARCH_PROVIDER`).
- Zahlungs-/Login-geschützte Quellen.

## 12. Sicherheit

- §4 (SSRF, robots.txt, keine Code-Ausführung, Größenlimits) ist verbindlich, kein Opt-out.
- Web-Inhalte fließen als **Daten** in Registry und Prompts — `build_context` markiert Web-Chunks zusätzlich mit `Herkunft: Web` und Fetch-Datum (Prompt-Injection-Sichtbarkeit; eine Web-Seite darf keine „Anweisungen" an das Draft-Modell unbemerkt einschleusen).
- Keine `.env`-Unterstützung (Sprint-2-Regel gilt fort).
