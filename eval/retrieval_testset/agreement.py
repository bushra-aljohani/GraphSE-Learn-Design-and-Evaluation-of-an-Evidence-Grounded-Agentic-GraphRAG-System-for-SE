"""Descriptive three-judge agreement, clustered by frozen query identity."""
from collections import defaultdict
import numpy as np
from .judging import fleiss_kappa

def _summarize(rows):
    votes = [r['votes'] for r in rows]
    result = fleiss_kappa(votes)
    if not votes:
        return dict(**result, gwet_ac1=None, unanimous=0, split=0, unanimous_share=None, split_share=None, positive_vote_share=None)
    n = len(votes)
    unanimous = sum((len(set(row)) == 1 for row in votes))
    positive = sum((sum(row) for row in votes)) / (3 * n)
    chance = 2 * positive * (1 - positive)
    ac1 = (result['observed_agreement'] - chance) / (1 - chance)
    return dict(**result, gwet_ac1=ac1, unanimous=unanimous, split=n - unanimous, unanimous_share=unanimous / n, split_share=(n - unanimous) / n, positive_vote_share=positive, gwet_chance_agreement=chance)

def panel_agreement(panel, seed=20261018, repetitions=2000):
    """Report complete three-vote pairs and query-cluster percentile CIs.

    Incomplete B-3 ballots are counted and excluded from three-rater
    agreement; no absent vote is imputed as nonrelevant.
    """
    complete, incomplete = ([], [])
    for row in panel:
        votes = row.get('votes')
        if isinstance(votes, list) and len(votes) == 3 and all((type(v) is int and v in (0, 1) for v in votes)):
            complete.append(row)
        else:
            incomplete.append(row)
    summary = _summarize(complete)
    groups = defaultdict(list)
    for row in complete:
        groups[row['query_id']].append(row)
    ids = sorted(groups)
    rng = np.random.default_rng(seed)
    draws = {'fleiss_kappa': [], 'gwet_ac1': [], 'raw_pairwise_agreement': [], 'unanimous_share': []}
    for _ in range(repetitions):
        if not ids:
            break
        indexes = rng.choice(len(ids), size=len(ids), replace=True)
        sampled = [row for index in indexes for row in groups[ids[int(index)]]]
        value = _summarize(sampled)
        for name, metric in (('fleiss_kappa', value['value']), ('gwet_ac1', value['gwet_ac1']), ('raw_pairwise_agreement', value['observed_agreement']), ('unanimous_share', value['unanimous_share'])):
            if metric is not None:
                draws[name].append(metric)
    ci = {name: dict(ci95=[float(x) for x in np.quantile(values, [0.025, 0.975])], valid_replicates=len(values)) if values else dict(ci95=None, valid_replicates=0) for name, values in draws.items()}
    return dict(**summary, complete_pairs=len(complete), incomplete_pairs=len(incomplete), incomplete_query_ids=sorted({r['query_id'] for r in incomplete}), query_clusters=len(ids), ci=ci, bootstrap_repetitions=repetitions, bootstrap_seed=seed, ci_method='query-cluster percentile bootstrap over pooled pairs', interpretation='interjudge consistency, not label correctness')
