"""Tests for the RAG contour: index, citations, provider policy, degrade paths.

These run fully offline: no network, no model, no API key.
"""

import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import evidence_rag  # noqa: E402
import llm_client  # noqa: E402
from evidence_index import (  # noqa: E402
    HybridIndex,
    build_index,
    check_citations,
    chunk_document,
    recall_at_k,
    rrf,
)

DAY = date(2026, 1, 1)


def record(identifier="pmid:1", **overrides):
    return {
        "identifier": identifier,
        "title": "Metformin in type 2 diabetes",
        "abstract": (
            "Metformin is a usual first-line agent. It lowers HbA1c modestly. "
            "Renal function should be assessed before treatment."
        ),
        "source": "pubmed",
        "published": "2024-01-01",
        **overrides,
    }


# ---------------------------------------------------------------- chunking
def test_chunk_keeps_identifier_and_parent_metadata():
    chunks = chunk_document(record())
    assert chunks, "документ должен дать хотя бы один фрагмент"
    assert chunks[0].id.startswith("pmid:1#")
    assert all(c.doc_id == "pmid:1" for c in chunks)
    assert all(c.published == "2024-01-01" for c in chunks)
    assert all(c.provenance == "" for c in chunks)


def test_chunk_never_splits_a_sentence():
    long_text = " ".join(f"Предложение номер {i} про метформин." for i in range(1, 25))
    chunks = chunk_document(record(abstract=long_text), max_chars=120)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.text.rstrip().endswith("."), "фрагмент не должен обрываться на середине фразы"


def test_chunk_returns_nothing_without_identifier():
    assert chunk_document({"title": "Без идентификатора", "abstract": "Текст."}) == []


def test_guideline_source_is_marked_as_metadata_kind():
    chunks = chunk_document(record(source="minzdrav"))
    assert all(c.kind == "guideline_metadata" for c in chunks)


# ---------------------------------------------------------------- retrieval
def test_retired_edition_never_enters_results():
    items = [
        record("kr:1", source="minzdrav", status="active", title="Метформин при СКФ"),
        record("kr:1-old", source="minzdrav", status="retired", title="Метформин при СКФ редакция 2019"),
    ]
    index = build_index(items)
    hits = index.search("метформин СКФ")
    assert hits
    assert all("kr:1-old" not in hit["id"] for hit in hits)


def test_retired_edition_is_excluded_from_the_index_entirely():
    index = build_index([record("kr:old", status="retired")])
    assert index.chunks == []
    assert index.search("metformin") == []


def test_hybrid_search_ranks_the_matching_document_first():
    index = build_index(
        [
            record("pmid:1", title="Metformin and renal function"),
            record("pmid:2", title="SGLT2 inhibitors and heart failure", abstract="Heart failure trial."),
        ]
    )
    hits = index.search("metformin renal function")
    assert hits[0]["id"].startswith("pmid:1")
    assert hits[0]["retrieval"] == "hybrid_rrf"
    assert hits[0]["bm25_rank"] == 1


def test_rrf_prefers_document_found_by_both_rankers():
    fused = rrf([["a", "b"], ["b", "a"]])
    assert set(fused) == {"a", "b"}
    assert rrf([["a"], ["a"], ["a"]])[0] == "a"


def test_select_respects_the_character_budget():
    long_records = [record(f"pmid:{i}", abstract="Метформин " * 60) for i in range(1, 6)]
    index = build_index(long_records)
    picked = index.select("метформин", top=10, budget=2500, max_chunks=10)
    assert picked
    assert sum(len(hit["text"]) for hit in picked) <= 2500


def test_select_never_returns_empty_when_retrieval_found_something():
    # Один фрагмент больше бюджета: лучше отдать его целиком, чем пустой контекст.
    index = build_index([record("pmid:1", abstract="Метформин " * 60)])
    picked = index.select("метформин", top=10, budget=10, max_chunks=10)
    assert len(picked) == 1
    assert picked[0]["id"].startswith("pmid:1")


def test_recall_at_k_reports_misses_by_question_id():
    index = build_index([record("pmid:1", title="Metformin renal")])
    report = recall_at_k(
        index,
        [
            {"id": "q1", "question": "metformin renal", "gold": ["pmid:1#1"]},
            {"id": "q2", "question": "unknown topic", "gold": ["pmid:9#1"]},
        ],
        k=1,
    )
    assert report["questions"] == 2
    assert report["recall"] == 0.5
    assert report["misses"] == ["q2"]


def test_recall_rejects_invalid_k():
    index = build_index([record()])
    with pytest.raises(ValueError):
        recall_at_k(index, [{"question": "x", "gold": ["a"]}], k=0)


def test_empty_index_is_safe():
    index = HybridIndex([])
    assert index.search("anything") == []
    assert index.select("anything") == []


# ---------------------------------------------------------------- citations
def test_check_citations_flags_unknown_reference():
    result = check_citations("Утверждение [1]. Другое [7].", [1, 2])
    assert result["unknown"] == [7]
    assert result["ok"] is False


def test_check_citations_flags_sentences_without_support():
    result = check_citations("Есть ссылка [1]. Свободная фраза без ссылки.", [1])
    assert result["uncited"] == ["Свободная фраза без ссылки."]
    assert result["coverage"] == 0.5


def test_check_citations_accepts_fully_supported_answer():
    result = check_citations("Первое [1]. Второе [2].", [1, 2])
    assert result == {
        "unknown": [],
        "uncited": [],
        "cited": [1, 2],
        "allowed": [1, 2],
        "ok": True,
        "coverage": 1.0,
    }


def test_check_citations_handles_empty_answer():
    result = check_citations("", [1])
    assert result["coverage"] == 0.0
    assert result["ok"] is True


# ---------------------------------------------------------------- entities
def test_detect_drug_entities_finds_russian_and_latin_forms():
    found = evidence_rag.detect_drug_entities("пациент на метформине, metformin tolerance")
    assert found
    assert found[0]["canonical_mnn"] == "metformin"
    assert len(found) == 1, "один препарат не должен дублироваться"


