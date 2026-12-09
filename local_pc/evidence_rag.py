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

import math
import re
from datetime import date
from typing import Any, Sequence

from claim_check import verify_answer
from drug_entity import (
    CLINICAL_CONCEPTS,
    CURATED_DRUGS,
    _norm,
    expand_class_terms,
    expand_clinical_concepts,
    resolve_drug_entity,
    resolve_term_class,
)
from evidence_index import build_index, check_citations, tokens
from evidence_navigator import not_checked_summary, search_evidence
from llm_client import LLMNotConfigured, LLMPolicyError, LLMUnavailable, chat_completion
from study_design import rerank as rerank_study_design

MAX_CONTEXT_CHARS = 6000
# Порог смысловой близости для отказа. Откалиброван под e5 там же, где
# справочный чат: свои вопросы дают 0.882-0.915, чужие 0.758-0.865.
# Значение ниже 0.87 остаётся запасом: отказ по смыслу не должен срабатывать
# раньше, чем отказ по понятиям, иначе он начнёт рубить верные ответы.
SEMANTIC_THRESHOLD = 0.80
# Предел длины вопроса для второго поиска: тот же, что у поля ввода.
QUESTION_CHAR_LIMIT = 1000
MAX_CITED_FRAGMENTS = 8
MIN_FRAGMENT_CHARS = 40

# Порог оставлен для совместимости с пресетом. После изменения лексики и
# исправления смысловой проверки его нужно заново оценить на размеченных данных.
REFUSAL_THRESHOLD = 0.35
# Второй порог — по понятиям вопроса, а не по словам. Отказ срабатывает только
# если не прошли ОБА сигнала: по отдельности каждый ошибается в свою сторону.
# Значение выбрано на двух наборах сразу (evalsets/retrieval_eval.json и
# retrieval_hard.json): при 0.6 на сложном наборе 100% отказов без ответа ценой
# 5% ложных; лексический порог в одиночку давал 47% ложных отказов.
CONCEPT_THRESHOLD = 0.6

# Категории вопросов, которые лежат вне назначения системы. Это не «сложные
# вопросы», а другой предмет: цена в аптеке, наличие, логистика. Найти по ним
# фрагмент с похожими словами легко — именно поэтому порог опоры их не ловит:
# вопрос «стоимость эмпаглифлозина в аптеках москвы» даёт 50% совпадения по
# названию препарата, и система отвечала бы выдачей про сердечную
# недостаточность. Честнее сказать «это не наша роль», чем показать
# правдоподобный, но не относящийся к делу список.
OUT_OF_SCOPE_TOPICS: dict[str, dict[str, Any]] = {
    "price": {
        "label": "цена и наличие в аптеках",
        "markers": ("стоимост", "сколько стоит", "цена", "цены", "аптек", "закупк", "наличие в аптек"),
        "why": "система не знает цен и остатков — это данные аптек и закупок, а не научные источники",
    },
    "logistics": {
        "label": "запись, льготы и документы",
        "markers": ("записаться", "талон", "очередь на", "льгот", "квот", "оформить", "справка для", "мсэ"),
        "why": "организационные вопросы решает медицинская организация, а не поиск по публикациям",
    },
}


def out_of_scope(question: str) -> dict[str, Any] | None:
    """Категория вопроса вне назначения или None.

    Проверяются только категории, где система заведомо не является источником.
    Сложный клинический вопрос сюда не попадает: для него есть порог опоры.
    """
    text = str(question or "").casefold().replace("ё", "е")
    for key, entry in OUT_OF_SCOPE_TOPICS.items():
        if any(marker in text for marker in entry["markers"]):
            return {"id": key, "label": entry["label"], "why": entry["why"]}
    return None

# Три набора порогов вместо одного. Причина не в удобстве: врач не может
# «покрутить» две константы, о которых не знает, а разница между ними видна
# только в отчёте. Пресет называет компромисс словами, а интерфейс показывает
# цифры: сколько фрагментов попало в контекст и какая опора получилась.
#
# `balanced` — ровно текущий релиз, поэтому поведение по умолчанию не меняется.
# `strict` отвечает реже и меньше даёт модели: для вопросов, где ложная
# уверенность дороже пропуска. `broad` — наоборот: больше контекста, ниже порог,
# больше шансов на ответ и больше шансов на частичное совпадение.
# Порог `balanced` обязан совпадать с release.yaml — это проверяет harness.
PRESETS: dict[str, dict[str, Any]] = {
    "strict": {
        "label": "Строгий — меньше контекста, ниже риск уверенной ошибки",
        "refusal_threshold": 0.5,
        "concept_threshold": 0.75,
        "budget": 3000,
        "max_fragments": 5,
    },
    "balanced": {
        "label": "Сбалансированный — релизные значения",
        "refusal_threshold": REFUSAL_THRESHOLD,
        "concept_threshold": CONCEPT_THRESHOLD,
        "budget": MAX_CONTEXT_CHARS,
        "max_fragments": MAX_CITED_FRAGMENTS,
    },
    "broad": {
        "label": "Широкий — больше контекста, больше шансов на ответ",
        "refusal_threshold": 0.25,
        "concept_threshold": 0.5,
        "budget": 9000,
        "max_fragments": 10,
    },
}
DEFAULT_PRESET = "balanced"


