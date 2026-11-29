"""ClinicalTrials.gov API v2 adapter for registry records, not published outcomes."""

from __future__ import annotations

import re
from datetime import date

from network import public_requests as requests
from results import SearchResults, SourceUnavailable
from utils import resolve_date_range
from validation import bounded_int, clean_topics

SOURCE_ID = "clinicaltrials"
SOURCE_NAME = "ClinicalTrials.gov registry"
API_URL = "https://clinicaltrials.gov/api/v2/studies"
USER_AGENT = "medical-evidence-navigator/1.0"


def _date(value) -> str:
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        try:
            return date.fromisoformat(value).isoformat()
        except ValueError:
            return ""
    if re.fullmatch(r"\d{4}-\d{2}", value):
        return value
    if re.fullmatch(r"\d{4}", value):
        return value
    return ""


def _outcome_items(results: dict) -> list[dict]:
    """Extract primary outcomes and reported measurements without interpretation."""
    module = (results.get("outcomeMeasuresModule") or {}) if isinstance(results, dict) else {}
    output = []
    for measure in module.get("outcomeMeasures") or []:
        if not isinstance(measure, dict):
            continue
        title = str(measure.get("title") or "").strip()
        if not title:
            continue
        analyses = []
        for analysis in measure.get("analyses") or []:
            if not isinstance(analysis, dict):
                continue
            parts = []
            for key, label in (("paramType", "Тип показателя"), ("paramValue", "Значение"), ("dispersionType", "Разброс"), ("dispersionValue", "Значение разброса"), ("ciLowerLimit", "Нижняя граница ДИ"), ("ciUpperLimit", "Верхняя граница ДИ"), ("pValue", "p-value"), ("groupsDescription", "Группы")):
                value = analysis.get(key)
                if value not in (None, ""):
                    parts.append(f"{label}: {value}")
            if parts:
                analyses.append("; ".join(parts))
        measurements = []
        for result_class in measure.get("classes") or []:
            if not isinstance(result_class, dict):
                continue
            for category in result_class.get("categories") or []:
                if not isinstance(category, dict):
                    continue
                for entry in category.get("measurements") or []:
                    if not isinstance(entry, dict):
                        continue
                    parts = [str(category.get("title") or "").strip()]
                    for key, label in (("value", "значение"), ("spread", "разброс"), ("lowerLimit", "нижняя граница"), ("upperLimit", "верхняя граница"), ("comment", "примечание")):
                        value = entry.get(key)
                        if value not in (None, ""):
                            parts.append(f"{label}: {value}")
                    if any(parts):
                        measurements.append("; ".join(part for part in parts if part))
        output.append({
            "type": str(measure.get("type") or ""),
            "title": title,
            "description": str(measure.get("description") or "").strip(),
            "time_frame": str(measure.get("timeFrame") or "").strip(),
            "unit_of_measure": str(measure.get("unitOfMeasure") or "").strip(),
            "reporting_status": str(measure.get("reportingStatus") or "").strip(),
            "analyses": analyses[:10],
            "measurements": measurements[:20],
        })
        if len(output) >= 20:
            break
    return output


