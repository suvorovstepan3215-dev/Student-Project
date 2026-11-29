"""MCP surface for RAG: bounded inputs, honest statuses, no hidden model spend."""

import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
if str(PROJECT) not in sys.path:
    sys.path.insert(0, str(PROJECT))

import mcp_service  # noqa: E402


def test_empty_question_is_an_error_not_a_crash():
    result = mcp_service.answer_evidence_question("   ")
    assert result["status"] == "error"
    assert result["not_clinical_advice"] is True


def test_oversized_question_is_rejected():
    result = mcp_service.answer_evidence_question("я" * 1001)
    assert result["status"] == "error"
    assert "символов" in result["error"]


def test_rows_outside_bounds_are_rejected():
    with pytest.raises(ValueError):
        mcp_service.answer_evidence_question("metformin", rows=999)


def test_llm_is_off_by_default(monkeypatch):
    captured = {}

    def fake_answer(question, **kwargs):
        captured.update(kwargs)
        return {
            "question": question,
            "query_terms": [question],
            "entities": [],
            "records_found": 0,
            "chunks_indexed": 0,
            "fragments": [],
            "answer": "нет",
            "llm_used": False,
            "llm_error": "",
            "citation_check": {"ok": True},
            "warnings": [],
            "errors": [],
            "not_checked": [],
        }

    import evidence_rag

    monkeypatch.setattr(evidence_rag, "answer_with_rag", fake_answer)
    result = mcp_service.answer_evidence_question("metformin")
    assert captured["use_llm"] is False, "сервер не должен тратить свой LLM по умолчанию"
    assert result["status"] == "not_found"
    assert result["not_clinical_advice"] is True


def test_partial_status_when_citations_are_broken(monkeypatch):
    import evidence_rag

    monkeypatch.setattr(
        evidence_rag,
        "answer_with_rag",
        lambda *a, **k: {
            "question": "q",
            "query_terms": ["q"],
            "entities": [],
            "records_found": 1,
            "chunks_indexed": 1,
            "fragments": [{"rank": 1, "id": "x#1", "title": "t", "text": "text", "url": "", "source": "s", "published": "", "version": ""}],
            "answer": "факт [1] и выдумка [9]",
            "llm_used": True,
            "llm_error": "",
            "citation_check": {"ok": False, "unknown": [9]},
            "warnings": [],
            "errors": [],
            "not_checked": [],
        },
    )
    result = mcp_service.answer_evidence_question("q")
    assert result["status"] == "partial"
    assert result["citation_check"]["unknown"] == [9]


def test_evaluate_retrieval_returns_report_and_flag():
    report = mcp_service.evaluate_retrieval(4)
    assert report["not_clinical_advice"] is True
    assert report["provenance"] == "synthetic_labelled_corpus"
    assert "recall" in report["arms"]["hybrid"]


def test_evaluate_retrieval_rejects_bad_k():
    with pytest.raises(ValueError):
        mcp_service.evaluate_retrieval(0)
