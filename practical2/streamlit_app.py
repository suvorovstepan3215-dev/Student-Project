"""Streamlit host for stdio, local SSE, and external PubMed MCP clients."""

from __future__ import annotations

import json
import os
from typing import Any

import streamlit as st

from mcp_client import (
    DEFAULT_EXTERNAL_MCP_URL,
    EXTERNAL_ALLOWED_TOOLS,
    MCPCallError,
    call_tool_sync,
    discover_tools_sync,
    sanitize_arguments,
)

st.set_page_config(page_title="Клинические калькуляторы по MCP", layout="wide")

SOURCE_LABELS = {
    "stdio": "Локальный процесс (stdio)",
    "sse": "Локальный сервер (SSE)",
    "external": "PubMed (внешний MCP)",
}
SOURCE_HINTS = {
    "stdio": "Клиент запускает локальный процесс; сообщения идут через stdin/stdout.",
    "sse": "Подключение к локальному серверу на порту 8000. Его запускает start_demo.py.",
    "external": "Публичный поиск PubMed. Вводите только общую тему, без сведений о пациентах.",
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


def _field_key(source: str, tool_name: str, name: str) -> str:
    return f"{source}_{tool_name}_{name}"


def _empty_field_value(prop: dict[str, Any]) -> Any:
    default = prop.get("default")
    enum = prop.get("enum")
    if isinstance(enum, list) and enum:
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
        elif kind in {"integer", "number"} and any(
            part in field_name for part in ("max_results", "limit", "count")
        ):
            value = 5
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
            if name in properties:
                st.session_state[_field_key(source, tool_name, name)] = value
    st.session_state.pop("mcp_last_call", None)
    if source == "external":
        st.session_state[f"external_safety_confirm_{tool_name}"] = False


def _widget_value(name: str, prop: dict[str, Any], required: bool, source: str, tool_name: str) -> Any:
    label = prop.get("title") or name.replace("_", " ").capitalize()
    help_text = prop.get("description")
    if isinstance(prop.get("enum"), list) and prop["enum"]:
        choices = prop["enum"]
        default = prop.get("default")
        default_index = choices.index(default) if default in choices else None
        return st.selectbox(
            label,
            options=choices,
            index=default_index,
            format_func=lambda value: "— выберите —" if value is None else str(value),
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


def _render_result(payload: Any) -> None:
    _render_download(payload)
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


def _render_trace(events: list[dict[str, Any]], cache_hit: bool = False) -> None:
    with st.expander("Инспектор JSON-RPC MCP", expanded=True):
        if cache_hit:
            st.info("Результат из кэша: для этого повторного действия JSON-RPC запрос не отправлялся.")
        elif not events:
            st.info("Для этой операции нет сохранённых пакетов.")
        else:
            st.caption("JSON-RPC запросы и ответы для этой операции.")
            for index, event in enumerate(events, start=1):
                direction = event.get("direction", "MCP")
                st.markdown(f"**{index}. {direction}**")
                st.json(event.get("message", {}))


def _tool_options(source: str, discovered: dict[str, Any]) -> list[dict[str, Any]]:
    tools = discovered.get("tools", [])
    if source == "external":
        tools = [tool for tool in tools if tool.get("name") in EXTERNAL_ALLOWED_TOOLS]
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


st.title("Клинические калькуляторы")
st.caption("Практическая работа 2. Инструменты вызываются через MCP.")
st.warning("Учебный расчёт не заменяет клиническую оценку и не является диагнозом или назначением лечения.")

with st.sidebar:
    st.header("Источник MCP")
    source = st.selectbox(
        "Источник инструментов",
        options=list(SOURCE_LABELS),
        format_func=lambda key: SOURCE_LABELS[key],
        key="mcp_source",
    )
    st.caption(SOURCE_HINTS[source])
    if source == "sse":
        st.code("python -m clinictools_mcp.server --transport sse", language="bash")
    elif source == "external":
        external_url = os.environ.get("PUBMED_MCP_URL", DEFAULT_EXTERNAL_MCP_URL)
        st.caption("Endpoint задаётся только на сервере:")
        st.code(external_url, language="text")
        st.link_button("Карточка сервера в Glama", "https://glama.ai/mcp/servers/debra8888/pubmed-mcp-server")
    refresh = st.button("Обновить список MCP-инструментов", use_container_width=True)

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
    st.info("PubMed получает только ваш поисковый запрос. Не вводите имена и сведения о пациентах.")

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
    title = tool.get("title") or tool.get("name", "tool")
    return f"{title} · {tool.get('name', '')}"

selected_tool = st.selectbox("Выберите MCP-инструмент", filtered_tools, format_func=_tool_label)
schema = _schema_of(selected_tool)
properties = schema.get("properties") or {}
required_fields = set(schema.get("required") or [])
st.markdown(f"### {selected_tool.get('title') or selected_tool.get('name')}")
if selected_tool.get("description"):
    st.write(selected_tool["description"])

selected_name = selected_tool.get("name", "tool")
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
            "Подтверждаю: это общий научный запрос без данных пациента или персональных сведений",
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
    with st.expander("Последний результат", expanded=False):
        _render_result(last_call.get("result"))
        _render_trace(last_call.get("trace", []), last_call.get("cache_hit", False))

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
            raise ValueError(
                "Для поиска задайте общую тему, например название шкалы; не вводите данные пациента."
            )
        if source == "external" and not external_safety_confirmed:
            raise ValueError(
                "Перед внешним запросом подтвердите, что в нём нет данных пациента."
            )
        with st.spinner("MCP выполняет tools/call…"):
            call = call_tool_sync(source, selected_tool["name"], arguments, timeout_seconds=12.0)
        call["source"] = source
        call["tool"] = selected_tool["name"]
        call["arguments"] = arguments
        call["defaults_applied"] = defaults_applied
        st.session_state["mcp_last_call"] = call
        if defaults_applied:
            st.info("Применены defaults из схемы MCP: " + ", ".join(defaults_applied))
        st.success("Инструмент вызван по MCP-протоколу.")
        _render_result(call.get("result"))
        _render_trace(call.get("trace", []), call.get("cache_hit", False))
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
- Инспектор показывает JSON-RPC запросы и ответы.
- Расчёты остаются локальными. В PubMed отправляется только отдельный поисковый запрос.

Цвет результата помогает прочитать шкалу, но не заменяет оценку специалиста.
        """
    )
