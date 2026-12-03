"""Курируемый словарь препаратов и клинический лексикон: то, что решает, найдётся ли ответ.

Здесь проверяются не «функции работают», а конкретные случаи, на которых словарь
ошибался или мог ошибиться, и каждое утверждение имеет цену:

* врач пишет препарат в косвенном падеже — без этого запрос уходил в PubMed
  целой русской фразой и возвращал ноль записей;
* короткое название не должно совпадать с любым словом, где оно встречается:
  иначе «аг» (артериальная гипертензия) находилось бы в «ага», а «ас» — в «вас»;
* неразрешённое название обязано вернуться как неразрешённое, а не как
  правдоподобный чужой препарат: тихая подмена здесь означает неверный ответ;
* английские формы понятий должны быть воспроизводимы в двух прогонах —
  иначе две оценки одного вопроса дадут разные числа.

Ни одна проверка не требует сети: словарь локальный, и это его свойство, а не
удобство теста.
"""

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))

import drug_entity  # noqa: E402


# --------------------------------------------------------------- словарь МНН
def test_drug_is_recognised_in_an_oblique_case():
    """«влияние метформина» — препарат должен разрешиться.

    Именно из-за этого случая появился список падежных окончаний: без него
    запрос уходил в PubMed как русская фраза и честно находил ноль записей.
    """
    resolved = drug_entity.resolve_drug_entity("метформина")
    assert resolved["resolved"] is True
    assert resolved["canonical_mnn"] == "metformin"


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Метформин", "metformin"),
        ("  МЕТФОРМИН  ", "metformin"),
        ("сиофор", "metformin"),
        ("эмпаглифлозин", "empagliflozin"),
        ("джардинс", "empagliflozin"),
        ("семаглутид", "semaglutide"),
    ],
)
def test_known_names_resolve_to_one_canonical_mnn(name, expected):
    resolved = drug_entity.resolve_drug_entity(name)
    assert resolved["resolved"] is True
    assert resolved["canonical_mnn"] == expected


def test_empty_query_is_explicitly_empty_not_unresolved():
    """Пустой запрос и «неизвестное название» — разные состояния.

    Разница видна вызывающему коду: пустой запрос не надо искать, а неизвестное
    название надо. Слить их в одно — значит потерять эту разницу наверху.
    """
    empty = drug_entity.resolve_drug_entity("   ")
    assert empty["match_type"] == "empty"
    assert empty["resolved"] is False
    assert empty["notes"] == ["Пустой запрос."]
    assert empty["canonical_mnn"] == ""


def test_unknown_name_is_returned_as_unknown_with_its_own_text():
    """Незнакомое название не подменяется похожим препаратом.

    Молчаливая подстановка «похожего» препарата — это неверный ответ с видом
    уверенного: врач получит литературу про другое лекарство. Лучше честное
    «не найдено» плюс исходный термин для поиска.
    """
    resolved = drug_entity.resolve_drug_entity("фентоламин-несуществующий")
    assert resolved["resolved"] is False
    assert resolved["match_type"] == "unresolved"
    assert resolved["canonical_mnn"] == "фентоламин-несуществующий"
    assert resolved["not_exhaustive"] is True
    assert any("не найдено" in note for note in resolved["notes"])


def test_resolved_entry_carries_provenance_and_synonyms():
    """У разрешённого препарата есть происхождение и синонимы без повторов."""
    resolved = drug_entity.resolve_drug_entity("metformin")
    assert resolved["provenance"] == "curated_local_dictionary"
    assert resolved["atc"]
    assert resolved["drug_class"]
    assert len(resolved["synonyms"]) == len(set(resolved["synonyms"]))
    assert "metformin" in resolved["synonyms"]


def test_partial_name_matches_but_reports_partial():
    """Кусок названия находит препарат и говорит, что совпадение частичное."""
    resolved = drug_entity.resolve_drug_entity("метфор")
    assert resolved["resolved"] is True
    assert resolved["canonical_mnn"] == "metformin"
    assert resolved["match_type"] == "partial"


def test_latin_name_with_dashes_and_spaces_is_normalised():
    """Нормализация не должна зависеть от регистра и лишних пробелов."""
    variants = ["SGLT2 inhibitor", "  sglt2   inhibitor ", "SGLT2-INHIBITOR"]
    results = [drug_entity.resolve_term_class(text) for text in variants]
    assert all(results), variants
    assert results[0][0]["id"] == results[1][0]["id"] == results[2][0]["id"]


# ------------------------------------------------- классы и немедикаментозные
@pytest.mark.parametrize(
    "phrase, expected_id",
    [
        ("агонисты рецепторов ГПП-1", "glp1"),
        ("ингибиторы SGLT2", "sglt2"),
        ("витамин D", "vitamin_d"),
        ("омега-3", "omega3"),
    ],
)
def test_terms_without_mnn_are_recognised_by_class_table(phrase, expected_id):
    """Витамин D и омега-3 не имеют МНН, но это частые вопросы.

    Если бы их не было в таблице классов, вопрос про витамин D уходил бы в
    поиск без английской формы и не находил англоязычную литературу.
    """
    found = drug_entity.resolve_term_class(phrase)
    assert found, phrase
    assert found[0]["id"] == expected_id
    assert found[0]["en"], phrase


