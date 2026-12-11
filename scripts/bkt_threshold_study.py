"""BKT mastery-threshold and update-rule study (offline evidence; no change to the BKT code).

Replicates the simulation design of Fancsali, Nixon & Ritter (EDM 2013), sections 3-4,
with this system's parameters P(L0)=0.30, P(T)=0.30, P(G)=0.20, P(S)=0.10.

Simulated students (the generating model, standard BKT, as in the paper): a student
starts in the known state with probability L0_s. At each opportunity they answer
correctly with probability 1-S_s if known, or G_s if not, and then, if not yet known,
learn with probability T_s.

Two runtime inference rules are compared:
- ``current``: this system's rule (``learner_model/bkt.py``). The Bayesian update
  always applies; the learning transition applies after a correct answer only.
- ``standard``: Corbett & Anderson. The Bayesian update, then the learning
  transition, after every opportunity.

Each scenario's student sequences are generated once (fixed seed). The two rules and
the five thresholds are applied to those same sequences (common random numbers).
Mastery is declared at the first opportunity M whose updated P(L) reaches the
threshold, and practice stops.

Definitions (paper, Figure 1 and section 4.1.2.1):
- K: the first opportunity answered in the known state.
- Premature mastery: mastery is declared while the student is still unknown (M < K).
- Lag: M - K + 1, the opportunities answered in the known state up to and including M.
- Acceptable lag: the consecutive correct answers needed to raise P(L) from its
  theoretical minimum (the limit under repeated incorrect answers) to the threshold.
- Over-practice: lag > acceptable lag.

    python -m scripts.bkt_threshold_study
"""
from __future__ import annotations
import csv
import json
import sys
from pathlib import Path
import numpy as np
ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'eval/bkt_threshold_study'
SEED = 20261019
N_STUDENTS = 10000
N_OPPS = 30
THRESHOLDS = (0.6, 0.75, 0.9, 0.95, 0.98)
SYSTEM = {'L0': 0.3, 'T': 0.3, 'G': 0.2, 'S': 0.1}
RULES = ('current', 'standard')
SCENARIOS = ('best', 'mismatch', 'heterogeneous')

def step(p, correct, prm, rule):
    """One runtime update (vectorised). Mirrors learner_model/bkt.py for rule='current'."""
    g, s, t = (prm['G'], prm['S'], prm['T'])
    num = np.where(correct, p * (1 - s), p * s)
    den = num + np.where(correct, (1 - p) * g, (1 - p) * (1 - g))
    post = np.where(den > 0, num / den, p)
    if rule == 'standard':
        return post + (1 - post) * t
    return np.where(correct, post + (1 - post) * t, np.minimum(post, p))

def theoretical_minimum(prm, rule, iters=200):
    p = np.array(prm['L0'])
    for _ in range(iters):
        p = step(p, np.array(False), prm, rule)
    return float(p)

def correct_run_to(threshold, start, prm, rule, cap=100):
    """Consecutive correct answers needed to raise P(L) from ``start`` to the threshold."""
    p, n = (np.array(start), 0)
    while p < threshold and n < cap:
        p, n = (step(p, np.array(True), prm, rule), n + 1)
    return n

def acceptable_lag(threshold, prm, rule):
    return correct_run_to(threshold, theoretical_minimum(prm, rule), prm, rule)

def students(scenario, prm, rng):
    n = N_STUDENTS
    if scenario == 'best':
        l0, t, g, s = (np.full(n, prm[k]) for k in ('L0', 'T', 'G', 'S'))
    elif scenario == 'mismatch':
        l0, t = (np.full(n, 1 - prm['L0']), np.full(n, 1 - prm['T']))
        g, s = (np.full(n, 0.5 - prm['G']), np.full(n, 0.5 - prm['S']))
    elif scenario == 'heterogeneous':
        l0, t = (rng.uniform(0, 1, n), rng.uniform(0, 1, n))
        g, s = (rng.uniform(0, 0.5, n), rng.uniform(0, 0.5, n))
    else:
        raise ValueError(scenario)
    known = np.zeros((n, N_OPPS), dtype=bool)
    correct = np.zeros((n, N_OPPS), dtype=bool)
    state = rng.uniform(size=n) < l0
    for j in range(N_OPPS):
        known[:, j] = state
        correct[:, j] = np.where(state, rng.uniform(size=n) < 1 - s, rng.uniform(size=n) < g)
        state = state | ~state & (rng.uniform(size=n) < t)
    return (known, correct)

