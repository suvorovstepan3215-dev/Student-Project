"""Evidence-first orchestration for the first clinician-facing navigator.

This module deliberately returns cited evidence cards rather than an uncited
clinical recommendation. Medication mode is a literature retrieval workflow,
not a drug-interaction or contraindication decision system.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable

import clinicaltrials_agent
from main import process_items
from scraper import SOURCES, clean_sources
from validation import clean_topics

MEDICATION_SAFETY_TERMS = (
    "drug interaction",
    "contraindication",
    "adverse drug reaction",
)
ALLOWED_SOURCES = tuple(SOURCES)
# The default is medical literature, official recommendations, and trial records.
# Habr and Archive.org remain selectable as secondary discovery sources only.
DEFAULT_SOURCES = (
    "pubmed",
    "europepmc",
    "openalex",
    "crossref",
    "clinicaltrials",
    "minzdrav",
    "arxiv",
)
SOURCE_PRIORITY = {
    source_id: rank
    for rank, source_id in enumerate(
        ("pubmed", "europepmc", "minzdrav", "clinicaltrials", "crossref", "openalex", "arxiv", "archive", "habr")
    )
}


def _record_keys(item: dict) -> list[str]:
    keys = []
    doi = str(item.get("doi") or "").strip().lower()
    doi = doi.removeprefix("https://doi.org/").removeprefix("http://doi.org/").removeprefix("doi:")
    if doi:
        keys.append(f"doi:{doi}")
    if item.get("pmid"):
        keys.append(f"pmid:{item['pmid']}")
    if item.get("trial_id"):
        keys.append(f"trial:{item['trial_id']}")
    keys.append(f"id:{item.get('identifier', '')}")
    return keys


def deduplicate_records(records: list[dict]) -> list[dict]:
    """Merge cross-index duplicates while preserving source provenance."""
    output = []
    aliases: dict[str, int] = {}
    for raw in records:
        item = dict(raw)
        keys = _record_keys(item)
        matched = next((aliases[key] for key in keys if key in aliases), None)
        source_id = str(item.get("source") or "")
        if matched is None:
            item["evidence_sources"] = [source_id] if source_id else []
            output.append(item)
            matched = len(output) - 1
        else:
            current = output[matched]
            sources = list(dict.fromkeys([*current.get("evidence_sources", []), source_id]))
            current_rank = SOURCE_PRIORITY.get(current.get("source"), 999)
            incoming_rank = SOURCE_PRIORITY.get(source_id, 999)
            if incoming_rank < current_rank:
                for field, value in current.items():
                    if field not in item or item[field] in (None, "", []):
                        item[field] = value
                item["evidence_sources"] = sources
                output[matched] = item
            else:
                for field, value in item.items():
                    if current.get(field) in (None, "", []) and value not in (None, "", []):
                        current[field] = value
                current["evidence_sources"] = sources
        for key in keys:
            aliases[key] = matched
    return output


@dataclass
class EvidenceBrief:
    """Structured result of one bounded evidence search."""

    mode: str
    query_terms: list[str]
    items: list[dict] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    source_statuses: dict[str, str] = field(default_factory=dict)

    @property
    def partial(self) -> bool:
        return bool(self.errors or self.warnings)


def parse_terms(raw: str, *, maximum: int = 10) -> list[str]:
    """Parse one phrase per line; reject oversized or empty requests."""
    if not isinstance(raw, str):
        raise ValueError("Введите поисковые термины.")
    values = [line.strip() for line in raw.splitlines() if line.strip()]
    terms = clean_topics(values)
    if len(terms) > maximum:
        raise ValueError(f"Введите не больше {maximum} терминов или фраз.")
    return terms


def parse_medicines(raw: str) -> list[str]:
    """Parse generic ingredient names separated by commas or newlines."""
    if not isinstance(raw, str):
        raise ValueError("Введите международные непатентованные наименования.")
    values = [part.strip() for line in raw.splitlines() for part in line.split(",") if part.strip()]
    medicines = clean_topics(values)
    if len(medicines) > 4:
        raise ValueError("Для первого обзора укажите не больше четырёх действующих веществ.")
    if any(len(name) > 100 for name in medicines):
        raise ValueError("Название действующего вещества должно быть не длиннее 100 символов.")
    return medicines


def retain_records_mentioning_all_medicines(records: list[dict], medicines: list[str]) -> list[dict]:
    """Keep only records whose title/abstract mention every supplied ingredient.

    This conservative lexical filter limits obvious false positives. It is not
    entity normalization: salt forms, brand names, spelling variants, and
    transliterations may be missed and must not be interpreted as no evidence.
    """
    names = [name.casefold() for name in medicines]
    retained = []
    for record in records:
        haystack = " ".join((record.get("title") or "", record.get("abstract") or "")).casefold()
        if all(name in haystack for name in names):
            retained.append(record)
    return retained


def search_evidence(
    *,
    mode: str,
    terms: list[str],
    date_from: date,
    date_to: date,
    rows: int = 15,
    sources: list[str] | None = None,
    search_runner: Callable = process_items,
) -> EvidenceBrief:
    """Run a bounded, local-extractive, source-linked evidence workflow."""
    if mode not in {"literature", "medication_safety"}:
        raise ValueError("Неизвестный режим поиска.")
    normalized_terms = clean_topics(terms)
    if mode == "medication_safety":
        normalized_terms = parse_medicines("\n".join(normalized_terms))
        topics = list(dict.fromkeys([*normalized_terms, *MEDICATION_SAFETY_TERMS]))
    else:
        topics = normalized_terms
    selected_sources = clean_sources(list(DEFAULT_SOURCES if sources is None else sources))
    row_limit = 1000 if selected_sources == ["clinicaltrials"] else 30
    if not 1 <= rows <= row_limit:
        raise ValueError(f"Число результатов должно быть от 1 до {row_limit}.")
    if selected_sources == ["clinicaltrials"]:
        try:
            fetched = clinicaltrials_agent.fetch(topics, rows=rows, date_from=date_from, date_to=date_to)
        except Exception:
            return EvidenceBrief(
                mode=mode,
                query_terms=normalized_terms,
                errors=[
                    {
                        "source": "clinicaltrials",
                        "code": "search_failed",
                        "message": "Не удалось получить исследования из ClinicalTrials.gov.",
                    }
                ],
                source_statuses={"clinicaltrials": "error"},
            )
        return EvidenceBrief(
            mode=mode,
            query_terms=normalized_terms,
            items=list(fetched),
            errors=list(getattr(fetched, "errors", [])),
            warnings=list(getattr(fetched, "warnings", [])),
            source_statuses={"clinicaltrials": "ok"},
        )
    result = search_runner(
        topics=topics,
        sources=selected_sources,
        rows=rows,
        skip_seen=False,
        save_history=False,
        max_sentences=2,
        text_limit=10000,
        engine="sumy",
        date_from=date_from,
        date_to=date_to,
        session_history=[],
    )
    items = list(result)
    if mode == "medication_safety":
        items = retain_records_mentioning_all_medicines(items, normalized_terms)
    items = deduplicate_records(items)
    return EvidenceBrief(
        mode=mode,
        query_terms=normalized_terms,
        items=items,
        errors=list(getattr(result, "errors", [])),
        warnings=list(getattr(result, "warnings", [])),
        source_statuses=dict(getattr(result, "source_statuses", {})),
    )
