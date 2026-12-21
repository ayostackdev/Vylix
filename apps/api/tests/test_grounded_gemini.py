from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.services import gemini, usage_log


class _FakeResponse:
    def __init__(self, value: dict) -> None:
        self._value = value

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return self._value


class _FakeClient:
    def __init__(self, value: dict) -> None:
        self._value = value
        self.request_bodies: list[dict] = []

    async def post(self, url: str, json: dict | None = None) -> _FakeResponse:
        if json is not None:
            self.request_bodies.append(json)
        return _FakeResponse(self._value)

    async def aclose(self) -> None:
        return None


@pytest.mark.asyncio
async def test_grounded_chat_requests_json_schema_and_validates_line_citations(monkeypatch):
    generated = {
        "status": "answered",
        "answer": "The notes define force as a push or pull [L1].",
        "cited_lines": ["L1"],
        "missing_info": None,
    }
    client = _FakeClient(
        {
            "candidates": [
                {"content": {"parts": [{"text": json.dumps(generated)}]}}
            ],
            "usageMetadata": {},
        }
    )

    monkeypatch.setattr(gemini, "get_settings", lambda: SimpleNamespace(gemini_api_key="key"))
    monkeypatch.setattr(gemini, "_get_client", lambda: client)
    monkeypatch.setattr(usage_log, "record_ai_usage", lambda **_kwargs: None)

    result = await gemini.grounded_chat(
        "What is force?",
        '<document><section path="1 Mechanics">[L1] Force is a push or pull.</section></document>',
        {"L1"},
    )

    assert client.request_bodies[0]["generationConfig"]["responseMimeType"] == "application/json"
    assert client.request_bodies[0]["generationConfig"]["responseSchema"]["required"] == [
        "status",
        "answer",
        "cited_lines",
        "missing_info",
    ]
    assert "strictly and exclusively" in client.request_bodies[0]["systemInstruction"]["parts"][0]["text"]
    assert result.status == "answered"
    assert result.cited_lines == ["L1"]


@pytest.mark.asyncio
async def test_grounded_chat_abstains_when_model_cites_unknown_lines(monkeypatch):
    generated = {
        "status": "answered",
        "answer": "The answer is 42 [L9].",
        "cited_lines": ["L9"],
        "missing_info": None,
    }

    async def fake_call(*_args, **_kwargs):
        return json.dumps(generated)

    monkeypatch.setattr(gemini, "_call", fake_call)

    result = await gemini.grounded_chat("Question?", "[L1] Evidence.", {"L1"})

    assert result.status == "insufficient_evidence"
    assert result.cited_lines == []
    assert result.missing_info


@pytest.mark.asyncio
async def test_grounded_chat_requires_missing_info_for_abstention(monkeypatch):
    generated = {
        "status": "insufficient_evidence",
        "answer": "The document does not say.",
        "cited_lines": [],
        "missing_info": None,
    }

    async def fake_call(*_args, **_kwargs):
        return json.dumps(generated)

    monkeypatch.setattr(gemini, "_call", fake_call)

    result = await gemini.grounded_chat("Question?", "[L1] Evidence.", {"L1"})

    assert result.status == "insufficient_evidence"
    assert "invalid source citations" in result.missing_info