def resolve_preset(name: str | None = None) -> dict[str, Any]:
    """Настройки одного пресета с явным именем в ответе.

    Неизвестное имя — ошибка, а не молчаливый откат к умолчанию: иначе в отчёте
    окажется «broad», а посчитано будет «balanced», и объяснить расхождение
    будет нечем.
    """
    key = str(name or DEFAULT_PRESET)
    if key not in PRESETS:
        raise ValueError(f"Неизвестный пресет: {key}. Доступны: {', '.join(PRESETS)}.")
    return {"name": key, **PRESETS[key]}


def _lexical_terms(text: str) -> set[str]:
    """Six-character stems, including short medical abbreviations such as СКФ."""
    from evidence_index import QUESTION_STOPWORDS

    abbreviations = {"скф", "gfr", "имт", "bmi", "hb", "egfr"}
    stems = tokens(str(text or "").casefold().replace("ё", "е"))
    stems = ["доз" if word.startswith("доз") else word for word in stems]
    abbreviations.add("доз")
    return {word for word in stems if (len(word) >= 4 or word in abbreviations)
            and word not in QUESTION_STOPWORDS and not word.isdigit()}


def lexical_groups(question: str) -> list[list[set[str]]]:
    """Group explicitly curated RU/EN variants of concepts present in the question.

    Each alternative is a set of stems: all of them must occur in the same
    fragment. Unrecognised question terms remain independent groups. Search
    expansion and model-generated queries do not alter the denominator.
    """
    remaining = _lexical_terms(question)
    groups: list[list[set[str]]] = []
    dictionaries: list[list[str]] = []
    for entity in detect_drug_entities(question):
        dictionaries.append([entity.get("canonical_mnn", ""), entity.get("canonical_mnn_ru", "")])
    for entry in resolve_term_class(question):
        dictionaries.append([*entry.get("ru", []), *entry.get("en", [])])
    for entry in CLINICAL_CONCEPTS:
        dictionaries.append([*entry.get("ru", []), *entry.get("en", [])])
    for variants in dictionaries:
        alternatives: list[set[str]] = []
        for variant in variants:
            parts = _lexical_terms(variant)
            if parts and parts not in alternatives:
                alternatives.append(parts)
        matches = [parts for parts in alternatives if parts <= remaining]
        if not matches:
            continue
        # All explicitly matched synonyms belong to the same group, including
        # a question that names the term in both languages.
        groups.append(alternatives)
        remaining.difference_update(*matches)
    groups.extend([[{word}] for word in sorted(remaining)])
    return groups


def support_score(
    fragments: Sequence[dict[str, Any]], query_terms: Sequence[str], *, question: str = ""
) -> float:
    """Best single-fragment coverage of question groups, not answer confidence."""
    if not fragments:
        return 0.0
    groups = lexical_groups(question) if question else [[{term}] for term in sorted(_lexical_terms(" ".join(query_terms)))]
    if not groups:
        # No lexical signal is not evidence of support.
        return 0.0
    best = 0.0
    for fragment in fragments:
        haystack = _lexical_terms(f"{fragment.get('title', '')} {fragment.get('text', '')}")
        matched = sum(any(alternative <= haystack for alternative in group) for group in groups)
        best = max(best, matched / len(groups))
    return round(best, 3)


# Понятия, которые можно не найти, не теряя смысла вопроса: «снизился ли риск»
# и «какая доза» — это про то, что мы хотим извлечь, а не про тему. Отсутствие
# такого понятия не означает, что ответа нет.
#
# «Симптомы» — по той же причине, но случай был найден на сложном наборе:
# вопрос «учащённое мочеиспускание и жажда при высоком сахаре» отклонялся,
# потому что требовал найти в источнике слово «симптом». Симптом называют через
# проявление («жажда», «полиурия»), а не родовым словом, так что требование
# темы превращалось в требование угадать формулировку.
#
# Честная оговорка: эту правку метрика не двигает — на этом наборе отказ даёт
# не понятие, а лексика (в найденном фрагменте нет ни «жажды», ни «сахара»).
# Правка верна по смыслу правила, но ложный отказ h16 она не снимает, и в
# отчёте он остаётся.
QUALIFIER_CONCEPTS = frozenset(
    {
        "reduce",
        "risk",
        "dose",
        "treatment",
        "first_line",
        "trial",
        "observational",
        "meta_analysis",
        "change",
        "conflict",
        "elderly",
        "symptoms",
    }
)


def concept_groups_in_question(question: str) -> list[tuple[str, list[str], str]]:
    """Понятия вопроса: пара (важность, формы), где формы — альтернативы.

    Важность нужна, потому что терять понятия можно по-разному. Потеря темы
    («беременность», «подагра») означает, что ответа в источниках нет. Потеря
    квалификатора («риск», «доза») — что фрагмент не отвечает на деталь, но
    тема в нём есть. Одно правило на оба случая отклоняло вопросы, на которые
    ответ есть, — это худший вид ошибки: врач не видит того, что у нас было.

    Две группы источников: названия классов/состояний (`resolve_term_class`) и
    клинический лексикон (`CLINICAL_CONCEPTS`).
    """
    groups: list[tuple[str, list[str], str]] = []
    for entry in resolve_term_class(question):
        # Русские формы тоже: часть корпуса (клинические рекомендации) написана
        # по-русски, и «доза» в ней — это «доза», а не «dose».
        forms = [_norm(value) for value in [*entry.get("en", []), *entry.get("ru", [])] if value]
        if forms:
            groups.append(("required", forms, entry.get("label") or forms[0]))
    normalized = _norm(question)
    for entry in CLINICAL_CONCEPTS:
        if any(re.search(rf"(?<!\w){re.escape(_norm(term))}", normalized) for term in entry["ru"]):
            forms = [_norm(value) for value in [*entry["en"], *entry["ru"]] if value]
            if forms:
                priority = "qualifier" if entry["id"] in QUALIFIER_CONCEPTS else "required"
                # Третий элемент — подпись для человека. Без неё экран врача
                # показывает «нет понятия: pregnancy»: машинное имя вместо
                # того, чего действительно не хватает в источниках.
                groups.append((priority, forms, entry.get("label") or forms[0]))
    return groups


