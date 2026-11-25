"""Conservative, explainable lexical relevance matching for registry records."""

from __future__ import annotations

import re
import unicodedata

# These are transparent spelling/abbreviation variants, not semantic inference.
# Keep this list small: widening aliases can create false-positive medical matches.
_ALIAS_GROUPS = (
    (
        "type 2 diabetes",
        "type 2 diabetes mellitus",
        "diabetes mellitus type 2",
        "diabetes mellitus type ii",
        "type ii diabetes",
        "type ii diabetes mellitus",
        "t2d",
        "t2dm",
        "сахарный диабет 2 типа",
        "сд2",
    ),
    ("metformin", "метформин"),
    ("glp 1", "glp1"),
)


def normalize_match_text(value: object) -> str:
    """Case-fold and normalize punctuation/spacing while preserving letters."""
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = text.replace("ё", "е")
    return re.sub(r"[^\w]+", " ", text, flags=re.UNICODE).strip()


def term_variants(term: str) -> tuple[str, ...]:
    normalized = normalize_match_text(term)
    if not normalized:
        return ()
    variants = {normalized}
    for group in _ALIAS_GROUPS:
        normalized_group = {normalize_match_text(value) for value in group}
        if normalized in normalized_group:
            variants.update(normalized_group)
    return tuple(sorted(variants, key=lambda value: (-len(value), value)))


def _contains_phrase(text: str, phrase: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text, flags=re.UNICODE))


def registry_match_fields(trial: dict) -> dict[str, str]:
    """Return searchable registry fields with stable labels and normalized text."""
    interventions = trial.get("interventions_list") or []
    intervention_names = [
        item.get("name", "") if isinstance(item, dict) else item
        for item in interventions
    ]
    return {
        "Название исследования": normalize_match_text(trial.get("title")),
        "Описание записи": normalize_match_text(trial.get("summary") or trial.get("abstract")),
        "Изучаемые состояния": normalize_match_text(" ".join(map(str, trial.get("conditions_list") or []))),
        "Вмешательства": normalize_match_text(" ".join(map(str, intervention_names))),
    }


def match_query_terms(trial: dict, query_terms: list[str]) -> tuple[list[str], dict[str, list[str]]]:
    """Match each user term against explicit fields and report where it matched."""
    fields = registry_match_fields(trial)
    matched: list[str] = []
    match_fields: dict[str, list[str]] = {}
    for term in query_terms:
        variants = term_variants(str(term))
        found_fields = [
            field
            for field, text in fields.items()
            if any(_contains_phrase(text, variant) for variant in variants)
        ]
        if found_fields:
            matched.append(str(term))
            match_fields[str(term)] = found_fields
    return matched, match_fields
