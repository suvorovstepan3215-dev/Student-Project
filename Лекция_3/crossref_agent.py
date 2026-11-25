"""Crossref REST metadata search; bibliographic discovery, not clinical appraisal."""

from __future__ import annotations

import html
import os
import re
from datetime import date

from bs4 import BeautifulSoup

from network import public_requests as requests
from results import SearchResults, SourceUnavailable
from utils import resolve_date_range
from validation import bounded_int, clean_topics

SOURCE_ID = "crossref"
SOURCE_NAME = "Crossref DOI metadata"
API_URL = "https://api.crossref.org/works"
USER_AGENT = "medical-evidence-navigator/1.0"


def _clean(value) -> str:
    if isinstance(value, list):
        value = " ".join(str(part) for part in value)
    text = BeautifulSoup(str(value or ""), "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def _date_part(record: dict) -> str:
    for key in ("published-print", "published-online", "published", "created"):
        parts = ((record.get(key) or {}).get("date-parts") or [[]])[0]
        if parts and str(parts[0]).isdigit():
            values = [int(value) for value in parts[:3] if str(value).isdigit()]
            try:
                return date(*values).isoformat() if len(values) == 3 else str(values[0])
            except ValueError:
                continue
    return ""


def _to_item(record: dict) -> dict:
    doi = _clean(record.get("DOI"))
    title = _clean(record.get("title"))
    abstract = _clean(record.get("abstract"))
    authors = []
    for author in record.get("author") or []:
        name = " ".join(str(author.get(part) or "").strip() for part in ("given", "family")).strip()
        if name:
            authors.append(name)
    container = record.get("container-title") or []
    return {
        "source": SOURCE_ID,
        "identifier": f"crossref:{doi.lower()}" if doi else f"crossref:{record.get('URL', '')}",
        "doi": doi,
        "title": title or "(без названия)",
        "url": f"https://doi.org/{doi}" if doi else _clean(record.get("URL")),
        "abstract": abstract,
        "authors": ", ".join(authors),
        "published": _date_part(record),
        "venue": _clean(container),
        "cited_by_count": record.get("is-referenced-by-count"),
        "article_types": [_clean(record.get("type"))] if record.get("type") else [],
        "content_kind": "abstract" if abstract else "metadata_only",
    }


def fetch(topics: list[str], rows: int = 20, date_from: date | None = None, date_to: date | None = None):
    topics = clean_topics(topics)
    bounded_int(rows, "rows", 1, 100)
    start, end = resolve_date_range(date_from=date_from, date_to=date_to)
    mailto = os.getenv("CROSSREF_MAILTO", "").strip()
    params = {
        "query.bibliographic": " ".join(topic.replace('"', " ") for topic in topics),
        "filter": f"from-pub-date:{start.isoformat()},until-pub-date:{end.isoformat()}",
        "rows": rows,
        "select": "DOI,title,author,abstract,published-print,published-online,published,created,container-title,is-referenced-by-count,type,URL",
        "sort": "published",
        "order": "desc",
    }
    if mailto:
        params["mailto"] = mailto
    response = requests.get(API_URL, params=params, headers={"User-Agent": f"{USER_AGENT} ({mailto})"}, timeout=20)
    response.raise_for_status()
    data = response.json()
    message = data.get("message") if isinstance(data, dict) else None
    raw_records = message.get("items") if isinstance(message, dict) else None
    if not isinstance(raw_records, list):
        raise SourceUnavailable("Изменился формат ответа Crossref.")
    result = SearchResults()
    for raw in raw_records[:rows]:
        try:
            item = _to_item(raw)
            if item["doi"] and item["published"]:
                result.append(item)
            else:
                result.warnings.append({"source": SOURCE_ID, "code": "invalid_record", "message": "Crossref: запись без DOI или даты пропущена."})
        except (TypeError, ValueError, AttributeError):
            result.warnings.append({"source": SOURCE_ID, "code": "invalid_record", "message": "Crossref: некорректная запись пропущена."})
    return result
