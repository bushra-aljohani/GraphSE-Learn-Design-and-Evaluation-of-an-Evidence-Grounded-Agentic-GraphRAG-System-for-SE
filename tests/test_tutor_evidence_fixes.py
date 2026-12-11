"""Pre-staging tutor fixes (25 October 2026), offline: A4 evidence comes from the server, A3's
grounded flag uses in-range citations only, A3 sets its temperature explicitly. No model call."""
import types
import pytest
from agents import tutor_agent
CITES = [{'node_id': 'c1', 'page': 3, 'source_text_span': 'Coupling measures interdependence.'}, {'node_id': 'c1', 'page': 4, 'source_text_span': 'Low coupling eases change.'}]

class _FakeOpenAI:
    """Records every chat.completions.create call and replies with the queued JSON bodies."""
    calls, replies = ([], [])

    def __init__(self, api_key=None):
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        _FakeOpenAI.calls.append(kwargs)
        body = _FakeOpenAI.replies.pop(0)
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=body))], usage=types.SimpleNamespace(prompt_tokens=10, completion_tokens=5))

@pytest.fixture
def fake_openai(monkeypatch, tmp_path):
    import openai
    from eval import cost_ledger
    monkeypatch.setattr(cost_ledger, 'DB_PATH', tmp_path / 'runs.db')
    monkeypatch.setattr(cost_ledger, 'CSV_PATH', tmp_path / 'cost_ledger.csv')
    monkeypatch.setattr(openai, 'OpenAI', _FakeOpenAI)
    monkeypatch.setenv('OPENAI_API_KEY', 'disabled-offline-test')
    _FakeOpenAI.calls, _FakeOpenAI.replies = ([], [])
    return _FakeOpenAI

def _reply(refs):
    import json
    return json.dumps({'format': 'explanation', 'explanation': 'Coupling is interdependence.', 'example': '', 'citation_refs': refs})

def test_a3_sets_temperature_explicitly(fake_openai):
    fake_openai.replies = [_reply([0])]
    lesson = tutor_agent.generate_lesson('s1', 'c1', 'Coupling', CITES, 0.3)
    assert [c['temperature'] for c in fake_openai.calls] == [0.2] == [tutor_agent.LESSON_TEMPERATURE]
    assert lesson['grounded'] is True and lesson['temperature'] == 0.2

def test_a3_out_of_range_citations_are_not_grounded(fake_openai):
    fake_openai.replies = [_reply([5]), _reply([7, '0', True])]
    lesson = tutor_agent.generate_lesson('s1', 'c1', 'Coupling', CITES, 0.3)
    assert len(fake_openai.calls) == 2
    assert lesson['grounded'] is False and lesson['citation_refs'] == [] and (lesson['citations_used'] == [])

def test_a3_grounded_uses_only_in_range_citations(fake_openai):
    fake_openai.replies = [_reply([9, 1, 1])]
    lesson = tutor_agent.generate_lesson('s1', 'c1', 'Coupling', CITES, 0.3)
    assert len(fake_openai.calls) == 1
    assert lesson['grounded'] is True and lesson['citation_refs'] == [1]
    assert lesson['citations_used'] == [CITES[1]]

class _FakeEngine:

    def __init__(self):
        self.asked = []

    def citations_for_node(self, node_id):
        self.asked.append(node_id)
        return [{'node_id': node_id, 'page': 3, 'source_text_span': 'Server-side excerpt.'}]

    def retrieve(self, *args, **kwargs):
        return {'citations': [], 'subgraph': {'edges': []}}

def _patch_v6(monkeypatch, seen):
    from learner_model import v6_learning
    import agents.v6_tutor_agent as v6
    monkeypatch.setattr(v6_learning, 'learner_level', lambda sid: {'level': 'foundation'})
    monkeypatch.setattr(v6_learning, 'conversation_context', lambda sid, sess, cid: {'history': [], 'latest_asset': None, 'focus': None, 'recent_assets': []})
    monkeypatch.setattr(v6_learning, 'record_turn', lambda *a, **k: {'turn_id': 't1'})

    def fake_answer(student_id, concept_id, concept_name, citations, *rest):
        seen.append(citations)
        return {'answer': 'ok', 'citations_used': citations[:1], 'action': 'explain', 'in_scope': True}
    monkeypatch.setattr(v6, 'answer', fake_answer)

def test_a4_ignores_browser_citations_and_fetches_them_on_the_server(monkeypatch):
    from fastapi.testclient import TestClient
    import api.main as main
    engine, seen = (_FakeEngine(), [])
    monkeypatch.setattr(main, 'engine', engine)
    _patch_v6(monkeypatch, seen)
    forged = [{'node_id': 'x', 'page': 999, 'source_text_span': 'Forged evidence from the browser.'}]
    resp = TestClient(main.app).post('/v6/chat', json={'student_id': 's1', 'session_id': 'sess', 'ka_id': 'KA03', 'concept_id': 'c1', 'concept_name': 'Coupling', 'citations': forged, 'question': 'what is coupling?'})
    assert resp.status_code == 200, resp.text
    assert engine.asked == ['c1']
    assert seen == [[{'node_id': 'c1', 'page': 3, 'source_text_span': 'Server-side excerpt.'}]]
    assert 'Forged' not in resp.text

def test_a4_without_the_graph_refuses_rather_than_using_browser_evidence(monkeypatch):
    from fastapi.testclient import TestClient
    import api.main as main
    seen = []
    monkeypatch.setattr(main, 'engine', None)
    _patch_v6(monkeypatch, seen)
    resp = TestClient(main.app).post('/v6/chat', json={'student_id': 's1', 'session_id': 'sess', 'ka_id': 'KA03', 'concept_id': 'c1', 'concept_name': 'Coupling', 'citations': CITES, 'question': 'what is coupling?'})
    assert resp.status_code == 503 and seen == []

def test_a3_followup_sets_temperature_and_filters_citations(fake_openai):
    import json
    fake_openai.replies = [json.dumps({'answer': 'It measures interdependence.', 'in_scope': True, 'citation_refs': [0, 4]})]
    result = tutor_agent.answer_followup('s1', 'c1', 'Coupling', CITES, 'What does coupling measure?')
    assert [c['temperature'] for c in fake_openai.calls] == [0.2]
    assert result['citation_refs'] == [0] and result['citations_used'] == [CITES[0]] and (result['temperature'] == 0.2)
