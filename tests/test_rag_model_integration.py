"""Integration contracts for the reference chat and configurable RAG threshold."""
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'Лекция_3'))
import embeddings
import evidence_rag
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
    from evidence_index import Chunk, HybridIndex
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


def test_numeric_query_keeps_real_citations_and_verbatim_numbers(monkeypatch):
    hit = {'id': 'kr:dm2-2024#1', 'title': 'Документ', 'text': 'При СКФ ниже 45 доза уменьшается вдвое.',
           'source': 'учебный', 'year': '2024', 'version': '2024'}
    monkeypatch.setattr(reference_chat, 'search', lambda *a, **kw: {
        'hits': [hit], 'has_support': True, 'max_similarity': .9})
    monkeypatch.setattr(reference_chat, 'find_missing_topic', lambda *a: None)
    def never_call(messages):
        raise AssertionError('Числовой ответ должен быть дословной цитатой')
    result = reference_chat.answer('какая доза метформина при снижении СКФ', llm=never_call)
    assert result['answer'].count('[kr:dm2-2024#1]') == 1
    assert hit['text'] in result['answer']
    assert result['citations']['ok'] and not result['model_used']
    assert result['verbatim_numbers'] and '‹из инструмента›' not in result['answer']
    assert all(step['tool'] != 'egfr_stage' for step in result['trace'])


