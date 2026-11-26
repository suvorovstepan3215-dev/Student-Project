"""Small OpenAI-compatible LLM client for RAG assistant.

Keys are read from environment variables or passed as session-only in-memory
config. Keys must never be written to config.yaml, logs, or git.
"""

from __future__ import annotations

import os
from typing import Any

import requests

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"


class LLMNotConfigured(RuntimeError):
    pass


def resolve_llm_config(session_config: dict[str, Any] | None = None) -> dict[str, str]:
    session_config = session_config or {}
    api_key = str(session_config.get("api_key") or os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "").strip()
    base_url = str(session_config.get("base_url") or os.getenv("LLM_BASE_URL") or DEFAULT_BASE_URL).strip().rstrip("/")
    model = str(session_config.get("model") or os.getenv("LLM_MODEL") or DEFAULT_MODEL).strip()
    if not api_key:
        raise LLMNotConfigured(
            "LLM API key не настроен. Задайте OPENAI_API_KEY / LLM_API_KEY в окружении "
            "или введите ключ в сессии (только в памяти, не сохраняется)."
        )
    if not base_url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        raise ValueError("LLM_BASE_URL должен начинаться с https:// или локального http://localhost.")
    return {"api_key": api_key, "base_url": base_url, "model": model}


def chat_completion(
    messages: list[dict[str, str]],
    *,
    session_config: dict[str, Any] | None = None,
    temperature: float = 0.2,
    max_tokens: int = 900,
    timeout: int = 60,
) -> dict[str, Any]:
    cfg = resolve_llm_config(session_config)
    response = requests.post(
        cfg["base_url"] + "/chat/completions",
        headers={
            "Authorization": f"Bearer {cfg['api_key']}",
            "Content-Type": "application/json",
        },
        json={
            "model": cfg["model"],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": messages,
        },
        timeout=timeout,
    )
    response.raise_for_status()
    data = response.json()
    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str):
        content = str(content)
    return {
        "text": content.strip(),
        "model": data.get("model") or cfg["model"],
        "usage": data.get("usage") or {},
    }
