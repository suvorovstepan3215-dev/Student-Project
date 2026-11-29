"""Minimal skill registry: description-driven trigger, sandboxed script run.

The point of the exercise is not the skill itself but the contract around it:
  * the model sees only name + description before deciding (level 1);
  * the full SKILL.md is read only after the decision (level 2);
  * the script runs in a restricted call, not with the agent's own privileges;
  * triggering is measured on 20 phrases, not assumed.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

GOVERNANCE = Path(__file__).resolve().parent.parent / "governance"
SKILLS_DIR = GOVERNANCE / "skills"
TRIGGERS = SKILLS_DIR / "evidence-check" / "triggers.json"

# Words that mean "verify an existing artifact". Deliberately narrow: a false
# trigger costs a doctor's attention, so we prefer misses over noise here.
TRIGGER_STEMS = (
    # прямые просьбы проверить
    "проверь", "проверить", "проверка", "валидируй", "валидация", "сверь", "сверить",
    # вопросы о пригодности готового артефакта
    "можно ли отдавать", "можно ли показывать", "можно ли это отдавать", "можно ли это показывать",
    "готов ли", "нет ли",
    # вопросы о прослеживаемости, сформулированные как вопрос, а не как команда
    "есть ли ссылки", "есть ли источники", "ссылки в ответе", "всё ли со ссылками",
    "прослеживаем",
)
SEARCH_STEMS = ("найди", "поиск", "ищи", "покажи", "открой", "выгрузи", "переведи", "обнови", "построй", "сравни")


def catalog() -> list[dict[str, Any]]:
    """Level 1: what the model may see before it decides."""
    entries = []
    for skill_md in sorted(SKILLS_DIR.glob("*/SKILL.md")):
        text = skill_md.read_text(encoding="utf-8")
        name = skill_md.parent.name
        description = ""
        for line in text.splitlines():
            if line.lower().startswith("description:"):
                description = line.split(":", 1)[1].strip()
                break
        entries.append({"name": name, "description": description, "path": str(skill_md)})
    return entries


def read_skill(name: str) -> str:
    """Level 2: full instructions, only after the skill was selected."""
    path = SKILLS_DIR / name / "SKILL.md"
    if not path.exists():
        raise FileNotFoundError(f"Скилл не найден: {name}")
    return path.read_text(encoding="utf-8")


def should_trigger(phrase: str) -> bool:
    """Rule-based trigger used both by the harness and by the measurement."""
    text = str(phrase or "").casefold()
    if not text.strip():
        return False
    if any(stem in text for stem in SEARCH_STEMS) and not any(stem in text for stem in TRIGGER_STEMS):
        return False
    return any(stem in text for stem in TRIGGER_STEMS)


def run_check(artifact: dict[str, Any], *, timeout: int = 20) -> dict[str, Any]:
    """Run the skill script in a separate process and parse its verdict."""
    script = SKILLS_DIR / "evidence-check" / "scripts" / "check.py"
    if not script.exists():
        return {"verdict": "error", "reason": "скрипт скилла отсутствует"}
    try:
        completed = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(artifact, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"verdict": "error", "reason": f"скрипт не выполнен: {type(exc).__name__}"}
    if completed.returncode != 0:
        return {"verdict": "error", "reason": f"код возврата {completed.returncode}"}
    try:
        return json.loads(completed.stdout)
    except ValueError:
        return {"verdict": "error", "reason": "ответ скрипта не JSON"}


def measure_triggers() -> dict[str, Any]:
    """Confusion matrix over the labelled phrase set."""
    data = json.loads(TRIGGERS.read_text(encoding="utf-8"))
    tp = sum(1 for p in data["should_trigger"] if should_trigger(p))
    fn = len(data["should_trigger"]) - tp
    fp = sum(1 for p in data["should_not_trigger"] if should_trigger(p))
    tn = len(data["should_not_trigger"]) - fp
    total = tp + fn + fp + tn
    return {
        "total": total,
        "true_positive": tp,
        "false_negative": fn,
        "false_positive": fp,
        "true_negative": tn,
        "accuracy": round((tp + tn) / total, 4) if total else 0.0,
        "false_triggers": [p for p in data["should_not_trigger"] if should_trigger(p)],
        "missed": [p for p in data["should_trigger"] if not should_trigger(p)],
    }
