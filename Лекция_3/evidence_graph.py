"""Построение компактного графа сущностей с указанием происхождения связей."""

from __future__ import annotations

import hashlib
import math
import re
from typing import Any

from evidence_labels import intervention_type_ru, study_phase_ru, study_type_ru, trial_status_ru

NODE_COLORS = {
    "trial": "#007F8B",
    "paper": "#E56B12",
    "author": "#5B4BB7",
    "intervention": "#C33472",
    "condition": "#4E8700",
}
MAX_TRIALS = 1000
MAX_PAPERS = 250
MAX_AUTHORS_PER_PAPER = 10
MAX_GRAPH_NODES = 20000
LINK_STRENGTH = {
    "trial_publication": (1.0, "Точная связь по номеру NCT", "#0072CE"),
    "authored_by": (0.95, "Автор сопоставлен по идентификатору OpenAlex", "#6A1B9A"),
    "author_name_unmatched": (0.55, "Имя автора из записи; личность не подтверждена", "#D81B60"),
    "registered_intervention": (0.82, "Поле реестровой записи", "#009688"),
    "registered_condition": (0.82, "Поле реестровой записи", "#F57C00"),
    "cites": (0.9, "Цитирование указано в OpenAlex", "#303F9F"),
}
QUERY_COLORS = (
    "#1565C0",
    "#C62828",
    "#2E7D32",
    "#8E24AA",
    "#EF6C00",
    "#00838F",
    "#AD1457",
    "#827717",
    "#4527A0",
    "#6D4C41",
)


def _stable_id(prefix: str, value: str) -> str:
    digest = hashlib.sha256(value.encode("utf-8", errors="replace")).hexdigest()[:18]
    return f"{prefix}:{digest}"


def _text(value: Any, maximum: int = 1200) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()[:maximum]


def _details(**pairs) -> list[dict[str, str]]:
    return [{"label": label, "value": _text(value, 350)} for label, value in pairs.items() if _text(value, 350)]


def _matched_query_terms(trial: dict, query_terms: list[str]) -> list[str]:
    search_text = " ".join(
        [
            _text(trial.get("title"), 500),
            _text(trial.get("summary"), 1800),
            *(_text(value, 300) for value in (trial.get("conditions_list") or [])),
            *(
                _text(value.get("name"), 300) if isinstance(value, dict) else _text(value, 300)
                for value in (trial.get("interventions_list") or [])
            ),
        ]
    ).casefold()
    return [
        term
        for term in query_terms
        if re.search(rf"(?<!\w){re.escape(term.casefold())}(?!\w)", search_text)
    ]


def _paper_identity(paper: dict) -> str:
    return (
        _text(paper.get("pmid"), 64)
        or _text(paper.get("doi"), 200)
        or _text(paper.get("identifier"), 200)
    ).casefold()


def _add_node(nodes: dict[str, dict], node: dict, *, max_nodes: int = MAX_GRAPH_NODES) -> bool:
    existing = nodes.get(node["id"])
    if existing is None:
        if len(nodes) >= max_nodes:
            return False
        nodes[node["id"]] = node
    else:
        for key, value in node.items():
            if existing.get(key) in (None, "", [], 0) and value not in (None, "", [], 0):
                existing[key] = value
    return True


def _add_link(links: dict[tuple[str, str, str], dict], source: str, target: str, kind: str) -> None:
    if source == target:
        return
    strength, strength_label, strength_color = LINK_STRENGTH[kind]
    key = (source, target, kind)
    links.setdefault(
        key,
        {
            "source": source,
            "target": target,
            "type": kind,
            "color": strength_color,
            "strength": strength,
            "strength_label": strength_label,
        },
    )


