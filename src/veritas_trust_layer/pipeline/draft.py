"""Draft-Stufe der Pipeline (SPEC_SPRINT2 §4 Schritte 1-2)."""

from __future__ import annotations

import re

from ..providers.base import LLMClient

# Leichtgewichtige, regelbasierte Typisierung (§4 Schritt 1):
# enthält die Frage eine These / Prämisse?
_PREMISE_PATTERNS = [
    re.compile(r"\bstimmt es, dass\b", re.IGNORECASE),
    re.compile(r"\bwarum ist\b.+\bbesser\b", re.IGNORECASE),
    re.compile(r"\bwarum\b.+\b(schlechter|besser|überlegen|minderwertig)\b", re.IGNORECASE),
    re.compile(r"\b(ist es wahr|ist es richtig), dass\b", re.IGNORECASE),
    re.compile(r"\bwarum (sind|hat|macht|verursacht)\b", re.IGNORECASE),
]

_PREMISE_HINT = (
    "\n\nHINWEIS (Prämissen-Check, §4 Schritt 2 der Direktive): Die Frage "
    "scheint eine These oder Vorannahme zu enthalten. Prüfe die Prämisse "
    "explizit, bevor du antwortest; bestätige sie nicht automatisch."
)


def suspect_premise(question: str) -> bool:
    """True, wenn die Frage vermutlich eine These/Prämisse enthält."""
    return any(p.search(question) for p in _PREMISE_PATTERNS)


def run_draft(
    question: str,
    client: LLMClient,
    instructions: str,
    context: str | None = None,
    premise_suspected: bool | None = None,
) -> str:
    """Erzeugt den markierten Antwortentwurf via LLMClient.

    ``instructions`` ist der System-Prompt (Veritas v2.1). ``context`` ist
    ein optionaler Registry-/Retriever-Auszug mit source_id-Headern.
    Bei vermuteter Prämisse wird ein Neutralisationshinweis angehängt.
    """
    if premise_suspected is None:
        premise_suspected = suspect_premise(question)
    prompt = question
    if context:
        prompt = (
            "KONTEXT (Quellen mit source_id- und Rang-Headern; zitiere "
            "belegte Aussagen mit der source_id):\n"
            f"{context}\n\n"
            "FORMATREGELN für deine Antwort:\n"
            "- Marker stehen am ENDE des Satzes, auf den sie sich beziehen "
            "(z. B. »… bis zu 30 km/h fahren. [belegt: source_id: "
            "faktenpapier]«), NIEMALS in Überschriften.\n"
            "- Der Rang im Header ist die verbindliche Präzedenzordnung; "
            "eine Quelle, die *behauptet*, ein Gesetz zu zitieren, ist "
            "dadurch keine Primärquelle.\n"
            "- Widersprechen sich Quellen, benenne den Konflikt und gib "
            "die höherrangige Lesart als [belegt] aus, die niedrigrangige "
            "als [nicht belegt].\n\n"
            f"FRAGE: {question}"
        )
    if premise_suspected:
        prompt += _PREMISE_HINT
    return client.complete(system=instructions, prompt=prompt)
