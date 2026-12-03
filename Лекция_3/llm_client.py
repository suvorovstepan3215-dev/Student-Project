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
import platform
import re
import socket
import ssl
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

# GigaChat (AI Studio, Сбер). Ключ из кабинета вставляется напрямую в
# "Authorization: Bearer <ключ>" — обмен на 30-минутный OAuth-токен нужен только
# старому контуру developers.sber.ru, здесь он не требуется.
GIGACHAT_BASE_URL = "https://api.aistudio.giga.chat/v1"
# Каталог AI Studio на ноябрь 2026 (документация /docs/api/models). Семейства
# GigaChat-2 в каталоге больше нет: если подставить его, сервис ответит 404/403,
# поэтому в списке только то, что действительно отдаётся GET /v1/models.
GIGACHAT_DEFAULT_MODEL = "GigaChat-3-Pro"
GIGACHAT_MODELS = (
    "GigaChat-3-Pro",
    "GigaChat-3-Lightning",
    "GigaChat-3-Ultra",
    "GigaChat-3.5-432B-A28B",
    "GigaChat-3.5-Ultra-Reasoning",
    "GigaChat-3.5-Omni-435B-A28B",
    "GigaChat-4-37B-A4B",
    "GigaChat-4-708B-A41B",
)
# Документированные лимиты AI Studio. Нужны не для «страховки», а чтобы врач
# понимал, что произошло: 429 — это лимит, 503 — общая перегрузка сервиса.
GIGACHAT_RATE_LIMIT_PER_MINUTE = 25
GIGACHAT_MAX_BODY_BYTES = 10 * 1024 * 1024

ALLOWED_REMOTE_SCHEMES = ("https",)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal"}

_SECRET_PATTERN = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|Bearer\s+\S+)", re.IGNORECASE)


class LLMNotConfigured(RuntimeError):
    """No usable credentials/endpoint for the requested provider."""


class LLMPolicyError(ValueError):
    """The requested endpoint violates the local-first policy."""


