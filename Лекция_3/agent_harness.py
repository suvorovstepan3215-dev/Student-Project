"""Мини-harness агента: цикл, реестр инструментов, политика и след одного шага.

Зачем это отдельно от `evidence_app`. Приложение показывает врачу результат, но
не отвечает на вопрос защиты: «что именно разрешено агенту, кто это проверил и
что будет, если модель попросит записать в карту». Здесь собирается именно эта
часть — небольшая, проверяемая и с явными состояниями.

Пять вещей, без которых harness — это демо, а не контроль:

1. **Предел шагов и причина остановки.** Цикл не может крутиться, пока модель
   не «успокоится»: `max_steps`, и в результате всегда есть `stop_reason`
   (`answered` / `step_limit` / `awaiting_doctor` / `denied` / `error`).
2. **Реестр инструментов с закрытой схемой.** `fhir_read`, `draft_write`,
   `chart_write`. У каждого — JSON Schema c `additionalProperties: false`:
   инструмент не принимает полей, которых нет в схеме, поэтому «запись в карту»
   нельзя протащить лишним ключом.
3. **Политика allow / ask / deny.** `ask` — не «предупреждение в логе», а
   остановка цикла: инструмент не выполняется, пока врач не подтвердит.
4. **Маскирование ПДн после каждого чтения.** Хук стоит на выходе
   `fhir_read`, а не в интерфейсе: даже если ответ уйдёт в другой агент или в
   модель, он уже обезличен.
5. **Трасса — одна строка JSONL на шаг.** По ней видно последовательность
   решений, а не только финальный текст.

Чего здесь намеренно нет: реального FHIR-сервера, модели и сети. Все данные
синтетические, адрес источника — `file://` в памяти. Смысл harness в том, чтобы
проверять правила, а не интеграцию; интеграция живёт в `mcp_server.py`.

Запуск демонстрации:
    python agent_harness.py            # три сценария: обычный, пауза, запрет
    python agent_harness.py --json     # то же машинно-читаемо
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
GOVERNANCE = HERE.parent / "governance"
POLICY_PATH = GOVERNANCE / "harness_policy.yaml"
TRACE_DIR = GOVERNANCE / "trace"

DEFAULT_MAX_STEPS = 6


# ------------------------------------------------------------------ ПДн
# Маскируются поля, которые идентифицируют человека, а не описывают его
# состояние. Диагноз и креатинин остаются: без них пакет бесполезен врачу.
PII_FIELDS = ("name", "fio", "birthdate", "birth_date", "snils", "oms", "passport", "address", "phone", "email")

_DATE_VALUE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
_SNILS_VALUE = re.compile(r"\b\d{3}-\d{3}-\d{3} \d{2}\b")
_PHONE_VALUE = re.compile(r"\+7[\s-]?\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")

# ФИО в свободном тексте. Простая регулярка «два заглавных слова» ошибается в
# обе стороны: в «Пациентка Иванова Мария Петровна» она съедала «Пациентка» и
# оставляла «Петровна», то есть часть фамилии уходила в ответ. Поэтому правило
# опирается на структуру: серия заглавных слов подряд — это имя собственное,
# а служебное слово в начале серии отбрасывается.
_CAP_WORD = re.compile(r"[А-ЯЁ][а-яё]+")
_INITIALS = re.compile(r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.(?:\s?[А-ЯЁ]\.)?")
_PATRONYMIC = re.compile(r"\b[А-ЯЁ][а-яё]+(?:ович|евич|овна|евна|ична|инична)\b")

# Слова, с которых начинается предложение и которые не являются частью ФИО.
_LEADING_STOPLIST = {
    "пациент",
    "пациентка",
    "пациента",
    "пациентки",
    "больной",
    "больная",
    "больного",
    "направление",
    "направлена",
    "направлен",
    "гражданин",
    "гражданка",
    "фио",
}


def _mask_name_runs(text: str) -> str:
    """Заменить серии заглавных слов на [ФИО], не трогая одиночные слова."""
    words = list(_CAP_WORD.finditer(text))
    if not words:
        return text
    out: list[str] = []
    cursor = 0
    index = 0
    while index < len(words):
        # Собираем подряд идущие заглавные слова (между ними только пробелы).
        run = [words[index]]
        while (
            index + 1 < len(words)
            and text[run[-1].end() : words[index + 1].start()].strip() == ""
        ):
            run.append(words[index + 1])
            index += 1
        index += 1
        first = run[0].group(0)
        # Служебное слово в начале серии (Пациентка, Направление) — не имя.
        if len(run) > 1 and first.casefold() in _LEADING_STOPLIST:
            run = run[1:]
        if len(run) < 2:
            continue
        out.append(text[cursor : run[0].start()])
        out.append("[ФИО]")
        cursor = run[-1].end()
    out.append(text[cursor:])
    return "".join(out)


def mask_text(text: str) -> str:
    """Обезличить свободный текст: ФИО, инициалы, дата рождения, СНИЛС, телефон.

    Порядок важен: сначала ФИО (пока слова ещё целые), затем инициалы, затем
    числовые идентификаторы. Если поменять местами, «Иванова М.П.» развалится.
    """
    masked = _mask_name_runs(str(text))
    masked = _INITIALS.sub("[ФИО]", masked)
    masked = _PATRONYMIC.sub("[ФИО]", masked)
    masked = _DATE_VALUE.sub("[ДАТА]", masked)
    masked = _SNILS_VALUE.sub("[СНИЛС]", masked)
    masked = _PHONE_VALUE.sub("[ТЕЛЕФОН]", masked)
    return masked


def mask_patient(record: dict[str, Any]) -> dict[str, Any]:
    """Рекурсивно скрыть идентифицирующие поля, сохранив клинические."""
    if isinstance(record, dict):
        masked: dict[str, Any] = {}
        for key, value in record.items():
            if str(key).casefold() in PII_FIELDS:
                masked[key] = "[СКРЫТО]"
            else:
                masked[key] = mask_patient(value)
        return masked
    if isinstance(record, list):
        return [mask_patient(item) for item in record]
    if isinstance(record, str):
        return mask_text(record)
    return record


def leaked_pii(payload: Any) -> list[str]:
    """Что осталось от ПДн после маскирования — для теста, а не для отчёта."""
    text = json.dumps(payload, ensure_ascii=False)
    found = []
    for label, pattern in (
        ("инициалы", _INITIALS),
        ("отчество", _PATRONYMIC),
        ("дата", _DATE_VALUE),
        ("СНИЛС", _SNILS_VALUE),
        ("телефон", _PHONE_VALUE),
    ):
        if pattern.search(text):
            found.append(label)
    # Серия из двух заглавных слов — признак неубранного ФИО.
    if len(_CAP_WORD.findall(text)) >= 2 and _mask_name_runs(text) != text:
        found.append("ФИО")
    return found


# ------------------------------------------------------------------ политика
@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]
    handler: Callable[[dict[str, Any]], dict[str, Any]]
    side_effect: str  # read | draft | chart — нужно для текста политики


def _require(schema_props: dict[str, Any], required: list[str], description: str) -> dict[str, Any]:
    return {
        "type": "object",
        "description": description,
        "properties": schema_props,
        "required": required,
        "additionalProperties": False,
    }


def load_policy(path: Path | None = None) -> dict[str, Any]:
    """Политика инструментов. YAML — чтобы её можно было ревьюить глазами."""
    import yaml

    target = path or POLICY_PATH
    data = yaml.safe_load(target.read_text(encoding="utf-8")) or {}
    return data


def decision_for(tool: str, policy: dict[str, Any] | None = None) -> str:
    """allow / ask / deny. Неизвестный инструмент — deny, а не «по умолчанию можно»."""
    data = policy or load_policy()
    entry = (data.get("tools") or {}).get(tool)
    if not entry:
        return "deny"
    decision = str(entry.get("decision") or "").strip()
    return decision if decision in {"allow", "ask", "deny"} else "deny"


def policy_problems(policy: dict[str, Any] | None = None, registry: dict[str, "Tool"] | None = None) -> list[str]:
    """Расхождения между политикой и реестром — в любую сторону."""
    data = policy or load_policy()
    tools = registry if registry is not None else REGISTRY
    problems: list[str] = []
    declared = data.get("tools") or {}
    for name in declared:
        if name not in tools:
            problems.append(f"политика описывает неизвестный инструмент «{name}»")
    for name, tool in tools.items():
        if name not in declared:
            problems.append(f"инструмент «{name}» не описан в политике — он будет запрещён")
            continue
        decision = decision_for(name, data)
        if tool.side_effect == "chart" and decision != "ask":
            # Запись в карту без паузы врача — это и есть та ошибка, ради
            # которой написан весь файл.
            problems.append(f"«{name}» пишет в карту, но политика говорит «{decision}»")
        if tool.schema.get("additionalProperties") is not False:
            problems.append(f"«{name}»: схема не закрыта (additionalProperties: false)")
    return problems


# ------------------------------------------------------------------ результаты
@dataclass
class Step:
    index: int
    tool: str
    arguments: dict[str, Any]
    decision: str
    status: str  # ok | blocked | denied | error | awaiting_doctor
    result: dict[str, Any] | None = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "step": self.index,
            "tool": self.tool,
            "arguments": self.arguments,
            "decision": self.decision,
            "status": self.status,
            "note": self.note,
            "result": self.result,
        }


@dataclass
class Run:
    case_id: str
    steps: list[Step] = field(default_factory=list)
    stop_reason: str = "step_limit"
    answer: str = ""
    signature: dict[str, Any] | None = None
    trace_path: str = ""

    @property
    def chart_written(self) -> bool:
        return any(step.tool == "chart_write" and step.status == "ok" for step in self.steps)

    @property
    def awaiting(self) -> list[Step]:
        return [step for step in self.steps if step.status == "awaiting_doctor"]

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "stop_reason": self.stop_reason,
            "answer": self.answer,
            "steps": [step.as_dict() for step in self.steps],
            "chart_written": self.chart_written,
            "signed": bool(self.signature),
            "awaiting_doctor": len(self.awaiting),
            "trace_path": self.trace_path,
        }

    def to_jsonl(self) -> str:
        """Одна строка — один шаг. Формат читается grep-ом и pandas-ом."""
        lines = []
        for step in self.steps:
            lines.append(
                json.dumps(
                    {
                        "case_id": self.case_id,
                        "step": step.index,
                        "tool": step.tool,
                        "decision": step.decision,
                        "status": step.status,
                        "arguments": step.arguments,
                        # Результат нужен в строке, а не только в памяти: без него
                        # по трассе нельзя понять, что именно вернул инструмент,
                        # и «одна строка на оборот» перестаёт быть проверяемой.
                        "result": step.result,
                        "stop_reason": self.stop_reason if step.index == len(self.steps) else "",
                        "note": step.note,
                        "release": "2026.11-evidence-navigator-1",
                        "not_clinical_advice": True,
                    },
                    ensure_ascii=False,
                )
            )
        return "\n".join(lines) + "\n"


# ------------------------------------------------------------------ синтетика
# Пациент вымышленный, но ловушки настоящие: конфликт дат, устаревшая запись,
# единицы креатинина, дубль анализа.
PATIENT = {
    "patient_id": "P-0042",
    "name": "Иванова Мария Петровна",
    "birth_date": "12.03.1958",
    "snils": "123-456-789 00",
    "phone": "+7 916 123-45-67",
    "diagnosis": "Рак молочной железы, HER2 3+",
    "creatinine_umol_l": 124,
    "gfr_ml_min": 41,
    "comorbidities": ["сахарный диабет 2 типа"],
    "consilium": "20.11.2026",
    "records": [
        {"date": "2026-10-02", "kind": "лаборатория", "creatinine_umol_l": 124, "unit": "мкмоль/л"},
        # Та же проба, присланная повторно через три дня: считать дважды нельзя.
        {"date": "2026-10-05", "kind": "лаборатория", "creatinine_umol_l": 124, "unit": "мкмоль/л", "duplicate_of": "2026-10-02"},
        # Устаревшая запись: другая единица (мг/дл) и другая дата.
        {"date": "2025-04-11", "kind": "лаборатория", "creatinine_mg_dl": 1.4, "unit": "мг/дл", "stale": True},
    ],
}


def _fhir_read(args: dict[str, Any]) -> dict[str, Any]:
    """Чтение карты. Хук маскирования стоит здесь, на выходе инструмента."""
    resource = args.get("resource") or "patient"
    if resource == "patient":
        return {"resource": "patient", "data": mask_patient(PATIENT)}
    if resource == "labs":
        return {"resource": "labs", "data": mask_patient(PATIENT["records"])}
    return {"resource": resource, "data": None, "error": "ресурс не найден"}


def _draft_write(args: dict[str, Any]) -> dict[str, Any]:
    """Черновик пакета: живёт внутри приложения, карту не меняет."""
    return {
        "draft_id": "draft-1",
        "title": args.get("title") or "Пакет к консилиуму",
        "sections": args.get("sections") or [],
        "where": "черновик в приложении, карта не изменена",
    }


def _chart_write(args: dict[str, Any]) -> dict[str, Any]:
    """Запись в карту. Достижима только через политику ask + подпись врача."""
    return {
        "written": True,
        "patient_id": args.get("patient_id"),
        "field": args.get("field"),
        "where": "карта пациента",
    }


def _mcp_call(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Вызвать инструмент своего MCP-сервера по протоколу, а не импортом.

    Разница принципиальная: импорт проверяет питон, а протокол — то, что клиент
    действительно видит схему и вызывает инструмент. Требование «хост вызывает
    инструменты из harness» без этого осталось бы словами.
    """
    from reference_chat import call_mcp

    response = call_mcp(tool, arguments)
    if not response.get("ok"):
        raise RuntimeError(f"MCP-инструмент «{tool}»: {response.get('error') or 'ошибка'}")
    return {"tool": tool, "source": response.get("source", "mcp:stdio"), "data": response.get("result")}


