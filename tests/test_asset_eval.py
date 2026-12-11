import json
from pathlib import Path
import eval.asset_eval as module

def test_quadratic_kappa_identity_and_disagreement():
    assert module.quadratic_kappa([1, 2, 3, 4, 5], [1, 2, 3, 4, 5]) == 1.0
    assert module.quadratic_kappa([1, 1, 5, 5], [5, 5, 1, 1]) < 0

def test_human_review_and_agreement(tmp_path, monkeypatch):
    monkeypatch.setattr(module, 'DB_PATH', tmp_path / 'eval.db')
    conn = module.connect()
    conn.execute('INSERT INTO generated_asset VALUES (?,?,?,?,?,?,?,?,?)', ('a1', 'c1', 'Concept', 'code', 'x', json.dumps([]), 'gpt', 't1', 'now'))
    for repetition in range(1, 4):
        conn.execute('INSERT INTO asset_eval VALUES (NULL,?,?,?,?,?,?,?,?,?)', ('a1', 'deepseek', repetition, 4, 3, 5, '{}', 'run', 'now'))
    conn.commit()
    conn.close()
    module.submit_human('a1', 'r1', 'calibration', {'correctness': 4, 'groundedness': 3, 'pedagogy': 5}, 'accept')
    result = module.agreement('calibration')
    assert result['n'] == 1