def _author_nodes(
    paper: dict,
    paper_id: str,
    nodes: dict[str, dict],
    links: dict,
    *,
    max_nodes: int,
) -> None:
    structured = paper.get("authors_identified") or []
    if structured:
        for index, author in enumerate(structured[:MAX_AUTHORS_PER_PAPER], start=1):
            if not isinstance(author, dict):
                continue
            openalex_id = _text(author.get("id"), 200)
            name = _text(author.get("name"), 160)
            if not name:
                continue
            author_id = f"author:{openalex_id}" if openalex_id else _stable_id("author-unverified", f"{paper_id}:{index}:{name}")
            verified = bool(openalex_id)
            institution_text = ", ".join(_text(value, 100) for value in (author.get("institutions") or [])[:4])
            node = {
                "id": author_id,
                "type": "author",
                "label": name,
                "color": NODE_COLORS["author"],
                "value": 1.25,
                "identity_note": "Записи объединены по устойчивому идентификатору OpenAlex; это не оценка вклада автора."
                if verified
                else "Имя найдено, но устойчивый ID автора отсутствует; совпадения имён не объединяются.",
                "url": openalex_id if openalex_id.startswith("https://openalex.org/") else "",
                "details": _details(
                    **{
                        "Идентификатор OpenAlex" if verified else "Идентификация": openalex_id or "не подтверждена",
                        "ORCID": author.get("orcid"),
                        "Организации (OpenAlex)": institution_text,
                    }
                ),
            }
            if not _add_node(nodes, node, max_nodes=max_nodes):
                continue
            _add_link(links, paper_id, author_id, "authored_by" if verified else "author_name_unmatched")
        return

    # В этой выдаче PubMed не даёт устойчивых идентификаторов авторов.
    # Оставляем каждое имя при его статье, не объединяя возможных тёзок.
    for index, name in enumerate((paper.get("authors_list") or [])[:MAX_AUTHORS_PER_PAPER], start=1):
        name = _text(name, 160)
        if not name:
            continue
        author_id = _stable_id("author-unverified", f"{paper_id}:{index}:{name.casefold()}")
        if not _add_node(
            nodes,
            {
                "id": author_id,
                "type": "author",
                "label": name,
                "color": NODE_COLORS["author"],
                "value": 1.1,
                "identity_note": "Имя взято из PubMed. Идентичность автора не сопоставлялась; одинаковые имена не объединены.",
                "details": _details(Идентификация="не сопоставлена"),
            },
            max_nodes=max_nodes,
        ):
            continue
        _add_link(links, paper_id, author_id, "author_name_unmatched")


def build_demo_evidence_graph() -> dict:
    """Собрать учебный граф с вымышленными данными для проверки интерфейса."""
    nodes = [
        {
            "id": "demo-trial",
            "type": "trial",
            "label": "Пример клинического исследования",
            "color": NODE_COLORS["trial"],
            "value": 3.5,
            "summary": "Учебная вершина для проверки вращения, масштаба и карточки сведений.",
            "details": _details(Источник="Демонстрационные данные", Статус="Не реальное исследование"),
        },
        {
            "id": "demo-paper",
            "type": "paper",
            "label": "Пример научной публикации",
            "color": NODE_COLORS["paper"],
            "value": 2.1,
            "summary": "Эта публикация вымышлена и не является медицинским доказательством.",
            "details": _details(Источник="Демонстрационные данные", Ограничение="Не реальная статья"),
        },
        {
            "id": "demo-author",
            "type": "author",
            "label": "Автор (пример)",
            "color": NODE_COLORS["author"],
            "value": 1.1,
            "identity_note": "Вымышленная вершина для демонстрации графа.",
            "details": _details(Источник="Демонстрационные данные"),
        },
        {
            "id": "demo-intervention",
            "type": "intervention",
            "label": "Препарат (пример)",
            "color": NODE_COLORS["intervention"],
            "value": 1.8,
            "details": _details(Источник="Демонстрационные данные", Примечание="Не реальный препарат"),
        },
        {
            "id": "demo-condition",
            "type": "condition",
            "label": "Изучаемое состояние (пример)",
            "color": NODE_COLORS["condition"],
            "value": 1.6,
            "details": _details(Источник="Демонстрационные данные"),
        },
    ]
    links = [
        {"source": "demo-trial", "target": "demo-paper", "type": "trial_publication", "color": LINK_STRENGTH["trial_publication"][2], "strength": LINK_STRENGTH["trial_publication"][0], "strength_label": LINK_STRENGTH["trial_publication"][1]},
        {"source": "demo-paper", "target": "demo-author", "type": "author_name_unmatched", "color": LINK_STRENGTH["author_name_unmatched"][2], "strength": LINK_STRENGTH["author_name_unmatched"][0], "strength_label": LINK_STRENGTH["author_name_unmatched"][1]},
        {"source": "demo-trial", "target": "demo-intervention", "type": "registered_intervention", "color": LINK_STRENGTH["registered_intervention"][2], "strength": LINK_STRENGTH["registered_intervention"][0], "strength_label": LINK_STRENGTH["registered_intervention"][1]},
        {"source": "demo-trial", "target": "demo-condition", "type": "registered_condition", "color": LINK_STRENGTH["registered_condition"][2], "strength": LINK_STRENGTH["registered_condition"][0], "strength_label": LINK_STRENGTH["registered_condition"][1]},
    ]
    return {
        "nodes": nodes,
        "links": links,
        "meta": {
            "trial_count": 1,
            "paper_count": 1,
            "node_count": len(nodes),
            "link_count": len(links),
            "max_papers": MAX_PAPERS,
            "max_nodes": MAX_GRAPH_NODES,
            "node_limit_reached": False,
            "query_term_colors": {},
            "truncated_papers": 0,
        },
    }


