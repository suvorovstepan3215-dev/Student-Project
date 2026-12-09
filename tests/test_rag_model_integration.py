"""Integration contracts for the reference chat and configurable RAG threshold."""
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Лекция_3'))
import evidence_rag
import embeddings
import llm_client
import reference_chat


def test_reference_ui_passes_shared_config_to_model(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(embeddings.E5Embedder, '_encode', lambda self, texts: [[1.0] + [0.0] * 383 for _ in texts])
    calls = []
    def fake_completion(messages, **kwargs):
        calls.append((messages, kwargs))
        return {'text': 'Ответ по источнику [kr:dm2-2024#1].'}
    monkeypatch.setattr(llm_client, 'chat_completion', fake_completion)
    app = AppTest.from_file(str(ROOT / 'Лекция_3/reference_app.py'), default_timeout=60)
    config = {'provider': 'gigachat', 'base_url': llm_client.GIGACHAT_BASE_URL,
              'model': llm_client.GIGACHAT_DEFAULT_MODEL, 'api_key': 'test-only', 'allow_remote': True}
    app.session_state['rag_provider_config'] = config
    app.run()
    assert not app.exception
    next(x for x in app.slider if x.label == 'Порог сходства').set_value(0.05)
    app.chat_input[0].set_value('метформин').run()
    assert not app.exception
    assert len(calls) == 1
    assert calls[0][1]['session_config'] == config
    assert any('Ответ по источнику' in x.value for x in app.markdown)


def test_reference_alarm_blocks_model_and_search(monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError('must not run')
    monkeypatch.setattr(reference_chat, 'search', fail)
    result = reference_chat.answer('у пациента боль в груди', llm=fail)
    assert result['stop_reason'] == 'alarm'
    assert result['model_used'] is False


def test_model_failure_falls_back_without_secret(monkeypatch):
    monkeypatch.setattr(reference_chat, 'search', lambda *a, **kw: {'hits': [
        {'id': 'a#1', 'title': 't', 'text': 'text', 'source': 's', 'year': '2024', 'version': '1'}],
        'has_support': True, 'max_similarity': .9})
    monkeypatch.setattr(reference_chat, 'find_missing_topic', lambda *args: None)
    def fail(messages):
        raise RuntimeError('secret-api-key')
    result = reference_chat.answer('метформин', llm=fail)
    assert result['status'] == 'answered' and not result['model_used']
    assert 'RuntimeError' in result['model_error']
    assert 'secret-api-key' not in str(result)
    assert result['trace'][-2]['status'] == 'error'


def test_rag_threshold_passed_and_validated(monkeypatch):
    monkeypatch.setattr(embeddings.E5Embedder, '_encode', lambda self, texts: [[1.0] + [0.0] * 383 for _ in texts])
    captured = {}
    original = evidence_rag.refusal_decision
    def spy(*args, **kwargs):
        captured['threshold'] = kwargs['lexical_threshold']
        return original(*args, **kwargs)
    monkeypatch.setattr(evidence_rag, 'refusal_decision', spy)
    result = evidence_rag.answer_with_rag(evidence_rag.DEMO_RAG_QUESTION,
        date_from=date(2026, 1, 1), date_to=date(2026, 1, 1),
        offline=True, use_llm=False, refusal_threshold=0.62)
    assert captured['threshold'] == .62
    assert result['context']['refusal_threshold'] == .62
    with pytest.raises(ValueError):
        evidence_rag.retrieve_fragments('вопрос', date_from=date(2026, 1, 1),
            date_to=date(2026, 1, 1), offline=True, refusal_threshold=1.1)


def test_similarity_filter_rejects_fragments_and_reports_why(monkeypatch):
    from evidence_index import HybridIndex, Chunk
    index = HybridIndex([Chunk(id='a', doc_id='a', title='a', source='demo', text='long text ' * 10),
                         Chunk(id='b', doc_id='b', title='b', source='demo', text='long text ' * 10)],
                        embed=lambda s: [1.0, 0.0] if s.startswith('a') else [0.0, 1.0],
                        query_embed=lambda s: [1.0, 0.0])
    assert index.similarities('q', ['a', 'b']) == {'a': 1.0, 'b': 0.0}
    monkeypatch.setattr(evidence_rag, 'build_index', lambda records: index)
    result = evidence_rag.answer_with_rag('вопрос', date_from=date(2026, 1, 1),
        date_to=date(2026, 1, 1), offline=True, use_llm=False, min_similarity=0.5)
    assert [f['id'] for f in result['fragments']] == ['a']
    assert result['context']['dropped_similarity'] == 1
    result = evidence_rag.answer_with_rag('вопрос', date_from=date(2026, 1, 1),
        date_to=date(2026, 1, 1), offline=True, use_llm=False, min_similarity=1.0)
    assert all(f['similarity'] >= 1.0 for f in result['fragments'])


def test_obsolete_embedder_cannot_be_selected(monkeypatch):
    monkeypatch.setenv('REFERENCE_EMBEDDER', 'hashed')
    with pytest.raises(embeddings.EmbedderNotAvailable):
        embeddings.resolve()
