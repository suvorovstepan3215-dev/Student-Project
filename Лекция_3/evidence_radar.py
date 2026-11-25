"""Связь реестровых исследований с публикациями без клинических выводов."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import pubmed_agent
from evidence_navigator import search_evidence
from evidence_relevance import match_query_terms


@dataclass
class TrialLink:
    trial: dict
    publications: list[dict] = field(default_factory=list)
    publication_error: str = ""


@dataclass
class EvidenceRadar:
    query_terms: list[str]
    trials: list[TrialLink] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    source_statuses: dict[str, str] = field(default_factory=dict)

    @property
    def publication_count(self) -> int:
        return sum(len(link.publications) for link in self.trials)


def search_trial_publications(
    *,
    terms: list[str],
    date_from: date,
    date_to: date,
    trial_limit: int = 8,
    publications_per_trial: int = 10,
    pubmed_check_limit: int | None = None,
    trial_search=search_evidence,
    linked_search=pubmed_agent.fetch_linked_publications,
) -> EvidenceRadar:
    """Find registry records, then exact NCT secondary-source links in PubMed.

    A missing PubMed link means only that this specific identifier link was not
    present in the query response; it does not prove an absence of publications.
    """
    if not 1 <= trial_limit <= 1000:
        raise ValueError("Лимит исследований должен быть от 1 до 1000.")
    if pubmed_check_limit is None:
        pubmed_check_limit = trial_limit
    if not 0 <= pubmed_check_limit <= 1000:
        raise ValueError("Лимит проверок PubMed должен быть от 0 до 1000.")
    pubmed_check_limit = min(pubmed_check_limit, trial_limit)
    if not 1 <= publications_per_trial <= 20:
        raise ValueError("Лимит публикаций на исследование должен быть от 1 до 20.")
    brief = trial_search(
        mode="literature",
        terms=terms,
        sources=["clinicaltrials"],
        date_from=date_from,
        date_to=date_to,
        rows=trial_limit,
    )
    radar = EvidenceRadar(
        query_terms=list(brief.query_terms),
        errors=list(brief.errors),
        warnings=list(brief.warnings),
        source_statuses=dict(brief.source_statuses),
    )
    skipped_pubmed_checks = 0
    for trial in brief.items[:trial_limit]:
        nct_id = str(trial.get("trial_id") or "").upper()
        if not re.fullmatch(r"NCT\d{8}", nct_id):
            radar.warnings.append(
                {"source": "clinicaltrials", "code": "invalid_trial_id", "message": "Запись без корректного номера NCT пропущена."}
            )
            continue
        trial_record = dict(trial)
        matched_terms, match_fields = match_query_terms(trial_record, list(brief.query_terms))
        trial_record["matched_query_terms"] = matched_terms
        trial_record["query_match_fields"] = match_fields
        trial_record["relevance_status"] = "explicit_match" if matched_terms else "unmatched_text"
        link = TrialLink(trial=trial_record)
        if len(radar.trials) >= pubmed_check_limit:
            radar.trials.append(link)
            skipped_pubmed_checks += 1
            continue
        try:
            link.publications = list(linked_search(nct_id, rows=publications_per_trial))
            radar.source_statuses[f"pubmed:{nct_id}"] = "ok"
        except Exception:
            link.publication_error = "Не удалось проверить связанные записи PubMed."
            radar.source_statuses[f"pubmed:{nct_id}"] = "error"
            radar.errors.append(
                {"source": "pubmed", "code": "link_search_failed", "message": f"Не удалось проверить связь с PubMed для номера NCT {nct_id}; выдача может быть неполной."}
            )
        radar.trials.append(link)
    if skipped_pubmed_checks:
        radar.warnings.append(
            {
                "source": "pubmed",
                "code": "link_check_limit",
                "message": (
                    f"Для {skipped_pubmed_checks} исследований PubMed-связи не проверялись: "
                    f"лимит проверок установлен на {pubmed_check_limit}."
                ),
            }
        )
    return radar
