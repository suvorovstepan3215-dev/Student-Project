"""Интерфейс Streamlit для навигатора по медицинским доказательствам."""

import hashlib
import json
import os
from dataclasses import replace
from datetime import date
from pathlib import Path

import streamlit as st

import store as evidence_store
import translate_ui
import translator
from agent_protocol import describe_chain, run_case
from citation_graph import build_citation_graph, hub_summary, shared_foundation
from contradictions import (
    build_contradiction_graph,
    contradictions_for_question,
    find_contradictions,
)
from contradictions import (
    summarize as summarize_contradictions,
)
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
from evidence_radar import search_trial_publications
from evidence_rag import DEMO_RAG_QUESTION, answer_with_rag, citation_anchor, link_citations_markdown
from evidence_rag import PRESETS as RAG_PRESETS
from evidence_relevance import match_query_terms
from graph_agents import build_agent_graph
from llm_client import GIGACHAT_BASE_URL, GIGACHAT_DEFAULT_MODEL, GIGACHAT_MODELS, describe_config
from llm_client import LOCAL_PRESETS as LLM_LOCAL_PRESETS
from llm_client import SMOKE_QUESTION as LLM_SMOKE_QUESTION
from llm_client import model_smoke_test as llm_smoke_test
from llm_client import ping as llm_ping
from policy_check import audit as policy_audit_fn
from scraper import SOURCE_NAMES
from skill_registry import catalog_public as skill_catalog_public
from skill_registry import measure_triggers as measure_skill_triggers
from skill_registry import read_skill as read_skill_text
from skill_registry import run_check as run_skill_check
from skill_registry import run_skill as run_any_skill
from table_cells import rows_for_table
from trace_log import TraceLog
from trace_matrix import build_matrix as build_trace_matrix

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
st.caption(
    "Английский текст переводится по кнопке: по умолчанию Яндекс Переводчик, затем локальный "
    "переводчик, затем Google. Текст уходит наружу только в момент нажатия, исходный текст "
    "остаётся показан. Настройка — в сайдбаре, раздел «Перевод английских текстов»."
)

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
    st.divider()
    translate_ui.settings_panel(key_prefix="evidence_translate")

if date_from > date_to:
    st.error("Начальная дата должна быть не позже конечной даты.")
    st.stop()

(
    literature_tab,
    medication_tab,
    drug_card_tab,
    compare_tab,
    rag_tab,
    radar_tab,
    contradictions_tab,
    citations_tab,
    control_tab,
) = st.tabs(
    [
        "Поиск публикаций",
        "Лекарственная литература",
        "Карточка препарата",
        "Сравнение",
        "ИИ-помощник (RAG)",
        "Карта научных связей",
        "Расхождения",
        "Цитирования",
        "Контроль и подпись",
    ]
)

# ---------------------------------------------------------------- governance UI
@st.cache_data(show_spinner=False, ttl=300)
def policy_audit_report() -> dict:
    """Cached: policy files change rarely, re-parsing on every rerun is wasteful."""
    return policy_audit_fn()


@st.cache_data(show_spinner=False, ttl=300)
def agent_graph() -> dict:
    return build_agent_graph()


@st.cache_data(show_spinner=False, ttl=300)
def trace_matrix_rows() -> list:
    return build_trace_matrix()["rows"]


@st.cache_resource(show_spinner=False)
def evidence_db() -> dict:
    """Открыть базу один раз на процесс и сказать, доступна ли она.

    `cache_resource` здесь по делу: схема создаётся один раз, а не на каждый
    rerun Streamlit. Если файл недоступен, интерфейс продолжает работать и
    честно пишет, что прогоны не сохраняются, — журнал не должен ронять ответ.
    """
    return evidence_store.init().as_dict()


def store_write(operation, *args, **kwargs):
    """Записать в базу, не превращая её отказ в ошибку интерфейса."""
    try:
        return operation(*args, **kwargs)
    except Exception:  # noqa: BLE001 - журнал прогонов не должен ломать ответ
        return None


def build_case_trace(rag_result: dict) -> TraceLog:
    """One navigation run becomes one case trace, with the same shape as governance/trace."""
    trace = TraceLog(case_id=f"case-{date.today().isoformat()}")
    root = trace.start(
        "navigator",
        "answer_evidence_question",
        payload={"question": rag_result.get("question", "")},
        note="Запрос врача",
    )
    trace.record(
        root,
        "rag_assistant",
        "retrieve_fragments",
        payload={"terms": rag_result.get("query_terms", [])},
        sources=sorted({f.get("source", "") for f in rag_result.get("fragments", []) if f.get("source")}),
        note=f"записей {rag_result.get('records_found', 0)}, фрагментов {len(rag_result.get('fragments', []))}",
    )
    trace.record(
        root,
        "rag_assistant",
        "generate_answer",
        payload={"llm_used": rag_result.get("llm_used"), "model": rag_result.get("model", "")},
        note="модель использована" if rag_result.get("llm_used") else "ответ без модели (фрагменты)",
    )
    check = rag_result.get("citation_check") or {}
    trace.record(
        root,
        "rag_assistant",
        "check_citations",
        decision="ok" if check.get("ok", True) else "error",
        payload={"unknown": check.get("unknown", [])},
        note=f"покрытие ссылками {check.get('coverage', 0):.0%}",
    )
    trace.record(root, "navigator", "export_report", decision="ask", note="Выгрузка отчёта ждёт подписи")
    return trace


def run_evidence_check(rag_result: dict) -> dict:
    """Same skill script the agent would call, so UI and agent agree."""
    return run_skill_check(
        {
            "answer": rag_result.get("answer", ""),
            "fragments": [
                {"n": fragment["rank"], "id": fragment["id"], "status": "active"}
                for fragment in rag_result.get("fragments", [])
            ],
        }
    )


def build_export_report(rag_result: dict, trace: TraceLog) -> str:
    lines = [
        "НАВИГАЦИОННЫЙ ОТЧЁТ",
        f"Дата: {date.today().isoformat()}",
        f"Вопрос: {rag_result.get('question', '')}",
        "",
        "ОТВЕТ",
        rag_result.get("answer", ""),
        "",
        "ИСТОЧНИКИ",
    ]
    for citation in rag_result.get("citations", []):
        lines.append(f"[{citation['n']}] {citation['title']} — {citation.get('source', '')}, {citation.get('published', '')}")
        if citation.get("url"):
            lines.append(f"    {citation['url']}")
    check = rag_result.get("citation_check") or {}
    lines += [
        "",
        "ПРОВЕРКА ССЫЛОК",
        f"Ссылки на невыданные фрагменты: {check.get('unknown') or 'нет'}",
        f"Покрытие ссылками: {check.get('coverage', 0):.0%}",
        "",
        "ЧТО НЕ ПРОВЕРЯЛОСЬ",
        *[f"- {note}" for note in rag_result.get("not_checked", [])],
        "",
        "ПРЕДЕЛ",
        "Навигация по источникам, не клиническая рекомендация. Решение принимает врач.",
        "",
        "ПОДПИСЬ",
        f"Событий в трассе: {len(trace.events)} · подписано: {'да' if trace.signed else 'нет'}",
    ]
    return "\n".join(lines)


DEMO_CORPUS = Path(__file__).resolve().parent.parent / "evalsets" / "demo_corpus.json"


@st.cache_data(show_spinner=False, ttl=600)
def demo_records() -> list[dict]:
    """Синтетический набор для расхождений и цитирований.

    Кэш не случаен: набор читается из файла и не меняется в течение сессии,
    а парсинг графа на каждый rerun — заметная задержка при вращении мышью.
    """
    data = json.loads(DEMO_CORPUS.read_text(encoding="utf-8"))
    return list(data["records"])


def records_from_session() -> list[dict]:
    """Записи, которые врач реально нашёл, плюс демонстрационный набор.

    Расхождения ищутся по тому, что уже есть в сессии: иначе вкладка жила бы
    отдельно от поиска. Демонстрационный набор добавляется, чтобы граф был
    непустым до первого запроса, но он помечен как синтетический.
    """
    found: list[dict] = []
    radar = st.session_state.get("evidence_radar")
    if radar is not None:
        for link in getattr(radar, "trials", []) or []:
            trial = getattr(link, "trial", None) or {}
            if trial:
                found.append(
                    {
                        "identifier": trial.get("trial_id") or trial.get("nct_id") or "",
                        "source": "clinicaltrials",
                        "kind": "trial",
                        "title": trial.get("title") or "Исследование",
                        "abstract": trial.get("summary") or "",
                        "published": str(trial.get("start_date") or ""),
                        "url": trial.get("url") or "",
                    }
                )
    brief = st.session_state.get("evidence_brief")
    if brief is not None:
        for item in getattr(brief, "items", []) or []:
            found.append(dict(item) if isinstance(item, dict) else getattr(item, "__dict__", {}))
    return []



def _render_graph_panel() -> None:
    """Нарисовать граф из session_state, не пересобирая его.

    Пересборка графа стоит около секунды на среднем ответе и кратно больше на
    больших выборках. Раньше она выполнялась внутри `if radar.trials:` на
    каждом перерисовывании — то есть на любой клик в любой вкладке.
    """
    graph = st.session_state.get("evidence_graph_data")
    if not graph:
        st.info("Постройте карту исследований, чтобы увидеть граф.")
        return
    meta = graph["meta"]
    st.markdown("#### Интерактивный граф")
    st.caption(
        "Щёлкните поле графа: WASD или стрелки перемещают вид, перетаскивание вращает граф, "
        "колесо меняет масштаб, правая кнопка или Shift + перетаскивание — сдвигают вид. "
        "Поиск по карте фильтрует вершины по NCT, PMID, названию, препарату или автору. "
        "Клик открывает карточку; кнопка окружения показывает связанные вершины. "
        "Цвет ребра показывает тип связи; числовой оценки уверенности нет."
    )
    evidence_graph(graph, height=920, key="evidence_graph_component")
    st.caption(
        f"Визуализировано узлов: {meta['node_count']} · связей: {meta['link_count']}. "
        "Авторы из PubMed представлены отдельными записями и не объединяются по одному имени."
    )