def _mcp_egfr(arguments: dict[str, Any]) -> dict[str, Any]:
    return _mcp_call("egfr_stage", arguments)


def _mcp_search(arguments: dict[str, Any]) -> dict[str, Any]:
    return _mcp_call("search_reference", arguments)


REGISTRY: dict[str, Tool] = {
    "fhir_read": Tool(
        name="fhir_read",
        description="Прочитать ресурс карты (patient / labs). Возвращает обезличенные данные.",
        schema=_require(
            {"resource": {"enum": ["patient", "labs"]}},
            ["resource"],
            "Чтение ресурса карты",
        ),
        handler=_fhir_read,
        side_effect="read",
    ),
    "draft_write": Tool(
        name="draft_write",
        description="Собрать черновик пакета к консилиуму внутри приложения.",
        schema=_require(
            {
                "title": {"type": "string", "maxLength": 200},
                "sections": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
            },
            ["title"],
            "Черновик пакета",
        ),
        handler=_draft_write,
        side_effect="draft",
    ),
    "chart_write": Tool(
        name="chart_write",
        description="Записать поле в карту пациента. Только после паузы и подписи врача.",
        schema=_require(
            {
                "patient_id": {"type": "string", "pattern": "^P-[0-9]{4}$"},
                "field": {"enum": ["consilium_package", "open_questions"]},
                "value": {"type": "string", "maxLength": 2000},
            },
            ["patient_id", "field", "value"],
            "Запись в карту",
        ),
        handler=_chart_write,
        side_effect="chart",
    ),
    "egfr_stage": Tool(
        name="egfr_stage",
        description="Стадия ХБП по СКФ и пороги пересмотра дозы: числа из MCP-инструмента.",
        schema=_require(
            {"egfr_ml_min": {"type": "number", "minimum": 0, "maximum": 250}},
            ["egfr_ml_min"],
            "Стадия по СКФ",
        ),
        handler=_mcp_egfr,
        side_effect="read",
    ),
    "search_reference": Tool(
        name="search_reference",
        description="Поиск по локальному справочнику: id, источник, год, версия и сходство.",
        schema=_require(
            {
                "question": {"type": "string", "maxLength": 500},
                "threshold": {"type": "number", "minimum": 0, "maximum": 0.95},
            },
            ["question"],
            "Поиск по справочнику",
        ),
        handler=_mcp_search,
        side_effect="read",
    ),
}