def concept_support(
    fragments: Sequence[dict[str, Any]], question: str
) -> dict[str, Any]:
    """Сколько понятий вопроса вообще отражено в найденном.

    Зачем второй сигнал. Лексическая опора считает совпадение слов. На русском
    вопросе по английскому корпусу она даёт низкое значение не потому, что
    ответа нет, а потому что слова разные: «снизился риск госпитализации» против
    «reduced hospitalisation». Отказ по такому сигналу — отказ из-за языка.

    Опора по понятиям спрашивает другое: есть ли в найденном все понятия
    вопроса, пусть и другими словами. Она не спасает от неверного смысла, но
    перестаёт путать «нет ответа» с «нет общих слов».

    Возвращает ещё и список найденных/потерянных понятий — по нему интерфейс
    показывает врачу, чего именно не хватает, вместо одной цифры.
    """
    groups = concept_groups_in_question(question)
    if not groups:
        # Понятий не распознано — сигнала нет. Ноль здесь означал бы «ничего не
        # нашлось» и отклонял бы любой вопрос вне таблицы: «протокол анестезии
        # при экстренной операции» отказывался как неотвечаемый.
        return {
            "score": 1.0,
            "groups": 0,
            "required_total": 0,
            "found": [],
            "missing": [],
            "missing_required": [],
        }
    if not fragments:
        return {
            "score": 0.0,
            "groups": len(groups),
            "required_total": sum(1 for priority, *_ in groups if priority == "required"),
            "found": [],
            "missing": [label for _, forms, label in groups],
            "missing_required": [label for priority, forms, label in groups if priority == "required"],
        }
    haystack = _norm(" ".join(f"{f.get('title', '')} {f.get('text', '')}" for f in fragments))
    found: list[str] = []
    missing: list[str] = []
    missing_required: list[str] = []
    for priority, forms, label in groups:
        term = next((candidate for candidate in forms if candidate in haystack), None)
        if term is None:
            # Наружу — подпись, внутрь правила уходит только «пусто/не пусто»:
            # решение об отказе от подписи не зависит.
            missing.append(label)
            if priority == "required":
                missing_required.append(label)
        else:
            found.append(term)
    return {
        "score": round(len(found) / len(groups), 3),
        "groups": len(groups),
        "required_total": sum(1 for priority, *_ in groups if priority == "required"),
        "found": found,
        "missing": missing,
        "missing_required": missing_required,
    }


def refusal_decision(
    fragments: Sequence[dict[str, Any]],
    question: str,
    *,
    query_terms: Sequence[str],
    lexical_threshold: float = REFUSAL_THRESHOLD,
    concept_threshold: float = CONCEPT_THRESHOLD,
    scope_reason: bool = False,
) -> dict[str, Any]:
    """Одно правило отказа, вызываемое и боевым путём, и оценкой.

    Не дублировать это правило в `eval_retrieval.py`. Пока правило было
    записано дважды, оценка мерила одно, а врач получал другое — отчёт и
    поведение расходились, и это худший вид ошибки в метриках.
    """
    lexical = support_score(fragments, query_terms, question=question)
    concepts = concept_support(fragments, question)
    # Решает потеря темы, а не совпадение слов.
    #
    # Так вышло не сразу. Сначала отказ требовал провала обоих сигналов: и
    # лексики, и понятий. На насыщенном наборе это дало 0% ложных отказов, но
    # пропускало самое опасное: «доза метформина при беременности» получала
    # ответ про дозу при снижении СКФ, потому что слова совпали, а темы
    # «беременность» в источниках нет. Врач видел не «нет данных», а чужой
    # ответ по похожим словам — это хуже обоих исходов.
    #
    # Поэтому теперь тема весомее слов: если обязательное понятие вопроса не
    # найдено ни в одном фрагменте — это отказ, даже когда слова совпали.
    # Квалификаторы («риск», «доза») тему не образуют: их отсутствие означает
    # «фрагмент не отвечает на деталь», а не «ответа нет».
    #
    if concepts["groups"] == 0:
        # Понятий не распознано — второй сигнал молчит, и решает только лексика.
        refused = lexical < lexical_threshold
    else:
        # Тема потеряна — отказ при любых словах. Иначе нужно, чтобы провалились
        # ОБА сигнала: слабая лексика и меньше половины понятий. Второе условие
        # оставляет пресетам смысл: при найденной теме строгий порог всё ещё
        # решает, отвечать или нет, иначе порог пресета был бы мёртвым.
        refused = bool(concepts["missing_required"]) or (
            lexical < lexical_threshold and concepts["score"] < concept_threshold
        )
    # Причина называется явно. Раньше интерфейс всегда писал «низкая лексическая
    # опора», даже когда лексика была 100%, а отказало потерянное понятие.
    # Врач видел противоречие: «опора 100%» и рядом «низкая опора».
    if concepts.get("missing_required"):
        reason = "topic_missing"
    elif scope_reason:
        reason = "out_of_scope"
    elif lexical < lexical_threshold:
        reason = "weak_lexical"
    elif concepts["score"] < concept_threshold:
        reason = "weak_concepts"
    else:
        reason = ""
    return {
        "lexical": lexical,
        "concepts": concepts["score"],
        "concept_detail": concepts,
        "refused": refused,
        "reason": reason if refused else "",
        "missing_required": list(concepts.get("missing_required") or []),
    }


