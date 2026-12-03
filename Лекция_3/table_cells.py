"""Приведение ячеек таблицы к видам, которые Streamlit умеет показать.

Зачем отдельный модуль. Streamlit отдаёт таблицу в Arrow, а Arrow требует,
чтобы колонка была одного типа. Наши строки таблиц собираются из полей отчёта,
и там естественно смешано разное:

* `tests.passed` — `None` в быстром режиме и число в полном;
* порог метрики — `значение` (число), `0` или строка «все», когда порог не
  числовой;
* латентность — число или `None`, если прогонов не было.

Пока это смешано, Arrow падает с `ArrowTypeError`, и Streamlit показывает на
месте таблицы ошибку. Пользователь видит не «нет данных», а поломку интерфейса,
и это ровно тот случай, когда ошибка не видна ни в тестах, ни в harness: отчёт
корректен, сломан только показ.

Правило здесь одно и оно объяснимое: **в одной таблице одна колонка имеет один
тип**. Числа остаются числами (их можно сортировать и сравнивать), текстовые
значения уходят в текст с явной пометкой. `None` — это не ноль и не пустая
строка: ноль означал бы измеренное нулевое значение, а пустая строка — потерю
информации. Поэтому у `None` своё представление — «—».
"""

from __future__ import annotations

from typing import Any, Iterable, Mapping

#: Чем показывается отсутствующее значение. Одна строка на весь интерфейс,
#: чтобы «—» не превращалось местами в «нет данных», местами в пустоту.
MISSING = "—"


def is_number(value: Any) -> bool:
    """Настоящее число, но не `bool`.

    `bool` — подкласс `int`, и `True` в числовой колонке выглядел бы как 1.
    Для «да/нет» есть отдельное представление.
    """
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def numeric_cell(value: Any) -> float | None:
    """Значение для числовой колонки: число или `None`.

    Структурированные и текстовые значения в числовую колонку не попадают:
    иначе Arrow снова смешает типы. Вызывающий код решает, нужна ли ему такая
    колонка, по `all_numeric`.
    """
    return float(value) if is_number(value) else None


def text_cell(value: Any) -> str:
    """Значение для текстовой колонки: всегда строка, `None` — «—»."""
    if value is None:
        return MISSING
    if isinstance(value, bool):
        return "да" if value else "нет"
    if isinstance(value, float):
        # 0.825 вместо 0.8249999999999999: хвосты двоичной дроби в таблице
        # читаются как шум.
        return f"{value:g}" if value == int(value) else f"{value:.4g}"
    return str(value)


def all_numeric(values: Iterable[Any]) -> bool:
    """Все ли значения — числа. Пустая колонка числовой не считается."""
    items = [value for value in values if value is not None]
    return bool(items) and all(is_number(value) for value in items)


def rows_for_table(rows: Iterable[Mapping[str, Any]], *, numeric: Iterable[str] = ()) -> list[dict[str, Any]]:
    """Строки, которые Arrow принимает без приведения типов.

    `numeric` — имена колонок, которые должны остаться числами. Колонка
    остаётся числовой, только если **все** её значения числа (или `None`):
    одно текстовое значение переводит колонку в текст целиком, и это лучше,
    чем терять это значение или падать на показе.
    """
    materialized = [dict(row) for row in rows]
    if not materialized:
        return []
    keep_numeric = set(numeric)
    # Решаем по всей колонке сразу: тип выбирается для таблицы, а не для строки.
    for column in {key for row in materialized for key in row}:
        values = [row.get(column) for row in materialized]
        if column in keep_numeric and all_numeric(values):
            continue
        for row in materialized:
            row[column] = text_cell(row.get(column))
    return materialized
