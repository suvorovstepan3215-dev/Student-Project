"""Офлайн-тесты перевода: сеть подменяется фейком, наружу ничего не уходит.

Проверяется не только «перевелось», но и то, что обещано врачу: порядок
провайдеров, отсутствие ключа в сообщениях об ошибке, работа без ключа Яндекса
и запрет на не-loopback локальный адрес.
"""

import pytest

import translator


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("http")

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakePost:
    """Заглушка POST: пишет вызовы и отдаёт заранее заданный ответ."""

    def __init__(self, payload=None, status_code=200):
        self.calls = []
        self.payload = payload if payload is not None else {}
        self.status_code = status_code

    def __call__(self, url, **kwargs):
        self.calls.append({"url": url, **kwargs})
        return FakeResponse(self.payload, self.status_code)


def gtx_payload(text):
    return [[[text, "original", None, None, 10]], None, "en"]


def yandex_payload(text):
    return {"translations": [{"text": text, "detectedLanguageCode": "en"}]}


def local_payload(text):
    return {"translatedText": text}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Каждая проверка начинается в одинаковом окружении, без реальных ключей."""
    for name in (
        translator.YANDEX_KEY_ENV,
        translator.YANDEX_FOLDER_ENV,
        translator.LOCAL_URL_ENV,
        translator.LOCAL_KEY_ENV,
        "TRANSLATE_PROVIDERS",
    ):
        monkeypatch.delenv(name, raising=False)


def test_mostly_cyrillic_detection():
    assert translator.mostly_cyrillic("Резюме на русском языке про диабет")
    assert not translator.mostly_cyrillic("A short abstract about diabetes care")
    assert not translator.mostly_cyrillic("")
    assert translator.mostly_cyrillic("Диабет 2 типа: management guideline")


def test_default_order_is_yandex_then_local_then_google():
    """Преподаватель просил независимость от зарубежных сервисов: Яндекс первый."""
    assert translator.DEFAULT_ORDER == ("yandex", "local", "google")
    assert translator.resolve_options({})["order"] == ("yandex", "local", "google")


def test_order_can_be_overridden_by_env(monkeypatch):
    monkeypatch.setenv("TRANSLATE_PROVIDERS", "google, yandex")
    assert translator.resolve_options({})["order"] == ("google", "yandex")
    monkeypatch.setenv("TRANSLATE_PROVIDERS", "unknown,google")
    assert translator.resolve_options({})["order"] == ("google",)


def test_yandex_is_used_first_when_configured(monkeypatch):
    post = FakePost(yandex_payload("Метформин снижает HbA1c."))
    monkeypatch.setattr(translator.public_requests, "post", post)
    google = FakePost(gtx_payload("не должен вызываться"))
    monkeypatch.setattr(translator.public_requests, "get", google)

    result = translator.translate_with_provider(
        "Metformin lowers HbA1c",
        "ru",
        session={"yandex_key": "secret-key", "yandex_folder": "b1g-folder"},
    )

    assert result["text"] == "Метформин снижает HbA1c."
    assert result["provider"] == "yandex"
    assert result["external"] is True
    assert not google.calls
    call = post.calls[0]
    assert call["url"] == translator.YANDEX_ENDPOINT
    assert call["headers"]["Authorization"] == "Api-Key secret-key"
    assert call["json"]["folderId"] == "b1g-folder"
    assert call["json"]["targetLanguageCode"] == "ru"
    assert call["json"]["texts"] == ["Metformin lowers HbA1c"]


def test_yandex_failure_falls_back_to_google_and_reports_attempts(monkeypatch):
    monkeypatch.setattr(translator.public_requests, "post", FakePost({"oops": True}, status_code=401))
    get = FakePost(gtx_payload("Привет, мир"))
    monkeypatch.setattr(translator.public_requests, "get", get)

    result = translator.translate_with_provider(
        "Hello, world", "ru", session={"yandex_key": "secret-key", "yandex_folder": "f"}
    )

    assert result["provider"] == "google"
    assert result["text"] == "Привет, мир"
    assert [item["provider"] for item in result["attempts"]] == ["yandex", "local", "google"]
    assert result["attempts"][0]["ok"] is False
    assert "HTTP 401" in result["attempts"][0]["reason"]
    assert "secret-key" not in str(result)


def test_missing_yandex_key_is_named_not_silently_skipped(monkeypatch):
    monkeypatch.setattr(translator.public_requests, "get", FakePost(gtx_payload("Перевод")))
    result = translator.translate_with_provider("Text", "ru", session={})
    yandex_attempt = result["attempts"][0]
    assert yandex_attempt["provider"] == "yandex" and yandex_attempt["ok"] is False
    assert "ключ" in yandex_attempt["reason"]
    assert result["provider"] == "google"


def test_local_provider_keeps_text_on_machine(monkeypatch):
    post = FakePost(local_payload("Локальный перевод"))
    monkeypatch.setattr(translator.local_translator_requests, "post", post)
    monkeypatch.setattr(
        translator.public_requests,
        "get",
        lambda *a, **k: pytest.fail("внешний сервис не должен вызываться, если сработал локальный"),
    )

    result = translator.translate_with_provider(
        "English text",
        "ru",
        session={"providers": ["local"], "local_enabled": True, "local_url": "http://localhost:5000/translate"},
    )

    assert result["provider"] == "local"
    assert result["external"] is False
    assert result["text"] == "Локальный перевод"
    assert post.calls[0]["allow_private"] is True
    assert post.calls[0]["json"]["target"] == "ru"


def test_local_provider_rejects_non_loopback_address(monkeypatch):
    """Локальный переводчик — не «любой частный адрес»: иначе это SSRF."""
    monkeypatch.setattr(
        translator.local_translator_requests,
        "post",
        lambda *a, **k: pytest.fail("нельзя обращаться к не-loopback адресу"),
    )
    with pytest.raises(translator.TranslatorUnavailable) as error:
        translator.translate_with_provider(
            "Text",
            "ru",
            session={"providers": ["local"], "local_enabled": True, "local_url": "http://192.168.1.10:5000/translate"},
        )
    assert "loopback" in str(error.value)


def test_translate_text_sends_gtx_request_when_google_is_selected(monkeypatch):
    calls = {}

    def fake_get(url, **kwargs):
        calls["url"] = url
        calls["params"] = kwargs.get("params")
        return FakeResponse([[[("Привет, "), "Hello, "], ["мир", "world"]], None, "en"])

    monkeypatch.setattr(translator.public_requests, "get", fake_get)
    text = translator.translate_text("Hello, world", "ru", session={"providers": ["google"]})
    assert text == "Привет, мир"
    assert calls["params"]["tl"] == "ru" and calls["params"]["sl"] == "auto"
    assert calls["params"]["client"] == "gtx" and calls["params"]["q"] == "Hello, world"


def test_translate_text_truncates_long_input(monkeypatch):
    calls = {}

    def fake_get(url, **kwargs):
        calls["params"] = kwargs.get("params")
        return FakeResponse(gtx_payload("x"))

    monkeypatch.setattr(translator.public_requests, "get", fake_get)
    outcome = translator.translate_with_provider("a" * 5000, "ru", session={"providers": ["google"]})
    assert len(calls["params"]["q"]) == translator.MAX_INPUT_CHARS
    assert outcome["truncated"] is True


def test_all_providers_failing_raise_translator_unavailable(monkeypatch):
    monkeypatch.setattr(translator.public_requests, "get", lambda *a, **k: FakeResponse(ValueError("not json")))
    monkeypatch.setattr(translator.public_requests, "post", FakePost({}, status_code=500))
    with pytest.raises(translator.TranslatorUnavailable) as error:
        translator.translate_with_provider(
            "Text", "ru", session={"yandex_key": "k", "yandex_folder": "f", "providers": ["yandex", "google"]}
        )
    assert len(error.value.attempts) == 2
    assert "k" not in str(error.value).replace("Яндекс", "")


def test_translate_text_rejects_bad_target_and_empty_input():
    with pytest.raises(ValueError):
        translator.translate_text("text", "de")
    with pytest.raises(translator.TranslatorUnavailable):
        translator.translate_text("   ", "ru")


def test_provider_status_explains_what_is_missing(monkeypatch):
    described = translator.describe_providers({})
    by_id = {entry["id"]: entry for entry in described}
    assert by_id["yandex"]["ready"] is False and "ключ" in by_id["yandex"]["reason"]
    assert by_id["local"]["ready"] is False
    assert by_id["google"]["ready"] is True
    monkeypatch.setenv("TRANSLATE_LOCAL_URL", "http://192.168.0.5:5000/translate")
    local = {entry["id"]: entry for entry in translator.describe_providers({})}["local"]
    assert local["ready"] is False and "loopback" in local["reason"]
    assert translator.active_provider_label({"yandex_key": "k", "yandex_folder": "f"}) == "Яндекс Переводчик"


# --------------------------------------------------- Яндекс без каталога (API-ключ)
def test_yandex_translates_with_api_key_and_no_folder(monkeypatch):
    """С API-ключом сервисного аккаунта каталог передавать нельзя.

    Ровно на этом ломался перевод у пользователя: ключ был, каталога он не указал —
    и старый код даже не отправлял запрос, показывая «нет ключа или каталога».
    """
    post = FakePost(yandex_payload("Метформин снижает HbA1c."))
    monkeypatch.setattr(translator.public_requests, "post", post)

    result = translator.translate_with_provider(
        "Metformin lowers HbA1c", "ru", session={"yandex_key": "secret-key"}
    )

    assert result["provider"] == "yandex"
    assert result["text"] == "Метформин снижает HbA1c."
    assert "folderId" not in post.calls[0]["json"]


def test_yandex_keeps_folder_when_it_is_provided(monkeypatch):
    """Для IAM-токена пользователя каталог обязателен — не выбрасываем его."""
    post = FakePost(yandex_payload("Текст"))
    monkeypatch.setattr(translator.public_requests, "post", post)
    translator.translate_with_provider(
        "Text", "ru", session={"yandex_key": "k", "yandex_folder": "b1g"}
    )
    assert post.calls[0]["json"]["folderId"] == "b1g"


def test_yandex_without_folder_is_reported_ready():
    """Ключ без каталога — рабочая конфигурация, а не «нет каталога»."""
    described = {entry["id"]: entry for entry in translator.describe_providers({"yandex_key": "k"})}
    assert described["yandex"]["ready"] is True
    assert "не нужен" in described["yandex"]["reason"]
    assert translator.active_provider_label({"yandex_key": "k"}) == "Яндекс Переводчик"


def test_yandex_401_explains_the_key_rather_than_a_bare_status(monkeypatch):
    monkeypatch.setattr(translator.public_requests, "post", FakePost({"error": "x"}, status_code=401))
    monkeypatch.setattr(translator.public_requests, "get", FakePost(gtx_payload("Перевод")))
    result = translator.translate_with_provider("Text", "ru", session={"yandex_key": "k"})
    reason = result["attempts"][0]["reason"]
    assert "HTTP 401" in reason
    assert "API-ключ" in reason
    assert "k" not in reason.replace("ключ", "")