with literature_tab:
    st.subheader("Найдите публикации по теме")
    if st.button("Подставить пример запроса", key="fill_literature_example"):
        st.session_state["literature_terms"] = "сахарный диабет 2 типа\nType 2 diabetes\nагонист рецептора GLP-1\nGLP-1 receptor agonist"
    # Перевод с кнопки «Добавить английские варианты» переносится в поле ЗДЕСЬ:
    # ниже виджет уже создан, и менять его состояние Streamlit запрещает.
    translated_by = translate_ui.apply_pending_term("literature_terms")
    raw_terms = st.text_area(
        "Термины или фразы — по одному на строку",
        placeholder="сахарный диабет 2 типа\nType 2 diabetes\nагонист рецептора GLP-1\nGLP-1 receptor agonist",
        help="Подойдут публикации, содержащие хотя бы один из терминов. Для полноты добавляйте русский и английский варианты отдельными строками. Транслитерация — например, «sakharnyy diabet» — не является переводом и автоматически не преобразуется.",
        key="literature_terms",
        max_chars=2100,
    )
    if raw_terms.strip():
        translate_ui.add_translated_term(
            raw_terms,
            key="literature_terms",
            target_state_key="literature_terms",
            label="Добавить английские варианты терминов",
        )
        st.caption(
            "Английские базы (PubMed, Europe PMC, OpenAlex) индексируются по-английски: "
            "перевод термина добавляет его в поле выше отдельной строкой, исходные строки сохраняются."
        )
        if translated_by:
            st.caption(f"Добавлено переводом: {translated_by}")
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
    if st.button("Подставить пример препарата", key="fill_drug_card_example"):
        st.session_state["drug_card_name"] = "metformin"
        st.session_state["drug_card_synonyms"] = "метформин\nGlucophage"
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
        # Сводка слоёв — строкой, а не пятью metric-плашками: у metric значение
        # набрано крупно и переносится по словам, поэтому «внешняя проверка» в
        # узкой колонке не влезала в ячейку и обрезалась.
        summary_parts = []
        for key, (label, _) in layer_labels.items():
            layer = profile["layers"].get(key, {})
            value = "внешняя проверка" if key == "official_indications" else str(len(layer.get("items", [])))
            summary_parts.append(f"**{label}:** {value}")
        st.markdown(" · ".join(summary_parts))
        with st.expander("Что не проверялось в карточке препарата"):
            for note in profile.get("not_checked", []):
                st.write(f"- {note}")

        for key, (label, subtitle) in layer_labels.items():
            layer = profile["layers"].get(key, {})
            items = layer.get("items", [])
            st.divider()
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
                        snippet = summary[:700] + ("…" if len(summary) > 700 else "")
                        st.write(snippet)
                        translate_ui.translate_block(
                            snippet,
                            key=f"card_{key}_{idx}",
                            label="Перевести фрагмент",
                        )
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
    if st.button("Подставить пример сравнения", key="fill_compare_example"):
        st.session_state["compare_a"] = "metformin"
        st.session_state["compare_b"] = "semaglutide"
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
                # Короткая подпись: ячейка таблицы узкая, длинная строка в неё не влезает.
                ca, cb = "внешняя", "внешняя"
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
                            listed_titles = []
                            for item in items[:8]:
                                st.write(f"- [{item.get('title','Без названия')}]({item.get('url')})" if item.get("url") else f"- {item.get('title','Без названия')}")
                                if item.get("match_explanation"):
                                    st.caption(f"  Почему найдено: {item['match_explanation']}")
                                if item.get("title"):
                                    listed_titles.append(str(item["title"]))
                            joined_titles = "\n".join(listed_titles)
                            if joined_titles and not translator.mostly_cyrillic(joined_titles):
                                translate_ui.translate_block(
                                    joined_titles,
                                    key=f"cmp_{name}_{key}",
                                    label="Перевести названия",
                                )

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
        "Помощник проходит полный контур: находит источники в проекте (литература и каталог КР), "
        "режет их на цитируемые фрагменты, отбирает лучшие гибридным поиском (BM25 + вектор, RRF), "
        "и только их отдаёт модели. Ссылки в ответе проверяет код, а не модель."
    )
    st.warning(
        "Навигация по источникам, а не клиническая рекомендация: помощник не ставит диагноз, "
        "не назначает лечение и не подбирает дозу. Решение принимает врач."
    )
    llm_status = describe_config(st.session_state.get("rag_provider_config"))
    with st.expander("Настройка модели", expanded=not llm_status.get("configured")):
        provider_options = {
            "gigachat": "GigaChat (Сбер, AI Studio) — российский сервис, ключ вставляется напрямую",
            "local": "Локальная модель (Ollama / Atomic Chat / vLLM / llama.cpp)",
            "yandex": "Яндекс GPT (Yandex AI Studio)",
            "remote": "Другой сервис по API-ключу (OpenAI-совместимый)",
        }
        # По умолчанию — локальная модель: правило курса в том, что данные
        # пациента не покидают контур, и облако не должно выбираться само.
        # Облачный провайдер — осознанное действие врача, а не стартовое значение.
        current_provider = llm_status.get("family") or llm_status.get("provider") or "local"
        if current_provider == "remote":
            current_provider = "remote"
        if current_provider not in provider_options:
            current_provider = "local"
        if not st.session_state.get("rag_provider") and os.getenv("GIGACHAT_API_KEY") and not os.getenv("LLM_PROVIDER"):
            # Ключ в окружении — явный выбор администратора, но он тоже
            # показывается подписью, чтобы не выглядело как значение по умолчанию.
            st.session_state["rag_provider"] = "gigachat"
            current_provider = "gigachat"
        selected_provider = st.radio(
            "Провайдер",
            list(provider_options),
            index=list(provider_options).index(current_provider) if current_provider in provider_options else 0,
            format_func=lambda key: provider_options[key],
            key="rag_provider",
            horizontal=False,
        )
        # Список «Локальный сервер» раньше показывался всегда и сбивал с толку:
        # при выбранном GigaChat выглядело так, будто запросы идут в localhost.
        preset_name = "atomic"
        if selected_provider == "local":
            preset_name = st.selectbox(
                "Локальный сервер",
                list(LLM_LOCAL_PRESETS),
                format_func=lambda name: LLM_LOCAL_PRESETS[name]["label"],
                key="rag_local_preset",
                help="Atomic Chat поднимает OpenAI-совместимый сервер на localhost:1337/v1. "
                "Адрес всё равно проверяется политикой: наружу он не выйдет.",
            )
        preset = LLM_LOCAL_PRESETS[preset_name]
        if selected_provider == "local":
            default_base, default_model = preset["base_url"], preset["model"]
            if st.session_state.get("rag_local_preset_prev") != preset_name:
                st.session_state["rag_local_preset_prev"] = preset_name
                st.session_state["rag_base_url"] = preset["base_url"]
                st.session_state["rag_base_url_owner"] = "local"
        elif selected_provider == "yandex":
            default_base, default_model = "https://llm.api.cloud.yandex.net/v1", ""
        elif selected_provider == "gigachat":
            default_base, default_model = GIGACHAT_BASE_URL, GIGACHAT_DEFAULT_MODEL
        else:
            default_base, default_model = "https://api.openai.com/v1", "gpt-4o-mini"

        # Адрес — свойство провайдера, а не поле, которое живёт само по себе.
        # Раньше при смене провайдера поле просто удалялось, и адрес брался из
        # LLM_BASE_URL или из пресета — так у GigaChat оказывался localhost:1337.
        # Теперь помним, какому провайдеру принадлежит введённый адрес, и
        # показываем чужой адрес только в локальном режиме (там это осознанно).
        owner = st.session_state.get("rag_base_url_owner")
        if owner != selected_provider:
            if owner is None and selected_provider == "local" and "rag_base_url" in st.session_state:
                st.session_state["rag_base_url_owner"] = "local"  # адрес из окружения — локальный
            else:
                st.session_state.pop("rag_base_url", None)
                st.session_state["rag_base_url_owner"] = selected_provider
        if st.session_state.pop("rag_base_url_fix_requested", False):
            st.session_state["rag_base_url"] = default_base
            st.session_state["rag_base_url_owner"] = selected_provider
        env_base = os.getenv("LLM_BASE_URL", "").strip()
        provider_hosts = {"gigachat": "api.aistudio.giga.chat", "yandex": "llm.api.cloud.yandex.net"}
        provider_host = provider_hosts.get(selected_provider)
        ignored_env = ""
        if provider_host and provider_host not in env_base:
            # LLM_BASE_URL от Atomic Chat/Ollama не должен подставляться в GigaChat.
            ignored_env = env_base
            env_base = ""
        preset_base = env_base or default_base
        # Значение поля живёт в session_state: иначе Streamlit одновременно
        # получает и value=, и запись через состояние, и печатает предупреждение.
        if "rag_base_url" not in st.session_state:
            st.session_state["rag_base_url"] = preset_base
        col_url, col_model = st.columns(2)
        with col_url:
            session_base_url = st.text_input(
                "Base URL",
                key="rag_base_url",
                help=f"Адрес API. Для GigaChat по умолчанию {GIGACHAT_BASE_URL}.",
            )
            if ignored_env:
                st.caption(
                    f"Переменная LLM_BASE_URL={ignored_env} в окружении не применяется: "
                    f"для этого провайдера адрес фиксирован. Уберите её, чтобы не путаться."
                )
            if selected_provider == "gigachat" and session_base_url.strip().rstrip("/") != GIGACHAT_BASE_URL:
                st.caption(f"Для GigaChat адрес должен быть {GIGACHAT_BASE_URL} — сейчас указан другой сервис.")
                if st.button("Вернуть адрес GigaChat", key="rag_fix_gigachat_url"):
                    st.session_state["rag_base_url_fix_requested"] = True
                    st.rerun()
        with col_model:
            if selected_provider == "gigachat":
                session_model = st.selectbox(
                    "Model",
                    list(GIGACHAT_MODELS),
                    index=list(GIGACHAT_MODELS).index(default_model) if default_model in GIGACHAT_MODELS else 0,
                    key="rag_model_gigachat",
                    help="Список — каталог AI Studio. Точный набор для вашего ключа покажет "
                    "кнопка «Проверить подключение» (GET /models).",
                )
            else:
                session_model = st.text_input(
                    "Model",
                    value=os.getenv("LLM_MODEL", default_model),
                    key="rag_model",
                    placeholder="gpt://<folder-id>/yandexgpt-lite/latest" if selected_provider == "yandex" else "",
                )
        session_api_key = ""
        allow_remote = False
        auth_scheme = "bearer"
        if selected_provider == "gigachat":
            # Ключ из окружения показываем в поле как готовый к работе: иначе
            # пустое поле перекрывало GIGACHAT_API_KEY пустой строкой.
            if "rag_gigachat_key" not in st.session_state and os.getenv("GIGACHAT_API_KEY"):
                st.session_state["rag_gigachat_key"] = os.getenv("GIGACHAT_API_KEY", "")
            session_api_key = st.text_input(
                "Ключ API GigaChat (только эта сессия)",
                type="password",
                key="rag_gigachat_key",
                help="AI Studio → «Получить ключ». Вставляется как есть, обмен на токен не нужен. "
                "Либо задайте GIGACHAT_API_KEY в окружении.",
            )
            allow_remote = st.checkbox(
                "Разрешить отправку фрагментов в GigaChat",
                value=True,
                key="rag_allow_remote_gigachat",
                help="Модель вне контура, но сервис российский: данные не уходят за границу. "
                     "Данные пациентов по-прежнему вводить нельзя.",
            )
            st.caption(
                "Ключ живёт только в памяти этой сессии. Лимиты сервиса: 25 запросов в 60 секунд "
                "на пользователя и 50 одновременно выполняющихся операций; при превышении сервис "
                "вернёт 429 или 503, и это будет написано в ответе."
            )
        if selected_provider == "yandex":
            if "rag_yandex_key" not in st.session_state and os.getenv("YANDEX_GPT_KEY"):
                st.session_state["rag_yandex_key"] = os.getenv("YANDEX_GPT_KEY", "")
            session_api_key = st.text_input(
                "API-ключ Яндекса (только эта сессия)",
                type="password",
                key="rag_yandex_key",
                help="Yandex Cloud → сервисный аккаунт → API-ключ. Либо YANDEX_GPT_KEY в окружении.",
            )
            allow_remote = st.checkbox(
                "Разрешить отправку фрагментов в Яндекс GPT",
                value=True,
                key="rag_allow_remote_yandex",
                help="Модель вне контура, но сервис российский: данные не уходят за границу. "
                     "Данные пациентов по-прежнему вводить нельзя.",
            )
            auth_scheme = "api_key"
            st.caption("Заголовок авторизации: `Api-Key` (Яндекс не принимает Bearer). Модель: `gpt://<folder-id>/yandexgpt-lite/latest`.")
        if selected_provider == "remote":
            session_api_key = st.text_input("API key (только эта сессия)", type="password", key="rag_api_key")
            allow_remote = st.checkbox(
                "Разрешить отправку текста источников во внешний сервис",
                value=False,
                key="rag_allow_remote",
                help="По умолчанию выключено: текст источников не должен покидать контур (152-ФЗ). "
                     "Включайте осознанно и не вводите данные пациентов.",
            )
            st.caption("Ключ живёт только в памяти этой сессии: он не пишется в config.yaml, логи и git.")
        elif selected_provider == "local":
            st.caption(
                "Локальная модель: текст источников не покидает машину. "
                "Atomic Chat: откройте приложение, загрузите модель (например, Qwen) и оставьте сервер включённым."
            )
        session_llm_config = {
            "provider": selected_provider,
            "api_key": session_api_key.strip(),
            "base_url": session_base_url.strip(),
            "model": session_model.strip(),
            "auth_scheme": auth_scheme,
            "allow_remote": allow_remote,
        }
        expected_hosts = {
            "gigachat": "api.aistudio.giga.chat",
            "yandex": "llm.api.cloud.yandex.net",
        }
        expected_host = expected_hosts.get(selected_provider)
        # Проверка до генерации: не тратит токены и сразу говорит, живой ли ключ.
        if st.button("Проверить подключение", key="rag_ping"):
            st.session_state["rag_ping_result"] = llm_ping(session_llm_config)
        # Вход: подключение уже проверено для другой конфигурации. Каталог моделей
        # в коде может отставать от сервиса, поэтому предупреждаем один раз, а не
        # даём получить 404 уже после запроса к модели.
        active_key = hashlib.sha256(
            f"{selected_provider}|{session_base_url}|{session_model}".encode("utf-8")
        ).hexdigest()
        confirmed = st.session_state.get("rag_verified_key") == active_key
        if not confirmed and selected_provider in {"gigachat", "yandex"}:
            st.warning(
                "Подключение ещё не проверено. Нажмите «Проверить подключение»: сервис подтвердит, "
                "что ключ рабочий и выбранная модель доступна именно ему."
            )
            if st.button("Использовать без проверки", key="rag_skip_ping"):
                st.session_state["rag_verified_key"] = active_key
                st.rerun()
        ping_result = st.session_state.get("rag_ping_result")
        if ping_result:
            if ping_result.get("ok"):
                st.success(ping_result.get("reason", "Подключение работает."))
                st.session_state["rag_verified_key"] = hashlib.sha256(
                    f"{selected_provider}|{session_base_url}|{session_model}".encode("utf-8")
                ).hexdigest()
            else:
                st.error(ping_result.get("reason", "Подключение не работает."))
                if ping_result.get("kind") == "network":
                    st.info(
                        "Это сетевая проблема, а не ошибка ключа: до сервиса не дошло ни одного запроса. "
                        "Сначала проверьте тот же адрес командой curl, затем повторите."
                    )
                hint = ping_result.get("hint") or ""
                if hint and expected_host and expected_host not in hint:
                    # Подсказка относится к другому адресу (например, к localhost из
                    # прошлой конфигурации) — не показываем её, чтобы не путать.
                    hint = ""
                if hint:
                    st.caption(hint)
            if ping_result.get("models"):
                st.caption("Доступные модели: " + ", ".join(ping_result["models"][:10]))
    st.session_state["rag_provider_config"] = session_llm_config
    # Описание строим заново по только что собранной конфигурации: раньше здесь
    # показывалась прошлая модель, и это путало (GigaChat + «qwen2.5:7b»).
    llm_status = describe_config(session_llm_config)
    if expected_host and expected_host not in session_base_url:
        st.error(
            f"Адрес не соответствует провайдеру: в Base URL указан «{session_base_url}», "
            f"а для {expected_host} нужен «{default_base}». Нажмите «Сбросить адрес и модель»."
        )
    if st.button("Сбросить адрес и модель", key="rag_reset_endpoint"):
        st.session_state.pop("rag_base_url", None)
        st.session_state.pop("rag_base_url_owner", None)
        st.session_state.pop("rag_model", None)
        st.session_state.pop("rag_model_gigachat", None)
        st.session_state.pop("rag_ping_result", None)
        st.session_state["rag_endpoint_reset_marker"] = True
        st.rerun()
    if llm_status.get("configured"):
        where = "в контуре" if llm_status.get("in_perimeter") else "вне контура"
        scheme = llm_status.get("auth_scheme", "bearer")
        st.caption(
            f"Провайдер: {where} · модель: {llm_status.get('model') or '—'} · "
            f"авторизация: {'Api-Key' if scheme == 'api_key' else 'Bearer'} · настроено"
        )
        if not llm_status.get("in_perimeter"):
            st.caption(
                "Модель вне контура: фрагменты источников покидают машину. Данные пациентов "
                "вводить нельзя, ответы всё равно проверяются кодом по фрагментам."
            )
    else:
        st.caption(f"Модель не настроена: {llm_status.get('reason', 'проверьте адрес, модель и ключ')}")

    with st.expander("Проверка модели", expanded=False):
        st.caption(
            "Два разных шага: «Проверить подключение» спрашивает у сервиса список моделей "
            "(не тратит токены), «Тест ответа» отправляет один короткий вопрос — так видно, "
            "что модель реально отвечает. Данные пациентов не отправляются."
        )
        check_col, test_col = st.columns(2)
        if check_col.button("Проверить подключение", key="rag_ping_2"):
            st.session_state["rag_ping_result"] = llm_ping(session_llm_config)
        if test_col.button("Тест ответа модели", key="rag_smoke", type="primary"):
            st.session_state["rag_smoke_result"] = llm_smoke_test(session_llm_config)
        ping_result = st.session_state.get("rag_ping_result")
        if ping_result:
            st.success(ping_result["reason"]) if ping_result.get("ok") else st.error(ping_result["reason"])
        smoke = st.session_state.get("rag_smoke_result")
        if smoke:
            if smoke.get("ok"):
                st.success(f"Модель ответила за {smoke['latency_ms']} мс · {smoke['model'] or 'модель не названа'}")
                st.info(smoke["answer"])
                st.caption(f"Отправленный вопрос: «{LLM_SMOKE_QUESTION}»")
            else:
                st.error(f"Модель не ответила: {smoke['error']}")
                if smoke.get("kind") == "network":
                    st.info("Это сетевая проблема: до сервиса не дошло ни одного запроса. Проверьте адрес и сеть.")

    demo_col, question_label = st.columns([1, 3])
    if demo_col.button("Демо-вопрос (без сети)", key="fill_rag_demo"):
        st.session_state["rag_question"] = DEMO_RAG_QUESTION
        st.session_state["rag_offline"] = True
        st.rerun()
    rag_offline = question_label.checkbox(
        "Офлайн-режим: искать только в синтетическом корпусе",
        key="rag_offline",
        help="Нужен на защите и в самолёте: внешние источники не запрашиваются, "
        "используется evalsets/demo_corpus.json (26 синтетических записей).",
    )
    question_label.caption(
        "Демо-вопрос отвечает по встроенному набору синтетических источников: сеть и модель не нужны. "
        "Обычный вопрос ищет по внешним источникам."
    )
    rag_question = st.text_area(
        "Вопрос для навигации по источникам",
        placeholder="Где в литературе и клинических рекомендациях обсуждается оценка функции почек перед началом терапии метформином?",
        key="rag_question",
        height=100,
        max_chars=1000,
        help="Нажмите «Демо-вопрос», если нужно показать работу без интернета.",
    )
    col_rows, col_engine = st.columns(2)
    with col_rows:
        rag_rows = st.slider("Записей на источник", 3, 20, 8, key="rag_rows")
    with col_engine:
        rag_use_llm = st.checkbox(
            "Использовать модель для пересказа",
            value=True,
            key="rag_use_llm",
            help="Если выключить, помощник вернёт найденные фрагменты со ссылками и без пересказа — это baseline.",
        )
    # Пресет — это не «настройка для галочки»: он меняет порог отказа, бюджет
    # контекста и предел числа фрагментов одновременно. Рядом подпись с числами,
    # чтобы компромисс был виден до нажатия кнопки, а не после.
    preset_names = list(RAG_PRESETS)
    rag_preset = st.selectbox(
        "Пресет строгости",
        preset_names,
        index=preset_names.index("balanced"),
        format_func=lambda name: RAG_PRESETS[name]["label"],
        key="rag_preset",
        help="Строгий: ниже порог доверия к найденному и меньше контекста. Широкий: больше "
        "контекста и больше шансов на ответ, но и больше шансов на частичное совпадение. "
        "Сбалансированный — релизные значения, они же проверяются harness.",
    )
    chosen = RAG_PRESETS[rag_preset]
    rag_threshold = st.slider(
        "Порог лексической опоры для отказа", min_value=0.0, max_value=1.0,
        value=float(chosen["refusal_threshold"]), step=0.01,
        key=f"rag_refusal_threshold_{rag_preset}",
        help="Доля групп понятий и слов вопроса в одном лучшем фрагменте; русские и английские варианты известных понятий считаются одной группой. Это не косинусное сходство: "
             "дополнительно действуют проверки понятий, темы и смысловой близости.",
    )
    st.caption("Порог после изменения лексического подсчёта требует повторной оценки; старые метрики не подтверждают его качество.")
    st.caption(
        f"Порог лексической опоры {rag_threshold:.0%} · бюджет контекста "
        f"{chosen['budget']} символов · не больше {chosen['max_fragments']} фрагментов. "
        "Меньше контекста — дешевле и осторожнее; больше — шире охват и выше риск, "
        "что частичное совпадение будет принято за ответ."
    )
    rag_min_similarity = st.slider(
        "Минимальное сходство каждого фрагмента с вопросом", 0.0, 1.0, 0.0, 0.01,
        key="rag_min_similarity",
        help="Косинусное сходство E5 с исходным вопросом: фрагменты ниже порога исключаются. "
             "0 отключает дополнительную фильтрацию. Другие проверки отказа остаются включёнными.",
    )
    rag_use_model_queries = st.checkbox(
        "Второй поиск: английские запросы формулирует модель",
        value=True,
        key="rag_model_queries",
        help="Первый поиск строится из словаря проекта. Второй — модель переформулирует вопрос "
        "в 3–5 английских запросов, и по ним делается дополнительный проход по источникам. "
        "Наружу уходит только вопрос, без данных пациентов. Если модели нет — поиск работает как раньше.",
    )
    if st.button("Найти и ответить", type="primary", key="run_rag"):
        try:
            with st.spinner("Ищу источники, отбираю фрагменты и готовлю ответ…"):
                started_at = evidence_store.timing()
                result = answer_with_rag(
                    rag_question,
                    date_from=date_from,
                    date_to=date_to,
                    rows=rag_rows,
                    session_llm_config=session_llm_config,
                    use_llm=rag_use_llm,
                    offline=rag_offline,
                    use_model_queries=rag_use_model_queries,
                    preset=rag_preset,
                    refusal_threshold=rag_threshold,
                    min_similarity=rag_min_similarity,
                )
                latency_ms = round((evidence_store.timing() - started_at) * 1000)
                result["latency_ms"] = latency_ms
                st.session_state["rag_result"] = result
                # Прогон и его фрагменты пишутся в базу сразу: подпись врача потом
                # ссылается на конкретный прогон, а не на «последний на экране».
                trace_id = store_write(
                    evidence_store.record_trace,
                    result,
                    case_id=f"case-{date.today().isoformat()}",
                    latency_ms=latency_ms,
                )
                store_write(evidence_store.upsert_documents, result.get("found_records") or [])
                store_write(evidence_store.save_chunks, result.get("fragments") or [])
                st.session_state["rag_trace_id"] = trace_id
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Не удалось выполнить RAG-запрос. Проверьте источники и настройки модели.")

    rag = st.session_state.get("rag_result")
    if rag:
        st.divider()
        metric_cols = st.columns(4)
        metric_cols[0].metric("Записей найдено", rag.get("records_found", 0))
        metric_cols[1].metric("Фрагментов в индексе", rag.get("chunks_indexed", 0))
        metric_cols[2].metric("В контексте модели", len(rag.get("fragments", [])))
        check = rag.get("citation_check") or {}
        metric_cols[3].metric("Ссылки верны", "да" if check.get("ok") else "нет")

        # Что именно управляет показом. Числа стоят рядом с ответом, потому что
        # «мы ограничили контекст» и «мы отказываемся при слабой опоре» — это
        # утверждения о поведении, и их надо видеть, а не принимать на веру.
        context = rag.get("context") or {}
        if context:
            used, budget = int(context.get("used_chars") or 0), int(context.get("budget_chars") or 1)
            share = used / budget if budget else 0.0
            st.caption(
                f"Контекст модели: {context.get('fragments', 0)} фрагментов, "
                f"{used} из {budget} символов ({share:.0%} бюджета) · "
                f"пресет «{context.get('preset')}», порог отказа "
                f"{float(context.get('refusal_threshold') or 0):.0%} · "
                f"опора {float(rag.get('support') or 0):.0%} · "
                f"порог сходства {float(context.get('min_similarity') or 0):.2f}, "
                f"отсеяно по сходству {context.get('dropped_similarity', 0)}"
                + (
                    f" · отброшено коротких: {context.get('dropped_short')}"
                    if context.get("dropped_short")
                    else ""
                )
                + (f" · полный цикл {rag['latency_ms']} мс" if rag.get("latency_ms") else "")
            )
            if context.get("selected_before_filter"):
                with st.expander("Как считался контекст"):
                    st.write(
                        f"Отобрано поиском до фильтров: {context['selected_before_filter']}. "
                        f"После фильтра (не короче {40} символов): {context['fragments']}. "
                        f"Бюджет символов: {budget}; занято {used}. "
                        "Бюджет — это верхняя граница того, что уйдёт модели: фрагменты "
                        "добавляются, пока они влезают, и не обрезаются посередине."
                    )
        if rag.get("refused") and rag.get("refusal_code") not in {"alarm", "out_of_scope"}:
            # Причина называется та, которая сработала. Раньше надпись всегда
            # говорила про «опору N% при пороге M%», и при опоре 100% она
            # противоречила сама себе: отказ был, а число показывало полное совпадение.
            code = rag.get("refusal_code") or ""
            support_pct = float(rag.get("support") or 0)
            threshold_pct = float(context.get("refusal_threshold") or 0)
            if code == "topic_missing":
                topics = ", ".join(f"«{t}»" for t in (rag.get("missing_topics") or [])[:3])
                st.warning(
                    f"Отказ: тема {topics or 'вопроса'} не найдена в источниках. "
                    f"Слова совпали на {support_pct:.0%}, но совпадение слов не значит, "
                    "что тема раскрыта. Модель для пересказа намеренно не вызывалась."
                )
            elif code == "weak_lexical":
                st.warning(
                    f"Отказ по лексической опоре {support_pct:.0%} при пороге "
                    f"{threshold_pct:.0%}: модель для пересказа намеренно не вызывалась, "
                    "чтобы частичное совпадение не было выдано за ответ."
                )
            elif code == "weak_concepts":
                st.warning(
                    "Отказ: найденное раскрывает понятия вопроса лишь частично. "
                    "Модель для пересказа намеренно не вызывалась."
                )
            else:
                st.warning(
                    "Отказ: в найденных фрагментах нет опоры для ответа. "
                    "Модель для пересказа намеренно не вызывалась."
                )

        # Что именно ушло в источники. Раньше при нулевой выдаче нельзя было
        # понять причину: неверный запрос или действительно нет публикаций.
        concepts = rag.get("concepts") or {}
        raq_terms = rag.get("query_terms") or []
        if concepts.get("drugs") or concepts.get("topics"):
            parts = []
            if concepts.get("drugs"):
                parts.append("препарат: " + ", ".join(concepts["drugs"][:3]))
            if concepts.get("topics"):
                parts.append("тема: " + ", ".join(concepts["topics"][:4]))
            st.caption("Распознано в вопросе — " + " · ".join(parts))
        if raq_terms:
            with st.expander("С каким запросом ушли в источники"):
                st.caption(
                    "Источники ищут по этим строкам (OR внутри источника). Английские формы "
                    "нужны потому, что аннотации в PubMed и OpenAlex англоязычные."
                )
                for term in raq_terms:
                    st.write(f"- `{term}`")
        if rag.get("records_found") == 0 and rag.get("refusal_code") not in {"alarm", "out_of_scope"}:
            st.info(
                "Ни один источник не вернул записей. Частые причины по порядку: 1) слишком узкий "
                "диапазон дат — попробуйте расширить; 2) тема сформулирована по-русски без "
                "английского эквивалента; 3) в выбранных источниках по этому запросу правда нет "
                "публикаций. Ниже видно, какие строки ушли в запрос."
            )
        elif rag.get("records_dropped"):
            st.caption(
                f"Отброшено как не относящееся к вопросу: {rag['records_dropped']} "
                f"из {rag['records_found'] + rag['records_dropped']}."
                + (" Фильтр ослаблен: записей по теме не нашлось." if rag.get("filter_relaxed") else "")
            )
        if rag.get("entities"):
            st.caption(
                "Распознанные препараты из словаря: "
                + ", ".join(f"{e.get('canonical_mnn')} ({e.get('canonical_mnn_ru', '')})" for e in rag["entities"])
            )
        if rag.get("llm_error"):
            message = f"Модель не использована: {rag['llm_error']}"
            if rag.get("llm_error_code") in {"rate_limit_exceeded", "concurrency_limit_exceeded",
                                             "owner_concurrency_exceeded", "key_concurrency_exceeded",
                                             "service_overloaded", "service_unavailable"}:
                message += " Ниже — фрагменты со ссылками, они получены без модели и остаются проверяемыми."
                st.info(message)
            else:
                st.warning(message)

        # Второй поиск: что именно сформулировала модель и что это дало.
        synth = rag.get("query_synth") or {}
        if synth.get("ok"):
            added = synth.get("new_records", 0)
            st.caption(
                f"Второй поиск (запросы от модели, {synth.get('model') or 'модель'}): "
                + " · ".join(f"`{term}`" for term in synth["terms"][:5])
                + f" — добавил записей: {added}."
            )
        elif synth.get("error") and synth.get("kind") not in {None, "off"}:
            st.caption(f"Второй поиск не выполнен: {synth['error']}")

        st.markdown("### Ответ")
        answer_text = rag.get("answer") or "Ответ пуст."
        # Номера [1], [3] в ответе модели — это ссылки на выданные фрагменты.
        # Делаем их кликабельными: так врач переходит к источнику, а не ищет
        # нужный номер глазами в списке из восьми записей.
        st.markdown(link_citations_markdown(answer_text, rag.get("citations") or []))
        if rag.get("citations"):
            st.caption("Номера в квадратных скобках кликабельны и ведут к источнику.")
        if rag.get("llm_used"):
            st.caption(f"Модель: {rag.get('model', '')} · {'в контуре' if rag.get('in_perimeter') else 'вне контура'}")

        if not check.get("ok"):
            st.error(
                "Модель сослалась на фрагмент, которого ей не давали: "
                + ", ".join(f"[{n}]" for n in check.get("unknown", []))
                + ". Такой ответ нельзя показывать как подтверждённый."
            )
        elif rag.get("llm_used"):
            st.success(f"Все ссылки ведут на выданные фрагменты · покрытие ссылками {check.get('coverage', 0):.0%}")
        # check_citations (покрытие по всему тексту) и claim_check (по предложениям)
        # считают по-разному: у второго ссылки из предыдущего предложения не
        # переносятся. Раньше список строился по счётчику, и в него попадал
        # абзац «Ограничения» — его модель писала сама, а не брала из памяти.
        # Теперь показываем ровно те предложения, которые правда без ссылки,
        # и отдельно называем те, что описывают саму выдачу.
        problem_sentences = (rag.get("claim_check") or {}).get("problem_sentences") or []
        explanatory = (rag.get("claim_check") or {}).get("explanatory") or []
        if problem_sentences and rag.get("llm_used"):
            with st.expander(f"Утверждения без ссылки ({len(problem_sentences)})"):
                st.caption(
                    "Возможно, добавлены из памяти модели, либо перефразированы без общих слов "
                    "с фрагментом. Проверяйте по первоисточнику."
                )
                for verdict in problem_sentences:
                    st.write(f"- {verdict['sentence']}")
                    if verdict.get("reason"):
                        st.caption(f"  Причина: {verdict['reason']}")
        if explanatory and rag.get("llm_used"):
            with st.expander(f"Оговорки самой модели ({len(explanatory)})"):
                st.caption(
                    "Это не медицинские утверждения, а описание выдачи: ссылка на источник "
                    "для них не требуется."
                )
                for sentence in explanatory:
                    st.write(f"- {sentence}")

        # Записи, которые не дали цитируемого фрагмента: у многих источников нет
        # аннотации, и «ничего не найдено» было бы неправдой. Показываем их списком.
        uncited_records = rag.get("found_records") or []
        if uncited_records:
            with st.expander(f"Найденные записи без аннотации ({len(uncited_records)})", expanded=True):
                st.caption(
                    "Эти записи источники вернули, но текста в них нет: только название и ссылка. "
                    "Цитировать нечего, поэтому они не попали в контекст модели. Откройте первоисточник."
                )
                for record in uncited_records[:30]:
                    title = record.get("title") or "Без названия"
                    url = record.get("url") or ""
                    meta = " · ".join(
                        part
                        for part in (
                            SOURCE_NAMES.get(record.get("source", ""), record.get("source", "")),
                            str(record.get("published") or ""),
                            str(record.get("venue") or ""),
                        )
                        if part
                    )
                    st.markdown(f"- [{title}]({url})  \n  {meta}" if url else f"- {title}  \n  {meta}")

        if rag.get("fragments"):
            with st.expander(f"Что попало в контекст модели ({len(rag['fragments'])})", expanded=False):
                for fragment in rag["fragments"]:
                    st.markdown(
                        f"**[{fragment['rank']}]** {fragment['title']}  \n"
                        f"`{fragment['id']}` · {SOURCE_NAMES.get(fragment.get('source', ''), fragment.get('source', ''))} · "
                        f"{fragment.get('published', '')} · bm25 #{fragment.get('bm25_rank')} / vector #{fragment.get('dense_rank')}"
                    )
                    st.caption(fragment["text"][:300])
        if rag.get("citations"):
            st.markdown("### Цитируемые источники")
            for citation in rag["citations"]:
                title = citation.get("title") or "Без названия"
                url = citation.get("url")
                label = f"[{citation['n']}] {title}"
                meta = f"{SOURCE_NAMES.get(citation.get('source', ''), citation.get('source', ''))} · {citation.get('published', '')}"
                # Якорь, на который ведут ссылки [n] внутри ответа.
                st.markdown(
                    f'<a id="{citation_anchor(int(citation["n"]))}"></a>', unsafe_allow_html=True
                )
                st.markdown(f"- [{label}]({url})  \n  {meta}" if url else f"- {label}  \n  {meta}")
        if rag.get("citations"):
            titles = "\n".join(str(citation.get("title") or "") for citation in rag["citations"] if citation.get("title"))
            if titles and not translator.mostly_cyrillic(titles):
                with st.expander("Перевести названия источников"):
                    translate_ui.translate_block(
                        titles,
                        key="rag_citation_titles",
                        label="Перевести названия",
                    )
        if rag.get("warnings"):
            with st.expander("Предупреждения поиска"):
                for warning in rag["warnings"]:
                    st.write(f"- {warning}")
        if rag.get("errors"):
            with st.expander("Ошибки поиска"):
                for error in rag["errors"]:
                    st.write(f"- {error}")
        with st.expander("Что не проверялось"):
            for note in rag.get("not_checked", []):
                st.write(f"- {note}")