def _fragment_similarity(question: str, fragments: Sequence[dict[str, Any]]) -> float:
    """Максимальная смысловая близость вопроса к отобранным фрагментам.

    Считается тем же энкодером, что и поиск, поэтому не требует индекса заново:
    векторы фрагментов приходят из выдачи (`HybridIndex` их уже посчитал).
    Если векторов в выдаче нет — возвращается 1.0, то есть «сигнал молчит»:
    отказ не должен срабатывать из-за отсутствия данных.
    """
    import embeddings

    stored = [f.get("vector") for f in fragments if f.get("vector")]
    if not stored:
        return 1.0
    vector = embeddings.embed_query(question)
    best = 0.0
    for vec in stored:
        if len(vec) != len(vector):
            continue
        dot = sum(a * b for a, b in zip(vector, vec, strict=False))
        na = math.sqrt(sum(a * a for a in vector)) or 1.0
        nb = math.sqrt(sum(b * b for b in vec)) or 1.0
        best = max(best, dot / (na * nb))
    return round(best, 4)


def _refusal_reason(
    decision: dict[str, Any],
    support: float,
    concepts_support: dict[str, Any],
    lexical_threshold: float,
    concept_threshold: float,
    scope: dict[str, Any] | None,
) -> str:
    """Почему отказали — одной фразой, без противоречий с числами на экране.

    Правило одно: причина называется та, которая сработала. Раньше текст был
    всегда про проценты терминов, и при опоре 100% он противоречил сам себе:
    «отражено 100% терминов», «касаются лишь частично».
    """
    if scope is not None:
        return f"Вопрос относится к категории «{scope['label']}»: {scope['why']}"
    code = decision.get("reason") or ""
    missing = decision.get("missing_required") or []
    if code == "topic_missing" and missing:
        topics = ", ".join(f"«{t}»" for t in missing[:3])
        return (
            f"Тема {topics} не найдена ни в одном из найденных фрагментов. "
            f"Слова вопроса при этом совпали на {support:.0%}, но совпадение слов "
            "не означает, что тема раскрыта: ответа по этой теме в источниках нет."
        )
    if code == "weak_lexical":
        return (
            f"В найденных фрагментах отражено только {support:.0%} терминов запроса "
            f"при пороге {lexical_threshold:.0%}. Похоже, источники отвечают на другой вопрос."
        )
    if code == "weak_concepts":
        return (
            f"Понятия вопроса раскрыты на {concepts_support['score']:.0%} "
            f"при пороге {concept_threshold:.0%}: найденное касается темы частично, "
            "но не отвечает на заданный вопрос."
        )
    return ""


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
            # Фраза целиком — только если из неё нечего разобрать по словам.
            # Иначе в проверке опоры она ведёт себя как одно несуществующее
            # слово и обнуляет покрытие.
            words = split_by_content_words(cleaned)
            for word in words:
                add(word)
            if not words:
                add(cleaned[:120])
    return terms[:8]


# Служебные слова, которые не должны попасть в запрос как отдельные термины.
# Отдельно от `QUESTION_STOPWORDS` в индексе: там список для оценки покрытия,
# здесь — для сборки запроса, и это разные роли.
_QUERY_STOPWORDS = frozenset(
    {
        "что", "чем", "как", "какой", "какие", "какая", "каков", "почему", "когда",
        "где", "сколько", "при", "для", "про", "или", "если", "есть", "быть",
        "можно", "нужно", "надо", "ли", "же", "бы", "это", "все", "мне", "нам",
        "врач", "пациент", "пациента", "пациенту", "расскажи", "подскажи",
    }
)


def split_by_content_words(phrase: str, limit: int = 5) -> list[str]:
    """Разобрать фразу на отдельные содержательные слова.

    Зачем. Когда в вопросе не распознан ни препарат, ни класс, в поиск уходила
    вся фраза целиком — «учащённое мочеиспускание и жажда при высоком сахаре
    чем лечат» как один термин. Такая строка не совпадает ни с чем: в источнике
    нет её дословно. Поиск при этом находил нужное (потому что сравнивал
    векторы), а проверка опоры считала совпадение по этой же неразборчивой
    фразе и давала 0% — то есть система отказывалась отвечать там, где ответ
    был и лежал первым. Это была ошибка в проверке, а не в поиске.

    Возвращаем слова, а не фразу: с ними совпадение считается честно.
    """
    words: list[str] = []
    for word in re.findall(r"[\w\-]+", str(phrase or "").casefold().replace("ё", "е")):
        if len(word) < 4 or word in _QUERY_STOPWORDS or word.isdigit():
            continue
        if word not in words:
            words.append(word)
    return words[:limit]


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


