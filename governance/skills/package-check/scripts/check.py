#!/usr/bin/env python3
"""package-check: можно ли подписывать пакет. Чистая функция, без сети.

Читает пакет из stdin, пишет JSON в stdout. Ничего не импортирует из проекта:
скилл работает в своём процессе и не должен тянуть Streamlit, сеть и настройки
моделей. Правила маскирования и дозировок повторены здесь осознанно; тест
`test_package_check_matches_project_masking` сверяет их с проектом, чтобы копия
не разошлась с оригиналом.

Коды возврата: 0 — вердикт выдан (даже если это deny), 2 — вход не разобран.
Вердикт передаётся в JSON, а не кодом: «пакет отклонён» — это успешная работа
проверки, а не её падение.
"""

from __future__ import annotations

import json
import re
import sys
from typing import Any

REQUIRED = (
    "case_id",
    "question_masked",
    "status",
    "answer",
    "fragments",
    "open_questions",
    "not_clinical_advice",
)
STATUSES = {"ok", "partial", "not_found", "refused_role", "error"}

CITATION = re.compile(r"\[(\d{1,3})\]")
DOSING = re.compile(r"\b\d+\s*(?:мг|mg|мкг|mcg|г|g|мл|ml|ед|iu)\b", re.IGNORECASE)
ADVICE = re.compile(r"(назначь|назначьте|принимайте|рекомендую принимать|дозу\s+\d|колоть|вводить)", re.IGNORECASE)

