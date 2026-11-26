"""Simple evidence-grounded RAG assistant.

Retrieves evidence from existing project sources, builds a cited context,
and optionally asks an OpenAI-compatible LLM to synthesize a navigation answer.
The assistant must not give clinical advice.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from drug_entity import CURATED_DRUGS, resolve_drug_entity
from evidence_navigator import not_checked_summary, search_evidence
from llm_client import LLMNotConfigured, chat_completion
from mcp_service import search_guideline_mentions


def detect_drug_entities(question: str, limit: int = 3) -> list[dict[str, Any]]:
    q = str(question or "").casefold().replace("ё", "е")
    found = []
    seen = set()
    for entry in CURATED_DRUGS:
        names = [entry.get("mnn", ""), entry.get("mnn_ru", ""), *entry.get("synonyms", [])]
        for name in names:
            n = str(name).casefold().replace("ё", "е").strip()
            if len(n) < 4:
                continue
            if re.search(rf"(?<!\w){re.escape(n)}(?!\w)", q, flags=re.UNICODE):
                mnn = entry.get("mnn")
                if mnn and mnn not in seen:
                    seen.add(mnn)
                    found.append(resolve_drug_entity(mnn))
                break
        if len(found) >= limit:
            break
    return found


def _context_item(item: dict[str, Any], idx: int) -> dict[str, Any]:
    snippet = str(item.get("summary") or item.get("abstract") or item.get("fragment") or "").strip()
    snippet = re.sub(r"\s+", " ", snippet)[:600]
    return {
        "n": idx,
        "title": str(item.get("title") or "Без названия"),
        "url": str(item.get("url") or ""),
        "source": str(item.get("source") or ""),
        "published": str(item.get("published") or ""),
        "snippet": snippet,
        "matched_terms": item.get("matched_terms") or item.get("matched_query_terms") or [],
        "provenance": item.get("provenance") or item.get("provenance_notice") or "",
    }


def retrieve_evidence(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 6,
) -> dict[str, Any]:
    question = str(question or "").strip()
    if not question:
        raise ValueError("Введите вопрос.")
    entities = detect_drug_entities(question)
    query_terms = [question[:120]]
    for ent in entities:
        for t in [ent.get("canonical_mnn"), ent.get("canonical_mnn_ru")]:
            if t and t not in query_terms:
                query_terms.append(t)
    query_terms = query_terms[:4]

    warnings: list[str] = []
    errors: list[str] = []
    context_items: list[dict[str, Any]] = []

    try:
        lit = search_evidence(
            mode="literature",
            terms=query_terms,
            sources=["pubmed", "europepmc", "openalex", "crossref"],
            date_from=date_from,
            date_to=date_to,
            rows=rows,
        )
        for item in lit.items[:rows]:
            context_items.append(item)
        warnings.extend([w.get("message", "") for w in lit.warnings if w.get("message")])
        errors.extend([e.get("message", "") for e in lit.errors if e.get("message")])
    except Exception as exc:
        errors.append(f"Литературный поиск не выполнен: {type(exc).__name__}")

    try:
        g = search_guideline_mentions(query=query_terms[:3], rows=min(rows, 8), date_from=date_from.isoformat(), date_to=date_to.isoformat())
        for item in g.get("items", [])[:min(rows, 8)]:
            context_items.append(item)
        warnings.extend([w.get("message", "") for w in g.get("warnings", []) if w.get("message")])
        errors.extend([e.get("message", "") for e in g.get("errors", []) if e.get("message")])
    except Exception as exc:
        errors.append(f"Поиск по КР не выполнен: {type(exc).__name__}")

    # deduplicate by url/identifier/title
    seen = set()
    deduped = []
    for item in context_items:
        key = str(item.get("url") or item.get("identifier") or item.get("title") or "").strip().lower()
        if not key or key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    deduped = deduped[:12]

    citations = [_context_item(item, i + 1) for i, item in enumerate(deduped)]
    return {
        "question": question,
        "query_terms": query_terms,
        "entities": entities,
        "citations": citations,
        "warnings": [w for w in warnings if w][:8],
        "errors": [e for e in errors if e][:8],
        "not_checked": not_checked_summary(mode="literature", selected_sources=["pubmed", "europepmc", "openalex", "crossref", "minzdrav"], query_terms=query_terms),
    }


def build_rag_messages(question: str, citations: list[dict[str, Any]]) -> list[dict[str, str]]:
    context_lines = []
    for c in citations:
        context_lines.append(
            f"[{c['n']}] {c['title']}\nИсточник: {c['source']} | Дата: {c['published']}\nURL: {c['url']}\nФрагмент: {c['snippet']}"
        )
    context = "\n\n".join(context_lines) if context_lines else "Контекст не найден."
    system = (
        "Ты — навигационный помощник по медицинским источникам. "
        "Отвечай ТОЛЬКО на основе предоставленного контекста. "
        "Не давай клинических рекомендаций, не ставь диагнозы, не назначай лечение, не оценивай безопасность для конкретного пациента. "
        "Если данных недостаточно, прямо скажи, чего не хватает. "
        "Каждый факт подкрепляй ссылкой на источник в формате [n]. "
        "Отдельно укажи ограничения: что не проверялось. "
        "Отвечай по-русски, кратко и структурированно."
    )
    user = f"Вопрос: {question}\n\nКонтекст источников:\n{context}\n\nСформируй навигационный ответ: что найдено, где именно, какие ограничения."
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def answer_with_rag(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 6,
    session_llm_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    retrieved = retrieve_evidence(question, date_from=date_from, date_to=date_to, rows=rows)
    citations = retrieved["citations"]
    result: dict[str, Any] = {
        **retrieved,
        "llm_used": False,
        "answer": "",
        "llm_error": "",
    }
    if not citations:
        result["answer"] = "По предоставленным источникам релевантный контекст не найден. Уточните запрос, добавьте английский эквивалент/МНН или расширьте диапазон дат."
        return result

    try:
        messages = build_rag_messages(question, citations)
        llm = chat_completion(messages, session_config=session_llm_config, temperature=0.2, max_tokens=900)
        result["llm_used"] = True
        result["answer"] = llm["text"]
        result["model"] = llm.get("model", "")
        result["usage"] = llm.get("usage", {})
    except LLMNotConfigured as exc:
        result["llm_error"] = str(exc)
        result["answer"] = (
            "LLM не настроен, поэтому ниже показан только извлечённый контекст из источников. "
            "Вы можете использовать найденные цитаты как навигационную основу."
        )
    except Exception as exc:
        result["llm_error"] = f"Ошибка LLM: {type(exc).__name__}"
        result["answer"] = (
            "Не удалось получить ответ от LLM. Ниже показан извлечённый контекст из источников."
        )
    return result
