"""Audit of the evidence-role gate's false negatives (offline, no model calls).

``export`` samples gated-out concepts (path ``mention_only``) deterministically,
10 per KA, from the development families of the proposed partition, so any
later rule change is not informed by possible held-out concepts. It writes
``docs/gate-audit.csv`` with each concept's bundle sentences, for the researcher
to label ``has_stating_sentence`` (yes/no) against the D3 rule.

``score`` reads the labelled CSV and reports the false-negative rate, the share
of gated-out concepts that do have a stating sentence, with a Wilson 95% interval.

    python -m scripts.gate_audit export                 # round 1 (labelled; development data for v2)
    python -m scripts.gate_audit score
    python -m scripts.gate_audit export --round 2       # fresh sample under the revised rule
    python -m scripts.gate_audit score --round 2

Round 2 uses a new seed and excludes every round-1 concept. Its rate is the one reported.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import sys
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from assessment.ecd_evidence import expand_concept
from assessment.ecd_pipeline import Pipeline
from assessment.ecd_task_models import ROLE_CHECK_VERSION
SEEDS = {1: 'gate-audit-v1', 2: 'gate-audit-v2'}
PER_KA = 10
CSV_PATHS = {1: ROOT / 'docs/gate-audit.csv', 2: ROOT / 'docs/gate-audit-2.csv'}
CSV_PATH = CSV_PATHS[1]
SEED = SEEDS[1]
LABEL_PROVENANCE = {1: 'LLM-drafted labels, reviewed by the researcher (Bushra), 2026-10-18', 2: "LLM-drafted labels (a different model from round 1), reviewed by the researcher (Bushra), 2026-10-18; revised by the researcher the same day: G11 set to 'no'; G13, G25, G27, G28 kept 'no' with her reasons"}
SENSITIVITY_ROWS = {2: ('G11', 'G13', 'G25', 'G27', 'G28')}
SAMPLED_UNDER = {1: 'evidence-role-v1.1', 2: 'evidence-role-v2'}
PARTITION = ROOT / 'assessment/ecd_research/partition/heldout-partition-v1.proposed.json'
FIELDS = ['audit_id', 'concept_id', 'concept_name', 'ka_id', 'stratum', 'section', 'sentences', 'has_stating_sentence', 'stating_sentence_ids', 'notes']

def _audited(rounds) -> set[str]:
    out = set()
    for r in rounds:
        if CSV_PATHS[r].exists():
            with CSV_PATHS[r].open(encoding='utf-8-sig', newline='') as f:
                out |= {row['concept_id'] for row in csv.DictReader(f)}
    return out

def sample(pipeline: Pipeline, round_: int=1) -> list[dict]:
    side = {c: f['side'] for f in json.loads(PARTITION.read_text(encoding='utf-8'))['families'] for c in f['concepts']}
    exclude = _audited(range(1, round_))
    seed = SEEDS[round_]
    rank = lambda cid: hashlib.sha256(f'{seed}:{cid}'.encode()).hexdigest()
    rows = []
    for ka in ('KA03', 'KA04', 'KA05'):
        pool = []
        for cid, concept in pipeline.index.concepts.items():
            if side.get(cid) != 'development' or cid in exclude or pipeline.path(cid, 'derive') != 'mention_only':
                continue
            bundle = expand_concept(concept, pipeline.index)
            if bundle.ka_id == ka:
                pool.append((cid, concept, bundle))
        for cid, concept, bundle in sorted(pool, key=lambda r: rank(r[0]))[:PER_KA]:
            rows.append({'concept_id': cid, 'concept_name': concept['name'], 'ka_id': ka, 'stratum': bundle.stratum, 'section': ' | '.join(dict.fromkeys((s.section for s in bundle.sentences))), 'sentences': '\n'.join((f'{s.id}: {s.text}' for s in bundle.sentences))})
    return [{'audit_id': f'G{i + 1:02d}', **r, 'has_stating_sentence': '', 'stating_sentence_ids': '', 'notes': ''} for i, r in enumerate(rows)]

def export(round_: int=1) -> Path:
    path = CSV_PATHS[round_]
    if path.exists():
        raise SystemExit(f'Refusing to overwrite {path}: it may hold labels')
    if ROLE_CHECK_VERSION != SAMPLED_UNDER[round_]:
        raise SystemExit(f'Round {round_} is defined for {SAMPLED_UNDER[round_]}, not {ROLE_CHECK_VERSION}')
    rows = sample(Pipeline(), round_)
    with path.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return path

def wilson(k: int, n: int, z: float=1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre, half = (p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)))
    return (max(0.0, (centre - half) / (1 + z * z / n)), min(1.0, (centre + half) / (1 + z * z / n)))

def score(round_: int=1) -> dict:
    path = CSV_PATHS[round_]
    with path.open(encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    labels = [r['has_stating_sentence'].strip().lower() for r in rows]
    bad = [r['audit_id'] for r, l in zip(rows, labels) if l not in ('yes', 'no')]
    if bad:
        raise SystemExit(f'Label every row yes or no first; unlabelled or invalid: {bad}')
    k, n = (labels.count('yes'), len(labels))
    by_ka = {ka: sum((1 for r, l in zip(rows, labels) if r['ka_id'] == ka and l == 'yes')) for ka in ('KA03', 'KA04', 'KA05')}
    low, high = wilson(k, n)
    return {'round': round_, 'csv': path.name, 'label_provenance': LABEL_PROVENANCE.get(round_, 'not recorded'), 'role_check_version': SAMPLED_UNDER[round_], 'sampled': n, 'false_negatives': k, 'false_negative_rate': round(k / n, 3), 'wilson_95': [round(low, 3), round(high, 3)], 'false_negatives_by_ka': by_ka, **({'upper_bound': {'rows_counted_yes': list(SENSITIVITY_ROWS[round_]), 'false_negatives': k + sum((r['audit_id'] in SENSITIVITY_ROWS[round_] and l == 'no' for r, l in zip(rows, labels))), 'false_negative_rate': round((k + sum((r['audit_id'] in SENSITIVITY_ROWS[round_] and l == 'no' for r, l in zip(rows, labels)))) / n, 3), 'wilson_95': [round(x, 3) for x in wilson(k + sum((r['audit_id'] in SENSITIVITY_ROWS[round_] and l == 'no' for r, l in zip(rows, labels))), n)]}} if round_ in SENSITIVITY_ROWS else {}), 'missed': [r['audit_id'] + ' ' + r['concept_name'] for r, l in zip(rows, labels) if l == 'yes']}

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('step', choices=['export', 'score'])
    parser.add_argument('--round', type=int, default=1, choices=sorted(SEEDS))
    args = parser.parse_args(argv)
    print(export(args.round) if args.step == 'export' else json.dumps(score(args.round), indent=2))
if __name__ == '__main__':
    main()
