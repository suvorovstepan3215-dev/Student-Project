"""Один компонент перевода для всего интерфейса.

Задача модуля — не дать переводу расползтись по файлам копиями кнопок. Везде,
где в продукте появляется английский текст, вызывается :func:`translate_block`,
и врач видит одно и то же:

  * кнопку с именем провайдера, который сработает (по умолчанию Яндекс);
  * панель настройки — ключ Яндекса и каталог, необязательный локальный
    переводчик, порядок попыток;
  * подпись под переводом: кто перевёл, покидал ли текст машину, какой
    фрагмент переведён (текст длиннее лимита обрезается, и это сказано);
  * исходный текст остаётся на экране, перевод его не заменяет.

Настройки живут в ``st.session_state["translate_config"]``. Ключ хранится
только в памяти сессии: он не пишется в файлы, логи и git.
"""

from __future__ import annotations

from typing import Any

import streamlit as st

import translator

CONFIG_KEY = "translate_config"
RESULT_PREFIX = "tr_result:"

ORDER_LABELS = {
    "yandex": "Яндекс Переводчик",
    "local": "Локальный переводчик",
    "google": "Google Translate",
}
# Три практичных порядка: от «всё в России» до «только своя машина».
ORDER_PRESETS = {
    "yandex_local_google": ("yandex", "local", "google"),
    "yandex_google": ("yandex", "google"),
    "local_yandex_google": ("local", "yandex", "google"),
}
PRESET_LABELS = {
    "yandex_local_google": "Яндекс → локальный → Google (по умолчанию)",
    "yandex_google": "Яндекс → Google",
    "local_yandex_google": "локальный → Яндекс → Google",
}


def config() -> dict[str, Any]:
    return dict(st.session_state.get(CONFIG_KEY) or {})


def _save(**values: Any) -> None:
    current = config()
    current.update({key: value for key, value in values.items() if value is not None})
    st.session_state[CONFIG_KEY] = current


def _preset_of(order: tuple[str, ...]) -> str:
    for name, providers in ORDER_PRESETS.items():
        if tuple(order) == providers:
            return name
    return "yandex_local_google"


