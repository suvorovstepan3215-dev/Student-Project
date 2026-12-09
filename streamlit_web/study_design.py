"""Дизайн исследования по тексту фрагмента и приоритет доказательства.

Зачем это отдельным модулем. Раньше распознавание дизайна жило внутри
`eval_hard.py`, то есть только в оценке. Как только приоритет понадобился в
боевом поиске, появился бы второй экземпляр правила — и метрика снова начала
бы описывать не тот путь, что видит врач (в этом проекте так уже было дважды:
с расчётом опоры и с расширением запроса).

Здесь правило одно для обоих, и тест проверяет, что оценка и поиск вызывают
его, а не свою копию.

Граница честности: дизайн выводится регуляркой по словам. «Randomized» внутри
обзора засчитается как РКИ. Это не разметка качества исследования, а грубый
приоритет «протокол без результатов не должен стоять выше РКИ».
"""

from __future__ import annotations

import re

# Порядок важен: первое совпадение выигрывает, кроме `no_results`, который
# перекрывает всё (протокол без результатов — не доказательство эффекта).
PATTERNS: tuple[tuple[str, str], ...] = (
    ("meta_analysis", r"meta-analys|метаанализ|systematic review|систематическ\w+ обзор"),
    ("rct", r"randomi[sz]ed|рандомизирован|pragmatic trial|прагматичн"),
    ("observational", r"cohort|когорт|observational|наблюдательн"),
    # «case series» и «case report» — с необязательным множественным числом:
    # без него «case series» не совпадало («cases» ≠ «case»), и разбор клинических
    # случаев считался обычным исследованием с неопределённым дизайном.
    ("weak", r"case series|case report|case reports|серия случаев|серии случаев|"
             r"клиническ\w+ случай|комментар|commentary"),
    ("no_results", r"набор продолжается|не опубликованы|results not"),
)

# Сила дизайна: чем выше, тем весомее доказательство эффекта.
STRENGTH: dict[str, int] = {
    "meta_analysis": 4,
    "rct": 3,
    "observational": 2,
    "unspecified": 1,
    "weak": 1,
    "no_results": 0,
}

# Вопросы про эффект: только на них приоритет доказательства осмыслен.
# На вопрос «какой исход был первичным» сильное исследование не обязательно
# лучше — там важна деталь, а не дизайн.
EFFECT_QUESTION = re.compile(
    r"снижа|влия|помога|защища|уменьша|улучша|эффект|эффективн|сравн|риск|"
    r"reduce|lower|effect|improv|prevent|benefit",
    re.IGNORECASE,
)


def design_of(text: str) -> str:
    """Название дизайна по тексту фрагмента (название + аннотация).

    Выбирается самый сильный распознанный дизайн, а не первый: сравнение идёт по
    силе, а не по порядку таблицы. Отдельно назван случай `weak` — у него та же
    сила, что у «дизайн не указан», и через сравнение по силе он не выбирался
    бы никогда, хотя «серия случаев» — это именно он.
    """
    lowered = str(text or "").lower()
    best = "unspecified"
    for name, pattern in PATTERNS:
        if not re.search(pattern, lowered):
            continue
        if name == "weak" or STRENGTH[name] > STRENGTH[best]:
            best = name
    # «Результаты не опубликованы» перекрывает любой дизайн: протокол без
    # результатов не доказывает эффект, каким бы ни был заявленный дизайн.
    if re.search(PATTERNS[-1][1], lowered):
        return "no_results"
    return best


def strength_of(fragment: dict) -> int:
    return STRENGTH[design_of(f"{fragment.get('title', '')} {fragment.get('text', '')}")]


def is_effect_question(question: str) -> bool:
    return bool(EFFECT_QUESTION.search(str(question or "")))


def rerank(fragments: list[dict], question: str) -> list[dict]:
    """Стабильно переставить фрагменты: сильнее доказательство — выше.

    Сортировка именно стабильная: при равном дизайне сохраняется порядок
    гибридного поиска, поэтому переранжирование не ломает то, что уже хорошо
    отсортировано по релевантности.
    """
    if not fragments or not is_effect_question(question):
        return fragments
    return sorted(fragments, key=strength_of, reverse=True)
