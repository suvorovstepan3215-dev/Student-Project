"""Кнопка «Добавить английские варианты терминов» не должна ронять вкладку.

Реальный дефект с защиты. Поле поиска создаётся выше по странице, кнопка
перевода — ниже. Обработчик писал прямо в `st.session_state["literature_terms"]`,
и Streamlit падал:

    StreamlitWidgetAlreadyInstantiatedError: st.session_state['literature_terms']
    cannot be modified after the widget with that key is instantiated.

Пользователь видел не «перевод не сработал», а красную трассировку на весь
экран. Поэтому тест нажимает кнопку по-настоящему (через `AppTest`) и требует,
чтобы после нажатия не было ни исключения, ни потерянного текста.
"""

import sys
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT / "Лекция_3",):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import translate_ui  # noqa: E402  (после правки sys.path это неизбежно)
import translator  # noqa: E402

APP = ROOT / "Лекция_3" / "evidence_app.py"
TERM_BUTTON = "Добавить английские варианты терминов"


@pytest.fixture
def fake_translate(monkeypatch):
    """Переводчик подменён: тест не ходит в сеть и не зависит от ключа.

    Подменяется ровно `translate_with_provider` — то, что вызывает обработчик
    кнопки. Всё остальное (отрисовка, состояние) остаётся настоящим.
    """

    def fake(text, target_lang, source_lang="auto", *, session=None):
        return {
            "text": f"translated: {text}",
            "provider": "local",
            "provider_label": "Локальный переводчик (тест)",
            "external": False,
            "truncated": False,
            "chars": len(text),
            "attempts": [],
        }

    monkeypatch.setattr(translator, "translate_with_provider", fake)
    monkeypatch.setattr(translate_ui.translator, "translate_with_provider", fake)
    return fake


SEED_TERMS = "сахарный диабет 2 типа\nType 2 diabetes"


def _open_app(terms: str = SEED_TERMS):
    """Открыть вкладку с уже введёнными терминами.

    Поле начинается пустым (пример показывается только как placeholder), а
    кнопка перевода появляется лишь при непустом тексте — это часть контракта,
    и тест его сохраняет.
    """
    instance = AppTest.from_file(str(APP)).run(timeout=180)
    assert not instance.exception, [error.message for error in instance.exception]
    instance.text_area(key="literature_terms").input(terms)
    instance.run(timeout=180)
    assert not instance.exception, [error.message for error in instance.exception]
    return instance


def _click_term_button(instance):
    targets = [button for button in instance.button if button.label.startswith(TERM_BUTTON)]
    assert targets, [button.label for button in instance.button][:20]
    targets[0].click()
    return instance.run(timeout=180)


def test_term_translation_button_does_not_raise(fake_translate):
    """Главное: нажатие не даёт StreamlitWidgetAlreadyInstantiatedError."""
    instance = _open_app()
    instance = _click_term_button(instance)
    assert not instance.exception, [error.message for error in instance.exception]


def test_translated_term_lands_in_the_search_field(fake_translate):
    """Перевод появляется в поле отдельной строкой, исходные строки целы."""
    instance = _open_app()
    original = instance.text_area(key="literature_terms").value
    assert original.strip()

    instance = _click_term_button(instance)
    updated = instance.text_area(key="literature_terms").value
    first_line = original.splitlines()[0]
    assert first_line in updated, f"исходная строка потерялась: {updated!r}"
    assert "translated:" in updated, updated


def test_repeated_click_does_not_duplicate_the_line(fake_translate):
    """Второе нажатие не плодит дословных дублей: врач нажимает кнопку дважды.

    Кнопка переводит всё содержимое поля, поэтому второй перевод законно даёт
    другую строку (переводится уже расширенный текст). Незыблемое правило —
    ни одна строка не повторяется дословно, иначе запрос раздувается.
    """
    instance = _open_app()
    instance = _click_term_button(instance)
    instance = _click_term_button(instance)
    lines = [line.strip() for line in instance.text_area(key="literature_terms").value.splitlines()]
    kept = [line for line in lines if line]
    assert len(kept) == len(set(kept)), f"появились дословные дубли: {kept}"
    assert kept[0] == "сахарный диабет 2 типа", kept
    assert kept[1] == "Type 2 diabetes", kept


def test_button_says_who_translated(fake_translate):
    """Под полем видно, кто перевёл: иначе непонятно, откуда взялась строка."""
    instance = _open_app()
    instance = _click_term_button(instance)
    captions = " ".join(item.value for item in instance.caption)
    assert "Локальный переводчик (тест)" in captions, captions[:500]


def test_merge_is_case_insensitive():
    """`_merge_term` не добавляет почти-дубль в другом регистре."""
    import streamlit as st

    st.session_state["literature_terms"] = "Type 2 diabetes"
    merged = translate_ui._merge_term("type 2 DIABETES", target_state_key="literature_terms")
    assert merged == "Type 2 diabetes"
    st.session_state.pop("literature_terms", None)


def test_pending_key_never_matches_a_widget_key():
    """Ключ переноса не должен совпасть с ключом виджета.

    Это и был корень ошибки: писать надо в ключ, который не занят виджетом. Если
    кто-то «упростит» схему и вернёт запись в сам ключ поля, тест упадёт здесь.
    """
    pending = translate_ui.pending_key("literature_terms")
    assert pending != "literature_terms"
    assert pending.startswith("tr_pending:")
    source = (ROOT / "Лекция_3" / "evidence_app.py").read_text(encoding="utf-8")
    assert "apply_pending_term(\"literature_terms\")" in source, (
        "перенос в поле должен вызываться до создания виджета"
    )
    position_apply = source.index("apply_pending_term")
    position_widget = source.index('key="literature_terms"')
    assert position_apply < position_widget, "apply_pending_term должен идти ДО text_area"
