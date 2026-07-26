"""Lädt die Veritas-v2.1-Instructions aus der Direktiven-Datei.

Pfad via Env ``VERITAS_INSTRUCTIONS``; Default:
``../Veritas_Direktive_v2/VERITAS_DIREKTIVE_V2_1_PHRONESIS.md``
(relativ zum Projektroot, mit Fallback relativ zum Package).
Extrahiert nur den Abschnitt zwischen den beiden ``---``-Trennlinien.
"""

from __future__ import annotations

import os
from pathlib import Path

_DEFAULT_RELATIVE = (
    "../Veritas_Direktive_v2/VERITAS_DIREKTIVE_V2_1_PHRONESIS.md"
)


class InstructionsError(RuntimeError):
    pass


def default_instructions_path() -> Path:
    """Default-Pfad: relativ zum CWD, Fallback relativ zum Package."""
    candidate = Path(_DEFAULT_RELATIVE)
    if candidate.exists():
        return candidate
    # Fallback: <repo>/project/src/veritas_trust_layer → repo root
    package_root = Path(__file__).resolve().parents[4]
    return package_root / _DEFAULT_RELATIVE


def instructions_path() -> Path:
    env = os.environ.get("VERITAS_INSTRUCTIONS")
    if env:
        return Path(env)
    return default_instructions_path()


def extract_instruction_section(text: str) -> str:
    """Nur der Abschnitt zwischen der ersten und der letzten ``---``-Zeile."""
    markers = [
        i
        for i, line in enumerate(text.splitlines())
        if line.strip() == "---"
    ]
    if len(markers) < 2:
        raise InstructionsError(
            "Direktiven-Datei enthält weniger als zwei '---'-Trennlinien; "
            "Instruction-Abschnitt nicht eindeutig."
        )
    lines = text.splitlines()[markers[0] + 1 : markers[-1]]
    # Doppel-Trennlinien (--- direkt gefolgt von ---) am Rand entfernen
    while lines and lines[0].strip() in ("", "---"):
        lines.pop(0)
    while lines and lines[-1].strip() in ("", "---"):
        lines.pop()
    section = "\n".join(lines).strip()
    if not section:
        raise InstructionsError(
            "Instruction-Abschnitt zwischen den '---'-Trennlinien ist leer."
        )
    return section


def load_instructions(path: str | Path | None = None) -> str:
    """Lädt die Instructions (nur Abschnitt zwischen den Trennlinien)."""
    p = Path(path) if path is not None else instructions_path()
    if not p.exists():
        raise InstructionsError(
            f"Instructions-Datei nicht gefunden: {p}. "
            "Pfad ggf. via VERITAS_INSTRUCTIONS setzen."
        )
    return extract_instruction_section(p.read_text(encoding="utf-8"))
