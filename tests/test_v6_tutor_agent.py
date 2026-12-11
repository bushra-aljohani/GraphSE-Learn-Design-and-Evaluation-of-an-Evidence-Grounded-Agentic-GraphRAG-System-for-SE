import json
import sys
import types
from agents import v6_tutor_agent as tutor

def test_explicit_intents_override_generic_adaptation():
    assert tutor.classify_intent('Explain it more simply') == 'simplify'
    assert tutor.classify_intent('Explain this exact code line by line') == 'walkthrough'
    assert tutor.classify_intent('What happens if the input is zero?') == 'probe_example'
    assert tutor.classify_intent('Why did you use assert?') == 'explain_choice'

def test_language_change_preserves_comparison_or_walkthrough_target():
    comparison = {'action': 'compare', 'target': 'comparison', 'language': 'en'}
    assert {k: tutor.classify_request('Explain it in Arabic', comparison)[k] for k in ('action', 'target', 'language')} == {'action': 'compare', 'target': 'comparison', 'language': 'ar'}
    walkthrough = {'action': 'walkthrough', 'target': 'current_asset', 'language': 'en', 'asset_id': 'asset_1'}
    translated = tutor.classify_request('اشرحه بالعربي', walkthrough)
    assert {k: translated[k] for k in ('action', 'target', 'language')} == {'action': 'walkthrough', 'target': 'current_asset', 'language': 'ar'}
    assert tutor.classify_request('Simplify the condition only', walkthrough)['target'] == 'condition'
    assert tutor.classify_request('How is that different from cohesion?')['action'] == 'compare'

def test_walkthrough_uses_physical_line_numbers_and_exact_code():
    asset = {'type': 'code', 'title': 'Example', 'content': 'class A:\n\n    def run(self):\n        assert True', 'provenance': 'generated_illustration'}
    result = {'presentation': {'kind': 'walkthrough', 'sections': [{'title': 'A', 'steps': [{'line_number': 1, 'explanation': 'class'}, {'line_number': 3, 'explanation': 'method'}, {'line_number': 4, 'explanation': 'check'}]}]}}
    view = tutor._canonicalize_presentation(result, 'walkthrough', asset)
    assert [step['line_number'] for step in view['sections'][0]['steps']] == [1, 3, 4]
    assert view['sections'][0]['steps'][2]['code'] == '        assert True'

def test_only_exact_duplicate_asset_fence_is_removed():
    asset = {'content': 'x = 1\nassert x == 1'}
    answer = 'Intro\n```python\nx = 1\nassert x == 1\n```\nDone'
    assert tutor._strip_duplicate_asset(answer, asset) == 'Intro\n\nDone'

def test_misconception_requires_supported_high_confidence_explicit_claim():
    base = {'answer': 'Correction', 'in_scope': True, 'citation_refs': [0], 'asset': None, 'misconception': {'label': 'overgeneralization', 'student_claim': 'All branches means all paths', 'correction': 'Branch coverage does not establish all paths', 'confidence': 0.85}}
    citations = [{'page': 1, 'source_text_span': 'Branch coverage checks branch outcomes.'}]
    assert tutor._parse(json.dumps(base), citations, None, {'action': 'explain', 'target': 'current_concept', 'language': 'en'})['misconception']
    base['misconception']['confidence'] = 0.5
    assert tutor._parse(json.dumps(base), citations, None, {'action': 'explain', 'target': 'current_concept', 'language': 'en'})['misconception'] is None

def test_branch_coverage_guard_detects_path_claim():
    assert tutor._coverage_conflation('100% branch coverage ensures every possible execution path is tested')
    assert not tutor._coverage_conflation('Branch coverage checks outcomes but does not guarantee every path')
    assert not tutor._coverage_conflation('Branch coverage checks outcomes. Path coverage considers all possible execution paths.')

