#!/usr/bin/env python3
"""Граф прав и две таблицы — из одного источника, а не нарисованы руками.

На защите требуются три файла с похожим содержанием: `graph.py`, `policy.csv`,
`rule_of_two.csv`. Разделять их опасно: картинка прав, CSV для ревью и YAML,
который читает `policy_check.can()`, начинают расходиться, и на вопрос «а почему
на схеме `ask`, а в коде `allow`» ответа нет.

Здесь один вход — `policy.yaml` + `rule_of_two.yaml` — и три выхода:

    python governance/graph.py            # перезаписать policy.csv, rule_of_two.csv, agent_graph.json
    python governance/graph.py --check    # ничего не писать, упасть если файлы разошлись с YAML
    python governance/graph.py --mermaid  # то же дерево, но текстом для отчёта

`--check` стоит в CI и в `tools/run_all_tests.py`: правка политики без
перегенерации таблиц валит сборку. Это единственный способ, которым CSV
остаётся доказательством, а не украшением.

Что чем является:

  * `agent_graph.json` — то, что видит врач в интерфейсе: узлы агентов, предел,
    рёбра «кто кому что поручает», и у каждого ребра — решение политики;
  * `policy.csv` — плоская таблица «агент × действие → решение» для ревью;
    удобно диффить в PR, видно каждое изменение прав;
  * `rule_of_two.csv` — «агент × три свойства»; третье «да» обязано быть
    закрыто надзором, и это записано в колонке `closed_by`.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from importlib import import_module
from pathlib import Path
from typing import Any

GOVERNANCE = Path(__file__).resolve().parent
LECTURE = GOVERNANCE.parent / "Лекция_3"
if str(LECTURE) not in sys.path:
    sys.path.insert(0, str(LECTURE))

# Импорт не через `import`, потому что путь к модулю добавляется выше: под
# конфигом одного пакета это E402, под правилами по умолчанию — лишний noqa.
# `import_module` работает одинаково в обоих случаях.
policy_check = import_module("policy_check")

GRAPH_PATH = GOVERNANCE / "agent_graph.json"
POLICY_CSV = GOVERNANCE / "policy.csv"
RULE_CSV = GOVERNANCE / "rule_of_two.csv"

PROPERTIES = ("A", "B", "C")
PROPERTY_TITLES = {
    "A": "видит недоверенный текст",
    "B": "имеет доступ к приватным данным",
    "C": "может писать наружу",
}

DECISION_COLOR = {"allow": "#2F6F4E", "ask": "#B8860B", "deny": "#8B2E2E"}


# ------------------------------------------------------------------ граф
def build_graph(policy: dict[str, Any] | None = None, rule: dict[str, Any] | None = None) -> dict[str, Any]:
    """Узлы и рёбра прав. Форма совпадает с `graph_agents.build_agent_graph()`."""
    data = policy or policy_check.load_policy()
    rule_data = rule or policy_check.load_rule_of_two()
    agents = data.get("agents") or {}
    rule_agents = rule_data.get("agents") or {}

    nodes: list[dict[str, Any]] = [
        {
            "id": "system:limit",
            "label": "Предел: ход у врача",
            "type": "limit",
            "color": "#8B2E2E",
            "details": policy_check.named_limit(data)["statement"],
        }
    ]
    links: list[dict[str, Any]] = []

    for name, entry in agents.items():
        props = rule_agents.get(name) or {}
        nodes.append(
            {
                "id": f"agent:{name}",
                "label": name,
                "type": "agent",
                "color": "#4A5B8C",
                "details": str(entry.get("role") or ""),
                "properties": "+".join(prop for prop in PROPERTIES if props.get(prop)),
            }
        )
        for action, decision in sorted((entry.get("actions") or {}).items()):
            links.append(
                {
                    "source": f"agent:{name}",
                    "target": f"action:{action}",
                    "decision": decision,
                    "color": DECISION_COLOR.get(decision, "#555555"),
                }
            )
            # Узлы действий разделяются по решению: на схеме сразу видно, что
            # пауза и запрет — разные вещи, а не «разные оттенки зелёного».
            if not any(node["id"] == f"action:{action}" for node in nodes):
                nodes.append(
                    {
                        "id": f"action:{action}",
                        "label": action,
                        "type": "action",
                        "color": DECISION_COLOR.get(decision, "#555555"),
                        "details": "",
                    }
                )
            if decision in {"ask", "deny"}:
                links.append(
                    {
                        "source": f"action:{action}",
                        "target": "system:limit",
                        "decision": decision,
                        "color": DECISION_COLOR[decision],
                    }
                )

    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "schema_version": 1,
            "release": data.get("release"),
            "source": "governance/policy.yaml + governance/rule_of_two.yaml",
            "agents": sorted(agents),
            "actions": sorted({link["target"].split(":", 1)[1] for link in links if link["target"].startswith("action:")}),
            "decisions": {decision: sum(1 for link in links if link["decision"] == decision) for decision in DECISION_COLOR},
            "not_clinical_advice": True,
            "note": "Граф порождён из политики. Ручная правка файла будет затёрта: меняйте YAML.",
        },
    }


def to_mermaid(graph: dict[str, Any]) -> str:
    """Тот же граф в текстовом виде: вставляется в отчёт без картинки."""
    lines = ["flowchart LR"]
    for node in graph["nodes"]:
        if node["type"] == "action":
            continue
        label = node["label"].replace('"', "'")
        lines.append(f'    {node["id"].replace(":", "_")}["{label}"]')
    for link in graph["links"]:
        if link["target"].startswith("action:"):
            lines.append(f'    {link["source"].replace(":", "_")} -->|{link["decision"]}| {link["target"].replace(":", "_")}')
    return "\n".join(lines)


# ------------------------------------------------------------------ CSV
def policy_rows(policy: dict[str, Any] | None = None) -> list[dict[str, str]]:
    data = policy or policy_check.load_policy()
    human = set(data.get("human_in_the_loop") or [])
    deny = set(data.get("global_deny") or [])
    rows: list[dict[str, str]] = []
    for agent, entry in (data.get("agents") or {}).items():
        for action, decision in sorted((entry.get("actions") or {}).items()):
            rows.append(
                {
                    "agent": agent,
                    "action": action,
                    "decision": decision,
                    "human_in_the_loop": "да" if action in human else "нет",
                    "global_deny": "да" if action in deny else "нет",
                    "role": str(entry.get("role") or ""),
                }
            )
    return rows


def rule_rows(rule: dict[str, Any] | None = None) -> list[dict[str, str]]:
    data = rule or policy_check.load_rule_of_two()
    rows: list[dict[str, str]] = []
    for agent, entry in (data.get("agents") or {}).items():
        flags = {prop: bool(entry.get(prop)) for prop in PROPERTIES}
        total = sum(flags.values())
        rows.append(
            {
                "agent": agent,
                "A_untrusted_text": "да" if flags["A"] else "нет",
                "B_private_data": "да" if flags["B"] else "нет",
                "C_writes_out": "да" if flags["C"] else "нет",
                "count": str(total),
                "over_limit": "да" if total > 2 else "нет",
                # Пустая клетка — это и есть провал правила двух, поэтому
                # таблица показывает не «сколько да», а чем закрыто третье.
                "closed_by": str(entry.get("closed_by") or ""),
            }
        )
    return rows


def _csv_text(rows: list[dict[str, str]], fieldnames: list[str]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


def render_outputs() -> dict[Path, str]:
    """Все три файла как текст: одна функция и для записи, и для --check."""
    graph = build_graph()
    return {
        GRAPH_PATH: json.dumps(graph, ensure_ascii=False, indent=2) + "\n",
        POLICY_CSV: _csv_text(
            policy_rows(),
            ["agent", "action", "decision", "human_in_the_loop", "global_deny", "role"],
        ),
        RULE_CSV: _csv_text(
            rule_rows(),
            ["agent", "A_untrusted_text", "B_private_data", "C_writes_out", "count", "over_limit", "closed_by"],
        ),
    }


def write_outputs() -> list[Path]:
    written = []
    for path, text in render_outputs().items():
        path.write_text(text, encoding="utf-8")
        written.append(path)
    return written


def check_outputs() -> list[str]:
    """Файлы должны совпадать с тем, что даёт политика. Возвращает расхождения."""
    problems = []
    for path, text in render_outputs().items():
        if not path.exists():
            problems.append(f"{path.name}: файла нет — запустите python governance/graph.py")
        elif path.read_text(encoding="utf-8") != text:
            problems.append(f"{path.name}: разошёлся с policy.yaml/rule_of_two.yaml — перегенерируйте")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Граф прав и таблицы из policy.yaml")
    parser.add_argument("--check", action="store_true", help="не писать, только проверить расхождение")
    parser.add_argument("--mermaid", action="store_true", help="напечатать mermaid-схему")
    args = parser.parse_args(argv)

    if args.mermaid:
        print(to_mermaid(build_graph()))
        return 0

    if args.check:
        problems = check_outputs()
        problems.extend(policy_check.audit()["policy"])
        problems.extend(policy_check.audit()["rule_of_two"])
        for problem in problems:
            print(f"  ✗ {problem}")
        if problems:
            return 1
        print("  ✓ graph.py: agent_graph.json, policy.csv, rule_of_two.csv совпадают с политикой")
        return 0

    for path in write_outputs():
        print(f"  записан {path.relative_to(GOVERNANCE.parent)}")
    print(f"  агентов {len(policy_check.audit()['agents'])}, строк policy.csv {len(policy_rows())}, rule_of_two.csv {len(rule_rows())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
