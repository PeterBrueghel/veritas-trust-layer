"""OpenAI-kompatibler Chat-Client (Sprint 2).

Reine stdlib-Implementierung (urllib), KEINE openai-Dependency.
Deckt Moonshot/Kimi (https://api.moonshot.ai/v1) UND lokale
Ollama-Endpunkte (http://localhost:11434/v1) ab.

API-Keys werden ausschließlich per Umgebungsvariable übergeben —
es gibt keinen Default-Key im Code.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

TIMEOUT_SECONDS = int(os.environ.get("VERITAS_LLM_TIMEOUT", "600"))


class OpenAICompatError(RuntimeError):
    """Verständlicher Fehler des OpenAI-kompatiblen Endpunkts."""


class OpenAICompatibleClient:
    """Client für POST {base_url}/chat/completions (OpenAI-Schema).

    Erfüllt das ``LLMClient``-Protokoll aus Sprint 1
    (``complete(system, prompt) -> str``).
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        max_tokens: int | None = None,
    ) -> None:
        if not api_key:
            raise OpenAICompatError(
                "Kein API-Key übergeben. Keys ausschließlich via "
                "Umgebungsvariable setzen (z. B. VERITAS_KIMI_API_KEY); "
                "ein Default-Key existiert bewusst nicht."
            )
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.max_tokens = max_tokens
        self.calls: list[tuple[str, str]] = []

    def complete(self, system: str, prompt: str) -> str:
        self.calls.append((system, prompt))
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        # Antwortlänge deckeln: Auf CPU kostet jedes Token ~0,2 s; ohne
        # Deckel geraten lokale Modelle in Endlos-Deliberation (Timeout).
        # Cloud-Modelle (kimi-k3) brauchen dagegen großzügigen Deckel,
        # weil Reasoning-Tokens mitzählen — sonst bleibt content leer.
        ollama = "11434" in self.base_url
        default_max = "900" if ollama else "6000"
        max_tokens = self.max_tokens or int(
            os.environ.get("VERITAS_MAX_TOKENS", default_max)
        )
        # Manche Modelle (z. B. kimi-k3) erlauben nur temperature=1.
        if "VERITAS_TEMPERATURE" in os.environ:
            temperature = float(os.environ["VERITAS_TEMPERATURE"])
        else:
            temperature = 1.0 if "kimi-k3" in self.model else 0.2
        ollama = "11434" in self.base_url
        if ollama:
            # Native Ollama-API: Der OpenAI-kompatible Endpunkt ignoriert
            # „think": false (Reasoning-Tokens fressen dann das Budget,
            # die Antwort bleibt leer). /api/chat honoriert es.
            url = f"{self.base_url.removesuffix('/v1')}/api/chat"
            payload: dict = {
                "model": self.model,
                "messages": messages,
                "stream": False,
                "options": {"temperature": temperature, "num_predict": max_tokens},
            }
            # Thinking-Modus (z. B. qwen3) frisst auf CPU massiv
            # Generierungszeit. Via VERITAS_THINK=1 wieder aktivierbar.
            if os.environ.get("VERITAS_THINK") != "1":
                payload["think"] = False
        else:
            url = f"{self.base_url}/chat/completions"
            payload = {
                "model": self.model,
                "messages": messages,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=TIMEOUT_SECONDS
            ) as response:
                body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", errors="replace")[:500]
            except Exception:
                detail = ""
            raise OpenAICompatError(
                f"LLM-Endpunkt {self.base_url} antwortete mit HTTP "
                f"{exc.code}: {detail or exc.reason}"
            ) from exc
        except urllib.error.URLError as exc:
            raise OpenAICompatError(
                f"LLM-Endpunkt {self.base_url} nicht erreichbar "
                f"(Timeout {TIMEOUT_SECONDS}s oder Verbindungsfehler): "
                f"{exc.reason}"
            ) from exc
        except TimeoutError as exc:
            raise OpenAICompatError(
                f"LLM-Endpunkt {self.base_url}: Zeitüberschreitung nach "
                f"{TIMEOUT_SECONDS}s."
            ) from exc

        try:
            data = json.loads(body)
            if ollama:
                return data["message"]["content"]
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise OpenAICompatError(
                f"Antwort von {self.base_url} entspricht nicht dem "
                f"erwarteten Chat-Schema: {body[:300]}"
            ) from exc
