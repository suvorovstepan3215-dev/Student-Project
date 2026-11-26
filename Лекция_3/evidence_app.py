"""Интерфейс Streamlit для навигатора по медицинским доказательствам."""

import os
from dataclasses import replace
from datetime import date

import streamlit as st

import translator
from evidence_graph import build_demo_evidence_graph, build_evidence_graph
from evidence_graph_component import evidence_graph
from evidence_labels import (
    article_type_ru,
    source_status_ru,
    study_phase_ru,
    study_type_ru,
    trial_status_ru,
)
from evidence_navigator import (
    DEFAULT_SOURCES,
    annotate_evidence_matches,
    compare_drugs,
    not_checked_summary,
    parse_medicines,
    parse_terms,
    search_drug_profile,
    search_evidence,
)
from evidence_rag import answer_with_rag
from evidence_radar import search_trial_publications
from evidence_relevance import match_query_terms
from scraper import SOURCE_NAMES

SOURCE_NOTES = {
    "pubmed": "Индекс Национальной медицинской библиотеки США; часть записей совпадает с Europe PMC.",
    "europepmc": "Биомедицинские статьи и препринты; часть записей совпадает с PubMed.",
    "openalex": "OpenAlex — широкий научный граф; аннотации есть не у всех работ.",
    "crossref": "Метаданные DOI; наличие записи не гарантирует аннотацию или рецензирование.",
    "clinicaltrials": "Реестр протоколов и статусов; не статья и не подтверждение результата.",
    "minzdrav": "Каталог рекомендаций; чаще доступны метаданные карточки, а не полный текст.",
    "arxiv": "Препринты; могли не проходить рецензирование.",
    "archive": "Дополнительный неспециализированный каталог; документ нужно проверить вручную.",
    "habr": "Технический и научно-популярный ресурс, не источник медицинских рекомендаций.",
}

st.set_page_config(page_title="Навигатор по доказательствам", layout="wide")

st.markdown(
    """
<style>
.stApp { background: #F7F8F6; color: #263238; }
[data-testid="stSidebar"] { background: #F0F2EF; border-right: 1px solid #DDE3DF; }
h1, h2, h3 { color: #1D3438; font-family: Georgia, "Times New Roman", serif; letter-spacing: -0.02em; }
h1 { font-size: 2.35rem !important; }
.eyebrow { color: #3E746C; font-size: 0.72rem; font-weight: 700; letter-spacing: 0.16em; text-transform: uppercase; margin-bottom: -0.6rem; }
.evidence-note { background: #FFFFFF; border: 1px solid #DCE4E0; border-left: 3px solid #3E746C;
    padding: 0.85rem 1rem; margin: 0.6rem 0 1rem; }
[data-testid="stTabs"] button { color: #53645F; font-weight: 600; }
[data-testid="stTabs"] button[aria-selected="true"] { color: #245C54; }
[data-testid="stVerticalBlockBorderWrapper"] { background: #FFFFFF; border: 1px solid #DCE4E0; }
[data-testid="stMetric"] { background: #FFFFFF; border: 1px solid #DCE4E0; padding: 0.8rem; }
button[kind="primary"] { background: #3F7A63 !important; border-color: #3F7A63 !important; color: #FFFFFF !important; font-weight: 650 !important; }
button[kind="primary"]:hover { background: #356A55 !important; border-color: #356A55 !important; }
button[kind="primary"]:focus-visible { outline: 3px solid #9BCBB4 !important; outline-offset: 2px; }
</style>
""",
    unsafe_allow_html=True,
)

st.markdown('<div class="eyebrow">Медицинская библиотека · версия 1</div>', unsafe_allow_html=True)
st.title("Навигатор по доказательствам")
st.write(
    "Поиск медицинских публикаций, записей клинических исследований и метаданных рекомендаций "
    "с локальными выдержками и ссылками на первоисточники. Выдача не является клиническим консенсусом."
)
st.markdown(
    '<div class="evidence-note"><strong>Важное ограничение.</strong> Сервис не ставит диагноз, '
    'не выбирает лечение и не заменяет клинические рекомендации. Не вводите ФИО, даты рождения, '
    'номера карт, выписки и другие данные пациентов. Результаты локального извлечения нужно '
    'проверять по оригинальному источнику.</div>',
    unsafe_allow_html=True,
)
st.caption("Google Translate доступен по кнопке у каждой выдержки: только тогда её текст уходит на внешний сервис Google; исходный текст остаётся показан.")

with st.sidebar:
    st.subheader("Параметры поиска")
    today = date.today()
    lower_bound = date(max(1900, today.year - 10), 1, 1)
    date_from = st.date_input("Публикации с", value=lower_bound, key="evidence_from")
    date_to = st.date_input("по", value=today, key="evidence_to")
    max_results = st.slider("Лимит записей на источник", 5, 30, 10, key="evidence_rows")
    selected_sources = st.multiselect(
        "Источники (по умолчанию — 7 медицинских/научных реестров)",
        options=list(SOURCE_NAMES),
        default=list(DEFAULT_SOURCES),
        format_func=lambda source_id: SOURCE_NAMES[source_id],
        key="evidence_sources",
        help="PubMed, Europe PMC, OpenAlex, Crossref, ClinicalTrials.gov, каталог Минздрава и arXiv. Archive.org и Habr доступны как дополнительные, но не профильные медицинские источники.",
    )
    st.caption(f"Выбрано источников: {len(selected_sources)} из {len(SOURCE_NAMES)}. Запросы и результаты не записываются в общую историю.")
    with st.expander("Качество и типы источников"):
        for source_id in selected_sources:
            st.write(f"**{SOURCE_NAMES[source_id]}:** {SOURCE_NOTES.get(source_id, '')}")

if date_from > date_to:
    st.error("Начальная дата должна быть не позже конечной даты.")
    st.stop()

literature_tab, medication_tab, drug_card_tab, compare_tab, rag_tab, radar_tab = st.tabs(
    ["Поиск публикаций", "Лекарственная литература", "Карточка препарата", "Сравнение", "ИИ-помощник (RAG)", "Карта научных связей"]
)

