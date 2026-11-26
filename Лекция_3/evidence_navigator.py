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
from drug_entity import expand_drug_terms, resolve_drug_entity
from scraper import SOURCES, clean_sources
from validation import clean_topics


def _default_search_runner():
    from main import process_items

    return process_items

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
    search_runner: Callable | None = None,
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
    if search_runner is None:
        search_runner = _default_search_runner()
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


def annotate_evidence_matches(items: list[dict], query_terms: list[str]) -> list[dict]:
    """Attach explainable lexical match fields to evidence cards."""
    terms = [str(term).strip() for term in query_terms if str(term).strip()]
    annotated = []
    for raw in items:
        item = dict(raw)
        haystacks = {
            "Название": str(item.get("title") or ""),
            "Аннотация/описание": str(item.get("abstract") or item.get("summary") or ""),
            "Авторы": str(item.get("authors") or ""),
            "Журнал/источник": str(item.get("venue") or ""),
            "Состояния": " ".join(str(v) for v in (item.get("conditions_list") or [])),
            "Вмешательства": " ".join(
                str(v.get("name", v)) if isinstance(v, dict) else str(v)
                for v in (item.get("interventions_list") or [])
            ),
            "МКБ-10/коды": str(item.get("icd_codes") or ""),
            "Возраст/категория": str(item.get("age_category") or ""),
        }
        matched_terms = []
        match_fields: dict[str, list[str]] = {}
        for term in terms:
            needle = term.casefold()
            fields = [name for name, text in haystacks.items() if needle and needle in text.casefold()]
            if fields:
                matched_terms.append(term)
                match_fields[term] = fields
        item["matched_query_terms"] = matched_terms
        item["query_match_fields"] = match_fields
        item["match_explanation"] = (
            "; ".join(f"«{term}»: {', '.join(fields)}" for term, fields in match_fields.items())
            if match_fields else "Явное текстовое совпадение не найдено в проверенных полях."
        )
        annotated.append(item)
    return annotated


def not_checked_summary(*, mode: str, selected_sources: list[str], query_terms: list[str]) -> list[str]:
    """Explicitly list what this navigation run did not verify."""
    notes = [
        "Не выполнялась клиническая проверка безопасности, противопоказаний, дозировок и индивидуальной применимости.",
        "Не оценивались качество доказательств, риск систематической ошибки и клиническая эффективность.",
        "Не проверялась полнота всех существующих источников; отсутствие результата не означает отсутствие данных.",
    ]
    if "minzdrav" not in selected_sources:
        notes.append("Клинические рекомендации Минздрава РФ не запрашивались в этом запуске.")
    if "clinicaltrials" not in selected_sources:
        notes.append("Реестр ClinicalTrials.gov не запрашивался в этом запуске.")
    if mode == "medication_safety":
        notes.append("Режим «безопасность» — это поиск упоминаний в литературе, а не проверка лекарственных взаимодействий.")
    if any(any("а" <= ch.lower() <= "я" for ch in term) for term in query_terms):
        notes.append("Русские термины не переводятся автоматически; для лучшего покрытия добавьте английский эквивалент отдельной строкой.")
    notes.append("Официальные показания по инструкции/ГРЛС автоматически не извлекаются, если соответствующий источник не подключён отдельно.")
    return notes


def _layer_from_brief(brief: EvidenceBrief, *, layer: str, note: str) -> dict:
    return {
        "layer": layer,
        "note": note,
        "items": annotate_evidence_matches(list(brief.items), brief.query_terms),
        "errors": list(brief.errors),
        "warnings": list(brief.warnings),
        "source_statuses": dict(brief.source_statuses),
        "partial": bool(brief.partial),
    }