# ---------------------------------------------------------------- второй поиск
# Первый поиск строится из курируемого словаря: он предсказуем и проверяем, но
# знает только те слова, которые в него внесли. Врач пишет «влияние метформина
# на сердечно-сосудистые исходы» — словарь даёт metformin и cardiovascular
# outcomes, а PubMed ждёт скорее «metformin cardiovascular outcomes randomized
# trial». Поэтому есть второй поиск: модель переформулирует вопрос в поисковые
# запросы на английском, мы их разбираем и отбрасываем всё подозрительное.
QUERY_SYNTH_SYSTEM = (
    "Ты помогаешь врачу искать в PubMed и открытых базах. "
    "Преврати вопрос на русском в 3–5 коротких поисковых запроса на английском. "
    "Правила: только медицинские термины и МНН латиницей; никаких дозировок и назначений; "
    "без нумерации и пояснений; по одному запросу в строке, не длиннее 100 символов. "
    "Если в вопросе нет медицинской темы, ответь одним словом NONE."
)
QUERY_SYNTH_MAX_TOKENS = 160
# Пределы на то, что вернёт модель. Запрос уходит в чужой сервис, поэтому всё, что
# похоже на попытку подмешать синтаксис источника, отбрасывается.
MAX_SYNTH_TERMS = 6
MAX_SYNTH_TERM_CHARS = 100
_SYNTH_FORBIDDEN = set('"[]{}()<>|=+&!^*~:;\\')


def _sanitize_synth_term(value: str) -> str:
    """Привести строку модели к безопасному поисковому термину.

    Кавычки и скобки отбрасываются: ими можно дописать в запрос что угодно,
    включая чужую логику поиска. Всё, что осталось, ограничено по длине и
    проверено на наличие букв.
    """
    text = str(value or "").strip().strip("-•*\t ")
    text = text.split(" — ")[0].split(" - ")[0]
    text = "".join(char for char in text if char not in _SYNTH_FORBIDDEN)
    # Нумерация списка («1.» или «2)») — оформление ответа, а не часть запроса.
    text = re.sub(r"^\s*\d{1,2}\s*[.)]\s*", "", text)
    text = re.sub(r"^\s*\d{1,2}\s+(?=[A-Za-zА-Яа-я])", "", text)
    text = re.sub(r"\s+", " ", text).strip(" .,;")
    if len(text) > MAX_SYNTH_TERM_CHARS:
        text = text[:MAX_SYNTH_TERM_CHARS].rsplit(" ", 1)[0]
    words = text.split()
    if not words:
        return ""
    # Строка из служебных слов поиска («OR 11») — не медицинский запрос:
    # так выглядит попытка подмешать синтаксис источника.
    boolean_words = {"or", "and", "not", "xor", "select", "drop", "union"}
    meaningful = [word for word in words if word.casefold().strip("()") not in boolean_words]
    if not meaningful or not any(char.isalpha() for char in "".join(meaningful)):
        return ""
    return text


def parse_synth_terms(answer: str) -> list[str]:
    """Разобрать ответ модели в список запросов. Ничего не додумываем."""
    text = str(answer or "").strip()
    if not text or text.strip().casefold().startswith("none"):
        return []
    terms: list[str] = []
    for line in text.splitlines():
        candidate = _sanitize_synth_term(line)
        if candidate and candidate.casefold() not in {item.casefold() for item in terms}:
            terms.append(candidate)
        if len(terms) >= MAX_SYNTH_TERMS:
            break
    return terms


def synthesize_query_terms(
    question: str, *, session_llm_config: dict[str, Any] | None = None
) -> dict[str, Any]:
    """Второй поиск: английские запросы, сформулированные моделью.

    Возвращает ``{terms, ok, error, model}`` и никогда не бросает исключение:
    второй поиск — надстройка, а не условие работы. Данные пациентов не
    отправляются: уходит только вопрос, который врач и так ввёл.
    """
    prompt = str(question or "").strip()
    if not prompt:
        return {"terms": [], "ok": False, "error": "Пустой вопрос.", "model": ""}
    try:
        reply = chat_completion(
            [
                {"role": "system", "content": QUERY_SYNTH_SYSTEM},
                {"role": "user", "content": prompt[:QUESTION_CHAR_LIMIT]},
            ],
            session_config=session_llm_config,
            temperature=0.0,
            max_tokens=QUERY_SYNTH_MAX_TOKENS,
            timeout=30,
        )
    except LLMNotConfigured as exc:
        return {"terms": [], "ok": False, "error": str(exc), "kind": "config", "model": ""}
    except LLMPolicyError as exc:
        return {"terms": [], "ok": False, "error": str(exc), "kind": "config", "model": ""}
    except LLMUnavailable as exc:
        return {"terms": [], "ok": False, "error": str(exc), "kind": "api", "model": ""}
    except Exception as exc:  # noqa: BLE001 - сеть: надстройка не должна ломать основной поиск
        return {"terms": [], "ok": False, "error": f"Модель недоступна: {type(exc).__name__}",
                "kind": "network", "model": ""}
    terms = parse_synth_terms(reply.get("text", ""))
    if not terms:
        return {
            "terms": [],
            "ok": False,
            "error": "Модель не вернула пригодных английских запросов.",
            "kind": "empty",
            "model": reply.get("model", ""),
        }
    return {"terms": terms, "ok": True, "error": "", "kind": "ok", "model": reply.get("model", "")}


