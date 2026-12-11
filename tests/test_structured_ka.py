"""learner_model.policy.get_structured_ka - groups a KA's concept pool into
its real SWEBOK v4 numbered sections for the student6 Course page (Phase 4).
Runs against the local Neo4j graph, like the rest of the suite already does
for anything reading graph structure."""
from fastapi.testclient import TestClient
from api.main import app
from learner_model.policy import get_ka_concept_ids, get_structured_ka

def test_structured_ka_groups_units_in_order():
    result = get_structured_ka('KA03')
    assert result['ka_id'] == 'KA03'
    numbers = [unit['number'] for unit in result['units']]
    assert numbers == sorted(numbers, key=int)
    assert len(numbers) >= 1

def test_structured_ka_places_every_concept_exactly_once():
    pool = {c['id'] for c in get_ka_concept_ids('KA03')}
    result = get_structured_ka('KA03')
    seen = []
    for unit in result['units']:
        for concept in unit['concepts']:
            seen.append(concept['id'])
    assert set(seen) <= pool
    assert len(seen) == len(set(seen))

def test_structured_ka_concepts_carry_names_and_neighbor_shape():
    result = get_structured_ka('KA03')
    flat = [c for unit in result['units'] for c in unit['concepts']]
    assert flat, 'expected at least one concept back for KA03'
    sample = flat[0]
    assert sample['name']
    assert isinstance(sample['predecessors'], list)
    assert isinstance(sample['successors'], list)
    for neighbor in sample['predecessors'] + sample['successors']:
        assert set(neighbor) == {'id', 'name'}

def test_structured_ka_api_route():
    with TestClient(app) as client:
        res = client.get('/concepts/structured', params={'ka_id': 'KA03'})
    assert res.status_code == 200
    body = res.json()
    assert body['ka_id'] == 'KA03'
    assert body['units']