with contradictions_tab:
    st.subheader("Где источники расходятся")
    st.write(
        "Поиск отвечает на вопрос «где написано». Эта вкладка отвечает на другой: "
        "«а они согласны?». Две работы по одной теме — ещё не доказательство; две работы, "
        "которые говорят противоположное, — клинически значимый факт, и его нельзя терять "
        "в списке из двадцати ссылок."
    )
    st.warning(
        "Направление утверждения определяется по лексическим правилам, а не моделью. "
        "Это значит: правило можно проверить глазами, но оно ошибается на сложных формулировках. "
        "Каждая пара показана двумя цитатами — читайте их, а не только метку."
    )
    records = records_from_session() + demo_records()
    only_demo = not st.session_state.get("evidence_radar") and not st.session_state.get("evidence_brief")
    if only_demo:
        st.info(
            "Пока показаны только синтетические записи для демонстрации. "
            "Выполните поиск или постройте карту исследований — найденные записи добавятся сюда."
        )
    if st.button("Подставить пример темы расхождений", key="fill_contradiction_example"):
        st.session_state["contradiction_topic"] = "метформин сердечно-сосудистые исходы"
    topics_text = st.text_input(
        "Тема (необязательно): оставить только релевантные расхождения",
        placeholder="метформин сердечно-сосудистые исходы",
        key="contradiction_topic",
    )
    all_found = find_contradictions(records)
    found = contradictions_for_question(topics_text, records) if topics_text.strip() else all_found
    summary = summarize_contradictions(found)

    cols = st.columns(4)
    cols[0].metric("Расхождений", summary["total"])
    cols[1].metric("Требуют решения", summary["needs_decision"])
    cols[2].metric("Норматив против данных", summary["normative_vs_data"])
    cols[3].metric("Объяснимы дизайном", summary["explained"])
    st.caption(summary["headline"])

    resolution_labels = {
        "normative_vs_data": "норматив против данных",
        "substantive": "содержательное",
        "unexplained": "причина не определена",
        "explained": "объяснимо дизайном",
        "different_outcome": "разные исходы",
    }
    show = st.multiselect(
        "Какие расхождения показывать",
        list(resolution_labels),
        default=["normative_vs_data", "substantive", "unexplained"],
        format_func=lambda key: resolution_labels[key],
        key="contradiction_filter",
    )
    visible = [item for item in found if item.resolution in show]

    for index, item in enumerate(visible, start=1):
        badge = resolution_labels.get(item.resolution, item.resolution)
        st.markdown(f"**{index}. {item.topic_label}** · `{badge}` · приоритет {item.score:.2f}")
        st.caption(item.explanation)
        left, right = st.columns(2)
        for column, side, sign in ((left, item.side_a, "A"), (right, item.side_b, "B")):
            with column:
                direction = {
                    "positive": "эффект есть",
                    "negative": "эффекта нет",
                    "increased_risk": "риск повышен",
                }.get(side.direction, side.direction)
                st.markdown(f"**{sign}: {direction}**")
                st.write(f"«{side.quote}»")
                meta = f"{SOURCE_NAMES.get(side.source, side.source)} · {side.published} · {side.kind or 'тип не указан'}"
                if side.url:
                    st.markdown(f"[{side.title[:70]}]({side.url})  \n{meta}")
                else:
                    st.markdown(f"{side.title[:70]}  \n{meta}")
        if item.resolution == "normative_vs_data":
            st.error(
                "Норматив и данные расходятся. Усреднять нельзя: решение о том, чему следовать, "
                "принимает врач и фиксирует в трассе."
            )
        elif item.resolution == "substantive":
            st.warning("Сопоставимые исследования пришли к противоположным выводам.")
        elif item.resolution == "unexplained":
            st.info("Причина расхождения не определена. Читать как неопределённость, а не как конфликт.")
        else:
            st.caption("Расхождение объяснимо: сопоставление разных условий, а не конфликт доказательств.")

    if not visible:
        st.caption(
            "Показать нечего: либо расхождений в выбранных категориях нет, либо фильтр их скрыл. "
            "Пустой список означает «в этих фрагментах расхождений не найдено», а не «источники согласны»."
        )

    st.divider()
    st.markdown("#### Граф расхождений")
    st.caption(
        "Оси графа несут смысл: по горизонтали утверждения расходятся в стороны — "
        "справа «эффект есть», слева «эффекта нет». Тема в центре. "
        "Красное ребро — противоречие, зелёное — объяснимое расхождение."
    )
    graph_data = build_contradiction_graph(records)
    if graph_data["nodes"]:
        evidence_graph(graph_data, height=720, key="contradiction_graph")
        meta = graph_data["meta"]
        st.caption(
            f"Вершин: {meta['node_count']} · рёбер: {meta['link_count']} · тем: {meta['topic_count']} · "
            f"утверждений: {meta['claim_count']}"
        )
    else:
        st.info("Граф пуст: в этих фрагментах не нашлось утверждений с определённым направлением.")

    with st.expander("Ограничения карты расхождений"):
        st.write("- Направление определяется лексическими маркерами; ирония, сложный синтаксис и отрицание в придаточном предложении могут его сбить.")
        st.write("- Одно утверждение на документ и на тему: в длинном тексте может быть несколько разных утверждений, здесь берётся первое найденное.")
        st.write("- Список тем курируемый. Тема вне списка не попадёт в карту, и это не значит, что расхождений нет.")
        st.write("- «Содержательное расхождение» — вывод правил о сопоставимости дизайна, а не экспертная оценка качества исследований.")