class LLMUnavailable(RuntimeError):
    """The model service answered with an error. Message is already human-readable.

    ``code`` is the short machine name from the service (``rate_limit_exceeded``),
    ``status`` is the HTTP status, ``request_id`` is what support asks for.
    """

    def __init__(self, message: str, *, code: str = "", status: int = 0, request_id: str = ""):
        super().__init__(message)
        self.code = code
        self.status = status
        self.request_id = request_id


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

    gigachat = False
    if provider in {"local", "ollama", "vllm", "llamacpp", "local_openai", "atomic", "atomic_chat"}:
        base_url = str(session.get("base_url") or os.getenv("LLM_BASE_URL") or LOCAL_BASE_URL).strip()
        model = str(session.get("model") or os.getenv("LLM_MODEL") or LOCAL_MODEL).strip()
        api_key = str(session.get("api_key") or os.getenv("LLM_API_KEY") or "").strip()
    elif provider in {"remote", "openai", "cloud", "openai_compatible", "yandex", "gigachat", "sber", "ai_studio"}:
        gigachat = provider in {"gigachat", "sber", "ai_studio"}
        default_base = YANDEX_BASE_URL if provider == "yandex" else (
            GIGACHAT_BASE_URL if gigachat else REMOTE_DEFAULT_BASE_URL
        )
        # Адрес берём из настроек или окружения, но проверяем на соответствие
        # провайдеру: LLM_BASE_URL, оставшийся от Atomic Chat, увёл бы ключ
        # GigaChat на localhost:1337, и это выглядело бы как «сервис недоступен».
        base_url = str(session.get("base_url") or os.getenv("LLM_BASE_URL") or default_base).strip()
        placeholders = (
            {"http://localhost:11434/v1", "http://127.0.0.1:11434/v1"} if not gigachat and provider != "yandex"
            else set()
        )
        if provider in {"gigachat", "yandex"} and (
            is_local_url(base_url) or base_url.rstrip("/") in placeholders
        ):
            base_url = default_base
        default_model = GIGACHAT_DEFAULT_MODEL if gigachat else (
            "" if provider == "yandex" else REMOTE_DEFAULT_MODEL
        )
        if gigachat:
            key_env = "GIGACHAT_API_KEY"
        elif provider == "yandex":
            key_env = "YANDEX_GPT_KEY"
        else:
            key_env = "LLM_API_KEY"
        model = str(session.get("model") or os.getenv("LLM_MODEL") or default_model).strip()
        api_key = str(
            session.get("api_key")
            or os.getenv(key_env)
            or os.getenv("LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        if not api_key:
            raise LLMNotConfigured(
                "Для удалённой модели нужен ключ: задайте OPENAI_API_KEY / LLM_API_KEY "
                "(для Яндекса — YANDEX_GPT_KEY, для GigaChat — GIGACHAT_API_KEY) в окружении "
                "или введите ключ только для текущей сессии."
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
        "family": "local" if local else ("gigachat" if gigachat else ("yandex" if provider == "yandex" else "openai")),
        "base_url": base_url,
        "model": model or (GIGACHAT_DEFAULT_MODEL if gigachat else model),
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
        # Семейство, а не локально/удалённо: интерфейсу нужно предвыбрать именно
        # GigaChat или локальную модель, а «remote» для этого слишком грубо.
        "family": cfg.get("family", cfg["provider"]),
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


def _root(exc: BaseException, depth: int = 6) -> BaseException:
    """Самая глубокая причина: requests прячет SSLError внутри ConnectionError."""
    current = exc
    for _ in range(depth):
        nxt = current.__cause__ or current.__context__
        if nxt is None:
            break
        current = nxt
    return current


def _network_reason(exc: Exception, cfg: dict[str, Any]) -> str:
    """Почему не достучались — то, по чему можно что-то сделать.

    Раньше здесь было «Модель недоступна: ConnectionError», и это ничего не
    говорило: то же сообщение получали VPN, прокси, сертификат Минцифры и
    отсутствующий локальный сервер. Теперь причина называется, а цель сообщения
    зависит от адреса: локальная модель или облачный сервис.
    """
    root = _root(exc)
    name = type(root).__name__
    text = str(root).lower()
    local = is_local_url(str(cfg.get("base_url") or ""))
    target = "Локальный сервер модели" if local else "Сервис модели"

    if isinstance(root, ssl.SSLError) or "ssl" in name.lower() or "certificate" in text:
        return (
            f"{target}: TLS-соединение прервано ({name}). Возможные причины: нужен VPN или прокси "
            "для этого адреса, сеть блокирует соединение, либо не установлен корневой сертификат "
            "(для сервисов Сбера — сертификат НУЦ Минцифры). Проверьте тот же адрес командой curl."
        )
    if isinstance(exc, requests.Timeout) or "timed out" in text or "timeout" in name.lower():
        return f"{target}: не ответил вовремя. Проверьте сеть или увеличьте таймаут."
    if "proxy" in text:
        return f"{target}: прокси не пропустил запрос (HTTP_PROXY/HTTPS_PROXY). Проверьте настройки прокси."
    if "name or service not known" in text or "getaddrinfo" in text or "nodename" in text:
        return f"{target}: имя хоста не разрешается в IP — нет DNS или нет сети."
    if "refused" in text:
        if local:
            return (
                "Локальный сервер модели не отвечает: соединение отклонено. Он не запущен "
                "(Atomic Chat / Ollama / llama.cpp) либо указан неверный порт. "
                "Для облачной модели это означало бы, что выбран адрес localhost — проверьте Base URL."
            )
        return f"{target}: соединение отклонено. Проверьте адрес, порт и доступность сервиса."
    return f"{target}: недоступен ({name}). Проверьте адрес, сеть и доступность сервиса."


# Человеческая расшифровка кодов AI Studio / GigaChat. Код приходит в
# error.code, поэтому по нему можно не гадать, а объяснить, что делать.
ERROR_HINTS = {
    "rate_limit_exceeded": "Слишком часто: не более 25 запросов за 60 секунд.",
    "owner_concurrency_exceeded": "Исчерпан лимит одновременных операций владельца.",
    "key_concurrency_exceeded": "Исчерпан лимит одновременных операций ключа.",
    "concurrency_limit_exceeded": "Слишком много одновременных запросов к модели.",
    "service_overloaded": "Сервис перегружен общей нагрузкой, это не ошибка запроса.",
    "service_unavailable": "Сервис временно недоступен.",
    "access_blocked": "Доступ заблокирован административно; лимиты и отказы модели к этому не ведут.",
    "invalid_parameter_combination": "Недопустимое сочетание параметров запроса.",
}


def _retry_after(response) -> int | None:
    """Retry-After is in seconds; the service sends it only when it knows the wait."""
    try:
        value = int(str(response.headers.get("Retry-After", "")).strip())
    except (TypeError, ValueError):
        return None
    return value if 0 < value <= 300 else None


def _error_from_response(response, *, family: str) -> LLMUnavailable:
    """Turn an API error body into one readable sentence. Never echoes the key."""
    status = int(getattr(response, "status_code", 0) or 0)
    code, message, request_id = "", "", ""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001 - body may be empty or not JSON
        payload = None
    if isinstance(payload, dict):
        error = payload.get("error")
        if isinstance(error, dict):
            code = str(error.get("code") or "").strip()
            message = str(error.get("message") or "").strip()
            request_id = str(error.get("request_id") or "").strip()
        elif isinstance(error, str):
            message = error.strip()
    if not request_id:
        try:
            request_id = str(response.headers.get("X-Request-ID") or "").strip()
        except Exception:  # noqa: BLE001
            request_id = ""

    hint = ERROR_HINTS.get(code, "")
    label = "GigaChat" if family == "gigachat" else ("Яндекс GPT" if family == "yandex" else "LLM API")
    if status == 429:
        wait = _retry_after(response)
        base = hint or "Превышен лимит запросов."
        text = f"{label}: {base}"
        if wait:
            text += f" Повторите через {wait} с."
        else:
            text += " Повторите позже."
        text += " Перевыпуск ключа лимит не обнуляет."
    elif status in (502, 503):
        text = f"{label}: сервис временно недоступен ({hint or code or 'перегрузка'}). Повторите позже."
    elif status == 401:
        text = f"{label}: ключ отсутствует, удалён или перевыпущен. Вставьте действующий ключ заново."
    elif status == 403:
        text = f"{label}: доступ к модели закрыт ({hint or 'модель недоступна ключу'}). Выберите модель из списка."
    elif status == 400:
        text = f"{label}: сервис отклонил параметры запроса ({message or code or 'HTTP 400'})."
    elif status == 404:
        text = f"{label}: адрес, метод или модель не найдены ({message or code or 'HTTP 404'})."
    elif status == 413:
        text = f"{label}: тело запроса слишком большое ({hint or 'лимит 10 МБ'}). Уменьшите объём фрагментов."
    else:
        text = f"{label}: HTTP {status}{(' — ' + hint) if hint else ''}."
    if code:
        text += f" Код: {code}."
    if request_id:
        text += f" request_id: {request_id}."
    return LLMUnavailable(text, code=code, status=status, request_id=request_id)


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
        raise ConnectionError(_network_reason(exc, cfg)) from None

    if response.status_code >= 400:
        raise _error_from_response(response, family=cfg.get("family", ""))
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
        "family": cfg.get("family", ""),
        "in_perimeter": cfg["in_perimeter"],
        "usage": data.get("usage") or {},
    }


def list_models(session_config: dict[str, Any] | None = None, *, timeout: int = 15) -> list[str]:
    """GET /models: what this key can actually reach. Same policy as a completion.

    Это единственная дешёвая проверка «ключ живой и модель есть», не тратящая
    токены на генерацию. Ошибки — те же человеческие сообщения, что у ответа.
    """
    cfg = resolve_llm_config(session_config)
    headers = {"Content-Type": "application/json"}
    if cfg["api_key"]:
        prefix = AUTH_SCHEMES.get(cfg.get("auth_scheme", "bearer"), "Bearer")
        headers["Authorization"] = f"{prefix} {cfg['api_key']}"
    try:
        response = requests.get(cfg["base_url"] + "/models", headers=headers, timeout=timeout)
    except requests.RequestException as exc:
        raise ConnectionError(_network_reason(exc, cfg)) from None
    if response.status_code >= 400:
        raise _error_from_response(response, family=cfg.get("family", ""))
    try:
        payload = response.json()
        items = payload.get("data") if isinstance(payload, dict) else payload
        return [str(item.get("id")) for item in items if isinstance(item, dict) and item.get("id")]
    except (ValueError, AttributeError, TypeError):
        raise ValueError("Сервис вернул список моделей не по схеме OpenAI /models.") from None


def platform_hint(*, os_name: str | None = None, base_url: str = "") -> str:
    """Короткая подсказка по TLS, если сервис требует сертификат или блокирует соединение."""
    is_windows = (os_name or platform.system()).strip().casefold().startswith("win")
    host = base_url.casefold()
    parts = []
    if "giga.chat" in host or "sberbank" in host:
        if is_windows:
            parts.append(
                "Для сервисов Сбера на Windows: установите корневой сертификат НУЦ Минцифры "
                "(«Установить сертификат» → «Доверенные корневые центры») и перезапустите приложение."
            )
        else:
            parts.append(
                "Для сервисов Сбера установите корневой сертификат НУЦ Минцифры в системное хранилище."
            )
    parts.append(
        "Проверьте тот же адрес вне приложения: "
        f"curl -i {base_url or 'https://api.aistudio.giga.chat/v1'}/models "
        '-H "Authorization: Bearer <ключ>"'
    )
    return " ".join(parts)


def tls_check(base_url: str, *, timeout: int = 10) -> dict[str, Any]:
    """Отдельно проверить только TLS: доходит ли соединение и доверен ли сертификат.

    Нужно потому, что «модель недоступна» и «сертификат не принят» — разные
    проблемы с разными действиями, и раньше они выглядели одинаково.
    """
    parsed = urlparse(base_url)
    if parsed.scheme != "https" or not parsed.hostname:
        return {"ok": False, "reason": "Адрес не является HTTPS: проверка TLS не требуется."}
    context = ssl.create_default_context()
    try:
        with socket.create_connection((parsed.hostname, parsed.port or 443), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=parsed.hostname) as secured:
                return {
                    "ok": True,
                    "reason": f"TLS в порядке: сертификат {parsed.hostname} принят, шифр {secured.cipher()[0]}.",
                }
    except ssl.SSLCertVerificationError as exc:
        return {
            "ok": False,
            "reason": f"Сертификат не принят ({exc.verify_message or 'проверка не прошла'}). {platform_hint(base_url=base_url)}",
        }
    except ssl.SSLError as exc:
        return {
            "ok": False,
            "reason": f"TLS-соединение прервано ({type(exc).__name__}). Сеть, VPN или прокси мешают "
            f"соединению. {platform_hint(base_url=base_url)}",
        }
    except OSError as exc:
        return {"ok": False, "reason": f"Соединение не установлено ({type(exc).__name__}: {exc.strerror or exc})."}


def ping(session_config: dict[str, Any] | None = None) -> dict[str, Any]:
    """Проверка подключения для кнопки «Проверить подключение».

    Возвращает ``ok`` только когда сервис реально ответил и модель в списке.
    Сетевой сбой — это ``ok: False`` с причиной и подсказкой; раньше он
    ошибочно показывался как «Конфигурация корректна».
    """
    cfg = resolve_llm_config(session_config)
    result: dict[str, Any] = {"model": cfg["model"], "models": [], "transport_ok": False}
    try:
        models = list_models(session_config)
    except LLMUnavailable as exc:
        # Сервис ответил, но с ошибкой: ключ/модель/лимит. Это не проблема сети.
        return {**result, "ok": False, "transport_ok": True, "reason": str(exc), "kind": "api"}
    except ConnectionError as exc:
        check = tls_check(cfg["base_url"])
        reason = f"{exc} Причина по TLS: {check['reason']}"
        hint = "" if check.get("ok") else platform_hint(base_url=cfg["base_url"])
        return {**result, "ok": False, "reason": reason, "kind": "network", "tls": check, "hint": hint}
    except ValueError as exc:
        result.update(ok=False, transport_ok=True, reason=str(exc), kind="api")
        return result

    known = cfg["model"] in models or not cfg["model"]
    reason = (
        f"Ключ принят. Моделей доступно: {len(models)}."
        if known
        else f"Ключ принят, но модели «{cfg['model']}» в списке нет. Доступны: {', '.join(models[:6])}."
    )
    return {**result, "ok": known, "transport_ok": True, "reason": reason, "models": models, "kind": "ok"}


# Фиксированный вопрос для проверки связи. Специально не медицинский: он не
# проверяет качество модели и не требует источников — только то, что сервис
# отвечает. Формулировка требует короткого ответа, чтобы не тратить токены.
SMOKE_QUESTION = "Ответь одним коротким предложением: как тебя зовут и какая ты модель?"
SMOKE_MAX_TOKENS = 120


def model_smoke_test(session_config: dict[str, Any] | None = None, *, timeout: int = 45) -> dict[str, Any]:
    """Базовый запрос к модели: ответит ли она вообще.

    Отличается от :func:`ping` тем, что проверяет полный путь генерации, а не
    только список моделей: локальный сервер может отдавать /models и не уметь
    chat/completions. Возвращает ``{ok, answer, model, latency_ms, error}``.
    Токенов тратится мало (короткий ответ), данных пациентов не отправляется.
    """
    import time

    started = time.monotonic()
    try:
        reply = chat_completion(
            [
                {"role": "system", "content": "Отвечай кратко, по-русски, без списков."},
                {"role": "user", "content": SMOKE_QUESTION},
            ],
            session_config=session_config,
            temperature=0.0,
            max_tokens=SMOKE_MAX_TOKENS,
            timeout=timeout,
        )
    except LLMUnavailable as exc:
        return {
            "ok": False,
            "answer": "",
            "model": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": str(exc),
            "kind": "api",
        }
    except (ConnectionError, ValueError) as exc:
        return {
            "ok": False,
            "answer": "",
            "model": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": str(exc),
            "kind": "network",
        }
    except (LLMNotConfigured, LLMPolicyError) as exc:
        return {
            "ok": False,
            "answer": "",
            "model": "",
            "latency_ms": int((time.monotonic() - started) * 1000),
            "error": str(exc),
            "kind": "config",
        }
    text = str(reply.get("text") or "").strip()
    latency = int((time.monotonic() - started) * 1000)
    if not text:
        return {
            "ok": False,
            "answer": "",
            "model": reply.get("model", ""),
            "latency_ms": latency,
            "error": "Модель ответила пустым текстом — для пересказа она не годится.",
            "kind": "empty",
        }
    return {
        "ok": True,
        "answer": text,
        "model": reply.get("model", ""),
        "latency_ms": latency,
        "usage": reply.get("usage") or {},
        "error": "",
        "kind": "ok",
    }
