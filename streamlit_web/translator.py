"""Перевод текста источника — только по явному нажатию кнопки.

Порядок провайдеров по умолчанию: **Яндекс → локальный → Google**.

Почему так: продукт делается для российских врачей, и преподаватель просил,
чтобы основная функция не зависела от зарубежных сервисов. Яндекс Перевод
работает из России без VPN и без иностранной карты; локальный LibreTranslate
не отправляет текст никуда; Google остаётся последней попыткой, потому что это
бесплатный неофициальный endpoint без ключа и он полезен там, где Яндекс
недоступен.

Что важно для честности интерфейса:
  * каждый провайдер называется вслух — под переведённым текстом видно, кто
    именно его перевёл и покидал ли текст машину;
  * порядок можно переопределить (``TRANSLATE_PROVIDERS`` или настройки сессии);
  * если ключа Яндекса нет, Яндекс не «молча пропускается»: причина видна
    в списке попыток;
  * исходный текст никогда не заменяется и не изменяется;
  * ключ не попадает ни в сообщения об ошибке, ни в список попыток, ни в логи.

Любой сбой — контролируемое ``TranslatorUnavailable`` без внутренних деталей.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from typing import Any, Iterable
from urllib.parse import urlsplit

from network import local_translator_requests, public_requests

logger = logging.getLogger("archiv_tracker.translator")

# --- Google (последняя попытка, без ключа) ---------------------------------
ENDPOINT = "https://translate.googleapis.com/translate_a/single"
# --- Яндекс Перевод v2 (основной провайдер) --------------------------------
YANDEX_ENDPOINT = "https://translate.api.cloud.yandex.net/translate/v2/translate"
YANDEX_KEY_ENV = "YANDEX_TRANSLATE_KEY"
YANDEX_FOLDER_ENV = "YANDEX_FOLDER_ID"
# --- Локальный LibreTranslate (текст не покидает машину) --------------------
LOCAL_URL_ENV = "TRANSLATE_LOCAL_URL"
LOCAL_KEY_ENV = "TRANSLATE_LOCAL_KEY"
DEFAULT_LOCAL_URL = "http://localhost:5000/translate"

MAX_INPUT_CHARS = 2000
TARGET_LANGUAGES = ("ru", "en")
TIMEOUT_SECONDS = 10
LOCAL_TIMEOUT_SECONDS = 5
DEFAULT_ORDER = ("yandex", "local", "google")

PROVIDER_LABELS = {
    "yandex": "Яндекс Переводчик",
    "local": "локальный переводчик (LibreTranslate)",
    "google": "Google Translate",
}
# Внешний провайдер = текст покидает машину. Нужно для подписи под переводом.
EXTERNAL_PROVIDERS = {"yandex", "google"}
PROVIDER_HOME = {
    "yandex": "сервис в России",
    "local": "текст не покидает машину",
    "google": "зарубежный сервис",
}


class TranslatorUnavailable(RuntimeError):
    """Ни один провайдер не смог перевести. Без ключей и тел ответов наружу."""

    def __init__(self, message: str, *, attempts: Iterable[dict[str, Any]] | None = None):
        super().__init__(message)
        self.attempts = list(attempts or [])


def mostly_cyrillic(text: str) -> bool:
    """Грубое определение «текст в основном русский»: ≥30% кириллических букв."""
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return False
    cyrillic = sum(1 for ch in letters if 0x0400 <= ord(ch) <= 0x04FF)
    return cyrillic / len(letters) >= 0.3


# --------------------------------------------------------------- настройки
def _env_order() -> tuple[str, ...]:
    raw = os.getenv("TRANSLATE_PROVIDERS", "")
    names = [part.strip().casefold() for part in raw.split(",") if part.strip()]
    known = [name for name in names if name in PROVIDER_LABELS]
    return tuple(dict.fromkeys(known)) or DEFAULT_ORDER


def resolve_options(session: dict[str, Any] | None = None) -> dict[str, Any]:
    """Слить настройки сессии и окружения. Порядок: сессия → env → значение по умолчанию."""
    session = session or {}
    order = session.get("providers") or _env_order()
    order = tuple(name for name in order if name in PROVIDER_LABELS) or DEFAULT_ORDER
    return {
        "order": order,
        "yandex_key": str(session.get("yandex_key") or os.getenv(YANDEX_KEY_ENV) or "").strip(),
        "yandex_folder": str(session.get("yandex_folder") or os.getenv(YANDEX_FOLDER_ENV) or "").strip(),
        "local_url": str(session.get("local_url") or os.getenv(LOCAL_URL_ENV) or "").strip(),
        "local_key": str(session.get("local_key") or os.getenv(LOCAL_KEY_ENV) or "").strip(),
        "local_enabled": bool(session.get("local_enabled", bool(os.getenv(LOCAL_URL_ENV)))),
    }


def describe_providers(session: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Что будет пробоваться и почему. Для интерфейса и для подписи под переводом."""
    options = resolve_options(session)
    described = []
    for name in options["order"]:
        ready, reason = True, "готов"
        if name == "yandex":
            if not options["yandex_key"]:
                ready, reason = False, f"нет ключа: задайте {YANDEX_KEY_ENV} или введите его в панели перевода"
            elif not options["yandex_folder"]:
                # Не ошибка: для API-ключа каталог берётся из сервисного аккаунта.
                reason = "ключ есть; каталог не указан — для API-ключа он и не нужен"
        elif name == "local":
            if not options["local_enabled"]:
                ready, reason = False, f"выключен: задайте {LOCAL_URL_ENV} (например {DEFAULT_LOCAL_URL})"
            elif not _loopback_url(options["local_url"]):
                ready, reason = False, "адрес локального переводчика должен быть loopback (localhost/127.0.0.1)"
        described.append(
            {
                "id": name,
                "label": PROVIDER_LABELS[name],
                "home": PROVIDER_HOME[name],
                "external": name in EXTERNAL_PROVIDERS,
                "ready": ready,
                "reason": reason,
            }
        )
    return described