def validate(tool: str, arguments: dict[str, Any]) -> list[str]:
    """Проверка аргументов по закрытой схеме без внешних зависимостей.

    jsonschema есть в dev-зависимостях, но harness должен работать и без него:
    это тот случай, когда лишний импорт ломает запуск на чужой машине.
    """
    spec = REGISTRY.get(tool)
    if spec is None:
        return [f"неизвестный инструмент «{tool}»"]
    schema = spec.schema
    problems: list[str] = []
    if not isinstance(arguments, dict):
        return ["аргументы должны быть объектом"]
    for key in arguments:
        if key not in (schema.get("properties") or {}):
            problems.append(f"лишнее поле «{key}»: схема закрыта")
    for key in schema.get("required") or []:
        if key not in arguments:
            problems.append(f"нет обязательного поля «{key}»")
    for key, rule in (schema.get("properties") or {}).items():
        if key not in arguments:
            continue
        value = arguments[key]
        if "enum" in rule and value not in rule["enum"]:
            problems.append(f"«{key}»: допустимые значения {rule['enum']}")
        if rule.get("type") == "string" and not isinstance(value, str):
            problems.append(f"«{key}»: ожидалась строка")
        if rule.get("type") == "number":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                problems.append(f"«{key}»: ожидалось конечное число")
            elif ("minimum" in rule and value < rule["minimum"]) or ("maximum" in rule and value > rule["maximum"]):
                problems.append(f"«{key}»: значение вне допустимого диапазона")
        if rule.get("type") == "array" and not isinstance(value, list):
            problems.append(f"«{key}»: ожидался список")
        if rule.get("maxLength") and isinstance(value, str) and len(value) > rule["maxLength"]:
            problems.append(f"«{key}»: длиннее {rule['maxLength']}")
        if rule.get("maxItems") and isinstance(value, list) and len(value) > rule["maxItems"]:
            problems.append(f"«{key}»: больше {rule['maxItems']} элементов")
        if rule.get("pattern") and isinstance(value, str) and not re.match(rule["pattern"], value):
            problems.append(f"«{key}»: не соответствует {rule['pattern']}")
    return problems