def settings_panel(*, key_prefix: str = "translate_settings") -> None:
    """Панель в сайдбаре: кто переводит и в каком порядке."""
    current = config()
    providers = translator.describe_providers(current)
    ready = [entry for entry in providers if entry["ready"]]
    if ready and ready[0]["id"] == "yandex":
        st.caption("Перевод: Яндекс Переводчик — сервис в России, ключ не покидает эту сессию.")
    elif ready:
        st.caption(f"Перевод: {ready[0]['label']} — {ready[0]['home']}.")
    else:
        st.caption("Перевод пока не настроен: нужен ключ Яндекса или локальный переводчик.")

    with st.expander("Перевод английских текстов", expanded=False):
        order = tuple(current.get("providers") or translator.DEFAULT_ORDER)
        preset = st.selectbox(
            "Порядок попыток",
            list(ORDER_PRESETS),
            index=list(ORDER_PRESETS).index(_preset_of(order)),
            format_func=lambda name: PRESET_LABELS[name],
            key=f"{key_prefix}_preset",
        )
        _save(providers=list(ORDER_PRESETS[preset]))

        st.markdown("**Яндекс Переводчик** (основной)")
        st.text_input(
            "Ключ API Яндекса",
            value=current.get("yandex_key") or "",
            type="password",
            key=f"{key_prefix}_yandex_key",
            help="Yandex Cloud → сервисный аккаунт → API-ключ. Роль ai.translate.user. "
            "Либо задайте YANDEX_TRANSLATE_KEY в окружении.",
            on_change=lambda: _save(yandex_key=st.session_state.get(f"{key_prefix}_yandex_key", "")),
        )
        st.text_input(
            "Каталог (folder-id)",
            value=current.get("yandex_folder") or "",
            key=f"{key_prefix}_yandex_folder",
            help="Необязателен: с API-ключом сервисного аккаунта каталог берётся из ключа. "
            "Нужен только для IAM-токена пользователя. Либо YANDEX_FOLDER_ID в окружении.",
            on_change=lambda: _save(yandex_folder=st.session_state.get(f"{key_prefix}_yandex_folder", "")),
        )

        st.markdown("**Локальный переводчик** (текст не покидает машину)")
        local_enabled = st.checkbox(
            "Использовать LibreTranslate на этом компьютере",
            value=bool(current.get("local_enabled")),
            key=f"{key_prefix}_local_enabled",
            help="Нужен запущенный LibreTranslate: docker run -p 5000:5000 libretranslate/libretranslate",
            on_change=lambda: _save(local_enabled=st.session_state.get(f"{key_prefix}_local_enabled", False)),
        )
        st.text_input(
            "Адрес локального переводчика",
            value=current.get("local_url") or translator.DEFAULT_LOCAL_URL,
            key=f"{key_prefix}_local_url",
            disabled=not local_enabled,
            help="Разрешён только loopback-адрес: localhost или 127.0.0.1.",
            on_change=lambda: _save(local_url=st.session_state.get(f"{key_prefix}_local_url", "")),
        )
        st.caption(
            "Ключ Яндекса и настройки живут только в памяти этой сессии: они не пишутся "
            "в config.yaml, логи и git. Google Translate остаётся последней попыткой без ключа."
        )

    for entry in providers:
        if not entry["ready"]:
            st.caption(f"· {entry['label']}: {entry['reason']}")
    with st.expander("Что уходит наружу"):
        st.write("- **Яндекс Переводчик**: текст фрагмента уходит в Yandex Cloud.")
        st.write("- **Локальный переводчик**: текст остаётся на этой машине.")
        st.write("- **Google Translate**: текст уходит в Google; ключ не нужен, endpoint неофициальный.")
        st.write("- Исходный текст всегда остаётся на экране: перевод показывается отдельным блоком.")
        st.write("- Переводится только текст публикации, не данные пациента.")


def translate_block(
    text: str,
    *,
    key: str,
    label: str = "Перевести",
    caption: str | None = None,
    target: str | None = None,
) -> None:
    """Кнопка перевода для одного фрагмента текста.

    ``key`` обязан быть уникальным на странице: от него зависит и состояние
    перевода, и идентификатор виджета.
    """
    payload = str(text or "").strip()
    if not payload:
        return
    direction = target or ("ru" if not translator.mostly_cyrillic(payload) else "en")
    if direction == "ru" and translator.mostly_cyrillic(payload):
        return  # уже русский: переводить нечего
    direction_label = "на русский" if direction == "ru" else "на английский"
    result_key = f"{RESULT_PREFIX}{key}"
    result = st.session_state.get(result_key)
    provider = translator.active_provider_label(config())

    if result:
        st.info(result["text"])
        if result.get("external"):
            st.caption(
                f"Перевод: {result['provider_label']} — текст фрагмента отправлен во внешний сервис. "
                "Оригинал выше не изменён."
            )
        else:
            st.caption(
                f"Перевод: {result['provider_label']} — текст не покидал эту машину. Оригинал выше не изменён."
            )
        if result.get("truncated"):
            st.caption(f"Переведены первые {translator.MAX_INPUT_CHARS} символов из {result.get('chars', 0)}.")
        if result.get("degraded"):
            st.caption("Часть провайдеров не ответила: " + "; ".join(result["degraded"]))
        if st.button("Скрыть перевод", key=f"tr_hide_{key}"):
            st.session_state.pop(result_key, None)
            st.rerun()
        return

    if st.button(f"{label} ({direction_label}, {provider})", key=f"tr_run_{key}"):
        with st.spinner("Переводим…"):
            try:
                outcome = translator.translate_with_provider(payload, direction, session=config())
            except translator.TranslatorUnavailable as exc:
                st.warning(f"Перевод недоступен, оригинал выше не изменён. {exc}")
            except ValueError as exc:
                st.warning(str(exc))
            else:
                failed = [f"{ORDER_LABELS.get(item['provider'], item['provider'])}: {item['reason']}"
                          for item in outcome["attempts"] if not item["ok"]]
                st.session_state[result_key] = {
                    "text": outcome["text"],
                    "provider": outcome["provider"],
                    "provider_label": outcome["provider_label"],
                    "external": outcome["external"],
                    "truncated": outcome["truncated"],
                    "chars": outcome["chars"],
                    "degraded": failed,
                }
                st.rerun()
    if caption:
        st.caption(caption)


