"""Служебные функции: даты, DOI, история и запись настроек.

Почему это не «мелочи». Здесь три вещи, ошибка в которых видна не сразу:

* **диапазон дат** — врач получает выдачу «за неделю», и если граница считается
  неверно, часть источников молча выпадает. Проверяются концы месяца, года и
  високосный февраль: именно там ручная арифметика ломается;
* **история запросов** — файл общий на несколько процессов и переписывается
  целиком, поэтому нужен атомарный replace; повреждённый файл не должен
  ронять поиск;
* **настройки модели** — единственное место, где UI пишет конфиг. Ключи должны
  отсекаться, а не сохраняться «на всякий случай».

Сеть не нужна: всё локальное.
"""

import json
import sys
from datetime import date
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import utils  # noqa: E402


# ------------------------------------------------------------------ даты
def test_week_range_is_seven_days_including_today():
    """«Неделя» — это семь календарных дней, включая последний.

    Классическая ошибка — вычесть шесть и получить семь, или вычесть семь и
    получить восемь с половиной. Проверяется число дней, а не формула.
    """
    start, end = utils.resolve_date_range("week", today=date(2026, 3, 10))
    assert end == date(2026, 3, 10)
    assert (end - start).days == 6


def test_month_range_handles_short_months():
    """31 марта минус месяц — это 28 февраля, а не 3 марта.

    Наивное вычитание месяца даёт несуществующую дату и выбрасывает исключение
    уже в интерфейсе. Здесь проверяется подрезка до последнего дня месяца.
    """
    start, end = utils.resolve_date_range("month", today=date(2026, 3, 31))
    assert end == date(2026, 3, 31)
    assert start == date(2026, 2, 28)


def test_month_range_handles_leap_february():
    """В високосный год подрезка — 29 февраля."""
    start, _ = utils.resolve_date_range("month", today=date(2024, 3, 31))
    assert start == date(2024, 2, 29)


def test_month_range_crosses_the_year_boundary():
    """Январь минус месяц — декабрь предыдущего года."""
    start, _ = utils.resolve_date_range("month", today=date(2026, 1, 15))
    assert start == date(2025, 12, 15)


def test_explicit_from_date_wins_over_the_preset():
    """Явная граница не игнорируется и не смешивается с пресетом.

    Иначе врач выберет «с 2020 года», а получит неделю — и не поймёт почему.
    """
    start, end = utils.resolve_date_range(
        "week", date_from=date(2020, 1, 1), today=date(2026, 3, 10)
    )
    assert (start, end) == (date(2020, 1, 1), date(2026, 3, 10))


def test_explicit_to_date_is_respected():
    """Явная верхняя граница тоже сохраняется."""
    _, end = utils.resolve_date_range("week", date_to=date(2025, 6, 1), today=date(2026, 3, 10))
    assert end == date(2025, 6, 1)


def test_reversed_range_is_refused_with_a_readable_message():
    """Перевёрнутый диапазон — ошибка, и текст говорит, что именно не так."""
    with pytest.raises(ValueError, match="не позже"):
        utils.resolve_date_range("week", date_from=date(2026, 5, 1), today=date(2026, 3, 1))


def test_unknown_preset_is_refused_not_silently_defaulted():
    """Неизвестный пресет — ошибка, а не тихая подмена неделей."""
    with pytest.raises(ValueError, match="диапазон"):
        utils.resolve_date_range("year", today=date(2026, 3, 1))


# ------------------------------------------------------------------- DOI
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("10.1000/XYZ", "10.1000/xyz"),
        ("https://doi.org/10.1000/ABC", "10.1000/abc"),
        ("http://dx.doi.org/10.1000/ABC", "10.1000/abc"),
        ("doi: 10.1000/abc", "10.1000/abc"),
        ("DOI:10.1000/abc", "10.1000/abc"),
        ("  10.1000/abc.  ", "10.1000/abc"),
        ("10.1000/abc,", "10.1000/abc"),
        ("10.1000/abc;", "10.1000/abc"),
        ("", ""),
        (None, ""),
    ],
)
def test_doi_normalisation_removes_prefix_and_trailing_punctuation(raw, expected):
    """DOI приходит в пяти видах, а сравнение должно быть одно.

    Префикс ссылки и точка в конце — самые частые причины, по которым один и
    тот же DOI считался двумя разными записями.
    """
    assert utils.normalize_doi(raw) == expected