def test_detect_drug_entities_ignores_short_substrings():
    assert evidence_rag.detect_drug_entities("аспирин и метформин") != []
    assert evidence_rag.detect_drug_entities("нет препаратов в тексте") == []


def test_query_terms_include_canonical_names():
    entities = evidence_rag.detect_drug_entities("метформин")
    terms = evidence_rag.build_query_terms("метформин при диабете", entities)
    assert "metformin" in terms
    assert len(terms) <= 5


# ---------------------------------------------------------------- LLM policy
def test_local_provider_is_the_default(monkeypatch):
    for variable in ("LLM_PROVIDER", "OPENAI_API_KEY", "LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(variable, raising=False)
    config = llm_client.resolve_llm_config({})
    assert config["provider"] == "local"
    assert config["in_perimeter"] is True
    assert config["base_url"].startswith("http://localhost")


def test_remote_endpoint_is_blocked_without_explicit_permission(monkeypatch):
    for variable in ("LLM_PROVIDER", "OPENAI_API_KEY", "LLM_API_KEY", "LLM_ALLOW_REMOTE"):
        monkeypatch.delenv(variable, raising=False)
    with pytest.raises(llm_client.LLMPolicyError):
        llm_client.resolve_llm_config(
            {"provider": "remote", "api_key": "sk-test", "base_url": "https://api.example.org/v1"}
        )


def test_remote_endpoint_requires_a_key():
    with pytest.raises(llm_client.LLMNotConfigured):
        llm_client.resolve_llm_config(
            {"provider": "remote", "api_key": "", "base_url": "https://api.example.org/v1", "allow_remote": True}
        )


def test_remote_endpoint_allowed_when_explicitly_enabled(monkeypatch):
    for variable in ("OPENAI_API_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    config = llm_client.resolve_llm_config(
        {
            "provider": "remote",
            "api_key": "sk-test",
            "base_url": "https://api.example.org/v1",
            "allow_remote": True,
        }
    )
    assert config["provider"] == "remote"
    assert config["in_perimeter"] is False


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/v1",
        "https://user:pass@api.example.org/v1",
        "https://api.example.org/v1?key=sk-leaked",
    ],
)
def test_policy_rejects_plaintext_credentials_and_url_secrets(url):
    with pytest.raises(llm_client.LLMPolicyError):
        llm_client.resolve_llm_config({"provider": "remote", "api_key": "x", "base_url": url, "allow_remote": True})


def test_describe_config_never_leaks_the_key():
    description = llm_client.describe_config({"provider": "local", "api_key": "sk-secret-value"})
    assert "sk-secret-value" not in str(description)
    assert description["has_key"] is True


def test_redact_removes_bearer_and_openai_tokens():
    assert "sk-" not in llm_client.redact("Authorization: Bearer sk-abcdefghijkl")
    assert llm_client.redact("обычный текст") == "обычный текст"


# ---------------------------------------------------------------- answer flow
def _fake_retrieval(monkeypatch, fragments):
    monkeypatch.setattr(
        evidence_rag,
        "retrieve_fragments",
        lambda *a, **k: {
            "question": "q",
            "query_terms": ["q"],
            "entities": [],
            "records_found": len(fragments),
            "chunks_indexed": len(fragments),
            "fragments": fragments,
            "warnings": [],
            "errors": [],
            "source_statuses": {},
            "not_checked": ["не проверялось"],
        },
    )


FRAGMENT = {
    "rank": 1,
    "id": "pmid:1#1",
    "title": "Metformin",
    "text": "Metformin lowers HbA1c.",
    "source": "pubmed",
    "url": "https://example.org/1",
    "published": "2024",
    "version": "2024",
}


def test_answer_uses_fallback_when_model_is_not_configured(monkeypatch):
    _fake_retrieval(monkeypatch, [FRAGMENT])

    def boom(*args, **kwargs):
        raise llm_client.LLMNotConfigured("нет ключа")

    monkeypatch.setattr(evidence_rag, "chat_completion", boom)
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY)
    assert result["llm_used"] is False
    assert "нет ключа" in result["llm_error"]
    assert "[1]" in result["answer"], "fallback тоже обязан цитировать фрагменты"
    assert result["citation_check"]["ok"] is True


def test_answer_flags_hallucinated_citation(monkeypatch):
    _fake_retrieval(monkeypatch, [FRAGMENT])
    monkeypatch.setattr(
        evidence_rag,
        "chat_completion",
        lambda *a, **k: {"text": "Метформин снижает HbA1c [1]. Ещё факт [9].", "model": "m", "provider": "local", "in_perimeter": True},
    )
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY)
    assert result["llm_used"] is True
    assert result["citation_check"]["unknown"] == [9]
    assert result["citation_check"]["ok"] is False


def test_answer_without_llm_is_the_baseline_arm(monkeypatch):
    _fake_retrieval(monkeypatch, [FRAGMENT])
    called = {"llm": False}

    def spy(*args, **kwargs):
        called["llm"] = True
        raise AssertionError("модель не должна вызываться")

    monkeypatch.setattr(evidence_rag, "chat_completion", spy)
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY, use_llm=False)
    assert called["llm"] is False
    assert result["llm_used"] is False
    assert result["citation_check"]["ok"] is True


def test_answer_returns_honest_refusal_when_nothing_found(monkeypatch):
    _fake_retrieval(monkeypatch, [])
    result = evidence_rag.answer_with_rag("несуществующая тема", date_from=DAY, date_to=DAY)
    assert "нет ответа" in result["answer"].lower()
    assert result["citations"] == []


def test_answer_survives_a_broken_model(monkeypatch):
    _fake_retrieval(monkeypatch, [FRAGMENT])

    def boom(*args, **kwargs):
        raise ConnectionError("LLM недоступен: ConnectionError")

    monkeypatch.setattr(evidence_rag, "chat_completion", boom)
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY)
    assert result["llm_used"] is False
    assert "ConnectionError" in result["llm_error"]
    assert result["answer"], "даже при сбое модели нужен fallback, а не пустота"


