"""Concept-family development / held-out partition for the MCQ evaluation (offline).

A *family* is a connected group of concepts whose G2 evidence bundles share a
source chunk, so concepts that draw on the same SWEBOK passage always fall on
the same side. Every family that contains a concept already used in development
(any research run, or the nine reviewed specs) is development. All other
families are held out. Future development sampling draws only from development
families. Held-out concepts are not used for prompt or rubric tuning.

The evaluation sample is drawn deterministically from held-out families: per KA
and stratum, ranked by a seeded hash, with at most ``MAX_PER_FAMILY`` concepts
per family.

    python -m scripts.build_heldout_partition          # print the proposal
    python -m scripts.build_heldout_partition --write  # write the proposal file
"""
from __future__ import annotations
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from assessment.ecd_evidence import expand_concept
from assessment.ecd_pipeline import Pipeline
from scripts.run_ecd_research_batch import OUT, used_concepts
PARTITION_VERSION = 'heldout-partition-v1'
DEV_RUNS = ('g6-dev-1', 'g6-dev-blind', 'g6-dev2-smoke', 'g6-dev2', 'g6-dev-blind-v2')
SEED = 'mcq-eval-heldout-v1'
SAMPLE_PER_KA = {'rich': 10, 'expandable': 7, 'sparse': 3}
MAX_PER_FAMILY = 2
TARGET = OUT / 'partition' / f'{PARTITION_VERSION}.proposed.json'

def families(pipeline: Pipeline) -> tuple[dict, dict]:
    info = {}
    for cid, concept in pipeline.index.concepts.items():
        bundle = expand_concept(concept, pipeline.index)
        info[cid] = {'concept_id': cid, 'name': concept['name'], 'ka_id': bundle.ka_id, 'stratum': bundle.stratum, 'chunks': sorted({p.resolved_chunk_id for p in bundle.provenance if p.resolved_chunk_id})}
    parent = {cid: cid for cid in info}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    by_chunk = defaultdict(list)
    for cid, row in sorted(info.items()):
        for chunk in row['chunks']:
            by_chunk[chunk].append(cid)
    for ids in by_chunk.values():
        for cid in ids[1:]:
            a, b = (find(cid), find(ids[0]))
            parent[max(a, b)] = min(a, b)
    groups = defaultdict(list)
    for cid in sorted(info):
        groups[find(cid)].append(cid)
    fams = {}
    for members in groups.values():
        fid = 'FAM::' + min((c for m in members for c in info[m]['chunks']))
        fams[fid] = sorted(members)
    return (info, fams)

def build(pipeline: Pipeline | None=None, dev_runs=DEV_RUNS, out: Path=OUT) -> dict:
    pipeline = pipeline or Pipeline()
    info, fams = families(pipeline)
    dev = used_concepts(dev_runs, out) | set(pipeline.reference_ids)
    side = {fid: 'development' if dev & set(members) else 'heldout' for fid, members in fams.items()}
    family_of = {cid: fid for fid, members in fams.items() for cid in members}
    rank = lambda cid: hashlib.sha256(f'{SEED}:{cid}'.encode()).hexdigest()
    sample, per_family = ([], Counter())
    for ka in ('KA03', 'KA04', 'KA05'):
        for stratum, n in SAMPLE_PER_KA.items():
            picked = 0
            for cid in sorted((c for c in info if side[family_of[c]] == 'heldout' and info[c]['ka_id'] == ka and (info[c]['stratum'] == stratum)), key=rank):
                if picked == n:
                    break
                if per_family[family_of[cid]] < MAX_PER_FAMILY:
                    sample.append(cid)
                    per_family[family_of[cid]] += 1
                    picked += 1
    count = lambda ids: dict(sorted(Counter((f"{info[c]['ka_id']}:{info[c]['stratum']}" for c in ids)).items()))
    held = [c for c in info if side[family_of[c]] == 'heldout']
    body = {'partition_version': PARTITION_VERSION, 'status': 'proposed_not_frozen', 'family_rule': 'connected components of concepts whose G2 evidence bundles share a resolved source chunk', 'source_snapshot': pipeline.index.snapshot, 'development_runs': list(dev_runs), 'development_concepts_used': sorted(dev), 'counts': {'concepts': len(info), 'families': len(fams), 'development_families': sum((s == 'development' for s in side.values())), 'heldout_families': sum((s == 'heldout' for s in side.values())), 'development_concepts': len(info) - len(held), 'heldout_concepts': len(held), 'heldout_by_cell': count(held), 'evaluation_sample_by_cell': count(sample)}, 'sampling': {'seed': SEED, 'per_ka': SAMPLE_PER_KA, 'max_per_family': MAX_PER_FAMILY}, 'evaluation_sample': [{**{k: info[c][k] for k in ('concept_id', 'name', 'ka_id', 'stratum')}, 'family_id': family_of[c]} for c in sample], 'families': [{'family_id': fid, 'side': side[fid], 'concepts': members, 'chunks': sorted({ch for m in members for ch in info[m]['chunks']})} for fid, members in sorted(fams.items())]}
    body['content_sha256'] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return body
