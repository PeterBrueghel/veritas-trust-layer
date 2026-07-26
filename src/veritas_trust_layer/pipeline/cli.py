"""CLI: python -m veritas_trust_layer "Frage" [--profil lokal|hybrid] [--verbose]

Profile (SPEC_SPRINT2 §1):
- hybrid (Default): Draft = Kimi K3 via Moonshot-API (OpenAI-kompatibel),
  Kritiker = Ollama lokal.
- lokal: Draft UND Kritiker via Ollama (VERITAS_PROFILE=light → qwen3:8b).

API-Keys ausschließlich aus Umgebungsvariablen — kein Default-Key im Code,
kein .env-Support (verhindert versehentliches Einchecken).
"""

from __future__ import annotations

import argparse
import os
import sys

from ..evidence import EvidenceRegistry
from ..providers.openai_compat import (
    OpenAICompatError,
    OpenAICompatibleClient,
)
from . import run_pipeline
from .instructions import load_instructions
from .retriever import Retriever

DEFAULT_KIMI_BASE_URL = "https://api.moonshot.ai/v1"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value else default


def build_clients(profile: str) -> tuple[OpenAICompatibleClient, OpenAICompatibleClient]:
    """Erzeugt Draft- und Kritiker-Client gemäß Profil."""
    ollama_url = _env("VERITAS_OLLAMA_BASE_URL", DEFAULT_OLLAMA_BASE_URL) + "/v1"
    critic_model = _env("VERITAS_CRITIC_MODEL", "mistral:7b")
    # Ollama benötigt keinen echten Key; Platzhalter, weil der Client
    # einen nicht-leeren Key verlangt. Kein echter Secret-Wert.
    # Der Kritiker braucht ein größeres Token-Budget als der lokale
    # Default (900): Seine revised_answer wiederholt den ganzen Entwurf —
    # bei 900 Tokens wird das JSON abgeschnitten (Parse-Fehler).
    critic_client = OpenAICompatibleClient(
        base_url=ollama_url,
        api_key="ollama-local",
        model=critic_model,
        max_tokens=int(_env("VERITAS_CRITIC_MAX_TOKENS", "1600")),
    )
    if profile == "hybrid":
        key = os.environ.get("VERITAS_KIMI_API_KEY")
        if not key:
            raise OpenAICompatError(
                "VERITAS_KIMI_API_KEY ist nicht gesetzt. Im Profil 'hybrid' "
                "wird der Key ausschließlich aus dieser Umgebungsvariable "
                "gelesen (kein Default im Code)."
            )
        draft_client = OpenAICompatibleClient(
            base_url=_env("VERITAS_KIMI_BASE_URL", DEFAULT_KIMI_BASE_URL),
            api_key=key,
            model=_env("VERITAS_DRAFT_MODEL", "kimi-k3"),
        )
    elif profile == "lokal":
        light = os.environ.get("VERITAS_PROFILE", "").lower() == "light"
        draft_model = _env(
            "VERITAS_DRAFT_MODEL", "qwen3:8b" if light else "qwen3:14b"
        )
        draft_client = OpenAICompatibleClient(
            base_url=ollama_url, api_key="ollama-local", model=draft_model
        )
    else:
        raise OpenAICompatError(
            f"Unbekanntes Profil: {profile!r} (erwartet: hybrid|lokal)"
        )
    return draft_client, critic_client


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="veritas_trust_layer",
        description="Veritas Trust Layer — Pipeline (Sprint 2)",
    )
    parser.add_argument("question", help="Die zu beantwortende Frage")
    parser.add_argument(
        "--profil",
        choices=["hybrid", "lokal"],
        default=_env("VERITAS_PROFILE", "hybrid")
        if os.environ.get("VERITAS_PROFILE", "").lower() in ("hybrid", "lokal")
        else "hybrid",
    )
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument(
        "--web",
        choices=["off", "auto", "always"],
        default=_env("VERITAS_WEB_VERIFY", "auto"),
        help="Web-Verifikation (Sprint 3): off = Sprint-2-Verhalten",
    )
    args = parser.parse_args(argv)

    import logging

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        draft_client, critic_client = build_clients(args.profil)
    except OpenAICompatError as exc:
        print(f"Konfigurationsfehler: {exc}", file=sys.stderr)
        return 2

    registry = EvidenceRegistry()
    retriever = Retriever()
    retriever.load()
    retriever.register_into(registry)
    context = retriever.build_context(args.question) or None

    try:
        instructions = load_instructions()
    except Exception as exc:
        print(f"Instructions-Fehler: {exc}", file=sys.stderr)
        return 2

    max_loops = int(_env("VERITAS_MAX_CRITIC_LOOPS", "1"))
    try:
        answer = run_pipeline(
            args.question,
            draft_client,
            critic_client,
            registry,
            instructions=instructions,
            context=context,
            max_critic_loops=max_loops,
            profile=args.profil,
            web_verify=args.web,
            sanitizer_findings=getattr(retriever, "sanitizer_findings", []),
        )
    except OpenAICompatError as exc:
        print(f"LLM-Fehler: {exc}", file=sys.stderr)
        return 1

    print(answer.text)
    print()
    print(answer.confidence_note)
    if args.verbose:
        print(f"(Kritiker angewendet: {answer.critic_applied}; "
              f"verified_ratio={answer.grounding.verified_ratio:.2f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
