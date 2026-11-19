from __future__ import annotations

import re

import pytest

from pubmed_summarizer import summarize_abstract


def test_lsa_summary_contains_only_sentences_from_the_source_abstract():
    abstract = (
        "This fictional study evaluates a new early warning score in a simulated cohort. "
        "Researchers compare the score with a prespecified benchmark over twelve months. "
        "The example reports no real patients and makes no clinical recommendation."
    )

    summary = summarize_abstract(abstract, max_sentences=2)

    original_sentences = re.split(r"(?<=[.!?])\s+|\n+", abstract)
    selected_sentences = re.split(r"(?<=[.!?])\s+|\n+", summary.text)
    assert summary.method in {"sumy_lsa", "sumy_lsa_regex", "first_sentences"}
    assert summary.text
    assert len(selected_sentences) <= 2
    assert all(sentence in original_sentences for sentence in selected_sentences)
    assert summary.text != abstract


def test_short_abstract_is_shown_as_a_verbatim_excerpt():
    abstract = "One sentence. A second sentence."

    summary = summarize_abstract(abstract, max_sentences=2)

    assert summary.text == abstract
    assert summary.method == "abstract_excerpt"


def test_empty_abstract_and_sentence_limit_validation():
    assert summarize_abstract("  ").text == ""
    with pytest.raises(ValueError, match="одного до трёх"):
        summarize_abstract("A short abstract.", max_sentences=0)