def _to_item(study: dict) -> dict:
    protocol = study.get("protocolSection") or {}
    identification = protocol.get("identificationModule") or {}
    status = protocol.get("statusModule") or {}
    description = protocol.get("descriptionModule") or {}
    conditions = protocol.get("conditionsModule") or {}
    design = protocol.get("designModule") or {}
    interventions = protocol.get("armsInterventionsModule") or {}
    sponsor_module = protocol.get("sponsorCollaboratorsModule") or {}
    contacts_locations = protocol.get("contactsLocationsModule") or {}
    eligibility_module = protocol.get("eligibilityModule") or {}
    results_section = study.get("resultsSection") or {}
    outcome_measures = _outcome_items(results_section)
    enrollment = design.get("enrollmentInfo") or {}
    nct_id = str(identification.get("nctId") or "").strip()
    first_posted = _date((status.get("studyFirstPostDateStruct") or {}).get("date"))
    conditions_text = ", ".join(str(item).strip() for item in conditions.get("conditions") or [] if item)
    phases = ", ".join(str(item) for item in (design.get("phases") or []))
    intervention_items = [
        item
        for item in interventions.get("interventions") or []
        if isinstance(item, dict) and item.get("name")
    ]
    treatment_names = ", ".join(str(item.get("name") or "").strip() for item in intervention_items)
    summary = " ".join(str(description.get(key) or "").strip() for key in ("briefSummary", "detailedDescription") if description.get(key))
    if conditions_text:
        summary = f"Conditions: {conditions_text}. {summary}".strip()
    lead_sponsor = sponsor_module.get("leadSponsor") or {}
    sponsor_name = str(lead_sponsor.get("name") or "").strip()
    sponsor_class = str(lead_sponsor.get("class") or "").strip()
    locations = contacts_locations.get("locations") or []
    countries = sorted({str(loc.get("country") or "").strip() for loc in locations if isinstance(loc, dict) and loc.get("country")})
    eligibility = {
        "sex": str(eligibility_module.get("sex") or "").strip(),
        "minimum_age": str(eligibility_module.get("minimumAge") or "").strip(),
        "maximum_age": str(eligibility_module.get("maximumAge") or "").strip(),
        "healthy_volunteers": eligibility_module.get("healthyVolunteers"),
        "std_ages": [str(age) for age in (eligibility_module.get("stdAges") or []) if age],
    }
    primary_outcomes = []
    for outcome in (protocol.get("outcomesModule") or {}).get("primaryOutcomes") or []:
        if not isinstance(outcome, dict):
            continue
        measure = str(outcome.get("measure") or "").strip()
        if measure:
            primary_outcomes.append({
                "measure": measure,
                "time_frame": str(outcome.get("timeFrame") or "").strip(),
                "description": str(outcome.get("description") or "").strip(),
            })
        if len(primary_outcomes) >= 5:
            break
    return {
        "source": SOURCE_ID,
        "identifier": f"clinicaltrials:{nct_id}" if nct_id else SOURCE_ID,
        "trial_id": nct_id,
        "title": str(identification.get("briefTitle") or identification.get("officialTitle") or "(без названия)"),
        "url": f"https://clinicaltrials.gov/study/{nct_id}" if nct_id else "",
        "abstract": summary,
        "published": first_posted,
        "venue": SOURCE_NAME,
        "article_types": ["Реестр исследования; не статья и не оценка результатов"],
        "study_status": str(status.get("overallStatus") or ""),
        "study_type": str(design.get("studyType") or ""),
        "study_phases": phases,
        "conditions_list": [str(item).strip() for item in conditions.get("conditions") or [] if item],
        "interventions_list": [
            {"name": str(item.get("name") or "").strip(), "type": str(item.get("type") or "").strip()}
            for item in intervention_items
        ],
        "interventions": treatment_names,
        "primary_completion_date": _date((status.get("primaryCompletionDateStruct") or {}).get("date")),
        "study_start_date": _date((status.get("startDateStruct") or {}).get("date")),
        "completion_date": _date((status.get("completionDateStruct") or {}).get("date")),
        "enrollment_count": enrollment.get("count"),
        "enrollment_type": str(enrollment.get("type") or ""),
        "has_results": study.get("hasResults") is True or bool(outcome_measures),
        "outcome_measures": outcome_measures,
        "primary_outcomes": primary_outcomes,
        "sponsor": sponsor_name,
        "sponsor_class": sponsor_class,
        "location_count": len(locations),
        "countries": countries[:12],
        "eligibility": eligibility,
    }


def fetch(topics: list[str], rows: int = 20, date_from: date | None = None, date_to: date | None = None):
    topics = clean_topics(topics)
    bounded_int(rows, "rows", 1, 1000)
    start, end = resolve_date_range(date_from=date_from, date_to=date_to)
    params = {
        "query.term": " OR ".join(f'"{topic.replace(chr(34), " ")}"' for topic in topics),
        "pageSize": rows,
        "format": "json",
        "sort": "StudyFirstPostDate:desc",
    }
    response = requests.get(API_URL, params=params, headers={"User-Agent": USER_AGENT}, timeout=25)
    response.raise_for_status()
    data = response.json()
    studies = data.get("studies") if isinstance(data, dict) else None
    if not isinstance(studies, list):
        raise SourceUnavailable("Изменился формат ответа ClinicalTrials.gov.")
    result = SearchResults()
    for study in studies[:rows]:
        try:
            item = _to_item(study)
            published = item["published"]
            year = int(published[:4]) if published and published[:4].isdigit() else None
            if not item["trial_id"] or not item["url"] or year is None or not (start.year <= year <= end.year):
                result.warnings.append({"source": SOURCE_ID, "code": "out_of_range_or_incomplete", "message": "Запись ClinicalTrials.gov без подходящей даты или ID пропущена."})
                continue
            result.append(item)
        except (AttributeError, TypeError, ValueError):
            result.warnings.append({"source": SOURCE_ID, "code": "invalid_record", "message": "Некорректная запись ClinicalTrials.gov пропущена."})
    return result