def evaluate(known, correct, threshold, prm, rule):
    n = known.shape[0]
    p = np.full(n, prm['L0'])
    mastered_at = np.full(n, -1)
    for j in range(N_OPPS):
        active = mastered_at < 0
        p = np.where(active, step(p, correct[:, j], prm, rule), p)
        mastered_at = np.where(active & (p >= threshold), j, mastered_at)
    first_known = np.where(known.any(axis=1), known.argmax(axis=1), N_OPPS)
    mastered = mastered_at >= 0
    premature = mastered & (mastered_at < first_known)
    ok = mastered & ~premature
    lag = np.where(ok, mastered_at - first_known + 1, -1)
    acc = acceptable_lag(threshold, prm, rule)
    over = ok & (lag > acc)
    return {'premature': premature.mean(), 'mastered_within_30': mastered.mean(), 'median_lag': float(np.median(lag[ok])) if ok.any() else float('nan'), 'acceptable_lag': acc, 'over_practice': over.mean(), 'median_over_practice_opps': float(np.median(lag[over] - acc)) if over.any() else 0.0, 'median_opps_to_mastery': float(np.median(mastered_at[mastered] + 1)) if mastered.any() else float('nan'), 'mastered_within_10': ((mastered_at >= 0) & (mastered_at <= 9)).mean()}

def main_table():
    rows = []
    for k, scenario in enumerate(SCENARIOS):
        known, correct = students(scenario, SYSTEM, np.random.default_rng(SEED + k))
        for rule in RULES:
            for th in THRESHOLDS:
                rows.append({'scenario': scenario, 'rule': rule, 'threshold': th, **evaluate(known, correct, th, SYSTEM, rule)})
    return rows

def sensitivity_table():
    rows = []
    for g in (0.2, 0.25):
        for s in (0.05, 0.1, 0.15):
            prm = {**SYSTEM, 'G': g, 'S': s}
            known, correct = students('best', prm, np.random.default_rng(SEED + 100))
            for rule in RULES:
                for th in THRESHOLDS:
                    r = evaluate(known, correct, th, prm, rule)
                    rows.append({'G': g, 'S': s, 'rule': rule, 'threshold': th, 'correct_answers_needed_from_prior': correct_run_to(th, prm['L0'], prm, rule), 'premature': r['premature'], 'median_opps_to_mastery': r['median_opps_to_mastery']})
    return rows

def trajectories():
    """Deterministic answer sequences where the two rules diverge."""
    sequences = {'W': [0], 'W,W,W': [0, 0, 0], 'C': [1], 'W,C,C': [0, 1, 1], 'C,W,C': [1, 0, 1], 'W,W,C,C,C': [0, 0, 1, 1, 1]}
    out = []
    for name, seq in sequences.items():
        for rule in RULES:
            p, path = (np.array(SYSTEM['L0']), [SYSTEM['L0']])
            for c in seq:
                p = step(p, np.array(bool(c)), SYSTEM, rule)
                path.append(round(float(p), 4))
            out.append({'sequence': name, 'rule': rule, 'P(L) after each answer': ' -> '.join((f'{x:.3f}' for x in path))})
    return out

def bank_feasibility():
    """MCQs per concept in the live student bank, and in the knowledge-level DEVELOPMENT research
    runs (items that passed the automatic gate). Held-out runs (heldout-v1-*) are never read."""
    import sqlite3
    from collections import Counter
    conn = sqlite3.connect((ROOT / 'data/student_data.db').as_uri() + '?mode=ro', uri=True)
    bank = Counter((json.loads(p).get('concept_id') for p, in conn.execute("SELECT payload FROM learning_records WHERE namespace='test_item'")))
    bank.pop('c1', None)
    dev = Counter()
    research = ROOT / 'assessment/ecd_research'
    for run in ('g6-v3-smoke', 'g6-v3-derived', 'g6-v3-reviewed', 'g6-v31-smoke', 'g6-v31-derived', 'g6-v31-reviewed'):
        for line in (research / run / 'results.jsonl').read_text(encoding='utf-8').splitlines():
            r = json.loads(line)
            if r.get('status') == 'recorded' and r.get('acceptance_status') == 'ecd_auto_checked':
                dev[r['concept_id']] += 1
    return (bank, dev)