def test_ui_mcp_requires_explicit_egfr_value_and_never_uses_fake_default(monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(embeddings.E5Embedder, '_encode', lambda self, texts: [[1.0] + [0.0] * 383 for _ in texts])
    calls = []
    def fake_mcp(tool, arguments):
        calls.append((tool, arguments))
        return {'ok': False, 'error': 'test failure'}
    monkeypatch.setattr(reference_chat, 'call_mcp', fake_mcp)
    app = AppTest.from_file(str(ROOT / 'Лекция_3/reference_app.py'), default_timeout=60).run()
    assert not app.exception
    next(x for x in app.slider if x.label == 'Порог сходства').set_value(.05)
    app.chat_input[0].set_value('какая доза метформина при снижении СКФ').run()
    assert not app.exception and not calls
    assert any('[kr:dm2-2024#1]' in x.value for x in app.markdown)
    next(x for x in app.button if x.label == 'Вызвать egfr_stage через MCP').click().run()
    assert not app.exception and not calls
    assert any('Введите значение СКФ' in x.value for x in app.warning)
    app.number_input[0].set_value(42.5)
    next(x for x in app.button if x.label == 'Вызвать egfr_stage через MCP').click().run()
    assert not app.exception
    assert calls == [('egfr_stage', {'egfr_ml_min': 42.5})]
    assert any('test failure' in x.value for x in app.error)


def test_lexical_support_uses_best_single_fragment_and_distinct_stems():
    fragments = [{'title': '', 'text': 'метформином в почечных исследованиях'},
                 {'title': '', 'text': 'беременность'}]
    terms = ['метформин', 'почки', 'беременность', 'метформина']
    # Повторяющиеся основы метформин/метформина учитываются один раз.
    # Во втором фрагменте найдено одно слово, в первом — тоже одно.
    assert evidence_rag.support_score(fragments, terms) == .333


def test_real_mcp_egfr_stage_and_tool_error():
    response = reference_chat.call_mcp('egfr_stage', {'egfr_ml_min': 42.5})
    assert response['ok'], response.get('error')
    assert response['source'] == 'mcp:stdio'
    assert response['result']['egfr'] == 42.5
    assert response['result']['stage'] == 'G3b'
    invalid = reference_chat.call_mcp('egfr_stage', {'egfr_ml_min': 300})
    assert not invalid['ok'] and invalid.get('error')


def test_bilingual_lexical_variants_count_once_and_preserve_question_details():
    q = 'какая доза метформина при снижении СКФ'
    terms = evidence_rag.build_query_terms(q, evidence_rag.detect_drug_entities(q))
    russian = [{'title': '', 'text': 'метформин доза снижение СКФ'}]
    english = [{'title': '', 'text': 'metformin dose reduced eGFR'}]
    mixed = [{'title': '', 'text': 'metformin метформин'}]
    assert evidence_rag.support_score(russian, terms, question=q) == 1
    assert evidence_rag.support_score(english, terms, question=q) == 1
    assert evidence_rag.support_score(mixed, terms, question=q) == .25
    bilingual = 'метформин metformin доза dose'
    assert evidence_rag.support_score([{'text': 'metformin dose'}], [], question=bilingual) == 1.0
    assert evidence_rag.support_score([{'text': 'погода'}], terms, question=q) == 0
    assert evidence_rag.support_score([{'text': 'погода'}], [], question='что') == 0


def test_alarm_and_scope_stop_before_network_and_model(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('network or model must not run')
    monkeypatch.setattr(evidence_rag, 'synthesize_query_terms', forbidden)
    monkeypatch.setattr(evidence_rag, '_collect_literature', forbidden)
    monkeypatch.setattr(evidence_rag, '_collect_guidelines', forbidden)
    monkeypatch.setattr(evidence_rag, 'chat_completion', forbidden)
    for question, reason in [('у пациента боль в груди', 'alarm'),
                             ('сколько стоит метформин в аптеке', 'out_of_scope')]:
        kwargs = {'date_from': date(2026,1,1), 'date_to': date(2026,1,1),
                  'session_llm_config': {'provider':'remote'}, 'offline': False}
        raw = evidence_rag.retrieve_fragments(question, **kwargs)
        result = evidence_rag.answer_with_rag(question, **kwargs)
        assert raw['refusal_code'] == reason
        assert result['is_refusal'] and not result['llm_used'] and not result['fragments']
        assert 'не вызывались' in result['answer']


def test_semantic_similarity_uses_index_not_missing_hit_vectors(monkeypatch):
    from evidence_index import Chunk, HybridIndex
    index = HybridIndex([Chunk(id='a', doc_id='a', title='a', source='s', text='long text ' * 10)],
                        embed=lambda text: [0.0, 1.0], query_embed=lambda text: [1.0, 0.0])
    monkeypatch.setattr(evidence_rag, 'build_index', lambda records: index)
    result = evidence_rag.retrieve_fragments('метформин', date_from=date(2026,1,1),
                                             date_to=date(2026,1,1), offline=True)
    assert result['semantic_similarity'] == 0.0
    assert result['refused'] is True


def test_reference_missing_citations_do_not_pass_validation():
    assert not reference_chat.check_citations('Ответ без ссылки.', ['kr:dm2-2024#1'])['ok']
    assert reference_chat.check_citations('Цитата [kr:dm2-2024#1].', ['kr:dm2-2024#1'])['ok']


def test_whether_to_take_drug_is_not_misclassified_as_price():
    assert evidence_rag.out_of_scope('стоит ли принимать метформин') is None
    assert evidence_rag.out_of_scope('сколько стоит метформин в аптеке')['id'] == 'price'


def test_alarm_ui_shows_stop_without_trying_retrieval(monkeypatch):
    from streamlit.testing.v1 import AppTest
    def forbidden(*args, **kwargs):
        raise AssertionError('network or model must not run')
    monkeypatch.setattr(evidence_rag, '_collect_literature', forbidden)
    monkeypatch.setattr(evidence_rag, 'synthesize_query_terms', forbidden)
    monkeypatch.setattr(evidence_rag, 'chat_completion', forbidden)
    app = AppTest.from_file(str(ROOT / 'app.py'), default_timeout=60).run()
    app.text_area(key='rag_question').set_value('у пациента боль в груди')
    app.button(key='run_rag').click().run(timeout=60)
    assert not app.exception
    result = app.session_state['rag_result']
    assert result['refusal_code'] == 'alarm' and not result['llm_used']
    assert any('обнаружен тревожный признак' in m.value for m in app.markdown)


def test_similarity_reported_before_filter_and_empty_index(tmp_path):
    db = tmp_path / 'reference.db'
    corpus = [{'identifier': 'a', 'title': 'A', 'source': 'demo', 'status': 'active',
               'abstract': 'A sufficiently long text about metformin that makes an active searchable fragment. ' * 2}]
    reference_chat.build_index(corpus, path=db, embed=lambda text: [1.0, 0.0])
    result = reference_chat.search('q', path=db, threshold=0.87, embed=lambda text: [0.6, 0.8])
    assert result['hits'] == [] and result['max_similarity'] == pytest.approx(0.6)
    negative = reference_chat.search('q', path=db, threshold=0.87, embed=lambda text: [-1.0, 0.0])
    assert negative['max_similarity'] == -1.0
    empty = reference_chat.search('q', path=tmp_path / 'empty.db', embed=lambda text: [1.0, 0.0])
    assert empty['max_similarity'] is None and not empty['has_support']


def test_citation_metric_counts_sources_not_claims():
    allowed = ['a#1', 'b#1']
    value = reference_chat.check_citations('Первое [1]. Второе [a#1].', allowed)
    assert value['ok'] and value['coverage'] == .5
    assert value['metric'] == 'fraction_of_retrieved_fragments_cited'
    bad = reference_chat.check_citations('Первое [1]. Другое [3].', allowed)
    assert not bad['ok'] and bad['unknown'] == ['3']


@pytest.mark.parametrize('model_text', [
    'Пациента необходимо предупредить о необходимости прекратить приём [a#1].',
    'Принимайте лекарство [a#1].',
    'Доза составляет 999 мг [a#1].',
    'Доза составляет две таблетки [a#1].',
    'Без ссылки.',
    'Утверждение с известной ссылкой [a#1]. Другое без ссылки.',
    'Неверная ссылка [fake#1].',
])
def test_unsafe_or_uncited_model_reply_falls_back(monkeypatch, model_text):
    hit = {'id': 'a#1', 'title': 'Учебный фрагмент', 'text': 'Содержимое источника.',
           'source': 'учебный', 'year': '2024', 'version': '2024'}
    monkeypatch.setattr(reference_chat, 'search', lambda *a, **kw: {
        'hits': [hit], 'has_support': True, 'max_similarity': .9})
    monkeypatch.setattr(reference_chat, 'find_missing_topic', lambda *a: None)
    result = reference_chat.answer('метформин', llm=lambda messages: model_text)
    assert result['model_attempted'] and not result['model_used']
    assert result['guard_reason'] and hit['text'] in result['answer']
    assert model_text not in result['answer']


def test_exact_numeric_excerpt_keeps_adjacent_conditions_and_full_source_available():
    from evidence_index import chunk_document
    documents = reference_chat.load_corpus()
    doc = next(item for item in documents if item['identifier'] == 'kr:dm2-2024')
    chunks = chunk_document(doc)
    hits = [{'id': c.id, 'doc_id': c.doc_id, 'title': c.title, 'text': c.text,
             'source': c.source, 'year': '2024'} for c in chunks]
    selected = reference_chat.select_verbatim_passages('какая доза метформина при снижении СКФ', hits)
    assert len(selected) == 1 and selected[0]['id'] == 'kr:dm2-2024#1'
    assert 'ниже 45' in selected[0]['text'] and 'ниже 30' in selected[0]['text']
    assert selected[0]['text'] in hits[0]['text']
    assert len(selected[0]['text']) < len(hits[0]['text'])
    assert hits[1]['text'] != selected[0]['text']


def test_smoke_evaluator_reports_mismatches_and_hits():
    from tools.eval_reference_smoke import run_cases
    cases = [
        {'id': 'a', 'category': 'answerable', 'question': 'a', 'expected_status': 'answered', 'expected_hit': 'a#1'},
        {'id': 'b', 'category': 'missing', 'question': 'b', 'expected_status': 'refused'},
    ]
    result = run_cases(cases, lambda q: {'status': 'answered', 'hits': [{'id': 'a#1'}], 'max_similarity': .89})
    assert result[0]['passed'] and not result[1]['passed']
    assert result[0]['best_similarity'] == .89