with citations_tab:
    st.subheader("Кто на кого опирается")
    st.write(
        "Карта связей показывает структуру темы. Эта вкладка показывает иерархию доказательств: "
        "кто кого цитирует. Узел, на который ссылаются многие, — не «важный по мнению алгоритма», "
        "а буквально тот, на кого сослались: это проверяется глазами."
    )
    st.info(
        "Рёбра строятся только по идентификаторам из списка ссылок источника (OpenAlex referenced_works, DOI). "
        "Если в записи нет списка ссылок, рёбер не будет — и это не значит, что работа никого не цитирует."
    )
    citation_records = records_from_session() + demo_records()
    citation_graph = build_citation_graph(citation_records)
    meta = citation_graph["meta"]

    cols = st.columns(4)
    cols[0].metric("Работ в графе", meta["node_count"])
    cols[1].metric("Связей цитирования", meta["link_count"])
    cols[2].metric("Со списком ссылок", meta["with_references"])
    cols[3].metric("Максимум входящих", meta["max_incoming"])

    if citation_graph["nodes"]:
        st.caption(
            "Оси: по вертикали год (свежее наверху), по глубине — уровень доказательности "
            "(обзор и мета-анализ впереди, первичные работы сзади), по горизонтали — направление эффекта."
        )
        evidence_graph(citation_graph, height=760, key="citation_graph")
    else:
        st.info("В этих записях нет списков ссылок, поэтому рёбер не построить.")

    hubs = hub_summary(citation_graph)
    if hubs:
        st.markdown("#### На что опираются чаще всего")
        st.caption("Входящие ссылки считаются внутри этой выборки, а не в мире. Это не импакт-фактор.")
        for hub in hubs:
            year = f" · {hub['year']}" if hub.get("year") else ""
            count = f" · цитирований в источнике: {hub['citation_count']}" if hub.get("citation_count") is not None else ""
            st.write(f"- **{hub['label'][:90]}** — входящих ссылок: {hub['incoming']} · {hub['type']}{year}{count}")

    if len(hubs) >= 2:
        st.markdown("#### Общий фундамент")
        st.caption(
            "Если две работы опираются на одни и те же источники, их расхождение — спор о трактовке, "
            "а не о фактах. Здесь показаны общие цитируемые работы для двух самых цитируемых внутри выборки."
        )
        left_id, right_id = hubs[0]["id"], hubs[1]["id"]
        shared = shared_foundation(citation_graph, left_id, right_id)
        if shared:
            names = {node["id"]: node.get("label", node["id"]) for node in citation_graph["nodes"]}
            for node_id in shared:
                st.write(f"- {names.get(node_id, node_id)[:100]}")
        else:
            st.caption(
                "Общих цитируемых работ в выборке нет. Это не значит, что их нет вообще: "
                "учитываются только те ссылки, которые попали в загруженные записи."
            )

    with st.expander("Ограничения графа цитирований"):
        st.write("- Ссылки приходят от источника; неполный список ссылок даёт неполный граф.")
        st.write("- «Уровень доказательности» — грубая эвристика по типу публикации, а не оценка качества.")
        st.write("- Входящие цитирования считаются внутри выборки; мировую цитируемость показывает только `cited_by_count` от источника.")
        st.write("- Направление эффекта определяется лексикой, как и в карте расхождений.")

