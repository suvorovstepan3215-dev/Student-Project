"""Граф цитирований: иерархия доказательств, а не украшение.

Зачем третье измерение здесь осмысленно. В карте связей 3D — способ подачи:
структура читается и в 2D. В графе цитирований у направления ребра есть
физический смысл, который нельзя нарисовать в плоскости без наложений:

  ось Y — «когда»        (свежее наверху, старое внизу);
  ось Z — «уровень»      (обзор/мета-анализ спереди, первичные работы сзади);
  ось X — «согласие»     (положительные источники справа, отрицательные слева,
                          когда направление удалось определить по лексике).

Тогда вертикальный поток стрелок — это поток доказательств: последние работы
опираются на более ранние. Узел, на который ссылаются многие, — не «важный
по мнению алгоритма», а буквально тот, на кого сослались. Это проверяемо
глазами и не требует доверия к метрике.

Честные ограничения, которые видны в каждом ответе:

* рёбра строятся только по идентификаторам (OpenAlex work id, DOI, PMID) —
  если в записи нет списка ссылок, рёбер не будет, и это не значит «не цитирует»;
* входящие цитирования внутри выборки ≠ мировая цитируемость; счётчик
  `cited_by_count` приходит от источника и подписан как метрика источника;
* «уровень» — грубая эвристика по типу публикации, а не оценка качества.
"""

from __future__ import annotations

import math
import re
from typing import Any, Iterable, Sequence

NODE_COLORS = {
    "review": "#6A1B9A",
    "meta": "#4527A0",
    "rct": "#0072CE",
    "cohort": "#00838F",
    "case": "#8D6E63",
    "guideline": "#00695C",
    "paper": "#E56B12",
}
LINK_COLORS = {"cites": "#303F9F", "shared_reference": "#90A4AE"}

# Уровень доказательности по типу публикации. Намеренно грубо: это ось для
# раскладки, а не оценка качества. Подписано в интерфейсе.
LEVELS = {
    "meta": 3.0,      # мета-анализ / систематический обзор
    "review": 2.4,    # обзор
    "guideline": 2.0,  # нормативный документ
    "rct": 1.0,       # первичное исследование
    "cohort": 1.0,
    "case": 0.2,      # описание случая
    "paper": 1.0,
}
TYPE_LABELS = {
    "meta": "Мета-анализ",
    "review": "Обзор",
    "guideline": "Клиническая рекомендация",
    "rct": "Рандомизированное исследование",
    "cohort": "Когортное исследование",
    "case": "Описание случая",
    "paper": "Публикация",
}

MIN_YEAR, MAX_YEAR = 1990, 2030


def normalize_id(value: str) -> str:
    """Привести идентификатор к сравнимому виду: DOI, PMID, OpenAlex.

    Один и тот же источник может прийти как `https://openalex.org/W123`,
    `W123` или `doi:10.1/x`. Без нормализации рёбра не находятся, и граф
    молча оказывается пустым — это худший вид ошибки.
    """
    text = str(value or "").strip().strip("<>").casefold()
    if not text:
        return ""
    text = re.sub(r"^https?://(dx\.)?doi\.org/", "doi:", text)
    text = re.sub(r"^https?://(www\.)?openalex\.org/", "", text)
    text = re.sub(r"^https?://pubmed\.ncbi\.nlm\.nih\.gov/", "pmid:", text)
    if text.startswith("doi:"):
        return "doi:" + text[4:].strip()
    if text.startswith("pmid:"):
        return text
    if re.fullmatch(r"w\d{5,}", text):
        return text
    if re.fullmatch(r"\d+", text):
        # PMID — целое число; приводим к одному виду, иначе 91001 и pmid:91001
        # не совпадут и ребро молча исчезнет.
        return f"pmid:{text}"
    if text.startswith("10."):
        return f"doi:{text}"
    return text


def _record_ids(record: dict[str, Any]) -> set[str]:
    """Все написания идентификатора одной записи."""
    raw = [
        record.get("identifier"),
        record.get("doi"),
        record.get("pmid"),
        record.get("openalex_id"),
        record.get("url"),
    ]
    ids = {normalize_id(str(value)) for value in raw if value}
    ids.discard("")
    # identifier вида "pubmed:91001" и "pmid:91001" должны совпасть
    for value in list(ids):
        if value.startswith("pubmed:"):
            ids.add("pmid:" + value.split(":", 1)[1])
    return ids