def test_request_contains_history_and_exact_asset_without_replacing_it(monkeypatch):
    captured = {}
    usage = types.SimpleNamespace(prompt_tokens=10, completion_tokens=5)
    raw = json.dumps({'answer': 'Line 1 defines the function. Line 2 keeps the assertion as a check.', 'in_scope': True, 'citation_refs': [0], 'response_type': 'grounded_text', 'intent': 'walkthrough', 'asset': {'type': 'code', 'title': 'replacement', 'content': "print('changed')", 'provenance': 'generated_illustration'}})

    class Completions:

        def create(self, **kwargs):
            captured.update(kwargs)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=raw))], usage=usage)

    class OpenAI:

        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setenv('OPENAI_API_KEY', 'test')
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=OpenAI))
    monkeypatch.setattr(tutor, 'log_run', lambda **kwargs: None)
    asset = {'type': 'code', 'title': 'original', 'content': "assert classify(0) == 'zero'", 'provenance': 'generated_illustration'}
    result = tutor.answer('s1', 'branch', 'Branch Coverage', [{'page': 1, 'source_text_span': 'Branch coverage exercises outcomes.'}], 'Explain that exact code line by line', 'developing', [{'role': 'student', 'content': 'Show code'}, {'role': 'tutor', 'content': 'Here is the example'}], asset, {'relationships': []})
    messages = captured['messages']
    assert any((message['content'] == 'Show code' for message in messages))
    assert any((message['content'] == 'Here is the example' for message in messages))
    assert asset['content'] in messages[-1]['content']
    assert result['asset'] is None
    assert "print('changed')" not in result['answer']

def test_confusion_and_meta_classification_preserve_focus():
    focus = {'action': 'compare', 'target': 'comparison', 'language': 'en'}
    assert tutor.classify_request('still not clear and confusing', focus)['action'] == 'repair'
    assert tutor.classify_request('still not clear and confusing', focus)['target'] == 'comparison'
    assert tutor.classify_request('ما فهمت، مو واضح', focus)['action'] == 'repair'
    assert tutor.classify_request('who are you?', focus)['action'] == 'meta'
    assert tutor.classify_request('what can you do?', focus)['target'] == 'capabilities'

def test_concept_explanation_after_identity_does_not_inherit_meta_focus_or_language():
    identity = {'action': 'meta', 'target': 'tutor_role', 'language': 'ar'}
    arabic = tutor.classify_request('طيب اشرحلي', identity)
    assert {k: arabic[k] for k in ('action', 'target', 'language')} == {'action': 'explain', 'target': 'current_concept', 'language': 'ar'}
    explicit = tutor.classify_request('اشرح المفهوم', identity)
    assert {k: explicit[k] for k in ('action', 'target', 'language')} == {'action': 'explain', 'target': 'current_concept', 'language': 'ar'}
    english = tutor.classify_request('explain the concept', identity)
    assert {k: english[k] for k in ('action', 'target', 'language')} == {'action': 'explain', 'target': 'current_concept', 'language': 'en'}

def test_visible_repetition_checks_sections_and_repair_clears_presentation():
    focus = {'response_excerpt': 'Make vs manual compilation', 'presentation': {'kind': 'comparison', 'sections': [{'title': 'Make', 'body': 'Make runs configured build rules.'}]}}
    result = {'answer': 'Make vs manual compilation', 'presentation': {'kind': 'comparison', 'sections': [{'title': 'Make', 'body': 'Make runs configured build rules.'}]}}
    assert tutor._quality_problem(result, 'repair', [], None, 'Make', focus)
    parsed = tutor._parse(json.dumps({**result, 'in_scope': True, 'citation_refs': [0], 'misconception': {'label': 'concept_confusion', 'student_claim': 'confused', 'correction': 'x', 'confidence': 0.9}}), [{'page': 1, 'source_text_span': 'Make builds an application.'}], None, {'action': 'repair', 'target': 'comparison', 'language': 'en'})
    parsed = tutor._flatten_repair(parsed)
    assert parsed['presentation'] == {'kind': 'markdown', 'sections': []}
    assert parsed['misconception'] is None

def test_repeated_explain_request_must_change_the_explanation():
    focus = {'action': 'explain', 'target': 'current_concept', 'response_excerpt': 'A service is a small independent unit.', 'presentation': {'kind': 'markdown', 'sections': []}}
    repeated = {'answer': 'A service is a small independent unit.', 'citation_refs': [0], 'presentation': {'kind': 'markdown', 'sections': []}}
    assert tutor._quality_problem(repeated, 'explain', [], None, 'Services', focus)

