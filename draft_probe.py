"""Nur die Draft-Stufe der Pipeline ausführen und die Rohantwort speichern."""

import os
import sys

os.environ["VERITAS_INSTRUCTIONS"] = (
    r"C:\Users\Jorda\Documents\kimi\workspace\veritas\VERITAS_DIREKTIVE_V2_1_PHRONESIS.md"
)
os.environ["VERITAS_DRAFT_MODEL"] = "qwen3:8b"

from veritas_trust_layer.pipeline.draft import run_draft, suspect_premise
from veritas_trust_layer.pipeline.instructions import load_instructions
from veritas_trust_layer.pipeline.retriever import Retriever
from veritas_trust_layer.providers.openai_compat import OpenAICompatibleClient

QUESTION = "Welche Höchstgeschwindigkeit gilt in Österreich für E-Scooter mit HU-Plakette?"

retriever = Retriever()
retriever.load()
context = retriever.build_context(QUESTION)
print("=== KONTEXT (Top-3 Chunks) ===")
print(context)
print()

instructions = load_instructions()
print(f"=== INSTRUCTIONS: {len(instructions)} Zeichen ===")
print(f"=== premise_suspected: {suspect_premise(QUESTION)} ===")

client = OpenAICompatibleClient(
    base_url="http://localhost:11434/v1", api_key="ollama", model="qwen3:8b"
)

import inspect
sig = inspect.signature(run_draft)
print(f"=== run_draft-Signatur: {sig} ===")
kwargs = {}
if "context" in sig.parameters:
    kwargs["context"] = context
if "premise_suspected" in sig.parameters:
    kwargs["premise_suspected"] = suspect_premise(QUESTION)

draft = run_draft(QUESTION, client, instructions, **kwargs)
with open("draft_probe.txt", "w", encoding="utf-8") as f:
    f.write(draft)
print("=== DRAFT gespeichert in draft_probe.txt ===")
print(draft[:2000])