def test_duplicate_doi_map_lists_only_real_duplicates():
    """В карту попадают только DOI, встретившиеся больше одного раза."""
    items = [
        {"doi": "10.1/a", "identifier": "pmid:1"},
        {"doi": "https://doi.org/10.1/A", "identifier": "pmid:2"},
        {"doi": "10.1/b", "identifier": "pmid:3"},
        {"doi": "", "identifier": "pmid:4"},
        {"identifier": "pmid:5"},
        "не словарь",
    ]
    duplicates = utils.duplicate_doi_map(items)
    assert list(duplicates) == ["10.1/a"]
    assert duplicates["10.1/a"] == ["pmid:1", "pmid:2"]


def test_duplicate_doi_map_tolerates_garbage_input():
    """Функция не падает на не-списке и на не-словарях."""
    assert utils.duplicate_doi_map(None) == {}
    assert utils.duplicate_doi_map("строка") == {}
    assert utils.duplicate_doi_map([1, 2, None]) == {}


# ---------------------------------------------------------------- сортировка
def test_sort_by_date_puts_newest_first_and_keeps_missing_dates_last():
    """Сортировка по дате: новые сверху, записи без даты не всплывают наверх."""
    items = [
        {"identifier": "a", "published": "2020"},
        {"identifier": "b", "published": "2024"},
        {"identifier": "c"},
    ]
    order = [item["identifier"] for item in utils.sort_items(items, "date")]
    assert order == ["b", "a", "c"]


def test_sort_by_citations_is_stable_for_equal_counts():
    """При равной цитируемости порядок стабилен — иначе отчёт «поехал бы» сам."""
    items = [
        {"identifier": "a", "cited_by_count": 5, "published": "2020"},
        {"identifier": "b", "cited_by_count": 5, "published": "2021"},
        {"identifier": "c", "cited_by_count": 9, "published": "2019"},
    ]
    first = [item["identifier"] for item in utils.sort_items(items, "cited")]
    second = [item["identifier"] for item in utils.sort_items(items, "cited")]
    assert first == second
    assert first[0] == "c"


def test_cited_value_survives_broken_data():
    """Испорченная цитируемость считается нулём, а не роняет сортировку."""
    items = [
        {"identifier": "a", "cited_by_count": "много"},
        {"identifier": "b", "cited_by_count": None},
        {"identifier": "c", "cited_by_count": "12"},
    ]
    order = [item["identifier"] for item in utils.sort_items(items, "cited")]
    assert order[0] == "c"


# ------------------------------------------------------------ порог цитирования
def test_citation_filter_keeps_records_without_metric():
    """Источники без метрики цитируемости (Минздрав) не скрываются.

    Иначе фильтр «от 10 цитирований» выбросил бы клинические рекомендации —
    то есть ровно то, что нужнее всего врачу.
    """
    items = [
        {"identifier": "kr", "cited_by_count": None},
        {"identifier": "low", "cited_by_count": 1},
        {"identifier": "high", "cited_by_count": 50},
        {"identifier": "broken", "cited_by_count": "?"},
    ]
    kept = [item["identifier"] for item in utils.filter_by_min_citations(items, 10)]
    assert kept == ["kr", "high", "broken"]


def test_citation_filter_with_broken_threshold_keeps_everything():
    """Нечисловой порог трактуется как ноль — фильтр не должен всё стереть."""
    items = [{"identifier": "a", "cited_by_count": 0}]
    assert utils.filter_by_min_citations(items, "abc") == items
    assert utils.filter_by_min_citations(items, -5) == items