def search_drug_profile(
    *,
    drug_name: str,
    synonyms: list[str] | None = None,
    date_from: date,
    date_to: date,
    rows: int = 12,
    search_runner: Callable | None = None,
) -> dict:
    """Build a navigation card for a drug/substance across evidence layers."""
    names = clean_topics([drug_name, *(synonyms or [])])
    if not names:
        raise ValueError("Введите название препарата или МНН.")
    entity = resolve_drug_entity(names[0])
    expanded = expand_drug_terms(names[0], limit=6)
    user_terms = [name for name in names[1:] if name]
    query_terms = list(dict.fromkeys([*expanded, *user_terms]))[:8]
    primary = entity.get("canonical_mnn") or names[0]

    studies = search_evidence(
        mode="literature",
        terms=query_terms,
        sources=["clinicaltrials"],
        date_from=date_from,
        date_to=date_to,
        rows=min(rows, 30),
        search_runner=search_runner,
    )
    guidelines = search_evidence(
        mode="literature",
        terms=query_terms,
        sources=["minzdrav"],
        date_from=date_from,
        date_to=date_to,
        rows=min(rows, 30),
        search_runner=search_runner,
    )
    literature = search_evidence(
        mode="literature",
        terms=query_terms,
        sources=["pubmed", "europepmc", "openalex", "crossref"],
        date_from=date_from,
        date_to=date_to,
        rows=min(rows, 20),
        search_runner=search_runner,
    )
    safety = search_evidence(
        mode="medication_safety",
        terms=[primary],
        sources=["pubmed", "europepmc", "openalex", "crossref"],
        date_from=date_from,
        date_to=date_to,
        rows=min(rows, 20),
        search_runner=search_runner,
    )

    return {
        "drug_name": primary,
        "query_terms": query_terms,
        "entity": entity,
        "layers": {
            "official_indications": {
                "layer": "official_indications",
                "note": "Автоматическое извлечение зарегистрированных показаний из инструкции/ГРЛС в этой версии не подключено. Проверьте первоисточник.",
                "items": [],
                "errors": [],
                "warnings": [],
                "source_statuses": {},
                "partial": False,
                "external_links": [
                    {"label": "Поиск в ГРЛС (minzdrav.gov.ru)", "url": "https://grls.minzdrav.gov.ru/grls.aspx"},
                    {"label": "Поиск в реестре ЕАЭС", "url": "https://portal.eaeunion.org/sites/odata/_layouts/15/Portal.EEC.Registry.UI/DrugRegistrationForm.aspx"},
                ],
            },
            "studies": _layer_from_brief(studies, layer="studies", note="Где препарат изучался в реестре клинических исследований. Реестровая запись не равна одобренному показанию."),
            "guidelines": _layer_from_brief(guidelines, layer="guidelines", note="Упоминания в карточках клинических рекомендаций/каталоге КР. Проверяйте версию документа и полный текст в первоисточнике."),
            "literature": _layer_from_brief(literature, layer="literature", note="Упоминания в научных публикациях и метаданных. Упоминание не равно рекомендованному применению."),
            "safety_mentions": _layer_from_brief(safety, layer="safety_mentions", note="Поиск упоминаний безопасности/взаимодействий в литературе. Это не проверка взаимодействий и не клинический вердикт."),
        },
        "not_checked": not_checked_summary(mode="drug_profile", selected_sources=["clinicaltrials", "minzdrav", "pubmed", "europepmc", "openalex", "crossref"], query_terms=query_terms),
    }


def compare_drugs(
    *,
    drug_a: str,
    drug_b: str,
    date_from: date,
    date_to: date,
    rows: int = 12,
    search_runner: Callable | None = None,
) -> dict:
    """Compare two substances as navigation landscapes, not treatment advice."""
    names_a = clean_topics([drug_a])
    names_b = clean_topics([drug_b])
    if not names_a or not names_b:
        raise ValueError("Введите два названия препарата/МНН для сравнения.")
    a, b = names_a[0], names_b[0]
    if a.casefold() == b.casefold():
        raise ValueError("Для сравнения нужны два разных препарата/МНН.")
    profile_a = search_drug_profile(drug_name=a, date_from=date_from, date_to=date_to, rows=rows, search_runner=search_runner)
    profile_b = search_drug_profile(drug_name=b, date_from=date_from, date_to=date_to, rows=rows, search_runner=search_runner)
    return {
        "drug_a": a,
        "drug_b": b,
        "profile_a": profile_a,
        "profile_b": profile_b,
        "not_checked": not_checked_summary(mode="comparison", selected_sources=["clinicaltrials", "minzdrav", "pubmed", "europepmc", "openalex", "crossref"], query_terms=[a, b]),
    }
