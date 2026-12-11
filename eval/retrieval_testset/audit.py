"""Blinded human audit; retain raw panel labels and immutable override provenance."""
import csv
import random
from .core import digest
from .judging import majority
COLUMNS = ['query', 'concept', 'provenance text', 'relevant', 'note']

def select_audit(panel, seed, unanimous_count=30):
    ordered = sorted(panel, key=lambda r: (r['query_id'], r['concept_id']))
    split = [r for r in ordered if r.get('label') is None or (len(r['votes']) == 3 and all((v in (0, 1) for v in r['votes'])) and (sum(r['votes']) in (1, 2)))]
    unanimous = [r for r in ordered if len(r['votes']) == 3 and r['votes'][0] is not None and (len(set(r['votes'])) == 1)]
    sampled = random.Random(f'{seed}:unanimous').sample(unanimous, min(unanimous_count, len(unanimous)))
    rows = split + sampled
    random.Random(f'{seed}:audit-order').shuffle(rows)
    return rows

def export_audit(path, panel, queries, documents, seed):
    by_id = {q['query_id']: q for q in queries}
    mapping, rows = ({}, [])
    for pair in select_audit(panel, seed):
        d = documents[pair['concept_id']]
        row = {'query': by_id[pair['query_id']]['query'], 'concept': f"{d['name']} [{pair['concept_id']}]", 'provenance text': d['provenance_text'], 'relevant': '', 'note': ''}
        key = digest({k: row[k] for k in COLUMNS[:3]})
        if key in mapping:
            raise ValueError('Audit row identity collision')
        mapping[key] = dict(query_id=pair['query_id'], concept_id=pair['concept_id'])
        rows.append(row)
    with open(path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(rows)
    return dict(seed=seed, row_map=mapping, n=len(rows), requested_unanimous=30, available_unanimous=sum((len(p['votes']) == 3 and p['votes'][0] is not None and (len(set(p['votes'])) == 1) for p in panel)))

def cohen_kappa(a, b):
    if not a or len(a) != len(b):
        raise ValueError('Nonempty paired ratings required')
    n = len(a)
    observed = sum((x == y for x, y in zip(a, b))) / n
    expected = sum((a.count(v) * b.count(v) for v in (0, 1))) / n ** 2
    return dict(value=(observed - expected) / (1 - expected) if expected < 1 else None, n=n, observed_agreement=observed, reason=None if expected < 1 else 'constant_marginals')

def import_audit(path, manifest, panel):
    lookup = {(p['query_id'], p['concept_id']): p for p in panel}
    seen, before, human, labels = (set(), [], [], [])
    with open(path, encoding='utf-8-sig', newline='') as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != COLUMNS:
            raise ValueError('Audit CSV columns changed')
        for row in reader:
            key = digest({k: row[k] for k in COLUMNS[:3]})
            if key not in manifest['row_map'] or key in seen or row['relevant'].strip() not in ('0', '1'):
                raise ValueError('Unknown, duplicate, edited or unlabeled audit row')
            seen.add(key)
            identity = manifest['row_map'][key]
            p = lookup[identity['query_id'], identity['concept_id']]
            rating = int(row['relevant'].strip())
            if p['label'] is not None:
                before.append(p['label'])
                human.append(rating)
            split = p['label'] is None or (len(p['votes']) == 3 and all((v in (0, 1) for v in p['votes'])) and (sum(p['votes']) in (1, 2)))
            labels.append(dict(**identity, human_label=rating, note=row['note'], panel_label_before=p['label'], overrides=split))
    if seen != set(manifest['row_map']):
        raise ValueError('Incomplete human audit')
    overrides = {(r['query_id'], r['concept_id']): r for r in labels if r['overrides']}
    corrected = [{**p, 'raw_panel_label': p['label'], 'label': overrides.get((p['query_id'], p['concept_id']), {}).get('human_label', p['label'])} for p in panel]
    kappa = cohen_kappa(before, human) if before else dict(value=None, n=0, reason='no_binary_panel_labels')
    return dict(kappa=kappa, human_records=labels, panel=corrected, scope='biased audit sample: all splits plus seeded unanimous subset', unanimous_disagreements=sum((r['panel_label_before'] != r['human_label'] for r in labels if not r['overrides'])))
