"""Сборка двух пакетов для экрана врача — без Streamlit.

Почему отдельным модулем. Пока сборка жила прямо в `ui/app.py`, её нельзя было
проверить тестом: `AppTest` проверяет виджеты, а не содержимое пакета. Здесь
логика отделена от отрисовки, поэтому тест может спросить «названа ли причина
отказа», не поднимая страницу. Отрисовка остаётся в `ui/app.py` и только
показывает то, что вернул этот модуль.

Числа и правила берутся из боевого пайплайна (`answer_with_rag`), а не
пересчитываются здесь: иначе экран и оценка снова разошлись бы — ровно та
ошибка, из-за которой пришлось переделывать `eval_hard`.
"""

from __future__ import annotations

from datetime import date
from typing import Any


def build_packages(question: str) -> dict[str, Any]:
    """Два пакета на один вопрос: что собрала система и что было бы без неё."""
    from agent_harness import mask_text
    from evidence_index import build_index
    from evidence_rag import _demo_records, answer_with_rag

    masked = mask_text(question)
    result = answer_with_rag(
        question,
        date_from=date(2000, 1, 1),
        date_to=date.today(),
        use_llm=False,
        offline=True,
    )
    agent_fragments = [
        {
            "n": fragment.get("rank"),
            "title": fragment.get("title"),
            "source": fragment.get("source"),
            "published": fragment.get("published"),
            "url": fragment.get("url"),
            "text": fragment.get("text"),
        }
        for fragment in (result.get("fragments") or [])
    ]

    # Базовый пакет: тот же корпус, но порядок источника и без отказа. Это то,
    # что врач получил бы без системы, — с ним и сравниваем.
    index = build_index(_demo_records())
    baseline_fragments = [
        {
            "n": number,
            "title": chunk.title,
            "source": chunk.source,
            "published": chunk.published,
            "url": chunk.url,
        }
        for number, chunk in enumerate(list(index.chunks)[:4], start=1)
    ]

    out_of_scope = result.get("out_of_scope") or {}
    concepts = result.get("concept_support") or {}
    open_questions = []
    if result.get("refused") and out_of_scope:
        open_questions.append(f"Вопрос вне назначения: {out_of_scope['label']}.")
    if result.get("refused") and concepts.get("missing_required"):
        # Причина отказа называется по понятиям, а не одной цифрой: врач должен
        # видеть, ЧЕГО не хватает в источниках, иначе отказ выглядит поломкой.
        missing = ", ".join(concepts["missing_required"][:4])
        open_questions.append(f"В источниках нет понятия: {missing}. Это и есть причина отказа.")
    if result.get("refused") and not out_of_scope and not concepts.get("missing_required"):
        open_questions.append("Ответа в источниках нет — нужен другой запрос или другой источник.")
    if (result.get("citation_check") or {}).get("ok") is False:
        open_questions.append("Проверка цитат не прошла: часть ссылок не подтверждена.")
    for warning in result.get("warnings") or []:
        if "устар" in str(warning).casefold():
            open_questions.append(str(warning))

    return {
        "masked_question": masked,
        "agent": {
            "status": "отказ" if result.get("refused") else "ответ",
            "support": result.get("support"),
            # Оба сигнала рядом: слова и понятия. Одна цифра не объясняет, почему
            # система молчит, и выглядит как «она не нашла то, что нашла».
            "concept_support": concepts.get("score"),
            "missing_concepts": list(concepts.get("missing_required") or []),
            "answer": result.get("answer") or "",
            "fragments": agent_fragments,
            "citations_ok": (result.get("citation_check") or {}).get("ok"),
        },
        "baseline": {"fragments": baseline_fragments},
        "open_questions": open_questions
        or ["Открытых вопросов не найдено. Проверьте выдачу самостоятельно."],
    }