with literature_tab:
    st.subheader("Найдите публикации по теме")
    if st.button("Подставить пример запроса", key="fill_literature_example"):
        st.session_state["literature_terms"] = "сахарный диабет 2 типа\nType 2 diabetes\nагонист рецептора GLP-1\nGLP-1 receptor agonist"
    raw_terms = st.text_area(
        "Термины или фразы — по одному на строку",
        placeholder="сахарный диабет 2 типа\nType 2 diabetes\nагонист рецептора GLP-1\nGLP-1 receptor agonist",
        help="Подойдут публикации, содержащие хотя бы один из терминов. Для полноты добавляйте русский и английский варианты отдельными строками. Транслитерация — например, «sakharnyy diabet» — не является переводом и автоматически не преобразуется.",
        key="literature_terms",
        max_chars=2100,
    )
    if st.button("Найти материалы", type="primary", key="run_literature"):
        st.session_state.pop("evidence_brief", None)
        st.session_state.pop("evidence_radar", None)
        try:
            terms = parse_terms(raw_terms)
            with st.spinner("Ищем публикации и формируем локальные выдержки…"):
                st.session_state["evidence_brief"] = search_evidence(
                    mode="literature",
                    terms=terms,
                    date_from=date_from,
                    date_to=date_to,
                    rows=max_results,
                    sources=selected_sources,
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось выполнить поиск. Проверьте подключение и доступность источников, затем повторите запрос.")

with medication_tab:
    st.subheader("Литературный поиск по безопасности лекарств")
    st.warning(
        "Это НЕ автоматическая проверка лекарственных взаимодействий или противопоказаний. "
        "Сервис ищет публикации, упоминающие все введённые действующие вещества, и не может "
        "подтвердить безопасность комбинации. Отсутствие найденных публикаций не означает, что "
        "взаимодействия или противопоказания отсутствуют."
    )
    if st.button("Подставить пример веществ", key="fill_medication_example"):
        st.session_state["medication_names"] = "metformin, warfarin"
    raw_medicines = st.text_input(
        "Действующие вещества (МНН), через запятую",
        placeholder="например: metformin, warfarin",
        help="Для точного совпадения с библиографическими базами вводите МНН латинскими буквами. Русская передача звучания («метформин») не всегда совпадает с формой «metformin» в статье; при поиске по двум веществам оба названия должны встретиться в записи.",
        max_chars=450,
        key="medication_names",
    )
    st.caption("Укажите до четырёх МНН через запятую. Используйте латинское написание, привычное для научных статей: русская транслитерация, торговое название и солевая форма автоматически не сопоставляются.")
    if st.button("Искать публикации по безопасности", type="primary", key="run_medicine_search"):
        st.session_state.pop("evidence_brief", None)
        st.session_state.pop("evidence_radar", None)
        try:
            medicines = parse_medicines(raw_medicines)
            with st.spinner("Ищем научные публикации…"):
                st.session_state["evidence_brief"] = search_evidence(
                    mode="medication_safety",
                    terms=medicines,
                    date_from=date_from,
                    date_to=date_to,
                    rows=max_results,
                    sources=selected_sources,
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось выполнить поиск. Проверьте подключение и доступность источников, затем повторите запрос.")

with drug_card_tab:
    st.subheader("Карточка препарата: применения и упоминания")
    st.write(
        "Навигационный режим: собирает, где препарат/МНН упоминается в реестрах исследований, "
        "каталоге клинических рекомендаций и научной литературе. Это не проверка показаний, "
        "не проверка взаимодействий и не клиническая рекомендация."
    )
    drug_name = st.text_input(
        "МНН или название препарата",
        placeholder="metformin",
        key="drug_card_name",
        help="Лучше вводить МНН латиницей. Можно добавить синонимы/русский вариант ниже.",
    )
    drug_synonyms_raw = st.text_area(
        "Синонимы / альтернативные названия (по одному на строку)",
        placeholder="метформин\nGlucophage",
        key="drug_card_synonyms",
        height=90,
    )
    drug_rows = st.slider("Максимум записей на слой", 5, 20, 10, key="drug_card_rows")
    if st.button("Собрать карточку препарата", type="primary", key="run_drug_card"):
        try:
            synonyms = [line.strip() for line in drug_synonyms_raw.splitlines() if line.strip()]
            with st.spinner("Собираю карточку препарата по слоям источников…"):
                st.session_state["drug_profile"] = search_drug_profile(
                    drug_name=drug_name,
                    synonyms=synonyms,
                    date_from=date_from,
                    date_to=date_to,
                    rows=drug_rows,
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось собрать карточку препарата. Проверьте доступность источников и попробуйте снова.")

    profile = st.session_state.get("drug_profile")
    if profile:
        st.divider()
        st.markdown(f"### {profile['drug_name']}")
        entity = profile.get("entity") or {}
        if entity:
            status = "Найдено в курируемом словаре" if entity.get("resolved") else "Не найдено в курируемом словаре"
            st.caption(f"Нормализация сущности: {status} · источник: {entity.get('provenance','')}")
            cols = st.columns(4)
            cols[0].metric("МНН (лат.)", entity.get("canonical_mnn") or "—")
            cols[1].metric("МНН (рус.)", entity.get("canonical_mnn_ru") or "—")
            cols[2].metric("ATC", entity.get("atc") or "—")
            cols[3].metric("Класс", entity.get("drug_class") or "—")
            if entity.get("synonyms"):
                st.caption("Синонимы/варианты поиска: " + ", ".join(entity["synonyms"][:12]))
            for note in entity.get("notes", []):
                st.caption(f"Примечание: {note}")
        st.caption("Слои разделены по типу доказательности/источника. Пересечение слоёв не означает клиническое подтверждение.")
        layer_labels = {
            "official_indications": ("Официальные показания", "зарегистрировано / инструкция"),
            "studies": ("Изучалось в исследованиях", "реестр ClinicalTrials.gov"),
            "guidelines": ("Упоминается в КР / каталоге", "каталог КР Минздрава"),
            "literature": ("Упоминается в литературе", "PubMed / Europe PMC / OpenAlex / Crossref"),
            "safety_mentions": ("Упоминания безопасности", "поиск упоминаний, не проверка взаимодействий"),
        }
        summary_cols = st.columns(5)
        for col, (key, (label, _)) in zip(summary_cols, layer_labels.items()):
            layer = profile["layers"].get(key, {})
            count = len(layer.get("items", []))
            col.metric(label, count if key != "official_indications" else "внешняя проверка")
        with st.expander("Что не проверялось в карточке препарата"):
            for note in profile.get("not_checked", []):
                st.write(f"- {note}")

        for key, (label, subtitle) in layer_labels.items():
            layer = profile["layers"].get(key, {})
            items = layer.get("items", [])
            with st.container(border=True):
                st.markdown(f"#### {label}")
                st.caption(f"{subtitle} · {layer.get('note', '')}")
                if layer.get("errors"):
                    for err in layer["errors"]:
                        st.warning(f"{SOURCE_NAMES.get(err.get('source',''), err.get('source','Источник'))}: {err.get('message','ошибка')}")
                if layer.get("warnings"):
                    for warn in layer["warnings"][:5]:
                        st.caption(f"Предупреждение: {warn.get('message','')}")
                if key == "official_indications":
                    st.info("В этой версии нет автоматического извлечения показаний из инструкции/ГРЛС. Используйте официальные источники ниже и сверяйте дату редакции инструкции.")
                    for link in layer.get("external_links", []):
                        st.link_button(link["label"], link["url"])
                elif not items:
                    if layer.get("errors"):
                        st.info("Данные слоя неполные из-за ошибок источников; это не означает отсутствие упоминаний.")
                    else:
                        st.info("Упоминаний в этом слое не найдено в выбранном диапазоне/источниках.")
                else:
                    for idx, item in enumerate(items[:15], start=1):
                        title = item.get("title") or "Запись без названия"
                        st.markdown(f"**{idx}. {title}**")
                        meta = [SOURCE_NAMES.get(item.get("source"), item.get("source", "Источник"))]
                        if item.get("published"):
                            meta.append(str(item["published"]))
                        if item.get("trial_id"):
                            meta.append(f"NCT: {item['trial_id']}")
                        if item.get("doi"):
                            meta.append(f"DOI: {item['doi']}")
                        if item.get("icd_codes"):
                            meta.append(f"МКБ-10: {item['icd_codes']}")
                        st.caption(" · ".join(meta))
                        if item.get("match_explanation"):
                            st.caption(f"Почему найдено: {item['match_explanation']}")
                        if item.get("provenance_notice"):
                            st.caption(item["provenance_notice"])
                        if item.get("study_status"):
                            st.caption(f"Статус реестра: {trial_status_ru(item['study_status'])}")
                        if item.get("url"):
                            st.link_button("Открыть первоисточник", item["url"])
                        summary = str(item.get("summary") or item.get("abstract") or "").strip()
                        if summary:
                            st.write(summary[:700] + ("…" if len(summary) > 700 else ""))
                        st.divider()

        report_lines = [
            "Карточка препарата — навигационный отчёт",
            f"Препарат: {profile['drug_name']}",
            f"Термины: {', '.join(profile['query_terms'])}",
            f"Период: {date_from.isoformat()} — {date_to.isoformat()}",
            "",
        ]
        for key, (label, _) in layer_labels.items():
            layer = profile["layers"].get(key, {})
            report_lines.append(f"[{label}]")
            report_lines.append(layer.get("note", ""))
            if key == "official_indications":
                report_lines.append("Автоматическое извлечение не подключено; проверьте ГРЛС/инструкцию.")
            for item in layer.get("items", [])[:10]:
                report_lines.append(f"- {item.get('title','Без названия')} | {item.get('url','')} | {item.get('match_explanation','')}")
            if not layer.get("items") and key != "official_indications":
                report_lines.append("- Упоминаний не найдено / слой неполный.")
            report_lines.append("")
        report_lines.append("Ограничения:")
        report_lines.extend([f"- {n}" for n in profile.get("not_checked", [])])
        with st.expander("Текстовый отчёт карточки для копирования"):
            st.text_area("Отчёт карточки", "\n".join(report_lines), height=280, key="drug_card_report")

with compare_tab:
    st.subheader("Сравнение двух препаратов/вмешательств")
    st.write(
        "Навигационное сравнение ландшафтов данных: где упоминаются, в каких исследованиях/КР/публикациях. "
        "Это не сравнение эффективности и не рекомендация по выбору терапии."
    )
    col_a, col_b = st.columns(2)
    with col_a:
        drug_a = st.text_input("Препарат A (МНН)", placeholder="metformin", key="compare_a")
    with col_b:
        drug_b = st.text_input("Препарат B (МНН)", placeholder="semaglutide", key="compare_b")
    compare_rows = st.slider("Максимум записей на слой", 5, 15, 8, key="compare_rows")
    if st.button("Сравнить", type="primary", key="run_compare"):
        try:
            with st.spinner("Собираю навигационное сравнение…"):
                st.session_state["drug_comparison"] = compare_drugs(
                    drug_a=drug_a, drug_b=drug_b,
                    date_from=date_from, date_to=date_to, rows=compare_rows,
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось выполнить сравнение. Проверьте доступность источников.")

    comparison = st.session_state.get("drug_comparison")
    if comparison:
        st.divider()
        pa, pb = comparison["profile_a"], comparison["profile_b"]
        st.markdown(f"### {comparison['drug_a']}  vs  {comparison['drug_b']}")
        ent_cols = st.columns(2)
        for col, p, name in ((ent_cols[0], pa, comparison["drug_a"]), (ent_cols[1], pb, comparison["drug_b"])):
            with col:
                ent = p.get("entity") or {}
                st.caption(f"{name}: {ent.get('canonical_mnn_ru') or ent.get('canonical_mnn') or name} · {ent.get('atc') or 'ATC н/д'} · {ent.get('drug_class') or 'класс н/д'}")
                if ent.get("synonyms"):
                    st.caption("Синонимы: " + ", ".join(ent["synonyms"][:8]))
        with st.expander("Что не проверялось при сравнении"):
            for note in comparison.get("not_checked", []):
                st.write(f"- {note}")
        layer_labels = {
            "official_indications": "Официальные показания",
            "studies": "Исследования",
            "guidelines": "КР / каталог",
            "literature": "Литература",
            "safety_mentions": "Упоминания безопасности",
        }
        # Summary table
        rows = []
        for key, label in layer_labels.items():
            ca = len(pa["layers"].get(key, {}).get("items", []))
            cb = len(pb["layers"].get(key, {}).get("items", []))
            if key == "official_indications":
                ca, cb = "внешняя проверка", "внешняя проверка"
            rows.append({"Слой": label, comparison["drug_a"]: ca, comparison["drug_b"]: cb})
        st.table(rows)
        st.caption("Числа показывают количество найденных записей в навигационных слоях, не качество доказательств и не превосходство препарата.")

        detail_cols = st.columns(2)
        for col, p, name in ((detail_cols[0], pa, comparison["drug_a"]), (detail_cols[1], pb, comparison["drug_b"])):
            with col:
                st.markdown(f"#### {name}")
                for key, label in layer_labels.items():
                    layer = p["layers"].get(key, {})
                    items = layer.get("items", [])
                    with st.expander(f"{label} · {len(items) if key != 'official_indications' else 'внешняя проверка'}"):
                        st.caption(layer.get("note", ""))
                        if key == "official_indications":
                            for link in layer.get("external_links", []):
                                st.link_button(link["label"], link["url"], key=f"cmp_{name}_{key}_{link['label']}")
                        else:
                            for item in items[:8]:
                                st.write(f"- [{item.get('title','Без названия')}]({item.get('url')})" if item.get("url") else f"- {item.get('title','Без названия')}")
                                if item.get("match_explanation"):
                                    st.caption(f"  Почему найдено: {item['match_explanation']}")

        # Combined graph from studies
        st.markdown("#### Сравнительный граф по исследованиям")
        st.caption("Граф строится по исследованиям ClinicalTrials.gov, найденным для обоих препаратов. Цвет термина показывает, к какому запросу относится совпадение. Это навигация по реестру, не сравнение эффективности.")
        try:
            from evidence_radar import search_trial_publications
            combined_radar = search_trial_publications(
                terms=[comparison["drug_a"], comparison["drug_b"]],
                date_from=date_from,
                date_to=date_to,
                trial_limit=min(20, int(compare_rows) * 2),
                publications_per_trial=5,
                pubmed_check_limit=20,
            )
            if combined_radar.trials:
                cmp_graph = build_evidence_graph(combined_radar)
                evidence_graph(cmp_graph, height=720, key="compare_graph")
                st.caption(f"Вершин: {cmp_graph['meta']['node_count']} · связей: {cmp_graph['meta']['link_count']}")
            else:
                st.info("Для сравнительного графа не найдено исследований в выбранном диапазоне.")
        except Exception:
            st.warning("Не удалось построить сравнительный граф. Проверьте доступность ClinicalTrials.gov/PubMed.")

        report_lines = [
            "Сравнительный навигационный отчёт",
            f"A: {comparison['drug_a']}",
            f"B: {comparison['drug_b']}",
            f"Период: {date_from.isoformat()} — {date_to.isoformat()}",
            "",
        ]
        for key, label in layer_labels.items():
            ca = len(pa["layers"].get(key, {}).get("items", []))
            cb = len(pb["layers"].get(key, {}).get("items", []))
            report_lines.append(f"{label}: {comparison['drug_a']}={ca}, {comparison['drug_b']}={cb}")
        report_lines.append("")
        report_lines.append("Ограничения:")
        report_lines.extend([f"- {n}" for n in comparison.get("not_checked", [])])
        with st.expander("Текстовый отчёт сравнения"):
            st.text_area("Отчёт сравнения", "\n".join(report_lines), height=220, key="compare_report")

with rag_tab:
    st.subheader("ИИ-помощник по источникам (RAG)")
    st.write(
        "Помощник ищет релевантные источники в проекте (литература + каталог КР), формирует контекст с цитатами "
        "и, если настроен LLM по API-ключу, составляет навигационный ответ. Это не клиническая рекомендация."
    )
    st.info(
        "Ключ API можно задать через переменные окружения OPENAI_API_KEY / LLM_API_KEY (и опционально LLM_BASE_URL, LLM_MODEL) "
        "или ввести ниже только для текущей сессии. Ключ не записывается в репозиторий и не сохраняется в config.yaml."
    )
    with st.expander("Настройка LLM для текущей сессии"):
        session_api_key = st.text_input("API key (только сессия)", type="password", key="rag_api_key")
        session_base_url = st.text_input("Base URL", value=os.getenv("LLM_BASE_URL", "https://api.openai.com/v1"), key="rag_base_url")
        session_model = st.text_input("Model", value=os.getenv("LLM_MODEL", "gpt-4o-mini"), key="rag_model")
        session_llm_config = {
            "api_key": session_api_key.strip(),
            "base_url": session_base_url.strip(),
            "model": session_model.strip(),
        }
        if session_api_key:
            st.caption("Ключ введён для текущей сессии Streamlit и будет использован только в этом запуске.")

    rag_question = st.text_area(
        "Вопрос для навигации по источникам",
        placeholder="Где в литературе и клинических рекомендациях упоминается метформин при сахарном диабете 2 типа?",
        key="rag_question",
        height=100,
    )
    rag_rows = st.slider("Максимум источников на поиск", 3, 10, 6, key="rag_rows")
    if st.button("Найти и ответить", type="primary", key="run_rag"):
        try:
            with st.spinner("Ищу источники и формирую ответ…"):
                st.session_state["rag_result"] = answer_with_rag(
                    rag_question,
                    date_from=date_from,
                    date_to=date_to,
                    rows=rag_rows,
                    session_llm_config=session_llm_config if (session_llm_config.get("api_key") or os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY")) else None,
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось выполнить RAG-запрос. Проверьте источники и настройки LLM.")

    rag = st.session_state.get("rag_result")
    if rag:
        st.divider()
        if rag.get("entities"):
            st.caption("Распознанные сущности из словаря: " + ", ".join(f"{e.get('canonical_mnn')} ({e.get('canonical_mnn_ru','')})" for e in rag["entities"]))
        if rag.get("llm_error"):
            st.warning(rag["llm_error"])
        st.markdown("### Ответ")
        st.write(rag.get("answer") or "Ответ пуст.")
        if rag.get("model"):
            st.caption(f"Модель: {rag['model']}")
        if rag.get("citations"):
            st.markdown("### Цитируемые источники")
            for c in rag["citations"]:
                title = c.get("title") or "Без названия"
                url = c.get("url")
                label = f"[{c['n']}] {title}"
                if url:
                    st.markdown(f"- [{label}]({url})  \n  {SOURCE_NAMES.get(c.get('source',''), c.get('source',''))} · {c.get('published','')} ")
                else:
                    st.markdown(f"- {label}  \n  {SOURCE_NAMES.get(c.get('source',''), c.get('source',''))} · {c.get('published','')}")
                if c.get("snippet"):
                    st.caption(c["snippet"])
        if rag.get("warnings"):
            with st.expander("Предупреждения поиска"):
                for w in rag["warnings"]:
                    st.write(f"- {w}")
        if rag.get("errors"):
            with st.expander("Ошибки поиска"):
                for e in rag["errors"]:
                    st.write(f"- {e}")
        with st.expander("Что не проверялось"):
            for n in rag.get("not_checked", []):
                st.write(f"- {n}")

with radar_tab:
    st.subheader("Клинические исследования и связанные публикации")
    st.write(
        "Ищем записи ClinicalTrials.gov по теме, затем проверяем связанные публикации в PubMed "
        "по номеру NCT. Такая связь помогает ориентироваться в источниках, но не оценивает эффективность и не гарантирует полноту."
    )
    st.info(
        "Если PubMed не содержит ссылки на номер NCT, публикация может не попасть в эту карту. "
        "Сообщение «связанных записей не найдено» не означает, что публикаций не существует. "
        "Совпадение запроса показывается с указанием поля; оно означает текстовую релевантность, не клиническое доказательство."
    )
    st.checkbox(
        "Включать записи без явного совпадения поискового термина",
        value=False,
        key="radar_include_unmatched",
        help="По умолчанию граф и список сосредоточены на записях с найденным текстовым совпадением. Это объяснимый лексический фильтр, а не экспертная оценка релевантности.",
    )
    if st.button("Подставить пример темы", key="fill_radar_example"):
        st.session_state["radar_terms"] = "сахарный диабет 2 типа\nType 2 diabetes\nметформин\nmetformin"
    radar_terms_text = st.text_area(
        "Тема, заболевание или действующее вещество — по одному термину на строку",
        placeholder="сахарный диабет 2 типа\nType 2 diabetes\nагонист рецептора GLP-1\nGLP-1 receptor agonist",
        help="Можно указать русскую формулировку и её английский эквивалент отдельными строками: ищется совпадение хотя бы с одним термином. Автоматического перевода или транслитерации нет.",
        max_chars=2100,
        key="radar_terms",
    )
    radar_limit = st.slider(
        "Число исследований для карты",
        min_value=1,
        max_value=1000,
        value=5,
        step=1,
        key="radar_limit",
        help="ClinicalTrials.gov может вернуть до 1000 записей за запрос. Для такого объёма граф ограничивает число отображаемых связанных сущностей.",
    )
    pubmed_check_limit = st.number_input(
        "Проверить связи PubMed максимум для первых исследований",
        min_value=0,
        max_value=1000,
        value=100,
        step=10,
        key="pubmed_check_limit",
        help="Каждая проверка — отдельный сетевой запрос к PubMed. Поставьте 0, чтобы построить карту без поиска статей, или увеличьте лимит осознанно: большие значения могут заметно замедлить поиск.",
    )
    if st.button("Построить карту исследований", type="primary", key="run_radar"):
        st.session_state.pop("evidence_radar", None)
        st.session_state.pop("evidence_brief", None)
        try:
            radar_terms = parse_terms(radar_terms_text)
            with st.spinner("Ищем исследования и связанные статьи…"):
                st.session_state["evidence_radar"] = search_trial_publications(
                    terms=radar_terms,
                    date_from=date_from,
                    date_to=date_to,
                    trial_limit=radar_limit,
                    publications_per_trial=10,
                    pubmed_check_limit=int(pubmed_check_limit),
                )
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось построить карту. Проверьте подключение и доступность источников, затем повторите запрос.")
    current_radar = st.session_state.get("evidence_radar")
    if current_radar is None or not current_radar.trials:
        st.markdown("#### Демонстрация графа")
        st.info("Ниже показаны только вымышленные учебные данные для проверки графа. Это не настоящие исследования, авторы, препараты или медицинские результаты.")
        evidence_graph(
            build_demo_evidence_graph(),
            height=920,
            key="evidence_graph_demo",
        )

brief = st.session_state.get("evidence_brief")
if brief is not None:
    st.divider()
    if brief.mode == "medication_safety":
        st.subheader("Найденная литература — не вердикт о совместимости")
        st.caption("Для каждой записи применён лексический фильтр: заголовок или аннотация должны содержать все указанные названия.")
    else:
        st.subheader("Результаты поиска")
    if brief.errors:
        st.warning("Один или несколько источников завершились ошибкой. Выдача может быть неполной.")
        for error in brief.errors:
            source_id = error.get("source", "")
            st.caption(f"{SOURCE_NAMES.get(source_id, source_id or 'Источник')}: {error.get('message', 'ошибка источника')}")
    if brief.warnings:
        with st.expander(f"Предупреждения ({len(brief.warnings)})"):
            for warning in brief.warnings:
                source_id = warning.get("source", "")
                st.write(f"{SOURCE_NAMES.get(source_id, source_id or 'Источник')}: {warning.get('message', 'предупреждение')}")
    if not brief.items:
        if brief.errors:
            st.info("Результатов нет; из-за ошибок источников это не подтверждает отсутствие публикаций.")
        elif brief.mode == "medication_safety":
            st.info("Записей, где в доступном заголовке или аннотации встретились все введённые названия, не найдено. Это не проверка безопасности.")
        else:
            st.info("По заданным терминам публикации не найдены в выбранном диапазоне.")
    else:
        ok_sources = sum(status in {"ok", "partial"} for status in brief.source_statuses.values())
        error_sources = sum(status == "error" for status in brief.source_statuses.values())
        metric_columns = st.columns(3)
        metric_columns[0].metric("Найдено записей", len(brief.items))
        metric_columns[1].metric("Источников ответили", f"{ok_sources}/{len(brief.source_statuses)}")
        metric_columns[2].metric("С ошибкой", error_sources)
        st.caption("Выдержки сформированы локально; совпадающие записи объединены по идентификаторам.")
        annotated_items = annotate_evidence_matches(list(brief.items), list(getattr(brief, "query_terms", []) or []))
        with st.expander("Что проверялось и чего не проверялось"):
            st.markdown("**Проверялось:** выбранные источники, текстовые поля заголовка/аннотации/метаданных, явные совпадения терминов.")
            st.markdown("**Не проверялось:**")
            for note in not_checked_summary(mode=brief.mode, selected_sources=list(brief.source_statuses.keys()), query_terms=list(getattr(brief, "query_terms", []) or [])):
                st.write(f"- {note}")
        for index, item in enumerate(annotated_items, start=1):
            title = item.get("title") or "Публикация без названия"
            with st.container(border=True):
                st.text(f"{index}. {title}")
                if item.get("url"):
                    st.link_button("Открыть первоисточник", item["url"])
                details = [SOURCE_NAMES.get(item.get("source"), item.get("source", "Источник"))]
                if item.get("published"):
                    details.append(str(item["published"]))
                if item.get("venue"):
                    details.append(str(item["venue"]))
                if item.get("doi"):
                    details.append(f"DOI: {item['doi']}")
                if item.get("cited_by_count") is not None:
                    details.append(f"Цитирований: {item['cited_by_count']}")
                article_types = [article_type_ru(value) for value in item.get("article_types") or []]
                if article_types:
                    details.append("Тип: " + ", ".join(article_types[:3]))
                st.caption(" · ".join(details))
                source_note = SOURCE_NOTES.get(item.get("source"))
                if item.get("authors"):
                    st.caption("Авторы: " + str(item["authors"]))
                if source_note:
                    st.caption(source_note)
                evidence_sources = [sid for sid in item.get("evidence_sources", []) if sid != item.get("source")]
                if evidence_sources:
                    indexed_elsewhere = ", ".join(SOURCE_NAMES.get(sid, sid) for sid in evidence_sources)
                    st.caption(f"Дубликаты/совпадения метаданных также найдены в: {indexed_elsewhere}")
                if item.get("match_explanation"):
                    st.caption(f"Почему найдено: {item['match_explanation']}")
                if item.get("study_status"):
                    st.caption(f"Статус записи исследования: {trial_status_ru(item['study_status'])} · реестровая запись не является публикацией результатов")
                summary = str(item.get("summary") or "").strip()
                if summary:
                    st.write(summary)
                    if item.get("summary_method") == "metadata_only":
                        st.caption("Описание библиографических метаданных, не резюме полного текста.")
                    else:
                        st.caption("Краткая экстрактивная выдержка; проверьте контекст и выводы в оригинале.")
                        target = "ru" if not translator.mostly_cyrillic(summary) else "en"
                        target_label = "русский" if target == "ru" else "английский"
                        translation_key = f"evidence_translation:{item.get('identifier', index)}"
                        translated = st.session_state.get(translation_key)
                        if translated:
                            st.info(translated)
                            st.caption("При переводе текст выдержки отправляется в Google Translate. Оригинал остаётся выше.")
                            if st.button("Скрыть перевод", key=f"hide_{index}_{item.get('identifier', index)}"):
                                st.session_state.pop(translation_key, None)
                                st.rerun()
                        elif st.button(f"Перевести на {target_label}", key=f"translate_{index}_{item.get('identifier', index)}"):
                            with st.spinner("Переводим выдержку…"):
                                try:
                                    st.session_state[translation_key] = translator.translate_text(summary, target)
                                except translator.TranslatorUnavailable:
                                    st.warning("Google Translate недоступен; оригинальный текст выше не изменён.")
                                else:
                                    st.rerun()
                elif item.get("abstract"):
                    with st.expander("Показать доступную аннотацию"):
                        st.text(item["abstract"])
                if item.get("abstract") and item.get("abstract") != summary:
                    with st.expander("Исходная аннотация / описание"):
                        st.text(item["abstract"])
                if item.get("status"):
                    st.caption(item["status"])

    with st.expander("Статус источников"):
        if brief.source_statuses:
            for source_id, status in brief.source_statuses.items():
                st.write(f"**{SOURCE_NAMES.get(source_id, source_id)}:** {source_status_ru(status)}")
        else:
            st.write("Источники не сообщили статус.")

full_radar = st.session_state.get("evidence_radar")
if full_radar is not None:
    total_trial_count = len(full_radar.trials)
    for link in full_radar.trials:
        if "relevance_status" not in link.trial:
            matched_terms, match_fields = match_query_terms(link.trial, full_radar.query_terms)
            link.trial["matched_query_terms"] = matched_terms
            link.trial["query_match_fields"] = match_fields
            link.trial["relevance_status"] = "explicit_match" if matched_terms else "unmatched_text"
    matched_links = [link for link in full_radar.trials if link.trial.get("relevance_status") == "explicit_match"]
    unmatched_links = [link for link in full_radar.trials if link.trial.get("relevance_status") != "explicit_match"]
    include_unmatched = bool(st.session_state.get("radar_include_unmatched", False))
    radar = full_radar
    display_radar = replace(full_radar, trials=[*matched_links, *unmatched_links] if include_unmatched else matched_links)
    st.divider()
    st.subheader("Карта исследований")
    trial_count = len(display_radar.trials)
    linked_count = sum(bool(link.publications) for link in display_radar.trials)
    results_count = sum(bool(link.trial.get("has_results")) for link in display_radar.trials)
    metric_columns = st.columns(4)
    metric_columns[0].metric("Получено записей", total_trial_count)
    metric_columns[1].metric("С явным совпадением", len(matched_links))
    metric_columns[2].metric("С результатами в реестре", results_count)
    metric_columns[3].metric("Со связанной публикацией", linked_count)
    st.caption("Числа описывают найденные записи и связи, не количество независимых доказательств и не оценку качества исследований.")
    if unmatched_links:
        st.warning(f"{len(unmatched_links)} записей не содержат буквального или заданного словарём совпадения в проверенных полях. По умолчанию они исключены из графа; включить их можно переключателем выше.")
    for error in radar.errors:
        source_id = error.get("source", "")
        source_name = SOURCE_NAMES.get(source_id.split(":", 1)[0], source_id or "Источник")
        st.warning(f"{source_name}: {error.get('message', 'ошибка источника')}")
    if radar.warnings:
        with st.expander(f"Предупреждения карты ({len(radar.warnings)})"):
            for warning in radar.warnings:
                st.write(warning.get("message", "Предупреждение источника"))
    if not radar.trials:
        if radar.errors:
            st.info("Не удалось получить карту полностью; проверьте статусы источников.")
        else:
            st.info("Исследования по этому запросу и диапазону дат не найдены.")
    if radar.trials:
        summary_data = build_evidence_graph(display_radar)
        graph_data = build_evidence_graph(radar)
        graph_data["meta"]["show_unmatched_default"] = include_unmatched
        summary_meta = summary_data["meta"]
        if not display_radar.trials and unmatched_links:
            st.info("Для сводки и списка сейчас включён строгий режим: явные совпадения не найдены. Полный граф ниже начнёт с неподтверждённых записей скрытыми; включите их внутри графа или переключателем выше.")
        st.markdown("#### Сводка перед графом")
        completed_count = sum(count for status, count in summary_meta["trial_status_counts"].items() if status == "COMPLETED")
        no_pub_count = max(0, summary_meta["trial_count"] - summary_meta["trials_with_linked_publications"])
        summary_columns = st.columns(4)
        summary_columns[0].metric("Завершено (статус реестра)", completed_count)
        summary_columns[1].metric("С результатами в реестре", summary_meta["registry_results_count"])
        summary_columns[2].metric("Со связью NCT → PubMed", summary_meta["trials_with_linked_publications"])
        summary_columns[3].metric("Без найденной связи по NCT", no_pub_count)
        st.caption(
            "Сводка описывает найденные записи, а не качество доказательств. "
            "«Нет связи по NCT» означает только отсутствие найденной связи в PubMed по этому идентификатору."
        )
        with st.expander("Как читать карту врачу/исследователю", expanded=False):
            st.markdown(
                "- **Сначала** проверьте исследования с явным совпадением термина, статусом и разделом результатов в реестре.\n"
                "- **Затем** откройте связанные публикации PubMed и сравните реестровую запись с текстом статьи.\n"
                "- **Проверьте** дизайн, популяцию, вмешательство, исходы, даты и первоисточник.\n"
                "- **Не трактуйте** узел/ребро как доказательство эффективности, безопасности или клиническую рекомендацию.\n"
                "- Используйте поиск по карте, фильтры и фокус на окружении вершины, чтобы быстро находить упоминания сущностей."
            )
        top_columns = st.columns(2)
        for column, title, entries in (
            (top_columns[0], "Частые состояния в записях", summary_meta["top_conditions"]),
            (top_columns[1], "Частые вмешательства", summary_meta["top_interventions"]),
        ):
            with column:
                st.markdown(f"**{title}**")
                if entries:
                    for entry in entries[:6]:
                        st.write(f"{entry['label']} · {entry['count']} записей")
                else:
                    st.caption("Нет данных")
        status_items = sorted(summary_meta["trial_status_counts"].items(), key=lambda item: (-item[1], item[0]))
        if status_items:
            with st.expander("Статусы исследований в текущей выборке"):
                for status_code, count in status_items:
                    st.write(f"{trial_status_ru(status_code)}: {count}")
        st.markdown("#### Интерактивный граф")
        st.caption(
            "Щёлкните поле графа: WASD или стрелки перемещают вид, перетаскивание вращает граф, колесо меняет масштаб, "
            "правая кнопка или Shift + перетаскивание — сдвигают вид. Поиск по карте фильтрует вершины по NCT, PMID, названию, препарату или автору. "
            "Клик открывает карточку; кнопка окружения показывает связанные вершины. Цвет ребра показывает тип связи; числовой оценки уверенности нет."
        )
        evidence_graph(graph_data, height=920, key="evidence_graph_component")
        st.caption(
            f"Визуализировано узлов: {graph_data['meta']['node_count']} · связей: {graph_data['meta']['link_count']}. "
            "Авторы из PubMed представлены отдельными записями и не объединяются по одному имени."
        )
        if graph_data["meta"]["node_limit_reached"]:
            st.warning("Достигнут предел графа в 20 000 вершин. Список исследований ниже содержит все найденные записи.")
        if graph_data["meta"]["truncated_papers"]:
            st.caption(
                f"Граф ограничивает число публикаций значением {graph_data['meta']['max_papers']}; подробный список ниже содержит все найденные исследования."
            )
        with st.expander("Краткий текстовый отчёт для копирования"):
            report_lines = [
                "Навигационный отчёт по карте научных связей",
                f"Запрос: {', '.join(full_radar.query_terms)}",
                f"Исследований в выборке: {summary_meta['trial_count']}",
                f"С явным совпадением: {summary_meta['matched_trial_count']}",
                f"С результатами в реестре: {summary_meta['registry_results_count']}",
                f"Со связью NCT → PubMed: {summary_meta['trials_with_linked_publications']}",
                f"Исходов из раздела результатов: {summary_meta['outcome_count']}",
                "",
                "Частые состояния:",
                *[f"- {entry['label']}: {entry['count']}" for entry in summary_meta["top_conditions"][:8]],
                "",
                "Частые вмешательства:",
                *[f"- {entry['label']}: {entry['count']}" for entry in summary_meta["top_interventions"][:8]],
                "",
                "Примечание: отчёт описывает найденные записи и связи. Это не клиническая рекомендация и не оценка эффективности/безопасности.",
            ]
            st.text_area("Отчёт", "\n".join(report_lines), height=260)
    displayed_trials = display_radar.trials[:100]
    for index, link in enumerate(displayed_trials, start=1):
        trial = link.trial
        with st.container(border=True):
            status = trial_status_ru(trial.get("study_status"))
            st.text(f"{index}. {trial.get('title') or 'Исследование без названия'}")
            st.caption(
                " · ".join(
                    filter(
                        None,
                        [
                            f"Номер NCT: {trial.get('trial_id')}" if trial.get("trial_id") else "",
                            status,
                            study_type_ru(trial.get("study_type")),
                            study_phase_ru(trial.get("study_phases")),
                        ],
                    )
                )
            )
            if trial.get("matched_query_terms"):
                for term, fields in trial.get("query_match_fields", {}).items():
                    st.caption(f"Совпадение «{term}» в полях: {', '.join(fields)}")
            else:
                st.warning("В доступных текстовых полях явное совпадение не найдено; проверьте запись вручную.")
            if trial.get("url"):
                st.link_button("Открыть запись ClinicalTrials.gov", trial["url"])
            trial_facts = []
            if trial.get("sponsor"):
                sponsor_text = str(trial["sponsor"])
                if trial.get("sponsor_class"):
                    sponsor_text += f" ({trial['sponsor_class']})"
                trial_facts.append(f"Спонсор: {sponsor_text}")
            if trial.get("published"):
                trial_facts.append(f"Первое размещение: {trial['published']}")
            if trial.get("study_start_date"):
                trial_facts.append(f"Начало: {trial['study_start_date']}")
            if trial.get("primary_completion_date"):
                trial_facts.append(f"Окончание основного этапа: {trial['primary_completion_date']}")
            if trial.get("enrollment_count") is not None:
                trial_facts.append(f"Выборка: {trial['enrollment_count']} ({trial.get('enrollment_type') or 'тип не указан'})")
            countries = trial.get("countries") or []
            if countries:
                countries_text = ", ".join(str(c) for c in countries[:6])
                if len(countries) > 6:
                    countries_text += f" (+{len(countries) - 6})"
                trial_facts.append(f"Страны: {countries_text}")
            if trial.get("location_count"):
                trial_facts.append(f"Площадок: {trial['location_count']}")
            if trial.get("has_results"):
                trial_facts.append("В реестре есть раздел результатов; наличие не означает подтверждение пользы")
            if trial_facts:
                st.write(" · ".join(trial_facts))
            eligibility = trial.get("eligibility") or {}
            eligibility_bits = []
            if eligibility.get("sex"):
                eligibility_bits.append(f"пол: {eligibility['sex']}")
            if eligibility.get("minimum_age") or eligibility.get("maximum_age"):
                eligibility_bits.append(f"возраст: {eligibility.get('minimum_age') or '?'}–{eligibility.get('maximum_age') or '?'}")
            if eligibility.get("healthy_volunteers") is True:
                eligibility_bits.append("здоровые добровольцы: да")
            elif eligibility.get("healthy_volunteers") is False:
                eligibility_bits.append("здоровые добровольцы: нет")
            if eligibility_bits:
                st.caption("Критерии включения (кратко): " + "; ".join(eligibility_bits))
            if trial.get("interventions"):
                st.caption(f"Вмешательства: {trial['interventions']}")
            primary_outcomes = trial.get("primary_outcomes") or []
            if primary_outcomes:
                with st.expander(f"Первичные исходы по протоколу · {len(primary_outcomes)}"):
                    for outcome in primary_outcomes:
                        if not isinstance(outcome, dict):
                            continue
                        st.markdown(f"**{outcome.get('measure') or 'Исход'}**")
                        if outcome.get("time_frame"):
                            st.caption(f"Срок: {outcome['time_frame']}")
                        if outcome.get("description"):
                            st.write(outcome["description"])
            if trial.get("summary"):
                st.markdown("**Краткое описание записи**")
                st.write(trial["summary"])
                st.caption("Экстрактивная выдержка из реестрового описания, не интерпретация результатов.")
            outcomes = trial.get("outcome_measures") or []
            if outcomes:
                with st.expander(f"Исходы и результаты реестра · {len(outcomes)}"):
                    for outcome in outcomes:
                        st.markdown(f"**{outcome.get('type') or 'Исход'}: {outcome.get('title') or 'Без названия'}**")
                        if outcome.get("time_frame"):
                            st.caption(f"Срок измерения: {outcome['time_frame']}")
                        if outcome.get("description"):
                            st.write(outcome["description"])
                        for item in outcome.get("analyses", []) + outcome.get("measurements", []):
                            st.write(f"• {item}")
                    st.caption("Значения приведены как сообщено в реестре; сервис не переинтерпретирует статистику и не оценивает риск систематической ошибки.")
            if link.publication_error:
                st.warning(link.publication_error)
            elif not link.publications:
                st.info("Связанная запись не найдена в PubMed по номеру NCT. Это не доказывает, что публикации не существует.")
            else:
                st.markdown(f"**Связанные записи PubMed · {len(link.publications)}**")
                for paper in link.publications:
                    with st.expander(paper.get("title") or "Публикация PubMed"):
                        paper_facts = [value for value in (paper.get("published"), paper.get("venue"), paper.get("pmid")) if value]
                        st.caption(" · ".join(paper_facts))
                        if paper.get("authors"):
                            st.write("Авторы: " + paper["authors"])
                        if paper.get("doi"):
                            st.write("DOI: " + paper["doi"])
                        if paper.get("url"):
                            st.link_button("Открыть в PubMed", paper["url"])
                        abstract = str(paper.get("abstract") or "").strip()
                        if abstract:
                            st.text(abstract)
                            target = "ru" if not translator.mostly_cyrillic(abstract) else "en"
                            target_label = "русский" if target == "ru" else "английский"
                            translation_key = f"radar_translation:{trial.get('trial_id')}:{paper.get('pmid', paper.get('identifier'))}"
                            translated = st.session_state.get(translation_key)
                            if translated:
                                st.info(translated)
                                note = "Текст отправлен в Google Translate; исходная аннотация показана выше."
                                if len(abstract) > translator.MAX_INPUT_CHARS:
                                    note += " Переведены первые 2000 символов."
                                st.caption(note)
                            elif st.button(
                                f"Перевести аннотацию на {target_label}",
                                key=f"translate_radar_{trial.get('trial_id')}_{paper.get('pmid', index)}",
                            ):
                                with st.spinner("Переводим аннотацию…"):
                                    try:
                                        st.session_state[translation_key] = translator.translate_text(abstract, target)
                                    except translator.TranslatorUnavailable:
                                        st.warning("Google Translate недоступен; оригинальная аннотация выше не изменена.")
                                    else:
                                        st.rerun()
    if len(radar.trials) > len(displayed_trials):
        st.caption(
            f"Подробно показаны первые {len(displayed_trials)} из {len(radar.trials)} исследований; все найденные записи учтены в графе и доступны в ClinicalTrials.gov."
        )
    with st.expander("Статус проверки связей"):
        for source_id, status in radar.source_statuses.items():
            source_name = SOURCE_NAMES.get(source_id.split(":", 1)[0], source_id)
            st.write(f"**{source_name}:** {source_status_ru(status)}")

st.caption(
    "Навигатор показывает источники и связи, а не клинический вердикт. Синтез выводов, автоматическая оценка уровня доказательности и проверка инструкций к препаратам пока не реализованы."
)
