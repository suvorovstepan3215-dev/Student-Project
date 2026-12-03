"""Transport-free MCP services. Searches do not read or write user history.

Read-only means no persistent user-state changes, not deterministic results:
external source contents and availability can change between identical calls.
"""

import json
from datetime import date
from typing import Optional

from drug_entity import expand_drug_terms, search_drug_dictionary
from drug_entity import resolve_drug_entity as _resolve_drug_entity
from evidence_graph import build_evidence_graph
from evidence_navigator import not_checked_summary
from evidence_radar import search_trial_publications
from scraper import SOURCE_NAMES, SOURCES, clean_sources, fetch_source, get_new_items
from summarizer import summarize_with_details
from utils import load_config, resolve_date_range
from validation import MAX_TEXT_LENGTH, bounded_int, clean_topics, parse_iso_date

SOURCE_DESCRIPTIONS = {
    "archive": "Internet Archive: книги, статьи, документы. Поиск фразами.",
    "arxiv": "arXiv: научные препринты и обновления версий. Поиск по всем полям.",
    "openalex": "OpenAlex: граф научных работ. Поиск по заголовку и аннотации.",
    "habr": "Habr: русскоязычные статьи и новости, ограниченная поисковая RSS-лента.",
    "europepmc": "Europe PMC: биомедицинские публикации EBI, аннотации, авторы, журнал. Новые записи первыми.",
    "minzdrav": "Каталог КР: официальный API или явно помеченное стороннее зеркало. Только метаданные; полный текст и клиническая актуальность не проверяются.",
    "pubmed": "PubMed / NCBI E-utilities: публикации NLM с PMID и доступными аннотациями; часть записей пересекается с Europe PMC.",
    "clinicaltrials": "ClinicalTrials.gov API v2: записи исследований и статусы; это реестр, не статья и не доказательство эффективности.",
    "crossref": "Crossref REST: DOI и библиографические метаданные; аннотации и клиническая оценка не гарантированы.",
}
SOURCE_QUERY_HINTS = {
    "archive": "Фраза целиком, например medical multi-agent.",
    "arxiv": "Слова темы без фиксированного порядка.",
    "openalex": "Слова темы без фиксированного порядка.",
    "habr": "Фраза целиком; глубина RSS ограничена источником.",
    "europepmc": "Английские фразы, например diabetes или histopathology.",
    "minzdrav": "Русское название или МКБ-10, например сахарный диабет / E11. API — дата публикации реестра, зеркало — только год пересмотра (всегда, даже для одного года).",
    "pubmed": "Английские или русские термины; поиск по заголовку/аннотации и датам публикации.",
    "clinicaltrials": "Термины по заболеваниям/вмешательствам; дата записи — дата первого размещения.",
    "crossref": "Библиографические термины; даты могут иметь точность только до года.",
}


def list_sources_catalog() -> dict:
    return {
        "sources": [
            {
                "id": sid,
                "name": SOURCE_NAMES[sid],
                "description": SOURCE_DESCRIPTIONS[sid],
                "query_hint": SOURCE_QUERY_HINTS[sid],
            }
            for sid in SOURCES
        ],
        "limits": {
            "topics": 10,
            "topic_length": 200,
            "rows_per_source": 100,
            "summary_text_length": MAX_TEXT_LENGTH,
        },
    }


def parse_date(value: Optional[str], field: str) -> Optional[date]:
    return parse_iso_date(value, field)


def resolve_dates(date_from: Optional[str] = None, date_to: Optional[str] = None) -> tuple[date, date]:
    return resolve_date_range(
        date_from=parse_date(date_from, "date_from"), date_to=parse_date(date_to, "date_to")
    )