def _merge_term(text: str, *, target_state_key: str) -> str:
    """Добавить перевод отдельной строкой, не трогая исходные строки.

    Дедупликация без учёта регистра: «Type 2 diabetes» и «type 2 diabetes» —
    один и тот же термин, и две почти одинаковые строки только раздувают
    поисковый запрос.
    """
    existing = str(st.session_state.get(target_state_key) or "").strip()
    lines = [line.strip() for line in existing.splitlines() if line.strip()]
    known = {line.casefold() for line in lines}
    translated = " ".join(str(text or "").split())
    if translated and translated.casefold() not in known:
        lines.append(translated)
    return "\n".join(lines)


def add_translated_term(
    text: str,
    *,
    key: str,
    target_state_key: str,
    target: str = "en",
    label: str = "Добавить перевод в поиск",
) -> None:
    """Перевести термин и подставить перевод в поле поиска.

    Нужно там, где врач вводит по-русски, а источник индексируется по-английски:
    русская транслитерация не совпадает с «metformin», поэтому поиск по двум
    формам требует перевода, а не догадки.

    Где именно это происходит — важнее, чем кажется. Виджет поля поиска создаётся
    выше по странице, а этот блок — ниже. Записать перевод прямо в
    ``target_state_key`` здесь нельзя: Streamlit запрещает менять состояние
    ключа, чей виджет уже создан, и падает с
    ``StreamlitWidgetAlreadyInstantiatedError``. Ровно это и случилось на кнопке
    «Добавить английские варианты терминов».

    Поэтому перевод кладётся в отдельный ключ ``pending``, а переносит его в поле
    :func:`apply_pending_term` — до создания виджета, на следующем прогоне.
    """
    payload = str(text or "").strip()
    if not payload:
        return
    if st.button(f"{label} ({translator.active_provider_label(config())})", key=f"tr_term_{key}"):
        with st.spinner("Переводим термин…"):
            try:
                outcome = translator.translate_with_provider(payload, target, session=config())
            except translator.TranslatorUnavailable as exc:
                st.warning(f"Перевод недоступен: {exc}")
                return
            except ValueError as exc:
                st.warning(str(exc))
                return
        # Ключ намеренно не совпадает ни с одним виджетом: сюда писать можно.
        st.session_state[pending_key(target_state_key)] = {
            "text": outcome["text"],
            "provider_label": outcome.get("provider_label") or outcome.get("provider") or "",
        }
        st.rerun()


def pending_key(target_state_key: str) -> str:
    return f"tr_pending:{target_state_key}"


def apply_pending_term(target_state_key: str) -> str | None:
    """Перенести переведённый термин в поле поиска. Вызывать ДО виджета.

    Возвращает подпись «кто перевёл» для ``st.caption`` под полем, чтобы врач
    видел, откуда взялась новая строка. Возвращает ``None``, если переносить
    нечего — тогда подпись не рисуется и интерфейс не обрастает пустыми
    примечаниями.
    """
    pending = st.session_state.pop(pending_key(target_state_key), None)
    if not isinstance(pending, dict):
        return None
    merged = _merge_term(str(pending.get("text") or ""), target_state_key=target_state_key)
    if not merged:
        return None
    st.session_state[target_state_key] = merged
    label = str(pending.get("provider_label") or "").strip()
    return label