def _record_key(record: dict[str, Any]) -> str:
    """Ключ дедупликации: идентификатор, иначе URL, иначе название."""
    for field_name in ("identifier", "url", "title"):
        value = str(record.get(field_name) or "").strip().casefold()
        if value:
            return f"{field_name}:{value}"
    return ""


def _count_new(first: Sequence[dict[str, Any]], second: Sequence[dict[str, Any]]) -> int:
    """Сколько записей второй поиск добавил к первому (а не повторил)."""
    known = {_record_key(record) for record in first if _record_key(record)}
    fresh = {_record_key(record) for record in second if _record_key(record)}
    return len(fresh - known)


def _dedupe_records(records: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Убрать повторы между двумя поисками, сохранив порядок первого."""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for record in records:
        key = _record_key(record)
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        unique.append(dict(record))
    return unique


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
    session_llm_config: dict[str, Any] | None = None,
    use_model_queries: bool = True,
    preset: str = DEFAULT_PRESET,
    refusal_threshold: float | None = None,
    min_similarity: float = 0.0,
) -> dict[str, Any]:
    """Full retrieval stage: records -> chunks -> hybrid index -> selected fragments.

    ``offline=True`` берёт синтетический корпус вместо внешних источников: нужен,
    чтобы показать весь контур (поиск → фрагменты → модель → проверка ссылок)
    на машине без интернета или когда источники недоступны.

    ``use_model_queries=True`` добавляет второй поиск: модель формулирует
    английские запросы, и мы ищем ещё раз. Первый (словарный) поиск остаётся
    основным: если модель недоступна или выключена, результат просто будет
    таким, каким он был раньше.

    ``preset`` задаёт три вещи сразу — порог отказа, бюджет символов и предел
    числа фрагментов. В ответе возвращается блок ``context``: сколько символов
    реально ушло в модель из бюджета и какая опора получилась. Без этих чисел
    «мы ограничили контекст» — обещание, а не факт.
    """
    question = str(question or "").strip()
    if not question:
        raise ValueError("Введите вопрос.")
    if not 1 <= int(rows) <= 30:
        raise ValueError("Число результатов на источник должно быть от 1 до 30.")
    settings = resolve_preset(preset)
    threshold = float(settings["refusal_threshold"] if refusal_threshold is None else refusal_threshold)
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("Порог лексической опоры должен быть от 0 до 1.")
    min_similarity = float(min_similarity)
    if not 0.0 <= min_similarity <= 1.0:
        raise ValueError("Порог сходства должен быть от 0 до 1.")
    budget = int(settings["budget"])
    max_fragments = int(settings["max_fragments"])

    # Safety checks precede every source request and optional query synthesis.
    # This is a limited literal marker list, not medical triage.
    from reference_chat import find_alarm
    alarm = find_alarm(question)
    scope = out_of_scope(question)
    if alarm or scope:
        reason = "alarm" if alarm else "out_of_scope"
        detail = alarm or scope["label"]
        return {
            "question": question, "query_terms": [], "support": 0.0,
            "semantic_similarity": None, "concept_support": {}, "refused": True,
            "refusal_code": reason, "refusal_reason": f"Запрос остановлен: {detail}.",
            "alarm": alarm, "out_of_scope": scope, "missing_topics": [],
            "entities": [], "term_classes": [], "records_found": 0,
            "records_dropped": 0, "filter_relaxed": False, "concepts": {},
            "query_synth": {"terms": [], "ok": False, "kind": "off", "error": ""},
            "chunks_indexed": 0, "fragments": [], "context": {},
            "found_records": [], "warnings": [], "errors": [], "source_statuses": {},
            "not_checked": ["Поиск и вызовы моделей не выполнялись."],
        }

    entities = detect_drug_entities(question)
    term_classes = resolve_term_class(question)
    terms = build_query_terms(question, entities)

    synth: dict[str, Any] = {"terms": [], "ok": False, "error": "", "kind": "off"}
    if not offline and use_model_queries and session_llm_config:
        synth = synthesize_query_terms(question, session_llm_config=session_llm_config)

    if offline:
        records = _demo_records()
        literature = {"items": records, "errors": [], "warnings": [], "source_statuses": {"demo": "ok"}}
        guidelines = {"items": [], "errors": [], "warnings": [], "source_statuses": {}}
        second_literature: dict[str, Any] | None = None
    else:
        literature = _collect_literature(terms, date_from, date_to, int(rows))
        guidelines = _collect_guidelines(terms, date_from, date_to, int(rows))
        records = [*literature["items"], *guidelines["items"]]
        second_literature = None
        if synth["ok"]:
            # Второй прогон по запросам модели. Тот же бюджет записей на источник:
            # это дополнительный охват, а не попытка «добрать» до нужного числа.
            second_literature = _collect_literature(synth["terms"], date_from, date_to, int(rows))
            records = [*records, *second_literature["items"]]
            synth = {**synth, "found": len(second_literature["items"])}
            synth["new_records"] = _count_new(literature["items"], second_literature["items"])

    concepts = concept_groups(question, entities)
    filtered = filter_by_concepts(records, concepts)
    records = _dedupe_records(filtered["records"])
    filtered = {**filtered, "dropped": filtered["dropped"] + (len(filtered["records"]) - len(records))}

    index = build_index(records)
    # Ищем по расширенному запросу, а не по сырой русской фразе. Оценка
    # (`eval_retrieval`) расширяла запрос с самого начала, а боевой путь искал
    # по исходной строке — цифры в отчёте относились не к тому, что видит врач.
    # На русском вопросе по английскому корпусу это давало выдачу из русских
    # клинических рекомендаций: совпадали только они.
    search_query = " ".join(
        [question, *expand_class_terms(question), *expand_clinical_concepts(question)]
    ).strip()
    selected = index.select(search_query, top=max_fragments * 2, budget=budget)
    selected_before_filter = len(selected)
    # Фильтр использует исходный вопрос (как справочный чат), не RRF-ранг.
    # Индекс уже хранит векторы: кодируем вопрос только один раз.
    scores = index.similarities(question, [f["id"] for f in selected]) if selected and hasattr(index, "similarities") else {}
    if min_similarity and selected and not scores:
        raise ValueError("Невозможно применить фильтр сходства: векторы недоступны.")
    dropped_similarity = sum(1 for f in selected if min_similarity > 0 and scores and scores[f["id"]] < min_similarity)
    if scores:
        selected = [{**f, "similarity": round(scores[f["id"]], 4)} for f in selected
                    if min_similarity == 0 or scores[f["id"]] >= min_similarity]
    fragments = [f for f in selected if len(f["text"]) >= MIN_FRAGMENT_CHARS][:max_fragments]
    # Приоритет доказательства: на вопрос про эффект РКИ и метаанализ выше
    # наблюдательного исследования и протокола без результатов. Перестановка
    # стабильная, поэтому релевантность внутри одного дизайна сохраняется.
    fragments = rerank_study_design(fragments, question)
    dropped_short = 0
    if not fragments and selected:
        # Короткие фрагменты не цитируем, но если других нет — лучше один
        # короткий с оговоркой, чем пустой экран при непустой выдаче.
        fragments = selected[:max_fragments]
    else:
        dropped_short = sum(1 for f in selected if len(f["text"]) < MIN_FRAGMENT_CHARS)

    errors = [*literature["errors"], *guidelines["errors"]]
    warnings = [*literature["warnings"], *guidelines["warnings"]]
    if second_literature is not None:
        errors.extend(second_literature["errors"])
        warnings.extend(second_literature["warnings"])

    # Опора считается по всем терминам обоих поисков: если английские запросы
    # модели нашли то, чего не нашёл словарь, это должно улучшать покрытие, а не
    # ухудшать его из-за терминов, которых в источнике нет.
    support_terms = [*terms, *(synth["terms"] if synth.get("ok") else [])]
    concept_threshold = float(settings["concept_threshold"])
    scope = out_of_scope(question)
    decision = refusal_decision(
        fragments,
        question,
        query_terms=support_terms,
        lexical_threshold=threshold,
        concept_threshold=concept_threshold,
        scope_reason=scope is not None,
    )
    support = decision["lexical"]
    concepts_support = decision["concept_detail"]

    # Смысловая близость по энкодеру. Раньше отказ смотрел только на слова и
    # понятия: вектор влиял на порядок выдачи, но не на решение отвечать.
    # The selected hits do not contain vectors. Use the cosine scores already
    # computed from the index, rather than silently returning a fictitious 1.0.
    similarity = (round(max(scores[f["id"]] for f in fragments), 4)
                  if fragments and scores else _fragment_similarity(question, fragments))
    # Отказ только когда не сработали ОБА сигнала. Раньше решала лексика, и на
    # английском корпусе русский вопрос отклонялся из-за языка, а не из-за
    # отсутствия ответа (на сложном наборе — 47% ложных отказов против 5%).
    # Отказ «вне назначения» (цена, логистика) не зависит от опоры вовсе.
    semantic_weak = bool(fragments) and similarity < SEMANTIC_THRESHOLD
    refused = decision["refused"] or scope is not None or semantic_weak
    if semantic_weak and not decision["refused"] and scope is None:
        # Причина перебивает лексическую: слова совпали, а смысл — нет.
        decision["reason"] = "weak_semantic"

    return {
        "question": question,
        "query_terms": terms,
        "support": support,
        "semantic_similarity": similarity,
        # Опора по понятиям и чего именно не хватило — для экрана врача.
        "concept_support": concepts_support,
        "refused": refused,
        "refusal_reason": _refusal_reason(
            decision, support, concepts_support, threshold, concept_threshold, scope
        ),
        "refusal_code": decision.get("reason", ""),
        "missing_topics": decision.get("missing_required", []),
        "out_of_scope": scope,
        "entities": entities,
        "term_classes": [{"id": c["id"], "label": c["label"]} for c in term_classes],
        "records_found": len(records),
        "query_synth": synth,
        "records_dropped": filtered["dropped"],
        "filter_relaxed": filtered["relaxed"],
        "concepts": {key: list(value) for key, value in concepts.items()},
        "chunks_indexed": len(index.chunks),
        "fragments": fragments,
        # Сколько контекста реально ушло в модель и чем заплатили за бюджет.
        "context": {
            "preset": settings["name"],
            "preset_label": settings["label"],
            "budget_chars": budget,
            "used_chars": sum(len(f["text"]) for f in fragments),
            "fragments": len(fragments),
            "max_fragments": max_fragments,
            "selected_before_filter": selected_before_filter,
            "dropped_short": dropped_short,
            "min_similarity": min_similarity,
            "dropped_similarity": dropped_similarity,
            "refusal_threshold": threshold,
            "support": support,
            "concept_threshold": concept_threshold,
            "concept_support": concepts_support["score"],
        },
        # Записи, из которых нечего цитировать: без аннотации остаётся только
        # название. Интерфейс показывает их списком, чтобы «нет фрагментов» не
        # выглядело как «ничего не нашлось».
        "found_records": [
            {
                "title": str(record.get("title") or ""),
                "url": str(record.get("url") or ""),
                "source": str(record.get("source") or ""),
                "published": str(record.get("published") or ""),
                "venue": str(record.get("venue") or ""),
            }
            for record in records
        ][:40],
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
    use_model_queries: bool = True,
    preset: str = DEFAULT_PRESET,
    refusal_threshold: float | None = None,
    min_similarity: float = 0.0,
) -> dict[str, Any]:
    """Retrieve, optionally generate, then verify citations — always return both.

    ``use_model_queries`` включает второй поиск: модель формулирует английские
    запросы, и по ним делается дополнительный проход по источникам.
    """
    retrieved = retrieve_fragments(
        question,
        date_from=date_from,
        date_to=date_to,
        rows=rows,
        offline=offline,
        session_llm_config=session_llm_config,
        use_model_queries=use_model_queries,
        preset=preset,
        refusal_threshold=refusal_threshold,
        min_similarity=min_similarity,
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

    if result.get("refusal_code") in {"alarm", "out_of_scope"}:
        result["is_refusal"] = True
        if result.get("alarm"):
            result["answer"] = ("Запрос остановлен: обнаружен тревожный признак «"
                + result["alarm"] + "». Поиск и модель не вызывались. "
                "Не используйте справочник для оценки состояния; срочно обратитесь за медицинской помощью, "
                "при непосредственной опасности вызовите экстренную службу.")
        else:
            result["answer"] = ("Нет ответа: вопрос относится к категории «"
                + result["out_of_scope"]["label"] + "» вне назначения системы. "
                "Поиск и модель не вызывались.")
        result["answer_trusted"] = False
        return result

    if not fragments:
        result["answer"] = (
            "Во фрагментах нет ответа: по этому запросу релевантные источники не найдены. "
            "Уточните формулировку, добавьте МНН или английский эквивалент, расширьте диапазон дат."
        )
        if result.get("context", {}).get("dropped_similarity"):
            result["answer"] = (
                "Отобранные фрагменты не прошли минимальный порог сходства с вопросом. "
                "Попробуйте снизить порог или уточнить вопрос."
            )
        elif result.get("records_found"):
            # Записи есть, а цитируемых фрагментов нет — это другой диагноз, и его
            # нужно назвать, иначе всё выглядит как «ничего не нашлось».
            result["answer"] = (
                f"Источники вернули {result['records_found']} записей, но ни одна не дала цитируемого "
                "текста: у записей нет аннотации, а из одного названия фрагмент не собрать. "
                "Ниже — список найденных записей со ссылками; откройте первоисточник."
            )
        # «Не найдено» — проверяемое утверждение о выдаче, а не медицинский тезис.
        annotate_answer(result, fragments)
        result["answer_trusted"] = True
        return result

    if result.get("refused"):
        # Отказ лучше ложной уверенности. Модель не вызывается намеренно: если
        # опоры нет, пересказ только добавит уверенности там, где её быть не должно.
        #
        # Все три формулировки начинаются с «нет ответа» и объясняют выдачу, а не
        # рассуждают о медицине. Это не стилистика: проверка утверждений
        # (`claim_check`) отличает объяснение о выдаче от утверждения о факте и
        # не штрафует за него. Как только отказ начинает рассуждать, он попадает
        # в тот же контроль, что и обычный ответ, — и это правильно.
        scope = result.get("out_of_scope") or {}
        if scope:
            # Вопрос вне назначения — не «низкая опора», а другой предмет. Причина
            # называется прямо, иначе врач решит, что поиск сломан.
            result["answer"] = (
                "Во фрагментах нет ответа: вопрос относится к категории "
                f"«{scope['label']}», и система его не покрывает — {scope['why']}. "
                "Пересказ не выполняется: найденные записи касаются темы лишь частично. "
                "Что можно сделать: переформулировать вопрос про эффект, рекомендации или "
                "ограничения метода либо воспользоваться профильным сервисом."
            )
            result["llm_used"] = False
            result["llm_error"] = f"отказ: вопрос вне назначения ({scope['id']})"
        else:
            # Текст собирается из настоящей причины. Раньше он всегда говорил
            # про проценты терминов и при опоре 100% противоречил сам себе.
            result["answer"] = (
                "Во фрагментах нет ответа на этот вопрос. "
                + (result.get("refusal_reason") or "")
                + " Пересказ не выполняется намеренно, чтобы не выдать частичное "
                "совпадение за ответ. Что можно сделать: уточнить формулировку, "
                "указать МНН или класс препарата, расширить диапазон дат или "
                "проверить другой источник."
            )
            result["llm_used"] = False
            code = result.get("refusal_code") or ""
            result["llm_error"] = {
                "topic_missing": "отказ: тема вопроса не найдена в источниках",
                "weak_lexical": "отказ: низкая лексическая опора найденных фрагментов",
                "weak_concepts": "отказ: понятия вопроса раскрыты частично",
            }.get(code, "отказ: нет опоры в найденных фрагментах")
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
