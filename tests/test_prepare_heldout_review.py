"""D-7 regression: the review-pack scope filter must recognise every arm label and fail on an
unknown one, instead of silently dropping items (the 15 pre-registered A2 legacy items were
lost because the key says "legacy_baseline", not "legacy")."""
import pytest
from scripts.prepare_heldout_review import arm_of, select_scope

def _rows(*specs):
    rows = [{'review_id': rid, 'concept_id': cid} for rid, cid, _ in specs]
    key = {rid: {'arm': arm, 'concept_id': cid} for rid, cid, arm in specs}
    return (rows, key)

def test_arm_labels_map_explicitly_and_unknown_labels_fail():
    assert arm_of('ecd') == 'ecd' and arm_of('legacy') == 'legacy' and (arm_of('legacy_baseline') == 'legacy')
    for bad in ('Legacy', 'baseline', '', 'ecd_v2'):
        with pytest.raises(ValueError, match='Unknown arm label'):
            arm_of(bad)

def test_scope_b_keeps_legacy_baseline_items_on_a2_concepts():
    rows, key = _rows(('R1', 'E1', 'ecd'), ('R2', 'E1', 'legacy_baseline'), ('R3', 'G1', 'legacy_baseline'), ('R4', 'G2', 'legacy_baseline'))
    chosen = {r['review_id'] for r in select_scope(rows, key, eligible={'E1'}, a2={'G1'})}
    assert chosen == {'R1', 'R2', 'R3'}

def test_scope_filter_fails_on_unknown_label_even_outside_scope():
    rows, key = _rows(('R1', 'E1', 'ecd'), ('R9', 'G9', 'legacy-baseline'))
    with pytest.raises(ValueError, match="Unknown arm label 'legacy-baseline'"):
        select_scope(rows, key, eligible={'E1'}, a2=set())