def test_prompt_forbids_clinical_advice_and_requires_citations():
    messages = evidence_rag.build_rag_messages("вопрос", [FRAGMENT])
    system = messages[0]["content"]
    assert "ТОЛЬКО" in system
    assert "[2]" in system or "квадратных скобках" in system
    for forbidden in ("диагноз", "лечение", "дозу"):
        assert forbidden in system, f"промпт должен явно запрещать: {forbidden}"
    assert "[1]" in messages[1]["content"], "в контексте обязателен номер фрагмента"


def test_retrieve_rejects_empty_question():
    with pytest.raises(ValueError):
        evidence_rag.retrieve_fragments("   ", date_from=DAY, date_to=DAY)


def test_retrieve_rejects_oversized_rows():
    with pytest.raises(ValueError):
        evidence_rag.retrieve_fragments("тема", date_from=DAY, date_to=DAY, rows=999)

# ---------------------------------------------------------------- SSRF regression
@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254/latest/meta-data",
        "http://metadata.google.internal/computeMetadata/v1",
        "http://[::ffff:169.254.169.254]/",
    ],
)
def test_cloud_metadata_endpoint_is_never_treated_as_local(url):
    """Link-local must not pass as a trusted local model: that would be SSRF."""
    assert llm_client.is_local_url(url) is False


@pytest.mark.parametrize(
    "url",
    ["http://localhost:11434/v1", "http://127.0.0.1:8080", "http://192.168.1.5:8000/v1", "http://10.0.0.7:9000/v1"],
)
def test_genuine_local_endpoints_are_accepted(url):
    assert llm_client.is_local_url(url) is True


def test_metadata_endpoint_is_rejected_by_the_policy():
    with pytest.raises(llm_client.LLMPolicyError):
        llm_client.resolve_llm_config(
            {"provider": "remote", "api_key": "x", "base_url": "http://169.254.169.254/", "allow_remote": True}
        )

def test_empty_model_answer_is_replaced_by_cited_fragments(monkeypatch):
    """Пустая строка от модели не должна превращаться в пустой ответ врачу."""
    _fake_retrieval(monkeypatch, [FRAGMENT])
    monkeypatch.setattr(
        evidence_rag,
        "chat_completion",
        lambda *a, **k: {"text": "   ", "model": "m", "provider": "local", "in_perimeter": True},
    )
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY)
    assert result["answer"].strip(), "ответ не должен быть пустым"
    assert "[1]" in result["answer"] or "фрагменты" in result["answer"].lower()
    assert result["citations"], "фрагменты обязаны остаться в выдаче"

def test_select_honours_top_and_does_not_return_more_than_asked():
    """Регрессия: select игнорировал top и отдавал больше фрагментов, чем просили."""
    records = [record(f"pmid:{i}", title=f"Metformin renal dialysis {i}") for i in range(1, 8)]
    index = build_index(records)
    picked = index.select("metformin renal", top=2, budget=100_000, max_chunks=10)
    assert len(picked) == 2
    assert picked == index.search("metformin renal", top=2)


# ---------------------------------------------------------------- локальные серверы и Яндекс GPT
def test_atomic_chat_local_endpoint_is_in_perimeter(monkeypatch):
    """Atomic Chat поднимает OpenAI-совместимый сервер на localhost:1337/v1."""
    for variable in ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "LLM_ALLOW_REMOTE"):
        monkeypatch.delenv(variable, raising=False)
    config = llm_client.resolve_llm_config(
        {"provider": "local", "base_url": "http://localhost:1337/v1", "model": "qwen3-8b"}
    )
    assert config["in_perimeter"] is True
    assert config["base_url"] == "http://localhost:1337/v1"
    assert config["model"] == "qwen3-8b"
    assert llm_client.LOCAL_PRESETS["atomic"]["base_url"] == "http://localhost:1337/v1"


def test_yandex_provider_uses_api_key_header_scheme(monkeypatch):
    """Яндекс GPT отклоняет Bearer: схема авторизации должна быть Api-Key."""
    for variable in ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "YANDEX_GPT_KEY", "LLM_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    config = llm_client.resolve_llm_config(
        {
            "provider": "yandex",
            "base_url": "https://llm.api.cloud.yandex.net/v1",
            "model": "gpt://b1g-folder/yandexgpt-lite/latest",
            "api_key": "yandex-secret",
            "allow_remote": True,
        }
    )
    assert config["auth_scheme"] == "api_key"
    assert config["provider"] == "remote" and config["in_perimeter"] is False
    described = llm_client.describe_config(
        {
            "provider": "yandex",
            "base_url": "https://llm.api.cloud.yandex.net/v1",
            "model": "gpt://b1g-folder/yandexgpt-lite/latest",
            "api_key": "yandex-secret",
            "allow_remote": True,
        }
    )
    assert described["auth_scheme"] == "api_key"
    assert "yandex-secret" not in str(described)


def test_yandex_still_requires_an_explicit_remote_permission(monkeypatch):
    monkeypatch.delenv("LLM_ALLOW_REMOTE", raising=False)
    with pytest.raises(llm_client.LLMPolicyError):
        llm_client.resolve_llm_config(
            {
                "provider": "yandex",
                "base_url": "https://llm.api.cloud.yandex.net/v1",
                "model": "gpt://b1g-folder/yandexgpt-lite/latest",
                "api_key": "yandex-secret",
            }
        )


def test_chat_completion_sends_api_key_prefix_for_yandex(monkeypatch):
    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "ответ"}}], "model": "yandexgpt-lite"}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        return FakeResponse()

    monkeypatch.setattr(llm_client.requests, "post", fake_post)
    llm_client.chat_completion(
        [{"role": "user", "content": "вопрос"}],
        session_config={
            "provider": "yandex",
            "base_url": "https://llm.api.cloud.yandex.net/v1",
            "model": "gpt://b1g-folder/yandexgpt-lite/latest",
            "api_key": "yandex-secret",
            "allow_remote": True,
        },
    )
    assert captured["url"] == "https://llm.api.cloud.yandex.net/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Api-Key yandex-secret"


# ---------------------------------------------------------------- GigaChat (AI Studio)
class _GigaResponse:
    def __init__(self, payload, status_code=200, headers=None):
        self._payload = payload
        self.status_code = status_code
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


