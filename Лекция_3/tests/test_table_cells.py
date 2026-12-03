"""Таблицы интерфейса: смешанные типы не должны ломать показ.

Найдено запуском экрана, а не чтением кода: Streamlit отдаёт таблицу в Arrow,
Arrow требует одного типа на колонку, а наши таблицы собираются из полей
отчёта — там рядом стоят число и строка «все», а в значении бывает `None`.
Пока это не приведено к одному типу, Streamlit показывает на месте таблицы
ошибку `ArrowTypeError`.

Почему это не косметика: таблица метрик — то, на что смотрят, чтобы решить
«годно или нет». Вместо неё была поломка, и ни тесты, ни harness её не видели,
потому что отчёт корректен — сломан только показ.

Проверки ниже держат три обещания:

1. таблица **принимается** Arrow на настоящем отчёте harness, а не на выдумке;
2. `None` не превращается ни в ноль, ни в пустую строку — у него своё «—»;
3. числа остаются числами там, где вся колонка числовая: иначе теряется
   сортировка и сравнение с порогом глазами.
"""

import json
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import table_cells  # noqa: E402

ROOT = HERE.parents[1]
REPORT = ROOT / "governance" / "harness_report.json"


# ------------------------------------------------------------- одиночные ячейки
def test_missing_is_a_dash_not_zero_and_not_empty():
    """`None` — это «—».

    Ноль означал бы измеренное нулевое значение, пустая строка — потерю
    информации. Оба варианта врут о том, что измерение было.
    """
    assert table_cells.text_cell(None) == "—"
    assert table_cells.MISSING == "—"


def test_booleans_read_as_yes_and_no():
    """`True`/`False` — это «да»/«нет», а не 1 и 0.

    В таблице «ok» читают глазами; единица там выглядит как счётчик.
    """
    assert table_cells.text_cell(True) == "да"
    assert table_cells.text_cell(False) == "нет"


def test_bool_is_not_a_number_for_the_helper():
    """`bool` не считается числом, хотя в Python он подкласс `int`.

    Иначе `True` попал бы в числовую колонку и стал бы единицей.
    """
    assert table_cells.is_number(True) is False
    assert table_cells.is_number(1) is True
    assert table_cells.is_number(0.5) is True
    assert table_cells.is_number("1") is False


def test_floats_have_no_binary_tail():
    """0.8254 не печатается как 0.8254000000000001."""
    assert table_cells.text_cell(0.8254) == "0.8254"
    assert table_cells.text_cell(1.0) == "1"
    assert table_cells.text_cell(0.1 + 0.2) == "0.3"


def test_text_values_are_kept_as_text():
    """Строки остаются собой, в том числе русские и со знаком процента."""
    assert table_cells.text_cell("все") == "все"
    assert table_cells.text_cell("53%") == "53%"
    assert table_cells.text_cell("") == ""


def test_numeric_cell_returns_none_for_non_numbers():
    """В числовую колонку текст не попадает: он вернёт `None`."""
    assert table_cells.numeric_cell(3) == 3.0
    assert table_cells.numeric_cell(2.5) == 2.5
    assert table_cells.numeric_cell("3") is None
    assert table_cells.numeric_cell(None) is None


def test_all_numeric_ignores_missing_but_not_text():
    """Колонка «числовая», если все значения числа; `None` не мешает, текст — мешает."""
    assert table_cells.all_numeric([1, 2.5, None]) is True
    assert table_cells.all_numeric([1, "два"]) is False
    assert table_cells.all_numeric([None, None]) is False, "пустая колонка не числовая"
    assert table_cells.all_numeric([]) is False


# ------------------------------------------------------------------ таблица
def test_an_all_text_column_becomes_text_and_missing_stays_a_dash():
    """Колонка с числом и строкой становится текстовой, `None` остаётся «—»."""
    rows = table_cells.rows_for_table(
        [
            {"метрика": "tests.passed", "порог": 0.9},
            {"метрика": "latency.p95_ms", "порог": "все"},
            {"метрика": "mcp.tools", "порог": None},
        ]
    )
    assert [row["порог"] for row in rows] == ["0.9", "все", "—"]
    assert all(isinstance(row["порог"], str) for row in rows)