# ------------------------------------------------------------------- токены
def test_topic_tokens_keep_a_number_glued_to_its_term():
    """«ГПП-1» — один токен, а не «ГПП» и «1».

    Разорвав термин, мы требуем от текста «есть цифра 1» — и под тему попадают
    COVID-19 и «step 1». Дефис рядом с цифрой остаётся внутри термина.
    """
    assert utils.topic_tokens("  ГПП-1  агонисты ") == ["ГПП-1", "агонисты"]
    assert utils.topic_tokens("омега-3") == ["омега-3"]
    assert utils.topic_tokens("COVID-19 вакцина") == ["COVID-19", "вакцина"]


def test_topic_tokens_split_a_hyphen_between_two_words():
    """«multi-agent» пишут и через дефис — это два слова, а не одно.

    Обратная сторона того же правила: оба написания должны находить текст,
    иначе тема «medical multi-agent» не сработает на «multi step workflow».
    """
    assert utils.topic_tokens("medical multi-agent") == ["medical", "multi", "agent"]


@pytest.mark.parametrize(
    "token, exact",
    [
        ("SGLT2", True),
        # Дефис перед вызовом снимает сам инструмент (`arxiv_agent` вырезает не
        # буквы-цифры). Без этого получался бы `ГПП-1` с дефисом, который
        # `isupper()` не пропускает: проверялась бы пунктуация, а не регистр.
        ("ГПП1", True),
        ("метформин", False),
        ("Metformin", False),
        ("ABCDEFG", False),
        ("1", False),
        ("", False),
    ],
)
def test_exact_token_means_short_capitalised_word(token, exact):
    """Точным считается короткое слово капсом — так отделяются аббревиатуры."""
    assert utils.token_is_exact(token) is exact


# ------------------------------------------------------------------ настройки
def test_model_settings_strip_unknown_keys_and_fix_url(tmp_path, monkeypatch):
    """В конфиг попадают только разрешённые поля, адрес — нормализованный.

    Лишний ключ в файле настроек — это способ передать наружу то, чего там быть
    не должно (ключ, заголовок, адрес). Поэтому набор полей фиксирован.
    """
    config_path = tmp_path / "config.yaml"
    monkeypatch.setattr(utils, "CONFIG_PATH", config_path)
    utils.save_model_settings(
        "ollama",
        {
            "ollama": {
                "base_url": "http://127.0.0.1:11434/v1/",
                "model": "qwen",
                "api_key_env": "LOCAL_KEY",
                "allow_private": True,
                "api_key": "СЕКРЕТ-НЕ-СОХРАНЯТЬ",
                "headers": {"Authorization": "СЕКРЕТ"},
            }
        },
    )
    saved = config_path.read_text(encoding="utf-8")
    assert "СЕКРЕТ" not in saved
    config = utils.load_config()
    assert config["summarizer"] == "ollama"
    assert config["providers"]["ollama"]["base_url"] == "http://127.0.0.1:11434/v1"
    assert set(config["providers"]["ollama"]) == {"base_url", "model", "api_key_env", "allow_private"}


def test_model_settings_refuse_unknown_engine_and_bad_provider():
    """Неизвестный движок и кривой провайдер отклоняются до записи."""
    with pytest.raises(ValueError, match="провайдер"):
        utils.save_model_settings("gpt5", {})
    with pytest.raises(ValueError, match="провайдер"):
        utils.save_model_settings("ollama", {"ollama": "строка"})
    with pytest.raises(ValueError, match="провайдер"):
        utils.save_model_settings("ollama", {"чужой": {}})


