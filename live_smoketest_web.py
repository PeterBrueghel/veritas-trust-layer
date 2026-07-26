"""Live-Rauchtest SPEC_SPRINT3 §10.3: Web-Verifikation ohne lokale Quelle.

Prüft Stufe 3b real (echte Suche + echte Fetches), ohne vom Draft-Modell
abhängig zu sein: ein Verdachts-Statement wird direkt in die Pipeline
gegeben.
"""
import logging
import sys

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

from veritas_trust_layer import EvidenceRegistry, MarkerKind, Statement, StatementVerdict, Verdict, verify_answer
from veritas_trust_layer.pipeline.retriever import Retriever
from veritas_trust_layer.pipeline.web.verify import WebVerifier

QUESTION = "Wie viele Beschwerden hatte die oesterreichische DSB 2025?"
CLAIM = "Die oesterreichische Datenschutzbehoerde verzeichnete im Jahr 2025 insgesamt 9.100 Beschwerden."

retriever = Retriever("knowledge")
registry = EvidenceRegistry()
retriever.register_into(registry)
print(f"\n=== Registry: {len(registry.all())} lokale Quellen-Chunks (dsb_bericht + faktenpapier geparkt) ===")

stmt = Statement(text=CLAIM, marker=MarkerKind.BELEGT)
report = verify_answer([stmt], registry)
before = report.verdicts[0]
print(f"\n=== Lokales Grounding ===\nVerdict: {before.verdict.value}\nDetail: {before.detail}")

if before.verdict not in (Verdict.UNSUPPORTED, Verdict.CONFLICT):
    print("\nABBRUCH: Statement ist lokal belegt — Testvorraussetzung verletzt.")
    sys.exit(1)

print("\n=== Stufe 3b: Web-Verifikation (LIVE) ===")
verifier = WebVerifier()  # echter Fetcher, echter Provider, domains.yaml aus ./knowledge
new_verdicts, verifications = verifier.verify_suspects([before], registry, QUESTION)
for v in verifications:
    print(f"Queries:       {v.queries}")
    print(f"Gefetcht:      {v.fetched_urls}")
    print(f"Neue Quellen:  {v.new_source_ids}")
    print(f"Verdict:       {v.verdict_before.value} -> {v.verdict_after.value}")
print(f"\nFinal: {new_verdicts[0].verdict.value}\nDetail: {new_verdicts[0].detail}")
