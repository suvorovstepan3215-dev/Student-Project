"""Agent + permission graph, derived from policy.yaml instead of a picture.

The difference from a diagram is that this graph is generated from the same file
that `policy_check.can()` reads, so a permission change cannot leave the picture
stale. Output is the same {nodes, links} shape the 3D front-end already uses,
which lets the doctor inspect governance and evidence in one viewer.

Usage:
    python graph_agents.py --out governance/agent_groups.json
    python graph_agents.py --mermaid
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import policy_check

DECISION_COLOR = {"allow": "#2F6F4E", "ask": "#B8860B", "deny": "#8B2E2E"}

# Which of the three rule-of-two properties each agent carries, for the caption.
PROPERTY_LABELS = {
    ("navigator",): "A: недоверенный текст",
    ("rag_assistant",): "A: недоверенный текст",
    ("graph_builder",): "A: недоверенный текст",
    ("mcp_host",): "A+B: недоверенный текст + данные пациента",
}


def build_agent_graph(policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return {nodes, links, meta} for the governance view."""
    data = policy or policy_check.load_policy()
    rule = policy_check.load_rule_of_two()
    nodes: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []

    nodes.append(
        {
            "id": "system:limit",
            "label": "Предел: ход у врача",
            "type": "limit",
            "color": "#8B2E2E",
            "details": policy_check.named_limit(data)["statement"],
        }
    )

    for agent_name, entry in (data.get("agents") or {}).items():
        properties = PROPERTY_LABELS.get((agent_name,), "A: недоверенный текст")
        nodes.append(
            {
                "id": f"agent:{agent_name}",
                "label": agent_name,
                "type": "agent",
                "color": "#4A5B8C",
                "details": entry.get("role", ""),
                "properties": properties,
                "closed_by": (rule.get("agents", {}).get(agent_name) or {}).get("closed_by", ""),
            }
        )
        links.append(
            {
                "source": f"agent:{agent_name}",
                "target": "system:limit",
                "relation": "останавливается_перед",
                "relation_basis": "policy.yaml: human_in_the_loop",
            }
        )
        for action, decision in (entry.get("actions") or {}).items():
            action_id = f"action:{action}"
            if not any(node["id"] == action_id for node in nodes):
                nodes.append(
                    {
                        "id": action_id,
                        "label": action,
                        "type": "action",
                        "color": DECISION_COLOR.get(decision, "#666666"),
                        "decision": decision,
                    }
                )
            links.append(
                {
                    "source": f"agent:{agent_name}",
                    "target": action_id,
                    "relation": decision,
                    "relation_basis": f"policy.yaml: {agent_name}.actions.{action}",
                }
            )
            if decision != "allow":
                links.append(
                    {
                        "source": action_id,
                        "target": "system:limit",
                        "relation": "требует_человека" if decision == "ask" else "запрещено",
                        "relation_basis": f"policy.yaml: {decision}",
                    }
                )

    counts: dict[str, int] = {"allow": 0, "ask": 0, "deny": 0}
    for node in nodes:
        if node.get("type") == "action":
            counts[node.get("decision", "deny")] = counts.get(node.get("decision", "deny"), 0) + 1

    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "release": data.get("release", ""),
            "agents": len([n for n in nodes if n["type"] == "agent"]),
            "actions": len([n for n in nodes if n["type"] == "action"]),
            "decisions": counts,
            "named_limit": policy_check.named_limit(data)["statement"],
            "source": "governance/policy.yaml + governance/rule_of_two.yaml",
            "not_clinical_advice": True,
        },
    }


def to_mermaid(graph: dict[str, Any]) -> str:
    """Plain-text rendering for a README or a slide."""
    lines = ["flowchart LR"]
    for node in graph["nodes"]:
        label = node["label"].replace('"', "'")
        if node["type"] == "agent":
            lines.append(f'    {node["id"].replace(":", "_")}["{label}"]')
        elif node["type"] == "limit":
            lines.append(f'    {node["id"].replace(":", "_")}{{{{"{label}"}}}}')
        else:
            mark = {"allow": "✅", "ask": "⏸", "deny": "⛔"}.get(node.get("decision"), "")
            lines.append(f'    {node["id"].replace(":", "_")}("{mark} {label}")')
    for link in graph["links"]:
        src = link["source"].replace(":", "_")
        dst = link["target"].replace(":", "_")
        lines.append(f"    {src} -->|{link['relation']}| {dst}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build the agent/permission graph from policy.yaml")
    parser.add_argument("--out", type=Path, default=None, help="write JSON here")
    parser.add_argument("--mermaid", action="store_true", help="print Mermaid instead of JSON")
    args = parser.parse_args(argv)

    graph = build_agent_graph()
    if args.mermaid:
        print(to_mermaid(graph))
        return 0
    text = json.dumps(graph, ensure_ascii=False, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
        print(f"Записано: {args.out} ({graph['meta']['agents']} агентов, {graph['meta']['actions']} действий)")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    raise SystemExit(main())