def test_a_fully_numeric_column_stays_numeric_when_asked():
    """Запрошенная числовая колонка остаётся числами, если вся числовая."""
    rows = table_cells.rows_for_table(
        [{"значение": 0.825}, {"значение": 1}, {"значение": None}], numeric=["значение"]
    )
    assert rows[0]["значение"] == 0.825
    assert isinstance(rows[0]["значение"], float)
    assert rows[2]["значение"] is None, "отсутствие остаётся отсутствием"


def test_a_numeric_column_with_one_text_value_falls_back_to_text():
    """Одно текстовое значение переводит колонку в текст целиком.

    Лучше сохранить значение и потерять сортировку, чем уронить таблицу.
    """
    rows = table_cells.rows_for_table(
        [{"значение": 1}, {"значение": "нет данных"}], numeric=["значение"]
    )
    assert [row["значение"] for row in rows] == ["1", "нет данных"]


def test_columns_are_typed_independently():
    """Числовая колонка не становится текстовой из-за соседней текстовой."""
    rows = table_cells.rows_for_table(
        [{"n": 1, "комментарий": "ок"}, {"n": 2, "комментарий": None}], numeric=["n"]
    )
    # Целое остаётся целым: приводить его к float незачем, Arrow принимает оба.
    assert isinstance(rows[0]["n"], (int, float)) and not isinstance(rows[0]["n"], str)
    assert rows[1]["комментарий"] == "—"


def test_mixed_int_and_float_in_one_column_is_still_arrow_ok():
    """Целые и дробные в одной числовой колонке Arrow принимает."""
    pa = pytest.importorskip("pyarrow")
    rows = table_cells.rows_for_table([{"n": 1}, {"n": 2.5}], numeric=["n"])
    assert pa.Table.from_pylist(rows).num_rows == 2


def test_missing_keys_do_not_break_the_row():
    """Разные наборы ключей в строках — не падение: отсутствие это «—»."""
    rows = table_cells.rows_for_table([{"a": 1}, {"b": "текст"}])
    assert rows[0]["b"] == "—"
    assert rows[1]["a"] == "—"


def test_empty_input_gives_empty_output():
    """Пустой список строк — пустой результат, а не исключение."""
    assert table_cells.rows_for_table([]) == []


def test_input_rows_are_not_mutated():
    """Исходные словари не меняются: их может читать вызывающий код."""
    source = [{"x": None}]
    table_cells.rows_for_table(source)
    assert source[0]["x"] is None


# ------------------------------------------- настоящий отчёт, а не выдумка
def _report_rows():
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    return [
        {
            "метрика": item["metric"],
            "значение": item["value"],
            "порог": item["threshold"],
            "ok": "да" if item["ok"] else "FAIL",
        }
        for item in report.get("checks", [])
    ]


def test_the_real_harness_report_is_arrow_serialisable():
    """Настоящий отчёт проходит через Arrow без ошибок типов.

    Это тот самый случай, который падал: в колонке «порог» число и «все».
    Проверяется на файле из репозитория, поэтому тест поймает и будущую
    метрику с нечисловым порогом.
    """
    pa = pytest.importorskip("pyarrow", reason="Arrow нужен самому Streamlit")
    rows = table_cells.rows_for_table(_report_rows())
    assert rows, "отчёт не должен быть пустым"
    table = pa.Table.from_pylist(rows)
    assert table.num_rows == len(rows)


def test_the_real_report_keeps_every_metric_and_its_verdict():
    """После приведения ни одна метрика и ни один вердикт не теряется."""
    rows = table_cells.rows_for_table(_report_rows())
    original = _report_rows()
    assert [row["метрика"] for row in rows] == [row["метрика"] for row in original]
    assert [row["ok"] for row in rows] == [row["ok"] for row in original]


def test_missing_value_in_the_real_report_is_shown_as_a_dash():
    """Если в отчёте есть `None` (быстрый режим), в таблице это «—», а не пустота."""
    rows = table_cells.rows_for_table(
        [{"метрика": "tests.passed", "значение": None, "порог": "все", "ok": "да"}]
    )
    assert rows[0]["значение"] == "—"
