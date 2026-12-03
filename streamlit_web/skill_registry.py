"""Skill registry: description-driven routing, per-skill trigger rules, sandboxed run.

The point of the exercise is not the skills themselves but the contract around them:

  * the model sees only name + description before deciding (level 1);
  * the full SKILL.md is read only after the decision (level 2);
  * the script runs in a restricted separate process, not with the agent's own
    privileges, and gets its input as JSON on stdin;
  * triggering is measured on labelled phrases, not assumed.

Each skill is a directory ``governance/skills/<name>/`` with:

  ``SKILL.md``      — description for level 1 and instructions for level 2;
  ``triggers.json`` — ``should_trigger`` / ``should_not_trigger`` phrases and a
                      ``rule`` with the stems that make the skill fire;
  ``scripts/*.py``  — one verifier that reads JSON from stdin and writes JSON.

Why the trigger rule lives in the skill's own file: with one skill a hardcoded
list was fine; with several it silently becomes the routing table for all of
them, and the second skill either never fires or fires on the first one's
phrases. A rule that ships next to its phrases can be measured, diffed and
reviewed in the same place.

Отказ от общих стемов намеренный: «проверь» — это про проверку готового
артефакта, а «прогони оценку» — про измерение поиска. Если оба скилла ловят
одну фразу, модель выбирает случайный, и это видно в отчёте `collisions`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
GOVERNANCE = HERE.parent / "governance"
# Два возможных расположения скиллов: репозиторий (`governance/skills` рядом с
# `Лекция_3`) и самостоятельный комплект (`governance/skills` внутри него).
# Без этого поиска комплект `local_pc` собирался с реестром, но с пустым
# каталогом: SKILL.md лежал рядом, а код искал его на уровень выше.
_CANDIDATES = (GOVERNANCE / "skills", HERE / "governance" / "skills")
SKILLS_DIR = next((path for path in _CANDIDATES if path.is_dir()), _CANDIDATES[0])

# Скилл по умолчанию: его историческое имя нужно вызывающему коду и тестам.
DEFAULT_SKILL = "evidence-check"


class SkillNotFound(FileNotFoundError):
    """Скилла нет в каталоге. Отдельный тип, чтобы MCP вернул понятную ошибку."""


def _skill_dir(name: str) -> Path:
    if not name or "/" in name or "\\" in name or name.startswith("."):
        # Имя приходит от агента; путь собирать из него нельзя.
        raise SkillNotFound(f"Некорректное имя скилла: {name!r}")
    directory = SKILLS_DIR / name
    if not (directory / "SKILL.md").is_file():
        raise SkillNotFound(f"Скилл не найден: {name}")
    return directory


def skills() -> list[str]:
    """Sorted names of every skill that has a SKILL.md."""
    return sorted(path.parent.name for path in SKILLS_DIR.glob("*/SKILL.md"))


def catalog() -> list[dict[str, Any]]:
    """Level 1: what the model may see before it decides."""
    entries = []
    for name in skills():
        skill_md = SKILLS_DIR / name / "SKILL.md"
        text = skill_md.read_text(encoding="utf-8")
        description = ""
        for line in text.splitlines():
            if line.lower().startswith("description:"):
                description = line.split(":", 1)[1].strip()
                break
        entries.append(
            {
                "name": name,
                "description": description,
                "path": str(skill_md),
                "scripts": sorted(p.name for p in (skill_md.parent / "scripts").glob("*.py")),
            }
        )
    return entries


def catalog_public() -> list[dict[str, Any]]:
    """Level 1 as an MCP host sees it: no local paths, no script names."""
    return [{"name": entry["name"], "description": entry["description"]} for entry in catalog()]


def read_skill(name: str) -> str:
    """Level 2: full instructions, only after the skill was selected."""
    return (_skill_dir(name) / "SKILL.md").read_text(encoding="utf-8")


def triggers_path(name: str) -> Path:
    return _skill_dir(name) / "triggers.json"


def load_triggers(name: str) -> dict[str, Any]:
    return json.loads(triggers_path(name).read_text(encoding="utf-8"))


def rule_stems(name: str) -> tuple[str, ...]:
    """Stems that make this skill fire, exactly as declared in its own file.

    Пустой файл правил — это ошибка, а не «скилл никогда не срабатывает»:
    молча неработающий скилл выглядит как отсутствующий.
    """
    rule = (load_triggers(name).get("rule") or {}).get("any_of") or []
    if not rule:
        raise ValueError(f"{name}/triggers.json: пустое правило any_of")
    return tuple(str(stem).casefold() for stem in rule)


def should_trigger(phrase: str, skill: str = DEFAULT_SKILL) -> bool:
    """Rule-based trigger for one skill, used by routing, UI and the measurement."""
    text = str(phrase or "").casefold()
    if not text.strip():
        return False
    return any(stem in text for stem in rule_stems(skill))


def _rule_specificity(name: str) -> tuple[int, int]:
    """Насколько правило узкое: (длина самого длинного стема, число стемов).

    Нужно, потому что короткое общее правило («проверь») срабатывает на фразу
    узкого скилла («проверь пакет перед подписью»), и получается два скилла на
    одну фразу. Узкое правило должно побеждать: это и есть смысл уточнения в
    формулировке врача.
    """
    stems = rule_stems(name)
    return (max((len(stem) for stem in stems), default=0), len(stems))


def resolve(phrase: str) -> dict[str, Any]:
    """Выбрать один скилл; если правила не разводятся — сказать это честно.

    Возвращает ``{"skill", "candidates", "reason"}``. Пустой ``skill`` означает
    «ни один скилл не подходит», и это нормальный ответ: тогда работает обычный
    поиск, а не скилл.
    """
    fired = route(phrase)
    if not fired:
        return {"skill": "", "candidates": [], "reason": "ни одно правило не сработало"}
    if len(fired) == 1:
        return {"skill": fired[0], "candidates": fired, "reason": "единственное сработавшее правило"}
    ranked = sorted(fired, key=_rule_specificity, reverse=True)
    best, second = _rule_specificity(ranked[0]), _rule_specificity(ranked[1])
    if best == second:
        # Правила одинаковой силы: выбор был бы произвольным. Возвращаем список,
        # чтобы интерфейс спросил врача, а не угадывал.
        return {"skill": "", "candidates": ranked, "reason": "правила одинаковой силы — нужен выбор врача"}
    return {
        "skill": ranked[0],
        "candidates": ranked,
        "reason": f"побеждает более узкое правило: «{rule_stems(ranked[0])[0]}»",
    }


def route(phrase: str) -> list[str]:
    """Which skills a phrase would fire. More than one is a collision, not a choice."""
    return [name for name in skills() if should_trigger(phrase, name)]


def _script_path(name: str) -> Path:
    scripts = sorted((_skill_dir(name) / "scripts").glob("*.py"))
    if not scripts:
        raise SkillNotFound(f"У скилла {name} нет скрипта-проверяющего")
    return scripts[0]


def run_skill(name: str, payload: dict[str, Any], *, timeout: int = 30) -> dict[str, Any]:
    """Run one skill script in a separate process and parse its JSON answer."""
    try:
        script = _script_path(name)
    except (SkillNotFound, ValueError) as exc:
        return {"skill": name, "status": "error", "error": str(exc)}

    started = time.perf_counter()
    try:
        completed = subprocess.run(
            [sys.executable, str(script)],
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env=_script_env(),
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {"skill": name, "status": "error", "error": f"скрипт не выполнен: {type(exc).__name__}"}
    elapsed = round((time.perf_counter() - started) * 1000)

    if completed.returncode != 0:
        return {
            "skill": name,
            "status": "error",
            "error": f"код возврата {completed.returncode}",
            "stderr_tail": (completed.stderr or "").strip().splitlines()[-1:] or [],
        }
    try:
        result = json.loads(completed.stdout)
    except ValueError:
        return {"skill": name, "status": "error", "error": "ответ скрипта не JSON"}
    return {
        "skill": name,
        "status": "ok" if isinstance(result, dict) else "error",
        "duration_ms": elapsed,
        "result": result,
    }


def _script_env() -> dict[str, str]:
    """Минимальное окружение: кириллица в пути и путь к проекту, без секретов."""
    import os

    env = {
        "PYTHONUTF8": "1",
        "PYTHONIOENCODING": "utf-8",
        "PATH": os.environ.get("PATH", ""),
        # Скрипт скилла не должен угадывать, где лежит код проекта.
        "SKILL_PROJECT_DIR": str(Path(__file__).resolve().parent),
    }
    for name in ("SYSTEMROOT", "TEMP", "TMP"):
        if name in os.environ:
            env[name] = os.environ[name]
    return env


def run_check(artifact: dict[str, Any], *, timeout: int = 20) -> dict[str, Any]:
    """Backward-compatible entry point for evidence-check.

    Возвращает сам вердикт, а не конверт: интерфейс врача и тесты ждут
    ``{"verdict": ...}``. Остальные скиллы вызываются через ``run_skill``.
    """
    envelope = run_skill(DEFAULT_SKILL, artifact, timeout=timeout)
    if envelope["status"] != "ok":
        return {"verdict": "error", "reason": envelope.get("error") or "скилл не выполнен"}
    return envelope["result"]


def measure_triggers(skill: str | None = None) -> dict[str, Any]:
    """Confusion matrix over the labelled phrase sets.

    ``skill=None`` измеряет весь набор сразу и добавляет то, что не видно на
    одном скилле: фразы, которые будят больше одного скилла. Это не косметика —
    при двух сработавших скиллах выбор модели недетерминирован.
    """
    names = [skill] if skill else skills()
    totals = {"tp": 0, "fn": 0, "fp": 0, "tn": 0}
    false_triggers: list[str] = []
    missed: list[str] = []
    collisions: list[dict[str, Any]] = []
    per_skill: dict[str, Any] = {}

    for name in names:
        data = load_triggers(name)
        positives = list(data.get("should_trigger") or [])
        negatives = list(data.get("should_not_trigger") or [])
        tp = sum(1 for phrase in positives if should_trigger(phrase, name))
        fn = len(positives) - tp
        fp = sum(1 for phrase in negatives if should_trigger(phrase, name))
        tn = len(negatives) - fp
        false_triggers.extend(phrase for phrase in negatives if should_trigger(phrase, name))
        missed.extend(phrase for phrase in positives if not should_trigger(phrase, name))
        totals["tp"] += tp
        totals["fn"] += fn
        totals["fp"] += fp
        totals["tn"] += tn
        per_skill[name] = {
            "positive": len(positives),
            "negative": len(negatives),
            "true_positive": tp,
            "false_negative": fn,
            "false_positive": fp,
            "true_negative": tn,
        }

    if not skill:
        # Коллизия — это не «нашлись два подходящих скилла», а невозможность
        # назвать один. Проверяются только заявленные срабатывания.
        for name in names:
            for phrase in load_triggers(name).get("should_trigger") or []:
                fired = route(phrase)
                if len(fired) > 1:
                    resolved = resolve(phrase)
                    # Коллизия — это только случай, когда правила не разводятся.
                    # Если узкое правило побеждает, фраза не «двухсмысленная», а
                    # просто пересекается со словарём: скилл всё равно один.
                    collisions.append(
                        {
                            "phrase": phrase,
                            "intended": name,
                            "fired": fired,
                            "resolved": resolved["skill"],
                            "resolved_ok": resolved["skill"] == name,
                        }
                    )

    total = totals["tp"] + totals["fn"] + totals["fp"] + totals["tn"]
    correct = totals["tp"] + totals["tn"]
    return {
        "skills": names,
        "total": total,
        "true_positive": totals["tp"],
        "false_negative": totals["fn"],
        "false_positive": totals["fp"],
        "true_negative": totals["tn"],
        "accuracy": round(correct / total, 4) if total else 0.0,
        "false_triggers": false_triggers,
        "missed": missed,
        "collisions": collisions,
        "per_skill": per_skill,
    }
