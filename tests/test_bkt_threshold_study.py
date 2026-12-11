"""Offline checks for the BKT threshold study (no database access; the live BKT code is only imported)."""
import numpy as np
import pytest
from learner_model.bkt import _bkt_step
from scripts import bkt_threshold_study as study
PARAMS = {'p_L0': 0.3, 'p_T': 0.3, 'p_G': 0.2, 'p_S': 0.1}

@pytest.mark.parametrize('p', [0.01, 0.3, 0.61, 0.95])
@pytest.mark.parametrize('correct', [True, False])
def test_both_study_rules_match_the_live_update(p, correct):
    assert float(study.step(np.array(p), np.array(correct), study.SYSTEM, 'current')) == pytest.approx(_bkt_step(p, correct, PARAMS, rule='correct_only'))
    assert float(study.step(np.array(p), np.array(correct), study.SYSTEM, 'standard')) == pytest.approx(_bkt_step(p, correct, PARAMS, rule='standard'))

def test_key_deterministic_quantities():
    assert study.correct_run_to(0.6, 0.3, study.SYSTEM, 'current') == 1
    assert study.correct_run_to(0.95, 0.3, study.SYSTEM, 'current') == 2
    assert study.theoretical_minimum(study.SYSTEM, 'standard') == pytest.approx(0.342857, abs=1e-05)
    assert study.theoretical_minimum(study.SYSTEM, 'current') < 1e-06
    assert [study.acceptable_lag(t, study.SYSTEM, 'current') for t in study.THRESHOLDS] == [2, 2, 3, 3, 4]

def test_simulation_is_seeded_and_shows_the_threshold_trade_off():
    known, correct = study.students('best', study.SYSTEM, np.random.default_rng(study.SEED))
    low = study.evaluate(known, correct, 0.6, study.SYSTEM, 'current')
    high = study.evaluate(known, correct, 0.95, study.SYSTEM, 'current')
    assert high['premature'] < low['premature'] and high['over_practice'] > low['over_practice']
    again = study.evaluate(*study.students('best', study.SYSTEM, np.random.default_rng(study.SEED)), 0.95, study.SYSTEM, 'current')
    assert again == high
