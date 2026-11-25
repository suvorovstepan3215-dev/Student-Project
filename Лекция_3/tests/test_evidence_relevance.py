from evidence_relevance import match_query_terms


def test_relevance_reports_exact_fields_and_known_spelling_variants():
    trial = {
        "title": "An open-label T2DM study",
        "summary": "The registry description mentions the study design.",
        "conditions_list": ["Diabetes Mellitus, Type 2"],
        "interventions_list": [{"name": "Metformin hydrochloride", "type": "DRUG"}],
    }

    matched, fields = match_query_terms(trial, ["Type 2 diabetes", "метформин", "kidney disease"])

    assert matched == ["Type 2 diabetes", "метформин"]
    assert fields["Type 2 diabetes"] == ["Название исследования", "Изучаемые состояния"]
    assert fields["метформин"] == ["Вмешательства"]


def test_relevance_does_not_infer_a_match_from_unrelated_fields():
    trial = {
        "title": "Obesity study",
        "summary": "Semaglutide is listed in the record.",
        "conditions_list": ["Obesity"],
        "interventions_list": ["Semaglutide"],
    }

    assert match_query_terms(trial, ["Type 2 diabetes", "metformin"]) == ([], {})
