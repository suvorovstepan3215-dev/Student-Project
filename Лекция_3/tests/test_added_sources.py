import sys
from datetime import date
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

import clinicaltrials_agent  # noqa: E402
import crossref_agent  # noqa: E402
import pubmed_agent  # noqa: E402
from tests.helpers import END, START, FakeResponse  # noqa: E402


def test_pubmed_fetch_uses_eutils_and_normalizes_citation(monkeypatch):
    calls = []
    xml = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>12345</PMID><Article><ArticleTitle>Diabetes trial</ArticleTitle><Journal><Title>Example Medical Journal</Title><JournalIssue><PubDate><Year>2025</Year><Month>4</Month><Day>3</Day></PubDate></JournalIssue></Journal><AuthorList><Author><ForeName>Ada</ForeName><LastName>Doctor</LastName></Author></AuthorList><Abstract><AbstractText Label='BACKGROUND'>A study about diabetes.</AbstractText></Abstract></Article></MedlineCitation><PubmedData><ArticleIdList><ArticleId IdType='doi'>10.1000/example</ArticleId></ArticleIdList></PubmedData></PubmedArticle></PubmedArticleSet>"""

    def fake_request(url, params, *, xml=False):
        calls.append((url, params, xml))
        if xml:
            return pubmed_agent.ET.fromstring(xml_payload)
        return {"esearchresult": {"idlist": ["12345"]}}

    xml_payload = xml
    monkeypatch.setattr(pubmed_agent, "_request", fake_request)
    result = pubmed_agent.fetch(["diabetes"], 5, START, END)
    assert result[0]["pmid"] == "12345"
    assert result[0]["doi"] == "10.1000/example"
    assert result[0]["published"] == "2025-04-03"
    assert result[0]["abstract"] == "BACKGROUND: A study about diabetes."
    assert result[0]["authors_list"] == ["Ada Doctor"]
    assert len(calls) == 2 and "esearch.fcgi" in calls[0][0] and "efetch.fcgi" in calls[1][0]
    assert "[Title/Abstract]" in calls[0][1]["term"]


def test_crossref_fetch_normalizes_doi_abstract_and_date(monkeypatch):
    monkeypatch.setattr(
        crossref_agent.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(
            {
                "message": {
                    "items": [
                        {
                            "DOI": "10.1000/test",
                            "title": ["Diabetes evidence"],
                            "abstract": "<jats:p>Evidence on diabetes.</jats:p>",
                            "published-print": {"date-parts": [[2024, 5, 9]]},
                            "container-title": ["Clinical Journal"],
                            "is-referenced-by-count": 8,
                            "type": "journal-article",
                        }
                    ]
                }
            }
        ),
    )
    result = crossref_agent.fetch(["diabetes"], 5, START, END)
    assert result[0]["doi"] == "10.1000/test"
    assert result[0]["published"] == "2024-05-09"
    assert result[0]["abstract"] == "Evidence on diabetes."
    assert result[0]["cited_by_count"] == 8


def test_clinicaltrials_fetch_marks_registry_and_status(monkeypatch):
    monkeypatch.setattr(
        clinicaltrials_agent.requests,
        "get",
        lambda *args, **kwargs: FakeResponse(
            {
                "studies": [
                    {
                        "hasResults": True,
                        "resultsSection": {
                            "outcomeMeasuresModule": {
                                "outcomeMeasures": [{
                                    "type": "PRIMARY",
                                    "title": "Change in HbA1c",
                                    "description": "Difference from baseline.",
                                    "timeFrame": "Week 24",
                                    "unitOfMeasure": "percentage points",
                                    "reportingStatus": "POSTED",
                                    "analyses": [{
                                        "paramType": "MEAN",
                                        "paramValue": "-0.4",
                                        "ciLowerLimit": "-0.6",
                                        "ciUpperLimit": "-0.2",
                                        "pValue": "0.01",
                                    }],
                                }]
                            }
                        },
                        "protocolSection": {
                            "identificationModule": {"nctId": "NCT01234567", "briefTitle": "Diabetes study"},
                            "statusModule": {
                                "overallStatus": "COMPLETED",
                                "studyFirstPostDateStruct": {"date": "2024-02-01"},
                            },
                            "descriptionModule": {"briefSummary": "Study record summary."},
                            "conditionsModule": {"conditions": ["Type 2 diabetes"]},
                            "designModule": {"studyType": "INTERVENTIONAL", "phases": ["PHASE3"]},
                            "armsInterventionsModule": {
                                "interventions": [{"name": "Metformin", "type": "DRUG"}]
                            },
                        }
                    }
                ]
            }
        ),
    )
    result = clinicaltrials_agent.fetch(["diabetes"], 5, date(2020, 1, 1), END)
    assert result[0]["trial_id"] == "NCT01234567"
    assert result[0]["study_status"] == "COMPLETED"
    assert result[0]["published"] == "2024-02-01"
    assert "Type 2 diabetes" in result[0]["abstract"]
    assert result[0]["study_phases"] == "PHASE3"
    assert result[0]["interventions"] == "Metformin"
    assert result[0]["conditions_list"] == ["Type 2 diabetes"]
    assert result[0]["interventions_list"] == [{"name": "Metformin", "type": "DRUG"}]
    assert result[0]["has_results"] is True
    assert result[0]["outcome_measures"][0]["title"] == "Change in HbA1c"
    assert result[0]["outcome_measures"][0]["time_frame"] == "Week 24"
    assert result[0]["outcome_measures"][0]["unit_of_measure"] == "percentage points"
    assert "p-value: 0.01" in result[0]["outcome_measures"][0]["analyses"][0]
    assert "не статья" in result[0]["article_types"][0]


def test_clinicaltrials_fetch_accepts_the_1000_record_graph_limit(monkeypatch):
    calls = {}

    def fake_get(url, *, params, **kwargs):
        calls.update(url=url, params=params)
        return FakeResponse({"studies": []})

    monkeypatch.setattr(clinicaltrials_agent.requests, "get", fake_get)
    clinicaltrials_agent.fetch(["diabetes"], rows=1000, date_from=date(2020, 1, 1), date_to=END)
    assert calls["params"]["pageSize"] == 1000