def active_provider_label(session: dict[str, Any] | None = None) -> str:
    """Короткая подпись для кнопки: первый готовый провайдер."""
    for entry in describe_providers(session):
        if entry["ready"]:
            return entry["label"]
    return "Яндекс Переводчик"


# --------------------------------------------------------------- провайдеры
def _loopback_url(url: str) -> bool:
    """Локальный переводчик допускается только на loopback: это не «любой частный адрес»."""
    try:
        parsed = urlsplit(str(url or "").strip())
        host = (parsed.hostname or "").strip().casefold()
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not host:
        return False
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        return False
    if parsed.scheme == "http" and port not in (None, 80, 443, 5000) and not _is_loopback(host):
        return False
    return _is_loopback(host)


def _is_loopback(host: str) -> bool:
    if host in {"localhost", "::1"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _yandex(payload: str, target: str, options: dict[str, Any]) -> str:
    """Перевод через Яндекс. Каталог нужен только для IAM-токена пользователя.

    С API-ключом сервисного аккаунта ``folderId`` передавать нельзя: каталог
    берётся из самого ключа. Прежняя версия требовала каталог всегда и без него
    даже не отправляла запрос — отсюда «нет ключа или каталога» при рабочем ключе.
    """
    if not options["yandex_key"]:
        raise TranslatorUnavailable("Яндекс Перевод не настроен: нет ключа.")
    body: dict[str, Any] = {
        "targetLanguageCode": target,
        "texts": [payload],
        "format": "PLAIN_TEXT",
    }
    if options.get("yandex_folder"):
        body["folderId"] = options["yandex_folder"]
    response = public_requests.post(
        YANDEX_ENDPOINT,
        headers={
            "Authorization": f"Api-Key {options['yandex_key']}",
            "Content-Type": "application/json",
        },
        json=body,
        timeout=TIMEOUT_SECONDS,
        max_bytes=256 * 1024,
    )
    if response.status_code >= 400:
        # Тело ошибки не читаем: в нём может быть эхо запроса.
        hints = {
            401: "ключ не принят: проверьте, что это API-ключ сервисного аккаунта, а не IAM-токен",
            403: "ключу не хватает роли ai.translate.user на каталог",
            429: "превышен лимит запросов, повторите позже",
        }
        detail = hints.get(response.status_code, "проверьте ключ и каталог")
        raise TranslatorUnavailable(f"Яндекс вернул HTTP {response.status_code}: {detail}.")
    data = response.json()
    translations = data.get("translations") if isinstance(data, dict) else None
    if not isinstance(translations, list) or not translations:
        raise TranslatorUnavailable("Яндекс вернул ответ не по схеме.")
    text = str((translations[0] or {}).get("text") or "").strip()
    if not text:
        raise TranslatorUnavailable("Яндекс вернул пустой перевод.")
    return text


def _local(payload: str, target: str, options: dict[str, Any]) -> str:
    url = options["local_url"] or DEFAULT_LOCAL_URL
    if not _loopback_url(url):
        raise TranslatorUnavailable("Адрес локального переводчика не является loopback.")
    body: dict[str, Any] = {"q": payload, "source": "auto", "target": target, "format": "text"}
    if options["local_key"]:
        body["api_key"] = options["local_key"]
    response = local_translator_requests.post(
        url,
        json=body,
        timeout=LOCAL_TIMEOUT_SECONDS,
        max_bytes=256 * 1024,
        allow_private=True,
    )
    if response.status_code >= 400:
        raise TranslatorUnavailable(f"Локальный переводчик вернул HTTP {response.status_code}.")
    data = response.json()
    text = str((data or {}).get("translatedText") or "").strip() if isinstance(data, dict) else ""
    if not text:
        raise TranslatorUnavailable("Локальный переводчик вернул пустой перевод.")
    return text


def _google(payload: str, target: str, source: str, options: dict[str, Any]) -> str:
    response = public_requests.get(
        ENDPOINT,
        params={"client": "gtx", "sl": source, "tl": target, "dt": "t", "q": payload},
        timeout=TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    data = response.json()
    parts = [
        segment[0]
        for segment in data[0]
        if isinstance(segment, (list, tuple)) and segment and isinstance(segment[0], str)
    ]
    text = "".join(parts).strip()
    if not text:
        raise TranslatorUnavailable("Google вернул пустой перевод.")
    return text


_PROVIDERS = {"yandex": _yandex, "local": _local}


def translate_text(
    text: str,
    target_lang: str,
    source_lang: str = "auto",
    *,
    session: dict[str, Any] | None = None,
) -> str:
    """Перевести текст первым доступным провайдером.

    Возвращает только текст перевода. Кто именно перевёл — спрашивайте у
    :func:`translate_with_provider`, если это нужно показать врачу.
    """
    return translate_with_provider(text, target_lang, source_lang, session=session)["text"]


def translate_with_provider(
    text: str,
    target_lang: str,
    source_lang: str = "auto",
    *,
    session: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Перевести и вернуть ``{text, provider, provider_label, external, attempts}``."""
    if target_lang not in TARGET_LANGUAGES:
        raise ValueError("target_lang: допустимы 'ru' и 'en'.")
    payload = str(text or "").strip()
    if not payload:
        raise TranslatorUnavailable("Нечего переводить.")
    truncated = len(payload) > MAX_INPUT_CHARS
    payload = payload[:MAX_INPUT_CHARS]

    options = resolve_options(session)
    attempts: list[dict[str, Any]] = []
    for name in options["order"]:
        if name == "local" and not options["local_enabled"]:
            attempts.append({"provider": name, "ok": False, "reason": "выключен: нет TRANSLATE_LOCAL_URL"})
            continue
        if name == "yandex" and not options["yandex_key"]:
            attempts.append({"provider": name, "ok": False, "reason": "нет ключа"})
            continue
        try:
            if name == "google":
                translated = _google(payload, target_lang, source_lang, options)
            else:
                translated = _PROVIDERS[name](payload, target_lang, options)
        except TranslatorUnavailable as exc:
            attempts.append({"provider": name, "ok": False, "reason": str(exc)})
            continue
        except Exception as exc:  # сеть/JSON: наружу только тип ошибки, без ключа и тела
            logger.warning("Перевод через %s не удался (%s).", name, type(exc).__name__)
            attempts.append({"provider": name, "ok": False, "reason": f"ошибка: {type(exc).__name__}"})
            continue
        attempts.append({"provider": name, "ok": True, "reason": "успех"})
        return {
            "text": translated,
            "provider": name,
            "provider_label": PROVIDER_LABELS[name],
            "external": name in EXTERNAL_PROVIDERS,
            "attempts": attempts,
            "truncated": truncated,
            "chars": len(payload),
        }

    tried = ", ".join(f"{PROVIDER_LABELS[item['provider']]}: {item['reason']}" for item in attempts)
    raise TranslatorUnavailable(
        f"Перевод недоступен. Попытки — {tried or 'нет доступных провайдеров'}.",
        attempts=attempts,
    )
