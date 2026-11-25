"""Bounded PubMed search through NCBI E-utilities (official NLM API)."""

from __future__ import annotations

import os
import re
import threading
import time
from datetime import date
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as ET

from network import public_requests as requests
from results import SearchResults
from utils import resolve_date_range
from validation import bounded_int, clean_topics

SOURCE_ID = "pubmed"
SOURCE_NAME = "PubMed / NCBI"
BASE_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
USER_AGENT = "medical-evidence-navigator/1.0"
_request_lock = threading.Lock()
_last_request = 0.0


def build_query(topics: list[str], date_from: date, date_to: date) -> str:
    phrases = []
    for topic in topics:
        value = re.sub(r"[\[\]{}]", " ", topic.replace('"', " ")).strip()
        value = re.sub(r"\s+", " ", value)
        if not value:
            continue
        if re.fullmatch(r"NCT\d{8}", value, flags=re.IGNORECASE):
            phrases.append(f"{value.upper()}[Secondary Source ID]")
        else:
            phrases.append(f'"{value}"[Title/Abstract]')
    if not phrases:
        return ""
    date_filter = (
        f'("{date_from:%Y/%m/%d}"[Date - Publication] : '
        f'"{date_to:%Y/%m/%d}"[Date - Publication])'
    )
    return f"({' OR '.join(phrases)}) AND {date_filter}"


def _request(url: str, params: dict, *, xml: bool = False):
    """Keep this process under NCBI's unauthenticated request rate guidance."""
    global _last_request
    with _request_lock:
        delay = 0.36 - (time.monotonic() - _last_request)
        if delay > 0:
            time.sleep(delay)
        try:
            response = requests.get(
                url,
                params=params,
                headers={"User-Agent": USER_AGENT},
                timeout=20,
            )
        finally:
            _last_request = time.monotonic()
    response.raise_for_status()
    return ET.fromstring(response.content) if xml else response.json()


def _text(parent: Element | None, path: str) -> str:
    if parent is None:
        return ""
    element = parent.find(path)
    return " ".join("".join(element.itertext()).split()) if element is not None else ""


def _published(article: Element) -> str:
    for path in (
        "./MedlineCitation/Article/Journal/JournalIssue/PubDate",
        "./MedlineCitation/Article/ArticleDate",
    ):
        element = article.find(path)
        if element is None:
            continue
        year = _text(element, "Year")
        month = _text(element, "Month")
        day = _text(element, "Day")
        if year.isdigit():
            if month.isdigit() and day.isdigit():
                try:
                    return date(int(year), int(month), int(day)).isoformat()
                except ValueError:
                    pass
            return year
    return ""


def _to_item(article: Element) -> dict:
    pmid = _text(article, "./MedlineCitation/PMID")
    article_node = article.find("./MedlineCitation/Article")
    title = _text(article_node, "ArticleTitle") or "(без названия)"
    abstract_parts = []
    abstract = article_node.find("Abstract") if article_node is not None else None
    if abstract is not None:
        for part in abstract.findall("AbstractText"):
            label = part.attrib.get("Label") or part.attrib.get("NlmCategory")
            text = " ".join("".join(part.itertext()).split())
            if text:
                abstract_parts.append(f"{label}: {text}" if label else text)
    authors = []
    author_list = article_node.find("AuthorList") if article_node is not None else None
    if author_list is not None:
        for author in author_list.findall("Author"):
            name = " ".join(
                part
                for part in (_text(author, "ForeName"), _text(author, "LastName"))
                if part
            ) or _text(author, "CollectiveName")
            if name:
                authors.append(name)
    journal = _text(article_node, "Journal/Title") if article_node is not None else ""
    doi = ""
    for identifier in article.findall("./PubmedData/ArticleIdList/ArticleId"):
        if identifier.attrib.get("IdType") == "doi":
            doi = "".join(identifier.itertext()).strip()
            break
    return {
        "source": SOURCE_ID,
        "identifier": f"pubmed:{pmid}" if pmid else SOURCE_ID,
        "pmid": pmid,
        "doi": doi,
        "title": title,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/" if pmid else "",
        "abstract": " ".join(abstract_parts),
        "authors": ", ".join(authors),
        "authors_list": authors,
        "published": _published(article),
        "venue": journal,
        "article_types": [
            " ".join("".join(node.itertext()).split())
            for node in article.findall("./MedlineCitation/Article/PublicationTypeList/PublicationType")
            if "".join(node.itertext()).strip()
        ],
    }


def fetch(topics: list[str], rows: int = 20, date_from: date | None = None, date_to: date | None = None):
    topics = clean_topics(topics)
    bounded_int(rows, "rows", 1, 100)
    start, end = resolve_date_range(date_from=date_from, date_to=date_to)
    query = build_query(topics, start, end)
    if not query:
        return SearchResults()
    params = {
        "db": "pubmed",
        "term": query,
        "retmax": rows,
        "sort": "pub date",
        "retmode": "json",
        "tool": "medical_evidence_navigator",
    }
    email = os.getenv("NCBI_EMAIL", "").strip()
    if email:
        params["email"] = email
    data = _request(f"{BASE_URL}/esearch.fcgi", params)
    ids = (data.get("esearchresult") or {}).get("idlist") or []
    if not isinstance(ids, list) or not ids:
        return SearchResults()
    xml = _request(
        f"{BASE_URL}/efetch.fcgi",
        {"db": "pubmed", "id": ",".join(str(value) for value in ids[:rows]), "retmode": "xml"},
        xml=True,
    )
    records = SearchResults()
    for article in xml.findall(".//PubmedArticle"):
        try:
            item = _to_item(article)
            if item["pmid"] and item["url"] and item["published"]:
                records.append(item)
            else:
                records.warnings.append({"source": SOURCE_ID, "code": "invalid_record", "message": "У записи PubMed неполные метаданные; она пропущена."})
        except (AttributeError, TypeError, ValueError):
            records.warnings.append({"source": SOURCE_ID, "code": "invalid_record", "message": "Некорректная запись PubMed пропущена."})
    return SearchResults(
        records[:rows],
        errors=records.errors,
        warnings=records.warnings,
        source_statuses=records.source_statuses,
    )


def fetch_linked_publications(nct_id: str, rows: int = 10) -> SearchResults:
    """Return PubMed records carrying this NCT as a Secondary Source ID."""
    value = str(nct_id or "").strip().upper()
    if not re.fullmatch(r"NCT\d{8}", value):
        raise ValueError("Ожидается идентификатор ClinicalTrials.gov вида NCT00000000.")
    return fetch([value], rows=rows, date_from=date(1900, 1, 1), date_to=date.today())
