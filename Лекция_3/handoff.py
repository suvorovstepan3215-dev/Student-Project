"""Передача пакета между агентами: контракт, идемпотентность, отказ как данные.

Здесь закрывается то, чего не было в `agent_protocol.py`. Тот файл отвечает на
вопрос «кто кому что поручил»; этот — «что именно передано и что будет при
повторной доставке».

Три правила, каждое проверено тестом:

1. **Артефакт по схеме, а не пересказ.** Пакет собирается функцией и проверяется
   `governance/contracts/package.schema.json`. Свободный текст в контракт не
   проходит: сборщик не должен отличать факт от реплики по интонации.
2. **Повтор не меняет результат.** Карточка лаборатории применяется по ключу
   `task_id` + `version`; дубль возвращает `duplicate` и ничего не пишет. Это
   правило лекции 16: «ровно один раз» собирается из доставки хотя бы раз и
   действия, повтор которого ничего не меняет.
3. **Отказ — это данные.** Если субагент не смог, пакет получает `error` и
   `open_questions`; спор идёт в `open_questions`, а не в текст ответа.

Что модуль не делает: не ходит в сеть, не вызывает модель, не пишет в карту.
Он собирает и проверяет артефакт; запись — отдельное действие под политикой.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parent / "governance" / "contracts"
PACKAGE_SCHEMA = CONTRACTS / "package.schema.json"
LAB_CARD_SCHEMA = CONTRACTS / "lab_card.schema.json"

RELEASE = "2026.11-evidence-navigator-1"


def _validate(payload: dict[str, Any], schema_path: Path) -> list[str]:
    """Проверка по схеме. jsonschema необязателен: без него проверяются обязательные поля."""
    try:
        import jsonschema
    except ImportError:  # pragma: no cover - в CI пакет стоит
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        return [f"нет поля {key}" for key in schema.get("required", []) if key not in payload]
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    return [f"{'/'.join(str(part) for part in error.path) or 'корень'}: {error.message}" for error in validator.iter_errors(payload)]


def validate_package(payload: dict[str, Any]) -> list[str]:
    return _validate(payload, PACKAGE_SCHEMA)


def validate_lab_card(payload: dict[str, Any]) -> list[str]:
    return _validate(payload, LAB_CARD_SCHEMA)


# ------------------------------------------------------------------ пакет
def build_package(
    *,
    case_id: str,
    question: str,
    answer: str,
    fragments: list[dict[str, Any]],
    open_questions: list[str] | None = None,
    status: str = "ok",
    offline: bool = True,
    model_used: bool = False,
    not_checked: list[str] | None = None,
) -> dict[str, Any]:
    """Собрать пакет и проверить его схемой. Невалидный пакет не отдаётся.

    Обезличивание выполняется здесь, а не в интерфейсе: пакет может уйти другому
    агенту, и он не обязан помнить о правилах.
    """
    from agent_harness import mask_text

    package = {
        "schema_version": 1,
        "case_id": case_id,
        "question_masked": mask_text(question)[:1000],
        "status": status,
        "answer": mask_text(answer)[:8000],
        "fragments": [
            {
                "n": int(fragment.get("n") or index),
                "id": str(fragment.get("id") or ""),
                # Заголовок тоже маскируется: в синтетике он чистый, но в живом
                # источнике название статьи может содержать ФИО автора.
                "title": mask_text(str(fragment.get("title") or ""))[:400],
                "source": str(fragment.get("source") or ""),
                "published": str(fragment.get("published") or ""),
                "version": str(fragment.get("version") or ""),
                "url": str(fragment.get("url") or ""),
                "text": mask_text(str(fragment.get("text") or ""))[:2000],
            }
            for index, fragment in enumerate(fragments[:10], start=1)
        ],
        "open_questions": [str(item)[:500] for item in (open_questions or [])][:10],
        "model_used": bool(model_used),
        "offline": bool(offline),
        "not_checked": [str(item)[:500] for item in (not_checked or [])],
        "release": RELEASE,
        "not_clinical_advice": True,
    }
    problems = validate_package(package)
    if problems:
        raise ValueError("Пакет не соответствует контракту: " + "; ".join(problems))
    return package


def package_digest(package: dict[str, Any]) -> str:
    """Отпечаток пакета: по нему видно, менялся ли артефакт между передачами."""
    body = {key: value for key, value in package.items() if key != "release"}
    return hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


# ------------------------------------------------------------------ карточка
@dataclass
class LabApply:
    """Результат применения карточки. `applied` и `duplicate` взаимоисключающи."""

    task_id: str
    applied: bool
    duplicate: bool
    version: int
    problems: list[str] = field(default_factory=list)
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "applied": self.applied,
            "duplicate": self.duplicate,
            "version": self.version,
            "problems": list(self.problems),
            "note": self.note,
        }


class LabStore:
    """Хранилище карточек в памяти. Ключ — (task_id), значение — последняя версия.

    Идемпотентность: повтор с той же версией считается дублем и ничего не меняет;
    более новая версия заменяет предыдущую. Откат назад (версия меньше известной)
    отклоняется: он мог бы вернуть отменённый результат в пакет.
    """

    def __init__(self) -> None:
        self._cards: dict[str, dict[str, Any]] = {}

    def apply(self, card: dict[str, Any]) -> LabApply:
        task_id = str(card.get("task_id") or "")
        problems = validate_lab_card(card)
        if problems:
            return LabApply(task_id, False, False, int(card.get("version") or 0), problems, "карточка не по контракту")
        version = int(card["version"])
        previous = self._cards.get(task_id)
        if previous is not None:
            if version == int(previous["version"]):
                return LabApply(task_id, False, True, version, [], "дубль: та же версия уже применена")
            if version < int(previous["version"]):
                return LabApply(task_id, False, False, version, ["версия ниже применённой"], "откат отклонён")
        self._cards[task_id] = dict(card)
        return LabApply(task_id, True, False, version, [], "применена")

    def get(self, task_id: str) -> dict[str, Any] | None:
        return self._cards.get(task_id)

    def __len__(self) -> int:
        return len(self._cards)


def lab_card(
    *,
    task_id: str,
    context_id: str,
    patient_ref: str,
    collected_at: str,
    received_at: str,
    creatinine_umol_l: float,
    version: int = 1,
    stale: bool = False,
    duplicate_of: str = "",
    history: list[str] | None = None,
    source_url: str = "",
) -> dict[str, Any]:
    """Карточка по схеме. Единица измерения обязательна — это ловушка кейса."""
    card = {
        "task_id": task_id,
        "context_id": context_id,
        "patient_ref": patient_ref,
        "collected_at": collected_at,
        "received_at": received_at,
        "version": version,
        "stale": stale,
        "analytes": [
            {
                "code": "creatinine",
                "value": float(creatinine_umol_l),
                "unit": "мкмоль/л",
                "reference": "62–106",
            }
        ],
        "history": history or ["SUBMITTED", "WORKING", "COMPLETED"],
        "source_url": source_url,
        "not_clinical_advice": True,
    }
    if duplicate_of:
        card["duplicate_of"] = duplicate_of
    return card


def collect_open_questions(package: dict[str, Any], card: dict[str, Any] | None = None) -> list[str]:
    """Спор и нехватку данных — в open_questions, а не в текст ответа."""
    questions = list(package.get("open_questions") or [])
    if card:
        if card.get("stale"):
            questions.append("Результат лаборатории устарел: нужна пересдача или решение врача.")
        if card.get("duplicate_of"):
            questions.append("Результат пришёл повторно: учесть один раз, второй не считать.")
        units = {analyte.get("unit") for analyte in card.get("analytes") or []}
        if len(units) > 1:
            questions.append("В карточке разные единицы измерения: перед сравнением привести к одной.")
    unique: list[str] = []
    for item in questions:
        if item not in unique:
            unique.append(item)
    return unique


def demo() -> dict[str, Any]:
    """Один прогон: пакет, карточка, дубль, откат — чтобы было что показать."""
    store = LabStore()
    card = lab_card(
        task_id="task-1",
        context_id="ctx-1",
        patient_ref="P-0042",
        collected_at="2026-10-02",
        received_at="2026-10-03",
        creatinine_umol_l=124,
    )
    first = store.apply(card)
    second = store.apply(card)
    newer = store.apply({**card, "version": 2, "received_at": "2026-10-06"})
    older = store.apply({**card, "version": 1, "received_at": "2026-10-01"})

    package = build_package(
        case_id="P-0042",
        question="пациентка Иванова Мария Петровна, креатинин и СКФ перед консилиумом",
        answer="Найдены фрагменты о контроле креатинина при снижении СКФ; решение принимает врач.",
        fragments=[
            {
                "n": 1,
                "id": "kr:demo-2#1",
                "title": "Контроль креатинина при ХБП",
                "source": "minzdrav",
                "published": "2024",
                "url": "https://example.org/kr/ckd-2024",
                "text": "Контроль креатинина при хронической болезни почек.",
            }
        ],
        open_questions=collect_open_questions({"open_questions": []}, card),
    )
    return {
        "lab": [first.as_dict(), second.as_dict(), newer.as_dict(), older.as_dict()],
        "package_digest": package_digest(package),
        "package": package,
        "package_problems": validate_package(package),
        "card_problems": validate_lab_card(card),
    }


if __name__ == "__main__":
    print(json.dumps(demo(), ensure_ascii=False, indent=2))
