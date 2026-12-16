"""Thin client for an OpenAI-compatible chat endpoint (vLLM / SGLang serving Qwen).

All calls request structured JSON output against a JSON schema, at temperature 0,
so every downstream step works on validated fields instead of free text.
"""
from __future__ import annotations

import json
from typing import Any, Protocol

import httpx

from .config import settings


class LLMClient(Protocol):
    def json_call(
        self,
        system: str,
        user_text: str,
        schema: dict,
        schema_name: str,
        images: list[str] | None = None,
        extra_body: dict | None = None,
    ) -> dict: ...


class OpenAICompatClient:
    def __init__(self, base_url: str | None = None, api_key: str | None = None,
                 model: str | None = None, timeout_s: float | None = None):
        self.base_url = (base_url or settings.llm_base_url).rstrip("/")
        self.api_key = api_key or settings.llm_api_key
        self.model = model or settings.llm_model
        self.timeout_s = timeout_s or settings.llm_timeout_s

    def json_call(self, system, user_text, schema, schema_name, images=None, extra_body=None):
        content: list[dict[str, Any]] = [{"type": "text", "text": user_text}]
        for data_uri in (images or [])[: settings.max_images_per_call]:
            content.append({"type": "image_url", "image_url": {"url": data_uri}})

        body: dict[str, Any] = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
        }
        body.update(settings.llm_extra_body)
        if extra_body:
            body.update(extra_body)

        resp = httpx.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json=body,
            timeout=self.timeout_s,
        )
        resp.raise_for_status()
        text = resp.json()["choices"][0]["message"]["content"]
        return json.loads(text)


_client: LLMClient | None = None


def get_llm() -> LLMClient:
    global _client
    if _client is None:
        _client = OpenAICompatClient()
    return _client


def set_llm(client: LLMClient) -> None:
    """Used by tests to inject a fake model."""
    global _client
    _client = client
