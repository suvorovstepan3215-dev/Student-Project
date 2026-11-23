"""Streamlit host for stdio, local SSE, and external PubMed MCP clients."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import streamlit as st

APP_DIR = Path(__file__).resolve().parent

# The literature tracker has its own module named mcp_client; discard it when
# Streamlit switches pages so this page loads the calculator MCP client instead.
_previous_mcp_client = sys.modules.get("mcp_client")
_previous_file = getattr(_previous_mcp_client, "__file__", "")
if _previous_file and Path(_previous_file).resolve().parent == APP_DIR.parent / "Лекция_3":
    sys.modules.pop("mcp_client", None)

from mcp_client import (  # noqa: E402
    DEFAULT_EXTERNAL_MCP_URL,
    EXTERNAL_ALLOWED_TOOLS,
    MCPCallError,
    call_tool_sync,
    discover_tools_sync,
    sanitize_arguments,
)
from pubmed_summarizer import summarize_abstract  # noqa: E402

TRACKER_DIR = APP_DIR.parent / "Лекция_3"
if str(TRACKER_DIR) not in sys.path:
    sys.path.append(str(TRACKER_DIR))
from translator import TranslatorUnavailable, translate_text  # noqa: E402

st.set_page_config(page_title="Клинические калькуляторы по MCP", layout="wide")

SOURCE_LABELS = {
    "stdio": "Локальный процесс (stdio)",
    "sse": "Локальный сервер (SSE)",
    "external": "PubMed (внешний MCP)",
}
SOURCE_HINTS = {
    "stdio": "Клиент запускает локальный процесс; сообщения идут через stdin/stdout.",
    "sse": "Подключение к локальному серверу на порту 8000. Его запускает start_demo.py.",
    "external": "Внешний PubMed MCP. Не вводите сведения о пациентах или персональные данные.",
}
TOOL_SEARCH_ALIASES = {
    "calculate_bmi": "имт индекс массы тела body mass index bmi",
    "calculate_egfr_ckd_epi_2021": (
        "скф скорость клубочковой фильтрации glomerular filtration rate egfr gfr ckd epi почки"
    ),
    "calculate_gcs": "шкала комы глазго glasgow coma scale gcs",
    "calculate_qsofa": "сепсис qsofa quick sofa",
    "calculate_news2": "раннее предупреждение national early warning score news2",
    "calculate_cha2ds2_vasc_va": "фибрилляция предсердий инсульт chads2 vasc va cha2ds2",
    "calculate_curb65": "пневмония curb 65 внебольничная пневмония",
    "calculate_wells_dvt": "тромбоз глубоких вен wells dvt тгв венозный тромбоз",
    "calculate_has_bled": "has bled кровотечение антикоагуляция фибрилляция предсердий",
}
SYNTHETIC_EXAMPLES = {
    "calculate_bmi": {"weight_kg": 70, "height_cm": 175, "age_years": 32},
    "calculate_egfr_ckd_epi_2021": {
        "serum_creatinine": 88.4,
        "age_years": 60,
        "sex_factor": "female",
        "creatinine_unit": "umol/L",
    },
    "calculate_gcs": {
        "eye_response": 4,
        "verbal_response": 5,
        "motor_response": 6,
        "confounders_present": False,
    },
    "calculate_qsofa": {
        "age_years": 50,
        "respiratory_rate": 22,
        "systolic_bp_mm_hg": 100,
        "altered_mentation": False,
    },
    "calculate_news2": {
        "age_years": 40,
        "respiratory_rate": 22,
        "spo2_percent": 95,
        "systolic_bp_mm_hg": 110,
        "heart_rate_bpm": 100,
        "consciousness": "alert",
        "supplemental_oxygen": False,
        "temperature_c": 38.5,
        "spo2_scale": "scale_1",
        "scale2_authorized": False,
    },
    "calculate_cha2ds2_vasc_va": {
        "age_years": 67,
        "female_sex_category": False,
        "heart_failure": False,
        "hypertension": True,
        "diabetes": True,
        "prior_stroke_tia_thromboembolism": False,
        "vascular_disease": False,
    },
    "calculate_curb65": {
        "confusion": False,
        "urea_mmol_l": 5.0,
        "respiratory_rate": 20,
        "systolic_bp_mm_hg": 120,
        "diastolic_bp_mm_hg": 75,
        "age_years": 45,
    },
    "calculate_wells_dvt": {
        "active_cancer": False,
        "paralysis_or_immobilization": False,
        "bedridden_or_recent_surgery": False,
        "localized_deep_vein_tenderness": False,
        "entire_leg_swollen": False,
        "calf_difference_cm": 1.0,
        "pitting_edema": False,
        "collateral_superficial_veins": False,
        "previous_dvt": False,
        "alternative_diagnosis_at_least_as_likely": False,
    },
    "calculate_has_bled": {
        "systolic_bp_mm_hg": 120,
        "abnormal_renal_function": False,
        "abnormal_liver_function": False,
        "prior_stroke": False,
        "prior_bleeding_or_predisposition": False,
        "labile_inr": False,
        "age_years": 55,
        "antiplatelet_or_nsaid_use": False,
        "alcohol_excess": False,
    },
}
EXTERNAL_TOOL_LABELS = {
    "pubmed_search_articles": "Поиск статей PubMed",
    "pubmed_fetch_articles": "Карточки статей и аннотации",
    "pubmed_fetch_fulltext": "Полный текст статьи",
    "pubmed_europepmc_search": "Поиск в Europe PMC",
    "pubmed_europepmc_fetch": "Получить записи Europe PMC",
    "pubmed_lookup_mesh": "Поиск термина MeSH",
    "pubmed_spell_check": "Проверить написание запроса",
    "pubmed_lookup_citation": "Найти статью по цитате",
    "pubmed_convert_ids": "Преобразовать идентификаторы",
    "pubmed_fetch_citation_metrics": "Метрики цитирования",
    "pubmed_format_citations": "Сформировать библиографические ссылки",
    "pubmed_find_related": "Найти связанные статьи",
}
EXTERNAL_TOOL_DESCRIPTIONS = {
    "pubmed_search_articles": "Ищет статьи по теме и фильтрам. В ответе — число совпадений, PMID и краткие карточки.",
    "pubmed_fetch_articles": "Получает сведения и аннотации статей по их PMID.",
    "pubmed_fetch_fulltext": "Пытается получить полный текст статьи, если он открыт в PubMed Central или Europe PMC.",
    "pubmed_europepmc_search": "Ищет статьи и препринты в Europe PMC.",
    "pubmed_europepmc_fetch": "Получает записи Europe PMC по результатам поиска.",
    "pubmed_lookup_mesh": "Находит предметные термины MeSH для уточнения научного запроса.",
    "pubmed_spell_check": "Проверяет написание слов в поисковом запросе.",
    "pubmed_lookup_citation": "Ищет статью по неполной библиографической ссылке.",
    "pubmed_convert_ids": "Преобразует DOI, PMID и PMCID в другие идентификаторы статьи.",
    "pubmed_fetch_citation_metrics": "Запрашивает показатели NIH iCite для PMID: цитируемость, RCR и связанные метрики.",
    "pubmed_format_citations": "Оформляет ссылки на статьи в APA, MLA, BibTeX, RIS или Vancouver.",
    "pubmed_find_related": "Ищет похожие статьи, статьи-цитаты или источники для PMID.",
}
EXTERNAL_FIELD_LABELS = {
    "query": "Поисковый запрос",
    "maxResults": "Результатов на странице",
    "max_results": "Результатов на странице",
    "pageSize": "Записей на странице",
    "offset": "Смещение результатов",
    "pmid": "PMID исходной статьи",
    "relationship": "Тип связи",
    "format": "Формат цитирования",
    "citations": "Библиографические ссылки (JSON)",
    "cursorMark": "Курсор следующей страницы",
    "sources": "Источники Europe PMC",
    "resultType": "Подробность записей",
    "idType": "Тип исходных идентификаторов",
    "includeClinicalCitations": "Добавить PMID клинических статей, которые цитируют публикацию",
    "firstPage": "Первая страница",
    "authorName": "Имя первого автора",
    "volume": "Том",
    "year": "Год",
    "maxSections": "Максимум разделов текста",
    "maxCharacters": "Максимум символов текста",
    "overflowMode": "Как обрабатывать превышение лимита",
    "sections": "Разделы полного текста",
    "sort": "Сортировка",
    "dateRange": "Диапазон дат (JSON)",
    "minDate": "Дата от",
    "maxDate": "Дата до",
    "dateType": "Тип даты",
    "publicationTypes": "Типы публикаций",
    "author": "Автор",
    "journal": "Журнал",
    "meshTerms": "Термины MeSH",
    "language": "Язык",
    "hasAbstract": "Только записи с аннотацией",
    "freeFullText": "Только записи с открытым текстом",
    "species": "Вид",
    "summaryCount": "Количество кратких карточек",
    "pmids": "PMID статей",
    "pmcid": "PMCID статьи",
    "pmcids": "PMCID статей",
    "ids": "Идентификаторы",
    "dois": "DOI статей",
    "identifiers": "Идентификаторы",
    "citation": "Библиографическая ссылка",
    "reference": "Библиографическая ссылка",
    "doi": "DOI",
    "term": "Термин MeSH",
    "includeMesh": "Добавить MeSH",
    "includeGrants": "Добавить гранты",
    "includeInvestigators": "Добавить список исследователей",
    "maxResponseCharacters": "Лимит ответа в символах",
    "records": "Записи (JSON)",
}
EXTERNAL_FIELD_HELP = {
    "query": "Введите общую тему или поисковую фразу. Не указывайте сведения о пациентах.",
    "maxResults": "Сколько совпадений вернуть на странице. Для начала хватит 20–50.",
    "max_results": "Сколько совпадений вернуть на странице. Для начала хватит 20–50.",
    "pageSize": "Число записей в одной странице Europe PMC.",
    "summaryCount": "Сколько первых статей показать с краткими сведениями.",
    "offset": "С какого результата начать; 0 — первая страница.",
    "pmid": "PMID статьи, например 37806223.",
    "pmids": "PMID можно скопировать из результатов поиска. Несколько значений вводите через запятую.",
    "pmcids": "PMCID можно скопировать из карточки статьи.",
    "dois": "DOI статей; несколько значений вводите через запятую или JSON-массивом.",
    "ids": "Введите идентификаторы одного типа; несколько значений — через запятую или JSON-массивом.",
    "idType": "Выберите тип идентификаторов, введённых выше.",
    "term": "Например, название заболевания или процедуры.",
    "relationship": "Выберите похожие работы, статьи-цитаты или список источников исходной статьи.",
    "format": "Выберите один или несколько форматов библиографической ссылки.",
    "citations": 'JSON-массив объектов с полями journal, year, volume, firstPage, authorName, например [{"journal":"J Surg Res","year":"2024"}].',
    "records": 'Вставьте JSON-массив результатов Europe PMC, например [{"source":"MED","epmcId":"37806223"}].',
    "sources": "Источники Europe PMC: MED (PubMed), PMC, PPR (препринты), PAT (патенты), AGR (Agricola).",
    "cursorMark": "Для первой страницы оставьте *; для следующей вставьте nextCursorMark из прошлого ответа.",
    "dateRange": 'JSON с minDate и maxDate, например {"minDate": "2024", "maxDate": "2025"}.',
}
EXTERNAL_ENUM_LABELS = {
    "relevance": "По релевантности",
    "pub_date": "По дате публикации, сначала новые",
    "author": "По автору",
    "journal": "По журналу",
    "pdat": "Дата публикации",
    "mdat": "Дата изменения",
    "edat": "Дата добавления в PubMed",
    "similar": "Похожие статьи",
    "cited_by": "Статьи, которые цитируют эту",
    "references": "Источники, процитированные в этой статье",
    "apa": "APA 7",
    "mla": "MLA 9",
    "bibtex": "BibTeX",
    "ris": "RIS",
    "vancouver": "Vancouver",
    "pmid": "PMID",
    "pmcid": "PMCID",
    "doi": "DOI",
    "core": "Подробная запись",
    "lite": "Краткая запись",
    "MED": "MED — записи PubMed",
    "PMC": "PMC — PubMed Central",
    "PPR": "PPR — препринты",
    "PAT": "PAT — патенты",
    "AGR": "AGR — Agricola",
    "humans": "Люди",
    "animals": "Животные",
}
RISK_LABELS = {
    "low": ("Низкая категория по шкале", "success"),
    "attention": ("Требуется клиническая оценка", "warning"),
    "single_red": ("Есть показатель с максимальным баллом", "warning"),
    "high": ("Высокая категория по шкале", "error"),
    "neutral": ("Баллы рассчитаны; клинический риск не определён", "info"),
}


def _schema_of(tool: dict[str, Any]) -> dict[str, Any]:
    schema = tool.get("inputSchema") or tool.get("input_schema") or {}
    return schema if isinstance(schema, dict) else {}


def _schema_kind(prop: dict[str, Any]) -> str:
    kind = prop.get("type", "string")
    if isinstance(kind, list):
        return next((item for item in kind if item != "null"), "string")
    return kind


def _enum_values(prop: dict[str, Any]) -> list[Any]:
    values = prop.get("enum")
    if isinstance(values, list):
        return values
    for branch in prop.get("anyOf") or prop.get("oneOf") or []:
        if not isinstance(branch, dict):
            continue
        values = branch.get("enum")
        if isinstance(values, list):
            return values
        items = branch.get("items")
        if isinstance(items, dict) and isinstance(items.get("enum"), list):
            return items["enum"]
    return []


def _enum_label(value: Any, source: str) -> str:
    if value is None:
        return "— выберите —"
    if source == "external":
        return EXTERNAL_ENUM_LABELS.get(value, str(value))
    return str(value)


def _field_key(source: str, tool_name: str, name: str) -> str:
    return f"{source}_{tool_name}_{name}"


def _empty_field_value(prop: dict[str, Any]) -> Any:
    default = prop.get("default")
    enum = _enum_values(prop)
    if enum:
        if any(
            isinstance(branch, dict)
            and branch.get("type") == "array"
            and isinstance(branch.get("items"), dict)
            and branch["items"].get("enum")
            for branch in prop.get("anyOf") or prop.get("oneOf") or []
        ):
            if isinstance(default, list):
                return default
            return [default] if default in enum else []
        return default if default in enum else None
    kind = _schema_kind(prop)
    if kind == "boolean":
        return default if isinstance(default, bool) else False
    if kind in {"integer", "number"}:
        return default
    if kind in {"array", "object"}:
        return "" if default is None else json.dumps(default, ensure_ascii=False)
    return "" if default is None else str(default)


def _synthetic_example(tool_name: str, properties: dict[str, Any]) -> dict[str, Any] | None:
    example = SYNTHETIC_EXAMPLES.get(tool_name)
    if example is not None:
        return dict(example)
    if not properties:
        return {}
    example = {}
    query_field_found = False
    for name, prop in properties.items():
        if not isinstance(prop, dict):
            continue
        field_name = name.casefold()
        kind = _schema_kind(prop)
        is_query_field = field_name == "text" or any(
            part in field_name for part in ("query", "term", "search", "phrase")
        )
        if kind == "string" and is_query_field:
            example[name] = "NEWS2" if "term" in field_name else "NEWS2 validation"
            query_field_found = True
        elif kind == "string" and field_name == "pmid":
            example[name] = "37806223"
            query_field_found = True
        elif kind == "string" and field_name in {"citation", "reference", "partialreference"}:
            example[name] = "Gysling S, et al. J Surg Res. 2024; DOI: 10.1016/j.jss.2023.08.044"
            query_field_found = True
        elif kind == "array" and field_name in {"citations", "citation"}:
            example[name] = [
                {
                    "journal": "J Surg Res",
                    "year": "2024",
                    "volume": "198",
                    "firstPage": "1",
                    "authorName": "Gysling S",
                }
            ]
            query_field_found = True
        elif kind == "array" and field_name == "records":
            example[name] = [{"source": "MED", "epmcId": "37806223"}]
            query_field_found = True
        elif kind == "array" and ("pmid" in field_name or "pmcid" in field_name):
            if tool_name != "pubmed_fetch_fulltext" or field_name == "pmids":
                example[name] = ["37806223"] if "pmid" in field_name else ["PMC12947470"]
                query_field_found = True
        elif kind == "array" and "doi" in field_name:
            if tool_name != "pubmed_fetch_fulltext":
                example[name] = ["10.1016/j.jss.2023.08.044"]
                query_field_found = True
        elif kind == "array" and field_name in {"ids", "identifiers"} and "convert" in tool_name:
            example[name] = ["37806223"]
            query_field_found = True
        elif field_name == "format" and tool_name == "pubmed_format_citations":
            variants = prop.get("anyOf") or prop.get("oneOf") or []
            accepts_multiple = any(
                isinstance(branch, dict) and branch.get("type") == "array" for branch in variants
            )
            example[name] = ["apa"] if accepts_multiple else "apa"
        elif field_name == "idtype" and tool_name == "pubmed_convert_ids":
            example[name] = "pmid"
        elif field_name == "relationship" and tool_name == "pubmed_find_related":
            example[name] = "similar"
        elif field_name == "resulttype" and tool_name == "pubmed_europepmc_search":
            example[name] = "core"
        elif kind in {"integer", "number"} and any(
            part in field_name for part in ("max_results", "maxresults", "pagesize", "limit", "count")
        ):
            value = 20 if field_name in {"max_results", "maxresults", "pagesize"} else 5
            if prop.get("minimum") is not None:
                value = max(value, prop["minimum"])
            if prop.get("maximum") is not None:
                value = min(value, prop["maximum"])
            example[name] = int(value) if kind == "integer" else value
    return example if query_field_found else None


def _set_form_values(
    source: str,
    tool_name: str,
    properties: dict[str, Any],
    values: dict[str, Any] | None,
) -> None:
    for name, prop in properties.items():
        if isinstance(prop, dict):
            st.session_state[_field_key(source, tool_name, name)] = _empty_field_value(prop)
    if not properties:
        raw_key = f"raw_{source}_{tool_name}"
        st.session_state[raw_key] = json.dumps(values or {}, ensure_ascii=False, indent=2)
    else:
        for name, value in (values or {}).items():
            prop = properties.get(name)
            if not isinstance(prop, dict):
                continue
            if _schema_kind(prop) in {"array", "object"} and not isinstance(value, str):
                value = json.dumps(value, ensure_ascii=False)
            st.session_state[_field_key(source, tool_name, name)] = value
    st.session_state.pop("mcp_last_call", None)
    if source == "external":
        st.session_state[f"external_safety_confirm_{tool_name}"] = False


def _widget_value(name: str, prop: dict[str, Any], required: bool, source: str, tool_name: str) -> Any:
    label = (
        EXTERNAL_FIELD_LABELS.get(name, name.replace("_", " ").capitalize())
        if source == "external"
        else prop.get("title") or name.replace("_", " ").capitalize()
    )
    help_text = (
        EXTERNAL_FIELD_HELP.get(name, "Дополнительный параметр инструмента PubMed.")
        if source == "external"
        else prop.get("description")
    )
    if source == "external" and tool_name == "pubmed_format_citations" and name == "format":
        choices = _enum_values(prop) or ["apa", "mla", "bibtex", "ris", "vancouver"]
        variants = prop.get("anyOf") or prop.get("oneOf") or []
        accepts_multiple = any(
            isinstance(branch, dict) and branch.get("type") == "array" for branch in variants
        )
        default = prop.get("default", "apa")
        if accepts_multiple:
            defaults = default if isinstance(default, list) else [default] if default in choices else []
            return st.multiselect(
                label,
                options=choices,
                default=defaults,
                format_func=lambda value: _enum_label(value, source),
                help=help_text,
                key=_field_key(source, tool_name, name),
            )
        default_index = choices.index(default) if default in choices else None
        return st.selectbox(
            label,
            options=choices,
            index=default_index,
            format_func=lambda value: _enum_label(value, source),
            help=help_text,
            key=_field_key(source, tool_name, name),
        )
    if isinstance(prop.get("enum"), list) and prop["enum"]:
        choices = prop["enum"]
        default = prop.get("default")
        default_index = choices.index(default) if default in choices else None
        return st.selectbox(
            label,
            options=choices,
            index=default_index,
            format_func=lambda value: _enum_label(value, source),
            help=help_text,
            key=_field_key(source, tool_name, name),
        )
    kind = _schema_kind(prop)
    default = prop.get("default")
    key = _field_key(source, tool_name, name)
    if kind == "boolean":
        checkbox_help = help_text or ""
        checkbox_help += (
            " Отметьте, если значение есть; без отметки будет передано «Нет». "
            "Если данных нет, уточните их до расчёта."
        )
        return st.checkbox(
            label,
            value=default if isinstance(default, bool) else False,
            help=checkbox_help.strip(),
            key=key,
        )
    if kind in {"integer", "number"}:
        min_value = prop.get("minimum")
        max_value = prop.get("maximum")
        step = 1 if kind == "integer" else 0.1
        kwargs: dict[str, Any] = {
            "label": label,
            "value": default,
            "step": step,
            "help": help_text,
            "key": key,
        }
        if min_value is not None:
            kwargs["min_value"] = int(min_value) if kind == "integer" else float(min_value)
        if max_value is not None:
            kwargs["max_value"] = int(max_value) if kind == "integer" else float(max_value)
        if kind == "number":
            kwargs["format"] = "%.2f"
        if default is None:
            kwargs["value"] = None
            kwargs["placeholder"] = "Введите значение" if required else "Необязательно"
        return st.number_input(**kwargs)
    if kind == "array":
        placeholder = "Элементы через запятую или JSON-массив"
        return st.text_area(label, value="" if default is None else json.dumps(default, ensure_ascii=False),
                            placeholder=placeholder, help=help_text, key=key, height=80)
    if kind == "object":
        placeholder = '{"параметр": "значение"}'
        return st.text_area(label, value="" if default is None else json.dumps(default, ensure_ascii=False),
                            placeholder=placeholder, help=help_text, key=key, height=100)
    return st.text_input(label, value="" if default is None else str(default), help=help_text, key=key)


def _yes_no(value: Any) -> str:
    return "Да" if value is True else "Нет" if value is False else "Не указано"


def _breakdown_rows(components: Any) -> list[dict[str, Any]] | None:
    if not isinstance(components, dict):
        return None

    scores = components.get("parameter_scores")
    if isinstance(scores, dict):
        inputs = components.get("inputs") or {}
        consciousness = {
            "alert": "В сознании",
            "new_confusion": "Новое изменение сознания",
            "voice": "Реакция на голос",
            "pain": "Реакция на боль",
            "unresponsive": "Нет реакции",
        }.get(inputs.get("consciousness"), inputs.get("consciousness", "—"))
        entered = {
            "respiratory_rate": f"{inputs.get('respiratory_rate_bpm', '—')} /мин",
            "oxygen_saturation": (
                f"{inputs.get('spo2_percent', '—')}% · {inputs.get('spo2_scale', 'scale_1')}"
            ),
            "supplemental_oxygen": _yes_no(inputs.get("supplemental_oxygen")),
            "systolic_blood_pressure": f"{inputs.get('systolic_bp_mm_hg', '—')} мм рт. ст.",
            "heart_rate": f"{inputs.get('heart_rate_bpm', '—')} уд/мин",
            "consciousness_or_new_confusion": consciousness,
            "temperature": f"{inputs.get('temperature_c', '—')} °C",
        }
        labels = {
            "respiratory_rate": "Частота дыхания",
            "oxygen_saturation": "SpO₂",
            "supplemental_oxygen": "Дополнительный кислород",
            "systolic_blood_pressure": "Систолическое давление",
            "heart_rate": "Частота пульса",
            "consciousness_or_new_confusion": "Сознание",
            "temperature": "Температура",
        }
        return [
            {"Показатель": labels.get(name, name), "Введено": entered.get(name, "—"), "Баллы": score}
            for name, score in scores.items()
        ]

    criteria = components.get("criteria")
    if isinstance(criteria, dict):
        respiratory_rate = components.get("respiratory_rate_bpm", "—")
        systolic_bp = components.get("systolic_bp_mm_hg", "—")
        rows = [
            {
                "Критерий": "Частота дыхания ≥22/мин",
                "Введено": f"{respiratory_rate} /мин",
                "Баллы": criteria.get("respiratory_rate_ge_22", 0),
            },
            {
                "Критерий": "Систолическое давление ≤100 мм рт. ст.",
                "Введено": f"{systolic_bp} мм рт. ст.",
                "Баллы": criteria.get("systolic_bp_le_100", 0),
            },
            {
                "Критерий": "Новое изменение сознания",
                "Введено": _yes_no(components.get("altered_mentation")),
                "Баллы": criteria.get("altered_mentation", 0),
            },
        ]
        return rows

    factors = components.get("points_by_factor")
    if isinstance(factors, dict):
        labels = {
            "heart_failure": "Сердечная недостаточность",
            "hypertension": "Артериальная гипертензия",
            "age_65_74_or_ge_75": "Возраст 65 лет и старше",
            "diabetes": "Сахарный диабет",
            "prior_stroke_tia_or_thromboembolism": "Инсульт / ТИА / тромбоэмболия",
            "vascular_disease": "Сосудистое заболевание",
            "female_sex_category_for_vasc_only": "Женская категория (только CHA₂DS₂-VASc)",
        }
        rows = []
        for name, points in factors.items():
            if name == "age_65_74_or_ge_75":
                value = f"{components.get('age_years', '—')} лет"
            elif name == "female_sex_category_for_vasc_only":
                value = _yes_no(bool(points))
            else:
                value = "Есть" if points else "Нет"
            rows.append({"Фактор": labels.get(name, name), "Введено / оценено": value, "Баллы": points})
        return rows

    if all(name in components for name in ("E", "V", "M")):
        rows = [
            {"Компонент": "Открывание глаз (E)", "Значение": components["E"], "Баллы": components["E"]},
            {"Компонент": "Речевая реакция (V)", "Значение": components["V"], "Баллы": components["V"]},
            {"Компонент": "Двигательная реакция (M)", "Значение": components["M"], "Баллы": components["M"]},
        ]
        if "confounders_present" in components:
            rows.append(
                {
                    "Компонент": "Помехи оценке",
                    "Значение": _yes_no(components["confounders_present"]),
                    "Баллы": "—",
                }
            )
        return rows
    return None


def _render_download(payload: Any) -> None:
    tool_name = payload.get("tool", "mcp-result") if isinstance(payload, dict) else "mcp-result"
    safe_name = "".join(char if char.isalnum() or char in "-_" else "_" for char in str(tool_name)).strip("_")
    safe_name = safe_name or "mcp-result"
    st.download_button(
        "Скачать результат JSON",
        data=json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        file_name=f"{safe_name}.json",
        mime="application/json",
        key=f"download_{safe_name}",
        help="JSON содержит результат и введённые значения. Не включайте в него персональные данные.",
        on_click="ignore",
    )


TRUSTED_ARTICLE_LINK_HOSTS = frozenset(
    {
        "pubmed.ncbi.nlm.nih.gov",
        "pmc.ncbi.nlm.nih.gov",
        "europepmc.org",
        "www.europepmc.org",
        "doi.org",
    }
)


def _https_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    if (
        parsed.scheme != "https"
        or parsed.hostname not in TRUSTED_ARTICLE_LINK_HOSTS
        or parsed.username is not None
        or parsed.password is not None
    ):
        return None
    return value.strip()


def _authors_text(authors: Any) -> str:
    if isinstance(authors, str):
        return authors
    if isinstance(authors, list):
        names = []
        for author in authors[:6]:
            if isinstance(author, str):
                names.append(author)
            elif isinstance(author, dict):
                name = author.get("collectiveName") or " ".join(
                    str(author.get(key, "")) for key in ("lastName", "initials") if author.get(key)
                )
                if name:
                    names.append(name)
        if len(authors) > 6:
            names.append("и др.")
        return ", ".join(names)
    return ""


def _article_links(article: dict[str, Any]) -> list[tuple[str, str]]:
    links = []
    pmid = str(article.get("pmid", ""))
    pubmed_url = _https_url(article.get("pubmedUrl"))
    if not pubmed_url and pmid.isdigit():
        pubmed_url = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
    if pubmed_url:
        links.append(("PubMed", pubmed_url))

    pmc_url = _https_url(article.get("pmcUrl"))
    pmc_id = str(article.get("pmcId", ""))
    if not pmc_url and pmc_id.startswith("PMC") and pmc_id[3:].isdigit():
        pmc_url = f"https://pmc.ncbi.nlm.nih.gov/articles/{pmc_id}/"
    if pmc_url:
        links.append(("Полный текст PMC", pmc_url))

    epmc_url = _https_url(article.get("epmcUrl"))
    if epmc_url:
        links.append(("Europe PMC", epmc_url))

    doi = str(article.get("doi", "")).strip()
    doi_url = _https_url(article.get("doiUrl"))
    bare_doi = doi.removeprefix("https://doi.org/").removeprefix("doi:").strip()
    if not doi_url and bare_doi.startswith("10.") and "/" in bare_doi and not any(c.isspace() for c in bare_doi):
        doi_url = "https://doi.org/" + quote(bare_doi, safe="/")
    if doi_url:
        links.append(("DOI", doi_url))
    return links


def _result_value_text(value: Any, limit: int = 500) -> str:
    if value is None:
        return "—"
    if isinstance(value, bool):
        return "Да" if value else "Нет"
    if isinstance(value, str | int | float):
        text = str(value)
    elif isinstance(value, list) and all(item is None or isinstance(item, str | int | float | bool) for item in value):
        text = ", ".join(str(item) for item in value)
    else:
        text = json.dumps(value, ensure_ascii=False, default=str)
    return text[:limit] + ("…" if len(text) > limit else "")


def _fetch_pubmed_search_abstracts(call: dict[str, Any], source: str, tool_name: str) -> None:
    """Fetch abstracts for the visible PubMed search cards without changing its raw result."""
    if source != "external" or tool_name != "pubmed_search_articles":
        return
    payload = call.get("result")
    summaries = payload.get("summaries") if isinstance(payload, dict) else None
    if not isinstance(summaries, list):
        return

    requested_pmids = []
    for record in summaries[:20]:
        if not isinstance(record, dict):
            continue
        existing_abstract = record.get("abstractText") or record.get("abstract")
        pmid = str(record.get("pmid", "")).strip()
        if not (isinstance(existing_abstract, str) and existing_abstract.strip()) and pmid.isdigit():
            if pmid not in requested_pmids:
                requested_pmids.append(pmid)
    if not requested_pmids:
        return

    try:
        detail_call = call_tool_sync(
            source,
            "pubmed_fetch_articles",
            {
                "pmids": requested_pmids,
                "includeMesh": False,
                "includeGrants": False,
                "includeInvestigators": False,
            },
            timeout_seconds=12.0,
        )
        detail_result = detail_call.get("result")
        records = next(
            (
                detail_result.get(key)
                for key in ("articles", "records", "summaries", "results")
                if isinstance(detail_result, dict) and isinstance(detail_result.get(key), list)
            ),
            [],
        )
        abstracts = {
            str(record.get("pmid", "")).strip(): abstract.strip()
            for record in records
            if isinstance(record, dict)
            and str(record.get("pmid", "")).strip()
            and isinstance((abstract := record.get("abstractText") or record.get("abstract")), str)
            and abstract.strip()
        }
        call["article_abstracts"] = abstracts
        call["abstract_fetch_requested"] = len(requested_pmids)
        call["abstract_fetch_count"] = len(abstracts)
        call["abstract_fetch_cache_hit"] = bool(detail_call.get("cache_hit"))
        call["trace"] = list(call.get("trace") or []) + list(detail_call.get("trace") or [])
        call["cache_hit"] = bool(call.get("cache_hit") and detail_call.get("cache_hit"))
    except Exception as exc:  # Search results remain useful if a secondary abstract request fails.
        call["abstract_fetch_error"] = f"{type(exc).__name__}: {exc}"[:500]
        call["trace"] = list(call.get("trace") or []) + list(getattr(exc, "trace", []) or [])
        call["cache_hit"] = False


def _render_article_card(
    article: dict[str, Any], ordinal: int = 1, abstract_override: str | None = None
) -> None:
    title = article.get("title") or article.get("articleTitle") or article.get("vernacularTitle")
    journal_info = article.get("journalInfo") or {}
    if not isinstance(journal_info, dict):
        journal_info = {}
    journal = article.get("journal") or journal_info.get("title") or article.get("source")
    pub_date = (
        article.get("pubDate")
        or article.get("publicationDate")
        or article.get("firstPublicationDate")
        or article.get("pubYear")
        or article.get("year")
    )
    authors = _authors_text(article.get("authors"))
    metadata = [str(value) for value in (authors, journal, pub_date) if value]
    hidden_fields = {
        "title",
        "articleTitle",
        "vernacularTitle",
        "authors",
        "source",
        "journal",
        "journalInfo",
        "pubDate",
        "publicationDate",
        "firstPublicationDate",
        "pubYear",
        "year",
        "pubmedUrl",
        "pmcUrl",
        "epmcUrl",
        "doiUrl",
        "abstractText",
        "abstract",
        "citations",
        "notices",
        "sections",
        "fullText",
        "fulltext",
    }
    field_labels = {
        "pmid": "PMID",
        "pmcId": "PMCID",
        "doi": "DOI",
        "citationCount": "Цитирований",
        "relativeCitationRatio": "RCR",
        "status": "Статус",
        "matched": "Совпадение найдено",
        "requestedId": "Исходный ID",
        "recordType": "Тип записи",
    }
    details = [
        {
            "Поле": field_labels.get(key, EXTERNAL_FIELD_LABELS.get(key, key)),
            "Значение": _result_value_text(value),
        }
        for key, value in article.items()
        if key not in hidden_fields and value not in (None, "", [], {})
    ]

    with st.container(border=True):
        st.markdown(f"**{title or f'Запись {ordinal}'}**")
        if metadata:
            st.caption(" · ".join(metadata))
        links = _article_links(article)
        if links:
            columns = st.columns(len(links))
            for column, (label, url) in zip(columns, links, strict=True):
                column.link_button(label, url, use_container_width=True)
        if details:
            st.table(details)
        abstract = article.get("abstractText") or article.get("abstract")
        if not (isinstance(abstract, str) and abstract.strip()):
            abstract = abstract_override
        if isinstance(abstract, str) and abstract.strip():
            translation_key = str(article.get("pmid") or article.get("pmcId") or f"article-{ordinal}")
            translations = st.session_state.setdefault("pubmed_translations", {})
            translated = translations.get(translation_key)
            if not translated and st.button(
                "Перевести аннотацию на русский", key=f"pubmed_translate_{translation_key}"
            ):
                try:
                    translated = translate_text(abstract, "ru")
                    translations[translation_key] = translated
                except (TranslatorUnavailable, ValueError) as exc:
                    st.warning(f"Не удалось перевести аннотацию: {exc}")
            if translated:
                st.markdown("**Перевод аннотации на русский**")
                st.text(translated)
                if st.button("Скрыть перевод", key=f"pubmed_hide_{translation_key}"):
                    translations.pop(translation_key, None)
                    translated = None
            st.caption("Перевод выполняется сторонним онлайн-сервисом только после нажатия; переводится только аннотация, не клинические данные.")
            summary = summarize_abstract(abstract, max_sentences=2)
            if summary.text:
                st.markdown("**Краткое описание из аннотации**")
                st.text(summary.text)
                method_labels = {
                    "sumy_lsa": "Предложения выбраны локальным алгоритмом Sumy LSA.",
                    "sumy_lsa_regex": "Предложения выбраны локальным Sumy LSA с автономным токенизатором.",
                    "abstract_excerpt": "Аннотация короткая и показана почти целиком.",
                    "first_sentences": "LSA недоступен; показаны первые предложения аннотации.",
                }
                provenance = method_labels.get(summary.method, "Показана выдержка из аннотации.")
                st.caption(
                    provenance
                    + " Это исходные предложения, а не сгенерированный медицинский вывод."
                )
            with st.expander("Показать исходную аннотацию", expanded=False):
                limit = 6000
                st.text(abstract[:limit] + ("…" if len(abstract) > limit else ""))
                if len(abstract) > limit:
                    st.caption(f"Показан фрагмент из {len(abstract):,} символов.")

        citations = article.get("citations")
        if isinstance(citations, dict):
            st.markdown("**Оформленные ссылки**")
            for style, citation in citations.items():
                st.markdown(f"**{_enum_label(style, 'external')}**")
                st.markdown(str(citation))
        notices = article.get("notices")
        if isinstance(notices, list):
            for notice in notices[:10]:
                text = notice.get("message") or notice.get("citation") or notice.get("note") if isinstance(notice, dict) else notice
                if text:
                    st.warning(str(text))

        sections = article.get("sections")
        if isinstance(sections, list):
            for section in sections[:10]:
                if not isinstance(section, dict):
                    continue
                heading = section.get("title") or section.get("label")
                text = section.get("text") or section.get("body")
                if heading:
                    st.markdown(f"**{heading}**")
                if isinstance(text, str) and text.strip():
                    limit = 5000
                    st.write(text[:limit] + ("…" if len(text) > limit else ""))


def _render_pubmed_result(
    payload: Any,
    tool_name: str | None,
    article_abstracts: dict[str, str] | None = None,
    abstract_fetch_error: str | None = None,
) -> None:
    if not isinstance(payload, dict):
        st.write(payload)
        with st.expander("Технический JSON-ответ", expanded=False):
            st.json(payload)
        return

    tool_title = EXTERNAL_TOOL_LABELS.get(tool_name or "", "Результат PubMed")
    st.subheader(tool_title)
    error = payload.get("error")
    if error:
        message = error.get("message", "Внешний сервис вернул ошибку.") if isinstance(error, dict) else error
        st.error(str(message))
        recovery = error.get("recovery") if isinstance(error, dict) else None
        if isinstance(recovery, dict) and recovery.get("hint"):
            st.info(recovery["hint"])
    if payload.get("notice"):
        st.info(str(payload["notice"]))
    if article_abstracts:
        st.caption(
            "Аннотации для карточек дополнительно получены через pubmed_fetch_articles; "
            "исходный ответ MCP не изменён."
        )
    if abstract_fetch_error:
        st.info(
            "Не удалось автоматически получить аннотации. Карточки и результаты поиска сохранены; "
            "попробуйте запросить записи по PMID отдельно."
        )

    query = payload.get("effectiveQuery") or payload.get("query")
    pmids = payload.get("pmids")
    if query:
        st.caption("Запрос: " + str(query))
    count_metrics = (
        ("totalCount", "Найдено в базе"),
        ("hitCount", "Найдено в базе"),
        ("totalMatched", "Совпало ссылок"),
        ("totalFormatted", "Оформлено ссылок"),
        ("totalConverted", "Преобразовано ID"),
        ("totalSubmitted", "Обработано запросов"),
    )
    rendered_count_keys = set()
    for count_key, label in count_metrics:
        if count_key in payload and count_key not in rendered_count_keys:
            st.metric(label, str(payload[count_key]))
            rendered_count_keys.add(count_key)
            if count_key in {"totalCount", "hitCount"}:
                break
    search_url = _https_url(payload.get("searchUrl"))
    if search_url:
        search_label = "Открыть эти результаты в Europe PMC" if tool_name == "pubmed_europepmc_search" else "Открыть эти результаты в PubMed"
        st.link_button(search_label, search_url)

    filters = payload.get("appliedFilters")
    if isinstance(filters, dict) and filters:
        active_filters = [f"{name}: {value}" for name, value in filters.items() if value not in (None, "", [], False)]
        if active_filters:
            st.caption("Фильтры: " + " · ".join(active_filters))

    records_key = next(
        (
            key
            for key in ("summaries", "articles", "records", "results", "items", "citations", "hits")
            if isinstance(payload.get(key), list) and payload[key]
        ),
        None,
    )
    records = payload.get(records_key, []) if records_key else []
    if records:
        section_title = "Статьи и записи" if records_key != "citations" else "Оформленные ссылки"
        st.markdown(f"#### {section_title} ({len(records)})")
        article_abstracts = article_abstracts or {}
        for index, record in enumerate(records[:20], start=1):
            if isinstance(record, dict):
                abstract_override = article_abstracts.get(str(record.get("pmid", "")))
                _render_article_card(record, ordinal=index, abstract_override=abstract_override)
            else:
                st.write(str(record))
        if len(records) > 20:
            st.caption(f"Показаны первые 20 из {len(records)} записей.")

    summaries = payload.get("summaries")
    if isinstance(pmids, list):
        summary_count = len(summaries) if isinstance(summaries, list) else len(records)
        if summary_count < len(pmids):
            st.info(
                f"Краткие карточки доступны для {summary_count} из {len(pmids)} PMID на странице. "
                "Полные аннотации можно запросить отдельным инструментом по PMID."
            )
        st.caption(f"PMID на этой странице: {len(pmids)} · смещение: {payload.get('offset', 0)}")
        with st.expander(f"Показать PMID ({len(pmids)})", expanded=False):
            st.code(", ".join(str(pmid) for pmid in pmids), language=None)

    for key, label in (("suggestions", "Варианты написания"), ("terms", "Найденные термины")):
        values = payload.get(key)
        if isinstance(values, list) and values:
            st.markdown(f"#### {label}")
            for value in values[:30]:
                if isinstance(value, dict):
                    st.write(value.get("term") or value.get("label") or value)
                else:
                    st.write(str(value))

    for key in ("fullText", "fulltext", "text"):
        text = payload.get(key)
        if isinstance(text, str) and text.strip():
            limit = 10_000
            st.markdown("#### Текст")
            st.text(text[:limit])
            if len(text) > limit:
                st.caption(f"Показан фрагмент из {len(text):,} символов.")
            break

    if not records and not pmids and not payload.get("suggestions") and not payload.get("terms"):
        simple_values = [
            {"Поле": key, "Значение": value}
            for key, value in payload.items()
            if isinstance(value, str | int | float | bool) and key not in {"effectiveQuery"}
        ]
        if simple_values:
            st.table(simple_values)

    with st.expander("Технический JSON-ответ", expanded=False):
        st.json(payload)


def _render_result(
    payload: Any,
    source: str = "stdio",
    tool_name: str | None = None,
    article_abstracts: dict[str, str] | None = None,
    abstract_fetch_error: str | None = None,
) -> None:
    _render_download(payload)
    if source == "external":
        _render_pubmed_result(payload, tool_name, article_abstracts, abstract_fetch_error)
        return
    if not isinstance(payload, dict):
        st.json(payload)
        return
    value = payload.get("value")
    risk_level = payload.get("risk_level")
    if isinstance(value, dict):
        metric_columns = st.columns(len(value))
        for column, (label, item) in zip(metric_columns, value.items(), strict=True):
            column.metric(label, str(item))
    elif value is not None:
        unit = payload.get("unit", "")
        st.metric("Результат", f"{value} {unit}".strip())
    if risk_level in RISK_LABELS:
        text, kind = RISK_LABELS[risk_level]
        getattr(st, kind)(text)
    if payload.get("interpretation"):
        st.markdown(f"**Краткая интерпретация:** {payload['interpretation']}")
    components = payload.get("components")
    if components:
        with st.expander("Разбор расчёта", expanded=True):
            rows = _breakdown_rows(components)
            if rows:
                st.table(rows)
            else:
                st.json(components)
    if payload.get("warnings"):
        for warning in payload["warnings"]:
            st.warning(warning)
    reference = payload.get("reference")
    if isinstance(reference, dict) and reference.get("url"):
        st.link_button(f"Источник методики: {reference.get('title', 'первоисточник')}", reference["url"])
    if payload.get("method"):
        st.caption("Метод: " + str(payload["method"]))
    if payload.get("disclaimer"):
        st.caption(payload["disclaimer"])
    with st.expander("Полный результат MCP"):
        st.json(payload)


def _capture_external_confirmation(widget_key: str) -> None:
    """Use the current confirmation once, then require a fresh check next time."""
    st.session_state["_mcp_external_confirmation_for_submit"] = bool(st.session_state.get(widget_key, False))
    st.session_state[widget_key] = False


def _trace_label(index: int, event: dict[str, Any]) -> str:
    message = event.get("message", {})
    method = message.get("method") if isinstance(message, dict) else None
    direction = event.get("direction", "MCP")
    if method:
        description = str(method)
    elif isinstance(message, dict) and message.get("truncated"):
        description = "Большое сообщение (показан фрагмент)"
    elif isinstance(message, dict) and "result" in message:
        description = "Ответ сервера"
    elif isinstance(message, dict) and "error" in message:
        description = "Ошибка сервера"
    else:
        description = "Пакет MCP"
    return f"{index + 1}. {direction}: {description}"


def _render_trace(
    events: list[dict[str, Any]],
    cache_hit: bool = False,
    trace_key: str = "mcp",
) -> None:
    with st.expander("Инспектор JSON-RPC MCP", expanded=False):
        if cache_hit:
            st.info("Результат из кэша: этот повторный вызов не отправлял JSON-RPC запрос.")
        elif not events:
            st.info("Для этой операции нет сохранённых пакетов.")
        else:
            st.caption("Выберите пакет, чтобы посмотреть его JSON-RPC сообщение.")
            labels = [_trace_label(index, event) for index, event in enumerate(events)]
            default_index = next(
                (index for index, event in enumerate(events) if event.get("message", {}).get("method") == "tools/call"),
                0,
            )
            selected = st.selectbox(
                "Пакет обмена",
                options=range(len(events)),
                index=default_index,
                format_func=lambda index: labels[index],
                key=f"trace_packet_{trace_key}_{len(events)}",
            )
            message = events[selected].get("message", {})
            if isinstance(message, dict) and message.get("truncated"):
                size = message.get("original_characters", "неизвестного размера")
                preview = message.get("preview", "")
                st.info(f"Сообщение длиннее лимита инспектора; показан фрагмент. Размер: {size} символов.")
                st.code(preview, language="json")
            else:
                st.json(message)


def _tool_options(source: str, discovered: dict[str, Any]) -> list[dict[str, Any]]:
    tools = discovered.get("tools", [])
    if source == "external":
        tools = [
            tool
            for tool in tools
            if tool.get("name") in EXTERNAL_ALLOWED_TOOLS
            or (
                str(tool.get("name", "")).startswith("pubmed_")
                and (tool.get("annotations") or {}).get("readOnlyHint") is True
            )
        ]
    else:
        tools = [tool for tool in tools if tool.get("name") != "list_calculators"]
    return tools


def _filter_tools(tools: list[dict[str, Any]], search_text: str) -> list[dict[str, Any]]:
    query = search_text.strip().casefold()
    if not query:
        return tools
    matches = []
    for tool in tools:
        name = str(tool.get("name", ""))
        details = " ".join(str(tool.get(key, "")) for key in ("name", "title", "description"))
        searchable = f"{details} {TOOL_SEARCH_ALIASES.get(name, '')}".casefold()
        if query in searchable:
            matches.append(tool)
    return matches


with st.sidebar:
    st.header("Навигация")
    app_section = st.radio(
        "Раздел",
        options=["Калькуляторы", "Прочее"],
        key="app_section",
    )
    if app_section == "Калькуляторы":
        st.divider()
        refresh = st.button("Обновить список MCP-инструментов", use_container_width=True)

if app_section == "Прочее":
    st.title("Прочее")
    st.subheader("Тетрис")
    st.caption("Небольшая игра без сетевых запросов: прогресс и рекорд хранятся в браузере.")
    st.iframe(
        Path(__file__).with_name("tetris.html"),
        height="content",
        tab_index=0,
        alt="Интерактивная игра Тетрис",
    )
    with st.expander("Правила и управление"):
        st.markdown(
            "Собирайте полные горизонтальные линии, чтобы очистить их и получить очки. "
            "Стрелки перемещают фигуры, **↑** поворачивает, **↓** ускоряет падение, "
            "**Пробел** опускает фигуру, **P** ставит игру на паузу. На телефоне используйте кнопки под полем."
        )
    st.stop()

st.title("Клинические калькуляторы и поиск PubMed")
st.caption("Выберите режим ниже: локальные клинические инструменты или внешний поиск научной литературы.")
st.warning("Учебный расчёт не заменяет клиническую оценку и не является диагнозом или назначением лечения.")
source = st.radio(
    "Источник инструментов",
    options=list(SOURCE_LABELS),
    format_func=lambda key: SOURCE_LABELS[key],
    key="mcp_source",
    horizontal=True,
)
st.caption(SOURCE_HINTS[source])
if source == "sse":
    st.code("python -m clinictools_mcp.server --transport sse", language="bash")
elif source == "external":
    external_url = os.environ.get("PUBMED_MCP_URL", DEFAULT_EXTERNAL_MCP_URL)
    st.info("Режим PubMed: поисковый запрос отправится внешнему MCP-серверу. Не вводите данные пациента.")
    st.caption("Endpoint, заданный на сервере:")
    st.code(external_url, language="text")
    st.link_button("Карточка сервера в Glama", "https://glama.ai/mcp/servers/debra8888/pubmed-mcp-server")

cache_by_source = st.session_state.setdefault("mcp_discovery", {})
last_source = st.session_state.get("mcp_discovery_source")
if source not in cache_by_source or refresh or last_source != source:
    with st.spinner("Загружаем список инструментов…"):
        try:
            cache_by_source[source] = discover_tools_sync(source)
            st.session_state["mcp_discovery_source"] = source
            st.session_state.pop("mcp_discovery_error", None)
        except Exception as exc:
            st.session_state["mcp_discovery_error"] = f"{type(exc).__name__}: {exc}"
            cache_by_source.pop(source, None)

discovery_error = st.session_state.get("mcp_discovery_error") if source not in cache_by_source else None
if discovery_error:
    st.error("Не удалось подключиться к MCP: " + discovery_error)
    if source == "sse":
        st.info("Проверьте, что локальный SSE-сервер запущен на порту 8000. Команда указана слева.")
    elif source == "external":
        st.info("Внешний MCP зависит от доступности удалённого сервера и сети. Повторите подключение позже.")
    st.stop()

discovery = cache_by_source[source]
tools = _tool_options(source, discovery)
if source == "external":
    st.info(
        "Внешнему серверу передаются только значения этой формы, не поля локальных калькуляторов. "
        "Не вводите данные пациентов."
    )

if source != "external" and discovery.get("catalog"):
    catalog = discovery["catalog"]
    with st.expander("Калькуляторы и источники", expanded=False):
        st.caption(catalog.get("project", "ClinicTools MCP"))
        for entry in catalog.get("calculators", []):
            with st.container(border=True):
                title = entry.get("title", entry.get("name"))
                category = entry.get("category", "Клинический инструмент")
                st.markdown(f"**{title}** · {category}")
                st.write(entry.get("description", ""))
                st.caption("Популяция: " + str(entry.get("population", "не указана")))
                st.caption("Ограничения: " + str(entry.get("limitations", "не указаны")))
                ref = entry.get("reference") or {}
                if ref.get("url"):
                    st.link_button(ref.get("title", "Источник"), ref["url"])

if not tools:
    st.warning("Нет подходящих инструментов. Нажмите «Обновить» или проверьте endpoint.")
    st.stop()

search_text = st.text_input("Поиск по инструментам", placeholder="Например: ИМТ, BMI, почки, GCS")
filtered_tools = _filter_tools(tools, search_text)
if not filtered_tools:
    st.info("Совпадений нет. Попробуйте другое название или аббревиатуру.")
    st.stop()

def _tool_label(tool: dict[str, Any]) -> str:
    name = tool.get("name", "tool")
    title = EXTERNAL_TOOL_LABELS.get(name, name.replace("_", " ").capitalize()) if source == "external" else tool.get("title") or name
    return f"{title} · {name}"

selected_tool = st.selectbox("Выберите MCP-инструмент", filtered_tools, format_func=_tool_label)
schema = _schema_of(selected_tool)
properties = schema.get("properties") or {}
required_fields = set(schema.get("required") or [])
selected_name = selected_tool.get("name", "tool")
selected_title = (
    EXTERNAL_TOOL_LABELS.get(selected_name, selected_name.replace("_", " ").capitalize())
    if source == "external"
    else selected_tool.get("title") or selected_name
)
st.markdown(f"### {selected_title}")
description = (
    EXTERNAL_TOOL_DESCRIPTIONS.get(selected_name, "Инструмент внешнего PubMed MCP.")
    if source == "external"
    else selected_tool.get("description")
)
if description:
    st.write(description)
if source == "external" and selected_name == "pubmed_search_articles":
    st.caption(
        "Если в кратких карточках нет аннотаций, приложение отдельно запросит их по PMID для "
        "первых 20 записей. Полный текст при этом не загружается."
    )

example_values = _synthetic_example(selected_name, properties)
if example_values is not None:
    st.caption("Для проверки можно подставить синтетический пример. Это не данные пациента.")
    example_col, clear_col = st.columns(2)
    example_col.button(
        "Подставить пример",
        key=f"example_{source}_{selected_name}",
        on_click=_set_form_values,
        args=(source, selected_name, properties, example_values),
    )
    clear_col.button(
        "Очистить поля",
        key=f"clear_{source}_{selected_name}",
        on_click=_set_form_values,
        args=(source, selected_name, properties, None),
    )

last_call = st.session_state.get("mcp_last_call")
external_confirmation_key = f"external_safety_confirm_{selected_tool.get('name')}"
submit_callback = _capture_external_confirmation if source == "external" else None
submit_callback_args = (external_confirmation_key,) if source == "external" else ()

with st.form(f"call_{source}_{selected_tool.get('name')}"):
    raw_values: dict[str, Any] = {}
    external_safety_confirmed = False
    if source == "external":
        external_safety_confirmed = st.checkbox(
            "Подтверждаю: во внешнем запросе нет данных пациента или персональных сведений",
            key=external_confirmation_key,
        )
    if not properties:
        raw_key = f"raw_{source}_{selected_tool.get('name')}"
        raw_json = st.text_area("Аргументы JSON", value="{}", height=160, key=raw_key)
        submitted = st.form_submit_button(
            "Вызвать MCP-инструмент",
            type="primary",
            on_click=submit_callback,
            args=submit_callback_args,
        )
    else:
        for name, prop in properties.items():
            if not isinstance(prop, dict):
                continue
            raw_values[name] = _widget_value(
                name, prop, name in required_fields, source, selected_name
            )
        submitted = st.form_submit_button(
            "Вызвать MCP-инструмент",
            type="primary",
            on_click=submit_callback,
            args=submit_callback_args,
        )

if submitted and source == "external":
    external_safety_confirmed = bool(st.session_state.pop("_mcp_external_confirmation_for_submit", False))

if (
    not submitted
    and last_call
    and last_call.get("source") == source
    and last_call.get("tool") == selected_tool.get("name")
):
    with st.expander("Последний результат", expanded=True):
        _render_result(
            last_call.get("result"),
            source=last_call.get("source", "stdio"),
            tool_name=last_call.get("tool"),
            article_abstracts=last_call.get("article_abstracts"),
            abstract_fetch_error=last_call.get("abstract_fetch_error"),
        )
        _render_trace(
            last_call.get("trace", []),
            last_call.get("cache_hit", False),
            trace_key=f"{source}_{selected_name}",
        )

if submitted:
    try:
        if not properties:
            arguments = json.loads(raw_json or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("Аргументы должны быть JSON-объектом.")
            defaults_applied: list[str] = []
        else:
            arguments, defaults_applied = sanitize_arguments(schema, raw_values)
        if source == "external" and not arguments:
            raise ValueError("Укажите параметры внешнего инструмента; не вводите данные пациента.")
        if source == "external" and not external_safety_confirmed:
            raise ValueError(
                "Перед внешним запросом подтвердите, что в нём нет данных пациента."
            )
        with st.spinner("MCP выполняет tools/call…"):
            call = call_tool_sync(source, selected_tool["name"], arguments, timeout_seconds=12.0)
        _fetch_pubmed_search_abstracts(call, source, selected_tool["name"])
        call["source"] = source
        call["tool"] = selected_tool["name"]
        call["arguments"] = arguments
        call["defaults_applied"] = defaults_applied
        st.session_state["mcp_last_call"] = call
        if defaults_applied:
            st.info("Применены defaults из схемы MCP: " + ", ".join(defaults_applied))
        st.success("Инструмент вызван по MCP-протоколу.")
        _render_result(
            call.get("result"),
            source=source,
            tool_name=selected_name,
            article_abstracts=call.get("article_abstracts"),
            abstract_fetch_error=call.get("abstract_fetch_error"),
        )
        _render_trace(
            call.get("trace", []),
            call.get("cache_hit", False),
            trace_key=f"{source}_{selected_name}",
        )
    except (ValueError, json.JSONDecodeError, MCPCallError) as exc:
        st.error(str(exc))
        error_trace = getattr(exc, "trace", [])
        if error_trace:
            _render_trace(error_trace)
    except Exception as exc:  # Keep a bad tool response from crashing the UI.
        st.error(f"Ошибка вызова MCP: {type(exc).__name__}: {exc}")
        error_trace = getattr(exc, "trace", [])
        if error_trace:
            _render_trace(error_trace)

with st.expander("Как это работает"):
    st.markdown(
        """
- Доступны три маршрута: локальный **stdio**, локальный **SSE** и внешний **PubMed MCP**.
- Формы строятся по JSON Schema, которую сервер присылает через MCP.
- Для проверки есть синтетические примеры и сброс полей; результат можно скачать в JSON.
- Инспектор показывает JSON-RPC запросы и ответы; исходный JSON результата остаётся доступен отдельно.
- Для PubMed интерфейс показывает русские названия и подсказки, а статьи — карточками со ссылками.
- Клинические калькуляторы остаются локальными. Внешнему MCP передаются только значения отдельной PubMed-формы.

Цвет результата помогает прочитать шкалу, но не заменяет оценку специалиста.
        """
    )