with control_tab:
    st.subheader("Предел системы и подпись врача")
    st.write(
        "Здесь видно, где система обязана остановиться. Материалы не выгружаются, пока врач "
        "не посмотрел результат и не подписал его. Это не украшение интерфейса: та же проверка "
        "стоит в коде (`TraceLog.export_allowed`), и её нельзя обойти из UI."
    )
    policy_audit = policy_audit_report()
    left, middle, right = st.columns(3)
    left.metric("Политика прав", "сходится" if policy_audit["ok"] else "ошибка")
    middle.metric("Агентов под контролем", len(policy_audit["agents"]))
    right.metric("Проверок в матрице", len(trace_matrix_rows()))

    if not policy_audit["ok"]:
        st.error("Аудит политики не проходит: " + "; ".join(
            [*policy_audit["policy"], *policy_audit["rule_of_two"], *policy_audit["limit"]]
        ))
    st.info(f"**Названный предел.** {policy_audit['named_limit']}")

    # ------------------------------------------------------------ база и метрики
    db_state = evidence_db()
    db_stats = evidence_store.stats()
    st.markdown("### Что система сохранила и что из этого следует")
    if not db_state.get("available"):
        st.warning(
            "Локальная база недоступна: прогоны не сохраняются, всё остальное работает. "
            f"Причина: {db_state.get('error') or 'файл не создан'}. "
            "База — журнал прогонов, а не условие ответа, поэтому интерфейс не падает."
        )
    else:
        st.caption(
            f"Файл: `{db_stats['path']}` · схема v{db_stats['schema_version']}. "
            f"Записей источников: {db_stats['documents']} · фрагментов: {db_stats['chunks']} · "
            f"прогонов: {db_stats['traces']} · оценок врача: {db_stats['feedback']}."
        )
        columns = st.columns(4)
        columns[0].metric("Доля отказов", f"{db_stats['refusal_rate']:.0%}")
        columns[1].metric("Ответов с моделью", f"{db_stats['llm_rate']:.0%}")
        columns[2].metric("Ссылки верны", f"{db_stats['citations_ok_rate']:.0%}")
        columns[3].metric(
            "Латентность p50 / p95",
            f"{db_stats['p50_latency_ms'] or '—'} / {db_stats['p95_latency_ms'] or '—'} мс",
        )
        if db_stats["presets"]:
            st.caption(
                "Прогоны по пресетам: "
                + " · ".join(f"{name} — {count}" for name, count in db_stats["presets"].items())
                + ". Смена пресета меняет не только ответ, но и то, что попадает в журнал."
            )
        st.caption(
            "В таблице прогонов нет текста вопроса и нет данных пациента: хранится SHA-256 вопроса, "
            "число терминов, пресет, опора, бюджет и потраченные символы, число фрагментов, была ли "
            "модель, латентность и результат проверки ссылок. Этого хватает для метрик и не хватает "
            "для восстановления содержания разговора."
        )

        traces = evidence_store.recent_traces(limit=10)
        if traces:
            with st.expander("Последние прогоны (без текста вопросов)", expanded=False):
                st.dataframe(
                    rows_for_table(
                        [
                        {
                            "когда": item["created_at"][:19].replace("T", " "),
                            "пресет": item["preset"],
                            "опора": f"{float(item['support'] or 0):.0%}",
                            "отказ": "да" if item["refused"] else "нет",
                            "фрагментов": item["fragments"],
                            "символов": f"{item['used_chars']}/{item['budget_chars']}",
                            "модель": "да" if item["llm_used"] else "нет",
                            "ссылки": "ок" if item["citations_ok"] else "ошибка",
                            "мс": item["latency_ms"] or "—",
                            "вопрос": item["question_sha256"][:8],
                        }
                        for item in traces
                        ]
                    ),
                    width="stretch",
                    hide_index=True,
                )
                st.caption(
                    "Вопрос обозначен первыми восемью символами SHA-256: по отпечатку видно, что "
                    "прогоны разные, и не видно, о чём они."
                )

        # Оценка врача: единственный сигнал, который нельзя посчитать кодом.
        trace_id = st.session_state.get("rag_trace_id")
        if trace_id:
            st.markdown("#### Оценка последнего прогона")
            feedback_columns = st.columns([2, 3, 1])
            verdict_label = feedback_columns[0].selectbox(
                "Насколько ответ полезен",
                ["полезно", "не по теме", "не тот источник", "непонятно"],
                key="feedback_verdict",
                help="Оценка привязывается к конкретному прогону из базы. Она не меняет ответ "
                "задним числом — это сигнал для разбора.",
            )
            comment = feedback_columns[1].text_input(
                "Комментарий (необязательно)",
                key="feedback_comment",
                max_chars=evidence_store.MAX_COMMENT_CHARS,
                help="Не пишите сюда данные пациента: комментарий сохраняется в базе.",
            )
            labels = {
                "полезно": "useful",
                "не по теме": "off_topic",
                "не тот источник": "wrong_source",
                "непонятно": "unclear",
            }
            if feedback_columns[2].button("Сохранить", key="save_feedback"):
                saved = store_write(
                    evidence_store.add_feedback, trace_id, labels[verdict_label], comment=comment
                )
                if saved:
                    st.success("Оценка сохранена и привязана к прогону.")
                else:
                    st.warning("Оценка не сохранена: база недоступна.")
        else:
            st.caption(
                "Оценку можно поставить после запроса на вкладке «ИИ-помощник (RAG)»: "
                "тогда появится, к какому прогону её привязать."
            )

        with st.expander("Обслуживание базы"):
            retention = st.number_input(
                "Хранить неподписанные прогоны, дней",
                min_value=1,
                max_value=3650,
                value=evidence_store.DEFAULT_RETENTION_DAYS,
                key="store_retention_days",
                help="Подписанные прогоны не удаляются: подпись врача — решение, а не строка журнала.",
            )
            maintenance_columns = st.columns(3)
            if maintenance_columns[0].button("Удалить старые", key="prune_traces"):
                removed = store_write(evidence_store.prune, days=int(retention)) or {}
                st.info(
                    f"Удалено прогонов: {removed.get('traces', 0)}, оценок: {removed.get('feedback', 0)}."
                )
            if maintenance_columns[1].button("Перенести history.json", key="migrate_history"):
                from utils import get_history

                moved = store_write(evidence_store.migrate_history, get_history()) or {}
                st.info(
                    f"Перенесено идентификаторов: {moved.get('imported', 0)}, "
                    f"уже были в базе: {moved.get('skipped', 0)}. "
                    "Названия и даты не переносятся: в history.json их не было."
                )
            if maintenance_columns[2].button("Выгрузить прогоны в JSONL", key="export_traces"):
                from pathlib import Path as _Path

                target = _Path(evidence_store.db_path()).with_name("traces_export.jsonl")
                written = store_write(evidence_store.export_jsonl, target)
                if written:
                    st.success(f"Выгружено в `{written}`. Текста вопросов в файле нет — только отпечатки.")
                else:
                    st.warning("Выгрузка не выполнена: база недоступна.")

    # ------------------------------------------------------------ скиллы
    st.markdown("### Скиллы: что умеет система, кроме поиска")
    skill_entries = skill_catalog_public()
    trigger_report = measure_skill_triggers()
    skill_columns = st.columns(3)
    skill_columns[0].metric("Скиллов", len(skill_entries))
    skill_columns[1].metric("Фраз для проверки", trigger_report["total"])
    skill_columns[2].metric(
        "Точность маршрутизации", f"{trigger_report['accuracy']:.0%}"
    )
    st.caption(
        "Каждый скилл — папка с описанием, правилом срабатывания и отдельным скриптом. "
        "Модель видит только имя и описание, полный текст читается после выбора, проверка "
        "идёт в отдельном процессе. Срабатывание измерено на размеченных фразах, а не "
        "предположено: "
        f"{trigger_report['true_positive']} из {trigger_report['true_positive'] + trigger_report['false_negative']} "
        "нужных фраз ловятся, "
        f"ложных срабатываний {trigger_report['false_positive']}."
    )
    if trigger_report["collisions"]:
        st.warning(
            "Есть фразы, которые будят сразу несколько скиллов: "
            + "; ".join(item["phrase"] for item in trigger_report["collisions"][:5])
            + ". Это не косметика: выбор модели в таком случае недетерминирован."
        )
    if trigger_report["missed"]:
        st.warning("Не ловятся: " + "; ".join(trigger_report["missed"][:5]))
    for entry in skill_entries:
        with st.expander(f"`{entry['name']}` — {entry['description'][:110]}…"):
            st.caption(
                "Тот же скилл доступен MCP-хосту как tools `list_skills`, `read_skill`, `run_skill`. "
                "Внутри проекта он вызывается напрямую, без поднятия сервера."
            )
            st.markdown(read_skill_text(entry["name"]))
            if entry["name"] == "query-builder":
                sample = st.text_input(
                    "Пример вопроса для сборки запроса",
                    value=st.session_state.get("rag_question") or "",
                    key="skill_query_sample",
                    help="Вход только текст вопроса. Данные пациента сюда попадать не должны.",
                )
                if st.button("Собрать запрос", key="run_query_builder"):
                    outcome = store_write(
                        run_any_skill, "query-builder", {"question": sample}
                    ) or {}
                    result = outcome.get("result") or {}
                    if result.get("terms"):
                        st.write("Строки для источников:")
                        for term in result["terms"]:
                            st.code(term, language=None)
                        st.caption(
                            f"Источник: {'словарь' if result.get('source') == 'dictionary' else 'слова вопроса'}"
                            + (" · не распознано: " + ", ".join(result["unrecognized"][:5]) if result.get("unrecognized") else "")
                        )
                    else:
                        st.warning(result.get("error") or "Скилл не вернул строк — смотрите причину выше.")
            elif entry["name"] == "retrieval-eval":
                if st.button("Прогнать оценку поиска", key="run_retrieval_eval"):
                    with st.spinner("Считаю recall и долю отказов на размеченном наборе…"):
                        outcome = store_write(run_any_skill, "retrieval-eval", {}, timeout=180) or {}
                    result = outcome.get("result") or {}
                    if result.get("verdict"):
                        st.write(
                            f"Вердикт: **{result['verdict']}** · порог отказа {result['threshold']} "
                            f"({'совпадает с release.yaml' if result.get('threshold_matches_release') else 'НЕ совпадает с release.yaml'})"
                        )
                        st.write(
                            " · ".join(f"{name}: {value:.2f}" for name, value in result["recall"].items())
                        )
                        st.caption(
                            f"Неотвечаемых отклонено: {result['refusal_rate_when_no_answer']:.0%} · "
                            f"ложных отказов: {result['false_refusal_rate']:.0%} · "
                            f"отменённых редакций в выдаче: {result['retired_leaks']}"
                        )
                        for note in result.get("limits", []):
                            st.caption(f"— {note}")
                    else:
                        st.error(outcome.get("error") or "Скилл не отработал.")
            elif entry["name"] == "citation-audit":
                rag_for_audit = st.session_state.get("rag_result")
                if not rag_for_audit:
                    st.caption("Разбирать пока нечего: сначала выполните запрос на вкладке «ИИ-помощник (RAG)».")
                elif st.button("Разобрать последний ответ по предложениям", key="run_citation_audit"):
                    outcome = store_write(
                        run_any_skill,
                        "citation-audit",
                        {
                            "answer": rag_for_audit.get("answer", ""),
                            "fragments": [
                                {"rank": item["rank"], "text": item["text"]}
                                for item in rag_for_audit.get("fragments", [])
                            ],
                        },
                    ) or {}
                    result = outcome.get("result") or {}
                    if result.get("sentences"):
                        st.caption(
                            f"Предложений: {len(result['sentences'])} · со ссылкой: "
                            f"{result['coverage']:.0%} · подтверждено лексически: "
                            f"{result['supported_ratio']:.0%} · пересказ с другого языка: "
                            f"{result.get('cross_language_count', 0)}"
                        )
                        for item in result["sentences"]:
                            mark = "ok" if item["verdict"] in {"supported", "cross_language"} else "!"
                            st.write(f"{mark} **{item['verdict']}** — {item['sentence']}")
                            st.caption(f"   {item.get('reason', '')}")
                    else:
                        st.error(result.get("error") or "Разбор не получен.")

    # ------------------------------------------------------------ harness
    st.markdown("### Harness: один прогон вместо пяти команд")
    harness_path = Path(__file__).resolve().parent.parent / "governance" / "harness_report.json"
    st.caption(
        "`python tools/harness.py` прогоняет тесты, набор атак, оценку поиска, bench, скиллы, "
        "политику, латентность офлайн-цикла, состояние базы и настоящий stdio-handshake, "
        "затем печатает таблицу «метрика → значение → порог → ok». Пороги берутся из "
        "`governance/release.yaml`; отсутствие метрики — это FAIL, а не пропуск."
    )
    if harness_path.exists():
        report = json.loads(harness_path.read_text(encoding="utf-8"))
        st.caption(
            f"Последний прогон: {report.get('generated_at')} · релиз {report.get('release')} · "
            + ("проходит" if report.get("passed") else "НЕ проходит")
        )
        # `render` — через `rows_for_table`: в колонке «порог» соседствуют число
        # и строка «все», а в «значении» бывает `None` (быстрый режим). Streamlit
        # отдаёт таблицу в Arrow, и такая смесь роняет показ целиком — врач видел
        # ошибку вместо таблицы метрик.
        st.dataframe(
            rows_for_table(
                [
                    {
                        "метрика": item["metric"],
                        "значение": item["value"],
                        "порог": item["threshold"],
                        "ok": "да" if item["ok"] else "FAIL",
                        "примечание": item.get("note", ""),
                    }
                    for item in report.get("checks", [])
                ]
            ),
            width="stretch",
            hide_index=True,
        )
        for note in report.get("limits", []):
            st.caption(f"Граница измерения: {note}")
    else:
        st.info(
            "Отчёт harness ещё не создан. Выполните `python tools/harness.py` — "
            "он запишет `governance/harness_report.json`, и таблица появится здесь."
        )

    with st.expander("Кто кому что поручает (обмен между агентами)", expanded=True):
        st.caption(
            "Это не описание этапов обработки, а адресованные сообщения: у каждого есть отправитель, "
            "получатель, задача и бюджет. Каждое сообщение пишется в трассу, поэтому в дереве ниже "
            "видно, кто кому что поручил и кто отказал."
        )
        for step in describe_chain():
            st.write(f"- `{step['from']}` → `{step['to']}`: {step['task']} — {step['role']}")
        if st.button("Провести случай через цепочку агентов", key="run_handoff_demo"):
            rag_for_chain = st.session_state.get("rag_result")
            if not rag_for_chain:
                st.warning("Сначала выполните запрос на вкладке «ИИ-помощник (RAG)».")
            else:
                chain_trace = TraceLog(case_id="case-handoff")
                outcome = run_case(
                    str(rag_for_chain.get("question") or ""),
                    retrieve=lambda question: {"question": question, "fragments": rag_for_chain.get("fragments", [])},
                    trace=chain_trace,
                    check=lambda retrieved: {
                        "passed": bool(rag_for_chain.get("answer_trusted")),
                        "verdict": "pass" if rag_for_chain.get("answer_trusted") else "block",
                        "reason": (
                            "ссылки сходятся, утверждения опираются на фрагменты"
                            if rag_for_chain.get("answer_trusted")
                            else "проверка верности ссылок не пройдена"
                        ),
                    },
                )
                st.session_state["handoff_outcome"] = {
                    "status": outcome["status"],
                    "reason": outcome["reason"],
                    "steps": outcome["steps"],
                }
                st.session_state["handoff_trace"] = chain_trace
        outcome_view = st.session_state.get("handoff_outcome")
        if outcome_view:
            icons = {"ok": "цепочка пройдена", "blocked": "заблокировано проверкой", "refused": "агент отказался"}
            st.markdown(f"**Итог:** {icons.get(outcome_view['status'], outcome_view['status'])} — {outcome_view['reason']}")
            for step in outcome_view["steps"]:
                st.write(
                    f"- `{step['actor']}` · {step['action']} · {step['decision']}"
                    + (f" · {step['note'][:110]}" if step.get("note") else "")
                )

    with st.expander("Права агентов: разрешено / спросить / запрещено", expanded=False):
        graph = agent_graph()
        for node in graph["nodes"]:
            if node["type"] != "agent":
                continue
            st.markdown(f"**{node['label']}** — {node.get('details', '')}")
            actions = [
                link for link in graph["links"]
                if link["source"] == node["id"] and link["relation"] in {"allow", "ask", "deny"}
            ]
            marks = {"allow": "разрешено", "ask": "спросить врача", "deny": "запрещено"}
            for link in actions:
                action = link["target"].split(":", 1)[1]
                st.write(f"- `{action}` — {marks[link['relation']]}")

    st.divider()
    rag_for_export = st.session_state.get("rag_result")
    if not rag_for_export:
        st.warning("Сначала выполните запрос на вкладке «ИИ-помощник (RAG)»: подписывать пока нечего.")
    else:
        if "case_trace" not in st.session_state:
            st.session_state["case_trace"] = build_case_trace(rag_for_export)
        trace = st.session_state["case_trace"]
        st.markdown("### Что войдёт в выгрузку")
        st.write(rag_for_export.get("answer", ""))
        st.caption(
            f"Фрагментов: {len(rag_for_export.get('fragments', []))} · "
            f"ссылки верны: {'да' if (rag_for_export.get('citation_check') or {}).get('ok') else 'нет'}"
        )
        with st.expander("Трасса случая (дерево)"):
            for event in trace.tree():
                def render(node, depth=0):
                    st.write(
                        f"{'&nbsp;' * (depth * 4)}`{node['actor']}` · {node['action']} · "
                        f"{node['decision']}"
                        + (f" · {node['note']}" if node.get("note") else "")
                    )
                    for child in node["children"]:
                        render(child, depth + 1)

                render(event)

        st.checkbox(
            "Я просмотрел(а) источники и открытые вопросы",
            key="doctor_reviewed",
            help="Без этой отметки подпись недоступна: система не подписывает за врача.",
        )
        reviewer = st.text_input("Кто подписывает (роль или ФИО)", value="врач", key="doctor_role")
        if st.button("Подписать и разрешить выгрузку", type="primary", key="sign_case"):
            if not st.session_state.get("doctor_reviewed"):
                st.error("Сначала отметьте, что материалы просмотрены.")
            else:
                trace.sign(reviewer or "врач", role=reviewer or "врач")
                st.session_state["case_trace"] = trace
        allowed, reason = trace.export_allowed()
        if allowed:
            st.success(f"Выгрузка разрешена. {reason}")
            st.download_button(
                "Скачать отчёт (txt)",
                data=build_export_report(rag_for_export, trace),
                file_name="evidence-report.txt",
                mime="text/plain",
                key="download_signed_report",
            )
        else:
            st.warning(f"Выгрузка заблокирована: {reason}")

        check = run_evidence_check(rag_for_export)
        verdict_marks = {"pass": "проходит", "warn": "с замечаниями", "block": "заблокировано", "error": "ошибка проверки"}
        st.caption(f"Скилл `evidence-check`: {verdict_marks.get(check.get('verdict'), check.get('verdict'))} — {check.get('reason')}")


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
                    translate_ui.translate_block(
                        summary,
                        key=f"lit_{index}_{item.get('identifier', index)}",
                        label="Перевести выдержку",
                    )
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
        # Граф держим в session_state, чтобы не пересобирать его на каждый клик:
        # сама сборка около секунды, при 20 000 вершин — заметно больше.
        st.session_state["evidence_graph_data"] = graph_data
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
        _render_graph_panel()

        graph_meta = st.session_state.get("evidence_graph_data", {}).get("meta", {})
        if graph_meta.get("node_limit_reached"):
            st.warning("Достигнут предел графа в 20 000 вершин. Список исследований ниже содержит все найденные записи.")
        if graph_meta.get("truncated_papers"):
            st.caption(
                f"Граф ограничивает число публикаций значением {graph_meta.get('max_papers')}; подробный список ниже содержит все найденные исследования."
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
            translate_ui.translate_block(
                str(trial["summary"]),
                key=f"trial_{trial.get('trial_id', index)}",
                label="Перевести описание",
            )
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
                        translate_ui.translate_block(
                            abstract,
                            key=f"radar_{trial.get('trial_id')}_{paper.get('pmid', index)}",
                            label="Перевести аннотацию",
                        )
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
