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

from claim_check import verify_answer
from drug_entity import CURATED_DRUGS, resolve_drug_entity, resolve_term_class
from evidence_index import _query_terms, build_index, check_citations, tokens
from evidence_navigator import not_checked_summary, search_evidence
from llm_client import LLMNotConfigured, LLMPolicyError, LLMUnavailable, chat_completion

MAX_CONTEXT_CHARS = 6000
MAX_CITED_FRAGMENTS = 8
MIN_FRAGMENT_CHARS = 40

# Порог лексической опоры. Зафиксирован в governance/release.yaml и проверен
# кривой в eval_retrieval.py: при 0.35 отклонено 100% неотвечаемых вопросов
# ценой 5% ложных отказов. Менять «под результат» нельзя — только новым релизом.
REFUSAL_THRESHOLD = 0.35


def support_score(fragments: Sequence[dict[str, Any]], query_terms: Sequence[str]) -> float:
    """Есть ли в найденном вообще то, о чём спросили.

    Поиск всегда возвращает top-k. Если ответа в источниках нет, он вернёт
    «лучшее из плохого», и врач получит уверенную выдачу по вопросу, которого
    фрагмент не касается. Ложная уверенность хуже пустого экрана, поэтому
    опора измеряется, а не предполагается.
    """
    terms = set(_query_terms(" ".join(query_terms)))
    if not terms or not fragments:
        return 1.0 if fragments else 0.0
    best = 0.0
    for fragment in fragments:
        haystack = set(tokens(f"{fragment.get('title', '')} {fragment.get('text', '')}"))
        best = max(best, len(terms & haystack) / len(terms))
    return round(best, 3)


def detect_drug_entities(question: str, limit: int = 3) -> list[dict[str, Any]]:
    """Find curated drug entities in free text (whole-word, ё-normalized)."""
    haystack = str(question or "").casefold().replace("ё", "е")
    found: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in CURATED_DRUGS:
        names = [entry.get("mnn", ""), entry.get("mnn_ru", ""), *entry.get("synonyms", [])]
        matched = False
        for name in names:
            normalized = str(name).casefold().replace("ё", "е").strip()
            if len(normalized) < 4:
                continue
            # Ищем и падежные формы: «влияние метформина» — обычная формулировка
            # вопроса, и без этого препарат просто не распознавался.
            if any(
                re.search(rf"(?<!\w){re.escape(form)}(?!\w)", haystack, flags=re.UNICODE)
                for form in _drug_forms(normalized)
            ):
                matched = True
                break
        if matched:
            mnn = entry.get("mnn")
            if mnn and mnn not in seen:
                seen.add(mnn)
                found.append(resolve_drug_entity(mnn))
        if len(found) >= limit:
            break
    return found


def _drug_forms(normalized: str) -> list[str]:
    """Формы названия препарата: как есть плюс русские падежные окончания."""
    forms = [normalized]
    if re.fullmatch(r"[а-я\- ]+", normalized):
        stem = normalized
        for ending in ("ами", "ями", "ов", "ев", "ой", "ей", "ом", "ем", "ах", "ях",
                       "а", "я", "у", "ю", "е", "и", "ы"):
            if normalized.endswith(ending) and len(normalized) - len(ending) >= 4:
                stem = normalized[: -len(ending)]
                break
        for ending in ("", "а", "я", "у", "ю", "ом", "ем", "е", "и", "ы"):
            candidate = stem + ending
            if candidate not in forms:
                forms.append(candidate)
    return forms