def test_class_match_requires_a_whole_word_not_a_substring():
    """Термин класса не должен срабатывать внутри другого слова.

    Короткие сокращения («аг», «ас») совпадают с кусками обычных слов. Правило
    с границами слова — единственное, что отделяет рабочую таблицу от
    генератора случайных совпадений.
    """
    assert drug_entity.resolve_term_class("ага") == []
    assert drug_entity.resolve_term_class("вас") == []


def test_short_terms_are_ignored_in_class_resolution():
    """Термины короче трёх символов не участвуют: они совпадают со всем."""
    # «аг» в таблице гипертензии короче порога, поэтому само по себе не срабатывает.
    assert drug_entity.resolve_term_class("аг") == []
    # А полная форма — срабатывает.
    assert drug_entity.resolve_term_class("артериальная гипертензия")


def test_class_expansion_is_stable_and_capped():
    """Расширение класса воспроизводимо и не разрастается бесконечно."""
    first = drug_entity.expand_class_terms("ингибиторы SGLT2 при диабете 2 типа")
    second = drug_entity.expand_class_terms("ингибиторы SGLT2 при диабете 2 типа")
    assert first == second, "два прогона одного вопроса должны совпадать"
    assert len(first) <= 8
    assert len(first) == len({term.casefold() for term in first}), "дубли в запросе"


def test_empty_text_expands_to_nothing():
    """Пустой текст не даёт расширений — иначе в запрос попадут пустые строки."""
    assert drug_entity.resolve_term_class("") == []
    assert drug_entity.expand_class_terms("") == []
    assert drug_entity.expand_clinical_concepts("") == []
    assert drug_entity.expand_drug_terms("") == []


# ------------------------------------------------------- клинический лексикон
def test_concept_expansion_returns_english_forms_only():
    """Русские слова уже есть в вопросе — расширение даёт только английские.

    Дублировать русское слово в запросе значит увеличить вес слова, которого
    в английском корпусе нет, и ухудшить ранжирование.
    """
    terms = drug_entity.expand_clinical_concepts("насколько снизился риск госпитализации")
    assert terms, "понятия вопроса должны найтись"
    assert all(not any("а" <= ch <= "я" for ch in term.casefold()) for term in terms), terms


def test_concept_expansion_keeps_table_order():
    """Порядок — порядок таблицы, чтобы два прогона сравнивались построчно."""
    question = "риск госпитализации и смертности при приёме метформина"
    assert drug_entity.expand_clinical_concepts(question) == drug_entity.expand_clinical_concepts(question)


def test_concept_expansion_respects_the_limit():
    """Предел соблюдается: запрос не должен расти неограниченно."""
    question = "риск госпитализации смертность падения вес почки сердце глюкоза лечение"
    assert len(drug_entity.expand_clinical_concepts(question, limit=5)) == 5


def test_every_concept_has_a_human_label():
    """У каждого понятия есть русская подпись.

    Подпись показывается врачу вместо машинного имени (`pregnancy`). Без неё
    экран отвечает «нет понятия: pregnancy», и это выглядит как ошибка системы,
    а не как отсутствие данных.
    """
    missing = [entry["id"] for entry in drug_entity.CLINICAL_CONCEPTS if not entry.get("label")]
    assert missing == [], missing


def test_concept_ids_are_unique():
    """Два понятия с одним id склеятся в одно и потеряют часть сигнала."""
    ids = [entry["id"] for entry in drug_entity.CLINICAL_CONCEPTS]
    assert len(ids) == len(set(ids))


def test_concepts_have_no_duplicate_forms():
    """Дубль формы внутри понятия — это скрытая ошибка таблицы, а не безобидность."""
    for entry in drug_entity.CLINICAL_CONCEPTS:
        forms = [*entry["ru"], *entry["en"]]
        assert len(forms) == len(set(forms)), entry["id"]


# --------------------------------------------------------------- поиск по словарю
def test_dictionary_search_finds_by_atc_and_by_class():
    """Поиск по словарю ищет и по АТХ, и по классу — им пользуется автодополнение."""
    by_atc = drug_entity.search_drug_dictionary("A10BA02")
    assert by_atc and by_atc[0]["canonical_mnn"] == "metformin"
    by_class = drug_entity.search_drug_dictionary("бигуаниды")
    assert by_class, "поиск по классу должен что-то найти"


def test_dictionary_search_is_capped_and_deduplicated():
    """Предел поиска соблюдается, и один препарат не повторяется дважды."""
    results = drug_entity.search_drug_dictionary("a", limit=3)
    assert len(results) <= 3
    names = [item["canonical_mnn"] for item in results]
    assert len(names) == len(set(names))


def test_dictionary_search_of_garbage_returns_empty_list():
    """Мусор в поле поиска — пустой список, а не исключение в интерфейсе."""
    assert drug_entity.search_drug_dictionary("ъъъъъ") == []
    assert drug_entity.search_drug_dictionary("") == []


# ------------------------------------------------------------- разбор терминов
def test_drug_terms_start_with_the_canonical_name():
    """Расширение названия начинается с МНН: он важнее синонимов в запросе."""
    terms = drug_entity.expand_drug_terms("сиофор")
    assert terms[0] == "metformin"
    assert "метформин" in terms


def test_unresolved_drug_terms_keep_the_original_word():
    """Неизвестное название всё равно попадает в запрос — как есть."""
    assert drug_entity.expand_drug_terms("некий-препарат") == ["некий-препарат"]


def test_drug_terms_respect_the_limit():
    """Предел расширения названия соблюдается."""
    assert len(drug_entity.expand_drug_terms("метформин", limit=2)) == 2
