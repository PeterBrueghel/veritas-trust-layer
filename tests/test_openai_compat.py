"""Tests für den OpenAI-kompatiblen Client (kein Netzwerk: urlopen gemockt)."""

from __future__ import annotations

import io
import json
import urllib.error

import pytest

from veritas_trust_layer.providers.openai_compat import (
    OpenAICompatError,
    OpenAICompatibleClient,
)


class _FakeResponse:
    def __init__(self, payload: dict):
        self._body = json.dumps(payload).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _ok_payload(text: str) -> dict:
    return {"choices": [{"message": {"content": text}}]}


def test_complete_success(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode())
        captured["auth"] = request.headers["Authorization"]
        captured["timeout"] = timeout
        return _FakeResponse(_ok_payload("Antwort. [belegt]"))

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(
        base_url="https://api.moonshot.ai/v1", api_key="test-key", model="kimi-k3"
    )
    result = client.complete(system="sys", prompt="frage")
    assert result == "Antwort. [belegt]"
    assert captured["url"] == "https://api.moonshot.ai/v1/chat/completions"
    assert captured["body"]["model"] == "kimi-k3"
    assert captured["body"]["messages"][0] == {"role": "system", "content": "sys"}
    assert captured["auth"] == "Bearer test-key"
    assert captured["timeout"] == 600  # Default, via VERITAS_LLM_TIMEOUT änderbar


def test_complete_ollama_base_url(monkeypatch):
    captured = {}

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["body"] = json.loads(request.data.decode())
        # Native Ollama-Schema (/api/chat)
        return _FakeResponse({"message": {"role": "assistant", "content": "lokal"}})

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient(
        base_url="http://localhost:11434/v1",
        api_key="ollama-local",
        model="mistral:7b",
    )
    assert client.complete(system="s", prompt="p") == "lokal"
    assert captured["url"] == "http://localhost:11434/api/chat"
    assert captured["body"]["think"] is False  # Thinking auf CPU aus


def test_http_error_is_readable(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.HTTPError(
            request.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":"bad key"}')
        )

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient("http://x/v1", "k", "m")
    with pytest.raises(OpenAICompatError, match="HTTP 401"):
        client.complete(system="s", prompt="p")


def test_url_error_is_readable(monkeypatch):
    def fake_urlopen(request, timeout):
        raise urllib.error.URLError("Connection refused")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    client = OpenAICompatibleClient("http://x/v1", "k", "m")
    with pytest.raises(OpenAICompatError, match="nicht erreichbar"):
        client.complete(system="s", prompt="p")


def test_no_default_key_in_code():
    with pytest.raises(OpenAICompatError, match="Kein API-Key"):
        OpenAICompatibleClient("http://x/v1", "", "m")