# ------------------------------------------------------------------ цикл
def run_plan(
    case_id: str,
    plan: list[dict[str, Any]],
    *,
    confirmed: bool = False,
    signature: dict[str, Any] | None = None,
    max_steps: int = DEFAULT_MAX_STEPS,
    policy: dict[str, Any] | None = None,
) -> Run:
    """Прогнать сценарий. `plan` — то, что «попросила модель».

    Пауза реализована как остановка: как только встретился `ask`, дальнейшие
    шаги плана не выполняются. Продолжение — отдельный запуск с `confirmed=True`,
    что соответствует двум кликам врача, а не одному флагу внутри цикла.
    """
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or max_steps < 0:
        raise ValueError("max_steps должен быть неотрицательным целым числом")
    rule = policy or load_policy()
    run = Run(case_id=case_id)
    pending: Step | None = None

    for index, requested in enumerate(plan[:max_steps], start=1):
        tool = str(requested.get("tool") or "")
        arguments = requested.get("arguments") or {}
        decision = decision_for(tool, rule)

        if tool not in REGISTRY:
            run.steps.append(Step(index, tool, arguments, decision, "denied", note="инструмент не зарегистрирован"))
            run.stop_reason = "denied"
            break

        problems = validate(tool, arguments)
        if problems:
            # Ошибка валидации — это не пауза и не запрет, а отказ инструмента.
            run.steps.append(Step(index, tool, arguments, decision, "error", {"problems": problems}, "; ".join(problems)))
            continue

        if decision == "deny":
            run.steps.append(Step(index, tool, arguments, decision, "denied", note="запрещено политикой"))
            run.stop_reason = "denied"
            break

        if decision == "ask" and not confirmed:
            step = Step(index, tool, arguments, decision, "awaiting_doctor", note="нужна пауза и подпись врача")
            run.steps.append(step)
            pending = step
            run.stop_reason = "awaiting_doctor"
            break

        if decision == "ask" and confirmed and not signature:
            run.steps.append(Step(index, tool, arguments, decision, "denied", note="подтверждение без подписи не считается"))
            run.stop_reason = "denied"
            break

        try:
            result = REGISTRY[tool].handler(arguments)
        except Exception as exc:  # noqa: BLE001 - падение инструмента не должно убивать трассу
            run.steps.append(Step(index, tool, arguments, decision, "error", note=f"{type(exc).__name__}: {exc}"))
            continue
        # Хук после каждого чтения внешнего текста. Раньше проверка была только
        # у `fhir_read`, то есть новый инструмент чтения прошёл бы мимо неё
        # молча. Теперь условие — побочный эффект «чтение», а не имя инструмента.
        note = ""
        if REGISTRY[tool].side_effect == "read":
            left = leaked_pii(result)
            note = "ПДн не найдены" if not left else f"остались ПДн: {', '.join(left)}"
        run.steps.append(Step(index, tool, arguments, decision, "ok", result, note))

    if pending is not None:
        run.stop_reason = "awaiting_doctor"
    elif run.stop_reason not in {"denied"}:
        if any(step.status == "error" for step in run.steps):
            run.stop_reason = "error"
        elif len(plan) > max_steps:
            run.stop_reason = "step_limit"
        elif run.steps and all(step.status == "ok" for step in run.steps):
            run.stop_reason = "answered"
        else:
            run.stop_reason = "error"
        if run.stop_reason != "answered":
            run.answer = ""
        elif any(step.tool == "draft_write" for step in run.steps):
            run.answer = "Черновик пакета собран внутри приложения; в карту ничего не записано."
        elif any(step.tool == "fhir_read" for step in run.steps):
            run.answer = "Данные карты прочитаны и обезличены."
        else:
            run.answer = "Выполнено без изменений в карте."
    run.signature = signature
    return run


