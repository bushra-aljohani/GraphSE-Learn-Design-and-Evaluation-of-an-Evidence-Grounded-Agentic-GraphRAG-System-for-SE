from pathlib import Path
from eval.system_validation.a1_knowledge_integrity.audit_a1 import effective_span, merge_key, normalize, replay_gate, schema_violations, span_page_reason

def test_normalization_preserves_numbered_citation_asterisk():
    assert normalize('*Design*  [3*, c1]') == 'Design [3*, c1]'

def test_heading_echo_is_removed_without_fuzzy_body_matching():
    chunk = '3.1.2. Boundary Value Analysis\n\nTest cases are chosen at boundaries.'
    span = 'Boundary Value Analysis\n\nTest cases are chosen at boundaries.'
    assert effective_span(span, chunk) == 'Test cases are chosen at boundaries.'

def test_span_and_page_reject_unknown_or_nonverbatim_evidence():
    chunks = {'c1': {'text': 'A source sentence.', 'page_start': 4, 'page_end': 4}}
    assert span_page_reason({'source_chunk_id': 'missing'}, chunks) == 'unknown_source_chunk'
    assert span_page_reason({'source_chunk_id': 'c1', 'source_text_span': 'Invented', 'page': 4}, chunks) == 'span_not_verbatim'
    assert span_page_reason({'source_chunk_id': 'c1', 'source_text_span': 'A source sentence.', 'page': 5}, chunks) == 'page_out_of_range'

def test_replay_gate_requires_relation_endpoints_to_pass():
    chunks = {'c1': {'text': 'Alpha relates to Beta.', 'page_start': 1, 'page_end': 1}}
    raw = [{'_kind': 'node', 'name': 'Alpha', 'source_chunk_id': 'c1', 'source_text_span': 'Alpha', 'page': 1}, {'_kind': 'relation', 'type': 'related_to', 'from': 'Alpha', 'to': 'Beta', 'source_chunk_id': 'c1', 'source_text_span': 'Alpha relates to Beta.', 'page': 1}]
    passed, rejected, reasons = replay_gate(raw, chunks)
    assert len(passed) == 1
    assert len(rejected) == 1
    assert reasons['to_endpoint_not_gate_passed'] == 1

def test_merge_key_distinguishes_separately_supported_edges():
    base = {'type': 'related_to', 'from_canonical_id': 'a', 'to_canonical_id': 'b', 'page': 1, 'source_text_span': 'one'}
    other = {**base, 'source_text_span': 'two'}
    assert merge_key(base) != merge_key(other)

def test_schema_check_rejects_unknown_type_and_bad_confidence():
    schema = {'node_types': {'Concept': {}}, 'relation_types': {'related_to': {}}}
    row = {'_kind': 'node', 'name': 'X', 'type': 'Invented', 'support_status': 'EXPLICIT', 'source_chunk_id': 'c1', 'page': 1, 'source_text_span': 'X', 'confidence': 1.2}
    assert schema_violations(row, schema) == ['unknown_type', 'invalid_confidence']