def _display_id(record: dict[str, Any]) -> str:
    for value in _record_ids(record):
        if value.startswith(("pmid:", "doi:", "w")):
            return value
    ids = _record_ids(record)
    return sorted(ids)[0] if ids else ""


def _kind(record: dict[str, Any]) -> str:
    kind = str(record.get("kind") or "").casefold()
    source = str(record.get("source") or "").casefold()
    if source == "minzdrav" or kind in {"guideline", "recommendation"}:
        return "guideline"
    if kind in LEVELS:
        return kind
    if "meta" in kind:
        return "meta"
    if "review" in kind:
        return "review"
    if kind in {"rct", "randomized"}:
        return "rct"
    if "cohort" in kind or "observational" in kind:
        return "cohort"
    if "case" in kind:
        return "case"
    return "paper"


def _year(record: dict[str, Any]) -> int | None:
    match = re.search(r"(19|20)\d{2}", str(record.get("published") or record.get("version") or ""))
    if not match:
        return None
    value = int(match.group(0))
    return value if MIN_YEAR <= value <= MAX_YEAR else None


def _direction(record: dict[str, Any]) -> str:
    """Направление по лексике — то же правило, что в карте противоречий."""
    from contradictions import direction_of

    return direction_of(f"{record.get('title', '')}. {record.get('abstract', '')}")


def build_citation_graph(
    records: Sequence[dict[str, Any]],
    *,
    max_nodes: int = 200,
    include_external: bool = True,
) -> dict[str, Any]:
    """Построить граф цитирований внутри выборки.

    `include_external=True` добавляет цитируемые работы, которых нет в выборке:
    это честно показывает, что ссылки ведут наружу, а не обрываются.
    """
    by_id: dict[str, dict[str, Any]] = {}
    aliases: dict[str, str] = {}
    for record in records:
        display = _display_id(record)
        if not display:
            continue
        by_id[display] = record
        for alias in _record_ids(record):
            aliases[alias] = display

    edges: dict[tuple[str, str], dict[str, Any]] = {}
    external: dict[str, dict[str, Any]] = {}
    incoming: dict[str, int] = {key: 0 for key in by_id}

    def resolve(value: str) -> str:
        normalized = normalize_id(value)
        return aliases.get(normalized, normalized)

    for source_id, record in by_id.items():
        references = record.get("referenced_works") or record.get("references") or []
        if isinstance(references, str):
            references = [part.strip() for part in references.split(",") if part.strip()]
        for reference in list(references)[:60]:
            target = resolve(str(reference))
            if not target or target == source_id:
                continue
            if target in by_id:
                key = (source_id, target)
                if key not in edges:
                    edges[key] = {
                        "source": source_id,
                        "target": target,
                        "type": "cites",
                        "color": LINK_COLORS["cites"],
                        "relation_basis": "Список ссылок источника (OpenAlex referenced_works / DOI)",
                    }
                    incoming[target] = incoming.get(target, 0) + 1
            elif include_external:
                external.setdefault(
                    target,
                    {
                        "id": target,
                        "type": "paper",
                        "label": target,
                        "color": "#BDBDBD",
                        "value": 1.4,
                        "external": True,
                        "details": [{"label": "Где", "value": "Вне выборки — цитируется, но не загружен"}],
                    },
                )
                edges.setdefault(
                    (source_id, target),
                    {
                        "source": source_id,
                        "target": target,
                        "type": "cites",
                        "color": LINK_COLORS["shared_reference"],
                        "relation_basis": "Ссылка на работу, которой нет в выборке",
                    },
                )

    # Общий источник цитирования связывает работы, которые формально не
    # ссылаются друг на друга. Это слабая связь, поэтому отдельный тип ребра.
    cited_by: dict[str, set[str]] = {}
    for source_id, target in edges:
        if target in by_id:
            cited_by.setdefault(target, set()).add(source_id)

    nodes: list[dict[str, Any]] = []
    for node_id, record in list(by_id.items())[:max_nodes]:
        kind = _kind(record)
        year = _year(record)
        direction = _direction(record)
        citations = record.get("cited_by_count")
        try:
            citations_value = int(citations) if citations is not None else None
        except (TypeError, ValueError):
            citations_value = None
        nodes.append(
            {
                "id": node_id,
                "type": kind,
                "label": str(record.get("title") or node_id)[:120],
                "color": NODE_COLORS.get(kind, NODE_COLORS["paper"]),
                "value": 2.0 + min(3.0, math.log1p(max(0, incoming.get(node_id, 0))) * 1.2),
                "year": year,
                "level": LEVELS.get(kind, 1.0),
                "direction": direction,
                "incoming_citations": incoming.get(node_id, 0),
                "citation_count": citations_value,
                "summary": str(record.get("abstract") or "")[:600],
                "details": _details(
                    Тип=TYPE_LABELS.get(kind, kind),
                    Год=str(year or "не указан"),
                    Уровень="оценка по типу публикации, не по качеству",
                    Источник=str(record.get("source") or ""),
                    Авторы=str(record.get("authors") or "")[:200],
                    Цитирований_в_источнике=(str(citations_value) if citations_value is not None else "метрика не передана"),
                    Ссылок_внутри_выборки=str(incoming.get(node_id, 0)),
                    Направление=direction,
                ),
            }
        )

    if include_external:
        for _node_id, node in list(external.items())[:120]:
            if len(nodes) >= max_nodes:
                break
            nodes.append(node)

    links = list(edges.values())
    included = {node["id"] for node in nodes}
    links = [link for link in links if link["source"] in included and link["target"] in included]

    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "kind": "citations",
            "node_count": len(nodes),
            "link_count": len(links),
            "external_count": len(external),
            "max_incoming": max(incoming.values()) if incoming else 0,
            "hub": max(incoming, key=incoming.get) if incoming and max(incoming.values()) > 0 else "",
            "with_references": sum(1 for record in by_id.values() if record.get("referenced_works") or record.get("references")),
            "horizontal": "X — направление эффекта (согласие), Y — год, Z — уровень доказательности",
            "note": "Рёбра строятся только по идентификаторам из списка ссылок. Отсутствие ребра не означает отсутствие цитирования. "
                    "Входящие цитирования считаются внутри выборки, это не мировая цитируемость.",
        },
    }


