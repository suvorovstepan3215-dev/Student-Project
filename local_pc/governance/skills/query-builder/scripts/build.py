#!/usr/bin/env python3
"""query-builder: build search terms from a doctor's question. Pure function, no network.

Reads ``{"question": "..."}`` from stdin and writes JSON to stdout. The logic is
the project's own dictionary, not a model: a curator list of 47 MNN, 12 drug
classes and 10 conditions. That is the point — the skill shows what the system
will actually send to PubMed, not what a model thinks it should send.

Отдельный файл, а не импорт `evidence_rag.build_query_terms`, потому что скилл
работает в своём процессе и не должен тянуть за собой Streamlit-окружение,
сеть и настройки моделей. Дублирование здесь осознанное и проверяется тестом:
`test_query_builder_stays_in_step_with_the_rag` сравнивает оба ответа.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

MAX_TERMS = 8
MAX_TERM_CHARS = 100
# Символы, которыми можно дописать в чужой поисковый запрос свою логику.
FORBIDDEN = set('"[]{}()<>|=+&!^*~:;\\')
STOPWORDS = {
    "что", "как", "какие", "какой", "где", "когда", "почему", "зачем", "чем",
    "известно", "влияет", "влияние", "данные", "данных", "есть", "это", "при",
    "для", "или", "об", "обо", "по", "на", "в", "во", "с", "со", "и", "а",
    "ли", "бы", "не", "нет", "врач", "врача", "пациент", "пациента",
    "исследование", "исследования", "литература", "литературе", "расскажи",
    "покажи", "подскажи", "может", "можно", "нужно", "следует", "the", "of",
    "and", "in", "for", "with", "what", "which", "is", "are", "does", "do",
}


def _norm(value: str) -> str:
    return re.sub(r"\s+", " ", str(value or "").casefold().replace("ё", "е")).strip()


def _clean_term(value: str) -> str:
    """One safe search term: no quotes/brackets/operators, bounded length."""
    text = "".join(
        char for char in str(value or "") if char not in FORBIDDEN and (char.isalnum() or char.isspace() or char in "-/")
    )
    text = re.sub(r"\s+", " ", text).strip(" -—,.;:•*\t")
    if len(text) > MAX_TERM_CHARS:
        text = text[:MAX_TERM_CHARS].rsplit(" ", 1)[0]
    return text


def _ru_forms(word: str) -> list[str]:
    """Падежные формы русского слова без морфологического словаря.

    Тот же приём, что в `drug_entity._ru_forms`: основа плюс типичные окончания.
    Он даёт ложные формы, но для поиска подстроки это безопаснее, чем пропустить
    «влияние метформина» целиком.
    """
    if len(word) < 4:
        return [word]
    stem = word[:-1] if word[-1] in "аеёиоуыэюяьй" else word
    endings = ("", "а", "ом", "ем", "е", "у", "ю", "ой", "ый", "ия", "ии", "ов", "ах", "ами")
    forms = [stem + ending for ending in endings]
    return list(dict.fromkeys([word, *forms]))


def _dictionary(project_dir: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Import the curated dictionary without importing the network stack.

    `drug_entity` импортируется только на уровне данных: он не ходит в сеть и не
    читает конфиг. Иначе скилл тянул бы за собой scraper/pandas. Путь к проекту
    добавляется здесь же: до этого импорта его в sys.path ещё нет.
    """
    if str(project_dir) not in sys.path:
        sys.path.insert(0, str(project_dir))
    import drug_entity

    return list(drug_entity.CURATED_DRUGS), [*drug_entity.TERM_CLASSES, *drug_entity.CONDITION_CLASSES]


def build(question: str, *, project_dir: Path | None = None) -> dict[str, Any]:
    question = str(question or "").strip()
    if not question:
        return {"status": "error", "error": "Пустой вопрос.", "terms": []}
    if len(question) > 1000:
        return {"status": "error", "error": "Вопрос длиннее 1000 символов.", "terms": []}

    drugs, classes = _dictionary(project_dir or Path(os.environ.get("SKILL_PROJECT_DIR", ".")))
    haystack = _norm(question)

    entities: list[dict[str, Any]] = []
    for entry in drugs:
        names = [entry.get("mnn", ""), entry.get("mnn_ru", ""), *entry.get("synonyms", [])]
        for name in names:
            normalized = _norm(name)
            if len(normalized) < 4:
                continue
            if any(
                re.search(rf"(?<!\w){re.escape(form)}(?!\w)", haystack, flags=re.UNICODE)
                for form in _ru_forms(normalized)
            ):
                entities.append(
                    {
                        "mnn": entry.get("mnn", ""),
                        "mnn_ru": entry.get("mnn_ru", ""),
                        "matched": name,
                    }
                )
                break

    matched_classes: list[dict[str, Any]] = []
    for entry in classes:
        for term in [*entry.get("ru", []), *entry.get("en", [])]:
            normalized = _norm(term)
            if len(normalized) < 3:
                continue
            if re.search(rf"(?<!\w){re.escape(normalized)}(?!\w)", haystack):
                matched_classes.append(
                    {
                        "id": entry.get("id", ""),
                        "label": entry.get("label", ""),
                        "matched": term,
                        "en": list(entry.get("en", [])),
                        "ru": list(entry.get("ru", [])),
                    }
                )
                break

    terms: list[str] = []

    def add(value: str) -> None:
        text = _clean_term(value)
        if text and _norm(text) not in {_norm(item) for item in terms}:
            terms.append(text)

    # Английская форма важнее: литература индексируется по-английски.
    for entity in entities:
        add(entity["mnn"])
        add(entity["mnn_ru"])
    for entry in matched_classes:
        for value in entry["en"][:2]:
            add(value)
        for value in entry["ru"][:1]:
            add(value)

    source = "dictionary"
    if not terms:
        # Ничего не распознали: ищем по содержательной части вопроса. Обрезаем
        # по границе слова, чтобы не отправлять в базу половину термина.
        words = [word for word in re.findall(r"[\w\-]+", question) if _norm(word) not in STOPWORDS]
        fallback = _clean_term(" ".join(words[:6]))
        if fallback:
            terms.append(fallback)
        source = "fallback"

    recognized = {_norm(term) for term in terms}
    words_in_question = [word for word in re.findall(r"[\w\-]{4,}", question)]
    unrecognized = [
        word
        for word in words_in_question
        if _norm(word) not in STOPWORDS
        and not any(_norm(word) in term or term in _norm(word) for term in recognized)
    ]

    notes: list[str] = []
    if source == "fallback":
        notes.append(
            "Словарь не распознал ни препарат, ни тему: запрос собран из слов вопроса. "
            "На английской базе это часто даёт ноль записей — добавьте МНН латиницей."
        )
    if entities:
        notes.append("Препарат распознан по курируемому словарю МНН; словарь не исчерпывающий.")
    if unrecognized:
        notes.append("Не распознано словарём: " + ", ".join(unrecognized[:5]) + ".")

    return {
        "status": "ok",
        "question": question,
        "terms": terms[:MAX_TERMS],
        "entities": entities,
        "classes": [
            {"id": entry["id"], "label": entry["label"], "matched": entry["matched"]}
            for entry in matched_classes
        ],
        "unrecognized": unrecognized[:10],
        "source": source,
        "notes": notes,
        "not_clinical_advice": True,
    }


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except ValueError:
        print(json.dumps({"status": "error", "error": "на входе не JSON", "terms": []}, ensure_ascii=False))
        return 2
    result = build(str(payload.get("question") or ""))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