def test_compound_example_and_transform_requests_keep_all_dimensions():
    focus = {'action': 'create_example', 'target': 'current_concept', 'language': 'ar', 'asset_id': 'scenario-1'}
    request = tutor.classify_request('أعطيني مثال اخر ابسط', focus)
    assert request['action'] == 'create_example'
    assert request['output_format'] == 'prose'
    assert request['modifiers'] == {'simpler': True, 'another': True}
    flow = tutor.classify_request('can u make a flowchart', focus)
    assert {k: flow[k] for k in ('action', 'target', 'output_format')} == {'action': 'transform_asset', 'target': 'current_asset', 'output_format': 'diagram'}
    table = tutor.classify_request('Show that as a table instead', focus)
    assert table['action'] == 'transform_asset' and table['output_format'] == 'table'

def test_arabic_transform_step_and_recall_paraphrases():
    focus = {'asset_id': 'scenario-1', 'language': 'ar'}
    assert tutor.classify_request('حوّل المثال لمخطط', focus)['output_format'] == 'diagram'
    step = tutor.classify_request('اشرح الخطوة الثانية', focus)
    assert step['action'] == 'explain_step' and step['step_number'] == 2
    recall = tutor.classify_request('ارجع للمخطط السابق', focus)
    assert recall['action'] == 'recall_asset' and recall['output_format'] == 'diagram'

def test_requested_deliverable_validation_and_raw_marker_cleanup():
    diagram = {'asset': {'type': 'mermaid', 'title': 'Teaching illustration', 'content': 'flowchart TD\n A[Start] --> B[Done]'}, 'answer': 'Illustrative scenario [0]', 'citation_refs': [0], 'presentation': {'kind': 'markdown', 'sections': []}}
    req = {'output_format': 'diagram', 'modifiers': {}}
    assert tutor._quality_problem(diagram, 'transform_asset', [], None, 'CMMI', {}, req) is None
    diagram['asset']['content'] = 'not a diagram'
    assert 'diagram' in tutor._quality_problem(diagram, 'transform_asset', [], None, 'CMMI', {}, req).lower()
    assert tutor._clean_answer('Supported by the source. [0]', None, 'en') == 'Supported by the source.'

def test_mermaid_rejects_sequence_note_syntax_in_flowchart():
    assert not tutor._valid_mermaid('flowchart TD\n A[Plug] --> B[Socket]\n note right of B: "detail"')

def test_parse_supplies_default_mermaid_direction():
    raw = json.dumps({'answer': 'Diagram', 'in_scope': True, 'citation_refs': [], 'asset': {'type': 'mermaid', 'title': 'Teaching illustration', 'content': 'flowchart\n A[Plug] --> B[Socket]', 'provenance': 'generated_illustration'}, 'presentation': {'kind': 'markdown', 'sections': []}})
    request = {'action': 'transform_asset', 'target': 'current_asset', 'language': 'en', 'output_format': 'diagram', 'modifiers': {}}
    result = tutor._parse(raw, [], {'type': 'scenario', 'content': 'plug and socket'}, request)
    assert result['asset']['content'].startswith('flowchart TD\n')
    assert tutor._valid_mermaid(result['asset']['content'])

def test_table_step_rejects_markdown_syntax_explanation():
    current = {'type': 'table', 'content': '| Part | Meaning |\n|---|---|\n| Socket | Stable |'}
    result = {'answer': 'The second step is the Markdown separator between the header and content.', 'asset': None}
    request = {'output_format': 'prose', 'modifiers': {}}
    problem = tutor._quality_problem(result, 'explain_step', [], current, 'Coupling', {}, request)
    assert problem and 'data row' in problem

def test_meta_answers_do_not_require_citations(monkeypatch):
    usage = types.SimpleNamespace(prompt_tokens=8, completion_tokens=4)
    raw = json.dumps({'answer': 'I am the GraphSE-Learn tutor.', 'in_scope': True, 'citation_refs': [], 'response_type': 'conversational', 'presentation': {'kind': 'markdown', 'sections': []}, 'asset': None})

    class Completions:

        def create(self, **kwargs):
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(content=raw))], usage=usage)

    class OpenAI:

        def __init__(self, **kwargs):
            self.chat = types.SimpleNamespace(completions=Completions())
    monkeypatch.setenv('OPENAI_API_KEY', 'test')
    monkeypatch.setitem(sys.modules, 'openai', types.SimpleNamespace(OpenAI=OpenAI))
    monkeypatch.setattr(tutor, 'log_run', lambda **kwargs: None)
    result = tutor.answer('s1', 'make', 'Make', [], 'who are you?', 'foundation', [], None, None, None)
    assert result['in_scope'] is True
    assert result['citation_refs'] == []
    assert result['action'] == 'meta'