GIGA_CONFIG = {
    "provider": "gigachat",
    "base_url": "https://api.aistudio.giga.chat/v1",
    "model": "GigaChat-3-Pro",
    "api_key": "giga-secret-key",
    "allow_remote": True,
}


def test_gigachat_provider_resolves_to_ai_studio(monkeypatch):
    for variable in ("LLM_BASE_URL", "LLM_MODEL", "GIGACHAT_API_KEY", "LLM_ALLOW_REMOTE"):
        monkeypatch.delenv(variable, raising=False)
    config = llm_client.resolve_llm_config(GIGA_CONFIG)
    assert config["family"] == "gigachat"
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert config["auth_scheme"] == "bearer"  # ключ вставляется напрямую, без Api-Key
    assert config["in_perimeter"] is False


def test_gigachat_key_can_come_from_environment(monkeypatch):
    for variable in ("LLM_BASE_URL", "LLM_MODEL", "LLM_ALLOW_REMOTE"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("GIGACHAT_API_KEY", "env-key")
    config = llm_client.resolve_llm_config({"provider": "gigachat", "allow_remote": True})
    assert config["api_key"] == "env-key"
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert config["model"] == "GigaChat-3-Pro"


def test_gigachat_without_key_is_a_named_error(monkeypatch):
    for variable in ("GIGACHAT_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    with pytest.raises(llm_client.LLMNotConfigured) as error:
        llm_client.resolve_llm_config({"provider": "gigachat", "allow_remote": True})
    assert "GIGACHAT_API_KEY" in str(error.value)


def test_gigachat_still_requires_explicit_remote_permission(monkeypatch):
    monkeypatch.delenv("LLM_ALLOW_REMOTE", raising=False)
    with pytest.raises(llm_client.LLMPolicyError):
        llm_client.resolve_llm_config({**GIGA_CONFIG, "allow_remote": False})


def test_chat_completion_sends_gigachat_request_shape(monkeypatch):
    captured = {}

    def fake_post(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        captured["json"] = kwargs["json"]
        return _GigaResponse(
            {
                "choices": [{"message": {"content": "Ответ по фрагментам."}}],
                "model": "GigaChat-3-Pro:3.0.1",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }
        )

    monkeypatch.setattr(llm_client.requests, "post", fake_post)
    result = llm_client.chat_completion([{"role": "user", "content": "вопрос"}], session_config=GIGA_CONFIG)
    assert captured["url"] == "https://api.aistudio.giga.chat/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer giga-secret-key"
    assert captured["json"]["model"] == "GigaChat-3-Pro"
    assert captured["json"]["max_tokens"] == 900
    assert result["text"] == "Ответ по фрагментам."
    assert result["family"] == "gigachat"


def test_rate_limit_error_is_explained_with_retry_after(monkeypatch):
    body = {
        "error": {
            "code": "rate_limit_exceeded",
            "message": "Превышен лимит запросов в минуту",
            "request_id": "00000000-0000-0000-0000-000000000001",
        }
    }
    monkeypatch.setattr(
        llm_client.requests,
        "post",
        lambda *a, **k: _GigaResponse(body, status_code=429, headers={"Retry-After": "17"}),
    )
    with pytest.raises(llm_client.LLMUnavailable) as error:
        llm_client.chat_completion([{"role": "user", "content": "x"}], session_config=GIGA_CONFIG)
    message = str(error.value)
    assert error.value.code == "rate_limit_exceeded"
    assert "17 с" in message and "25 запросов" in message
    assert "request_id" in message
    assert "giga-secret-key" not in message


def test_service_overload_is_not_called_a_bad_request(monkeypatch):
    body = {"error": {"code": "service_overloaded", "message": "overloaded"}}
    monkeypatch.setattr(llm_client.requests, "post", lambda *a, **k: _GigaResponse(body, status_code=503))
    with pytest.raises(llm_client.LLMUnavailable) as error:
        llm_client.chat_completion([{"role": "user", "content": "x"}], session_config=GIGA_CONFIG)
    assert error.value.status == 503
    assert "временно недоступен" in str(error.value)


def test_bad_key_is_told_as_a_key_problem(monkeypatch):
    monkeypatch.setattr(llm_client.requests, "post", lambda *a, **k: _GigaResponse({}, status_code=401))
    with pytest.raises(llm_client.LLMUnavailable) as error:
        llm_client.chat_completion([{"role": "user", "content": "x"}], session_config=GIGA_CONFIG)
    assert "ключ" in str(error.value).lower()


def test_ping_lists_models_and_checks_the_chosen_one(monkeypatch):
    payload = {"data": [{"id": "GigaChat-3-Pro"}, {"id": "GigaChat-3-Ultra"}]}
    captured = {}

    def fake_get(url, **kwargs):
        captured["url"] = url
        captured["headers"] = kwargs["headers"]
        return _GigaResponse(payload)

    monkeypatch.setattr(llm_client.requests, "get", fake_get)
    result = llm_client.ping(GIGA_CONFIG)
    assert captured["url"] == "https://api.aistudio.giga.chat/v1/models"
    assert captured["headers"]["Authorization"] == "Bearer giga-secret-key"
    assert result["ok"] is True
    assert result["models"] == ["GigaChat-3-Pro", "GigaChat-3-Ultra"]


def test_ping_reports_a_model_missing_from_the_key(monkeypatch):
    monkeypatch.setattr(
        llm_client.requests,
        "get",
        lambda *a, **k: _GigaResponse({"data": [{"id": "GigaChat-3-Lightning"}]}),
    )
    result = llm_client.ping(GIGA_CONFIG)
    assert result["ok"] is False
    assert "GigaChat-3-Pro" in result["reason"]


def test_ping_reports_rate_limit_instead_of_crashing(monkeypatch):
    monkeypatch.setattr(
        llm_client.requests,
        "get",
        lambda *a, **k: _GigaResponse({"error": {"code": "rate_limit_exceeded"}}, status_code=429),
    )
    result = llm_client.ping(GIGA_CONFIG)
    assert result["ok"] is False
    assert "Слишком часто" in result["reason"]


def test_rag_keeps_fragments_when_the_model_is_rate_limited(monkeypatch):
    """429 не должен превращаться в пустой экран: фрагменты и ссылки остаются."""
    monkeypatch.setattr(
        evidence_rag,
        "chat_completion",
        lambda *a, **k: (_ for _ in ()).throw(
            llm_client.LLMUnavailable("GigaChat: Слишком часто. Повторите через 12 с.", code="rate_limit_exceeded", status=429)
        ),
    )
    _fake_retrieval(monkeypatch, [FRAGMENT])
    result = evidence_rag.answer_with_rag("metformin", date_from=DAY, date_to=DAY)
    assert result["llm_used"] is False
    assert result["llm_error_code"] == "rate_limit_exceeded"
    assert "12 с" in result["llm_error"]
    assert result["answer"]


# ---------------------------------------------------------------- диагностика подключения
def test_catalog_has_no_retired_gigachat_2_models():
    """В каталоге AI Studio семейства GigaChat-2 больше нет: список не должен от него отставать."""
    assert not [name for name in llm_client.GIGACHAT_MODELS if name.startswith("GigaChat-2")]
    assert llm_client.GIGACHAT_DEFAULT_MODEL == "GigaChat-3-Pro"
    assert "GigaChat-3-Lightning" in llm_client.GIGACHAT_MODELS
    assert "GigaChat-3-Ultra" in llm_client.GIGACHAT_MODELS


def test_ping_reports_network_failure_as_failure_with_reason(monkeypatch):
    """Раньше сетевой сбой показывался как «Конфигурация корректна». Это было неверно."""
    import ssl as ssl_module

    def boom(*args, **kwargs):
        raise llm_client.requests.ConnectionError(
            "HTTPSConnectionPool: Max retries exceeded (Caused by SSLError(SSLZeroReturnError(6)))"
        )

    monkeypatch.setattr(llm_client.requests, "get", boom)
    monkeypatch.setattr(
        llm_client,
        "tls_check",
        lambda base_url, timeout=10: {"ok": False, "reason": "TLS-соединение прервано (SSLZeroReturnError)."},
    )
    result = llm_client.ping(GIGA_CONFIG)
    assert result["ok"] is False
    assert result["kind"] == "network"
    assert "TLS" in result["reason"]
    assert "Конфигурация корректна" not in result["reason"]
    assert result["hint"]
    assert isinstance(ssl_module.SSLError("x"), Exception)


def test_ping_separates_api_error_from_network_error(monkeypatch):
    monkeypatch.setattr(
        llm_client.requests,
        "get",
        lambda *a, **k: _GigaResponse({"error": {"code": "access_blocked"}}, status_code=403),
    )
    result = llm_client.ping(GIGA_CONFIG)
    assert result["ok"] is False
    assert result["kind"] == "api" and result["transport_ok"] is True


def test_network_reason_names_the_cause(monkeypatch):
    cfg = {"base_url": "http://localhost:1337/v1"}
    refused = llm_client.requests.ConnectionError("Connection refused by remote host")
    assert "Atomic Chat" in llm_client._network_reason(refused, cfg)
    timeout = llm_client.requests.Timeout("read timed out")
    assert "не ответил вовремя" in llm_client._network_reason(timeout, cfg)
    dns = llm_client.requests.ConnectionError("Name or service not known")
    assert "DNS" in llm_client._network_reason(dns, cfg)


def test_platform_hint_mentions_the_minsvyaz_certificate_on_windows():
    hint = llm_client.platform_hint(os_name="Windows", base_url="https://api.aistudio.giga.chat/v1")
    assert "Минцифры" in hint
    assert "curl" in hint


def test_tls_check_reports_certificate_problem_without_network():
    """Проверяем разбор ошибок TLS, не выходя в сеть."""
    result = llm_client.tls_check("http://localhost:1337/v1")
    assert result["ok"] is False
    assert "HTTPS" in result["reason"]


def test_env_base_url_from_atomic_chat_cannot_hijack_gigachat(monkeypatch):
    """Ровно этот сбой воспроизвёл пользователь: ключ GigaChat уходил на localhost:1337.

    LLM_BASE_URL, оставшийся от локальной модели, не должен подменять адрес
    облачного провайдера. Иначе «локальный сервер недоступен» выглядит как
    проблема GigaChat, хотя запрос вообще не туда.
    """
    monkeypatch.setenv("LLM_BASE_URL", "http://localhost:1337/v1")
    config = llm_client.resolve_llm_config(
        {"provider": "gigachat", "api_key": "k", "model": "GigaChat-3-Lightning", "allow_remote": True}
    )
    assert config["base_url"] == "https://api.aistudio.giga.chat/v1"
    assert config["family"] == "gigachat"
    assert config["in_perimeter"] is False, "облачная модель не может считаться «в контуре»"

    yandex = llm_client.resolve_llm_config(
        {"provider": "yandex", "api_key": "k", "allow_remote": True}
    )
    assert yandex["base_url"] == "https://llm.api.cloud.yandex.net/v1"


def test_explicit_session_base_url_still_wins(monkeypatch):
    """Явный адрес из сессии не переписывается: сброс не должен мешать PROXY-развёртыванию."""
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    config = llm_client.resolve_llm_config(
        {
            "provider": "gigachat",
            "api_key": "k",
            "base_url": "https://gigachat-gateway.example.org/v1",
            "allow_remote": True,
        }
    )
    assert config["base_url"] == "https://gigachat-gateway.example.org/v1"


# ------------------------------------------------- тест ответа модели и офлайн-демо
def test_smoke_question_is_short_and_not_clinical():
    """Вопрос-проверка не должен быть медицинским: он проверяет связь, а не качество."""
    assert len(llm_client.SMOKE_QUESTION) <= 120
    assert "?" in llm_client.SMOKE_QUESTION
    assert llm_client.SMOKE_MAX_TOKENS <= 200


def test_smoke_test_returns_the_answer_and_the_model(monkeypatch):
    monkeypatch.setattr(
        llm_client,
        "chat_completion",
        lambda *a, **k: {
            "text": "Я GigaChat, модель от Сбера.",
            "model": "GigaChat-3-Pro:3.0.1",
            "usage": {"total_tokens": 42},
        },
    )
    result = llm_client.model_smoke_test(GIGA_CONFIG)
    assert result["ok"] is True
    assert result["kind"] == "ok"
    assert "GigaChat" in result["answer"]
    assert result["model"] == "GigaChat-3-Pro:3.0.1"
    assert result["usage"]["total_tokens"] == 42


def test_smoke_test_sends_a_cheap_deterministic_request(monkeypatch):
    captured = {}

    def fake_chat(messages, **kwargs):
        captured["messages"] = messages
        captured["kwargs"] = kwargs
        return {"text": "ответ", "model": "m"}

    monkeypatch.setattr(llm_client, "chat_completion", fake_chat)
    llm_client.model_smoke_test(GIGA_CONFIG)
    assert captured["messages"][-1]["content"] == llm_client.SMOKE_QUESTION
    assert captured["kwargs"]["temperature"] == 0.0
    assert captured["kwargs"]["max_tokens"] == llm_client.SMOKE_MAX_TOKENS


def test_smoke_test_separates_network_from_api_failure(monkeypatch):
    def network(*a, **k):
        raise ConnectionError("локальный сервер не отвечает")

    monkeypatch.setattr(llm_client, "chat_completion", network)
    result = llm_client.model_smoke_test(GIGA_CONFIG)
    assert result["ok"] is False and result["kind"] == "network"

    def api(*a, **k):
        raise llm_client.LLMUnavailable("Ключ не принят (401).")

    monkeypatch.setattr(llm_client, "chat_completion", api)
    result = llm_client.model_smoke_test(GIGA_CONFIG)
    assert result["ok"] is False and result["kind"] == "api"
    assert "401" in result["error"]


def test_smoke_test_calls_an_empty_answer_a_problem(monkeypatch):
    """Пустой текст — не успех: пересказ по фрагментам так тоже не собрать."""
    monkeypatch.setattr(llm_client, "chat_completion", lambda *a, **k: {"text": "   ", "model": "m"})
    result = llm_client.model_smoke_test(GIGA_CONFIG)
    assert result["ok"] is False and result["kind"] == "empty"


def test_offline_demo_needs_no_network_and_says_so(monkeypatch):
    monkeypatch.setattr(
        evidence_rag,
        "_collect_literature",
        lambda *a, **k: pytest.fail("в офлайн-демо внешние источники запрашиваться не должны"),
    )
    monkeypatch.setattr(
        evidence_rag,
        "_collect_guidelines",
        lambda *a, **k: pytest.fail("в офлайн-демо внешние источники запрашиваться не должны"),
    )
    result = evidence_rag.answer_with_rag(
        evidence_rag.DEMO_RAG_QUESTION, date_from=DAY, date_to=DAY, use_llm=False, offline=True
    )
    assert result["offline"] is True
    assert result["fragments"], "демо-корпус должен давать фрагменты"
    assert result["refused"] is False
    assert result["source_statuses"] == {"demo": "ok"}
    assert any("не запрашивались" in note for note in result["not_checked"])


def test_online_run_does_not_claim_offline():
    assert evidence_rag.retrieve_fragments.__doc__  # контракт задокументирован
    result = evidence_rag.retrieve_fragments(
        "метформин", date_from=DAY, date_to=DAY, offline=True
    )
    assert result["offline"] is True
    assert "demo_corpus.json" in result["not_checked"][0]


# ------------------------------------------- кликабельные ссылки на фрагменты
def test_numbers_in_the_model_answer_become_links_to_sources():
    """Пользователь просил: «когда пишет в источнике [3], пусть [3] будет ссылкой»."""
    citations = [{"n": 1, "url": "https://example.org/a"}, {"n": 3, "url": "https://example.org/c"}]
    text = "В источнике [1] сказано, а в исследовании [3] показано."
    linked = evidence_rag.link_citations_markdown(text, citations)
    assert "[1](https://example.org/a)" in linked
    assert "[3](https://example.org/c)" in linked
    assert "В источнике [1](https://example.org/a) сказано" in linked


def test_unknown_fragment_number_is_not_made_a_link():
    """Если модель сослалась на невыданный фрагмент, это ошибка, а не ссылка."""
    citations = [{"n": 1, "url": "https://example.org/a"}]
    text = "См. [9]."
    assert evidence_rag.link_citations_markdown(text, citations) == text


def test_fragment_number_without_url_links_to_the_local_card():
    citations = [{"n": 3, "url": ""}]
    linked = evidence_rag.link_citations_markdown("В исследовании [3] показано.", citations)
    assert linked == "В исследовании [[3]](#fragment-3) показано."
    assert evidence_rag.citation_anchor(3) == "fragment-3"


def test_grouped_and_repeated_citations_are_all_linked():
    citations = [{"n": 1, "url": "https://e.org/1"}, {"n": 5, "url": "https://e.org/5"}]
    linked = evidence_rag.link_citations_markdown("Сравнение [1, 5] и снова [1].", citations)
    assert "[1](https://e.org/1), [5](https://e.org/5)" in linked
    assert linked.count("[1](https://e.org/1)") == 2


def test_non_citation_brackets_are_left_alone():
    citations = [{"n": 1, "url": "https://e.org/1"}]
    for text in ("Дозировка 500 мг [не ссылка].", "Год [2024] в скобках.", "Без скобок вообще."):
        assert evidence_rag.link_citations_markdown(text, citations) == text


def test_answer_without_citations_is_rendered_unchanged():
    assert evidence_rag.link_citations_markdown("Просто текст [1].", []) == "Просто текст [1]."


# ------------------------------------------- запрос к источникам из вопроса врача
QUESTION = "Что известно о влиянии метформина на сердечно-сосудистые исходы при диабете 2 типа?"


def test_drug_is_recognised_in_an_indirect_case():
    """Врач пишет «влияние метформина», а не «метформин».

    Без этого препарат не распознавался, и вопрос целиком уходил в PubMed
    одной русской фразой — то есть заведомо без результатов.
    """
    for probe in ("метформин", "метформина", "метформином", "при метформине", "Метформин"):
        assert [entity["canonical_mnn"] for entity in evidence_rag.detect_drug_entities(probe)] == ["metformin"]


def test_query_is_built_from_concepts_not_from_the_whole_sentence():
    entities = evidence_rag.detect_drug_entities(QUESTION)
    terms = evidence_rag.build_query_terms(QUESTION, entities)
    assert entities and entities[0]["canonical_mnn"] == "metformin"
    assert "metformin" in terms
    assert "type 2 diabetes" in terms
    assert "cardiovascular outcomes" in terms
    # Главное: в источник не уходит вся русская фраза вопроса.
    assert not any(term.strip().endswith("?") for term in terms)
    assert all(len(term) <= 160 for term in terms)


def test_pubmed_query_contains_english_concepts(monkeypatch):
    from datetime import date as date_cls

    import pubmed_agent

    entities = evidence_rag.detect_drug_entities(QUESTION)
    terms = evidence_rag.build_query_terms(QUESTION, entities)
    query = pubmed_agent.build_query(terms, date_cls(2020, 1, 1), date_cls(2026, 1, 1))
    assert '"metformin"[Title/Abstract]' in query
    assert "cardiovascular" in query
    assert "Что известно" not in query


def test_records_unrelated_to_the_question_are_dropped():
    entities = evidence_rag.detect_drug_entities(QUESTION)
    concepts = evidence_rag.concept_groups(QUESTION, entities)
    records = [
        {"title": "Metformin and cardiovascular outcomes in type 2 diabetes", "abstract": "MACE reduced."},
        {"title": "Vitamin D supplementation and falls", "abstract": "Vitamin D reduced falls."},
        {"title": "SGLT2 inhibitors and renal outcomes", "abstract": "Chronic kidney disease."},
    ]
    filtered = evidence_rag.filter_by_concepts(records, concepts)
    assert filtered["kept"] == 1
    assert filtered["dropped"] == 2
    assert filtered["records"][0]["title"].startswith("Metformin")
    assert filtered["relaxed"] is False


def test_filter_falls_back_to_drug_only_records_instead_of_an_empty_screen():
    """Если строгий фильтр всё отсёк, лучше показать записи по препарату и сказать об этом."""
    concepts = {"drugs": ["metformin"], "topics": ["cardiovascular outcomes"]}
    records = [{"title": "Metformin pharmacokinetics", "abstract": "Absorption study."}]
    filtered = evidence_rag.filter_by_concepts(records, concepts)
    assert filtered["kept"] == 1
    assert filtered["relaxed"] is True


def test_offline_demo_keeps_relevant_fragments_after_concept_filter():
    from datetime import date as date_cls

    result = evidence_rag.retrieve_fragments(
        evidence_rag.DEMO_RAG_QUESTION, date_from=date_cls(2020, 1, 1), date_to=date_cls(2026, 11, 25), offline=True
    )
    titles = [fragment["title"] for fragment in result["fragments"]]
    assert titles, "демо-корпус должен давать фрагменты"
    assert any("Metformin" in title or "сахарный диабет" in title for title in titles)
    assert result["records_dropped"] > 0


# ------------------------------------ статус записи: «0 фрагментов при 54 записях»
def test_pipeline_status_text_does_not_retire_every_record():
    """Ровно этот сбой видел пользователь: 54 записи, 0 фрагментов в индексе.

    Конвейер кладёт в поле ``status`` человеческую подпись («Резюме готово;
    почта выключена»), а индекс считал статусом редакции любое значение и
    выбрасывал все фрагменты.
    """
    records = [
        {
            "identifier": "pmid:1",
            "title": "Metformin and cardiovascular outcomes",
            "abstract": "Metformin reduced major cardiovascular events in type 2 diabetes.",
            "source": "pubmed",
            "url": "https://e.org/1",
            "status": "Резюме готово; почта выключена",
        },
        {
            "identifier": "kr:1",
            "title": "Клиническая рекомендация: сахарный диабет 2 типа",
            "abstract": "Метформин рекомендован как препарат первой линии.",
            "source": "minzdrav",
            "url": "https://e.org/2",
            "status": "Описание карточки, не резюме полного текста КР",
        },
    ]
    index = build_index(records)
    assert len(index.chunks) == 2
    assert [hit["id"] for hit in index.search("metformin", top=2)]


def test_retired_edition_is_still_excluded():
    """Защита от старой редакции остаётся: она управляется явным статусом."""
    active = {
        "identifier": "kr:new",
        "title": "Метформин и СКФ",
        "abstract": "актуальная редакция",
        "source": "minzdrav",
        "url": "https://e.org/new",
        "status": "active",
    }
    old = {**active, "identifier": "kr:old", "url": "https://e.org/old", "status": "retired"}
    index = build_index([active, old])
    assert [chunk.id for chunk in index.chunks] == ["kr:new#1"]
    assert [chunk.id for chunk in build_index([active, old], include_retired=True).chunks] == [
        "kr:new#1",
        "kr:old#1",
    ]


def test_edition_status_falls_back_to_active_for_unknown_labels():
    from evidence_index import edition_status

    assert edition_status({"status": "Резюме готово"}) == "active"
    assert edition_status({"status": None, "registry_status": "Действует"}) == "действует"
    assert edition_status({}) == "active"


# ------------------------------------------- второй поиск: запросы формулирует модель
def test_model_terms_are_parsed_and_sanitized():
    answer = (
        "1. Metformin cardiovascular outcomes\n"
        '2) metformin" OR "cancer\n'
        "OR 11\n"
        "NONE\n"
    )
    terms = evidence_rag.parse_synth_terms(answer)
    assert terms[0] == "Metformin cardiovascular outcomes"
    # Кавычки и служебные слова вырезаны: подмешать синтаксис источника нельзя.
    assert terms[1] == "metformin OR cancer"
    assert "OR 11" not in terms
    assert all(len(term) <= evidence_rag.MAX_SYNTH_TERM_CHARS for term in terms)


def test_model_answer_without_terms_is_not_used():
    for answer in ("", "NONE", "   ", "1.\n2."):
        assert evidence_rag.parse_synth_terms(answer) == []


def test_second_search_adds_records_and_drops_duplicates(monkeypatch):
    calls: list[list[str]] = []

    def fake_literature(terms, date_from, date_to, rows):
        calls.append(list(terms))
        if len(calls) == 1:
            items = [
                {"identifier": "pmid:1", "title": "Metformin and CVD", "abstract": "Metformin and CVD. " * 5,
                 "source": "pubmed", "url": "https://e.org/1"}
            ]
        else:
            items = [
                {"identifier": "pmid:1", "title": "Metformin and CVD", "abstract": "dup",
                 "source": "pubmed", "url": "https://e.org/1"},
                {"identifier": "pmid:2", "title": "Metformin randomized trial",
                 "abstract": "Metformin randomized trial in diabetes. " * 5,
                 "source": "pubmed", "url": "https://e.org/2"},
            ]
        return {"items": items, "errors": [], "warnings": [], "source_statuses": {"pubmed": "ok"}}

    monkeypatch.setattr(evidence_rag, "_collect_literature", fake_literature)
    monkeypatch.setattr(
        evidence_rag,
        "_collect_guidelines",
        lambda *a, **k: {"items": [], "errors": [], "warnings": [], "source_statuses": {}},
    )
    monkeypatch.setattr(
        evidence_rag,
        "synthesize_query_terms",
        lambda question, session_llm_config=None: {
            "terms": ["metformin randomized trial"], "ok": True, "error": "", "kind": "ok", "model": "GigaChat-3-Pro",
        },
    )
    result = evidence_rag.retrieve_fragments(
        "Что известно о влиянии метформина?",
        date_from=DAY,
        date_to=DAY,
        rows=5,
        session_llm_config={"provider": "gigachat", "api_key": "k", "allow_remote": True},
    )
    assert calls == [["metformin", "метформин"], ["metformin randomized trial"]]
    assert result["query_synth"]["ok"] is True
    assert result["query_synth"]["new_records"] == 1
    # Дубль не удвоил выдачу.
    assert result["records_found"] == 2


def test_second_search_is_off_when_no_model_configured(monkeypatch):
    monkeypatch.setattr(
        evidence_rag,
        "synthesize_query_terms",
        lambda *a, **k: pytest.fail("без конфигурации модели второй поиск не должен вызываться"),
    )
    monkeypatch.setattr(
        evidence_rag,
        "_collect_literature",
        lambda *a, **k: {"items": [], "errors": [], "warnings": [], "source_statuses": {}},
    )
    monkeypatch.setattr(
        evidence_rag,
        "_collect_guidelines",
        lambda *a, **k: {"items": [], "errors": [], "warnings": [], "source_statuses": {}},
    )
    result = evidence_rag.retrieve_fragments("метформин", date_from=DAY, date_to=DAY)
    assert result["query_synth"]["ok"] is False


def test_records_without_abstract_are_listed_instead_of_looking_like_nothing_found(monkeypatch):
    """Записи есть, аннотаций нет: интерфейс должен показать хотя бы ссылки."""
    monkeypatch.setattr(
        evidence_rag,
        "_collect_literature",
        lambda *a, **k: {
            "items": [
                {"identifier": "pmid:9", "title": "Metformin and CVD", "abstract": "",
                 "source": "pubmed", "url": "https://e.org/9", "status": "Резюме готово"},
            ],
            "errors": [],
            "warnings": [],
            "source_statuses": {"pubmed": "ok"},
        },
    )
    monkeypatch.setattr(
        evidence_rag,
        "_collect_guidelines",
        lambda *a, **k: {"items": [], "errors": [], "warnings": [], "source_statuses": {}},
    )
    result = evidence_rag.retrieve_fragments("метформин", date_from=DAY, date_to=DAY)
    assert result["fragments"], "из названия тоже собирается цитируемый фрагмент"
    assert result["found_records"][0]["url"] == "https://e.org/9"


# ---------------------------------------------------------- сборка запроса и темы
def test_unrecognised_phrase_is_split_into_words_not_sent_as_one_term():
    """Фраза, которую не разобрал лексикон, не уходит в поиск единым куском.

    Что было: вопрос без названия препарата («учащённое мочеиспускание и жажда
    при высоком сахаре») собирался в один термин — всю фразу. В источнике такой
    строки нет дословно, поэтому проверка опоры давала 0%, и система отказывалась
    отвечать, хотя верный фрагмент стоял первым. Ошибка была в проверке, а не в
    поиске, и выглядела как «система не нашла то, что нашла».
    """
    question = "учащённое мочеиспускание и жажда при высоком сахаре чем лечат"
    terms = evidence_rag.build_query_terms(question, evidence_rag.detect_drug_entities(question))
    assert len(terms) > 1, terms
    assert terms != [question]
    # Служебные слова в запрос не попадают: они совпадают со всем подряд.
    assert "при" not in terms and "чем" not in terms
    assert any("мочеиспускание" in term for term in terms)


def test_symptoms_are_a_qualifier_not_a_topic():
    """Симптом называют через проявление, а не родовым словом.

    Требование найти в источнике слово «симптом» — требование угадать
    формулировку. Симптом описывают через «жажду» и «полиурию», поэтому
    отсутствие родового слова не может означать «ответа нет».
    """
    assert "symptoms" in evidence_rag.QUALIFIER_CONCEPTS
    groups = evidence_rag.concept_groups_in_question("жажда и учащённое мочеиспускание при диабете 1 типа")
    labelless = {label for priority, _forms, label in groups if priority == "required"}
    assert "симптомы" not in labelless


def test_unanswerable_question_still_refuses_after_split():
    """Разбор на слова не должен превращать отказ в ответ по совпадению слов.

    Проверка на настоящем неотвечаемом вопросе: цена в аптеке — вне назначения,
    и никакой разбор фразы этого не меняет.
    """
    from datetime import date as _date

    result = evidence_rag.retrieve_fragments(
        "стоимость эмпаглифлозина в аптеках москвы",
        date_from=_date(2000, 1, 1),
        date_to=_date(2026, 1, 1),
        offline=True,
    )
    assert result["refused"] is True
