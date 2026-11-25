import sys
from datetime import date
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import pubmed_agent  # noqa: E402
from evidence_navigator import EvidenceBrief  # noqa: E402
from evidence_radar import search_trial_publications  # noqa: E402
from results import SearchResults  # noqa: E402


def test_pubmed_nct_query_uses_secondary_source_id_field():
    query = pubmed_agent.build_query(["NCT01234567"], date(1900, 1, 1), date(2026, 12, 31))
    assert "NCT01234567[Secondary Source ID]" in query
    assert "Title/Abstract" not in query


def test_fetch_linked_publications_validates_identifier_and_uses_unbounded_dates(monkeypatch):
    calls = {}

    def fake_fetch(topics, rows, date_from, date_to):
        calls.update(topics=topics, rows=rows, date_from=date_from, date_to=date_to)
        return SearchResults()

    monkeypatch.setattr(pubmed_agent, "fetch", fake_fetch)
    with pytest.raises(ValueError):
        pubmed_agent.fetch_linked_publications("not-an-nct")
    pubmed_agent.fetch_linked_publications("nct01234567", rows=5)
    assert calls["topics"] == ["NCT01234567"]
    assert calls["rows"] == 5
    assert calls["date_from"] == date(1900, 1, 1)


def test_radar_links_trials_to_pubmed_records_and_reports_no_match_honestly():
    calls = []

    def fake_trials(**kwargs):
        calls.append(kwargs)
        return EvidenceBrief(
            mode="literature",
            query_terms=["diabetes"],
            items=[
                {"trial_id": "NCT01234567", "title": "Trial with publication", "study_status": "COMPLETED"},
                {"trial_id": "NCT07654321", "title": "Trial not indexed in PubMed"},
            ],
            source_statuses={"clinicaltrials": "ok"},
        )

    def fake_linked(nct_id, rows):
        if nct_id == "NCT01234567":
            return SearchResults([{"pmid": "123", "title": "Linked paper"}])
        return SearchResults()

    radar = search_trial_publications(
        terms=["diabetes"],
        date_from=date(2020, 1, 1),
        date_to=date(2025, 1, 1),
        trial_limit=4,
        linked_search=fake_linked,
        trial_search=fake_trials,
    )
    assert calls[0]["sources"] == ["clinicaltrials"]
    assert len(radar.trials) == 2
    assert radar.publication_count == 1
    assert radar.source_statuses["pubmed:NCT01234567"] == "ok"
    assert radar.source_statuses["pubmed:NCT07654321"] == "ok"
    assert not radar.errors


def test_radar_records_pubmed_link_failures_and_bounds_trial_count():
    def fake_trials(**kwargs):
        return EvidenceBrief(
            mode="literature",
            query_terms=["asthma"],
            items=[{"trial_id": "NCT01234567", "title": "Example"}],
        )

    def fail_linked(*args, **kwargs):
        raise TimeoutError("synthetic timeout")

    radar = search_trial_publications(
        terms=["asthma"],
        date_from=date(2020, 1, 1),
        date_to=date(2025, 1, 1),
        trial_search=fake_trials,
        linked_search=fail_linked,
    )
    assert radar.source_statuses["pubmed:NCT01234567"] == "error"
    assert radar.errors[0]["code"] == "link_search_failed"
    with pytest.raises(ValueError):
        search_trial_publications(
            terms=["asthma"],
            date_from=date(2020, 1, 1),
            date_to=date(2025, 1, 1),
            trial_limit=1001,
            trial_search=fake_trials,
        )


def test_radar_can_skip_pubmed_checks_for_large_trial_sets():
    checks = []

    def fake_trials(**kwargs):
        return EvidenceBrief(
            mode="literature",
            query_terms=["diabetes"],
            items=[
                {"trial_id": f"NCT{index:08d}", "title": f"Trial {index}"}
                for index in range(1, 4)
            ],
        )

    def fake_linked(nct_id, rows):
        checks.append(nct_id)
        return SearchResults()

    radar = search_trial_publications(
        terms=["diabetes"],
        date_from=date(2020, 1, 1),
        date_to=date(2025, 1, 1),
        trial_limit=1000,
        pubmed_check_limit=1,
        trial_search=fake_trials,
        linked_search=fake_linked,
    )
    assert len(radar.trials) == 3
    assert checks == ["NCT00000001"]
    assert radar.warnings[0]["code"] == "link_check_limit"