def search_source(
    source_id: str,
    topics: list[str],
    rows: int = 20,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict:
    clean_sources([source_id])
    topics = clean_topics(topics)
    bounded_int(rows, "rows", 1, 100)
    start, end = resolve_dates(date_from, date_to)
    items = fetch_source(source_id, topics, rows, start, end)
    return {
        "source": source_id,
        "source_name": SOURCE_NAMES[source_id],
        "topics": topics,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "count": len(items),
        "items": list(items),
        **items.diagnostics(),
    }


def search_publications(
    topics: list[str],
    sources: Optional[list[str]] = None,
    rows: int = 20,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
) -> dict:
    topics = clean_topics(topics)
    bounded_int(rows, "rows", 1, 100)
    sources = clean_sources(load_config().get("sources", list(SOURCES)) if sources is None else sources)
    start, end = resolve_dates(date_from, date_to)
    items = get_new_items(
        topics, sources, rows, skip_seen=False, save_history=False, date_from=start, date_to=end
    )
    return {
        "topics": topics,
        "sources": sources,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "count": len(items),
        "items": list(items),
        **items.diagnostics(),
    }


def summarize_text(text: str, max_sentences: int = 3) -> dict:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Поле «text» должно содержать непустой текст.")
    result = summarize_with_details(text, max_sentences=max_sentences, engine="sumy")
    return {
        "summary": result.text,
        "method": result.method,
        "notice": result.notice,
        "max_sentences": max_sentences,
    }


def resolve_drug_entity(name: str) -> dict:
    """Resolve a drug name/synonym to a curated entity record."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Поле «name» должно содержать непустой текст.")
    entity = _resolve_drug_entity(name.strip())
    entity["search_terms"] = expand_drug_terms(name.strip(), limit=6)
    entity["dictionary_matches"] = search_drug_dictionary(name.strip(), limit=5)
    return entity


def _snippet_around(text: str, query_terms: list[str], *, window: int = 180) -> str:
    haystack = str(text or "")
    lower = haystack.casefold()
    for term in query_terms:
        needle = str(term or "").casefold().strip()
        if not needle:
            continue
        idx = lower.find(needle)
        if idx >= 0:
            start = max(0, idx - window // 3)
            end = min(len(haystack), idx + len(needle) + window)
            snippet = haystack[start:end].strip()
            if start > 0:
                snippet = "…" + snippet
            if end < len(haystack):
                snippet = snippet + "…"
            return snippet
    return haystack[:window].strip() + ("…" if len(haystack) > window else "")


def search_guideline_mentions(
    query: list[str],
    rows: int = 20,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    icd: Optional[str] = None,
) -> dict:
    """Search clinical guideline catalog mentions with provenance and snippets."""
    topics = clean_topics(query)
    bounded_int(rows, "rows", 1, 100)
    start, end = resolve_dates(date_from, date_to)
    search_terms = list(topics)
    if icd and str(icd).strip():
        search_terms.append(str(icd).strip())
    items = fetch_source("minzdrav", search_terms, rows, start, end)
    mentions = []
    for raw in items:
        item = dict(raw)
        text = " ".join([str(item.get("title") or ""), str(item.get("abstract") or ""), str(item.get("icd_codes") or "")])
        matched = [term for term in topics if term.casefold() in text.casefold()]
        mention = {
            "source": item.get("source", "minzdrav"),
            "identifier": item.get("identifier"),
            "title": item.get("title"),
            "url": item.get("url"),
            "published": item.get("published"),
            "date_precision": item.get("date_precision"),
            "provenance": item.get("provenance"),
            "provenance_notice": item.get("provenance_notice"),
            "content_kind": item.get("content_kind"),
            "full_text_available": bool(item.get("full_text_available")),
            "icd_codes": item.get("icd_codes"),
            "age_category": item.get("age_category"),
            "version": item.get("version"),
            "official_id": item.get("official_id"),
            "matched_terms": matched,
            "match_fields": ["Название/метаданные карточки КР"] if matched else [],
            "fragment": _snippet_around(text, topics),
            "fragment_type": "metadata_snippet",
            "as_of": end.isoformat(),
        }
        mentions.append(mention)
    return {
        "query": topics,
        "icd": str(icd).strip() if icd else "",
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "count": len(mentions),
        "items": mentions,
        "not_checked": not_checked_summary(mode="literature", selected_sources=["minzdrav"], query_terms=topics),
        **items.diagnostics(),
    }


def build_evidence_subgraph(
    query: list[str],
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    trial_limit: int = 20,
    publications_per_trial: int = 5,
    pubmed_check_limit: int = 20,
    focus: Optional[str] = None,
    depth: int = 1,
) -> dict:
    """Build a bounded evidence subgraph for an agent or UI."""
    topics = clean_topics(query)
    bounded_int(trial_limit, "trial_limit", 1, 100)
    bounded_int(publications_per_trial, "publications_per_trial", 1, 20)
    bounded_int(pubmed_check_limit, "pubmed_check_limit", 0, 100)
    bounded_int(depth, "depth", 1, 3)
    start, end = resolve_dates(date_from, date_to)
    radar = search_trial_publications(
        terms=topics,
        date_from=start,
        date_to=end,
        trial_limit=trial_limit,
        publications_per_trial=publications_per_trial,
        pubmed_check_limit=pubmed_check_limit,
    )
    graph = build_evidence_graph(radar)
    focus_text = str(focus or "").strip().casefold()
    if focus_text:
        nodes = graph.get("nodes", [])
        focus_ids = {n["id"] for n in nodes if focus_text in str(n.get("label", "")).casefold() or focus_text in str(n.get("id", "")).casefold()}
        if focus_ids:
            adjacency = {}
            for link in graph.get("links", []):
                adjacency.setdefault(link["source"], set()).add(link["target"])
                adjacency.setdefault(link["target"], set()).add(link["source"])
            seen = set(focus_ids)
            frontier = set(focus_ids)
            for _ in range(depth):
                next_frontier = set()
                for node_id in frontier:
                    for nb in adjacency.get(node_id, set()):
                        if nb not in seen:
                            seen.add(nb)
                            next_frontier.add(nb)
                frontier = next_frontier
            graph["nodes"] = [n for n in graph.get("nodes", []) if n["id"] in seen]
            node_ids = {n["id"] for n in graph["nodes"]}
            graph["links"] = [link for link in graph.get("links", []) if link["source"] in node_ids and link["target"] in node_ids]
            graph["meta"]["focus"] = focus
            graph["meta"]["focus_depth"] = depth
            graph["meta"]["focus_node_count"] = len(focus_ids)
    graph["meta"]["query"] = topics
    graph["meta"]["not_clinical_advice"] = True
    graph["meta"]["provenance_note"] = "Каждая связь имеет relation_basis; отсутствие связи не означает отсутствие доказательств."
    return {
        "query": topics,
        "date_from": start.isoformat(),
        "date_to": end.isoformat(),
        "graph": graph,
        "not_checked": not_checked_summary(mode="literature", selected_sources=["clinicaltrials", "pubmed"], query_terms=topics),
    }


QUESTION_MAX_LENGTH = 1000


def answer_evidence_question(
    question: str,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    rows: int = 8,
    use_llm: bool = False,
) -> dict:
    """RAG over project sources for an agent: fragments, answer, verified citations.

    LLM is off by default here on purpose: an MCP host may have its own model, and
    a server-side call would silently spend the server's credentials. The tool
    still returns fragments with ids and citation checks, which is what an agent
    needs to ground its own answer.
    """
    from evidence_rag import answer_with_rag

    text = str(question or "").strip()
    if not text:
        return {"status": "error", "error": "Пустой вопрос.", "not_clinical_advice": True}
    if len(text) > QUESTION_MAX_LENGTH:
        return {
            "status": "error",
            "error": f"Вопрос длиннее {QUESTION_MAX_LENGTH} символов. Опишите задачу короче.",
            "not_clinical_advice": True,
        }
    bounded_int(rows, "rows", 1, 30)
    start, end = resolve_dates(date_from, date_to)
    result = answer_with_rag(
        text,
        date_from=start,
        date_to=end,
        rows=rows,
        use_llm=bool(use_llm),
    )
    citations_ok = bool((result.get("citation_check") or {}).get("ok", True))
    if not result.get("fragments"):
        status = "not_found"
    elif not citations_ok:
        status = "partial"
    else:
        status = "ok"
    return {
        "status": status,
        "question": result["question"],
        "query_terms": result["query_terms"],
        "entities": result["entities"],
        "records_found": result["records_found"],
        "chunks_indexed": result["chunks_indexed"],
        "fragments": [
            {
                "n": fragment["rank"],
                "id": fragment["id"],
                "title": fragment["title"],
                "url": fragment.get("url", ""),
                "source": fragment.get("source", ""),
                "published": fragment.get("published", ""),
                "version": fragment.get("version", ""),
                "text": fragment["text"],
            }
            for fragment in result["fragments"]
        ],
        "answer": result["answer"],
        "llm_used": result["llm_used"],
        "llm_error": result["llm_error"],
        "citation_check": result["citation_check"],
        "warnings": result["warnings"],
        "errors": result["errors"],
        "not_checked": result["not_checked"],
        "not_clinical_advice": True,
    }


def evaluate_retrieval(k: int = 4) -> dict:
    """Run the offline retrieval evaluation and return the report as JSON."""
    from eval_retrieval import evaluate

    bounded_int(k, "k", 1, 20)
    report = evaluate(k=k)
    report["not_clinical_advice"] = True
    report["provenance"] = "synthetic_labelled_corpus"
    return report


def get_entity_neighbors(graph: dict, node_id: str = "", query: str = "", depth: int = 1) -> dict:
    """Return neighbors of a node in a previously built subgraph."""
    bounded_int(depth, "depth", 1, 3)
    nodes = list((graph or {}).get("nodes", []))
    links = list((graph or {}).get("links", []))
    node_by_id = {n.get("id"): n for n in nodes if n.get("id")}
    focus_ids = set()
    if node_id and node_id in node_by_id:
        focus_ids.add(node_id)
    q = str(query or "").strip().casefold()
    if q:
        for n in nodes:
            if q in str(n.get("label", "")).casefold() or q in str(n.get("id", "")).casefold():
                focus_ids.add(n["id"])
    if not focus_ids:
        return {"focus_ids": [], "nodes": [], "links": [], "note": "Фокусная вершина не найдена."}
    adjacency = {}
    for link in links:
        adjacency.setdefault(link["source"], set()).add(link["target"])
        adjacency.setdefault(link["target"], set()).add(link["source"])
    seen = set(focus_ids)
    frontier = set(focus_ids)
    for _ in range(depth):
        next_frontier = set()
        for nid in frontier:
            for nb in adjacency.get(nid, set()):
                if nb not in seen:
                    seen.add(nb)
                    next_frontier.add(nb)
        frontier = next_frontier
    sub_nodes = [node_by_id[nid] for nid in seen if nid in node_by_id]
    sub_links = [link for link in links if link.get("source") in seen and link.get("target") in seen]
    return {"focus_ids": sorted(focus_ids), "depth": depth, "nodes": sub_nodes, "links": sub_links}


def find_contradictions_in_records(records: list, limit: int = 20) -> dict:
    """Расхождения между источниками по одному вопросу.

    Возвращает пары утверждений с цитатами и категорией сопоставимости. Это не
    оценка качества исследований: «объяснимо» и «содержательное» — вывод правил
    о дизайне, популяции и исходе.
    """
    from contradictions import find_contradictions, summarize

    bounded_int(limit, "limit", 1, 50)
    items = [dict(record) for record in (records or []) if isinstance(record, dict)]
    found = find_contradictions(items, limit=limit)
    return {
        "contradictions": [item.as_dict(index=index) for index, item in enumerate(found)],
        "summary": summarize(found),
        "not_clinical_advice": True,
        "limits": [
            "Направление утверждения определяется лексическими правилами, а не моделью.",
            "Одно утверждение на документ и на тему.",
            "Пустой список означает «расхождений не найдено», а не «источники согласны».",
        ],
    }


def build_contradiction_subgraph(records: list, limit: int = 20) -> dict:
    """Граф расхождений: тема -> утверждения, рёбра «противоречит» / «согласуется»."""
    from contradictions import build_contradiction_graph

    bounded_int(limit, "limit", 1, 50)
    items = [dict(record) for record in (records or []) if isinstance(record, dict)]
    graph = build_contradiction_graph(items, max_claims=limit)
    graph["not_clinical_advice"] = True
    return graph


def build_citation_subgraph(records: list, max_nodes: int = 200) -> dict:
    """Граф цитирований: кто на кого опирается, с осями год/уровень/направление."""
    from citation_graph import build_citation_graph, hub_summary

    bounded_int(max_nodes, "max_nodes", 1, 500)
    items = [dict(record) for record in (records or []) if isinstance(record, dict)]
    graph = build_citation_graph(items, max_nodes=max_nodes)
    graph["hubs"] = hub_summary(graph)
    graph["not_clinical_advice"] = True
    return graph


def verify_answer_claims(answer: str, fragments: list) -> dict:
    """Проверить, опирается ли каждое предложение на процитированный фрагмент.

    Дополняет проверку существования ссылок: ссылка может быть верной, а
    утверждение — искажённым. Ловятся инверсия отрицания, смена направления и
    подмена числа; пересказ с другого языка помечается отдельно.
    """
    from claim_check import gate, verify_answer

    if not isinstance(fragments, list) or not fragments:
        return {"error": "нужен непустой список фрагментов с полями rank и text", "passed": False}
    result = verify_answer(str(answer or ""), [fragment for fragment in fragments if isinstance(fragment, dict)])
    allowed, reasons = gate(result)
    result["gate_passed"] = allowed
    result["gate_reasons"] = reasons
    result["not_clinical_advice"] = True
    return result


# ---------------------------------------------------------------- skills
# Скиллы выставлены наружу как tools, но с границами: каталог отдаёт только имя
# и описание, вход скилла ограничен по размеру, а скрипт запускается в отдельном
# процессе с минимальным окружением. Это те же скиллы, что и в интерфейсе
# врача, — иначе MCP-host жил бы по своей копии правил.
SKILL_PAYLOAD_MAX_CHARS = 20000


def list_skills_catalog() -> dict:
    """Level 1 for an external host: names and descriptions, no local paths."""
    from skill_registry import catalog_public, measure_triggers

    measurement = measure_triggers()
    return {
        "skills": catalog_public(),
        "trigger_check": {
            "phrases": measurement["total"],
            "accuracy": measurement["accuracy"],
            "collisions": measurement["collisions"],
        },
        "not_clinical_advice": True,
    }


def read_skill_text(name: str) -> dict:
    """Level 2: full SKILL.md. Unknown name is a clear error, not a stack trace."""
    from skill_registry import SkillNotFound, read_skill, skills

    try:
        text = read_skill(str(name))
    except SkillNotFound as exc:
        raise ValueError(str(exc)) from exc
    return {"skill": name, "instructions": text, "available": skills()}


def check_package(package: dict) -> dict:
    """Проверить пакет к обсуждению до подписи врача.

    Обёртка над скиллом ``package-check``: правило проверки живёт в одном месте
    (``governance/skills/package-check/scripts/check.py``), а MCP-инструмент и
    интерфейс вызывают его. Копия правила в сервисе разошлась бы с оригиналом.

    Вердикт — это данные, а не исключение: ``deny`` означает «показывать нельзя»,
    и агент обязан это увидеть, а не получить ошибку транспорта.
    """
    if not isinstance(package, dict):
        raise ValueError("package должен быть объектом JSON.")
    encoded = json.dumps(package, ensure_ascii=False)
    if len(encoded) > SKILL_PAYLOAD_MAX_CHARS:
        raise ValueError(f"Пакет длиннее {SKILL_PAYLOAD_MAX_CHARS} символов.")
    envelope = run_skill_tool("package-check", package)
    if envelope.get("status") != "ok":
        return {"verdict": "error", "reason": envelope.get("error") or "скилл не выполнен", "not_clinical_advice": True}
    result = dict(envelope.get("result") or {})
    result["not_clinical_advice"] = True
    return result


def run_skill_tool(name: str, payload: dict | None = None) -> dict:
    """Run a skill script with a bounded, typed payload."""
    from skill_registry import SkillNotFound, run_skill, skills

    if not isinstance(payload, dict):
        raise ValueError("payload должен быть объектом JSON.")
    if str(name) not in skills():
        # Неизвестное имя — это ошибка аргумента, а не сбой скилла: агенту нужно
        # понять, что он позвал не то, и не принять пустой результат за «ок».
        raise ValueError(f"Скилл не найден: {name}. Доступны: {', '.join(skills())}.")
    encoded = json.dumps(payload, ensure_ascii=False)
    if len(encoded) > SKILL_PAYLOAD_MAX_CHARS:
        raise ValueError(f"Вход скилла длиннее {SKILL_PAYLOAD_MAX_CHARS} символов.")
    try:
        envelope = run_skill(str(name), payload)
    except SkillNotFound as exc:
        raise ValueError(str(exc)) from exc
    if envelope.get("status") != "ok":
        # Ошибка скрипта — это результат, а не исключение: агенту нужно увидеть,
        # что скилл не сработал, и не принять пустоту за «всё хорошо».
        return {
            "skill": envelope.get("skill", name),
            "status": "error",
            "error": envelope.get("error", "скилл не выполнен"),
            "available": skills(),
            "not_clinical_advice": True,
        }
    return {
        "skill": envelope["skill"],
        "status": "ok",
        "duration_ms": envelope.get("duration_ms"),
        "result": envelope.get("result") or {},
        "not_clinical_advice": True,
    }

