import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import evidence_navigator as navigator_module  # noqa: E402
from evidence_navigator import (  # noqa: E402
    DEFAULT_SOURCES,
    deduplicate_records,
    parse_medicines,
    parse_terms,
    retain_records_mentioning_all_medicines,
    search_evidence,
)
from results import SearchResults  # noqa: E402


def test_parse_terms_and_medicines_are_bounded_and_deduplicated():
    assert parse_terms(" diabetes \n\ncardiovascular\ndiabetes ") == ["diabetes", "cardiovascular"]
    assert parse_medicines("warfarin, ibuprofen\nwarfarin") == ["warfarin", "ibuprofen"]
    with pytest.raises(ValueError):
        parse_terms("\n")
    with pytest.raises(ValueError):
        parse_medicines("a, b, c, d, e")


def test_medication_filter_requires_every_supplied_ingredient():
    records = [
        {"title": "Warfarin and ibuprofen: a review", "abstract": "Risks are discussed."},
        {"title": "Warfarin alone", "abstract": "No second drug mentioned."},
        {"title": "Combination review", "abstract": "WARFARIN was compared with ibuprofen."},
    ]
    found = retain_records_mentioning_all_medicines(records, ["warfarin", "ibuprofen"])
    assert found == [records[0], records[2]]


def test_dedup_merges_metadata_and_keeps_source_provenance():
    records = deduplicate_records(
        [
            {"source": "crossref", "identifier": "crossref:doi", "doi": "https://doi.org/10.1/ABC", "title": "Paper"},
            {"source": "pubmed", "identifier": "pubmed:10", "pmid": "10", "doi": "10.1/abc", "abstract": "A short abstract"},
        ]
    )
    assert len(records) == 1
    assert records[0]["source"] == "pubmed"
    assert records[0]["abstract"] == "A short abstract"
    assert set(records[0]["evidence_sources"]) == {"crossref", "pubmed"}


def test_medication_search_uses_local_summaries_and_does_not_save_history():
    calls = {}

    def fake_search(**kwargs):
        calls.update(kwargs)
        return SearchResults(
            [
                {"title": "Warfarin and ibuprofen interaction", "abstract": "A literature abstract."},
                {"title": "Warfarin safety", "abstract": "A single medicine."},
            ],
            errors=[{"source": "openalex", "code": "offline", "message": "Unavailable"}],
            source_statuses={"europepmc": "ok", "openalex": "error"},
        )

    brief = search_evidence(
        mode="medication_safety",
        terms=["warfarin", "ibuprofen"],
        date_from=date(2020, 1, 1),
        date_to=date(2025, 1, 1),
        search_runner=fake_search,
    )

    assert len(brief.items) == 1
    assert brief.partial is True
    assert brief.errors[0]["source"] == "openalex"
    assert calls["engine"] == "sumy"
    assert calls["save_history"] is False
    assert calls["session_history"] == []
    assert calls["sources"] == list(DEFAULT_SOURCES)
    assert len(calls["sources"]) >= 7
    assert "drug interaction" in calls["topics"]


def test_clinicaltrials_only_search_supports_1000_without_general_processing(monkeypatch):
    calls = {}

    def fake_fetch(topics, rows, date_from, date_to):
        calls.update(topics=topics, rows=rows)
        return SearchResults([{"trial_id": "NCT00000001", "title": "Trial"}])

    monkeypatch.setattr(navigator_module.clinicaltrials_agent, "fetch", fake_fetch)
    brief = search_evidence(
        mode="literature",
        terms=["diabetes"],
        date_from=date(2020, 1, 1),
        date_to=date(2025, 1, 1),
        rows=1000,
        sources=["clinicaltrials"],
        search_runner=lambda **kwargs: pytest.fail("General pipeline must not truncate the registry batch"),
    )

    assert calls == {"topics": ["diabetes"], "rows": 1000}
    assert brief.items[0]["trial_id"] == "NCT00000001"
    assert brief.source_statuses == {"clinicaltrials": "ok"}