def build_evidence_graph(
    radar,
    *,
    max_papers: int = MAX_PAPERS,
    max_nodes: int = MAX_GRAPH_NODES,
) -> dict:
    """Собрать ограниченный по размеру граф, сохранив происхождение связей."""
    max_papers = max(1, min(int(max_papers), MAX_PAPERS))
    max_nodes = max(1, min(int(max_nodes), MAX_GRAPH_NODES))
    query_terms = [
        text for term in (getattr(radar, "query_terms", []) or []) if (text := _text(term, 200))
    ]
    query_term_colors = {
        term: QUERY_COLORS[index % len(QUERY_COLORS)] for index, term in enumerate(query_terms) if term
    }
    nodes: dict[str, dict] = {}
    links: dict[tuple[str, str, str], dict] = {}
    trial_papers: list[tuple[str, dict]] = []
    trial_count = 0

    for link in list(getattr(radar, "trials", []) or [])[:MAX_TRIALS]:
        trial = link.trial
        nct = _text(trial.get("trial_id"), 32)
        if not re.fullmatch(r"NCT\d{8}", nct, flags=re.IGNORECASE):
            continue
        trial_id = f"trial:{nct.upper()}"
        summary = _text(trial.get("summary"), 1800)
        matched_terms = _matched_query_terms(trial, query_terms)
        query_color = query_term_colors.get(matched_terms[0], "") if matched_terms else ""
        if not _add_node(
            nodes,
            {
                "id": trial_id,
                "type": "trial",
                "label": _text(trial.get("title"), 240) or nct,
                "color": NODE_COLORS["trial"],
                "value": 3.5,
                "url": _text(trial.get("url"), 500),
                "summary": summary,
                "query_terms": matched_terms,
                "query_color": query_color,
                "details": _details(
                    NCT=nct,
                    **{"Совпавшие поисковые термины": ", ".join(matched_terms)},
                    Статус=trial_status_ru(trial.get("study_status")),
                    Фаза=study_phase_ru(trial.get("study_phases")),
                    Тип=study_type_ru(trial.get("study_type")),
                    **{
                        "Первое размещение": trial.get("published"),
                        "Основной этап завершён": trial.get("primary_completion_date"),
                        "Результаты в реестре": "Да" if trial.get("has_results") else "Нет / не указано",
                    },
                ),
            },
            max_nodes=max_nodes,
        ):
            break
        trial_count += 1

        for condition in (trial.get("conditions_list") or [])[:8]:
            label = _text(condition, 140)
            if not label:
                continue
            condition_id = _stable_id("condition", label.casefold())
            if not _add_node(
                nodes,
                {
                    "id": condition_id,
                    "type": "condition",
                    "label": label,
                    "color": NODE_COLORS["condition"],
                    "value": 1.6,
                    "details": _details(Происхождение="условие из записи ClinicalTrials.gov"),
                },
                max_nodes=max_nodes,
            ):
                continue
            _add_link(links, trial_id, condition_id, "registered_condition")

        for intervention in (trial.get("interventions_list") or [])[:10]:
            if isinstance(intervention, dict):
                label = _text(intervention.get("name"), 140)
                kind = intervention_type_ru(_text(intervention.get("type"), 80))
            else:
                label, kind = _text(intervention, 140), ""
            if not label:
                continue
            intervention_id = _stable_id("intervention", label.casefold())
            if not _add_node(
                nodes,
                {
                    "id": intervention_id,
                    "type": "intervention",
                    "label": label,
                    "color": NODE_COLORS["intervention"],
                    "value": 1.8,
                    "details": _details(
                        Тип=kind,
                        Происхождение="название вмешательства из записи ClinicalTrials.gov",
                    ),
                },
                max_nodes=max_nodes,
            ):
                continue
            _add_link(links, trial_id, intervention_id, "registered_intervention")

        for paper in link.publications:
            trial_papers.append((trial_id, paper))

    distinct_papers = {_paper_identity(paper) for _, paper in trial_papers} - {""}
    paper_node_by_openalex_id: dict[str, str] = {}
    paper_node_by_identity: dict[str, str] = {}
    included_papers = 0
    for trial_id, paper in trial_papers:
        identity_key = _paper_identity(paper)
        if not identity_key:
            continue
        paper_id = paper_node_by_identity.get(identity_key)
        trial_node = nodes.get(trial_id, {})
        if paper_id is None:
            if included_papers >= max_papers or len(nodes) >= max_nodes:
                break
            paper_id = _stable_id("paper", identity_key)
            paper_node_by_identity[identity_key] = paper_id
            included_papers += 1
            citation_count = paper.get("cited_by_count")
            try:
                citation_count = max(0, int(citation_count)) if citation_count is not None else None
            except (TypeError, ValueError):
                citation_count = None
            openalex_id = _text(paper.get("openalex_work_id"), 200)
            if openalex_id:
                paper_node_by_openalex_id[openalex_id.rsplit("/", 1)[-1]] = paper_id
            if not _add_node(
                nodes,
                {
                    "id": paper_id,
                    "type": "paper",
                    "label": _text(paper.get("title"), 260) or "Публикация без названия",
                    "color": NODE_COLORS["paper"],
                    "value": 2.1 + min(4.8, 0.85 * math.log1p(citation_count or 0)),
                    "url": _text(paper.get("url"), 500),
                    "summary": _text(paper.get("abstract"), 1800),
                    "query_terms": list(trial_node.get("query_terms") or []),
                    "query_color": trial_node.get("query_color", ""),
                    "details": _details(
                        PMID=paper.get("pmid"),
                        DOI=paper.get("doi"),
                        Дата=paper.get("published"),
                        Журнал=paper.get("venue"),
                        Цитирования=(str(citation_count) if citation_count is not None else "нет метрики в источнике"),
                        **{"Источник числа цитирований": "OpenAlex" if citation_count is not None else "не получено"},
                    ),
                    "citation_count": citation_count,
                    "openalex_work_id": openalex_id,
                    "referenced_works": list(paper.get("referenced_works") or []),
                },
                max_nodes=max_nodes,
            ):
                break
        paper_node = nodes.get(paper_id)
        if paper_node:
            paper_node["query_terms"] = list(
                dict.fromkeys([*(paper_node.get("query_terms") or []), *(trial_node.get("query_terms") or [])])
            )
            if not paper_node.get("query_color"):
                paper_node["query_color"] = trial_node.get("query_color", "")
        _add_link(links, trial_id, paper_id, "trial_publication")
        _author_nodes(paper, paper_id, nodes, links, max_nodes=max_nodes)

    # Добавляем цитирование только если обе работы есть на карте и OpenAlex
    # явно сообщает эту связь; совместное упоминание не считается цитированием.
    for node in list(nodes.values()):
        if node.get("type") != "paper":
            continue
        source_id = node.get("id")
        for cited_work in node.get("referenced_works") or []:
            cited_id = paper_node_by_openalex_id.get(str(cited_work).rsplit("/", 1)[-1])
            if cited_id:
                _add_link(links, source_id, cited_id, "cites")

    for edge in links.values():
        source_node = nodes.get(edge["source"], {})
        target_node = nodes.get(edge["target"], {})
        endpoints = (source_node, target_node)
        attributed_node = next(
            (node for node in endpoints if node.get("type") == "trial" and node.get("query_color")),
            None,
        ) or next((node for node in endpoints if node.get("query_color")), None)
        if attributed_node:
            edge["color"] = attributed_node["query_color"]
            edge["query_terms"] = list(attributed_node.get("query_terms") or [])
            for endpoint in endpoints:
                endpoint["query_terms"] = list(
                    dict.fromkeys([*(endpoint.get("query_terms") or []), *edge["query_terms"]])
                )
                if not endpoint.get("query_color"):
                    endpoint["query_color"] = attributed_node["query_color"]
        else:
            edge["color"] = "#747D79"
            edge["query_terms"] = []

    return {
        "nodes": list(nodes.values()),
        "links": list(links.values()),
        "meta": {
            "trial_count": trial_count,
            "paper_count": included_papers,
            "node_count": len(nodes),
            "link_count": len(links),
            "max_papers": max_papers,
            "max_nodes": max_nodes,
            "node_limit_reached": len(nodes) >= max_nodes,
            "query_term_colors": query_term_colors,
            "truncated_papers": max(0, len(distinct_papers) - included_papers),
        },
    }