def test_model_settings_remove_the_competing_llm_copy(tmp_path, monkeypatch):
    """`llm`-раздел удаляется: две копии настроек — это две разные модели."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text("llm:\n  provider: openai\nhistory_size: 50\n", encoding="utf-8")
    monkeypatch.setattr(utils, "CONFIG_PATH", config_path)
    utils.save_model_settings("ollama", {})
    config = utils.load_config()
    assert "llm" not in config
    assert config["history_size"] == 50, "чужие ключи не должны теряться"


def test_broken_config_is_an_error_not_a_silent_empty_dict(tmp_path, monkeypatch):
    """Конфиг-список вместо словаря — ошибка: иначе настройки тихо исчезнут."""
    config_path = tmp_path / "config.yaml"
    config_path.write_text("- неожиданный\n- список\n", encoding="utf-8")
    monkeypatch.setattr(utils, "CONFIG_PATH", config_path)
    with pytest.raises(ValueError, match="словарём"):
        utils.load_config()


def test_absent_config_is_an_empty_dict(tmp_path, monkeypatch):
    """Отсутствующий конфиг — пустой словарь, а не исключение при старте."""
    monkeypatch.setattr(utils, "CONFIG_PATH", tmp_path / "нет.yaml")
    assert utils.load_config() == {}


def test_atomic_write_leaves_no_temporary_files(tmp_path):
    """После записи не остаётся временных файлов рядом с целью."""
    target = tmp_path / "вложенная" / "данные.json"
    utils._atomic_write(target, '{"a": 1}')
    assert json.loads(target.read_text(encoding="utf-8")) == {"a": 1}
    assert [p.name for p in target.parent.iterdir()] == ["данные.json"]


# ------------------------------------------------------------------ история
def test_history_round_trip_keeps_the_newest_order(tmp_path, monkeypatch):
    """История хранит последние идентификаторы, свежие — в конце.

    Порядок важен: «повторно использованный» документ должен оказаться в конце,
    иначе история не отражает свежесть.
    """
    monkeypatch.setattr(utils, "HISTORY_PATH", tmp_path / "history.json")
    monkeypatch.setattr(utils, "load_config", lambda: {})
    assert utils.update_history(["a", "b"]) is True
    assert utils.update_history(["c"]) is True
    assert utils.get_history() == ["a", "b", "c"]


def test_history_moves_a_repeated_id_to_the_end(tmp_path, monkeypatch):
    """Повторный идентификатор не дублируется, а переезжает в конец."""
    monkeypatch.setattr(utils, "HISTORY_PATH", tmp_path / "history.json")
    monkeypatch.setattr(utils, "load_config", lambda: {})
    utils.update_history(["a", "b", "c"])
    utils.update_history(["a"])
    assert utils.get_history() == ["b", "c", "a"]


def test_history_respects_the_configured_limit(tmp_path, monkeypatch):
    """Предел размера берётся из конфига и соблюдается."""
    monkeypatch.setattr(utils, "HISTORY_PATH", tmp_path / "history.json")
    monkeypatch.setattr(utils, "load_config", lambda: {"history_size": 2})
    utils.update_history(["a", "b", "c"])
    assert utils.get_history() == ["b", "c"]


def test_history_with_broken_limit_is_not_written(tmp_path, monkeypatch):
    """Некорректный history_size — не пишем вовсе и говорим «не сохранилось»."""
    history_path = tmp_path / "history.json"
    monkeypatch.setattr(utils, "HISTORY_PATH", history_path)
    for bad in (0, -1, 10**9, True, "много"):
        monkeypatch.setattr(utils, "load_config", lambda bad=bad: {"history_size": bad})
        assert utils.update_history(["a"]) is False, bad
    assert not history_path.exists()


def test_corrupted_history_is_treated_as_empty_and_does_not_raise(tmp_path, monkeypatch):
    """Битый файл истории не должен ронять поиск: читаем как пустую историю."""
    history_path = tmp_path / "history.json"
    history_path.write_text("{это не json", encoding="utf-8")
    monkeypatch.setattr(utils, "HISTORY_PATH", history_path)
    assert utils.get_history() == []


def test_history_list_with_non_strings_is_filtered(tmp_path, monkeypatch):
    """В истории остаются только строки: число там — уже повреждение."""
    history_path = tmp_path / "history.json"
    history_path.write_text(json.dumps(["a", 5, None, "b"]), encoding="utf-8")
    monkeypatch.setattr(utils, "HISTORY_PATH", history_path)
    assert utils.get_history() == ["a", "b"]


def test_reading_history_does_not_create_the_file(tmp_path, monkeypatch):
    """Чтение отсутствующей истории не создаёт файл.

    Это важно для развёртывания только для чтения: чтение не должно падать на
    попытке записи.
    """
    history_path = tmp_path / "нет-файла.json"
    monkeypatch.setattr(utils, "HISTORY_PATH", history_path)
    assert utils.get_history() == []
    assert not history_path.exists()
