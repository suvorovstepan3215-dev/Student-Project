"""Построение компактного графа сущностей с указанием происхождения связей."""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from typing import Any

from evidence_labels import (
    article_type_ru,
    intervention_type_ru,
    study_phase_ru,
    study_type_ru,
    trial_status_ru,
)
from evidence_relevance import match_query_terms, normalize_match_text

NODE_COLORS = {
    "trial": "#007F8B",
    "paper": "#E56B12",
    "author": "#5B4BB7",
    "intervention": "#C33472",
    "condition": "#4E8700",
    "outcome": "#0072CE",
}
MAX_TRIALS = 1000
MAX_PAPERS = 250
MAX_AUTHORS_PER_PAPER = 10
MAX_OUTCOMES_PER_TRIAL = 20
MAX_GRAPH_NODES = 20000
RELATION_BASIS = {
    "trial_publication": "Точное совпадение номера NCT в записи PubMed",
    "authored_by": "Идентификатор автора OpenAlex в записи публикации",
    "author_name_unmatched": "Имя автора указано в публикации; личность не сопоставлена",
    "registered_intervention": "Поле вмешательств ClinicalTrials.gov",
    "registered_condition": "Поле состояний ClinicalTrials.gov",
    "reported_outcome": "Раздел результатов ClinicalTrials.gov",
    "cites": "Список ссылок OpenAlex",
}
RELATION_COLORS = {
    "trial_publication": "#0072CE",
    "authored_by": "#6A1B9A",
    "author_name_unmatched": "#D81B60",
    "registered_intervention": "#009688",
    "registered_condition": "#F57C00",
    "reported_outcome": "#00A3A3",
    "cites": "#303F9F",
}
CONDITION_ALIASES = {
    "type 2 diabetes": "type 2 diabetes mellitus",
    "type 2 diabetes mellitus": "type 2 diabetes mellitus",
    "diabetes mellitus type 2": "type 2 diabetes mellitus",
    "diabetes mellitus type ii": "type 2 diabetes mellitus",
    "type ii diabetes": "type 2 diabetes mellitus",
    "type ii diabetes mellitus": "type 2 diabetes mellitus",
    "t2d": "type 2 diabetes mellitus",
    "t2dm": "type 2 diabetes mellitus",
    "сахарный диабет 2 типа": "type 2 diabetes mellitus",
    "сд2": "type 2 diabetes mellitus",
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


def _canonical_entity_label(label: str, entity_type: str) -> str:
    normalized = normalize_match_text(label)
    if entity_type == "condition":
        return CONDITION_ALIASES.get(normalized, normalized)
    # Drug aliases, salt forms and formulations are intentionally not collapsed.
    return normalized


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
            if key == "source_labels" and value:
                existing[key] = list(dict.fromkeys([*existing.get(key, []), *value]))
            elif existing.get(key) in (None, "", [], 0) and value not in (None, "", [], 0):
                existing[key] = value
    return True


def _add_link(links: dict[tuple[str, str, str], dict], source: str, target: str, kind: str) -> None:
    if source == target:
        return
    key = (source, target, kind)
    links.setdefault(
        key,
        {
            "source": source,
            "target": target,
            "type": kind,
            "relation_basis": RELATION_BASIS[kind],
            "color": RELATION_COLORS[kind],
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
        {
            "id": "demo-outcome",
            "type": "outcome",
            "label": "Исход из раздела результатов (пример)",
            "color": NODE_COLORS["outcome"],
            "value": 1.8,
            "details": _details(Источник="Демонстрационные данные", Ограничение="Не реальный клинический результат"),
        },
    ]
    links = []
    _add_link(links_by_key := {}, "demo-trial", "demo-paper", "trial_publication")
    _add_link(links_by_key, "demo-paper", "demo-author", "author_name_unmatched")
    _add_link(links_by_key, "demo-trial", "demo-intervention", "registered_intervention")
    _add_link(links_by_key, "demo-trial", "demo-condition", "registered_condition")
    _add_link(links_by_key, "demo-trial", "demo-outcome", "reported_outcome")
    links = list(links_by_key.values())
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
        matched_terms, match_fields = match_query_terms(trial, query_terms)
        query_color = query_term_colors.get(matched_terms[0], "") if matched_terms else ""
        result_measures = trial.get("outcome_measures") or []
        if not isinstance(result_measures, list):
            result_measures = []
        outcome_match_summary = "; ".join(
            str(item.get("title") or "") for item in result_measures[:5] if isinstance(item, dict)
        )
        eligibility = trial.get("eligibility") or {}
        eligibility_parts = []
        sex = _text(eligibility.get("sex"), 40)
        if sex:
            eligibility_parts.append(f"пол: {sex}")
        min_age = _text(eligibility.get("minimum_age"), 40)
        max_age = _text(eligibility.get("maximum_age"), 40)
        if min_age or max_age:
            eligibility_parts.append(f"возраст: {min_age or '?'}–{max_age or '?'}")
        healthy = eligibility.get("healthy_volunteers")
        if healthy is True:
            eligibility_parts.append("здоровые добровольцы: да")
        elif healthy is False:
            eligibility_parts.append("здоровые добровольцы: нет")
        countries = trial.get("countries") or []
        countries_text = ", ".join(_text(country, 60) for country in countries[:8])
        if len(countries) > 8:
            countries_text += f" (+{len(countries) - 8})"
        primary_outcomes = trial.get("primary_outcomes") or []
        primary_outcome_titles = "; ".join(
            _text(item.get("measure"), 180) for item in primary_outcomes[:3] if isinstance(item, dict) and item.get("measure")
        )
        sponsor = _text(trial.get("sponsor"), 180)
        sponsor_class = _text(trial.get("sponsor_class"), 80)
        sponsor_text = sponsor
        if sponsor and sponsor_class:
            sponsor_text = f"{sponsor} ({sponsor_class})"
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
                "query_match_fields": match_fields,
                "query_color": query_color,
                "details": _details(
                    NCT=nct,
                    **{"Совпавшие поисковые термины": ", ".join(matched_terms) or "Явного текстового совпадения не найдено"},
                    **{"Поля совпадения": "; ".join(f"{term}: {', '.join(fields)}" for term, fields in match_fields.items())},
                    Статус=trial_status_ru(trial.get("study_status")),
                    Фаза=study_phase_ru(trial.get("study_phases")),
                    Тип=study_type_ru(trial.get("study_type")),
                    **{
                        "Спонсор / организатор": sponsor_text,
                        "Первое размещение": trial.get("published"),
                        "Дата начала": trial.get("study_start_date"),
                        "Основной этап завершён": trial.get("primary_completion_date"),
                        "Дата завершения": trial.get("completion_date"),
                        "Размер выборки (регистрация)": trial.get("enrollment_count"),
                        "Тип набора": trial.get("enrollment_type"),
                        "Критерии включения (кратко)": "; ".join(eligibility_parts),
                        "Страны / центры": (f"{countries_text}" + (f" · площадок: {trial.get('location_count')}" if trial.get("location_count") else "")) if (countries_text or trial.get("location_count")) else "",
                        "Первичные исходы по протоколу": primary_outcome_titles,
                        "Первичные исходы в реестре": outcome_match_summary,
                        "Результаты в реестре": "Да" if trial.get("has_results") else "Нет / не указано",
                        "Навигация": "Проверьте дизайн, популяцию, исходы и первоисточник перед интерпретацией.",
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
            canonical = _canonical_entity_label(label, "condition")
            condition_id = _stable_id("condition", canonical)
            display_label = "Type 2 diabetes mellitus" if canonical == "type 2 diabetes mellitus" else label
            if not _add_node(
                nodes,
                {
                    "id": condition_id,
                    "type": "condition",
                    "label": display_label,
                    "source_labels": [label],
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
            canonical = _canonical_entity_label(label, "intervention")
            intervention_id = _stable_id("intervention", canonical)
            if not _add_node(
                nodes,
                {
                    "id": intervention_id,
                    "type": "intervention",
                    "label": label,
                    "source_labels": [label],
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

        for outcome_index, measure in enumerate(result_measures[:MAX_OUTCOMES_PER_TRIAL], start=1):
            if not isinstance(measure, dict) or not _text(measure.get("title"), 350):
                continue
            outcome_title = _text(measure.get("title"), 350)
            outcome_id = _stable_id("outcome", f"{trial_id}:{outcome_index}:{normalize_match_text(outcome_title)}")
            analyses = "; ".join(_text(value, 180) for value in measure.get("analyses", [])[:5])
            measurements = "; ".join(_text(value, 180) for value in measure.get("measurements", [])[:8])
            outcome_added = _add_node(
                nodes,
                {
                    "id": outcome_id,
                    "type": "outcome",
                    "label": outcome_title,
                    "color": NODE_COLORS["outcome"],
                    "value": 1.8,
                    "query_terms": matched_terms,
                    "query_color": query_color,
                    "details": _details(
                        Тип=measure.get("type"),
                        **{"Срок измерения": measure.get("time_frame")},
                        **{"Единица измерения": measure.get("unit_of_measure")},
                        **{"Статус отчётности": measure.get("reporting_status")},
                        **{"Описание исхода": measure.get("description")},
                        **{"Анализы и статистики, как сообщены в реестре": analyses},
                        **{"Измерения по группам, как сообщены в реестре": measurements},
                        **{"Источник": "Раздел результатов ClinicalTrials.gov"},
                    ),
                },
                max_nodes=max_nodes,
            )
            if not outcome_added:
                break
            _add_link(links, trial_id, outcome_id, "reported_outcome")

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
            article_types = [article_type_ru(value) for value in (paper.get("article_types") or []) if _text(value, 120)]
            authors_short = _text(paper.get("authors"), 260)
            if not authors_short:
                authors_short = ", ".join(_text(a, 80) for a in (paper.get("authors_list") or [])[:6])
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
                        Авторы=authors_short,
                        **{"Тип публикации": ", ".join(article_types[:4])},
                        Цитирования=(str(citation_count) if citation_count is not None else "нет метрики в источнике"),
                        **{"Источник числа цитирований": "OpenAlex" if citation_count is not None else "не получено"},
                        Навигация="Откройте первоисточник и оцените дизайн, популяцию и ограничения исследования.",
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
            edge["query_terms"] = list(attributed_node.get("query_terms") or [])
            for endpoint in endpoints:
                endpoint["query_terms"] = list(
                    dict.fromkeys([*(endpoint.get("query_terms") or []), *edge["query_terms"]])
                )
                if not endpoint.get("query_color"):
                    endpoint["query_color"] = attributed_node["query_color"]
        else:
            edge["query_terms"] = []

    for node in nodes.values():
        source_labels = list(dict.fromkeys(node.get("source_labels") or []))
        if len(source_labels) > 1:
            node.setdefault("details", []).append({
                "label": "Объединённые исходные обозначения",
                "value": "; ".join(source_labels[:12]) + ("; …" if len(source_labels) > 12 else ""),
            })
        elif source_labels and source_labels[0] != node.get("label"):
            node.setdefault("details", []).append({
                "label": "Исходное обозначение в ClinicalTrials.gov",
                "value": source_labels[0],
            })

    trial_items = [item.trial for item in (getattr(radar, "trials", []) or [])]
    matched_trial_count = sum(bool(match_query_terms(item, query_terms)[0]) for item in trial_items)
    outcome_count = sum(node.get("type") == "outcome" for node in nodes.values())
    status_counts = Counter(_text(item.get("study_status"), 80) or "Не указан" for item in trial_items)
    registered_results_count = sum(bool(item.get("has_results")) for item in trial_items)
    linked_trial_ids = {edge["source"] for edge in links.values() if edge["type"] == "trial_publication"}
    condition_degrees = Counter(
        nodes[edge["target"]]["label"]
        for edge in links.values()
        if edge["type"] == "registered_condition" and edge["target"] in nodes
    )
    intervention_degrees = Counter(
        nodes[edge["target"]]["label"]
        for edge in links.values()
        if edge["type"] == "registered_intervention" and edge["target"] in nodes
    )
    return {
        "nodes": list(nodes.values()),
        "links": list(links.values()),
        "meta": {
            "trial_count": trial_count,
            "matched_trial_count": matched_trial_count,
            "unmatched_trial_count": max(0, trial_count - matched_trial_count),
            "registry_results_count": registered_results_count,
            "outcome_count": outcome_count,
            "trials_with_linked_publications": len(linked_trial_ids),
            "trial_status_counts": dict(status_counts),
            "top_conditions": [{"label": name, "count": count} for name, count in condition_degrees.most_common(8)],
            "top_interventions": [{"label": name, "count": count} for name, count in intervention_degrees.most_common(8)],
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
