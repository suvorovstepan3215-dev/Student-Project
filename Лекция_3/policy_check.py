"""Machine-checkable guardrails: agent permissions, rule of two, named limit.

This module is what turns `governance/policy.yaml` from documentation into a
test. Nothing here talks to the network; everything is pure data + checks.

Three independent guarantees:
  1. `can()`        — the only way other code should ask for permission.
  2. `check_rule_of_two()` — no agent may hold all three dangerous properties.
  3. `check_limit()` — the system has a named place where it must stop, and that
                       place is actually enforced by policy.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

GOVERNANCE = Path(__file__).resolve().parent.parent / "governance"
POLICY_FILE = GOVERNANCE / "policy.yaml"
RULE_FILE = GOVERNANCE / "rule_of_two.yaml"

DECISIONS = ("allow", "ask", "deny")


class PolicyError(RuntimeError):
    """Policy file is missing, malformed, or contradicts itself."""


def _load(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise PolicyError(f"Файл политики не найден: {path.name}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise PolicyError(f"{path.name}: ожидался словарь на верхнем уровне.")
    return data


def load_policy(path: Path | None = None) -> dict[str, Any]:
    return _load(path or POLICY_FILE)


def load_rule_of_two(path: Path | None = None) -> dict[str, Any]:
    return _load(path or RULE_FILE)


def can(agent: str, action: str, policy: dict[str, Any] | None = None) -> str:
    """Return allow / ask / deny for one action.

    Unknown agent or action is `deny`, not `allow`: an unlisted capability must
    fail closed. This is the difference between a policy and a wish.
    """
    data = policy or load_policy()
    agents = data.get("agents") or {}
    if agent in (data.get("global_deny_agents") or []):
        return "deny"
    entry = agents.get(agent)
    if not entry:
        return "deny"
    if action in (data.get("global_deny") or []):
        return "deny"
    decision = (entry.get("actions") or {}).get(action)
    if decision not in DECISIONS:
        return "deny"
    return decision


def check_policy(policy: dict[str, Any] | None = None) -> list[str]:
    """Structural problems that make the policy untrustworthy."""
    data = policy or load_policy()
    problems: list[str] = []
    agents = data.get("agents") or {}
    if not agents:
        problems.append("В политике нет ни одного агента.")

    human = set(data.get("human_in_the_loop") or [])
    global_deny = set(data.get("global_deny") or [])

    for name, entry in agents.items():
        actions = entry.get("actions") or {}
        if not actions:
            problems.append(f"{name}: нет ни одного действия.")
        for action, decision in actions.items():
            if decision not in DECISIONS:
                problems.append(f"{name}.{action}: недопустимое решение «{decision}».")
            if action in human and decision == "allow":
                problems.append(
                    f"{name}.{action}: действие требует человека, но стоит allow — пауза обходится."
                )
            if action in global_deny and decision != "deny":
                problems.append(f"{name}.{action}: глобальный запрет ослаблен до «{decision}».")
        if "give_clinical_advice" not in actions:
            problems.append(f"{name}: не объявлено отношение к клиническим советам.")

    for action in human:
        covered = any(action in (entry.get("actions") or {}) for entry in agents.values())
        if not covered:
            problems.append(f"Действие «{action}» объявлено в human_in_the_loop, но не описано ни у одного агента.")
    return problems


def check_rule_of_two(rule: dict[str, Any] | None = None) -> list[str]:
    """Any agent with all three properties must at least name how the third is closed."""
    data = rule or load_rule_of_two()
    problems: list[str] = []
    agents = data.get("agents") or {}
    if not agents:
        problems.append("Правило двух: нет ни одного агента.")
    for name, entry in agents.items():
        flags = [bool(entry.get(prop)) for prop in ("A", "B", "C")]
        if sum(flags) > 2 and not str(entry.get("closed_by") or "").strip():
            problems.append(
                f"{name}: все три свойства включены, но не сказано, чем закрыто третье «да»."
            )
    return problems


def named_limit(policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """The single place where the system stops and the doctor decides.

    Derived from policy rather than prose, so it cannot drift away from behaviour.
    """
    data = policy or load_policy()
    blocking = {}
    for name, entry in (data.get("agents") or {}).items():
        for action, decision in (entry.get("actions") or {}).items():
            if decision == "ask":
                blocking.setdefault(action, []).append(name)
    return {
        "limit_action": "export_report",
        "statement": (
            "Система останавливается перед выводом материалов за пределы приложения: "
            "экспорт отчёта, отправка и перевод во внешний сервис требуют явного "
            "подтверждения, запись в карту и клинический совет запрещены. Ход остаётся у врача."
        ),
        "ask_actions": blocking,
        "deny_actions": sorted(data.get("global_deny") or []),
    }


def check_limit(policy: dict[str, Any] | None = None) -> list[str]:
    """The named limit must exist AND be enforced by an `ask`, not by prose."""
    data = policy or load_policy()
    limit = named_limit(data)
    problems: list[str] = []
    if limit["limit_action"] not in (limit["ask_actions"] or {}):
        problems.append(
            "Названный предел (export_report) не enforced: ни один агент не обязан спрашивать человека."
        )
    if "write_patient_record" not in limit["deny_actions"]:
        problems.append("Запись в карту не запрещена глобально.")
    if "give_clinical_advice" not in limit["deny_actions"]:
        problems.append("Клинический совет не запрещён глобально.")
    return problems


def audit() -> dict[str, Any]:
    """Full self-check, used by tests, CI and the doctor UI."""
    policy = load_policy()
    rule = load_rule_of_two()
    results = {
        "policy": check_policy(policy),
        "rule_of_two": check_rule_of_two(rule),
        "limit": check_limit(policy),
    }
    results["ok"] = not any(results.values())
    results["named_limit"] = named_limit(policy)["statement"]
    results["agents"] = sorted((policy.get("agents") or {}).keys())
    return results
