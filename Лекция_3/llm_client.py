"""OpenAI-compatible LLM client with a local-first policy.

Why local-first: course requirement (152-FZ) and our own threat model say that
untrusted/marked-up medical text must not silently leave the perimeter. The
default endpoint is a local OpenAI-compatible server (Ollama / vLLM / llama.cpp).
A remote endpoint is allowed only when explicitly enabled, and the key is never
written to disk, config.yaml, logs or git.

Resolution order for every setting:
    explicit session value  ->  environment variable  ->  local default
"""

from __future__ import annotations

import ipaddress
import os
import re
from typing import Any
from urllib.parse import urlparse

import requests

LOCAL_BASE_URL = "http://localhost:11434/v1"
LOCAL_MODEL = "qwen2.5:7b"
REMOTE_DEFAULT_BASE_URL = "https://api.openai.com/v1"
REMOTE_DEFAULT_MODEL = "gpt-4o-mini"

# Локальные серверы, которые говорят на OpenAI-совместимом протоколе.
# Нужны только для подсказки в интерфейсе: адрес всё равно проверяется политикой.
LOCAL_PRESETS = {
    "atomic": {"label": "Atomic Chat (:1337)", "base_url": "http://localhost:1337/v1", "model": ""},
    "ollama": {"label": "Ollama (:11434)", "base_url": "http://localhost:11434/v1", "model": "qwen2.5:7b"},
    "vllm": {"label": "vLLM (:8000)", "base_url": "http://localhost:8000/v1", "model": ""},
    "llamacpp": {"label": "llama.cpp server (:8080)", "base_url": "http://localhost:8080/v1", "model": ""},
}

# Схема авторизации по умолчанию. Яндекс GPT ждёт "Api-Key <ключ>", а не "Bearer".
AUTH_SCHEMES = {"bearer": "Bearer", "api_key": "Api-Key"}
YANDEX_BASE_URL = "https://llm.api.cloud.yandex.net/v1"

ALLOWED_REMOTE_SCHEMES = ("https",)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

_SECRET_PATTERN = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+\S+)", re.IGNORECASE)


class LLMNotConfigured(RuntimeError):
    """No usable credentials/endpoint for the requested provider."""


class LLMPolicyError(ValueError):
    """The requested endpoint violates the local-first policy."""


def _flag(value: Any, default: bool = False) -> bool:
    text = str(value or "").strip().casefold()
    if not text:
        return default
    return text in {"1", "true", "yes", "on", "да"}


# Cloud metadata endpoints answer on link-local and must never be a model target.
METADATA_HOSTS = {"169.254.169.254", "metadata.google.internal", "metadata.goog", "fd00:ec2::254"}