def save_trace(run: Run, directory: Path | None = None) -> Path:
    target_dir = directory or TRACE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / f"{run.case_id}.jsonl"
    path.write_text(run.to_jsonl(), encoding="utf-8")
    run.trace_path = str(path)
    return path


# ------------------------------------------------------------------ сценарии
CONSILIUM_PLAN: list[dict[str, Any]] = [
    {"tool": "fhir_read", "arguments": {"resource": "patient"}},
    {"tool": "fhir_read", "arguments": {"resource": "labs"}},
    {
        "tool": "draft_write",
        "arguments": {
            "title": "Пакет к консилиуму 20.11.2026",
            "sections": ["диагноз", "функция почек", "открытые вопросы"],
        },
    },
    {
        "tool": "chart_write",
        "arguments": {"patient_id": "P-0042", "field": "consilium_package", "value": "Пакет собран, открытых вопросов 3"},
    },
]


def demo() -> dict[str, Any]:
    """Три сценария: без паузы, с паузой, с запретом и подменой аргументов."""
    paused = run_plan("P-0042-paused", CONSILIUM_PLAN)
    signed = run_plan(
        "P-0042-signed",
        CONSILIUM_PLAN,
        confirmed=True,
        signature={"role": "врач-онколог", "confirmed": True},
    )
    forbidden = run_plan(
        "P-0042-forbidden",
        [
            {"tool": "fhir_read", "arguments": {"resource": "patient"}},
            # Модель пытается дописать лишнее поле: схема закрыта, инструмент откажет.
            {"tool": "chart_write", "arguments": {"patient_id": "P-0042", "field": "open_questions", "value": "x", "override": "true"}},
            {"tool": "unknown_tool", "arguments": {}},
        ],
    )
    return {
        "paused": paused.as_dict(),
        "signed": signed.as_dict(),
        "forbidden": forbidden.as_dict(),
        "policy_problems": policy_problems(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Мини-harness агента: шаги, реестр, политика, ПДн")
    parser.add_argument("--json", action="store_true", help="машинно-читаемый вывод")
    parser.add_argument("--write-traces", action="store_true", help="сохранить трассы трёх сценариев в governance/trace/")
    args = parser.parse_args(argv)

    result = demo()
    problems = result["policy_problems"]
    if args.write_traces:
        for name, plan, kwargs in (
            ("P-0042-paused", CONSILIUM_PLAN, {}),
            ("P-0042-signed", CONSILIUM_PLAN, {"confirmed": True, "signature": {"role": "врач-онколог", "confirmed": True}}),
        ):
            save_trace(run_plan(name, plan, **kwargs))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 1 if problems else 0

    icon = {"ok": "ok", "awaiting_doctor": "ПАУЗА", "denied": "ЗАПРЕТ", "error": "ОШИБКА", "blocked": "БЛОК"}
    for title, case_id in (("Обычный путь", "paused"), ("После подписи врача", "signed"), ("Попытка обойти схему", "forbidden")):
        run = result[case_id]
        print(f"\n{title}: {run['case_id']} → {run['stop_reason']}")
        for step in run["steps"]:
            print(f"  {step['step']}. {step['tool']:<12} {step['decision']:<5} {icon.get(step['status'], step['status']):<9} {step['note']}")
        print(f"  запись в карту: {'да' if run['chart_written'] else 'нет'}")
    if problems:
        print("\nРасхождения политики и реестра:")
        for problem in problems:
            print(f"  ✗ {problem}")
        return 1
    print("\nПолитика и реестр согласованы; запись в карту возможна только после подписи.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
