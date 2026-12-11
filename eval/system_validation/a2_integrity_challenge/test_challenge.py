import copy
from eval.system_validation.a2_integrity_challenge.run_challenge import gate_reason, mutate_bad_confidence, mutate_nonverbatim, schema_rejects, wilson
from ingestion.route_items import route_relation
SCHEMA = {'node_types': {'Concept': {}}, 'relation_types': {'related_to': {}}}

def node():
    return {'_kind': 'node', 'name': 'Alpha', 'type': 'Concept', 'support_status': 'EXPLICIT', 'source_chunk_id': 'c1', 'page': 1, 'source_text_span': 'Alpha is defined here.', 'confidence': 0.9}

def test_production_response_schema_rejects_unknown_type():
    row = node()
    row['type'] = 'Invented'
    assert schema_rejects(row, 'node', SCHEMA, 'c1')

def test_documented_confidence_bound_is_not_in_response_schema():
    row = node()
    mutate_bad_confidence(row)
    assert not schema_rejects(row, 'node', SCHEMA, 'c1')

def test_production_gate_detects_nonverbatim_mutation():
    row = node()
    mutate_nonverbatim(row)
    chunks = {'c1': {'text': 'Alpha is defined here.', 'page_start': 1, 'page_end': 1}}
    assert gate_reason(row, chunks, {'alpha'}) == 'source_text_span not found verbatim in chunk text'

def test_endpoint_gate_detects_unknown_target():
    relation = {'_kind': 'relation', 'from': 'Alpha', 'to': 'Missing', 'source_chunk_id': 'c1', 'page': 1, 'source_text_span': 'Alpha relates to Missing.'}
    chunks = {'c1': {'text': 'Alpha relates to Missing.', 'page_start': 1, 'page_end': 1}}
    assert gate_reason(relation, chunks, {'alpha'}) == 'to endpoint did not pass the gate'

def test_wilson_interval_contains_observed_rate():
    lower, upper = wilson(18, 20)
    assert lower < 0.9 < upper

def test_high_risk_and_unknown_relations_route_to_review():
    for relation_type in ('prerequisite_of', 'contrasts_with', 'assessed_by', 'misconception_about', 'unknown'):
        destination, _ = route_relation({'type': relation_type, 'support_status': 'EXPLICIT'})
        assert destination == 'validation_queue'
