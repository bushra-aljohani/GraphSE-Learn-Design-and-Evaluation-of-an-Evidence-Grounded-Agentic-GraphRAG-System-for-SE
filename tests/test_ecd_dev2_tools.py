"""Offline checks for the G6-v2 development tools: the held-out partition and
the judge-v2 re-judge script. No model calls."""
import hashlib
import json
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import pytest
from assessment.ecd_pipeline import Pipeline
from scripts import build_heldout_partition as partition
from scripts import rejudge_ecd_items as rejudge
from scripts.run_ecd_research_batch import OUT, trace_events, used_concepts

@pytest.fixture(scope='module')
def built():
    return build_once()

def build_once():
    return partition.build(Pipeline())

def test_partition_keeps_every_development_concept_and_its_passages_out_of_heldout(built):
    side = {f['family_id']: f['side'] for f in built['families']}
    family_of = {c: f['family_id'] for f in built['families'] for c in f['concepts']}
    dev = used_concepts(partition.DEV_RUNS) | set(Pipeline().reference_ids)
    assert dev and all((side[family_of[c]] == 'development' for c in dev))
    dev_chunks = {ch for f in built['families'] if f['side'] == 'development' for ch in f['chunks']}
    held_chunks = {ch for f in built['families'] if f['side'] == 'heldout' for ch in f['chunks']}
    assert not dev_chunks & held_chunks
    assert sorted((c for f in built['families'] for c in f['concepts'])) == sorted(set(family_of))

def test_evaluation_sample_is_heldout_capped_per_family_and_deterministic(built):
    side = {f['family_id']: f['side'] for f in built['families']}
    sample = built['evaluation_sample']
    assert sample and all((side[s['family_id']] == 'heldout' for s in sample))
    per_family = {}
    for s in sample:
        per_family[s['family_id']] = per_family.get(s['family_id'], 0) + 1
    assert max(per_family.values()) <= partition.MAX_PER_FAMILY
    assert {s['stratum'] for s in sample} <= {'rich', 'expandable', 'sparse'}
    assert build_once()['content_sha256'] == built['content_sha256']

def test_written_proposal_matches_a_rebuild(built):
    if not partition.TARGET.exists():
        pytest.skip('proposal not written in this checkout')
    written = json.loads(partition.TARGET.read_text(encoding='utf-8'))
    assert written['content_sha256'] == built['content_sha256']
    assert written['status'] == 'proposed_not_frozen'

def test_rejudge_cases_carry_the_unmodified_v1_verdicts():
    cases = rejudge.cases()
    assert [c['kind'] for c in cases].count('original') == 15 and [c['kind'] for c in cases].count('defect') == 12
    for c in (c for c in cases if c['kind'] == 'original'):
        recorded = next((e for e in trace_events(c['source_trace_id']) if e['event_type'] == 'research_item_recorded'))
        assert recorded['judge'] == c['v1'] and recorded['item'] == c['item']
        assert 'assumptions_contradictory' not in c['v1']

def test_rejudge_refuses_to_reuse_a_run_directory(tmp_path):
    (tmp_path / 'existing').mkdir()
    with pytest.raises(ValueError, match='Refusing to reuse'):
        rejudge.run('existing', 0.03, out=tmp_path)

def test_g6_sources_are_untouched_by_the_rejudge_outputs():
    run = OUT / 'g6-dev-rejudge-v2'
    if not run.exists():
        pytest.skip('re-judge not run in this checkout')
    assert sorted((p.name for p in run.iterdir())) == ['comparison.json', 'predictions.jsonl', 'summary.json']
    predictions = (OUT / 'g6-dev-1/defect_test/predictions.jsonl').read_text(encoding='utf-8').splitlines()
    assert all(('assumptions_contradictory' not in json.loads(l).get('verdict', {}) for l in predictions))