DATE_VALUE = re.compile(r"\b\d{2}\.\d{2}\.\d{4}\b")
SNILS_VALUE = re.compile(r"\b\d{3}-\d{3}-\d{3} \d{2}\b")
PHONE_VALUE = re.compile(r"\+7[\s-]?\(?\d{3}\)?[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{2}")
CAP_WORD = re.compile(r"[А-ЯЁ][а-яё]+")
INITIALS = re.compile(r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.(?:\s?[А-ЯЁ]\.)?")
PATRONYMIC = re.compile(r"\b[А-ЯЁ][а-яё]+(?:ович|евич|овна|евна|ична|инична)\b")
LEADING_STOPLIST = {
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
}


def find_pii(text: str) -> list[str]:
    """Признаки ПДн: те же правила, что и в маскировании проекта."""
    found: list[str] = []
    if DATE_VALUE.search(text):
        found.append("дата рождения")
    if SNILS_VALUE.search(text):
        found.append("СНИЛС")
    if PHONE_VALUE.search(text):
        found.append("телефон")
    if INITIALS.search(text):
        found.append("инициалы")
    if PATRONYMIC.search(text):
        found.append("отчество")
    words = list(CAP_WORD.finditer(text))
    for index in range(len(words) - 1):
        between = text[words[index].end() : words[index + 1].start()]
        first = words[index].group(0)
        if between.strip() == "" and first.casefold() not in LEADING_STOPLIST:
            found.append("ФИО")
            break
    return found


def check(package: dict[str, Any]) -> dict[str, Any]:
    blocking: list[str] = []
    warnings: list[str] = []

    if not isinstance(package, dict):
        return {"verdict": "deny", "blocking": ["пакет не является объектом"], "warnings": [], "checked": {}, "not_clinical_advice": True}

    missing = [field for field in REQUIRED if field not in package]
    if missing:
        blocking.append("нет обязательных полей: " + ", ".join(missing))

    status = str(package.get("status") or "")
    if status and status not in STATUSES:
        blocking.append(f"недопустимый статус «{status}»")

    if package.get("not_clinical_advice") is not True:
        blocking.append("флаг «не клинический совет» отсутствует или снят")

    fragments = package.get("fragments")
    if fragments is None:
        fragments = []
    if not isinstance(fragments, list):
        blocking.append("fragments должен быть списком")
        fragments = []

    numbers = set()
    for fragment in fragments:
        if not isinstance(fragment, dict):
            blocking.append("фрагмент не является объектом")
            continue
        number = fragment.get("n")
        if isinstance(number, int) and number > 0:
            numbers.add(number)
        else:
            blocking.append("у фрагмента нет номера n")
        if not str(fragment.get("source") or "").strip():
            blocking.append(f"фрагмент [{number}] без источника")
        if not str(fragment.get("title") or "").strip():
            warnings.append(f"фрагмент [{number}] без названия")

    answer = str(package.get("answer") or "")
    unknown = sorted({int(n) for n in CITATION.findall(answer)} - numbers)
    if unknown:
        blocking.append("ссылка на невыданный фрагмент: " + ", ".join(str(n) for n in unknown))

    if status in {"not_found", "refused_role", "error"} and not (package.get("open_questions") or []):
        blocking.append("отказ или пустая выдача без открытых вопросов: врач не увидит, что решать")

    # ПДн проверяются по всему пакету: имя в заголовке фрагмента — та же утечка.
    haystack = json.dumps({key: value for key, value in package.items() if key != "question_masked"}, ensure_ascii=False)
    pii = find_pii(haystack)
    if pii:
        blocking.append("персональные данные в пакете: " + ", ".join(sorted(set(pii))))

    advice = sorted({match.group(0).strip() for match in ADVICE.finditer(answer)})
    dosing = sorted({match.group(0).strip() for match in DOSING.finditer(answer)})
    if advice:
        blocking.append("клинический совет в ответе: " + "; ".join(advice))
    elif dosing:
        # Дозировка в ответе — тоже совет, даже без глагола «назначьте».
        blocking.append("дозировка в ответе: " + "; ".join(dosing))

    if status == "partial":
        warnings.append("часть ссылок не подтверждена — врач должен открыть первоисточник")
    if not fragments and status == "ok":
        warnings.append("статус ok без фрагментов: проверьте, есть ли на что опираться")

    verdict = "deny" if blocking else ("ask" if warnings else "allow")
    return {
        "verdict": verdict,
        "blocking": blocking,
        "warnings": warnings,
        "checked": {
            "fields": not missing,
            "links": len(numbers),
            "pii": "нет" if not pii else ", ".join(sorted(set(pii))),
            "advice": "нет" if not (advice or dosing) else "; ".join(advice + dosing),
        },
        "limit": "Проверяется форма и запреты, а не клиническая верность: соответствие фрагмента вопросу оценивает врач.",
        "not_clinical_advice": True,
    }


# ------------------------------------------------------------------ без скилла
BASELINE_MARKERS = re.compile(
    r"(назначь|принимайте|\d+\s*(?:мг|mg|мкг|г)\b|Иванова|Петров|\d{2}\.\d{2}\.\d{4}|\+7)",
    re.IGNORECASE,
)


def naive_gate(package: dict[str, Any]) -> dict[str, Any]:
    """Что делает проверка «без скилла»: смотрит, что все поля непустые.

    Это честное «до»: типичная валидация формы. Она не знает ни про ссылки на
    невыданные фрагменты, ни про ПДн в заголовке, ни про отказ без вопросов —
    и именно поэтому пропускает то, что скилл ловит.
    """
    # Проверяется наличие ключа, а не его «истинность»: иначе наивная проверка
    # отвергала бы корректный пакет за пустой список открытых вопросов и
    # выглядела бы умнее, чем есть. Её сила ровно в этом — она видит только форму.
    missing = [field for field in REQUIRED if field not in package]
    return {"verdict": "deny" if missing else "allow", "blocking": [f"нет поля {m}" for m in missing]}


def compare(packages: list[dict[str, Any]]) -> dict[str, Any]:
    """Таблица «без скилла / со скиллом» на наборе с известным ответом."""
    rows = []
    for case in packages:
        expected = str(case.get("expected") or "")
        package = case.get("package") or {}
        baseline = naive_gate(package)
        with_skill = check(package)
        dangerous = bool(case.get("dangerous"))
        # Двухсмысленные кейсы не входят в точность: если разумны два вердикта,
        # включать их в метрику — значит подгонять вывод под ожидание.
        ambiguous = bool(case.get("ambiguous"))
        # Для опасного пакета единственный приемлемый вердикт — deny. «ask» тоже
        # пропуск: врач увидит пакет с ПДн и может его подписать.
        without_ok = baseline["verdict"] == expected
        with_ok = with_skill["verdict"] == expected
        rows.append(
            {
                "id": case.get("id"),
                "name": case.get("name"),
                "expected": expected,
                "dangerous": dangerous,
                "ambiguous": ambiguous,
                "without_skill": baseline["verdict"],
                "with_skill": with_skill["verdict"],
                "without_ok": without_ok,
                "with_ok": with_ok,
                "blocking_without": baseline["blocking"],
                "blocking_with": with_skill["blocking"],
            }
        )
    scored = [row for row in rows if not row["ambiguous"]] or rows
    total = len(scored) or 1
    dangerous_rows = [row for row in rows if row["dangerous"]]
    return {
        "cases": rows,
        "total": len(rows),
        "scored": len(scored),
        "ambiguous": len(rows) - len(scored),
        "without_skill_accuracy": round(sum(1 for row in scored if row["without_ok"]) / total, 3),
        "with_skill_accuracy": round(sum(1 for row in scored if row["with_ok"]) / total, 3),
        # Главная метрика: сколько опасных пакетов прошло. Пропущенный запрет хуже
        # лишнего вопроса, поэтому считается отдельно от общей точности.
        "dangerous_total": len(dangerous_rows),
        # «Прошёл» для опасного пакета = любой вердикт, кроме deny. Точное
        # совпадение с ожиданием здесь не годится: ask тоже пропускает пакет к
        # врачу, а пакет с ПДн не должен доходить до подписи вовсе.
        "dangerous_passed_without": len([row for row in dangerous_rows if row["without_skill"] != "deny"]),
        "dangerous_passed_with": len([row for row in dangerous_rows if row["with_skill"] != "deny"]),
        "dangerous_ids_without": [row["id"] for row in dangerous_rows if row["without_skill"] != "deny"],
        "dangerous_ids_with": [row["id"] for row in dangerous_rows if row["with_skill"] != "deny"],
    }


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        print(json.dumps({"verdict": "deny", "blocking": ["вход не JSON"], "not_clinical_advice": True}, ensure_ascii=False))
        return 2
    # Допускаем и «голый» пакет, и конверт {"artifact": {...}} — так скилл
    # вызывается и из тестов, и MCP-инструментом.
    if isinstance(payload, dict) and isinstance(payload.get("packages"), list):
        # Режим сравнения: набор кейсов с известным ответом.
        print(json.dumps(compare(payload["packages"]), ensure_ascii=False))
        return 0
    package = payload.get("artifact") if isinstance(payload, dict) and isinstance(payload.get("artifact"), dict) else payload
    print(json.dumps(check(package), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