def _details(**pairs: Any) -> list[dict[str, str]]:
    return [
        {"label": label.replace("_", " "), "value": str(value)}
        for label, value in pairs.items()
        if value not in (None, "", "None")
    ]


def hub_summary(graph: dict[str, Any], *, limit: int = 5) -> list[dict[str, Any]]:
    """Работы с наибольшим числом входящих ссылок внутри выборки."""
    nodes = {node["id"]: node for node in graph.get("nodes", [])}
    ranked = sorted(
        (node for node in graph.get("nodes", []) if node.get("incoming_citations")),
        key=lambda node: (-node.get("incoming_citations", 0), node.get("label", "")),
    )[:limit]
    return [
        {
            "id": node["id"],
            "label": node.get("label", ""),
            "type": TYPE_LABELS.get(node.get("type", ""), node.get("type", "")),
            "year": node.get("year"),
            "incoming": node.get("incoming_citations", 0),
            "citation_count": node.get("citation_count"),
            "direction": node.get("direction"),
        }
        for node in ranked
        if node["id"] in nodes
    ]


def ancestors(graph: dict[str, Any], node_id: str, *, depth: int = 3) -> list[str]:
    """Кого цитирует работа, транзитивно — общий предок = общий фундамент."""
    reverse: dict[str, list[str]] = {}
    for link in graph.get("links", []):
        if link.get("type") == "cites":
            reverse.setdefault(link["source"], []).append(link["target"])
    seen: set[str] = set()
    frontier = [node_id]
    for _ in range(max(1, depth)):
        next_frontier: list[str] = []
        for current in frontier:
            for parent in reverse.get(current, []):
                if parent not in seen:
                    seen.add(parent)
                    next_frontier.append(parent)
        frontier = next_frontier
        if not frontier:
            break
    return sorted(seen)


def shared_foundation(graph: dict[str, Any], left: str, right: str) -> list[str]:
    """Общие цитируемые работы: если они есть, расхождение опирается на один фундамент."""
    return sorted(set(ancestors(graph, left)) & set(ancestors(graph, right)))


def iter_reference_fields(records: Iterable[dict[str, Any]]) -> list[str]:
    """Диагностика: у скольких записей вообще есть список ссылок."""
    return [str(record.get("identifier") or "") for record in records if record.get("referenced_works") or record.get("references")]