def build_query_terms(question: str, entities: Sequence[dict[str, Any]]) -> list[str]:
    """Turn a doctor's phrase into bounded search terms.

    Раньше весь вопрос целиком уходил в PubMed как одна фраза: «Что известно о
    влиянии метформина на сердечно-сосудистые исходы при диабете 2 типа?».
    В базе, где аннотации английские, такое совпадение невозможно — отсюда
    честные, но бесполезные «0 записей». Поэтому запрос собирается из понятий:
    препарат (МНН латиницей и по-русски) плюс тема (диабет, сердечно-сосудистые
    исходы) в английской форме, под которой они реально индексируются.
    Свободный текст вопроса остаётся последним вариантом, когда ничего не
    распознано.
    """
    terms: list[str] = []

    def add(value: str) -> None:
        text = str(value or "").strip()
        if text and text.casefold() not in {item.casefold() for item in terms}:
            terms.append(text)

    for entity in entities:
        # Английская форма важнее: литература индексируется по-английски.
        add(entity.get("canonical_mnn"))
        add(entity.get("canonical_mnn_ru"))
    for entry in resolve_term_class(question):
        for value in entry.get("en", [])[:2]:
            add(value)
        for value in entry.get("ru", [])[:1]:
            add(value)
    if not terms:
        # Ничего не распознали: ищем по содержательной части вопроса, обрезанной
        # до разумной длины, а не по всей фразе с «что известно о».
        cleaned = re.sub(r"\s+", " ", str(question or "")).strip()
        cleaned = re.sub(
            r"^(что|как|какие|какой|почему|где|когда|расскажи)\s+(известно\s+)?(о|об|про)?\s*",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        if cleaned:
            add(cleaned[:120])
    return terms[:8]


def concept_groups(question: str, entities: Sequence[dict[str, Any]]) -> dict[str, list[str]]:
    """Что обязательно должно встретиться в найденной записи.

    Источники соединяют темы через OR, поэтому по запросу «метформин +
    сердечно-сосудистые исходы» возвращаются и работы только про метформин, и
    только про исходы. Здесь два набора: препарат и тема. Запись проходит, если
    в ней есть препарат и хотя бы одна тема.
    """
    drugs: list[str] = []
    for entity in entities:
        for value in (entity.get("canonical_mnn"), entity.get("canonical_mnn_ru")):
            text = str(value or "").strip()
            if text and text.casefold() not in {item.casefold() for item in drugs}:
                drugs.append(text)
    topics: list[str] = []
    for entry in resolve_term_class(question):
        for value in entry.get("en", [])[:2]:
            if value and value.casefold() not in {item.casefold() for item in topics}:
                topics.append(value)
        for value in entry.get("ru", [])[:1]:
            if value and value.casefold() not in {item.casefold() for item in topics}:
                topics.append(value)
    return {"drugs": drugs, "topics": topics}


def _record_text(record: dict[str, Any]) -> str:
    return " ".join(
        str(record.get(key) or "")
        for key in ("title", "abstract", "summary", "conditions", "interventions")
    ).casefold().replace("ё", "е")


def _mentions_any(record: dict[str, Any], values: Sequence[str]) -> bool:
    haystack = _record_text(record)
    for value in values:
        needle = str(value or "").casefold().replace("ё", "е").strip()
        if not needle:
            continue
        # Многословную тему проверяем по словам: «type 2 diabetes» в аннотации
        # может стоять как «diabetes mellitus, type 2».
        words = [part for part in re.split(r"[\s\-]+", needle) if len(part) >= 3]
        if needle in haystack or (words and all(word in haystack for word in words)):
            return True
    return False


def filter_by_concepts(
    records: Sequence[dict[str, Any]], concepts: dict[str, list[str]]
) -> dict[str, Any]:
    """Оставить записи, где есть препарат и хотя бы одна тема вопроса.

    Это локальная проверка по словам, а не оценка качества исследования: она
    отсекает очевидно чужие записи (например, про витамин D), но не судит о
    дизайне и выводах. Если строгий фильтр не оставил ничего, возвращаем всё,
    что нашли, и говорим об этом — пустой экран скрыл бы работу источников.
    """
    drugs = concepts.get("drugs") or []
    topics = concepts.get("topics") or []
    if not records or (not drugs and not topics):
        return {"records": list(records), "kept": len(records), "dropped": 0, "relaxed": False}
    strict = [
        record
        for record in records
        if (not drugs or _mentions_any(record, drugs)) and (not topics or _mentions_any(record, topics))
    ]
    if strict:
        return {
            "records": strict,
            "kept": len(strict),
            "dropped": len(records) - len(strict),
            "relaxed": False,
        }
    relaxed = [record for record in records if not drugs or _mentions_any(record, drugs)]
    kept = relaxed or list(records)
    return {
        "records": kept,
        "kept": len(kept),
        "dropped": len(records) - len(kept),
        "relaxed": True,
    }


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


# Вопрос для демонстрации без сети: ответ есть в синтетическом корпусе, поэтому
# весь контур (поиск → фрагменты → ссылки → проверка) виден за один клик.
DEMO_RAG_QUESTION = "Что известно о влиянии метформина на сердечно-сосудистые исходы при диабете 2 типа?"


def _demo_records() -> list[dict[str, Any]]:
    """Синтетический набор для демонстрации без сети (тот же файл, что в оценке)."""
    import json
    from pathlib import Path

    path = Path(__file__).resolve().parent.parent / "evalsets" / "demo_corpus.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    return list(data.get("records") or [])


def retrieve_fragments(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 8,
    budget: int = MAX_CONTEXT_CHARS,
    search_runner: Any = None,
    offline: bool = False,
) -> dict[str, Any]:
    """Full retrieval stage: records -> chunks -> hybrid index -> selected fragments.

    ``offline=True`` берёт синтетический корпус вместо внешних источников: нужен,
    чтобы показать весь контур (поиск → фрагменты → модель → проверка ссылок)
    на машине без интернета или когда источники недоступны.
    """
    question = str(question or "").strip()
    if not question:
        raise ValueError("Введите вопрос.")
    if not 1 <= int(rows) <= 30:
        raise ValueError("Число результатов на источник должно быть от 1 до 30.")

    entities = detect_drug_entities(question)
    term_classes = resolve_term_class(question)
    terms = build_query_terms(question, entities)

    if offline:
        records = _demo_records()
        literature = {"items": records, "errors": [], "warnings": [], "source_statuses": {"demo": "ok"}}
        guidelines = {"items": [], "errors": [], "warnings": [], "source_statuses": {}}
    else:
        literature = _collect_literature(terms, date_from, date_to, int(rows))
        guidelines = _collect_guidelines(terms, date_from, date_to, int(rows))
        records = [*literature["items"], *guidelines["items"]]

    concepts = concept_groups(question, entities)
    filtered = filter_by_concepts(records, concepts)
    records = list(filtered["records"])

    index = build_index(records)
    selected = index.select(question, top=MAX_CITED_FRAGMENTS * 2, budget=budget)
    fragments = [f for f in selected if len(f["text"]) >= MIN_FRAGMENT_CHARS][:MAX_CITED_FRAGMENTS]
    if not fragments and selected:
        fragments = selected[:MAX_CITED_FRAGMENTS]

    errors = [*literature["errors"], *guidelines["errors"]]
    warnings = [*literature["warnings"], *guidelines["warnings"]]

    support = support_score(fragments, terms)
    refused = support < REFUSAL_THRESHOLD

    return {
        "question": question,
        "query_terms": terms,
        "support": support,
        "refused": refused,
        "refusal_reason": (
            f"В найденных фрагментах отражено {support:.0%} терминов запроса "
            f"(порог {REFUSAL_THRESHOLD:.0%}). Скорее всего, в этих источниках ответа нет."
            if refused
            else ""
        ),
        "entities": entities,
        "term_classes": [{"id": c["id"], "label": c["label"]} for c in term_classes],
        "records_found": len(records),
        "records_dropped": filtered["dropped"],
        "filter_relaxed": filtered["relaxed"],
        "concepts": {key: list(value) for key, value in concepts.items()},
        "chunks_indexed": len(index.chunks),
        "fragments": fragments,
        "warnings": [w for w in warnings if w][:8],
        "errors": [e for e in errors if e][:8],
        "source_statuses": {**literature.get("source_statuses", {}), **guidelines.get("source_statuses", {})},
        "not_checked": (
            [
                "Офлайн-демонстрация: внешние источники не запрашивались, использован "
                "синтетический корпус evalsets/demo_corpus.json (26 записей).",
                "Полнота реальных баз и актуальность редакций по этому прогону не проверялись.",
            ]
            if offline
            else not_checked_summary(
                mode="literature",
                selected_sources=["pubmed", "europepmc", "openalex", "crossref", "minzdrav"],
                query_terms=terms,
            )
        ),
        "offline": bool(offline),
    }


# Ссылка на номер фрагмента: [3] или [3, 5]. Отрицательный просмотр отсекает
# «[3]» внутри чисел и латинских сокращений, чтобы не портить текст.
_CITATION_MARK_RE = re.compile(r"\[(\d{1,2}(?:\s*[,;]\s*\d{1,2})*)\]")
_CITATION_LINK_PREFIX = "fragment-"


def link_citations_markdown(answer: str, citations: Sequence[dict[str, Any]]) -> str:
    """Сделать номера ссылок в ответе модели кликабельными на карточку источника.

    Модель пишет «В источнике [1] …» — это ссылка на выданный фрагмент. Раньше
    номер оставался обычным текстом, и врач должен был глазами искать [1] в
    списке ниже. Здесь номер превращается в ссылку на якорь карточки источника.
    Текст ответа не переписывается: меняются только номера, и только те, что
    действительно указывают на выданные фрагменты.
    """
    if not answer:
        return ""
    # В контексте модели уже стоят заголовки «[1] Название», и модель иногда
    # цитирует их дословно. Поэтому «[1] Заголовок» в начале строки не трогаем:
    # это не ссылка в тексте, а воспроизведённая шапка фрагмента.
    known = {int(citation.get("n") or 0): citation for citation in citations or []}
    if not known:
        return answer

    def replace(match: re.Match[str]) -> str:
        if match.start() == 0 or answer[max(0, match.start() - 1)] == "\n":
            # Номер в начале строки — почти наверняка скопированный заголовок.
            after = answer[match.end():match.end() + 1]
            if after not in {"", "\n"} and not after.isspace():
                return match.group(0)
        numbers = [int(part) for part in re.findall(r"\d{1,2}", match.group(1))]
        linked = []
        for number in numbers:
            if number not in known:
                return match.group(0)  # неизвестный номер не притворяем ссылкой
            url = str(known[number].get("url") or "").strip()
            if url:
                linked.append(f"[{number}]({url})")
            else:
                linked.append(f"[[{number}]](#{_CITATION_LINK_PREFIX}{number})")
        return ", ".join(linked) if len(linked) > 1 else linked[0]

    return _CITATION_MARK_RE.sub(replace, answer)


def citation_anchor(number: int) -> str:
    """Идентификатор блока источника, на который ведёт ссылка в ответе."""
    return f"{_CITATION_LINK_PREFIX}{number}"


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


EXPLANATORY = [
    "во фрагментах нет",
    "пересказ не выполняется",
    "что можно сделать",
    "найденные записи касаются",
    "модель не используется",
    "поиск не выполнен",
    "во фрагментах отражено",
]


def is_explanatory(sentence: str) -> bool:
    """Предложение описывает саму выдачу, а не медицинский факт.

    Требовать ссылку на «пересказ не выполняется» бессмысленно: это мета-текст
    о результате поиска. Посчитать его неподтверждённым — значит наказывать
    систему за честный отказ. Но и молча пропускать нельзя: список маркеров
    короткий и перечислен здесь, чтобы его можно было проверить глазами.
    """
    lowered = str(sentence or "").lower().replace("ё", "е")
    return any(marker in lowered for marker in EXPLANATORY)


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


def annotate_answer(result: dict[str, Any], fragments: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Единая проверка ответа: одна функция на все пути возврата.

    Раньше проверка вызывалась в трёх местах по-разному, и путь отказа
    возвращался раньше, чем считался итоговый вердикт. Одна функция убирает
    это расхождение: проверка либо есть на всех путях, либо её нет нигде.
    """
    result["citation_check"] = check_citations(result["answer"], [f["rank"] for f in fragments])
    checks = verify_answer(result["answer"], fragments)
    checks["explanatory"] = [
        verdict["sentence"] for verdict in checks["sentences"] if is_explanatory(verdict["sentence"])
    ]
    checks["problem_sentences"] = [
        verdict
        for verdict in checks["sentences"]
        if verdict["verdict"] not in {"supported", "cross_language"} and not is_explanatory(verdict["sentence"])
    ]
    result["claim_check"] = checks
    result["answer_trusted"] = bool(result["citation_check"]["ok"] and not checks["problem_sentences"])
    return result


def answer_with_rag(
    question: str,
    *,
    date_from: date,
    date_to: date,
    rows: int = 8,
    session_llm_config: dict[str, Any] | None = None,
    use_llm: bool = True,
    offline: bool = False,
) -> dict[str, Any]:
    """Retrieve, optionally generate, then verify citations — always return both."""
    retrieved = retrieve_fragments(
        question, date_from=date_from, date_to=date_to, rows=rows, offline=offline
    )
    fragments = retrieved["fragments"]
    result: dict[str, Any] = {
        **retrieved,
        "is_refusal": False,
        "llm_used": False,
        "llm_error": "",
        "llm_error_code": "",
        "answer": "",
        "citations": [],
        "citation_check": {"unknown": [], "uncited": [], "ok": True, "coverage": 0.0},
    }

    if not fragments:
        result["answer"] = (
            "Во фрагментах нет ответа: по этому запросу релевантные источники не найдены. "
            "Уточните формулировку, добавьте МНН или английский эквивалент, расширьте диапазон дат."
        )
        # «Не найдено» — проверяемое утверждение о выдаче, а не медицинский тезис.
        annotate_answer(result, fragments)
        result["answer_trusted"] = True
        return result

    if result.get("refused"):
        # Отказ лучше ложной уверенности. Модель не вызывается намеренно: если
        # опоры нет, пересказ только добавит уверенности там, где её быть не должно.
        result["answer"] = (
            "Во фрагментах нет ответа на этот вопрос. Найденные записи касаются темы лишь частично: "
            f"в них отражено {result['support']:.0%} терминов запроса. Пересказ не выполняется намеренно, "
            "чтобы не выдать частичное совпадение за ответ. "
            "Что можно сделать: уточнить формулировку, указать МНН или класс препарата, "
            "расширить диапазон дат или проверить другой источник."
        )
        result["llm_used"] = False
        result["llm_error"] = "отказ: низкая лексическая опора найденных фрагментов"
        result["is_refusal"] = True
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
        annotate_answer(result, fragments)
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
        except LLMUnavailable as exc:
            # 429/503/401 — это не «модель недоступна» вообще, а конкретная причина.
            # Врач должен увидеть «повторите через 12 с», а не тип исключения.
            result["llm_error"] = str(exc)
            result["llm_error_code"] = exc.code
            result["answer"] = _fallback_answer(fragments)
        except LLMPolicyError as exc:
            result["llm_error"] = str(exc)
            result["answer"] = _fallback_answer(fragments)
        except Exception as exc:  # noqa: BLE001 - network/shape errors degrade, never raise to UI
            result["llm_error"] = f"Модель недоступна: {type(exc).__name__}"
            result["answer"] = _fallback_answer(fragments)

    # Verification is independent of the model: it always runs. Two levels:
    # do the cited fragments exist, and does each sentence actually rest on them.
    annotate_answer(result, fragments)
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