def write_outputs():
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'tables').mkdir(exist_ok=True)
    main, sens, traj = (main_table(), sensitivity_table(), trajectories())
    bank, dev = bank_feasibility()
    need = {(rule, th): correct_run_to(th, SYSTEM['L0'], SYSTEM, rule) for rule in RULES for th in THRESHOLDS}
    acc = {(rule, th): acceptable_lag(th, SYSTEM, rule) for rule in RULES for th in THRESHOLDS}
    from collections import Counter
    dist = Counter(bank.values())
    feas = []
    for th in THRESHOLDS:
        for rule in RULES:
            k = need[rule, th]
            feas.append({'threshold': th, 'rule': rule, 'min_correct_answers_from_prior': k, 'bank_concepts': len(bank), 'bank_concepts_with_at_least_k_items': sum((v >= k for v in bank.values())), 'dev_concepts_with_at_least_k_items': sum((v >= k for v in dev.values())), 'flag_most_concepts_cannot_reach': sum((v >= k for v in bank.values())) < len(bank) / 2})
    _csv(OUT / 'tables/simulation_main.csv', main)
    _csv(OUT / 'tables/sensitivity.csv', sens)
    _csv(OUT / 'tables/trajectories.csv', traj)
    _csv(OUT / 'tables/feasibility.csv', feas)
    _tex(OUT / 'tables/simulation_main.tex', main, ['scenario', 'rule', 'threshold', 'premature', 'median_lag', 'acceptable_lag', 'over_practice', 'mastered_within_30'], 'BKT mastery simulation (10,000 students, 30 opportunities; P(L0)=0.30, P(T)=0.30, P(G)=0.20, P(S)=0.10).')
    _tex(OUT / 'tables/sensitivity.tex', sens, ['G', 'S', 'rule', 'threshold', 'correct_answers_needed_from_prior', 'premature', 'median_opps_to_mastery'], 'Sensitivity to P(G) and P(S), best case.')
    _tex(OUT / 'tables/feasibility.tex', feas, ['threshold', 'rule', 'min_correct_answers_from_prior', 'bank_concepts_with_at_least_k_items', 'flag_most_concepts_cannot_reach'], f'Correct answers needed from the prior vs MCQs available per concept (live bank: {len(bank)} concepts).')
    figure(main)
    record = {'seed': SEED, 'n_students': N_STUDENTS, 'n_opportunities': N_OPPS, 'system_params': SYSTEM, 'thresholds': THRESHOLDS, 'needed_from_prior': {f'{r}@{t}': v for (r, t), v in need.items()}, 'acceptable_lag': {f'{r}@{t}': v for (r, t), v in acc.items()}, 'theoretical_minimum': {r: theoretical_minimum(SYSTEM, r) for r in RULES}, 'bank_items_per_concept_distribution': dict(sorted(dist.items())), 'dev_auto_checked_items_per_concept_distribution': dict(sorted(Counter(dev.values()).items())), 'dev_concepts': len(dev)}
    (OUT / 'run_record.json').write_text(json.dumps(record, indent=1), encoding='utf-8')
    return (main, sens, traj, feas, record)

def figure(main):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 3, figsize=(12, 3.8), sharey=True)
    for ax, scenario in zip(axes, SCENARIOS):
        for rule, marker in (('current', 'o'), ('standard', 's')):
            rows = [r for r in main if r['scenario'] == scenario and r['rule'] == rule]
            ax.plot([r['premature'] for r in rows], [r['over_practice'] for r in rows], marker=marker, label=rule)
            points = {}
            for r in rows:
                near = next((k for k in points if abs(k[0] - r['premature']) < 0.006 and abs(k[1] - r['over_practice']) < 0.006), None)
                points.setdefault(near or (r['premature'], r['over_practice']), []).append(r['threshold'])
            for (x, y), ths in points.items():
                ax.annotate(' = '.join((f'{t:.2f}' for t in ths)), (x, y), fontsize=7, textcoords='offset points', xytext=(4, 3 if rule == 'current' else -9))
        ax.set_title({'best': 'Best case', 'mismatch': 'Worst case 1 (mismatch)', 'heterogeneous': 'Worst case 2 (heterogeneous)'}[scenario], fontsize=9)
        ax.set_xlabel('Premature mastery (share of students)')
        ax.grid(alpha=0.3)
    axes[0].set_ylabel('Over-practice (share of students)')
    axes[0].legend(title='update rule', fontsize=8)
    fig.tight_layout()
    fig.savefig(OUT / 'figure_tradeoff.png', dpi=200)
    fig.savefig(OUT / 'figure_tradeoff.pdf')

def _csv(path, rows):
    with path.open('w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(({k: round(v, 4) if isinstance(v, float) else v for k, v in r.items()} for r in rows))

def _tex(path, rows, cols, caption):
    fmt = lambda v: f'{v:.3f}' if isinstance(v, float) else str(v).replace('_', '\\_')
    lines = ['\\begin{table}[t]', '\\centering\\small', f'\\caption{{{caption}}}', '\\begin{tabular}{' + 'l' * len(cols) + '}', '\\hline', ' & '.join((c.replace('_', '\\_') for c in cols)) + ' \\\\', '\\hline']
    lines += [' & '.join((fmt(r[c]) for c in cols)) + ' \\\\' for r in rows]
    lines += ['\\hline', '\\end{tabular}', '\\end{table}']
    path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
if __name__ == '__main__':
    main, sens, traj, feas, record = write_outputs()
    print(json.dumps(record, indent=1))