def is_local_url(base_url: str) -> bool:
    """True only for a loopback or RFC1918 endpoint without credentials in the URL.

    Deliberately NOT "any private address": link-local 169.254.0.0/16 is where cloud
    metadata services live, so treating it as a trusted local model would turn a
    policy bypass into an SSRF. Link-local is rejected here.
    """
    try:
        parsed = urlparse(str(base_url or "").strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().casefold()
    if not host:
        return False
    if host in METADATA_HOSTS:
        return False
    if host in LOCAL_HOSTS:
        return True
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    if address.is_loopback:
        return True
    if address.is_link_local or address.is_multicast or address.is_reserved or address.is_unspecified:
        return False
    return address.is_private


def _validate_base_url(base_url: str, *, allow_remote: bool) -> None:
    if not base_url:
        raise LLMPolicyError("Адрес LLM не задан.")
    parsed = urlparse(base_url)
    if parsed.username or parsed.password:
        raise LLMPolicyError("Нельзя передавать логин/пароль в адресе LLM.")
    if parsed.query or parsed.fragment:
        raise LLMPolicyError("Адрес LLM не должен содержать query или fragment.")
    if is_local_url(base_url):
        return
    if parsed.scheme not in ALLOWED_REMOTE_SCHEMES:
        raise LLMPolicyError("Удалённый LLM допускается только по https://.")
    if not allow_remote:
        raise LLMPolicyError(
            "Удалённая модель отключена по умолчанию: текст источников не должен покидать контур. "
            "Включите LLM_ALLOW_REMOTE=1 (или allow_remote в настройке провайдера), если это осознанное решение."
        )


def _auth_scheme(value: Any, *, base_url: str = "") -> str:
    """Which prefix goes before the key. Yandex rejects Bearer and wants Api-Key."""
    text = str(value or "").strip().casefold().replace("_", "-")
    if text in {"api-key", "apikey", "yandex"}:
        return "api_key"
    if text in {"bearer", "openai"}:
        return "bearer"
    return "api_key" if "yandex" in str(base_url).casefold() else "bearer"


def resolve_llm_config(session_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return a validated provider config. Never logs or returns secrets elsewhere."""
    session = session_config or {}
    provider = str(session.get("provider") or os.getenv("LLM_PROVIDER") or "").strip().casefold()
    if not provider:
        provider = "local" if not (os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")) else "remote"

    allow_remote = _flag(session.get("allow_remote"), _flag(os.getenv("LLM_ALLOW_REMOTE"), False))

    if provider in {"local", "ollama", "vllm", "llamacpp", "local_openai", "atomic", "atomic_chat"}:
        base_url = str(session.get("base_url") or os.getenv("LLM_BASE_URL") or LOCAL_BASE_URL).strip()
        model = str(session.get("model") or os.getenv("LLM_MODEL") or LOCAL_MODEL).strip()
        api_key = str(session.get("api_key") or os.getenv("LLM_API_KEY") or "").strip()
    elif provider in {"remote", "openai", "cloud", "openai_compatible", "yandex"}:
        base_url = str(
            session.get("base_url")
            or os.getenv("LLM_BASE_URL")
            or (YANDEX_BASE_URL if provider == "yandex" else REMOTE_DEFAULT_BASE_URL)
        ).strip()
        model = str(
            session.get("model") or os.getenv("LLM_MODEL") or ("" if provider == "yandex" else REMOTE_DEFAULT_MODEL)
        ).strip()
        api_key = str(
            session.get("api_key")
            or os.getenv("YANDEX_GPT_KEY" if provider == "yandex" else "LLM_API_KEY")
            or os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        if not api_key:
            raise LLMNotConfigured(
                "Для удалённой модели нужен ключ: задайте OPENAI_API_KEY / LLM_API_KEY "
                "(для Яндекса — YANDEX_GPT_KEY) в окружении или введите ключ только для текущей сессии."
            )
    else:
        raise LLMPolicyError(f"Неизвестный провайдер LLM: {provider}")

    base_url = base_url.rstrip("/")
    _validate_base_url(base_url, allow_remote=allow_remote or is_local_url(base_url))

    local = is_local_url(base_url)
    if not local and not allow_remote:
        raise LLMPolicyError("Удалённая модель не разрешена в этой конфигурации.")

    return {
        "provider": "local" if local else "remote",
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "auth_scheme": _auth_scheme(session.get("auth_scheme"), base_url=base_url),
        "allow_remote": allow_remote,
        "in_perimeter": local,
    }


def describe_config(session_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Safe, loggable description of the resolved provider (no key, no hostname secrets)."""
    try:
        cfg = resolve_llm_config(session_config)
    except (LLMNotConfigured, LLMPolicyError) as exc:
        return {"configured": False, "reason": str(exc)}
    return {
        "configured": True,
        "provider": cfg["provider"],
        "model": cfg["model"],
        "base_url": cfg["base_url"],
        "in_perimeter": cfg["in_perimeter"],
        "has_key": bool(cfg["api_key"]),
        "auth_scheme": cfg.get("auth_scheme", "bearer"),
        "allow_remote": cfg["allow_remote"],
    }


def redact(text: str) -> str:
    """Remove anything that looks like a bearer token before logging/returning."""
    return _SECRET_PATTERN.sub("[redacted]", str(text or ""))


def chat_completion(
    messages: list[dict[str, str]],
    *,
    session_config: dict[str, Any] | None = None,
    temperature: float = 0.1,
    max_tokens: int = 900,
    timeout: int = 60,
) -> dict[str, Any]:
    """One bounded chat completion. Errors are redacted before they propagate."""
    cfg = resolve_llm_config(session_config)
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        prefix = AUTH_SCHEMES.get(cfg.get("auth_scheme", "bearer"), "Bearer")
        headers["Authorization"] = f"{prefix} {cfg['api_key']}"
    try:
        response = requests.post(
            cfg["base_url"] + "/chat/completions",
            headers=headers,
            json={
                "model": cfg["model"],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "messages": messages,
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise ConnectionError(f"LLM недоступен: {type(exc).__name__}") from None

    if response.status_code >= 400:
        raise ConnectionError(f"LLM вернул HTTP {response.status_code}.")
    try:
        data = response.json()
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise ValueError("LLM вернул ответ не по схеме OpenAI chat/completions.") from None
    if not isinstance(content, str):
        content = str(content)
    return {
        "text": content.strip(),
        "model": data.get("model") or cfg["model"],
        "provider": cfg["provider"],
        "in_perimeter": cfg["in_perimeter"],
        "usage": data.get("usage") or {},
    }