APPROVED = OUT / 'partition' / f'{PARTITION_VERSION}.json'
SUPPLEMENT_SEED = 'mcq-eval-heldout-v1-supplement'
TARGET_ELIGIBLE = 40

def supplement(pipeline: Pipeline, proposal: dict) -> dict:
    family_of = {c: f['family_id'] for f in proposal['families'] for c in f['concepts']}
    side = {f['family_id']: f['side'] for f in proposal['families']}
    sample = [s['concept_id'] for s in proposal['evaluation_sample']]
    ka = lambda cid: expand_concept(pipeline.index.concepts[cid], pipeline.index).ka_id
    eligible = lambda cid: pipeline.path(cid, 'derive') == 'derived'
    have = Counter((ka(c) for c in sample if eligible(c)))
    pool = {k: [c for c in pipeline.index.concepts if side[family_of[c]] == 'heldout' and c not in sample and (ka(c) == k) and eligible(c)] for k in ('KA03', 'KA04', 'KA05')}
    base, extra = divmod(TARGET_ELIGIBLE, 3)
    targets = {k: base for k in pool}
    for k in sorted(pool, key=lambda k: -len(pool[k]))[:extra]:
        targets[k] += 1
    per_family = Counter((family_of[c] for c in sample))
    rank = lambda cid: hashlib.sha256(f'{SUPPLEMENT_SEED}:{cid}'.encode()).hexdigest()
    added = []
    for k in ('KA03', 'KA04', 'KA05'):
        need = max(0, targets[k] - have[k])
        for cid in sorted(pool[k], key=rank):
            if need == 0:
                break
            if per_family[family_of[cid]] < MAX_PER_FAMILY:
                concept = pipeline.index.concepts[cid]
                added.append({'concept_id': cid, 'name': concept['name'], 'ka_id': k, 'stratum': expand_concept(concept, pipeline.index).stratum, 'family_id': family_of[cid]})
                per_family[family_of[cid]] += 1
                need -= 1
    from assessment.ecd_task_models import ROLE_CHECK_VERSION
    return {'seed': SUPPLEMENT_SEED, 'eligibility_rule': ROLE_CHECK_VERSION, 'target_eligible': TARGET_ELIGIBLE, 'targets_by_ka': targets, 'eligible_in_sample_by_ka': dict(sorted(have.items())), 'added_by_ka': dict(sorted(Counter((a['ka_id'] for a in added)).items())), 'max_per_family': MAX_PER_FAMILY, 'concepts': added}

def approve(reviewer: str, decided_on: str, basis: str) -> Path:
    if APPROVED.exists():
        raise SystemExit(f'Refusing to overwrite {APPROVED}')
    proposal = json.loads(TARGET.read_text(encoding='utf-8'))
    pipeline = Pipeline()
    if build(pipeline)['content_sha256'] != proposal['content_sha256']:
        raise SystemExit('The partition no longer rebuilds to the proposed content; not approving')
    supp = supplement(pipeline, proposal)
    body = {**{k: v for k, v in proposal.items() if k != 'content_sha256'}, 'status': 'approved', 'proposed_content_sha256': proposal['content_sha256'], 'approval': {'reviewer': reviewer, 'decided_on': decided_on, 'basis': basis}, 'supplementary_sample': supp, 'arms': {'ecd': 'evaluation_sample + supplementary_sample (gate abstentions recorded without calls)', 'legacy': 'evaluation_sample + supplementary_sample'}}
    body['content_sha256'] = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    APPROVED.write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding='utf-8')
    return APPROVED

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--write', action='store_true')
    args = parser.parse_args(argv)
    body = build()
    print(json.dumps(body['counts'], indent=2))
    if args.write:
        if TARGET.exists():
            raise SystemExit(f'Refusing to overwrite {TARGET}')
        TARGET.parent.mkdir(parents=True, exist_ok=True)
        TARGET.write_text(json.dumps(body, indent=1, ensure_ascii=False), encoding='utf-8')
        print(TARGET, body['content_sha256'])
if __name__ == '__main__':
    main()
