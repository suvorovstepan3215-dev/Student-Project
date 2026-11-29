"""Evidence-grounded RAG: retrieve -> rank -> cite -> verify.

Design rules (course requirements + our own safety model):
  * the LLM sees only fragments that survived retrieval and budget selection;
  * every sentence in the answer must carry [n], or it is flagged as unsupported;
  * citations are checked by code, not trusted from the model;
  * no clinical advice, no diagnosis, no dosing — navigation only;
  * default provider is local, so source text does not leave the perimeter.

`answer_with_rag` degrades honestly: without an LLM it returns the retrieved
fragments under the same citation contract, so the UI never shows a fake answer.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Sequence

from drug_entity import CURATED_DRUGS, resolve_drug_entity
from evidence_index import build_index, check_citations
from evidence_navigator import not_checked_summary, search_evidence
from llm_client import LLMNotConfigured, LLMPolicyError, chat_completion

MAX_CONTEXT_CHARS = 6000
MAX_CITED_FRAGMENTS = 8
MIN_FRAGMENT_CHARS = 40


def detect_drug_entities(question: str, limit: int = 3) -> list[dict[str, Any]]:
    """Find curated drug entities in free text (whole-word, ё-normalized)."""
    haystack = str(question or "").casefold().replace("ё", "е")
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in CURATED_DRUGS:
        names = [entry.get("mnn", ""), entry.get("mnn_ru", ""), *entry.get("synonyms", [])]
        for name in names:
            normalized = str(name).casefold().replace("ё", "е").strip()
            if len(normalized) < 4:
                continue
            if re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", haystack, flags=re.UNICODE):
                mnn = entry.get("mnn")
                if mnn and mnn not in seen:
                    seen.add(mnn)
                    found.append(resolve_drug_entity(mnn))
                break
        if len(found) >= limit:
            break
    return found


def build_query_terms(question: str, entities: Sequence[dict[str, Any]]) -> list[str]:
    """Turn a doctor's phrase into bounded search terms.

    A raw sentence makes a poor query: it carries filler words and rarely matches
    an indexed fragment. We keep the question (trimmed), add canonical drug names
    in both languages, and drop duplicates.
    """
    terms: list[str] = []
    cleaned = re.sub(r"\s+", " ", str(question or "")).strip()
    if cleaned:
        terms.append(cleaned[:160])
    for entity in entities:
        for value in (entity.get("canonical_mnn"), entity.get("canonical_mnn_ru")):
            text = str(value or "").strip()
            if text and text.casefold() not in {t.casefold() for t in terms}:
                terms.append(text)
    return terms[:5]


def _collect_literature(terms: list[str], date_from: date, date_to: date, rows: int) -> dict[str, Any]:
    """Literature layer. Never raises: a dead source must not kill the answer."""
    try:
        brief = search_evidence(
            mode="literature",
            terms=terms,
            sources=["pubmed", "europepmc", "openalex", "crossref"],
            date_from=date_from,
            date_to=date_to,
            rows=rows,
        )
    except Exception as exc:  # noqa: BLE001 - degrade, do not crash the UI
        return {"items": [], "errors": [f"Литературный поиск не выполнен: {type(exc).__name__}"], "warnings": []}
    return {
        "items": list(brief.items),
        "errors": [e.get("message", "") for e in brief.errors if e.get("message")],
        "warnings": [w.get("message", "") for w in brief.warnings if w.get("message")],
        "source_statuses": dict(brief.source_statuses),
    }


def _collect_guidelines(terms: list[str], date_from: date, date_to: date, rows: int) -> dict[str, Any]:
    """Guideline catalogue layer (metadata mentions only)."""
    try:
        from mcp_service import search_guideline_mentions  # local import: avoids import cycles

        found = search_guideline_mentions(
            query=terms[:3],
            rows=min(rows, 10),
            date_from=date_from.isoformat(),
            date_to=date_to.isoformat(),
        )
    except Exception as exc:  # noqa: BLE001
        return {"items": [], "errors": [f"Поиск по каталогу КР не выполнен: {type(exc).__name__}"], "warnings": []}
    return {
        "items": list(found.get("items", [])),
        "errors": [e.get("message", "") for e in found.get("errors", []) if e.get("message")],
        "warnings": [w.get("message", "") for w in found.get("warnings", []) if w.get("message")],
        "source_statuses": dict(found.get("source_statuses", {})),
    }


def retrieve_fragments(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 8,
    budget: int = MAX_CONTEXT_CHARS,
    search_runner: Any = None,
) -> dict[str, Any]:
    """Full retrieval stage: records -> chunks -> hybrid index -> selected fragments."""
    question = str(question or "").strip()
    if not question:
        raise ValueError("Введите вопрос.")
    if not 1 <= int(rows) <= 30:
        raise ValueError("Число результатов на источник должно быть от 1 до 30.")

    entities = detect_drug_entities(question)
    terms = build_query_terms(question, entities)

    literature = _collect_literature(terms, date_from, date_to, int(rows))
    guidelines = _collect_guidelines(terms, date_from, date_to, int(rows))
    records = [*literature["items"], *guidelines["items"]]

    index = build_index(records)
    selected = index.select(question, top=MAX_CITED_FRAGMENTS * 2, budget=budget)
    fragments = [f for f in selected if len(f["text"]) >= MIN_FRAGMENT_CHARS][:MAX_CITED_FRAGMENTS]
    if not fragments and selected:
        fragments = selected[:MAX_CITED_FRAGMENTS]

    errors = [*literature["errors"], *guidelines["errors"]]
    warnings = [*literature["warnings"], *guidelines["warnings"]]

    return {
        "question": question,
        "query_terms": terms,
        "entities": entities,
        "records_found": len(records),
        "chunks_indexed": len(index.chunks),
        "fragments": fragments,
        "warnings": [w for w in warnings if w][:8],
        "errors": [e for e in errors if e][:8],
        "source_statuses": {**literature.get("source_statuses", {}), **guidelines.get("source_statuses", {})},
        "not_checked": not_checked_summary(
            mode="literature",
            selected_sources=["pubmed", "europepmc", "openalex", "crossref", "minzdrav"],
            query_terms=terms,
        ),
    }


def build_rag_messages(question: str, fragments: Sequence[dict[str, Any]]) -> list[dict[str, str]]:
    """Prompt with an explicit citation contract and an explicit refusal path."""
    blocks = []
    for fragment in fragments:
        header = f"[{fragment['rank']}] {fragment['title']}"
        meta = " · ".join(
            part
            for part in (
                fragment.get("source") or "",
                fragment.get("published") or "",
                f"версия {fragment['version']}" if fragment.get("version") else "",
            )
            if part
        )
        blocks.append(f"{header}\n({meta})\n{fragment['text']}")
    context = "\n\n".join(blocks) if blocks else "Фрагменты не найдены."

    system = (
        "Ты — навигационный помощник по медицинским источникам для врача. "
        "Отвечай ТОЛЬКО по предоставленным фрагментам и не добавляй знания из своей памяти. "
        "После каждого утверждения ставь номер фрагмента в квадратных скобках, например [2]. "
        "Если во фрагментах нет ответа, напиши «во фрагментах нет» и укажи, чего не хватает. "
        "Запрещено: ставить диагноз, назначать лечение, подбирать дозу, оценивать безопасность "
        "для конкретного пациента. Ты показываешь, где и что написано, — решение принимает врач. "
        "Ответ: 3–6 предложений по-русски, затем строка «Ограничения:» с тем, что не проверялось."
    )
    user = (
        f"Вопрос врача: {question}\n\n"
        f"Фрагменты источников:\n{context}\n\n"
        "Сформулируй навигационный ответ: что найдено, в каком источнике, какие ограничения."
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def _fallback_answer(fragments: Sequence[dict[str, Any]]) -> str:
    """Deterministic, citation-correct answer used when no LLM is available."""
    if not fragments:
        return "Во фрагментах нет ответа: релевантные источники не найдены."
    lines = []
    for fragment in fragments:
        snippet = re.sub(r"\s+", " ", fragment["text"]).strip()
        if len(snippet) > 260:
            snippet = snippet[:257].rsplit(" ", 1)[0] + "…"
        lines.append(f"- {snippet} [{fragment['rank']}] — {fragment['title']} ({fragment.get('source') or 'источник'})")
    return (
        "LLM не используется, поэтому ниже — найденные фрагменты без пересказа. "
        "Каждый фрагмент процитирован и открывается по ссылке.\n" + "\n".join(lines)
    )


def answer_with_rag(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 8,
    session_llm_config: dict[str, Any] | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Retrieve, optionally generate, then verify citations — always return both."""
    retrieved = retrieve_fragments(question, date_from=date_from, date_to=date_to, rows=rows)
    fragments = retrieved["fragments"]
    result: dict[str, Any] = {
        **retrieved,
        "llm_used": False,
        "llm_error": "",
        "answer": "",
        "citations": [],
        "citation_check": {"unknown": [], "uncited": [], "ok": True, "coverage": 0.0},
    }

    if not fragments:
        result["answer"] = (
            "Во фрагментах нет ответа: по этому запросу релевантные источники не найдены. "
            "Уточните формулировку, добавьте МНН или английский эквивалент, расширьте диапазон дат."
        )
        return result

    if not use_llm:
        result["answer"] = _fallback_answer(fragments)
    else:
        try:
            llm = chat_completion(
                build_rag_messages(question, fragments),
                session_config=session_llm_config,
                temperature=0.1,
                max_tokens=900,
            )
            answer_text = str(llm.get("text") or "").strip()
            if not answer_text:
                # An empty completion is not an answer. Show the fragments instead of a blank screen.
                raise ValueError("модель вернула пустой ответ")
            result["llm_used"] = True
            result["answer"] = answer_text
            result["model"] = llm.get("model", "")
            result["provider"] = llm.get("provider", "")
            result["in_perimeter"] = llm.get("in_perimeter", False)
            result["usage"] = llm.get("usage", {})
        except LLMNotConfigured as exc:
            result["llm_error"] = str(exc)
            result["answer"] = _fallback_answer(fragments)
        except LLMPolicyError as exc:
            result["llm_error"] = str(exc)
            result["answer"] = _fallback_answer(fragments)
        except Exception as exc:  # noqa: BLE001 - network/shape errors degrade, never raise to UI
            result["llm_error"] = f"Модель недоступна: {type(exc).__name__}"
            result["answer"] = _fallback_answer(fragments)

    # Verification is independent of the model: it always runs.
    result["citation_check"] = check_citations(result["answer"], [f["rank"] for f in fragments])
    result["citations"] = [
        {
            "n": fragment["rank"],
            "id": fragment["id"],
            "title": fragment["title"],
            "url": fragment.get("url") or "",
            "source": fragment.get("source") or "",
            "published": fragment.get("published") or "",
            "version": fragment.get("version") or "",
            "snippet": fragment["text"][:400],
        }
        for fragment in fragments
    ]
    return result
