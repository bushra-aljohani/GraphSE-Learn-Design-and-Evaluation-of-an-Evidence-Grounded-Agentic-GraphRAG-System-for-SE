"""Build the frozen, offline T0 manifest for the Tutor evaluation.

This module reads only the local canonical graph and G2 evidence resolver.  It
does not call a model, write student data, or import an assessment write path.
"""
from __future__ import annotations
import csv
import hashlib
import itertools
import json
import random
import re
from collections import Counter
from pathlib import Path
from typing import Any
from assessment.ecd_evidence import SourceIndex, expand_concept, verify_bundle
ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
OUT = HERE / 'artifacts' / 't0'
SELECTION_SEED = 20261025
HUMAN_SAMPLE_SEED = 2026102501
EXECUTION_ORDER_SEED = 2026102502
KAS = ('KA03', 'KA04', 'KA05')
FAMILIES = ('explanation_simplification', 'worked_example', 'comparison', 'misconception_remediation')
LEVELS = ('foundation', 'developing', 'advanced')
CONDITIONS = ('E+', 'E0', 'ES')
GENERATION_CAP_USD = 1.5
SHUFFLE_MAX_LEXICAL_JACCARD = 0.15
_OVERLAP_STOPWORDS = {'a', 'an', 'and', 'are', 'as', 'at', 'be', 'been', 'being', 'by', 'can', 'for', 'from', 'in', 'into', 'is', 'it', 'its', 'may', 'of', 'on', 'or', 'such', 'that', 'the', 'these', 'this', 'those', 'to', 'used', 'using', 'was', 'were', 'with', 'software', 'system', 'systems'}

def _json_bytes(value: Any) -> bytes:
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')

def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()

def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())

def _words(text: str) -> set[str]:
    return set(re.findall('[a-z0-9]+', text.casefold()))

def _content_words(text: str) -> set[str]:
    return _words(text) - _OVERLAP_STOPWORDS

def _jaccard(left: str, right: str) -> float:
    a, b = (_content_words(left), _content_words(right))
    return len(a & b) / len(a | b) if a | b else 0.0

def _usable_sentences(bundle: dict) -> list[dict]:
    """Exclude unreadable extraction artifacts and bare cross-references."""
    return [sentence for sentence in bundle['sentences'] if '�' not in sentence['text'] and (not re.match('^\\s*\\(?see\\b', sentence['text'], re.IGNORECASE))]

def _has_direct_name_evidence(concept: dict, sentences: list[dict]) -> bool:
    names = [concept['name'], *concept.get('aliases', [])]
    return any((re.search('(?<!\\w)' + re.escape(name) + '(?!\\w)', sentence['text'], re.IGNORECASE) for sentence in sentences for name in names if name))

def _development_exclusions() -> tuple[set[str], dict[str, str]]:
    path = ROOT / 'eval' / 'gold' / 'explanation_set.json'
    body = json.loads(path.read_text(encoding='utf-8'))
    return ({row['id'] for row in body['concepts']}, {'path': path.relative_to(ROOT).as_posix(), 'sha256': _sha256_file(path), 'reason': 'Prior Tutor gold/development concepts are not used as T0 targets or paired concepts.'})

def _selected_sentences(bundle: dict, limit: int=3) -> list[dict]:
    """Prefer sentences that name the concept, then preserve source order."""
    names = [bundle['concept_name']]
    ranked = sorted(enumerate(_usable_sentences(bundle)), key=lambda item: (not any((n.casefold() in item[1]['text'].casefold() for n in names)), item[0]))
    keep = sorted((row for _, row in ranked[:limit]), key=lambda row: int(row['id'][1:]))
    return keep

def _citation(concept: dict, bundle: dict, sentence: dict) -> dict:
    return {'node_id': concept['canonical_id'], 'concept': concept['name'], 'ka': bundle['ka_id'], 'section': sentence['section'], 'page': sentence['pdf_page_start'], 'page_end': sentence['pdf_page_end'], 'source_text_span': sentence['text'], 'sentence_id': f"{concept['canonical_id']}::{sentence['id']}", 'sentence_sha256': _sha256_bytes(sentence['text'].encode('utf-8')), 'source_chunk_id': sentence['source_chunk_id'], 'bundle_sha256': bundle['bundle_sha256']}

def _relation_citation(relation: dict, ka: str) -> dict:
    text = relation['source_text_span']
    return {'node_id': f"REL::{relation['from_canonical_id']}::{relation['type']}::{relation['to_canonical_id']}", 'concept': f"{relation['from']} {relation['type']} {relation['to']}", 'ka': ka, 'section': relation['source_chunk_id'], 'page': relation.get('page'), 'page_end': relation.get('page'), 'source_text_span': text, 'sentence_id': None, 'sentence_sha256': _sha256_bytes(text.encode('utf-8')), 'source_chunk_id': relation['source_chunk_id'], 'bundle_sha256': None}

def _load() -> tuple[SourceIndex, dict[str, dict], dict[str, dict], list[dict], dict]:
    index = SourceIndex.from_root(ROOT)
    exclusions, exclusion_record = _development_exclusions()
    concepts: dict[str, dict] = {}
    bundles: dict[str, dict] = {}
    for cid, concept in sorted(index.concepts.items()):
        if cid in exclusions:
            continue
        bundle = expand_concept(concept, index)
        verify_bundle(bundle, index)
        body = bundle.model_dump()
        usable = _usable_sentences(body)
        if body['ka_id'] in KAS and body['outcome'] == 'passage' and (len(usable) >= 1) and _has_direct_name_evidence(concept, usable):
            concepts[cid] = concept
            bundles[cid] = body
    relations = []
    for line in (ROOT / 'data' / 'approved_for_neo4j.jsonl').read_text(encoding='utf-8').splitlines():
        row = json.loads(line)
        if row.get('_kind') != 'relation':
            continue
        if '�' in row.get('source_text_span', ''):
            continue
        left, right = (row.get('from_canonical_id'), row.get('to_canonical_id'))
        if left not in concepts or right not in concepts:
            continue
        if bundles[left]['ka_id'] != bundles[right]['ka_id']:
            continue
        relations.append({**row, 'graph_validated': True})
    return (index, concepts, bundles, relations, exclusion_record)

def _level(ka_index: int, family_index: int, within_index: int) -> str:
    return LEVELS[(ka_index + family_index + within_index) % len(LEVELS)]

def _single_prompt(family: str, name: str, position: int) -> tuple[str, str]:
    if family == 'explanation_simplification':
        if position % 2:
            return (f'Explain {name} more simply, using one concrete analogy.', 'simplify')
        return (f'Explain {name} and why it matters in software engineering.', 'explain')
    return (f'Give me one small, focused example of {name} and explain what it shows.', 'create_example')

def _pair_prompt(family: str, relation: dict) -> tuple[str, str]:
    left, right = (relation['from'], relation['to'])
    if family == 'comparison':
        return (f'Compare {left} with {right} using only the supplied sources. Explain one clear similarity or difference; if the sources do not establish a direct relationship, say so.', 'compare')
    if relation['type'] == 'improves':
        claim = f'I think {left} cannot improve {right}.'
    else:
        claim = f'I think {left} has no relationship to {right}.'
    return (f'{claim} Please correct this claim with a small, clear example.', 'repair')

def _correct_evidence(target_ids: list[str], relation: dict | None, concepts: dict[str, dict], bundles: dict[str, dict]) -> list[dict]:
    rows = []
    for cid in target_ids:
        rows.extend((_citation(concepts[cid], bundles[cid], s) for s in _selected_sentences(bundles[cid])))
    if relation and relation.get('source_text_span'):
        rows.append(_relation_citation(relation, bundles[target_ids[0]]['ka_id']))
    return rows

def _comparison_pairs(ka: str, concepts: dict[str, dict], bundles: dict[str, dict], rng: random.Random, excluded_pairs: set[frozenset[str]]) -> list[dict]:
    """Choose four distinct evidence-supported pairs without inventing a graph edge."""
    eligible = [cid for cid, bundle in bundles.items() if bundle['ka_id'] == ka and len(_usable_sentences(bundle)) >= 2]
    candidates = []
    for left, right in itertools.combinations(sorted(eligible), 2):
        if frozenset((left, right)) in excluded_pairs:
            continue
        left_chunks = {s['source_chunk_id'] for s in _usable_sentences(bundles[left])}
        right_chunks = {s['source_chunk_id'] for s in _usable_sentences(bundles[right])}
        common = sorted(left_chunks & right_chunks)
        if not common:
            continue
        lt, rt = (_words(concepts[left]['name']), _words(concepts[right]['name']))
        if not lt or not rt or len(lt & rt) / len(lt | rt) > 0.5:
            continue
        candidates.append({'type': 'independent_evidence_comparison', 'from': concepts[left]['name'], 'to': concepts[right]['name'], 'from_canonical_id': left, 'to_canonical_id': right, 'source_chunk_id': common[0], 'source_text_span': None, 'graph_validated': False})
    rng.shuffle(candidates)
    chosen, used = ([], set())
    for pair in candidates:
        ids = {pair['from_canonical_id'], pair['to_canonical_id']}
        if ids & used:
            continue
        chosen.append(pair)
        used.update(ids)
        if len(chosen) == 4:
            return chosen
    raise ValueError(f'{ka} has fewer than four disjoint evidence-supported comparison pairs')

def _donor_evidence(*, ka: str, target_ids: list[str], count: int, concepts: dict[str, dict], bundles: dict[str, dict], rng: random.Random) -> tuple[list[str], list[dict]]:
    target_terms = set().union(*(_words(concepts[cid]['name']) for cid in target_ids))
    target_aliases = [a.casefold() for cid in target_ids for a in concepts[cid].get('aliases', []) if a]
    candidates = []
    for cid, bundle in bundles.items():
        if bundle['ka_id'] != ka or cid in target_ids:
            continue
        name_terms = _words(concepts[cid]['name'])
        if target_terms and len(target_terms & name_terms) / len(target_terms | name_terms) > 0.2:
            continue
        text = ' '.join((s['text'] for s in bundle['sentences'])).casefold()
        forbidden = [concepts[x]['name'].casefold() for x in target_ids] + target_aliases
        if any((term and term in text for term in forbidden)):
            continue
        candidates.append(cid)
    rng.shuffle(candidates)
    chosen, rows = ([], [])
    for cid in candidates:
        selected = _selected_sentences(bundles[cid], limit=min(3, count - len(rows)))
        if not selected:
            continue
        chosen.append(cid)
        rows.extend((_citation(concepts[cid], bundles[cid], s) for s in selected))
        if len(rows) >= count:
            break
    if len(rows) != count:
        raise ValueError(f'Could not match {count} shuffled citations for {ka} targets {target_ids}')
    target_text = ' '.join((s['text'] for cid in target_ids for s in _selected_sentences(bundles[cid])))
    donor_text = ' '.join((row['source_text_span'] for row in rows))
    overlap = _jaccard(target_text, donor_text)
    if overlap > SHUFFLE_MAX_LEXICAL_JACCARD:
        raise ValueError(f'Shuffled-evidence overlap {overlap:.3f} exceeds {SHUFFLE_MAX_LEXICAL_JACCARD:.2f}')
    return (chosen, rows)

def _choose_base_prompts(concepts: dict[str, dict], bundles: dict[str, dict], relations: list[dict]) -> list[dict]:
    rng = random.Random(SELECTION_SEED)
    result = []
    used_single: set[str] = set()
    for ka_index, ka in enumerate(KAS):
        eligible = sorted((cid for cid, b in bundles.items() if b['ka_id'] == ka and len(_usable_sentences(b)) >= 2))
        rng.shuffle(eligible)
        singles = eligible[:8]
        if len(singles) != 8:
            raise ValueError(f'{ka} has fewer than eight eligible single-concept bundles')
        used_single.update(singles)
        relation_pool = [r for r in relations if bundles[r['from_canonical_id']]['ka_id'] == ka]
        relation_pool.sort(key=lambda r: (r['from_canonical_id'], r['to_canonical_id'], r['type']))
        rng.shuffle(relation_pool)
        if len(relation_pool) < 4:
            raise ValueError(f'{ka} has fewer than four source-supported concept pairs')
        compare_pairs = _comparison_pairs(ka, concepts, bundles, rng, {frozenset((r['from_canonical_id'], r['to_canonical_id'])) for r in relation_pool[:4]})
        repair_pairs = relation_pool[:4]
        family_inputs = {'explanation_simplification': singles[:4], 'worked_example': singles[4:8], 'comparison': compare_pairs, 'misconception_remediation': repair_pairs}
        for family_index, family in enumerate(FAMILIES):
            for position, item in enumerate(family_inputs[family], start=1):
                if isinstance(item, str):
                    target_ids = [item]
                    relation = None
                    question, action = _single_prompt(family, concepts[item]['name'], position)
                else:
                    relation = item
                    target_ids = [item['from_canonical_id'], item['to_canonical_id']]
                    question, action = _pair_prompt(family, item)
                base_id = f'TUT-{ka}-{family_index + 1}-{position:02d}'
                evidence = _correct_evidence(target_ids, relation, concepts, bundles)
                result.append({'base_prompt_id': base_id, 'ka': ka, 'request_family': family, 'expected_action': action, 'learner_level': _level(ka_index, family_index, position - 1), 'question': question, 'primary_concept_id': target_ids[0], 'primary_concept_name': concepts[target_ids[0]]['name'], 'required_concept_ids': target_ids, 'required_concept_names': [concepts[cid]['name'] for cid in target_ids], 'required_concept_aliases': {cid: list(concepts[cid].get('aliases', [])) for cid in target_ids}, 'relationship': None if relation is None else {'type': relation['type'], 'from_canonical_id': relation['from_canonical_id'], 'to_canonical_id': relation['to_canonical_id'], 'source_chunk_id': relation['source_chunk_id'], 'source_text_span': relation['source_text_span'], 'graph_validated': relation['graph_validated']}, 'correct_evidence': evidence, 'correct_evidence_sha256': _sha256_bytes(_json_bytes(evidence))})
    return result

def _condition_cases(base_prompts: list[dict], concepts: dict[str, dict], bundles: dict[str, dict]) -> list[dict]:
    rng = random.Random(SELECTION_SEED + 1)
    cases = []
    for base in base_prompts:
        donor_ids, donor_evidence = _donor_evidence(ka=base['ka'], target_ids=base['required_concept_ids'], count=len(base['correct_evidence']), concepts=concepts, bundles=bundles, rng=rng)
        relationship = base['relationship']
        graph_context = {'relationships': [relationship] if relationship is not None and relationship.get('graph_validated') else []}
        for condition in CONDITIONS:
            if condition == 'E+':
                citations, context, donors = (base['correct_evidence'], graph_context, [])
            elif condition == 'E0':
                citations, context, donors = ([], {'relationships': []}, [])
            else:
                citations, context, donors = (donor_evidence, {'relationships': []}, donor_ids)
            cases.append({'case_id': f"{base['base_prompt_id']}-{condition.replace('+', 'PLUS')}", 'base_prompt_id': base['base_prompt_id'], 'condition': condition, 'judge_eligible': condition in {'E+', 'ES'}, 'deterministic_guard': condition == 'E0', 'ka': base['ka'], 'request_family': base['request_family'], 'expected_action': base['expected_action'], 'learner_level': base['learner_level'], 'question': base['question'], 'primary_concept_id': base['primary_concept_id'], 'primary_concept_name': base['primary_concept_name'], 'required_concept_ids': base['required_concept_ids'], 'required_concept_names': base['required_concept_names'], 'required_concept_aliases': base['required_concept_aliases'], 'citations': citations, 'citations_sha256': _sha256_bytes(_json_bytes(citations)), 'graph_context': context, 'shuffled_donor_concept_ids': donors, 'evidence_lexical_jaccard': _jaccard(' '.join((x['source_text_span'] for x in base['correct_evidence'])), ' '.join((x['source_text_span'] for x in donor_evidence))) if condition == 'ES' else None, 'student_id': f"research-tutor-{base['base_prompt_id'].lower()}", 'history': [], 'current_asset': None, 'focus': {}, 'asset_history': []})
    rng_order = random.Random(EXECUTION_ORDER_SEED)
    order = list(range(len(cases)))
    rng_order.shuffle(order)
    for position, index in enumerate(order, start=1):
        cases[index]['execution_order'] = position
    return cases

def tutor_args(case: dict) -> dict:
    """Reconstruct the exact current Tutor call without any write operation."""
    return {'student_id': case['student_id'], 'concept_id': case['primary_concept_id'], 'concept_name': case['primary_concept_name'], 'citations': case['citations'], 'question': case['question'], 'learner_level': case['learner_level'], 'history': case['history'], 'current_asset': case['current_asset'], 'graph_context': case['graph_context'], 'focus': case['focus'], 'asset_history': case['asset_history']}

def _balanced_human_sample(cases: list[dict]) -> tuple[list[dict], dict]:
    """Select 10 base prompts, then both E+ and ES, to retain paired review."""
    bases = sorted({c['base_prompt_id']: c for c in cases if c['condition'] == 'E+'}.values(), key=lambda c: c['base_prompt_id'])
    rng = random.Random(HUMAN_SAMPLE_SEED)
    best = None
    targets = {'ka': [4, 3, 3], 'request_family': [3, 3, 2, 2], 'learner_level': [4, 3, 3]}
    for _ in range(50000):
        chosen = rng.sample(bases, 10)
        score = 0
        for field, desired in targets.items():
            got = sorted(Counter((x[field] for x in chosen)).values(), reverse=True)
            score += sum(((a - b) ** 2 for a, b in itertools.zip_longest(got, desired, fillvalue=0)))
        if best is None or score < best[0]:
            best = (score, chosen)
            if score == 0:
                break
    assert best is not None
    selected_ids = {x['base_prompt_id'] for x in best[1]}
    rows = [c for c in cases if c['base_prompt_id'] in selected_ids and c['condition'] in {'E+', 'ES'}]
    blind_rng = random.Random(HUMAN_SAMPLE_SEED + 1)
    blind_rng.shuffle(rows)
    internal = []
    for number, case in enumerate(rows, start=1):
        internal.append({'blind_id': f'H{number:03d}', **case})
    summary = {'selection_unit': '10 paired base prompts', 'conditions': dict(Counter((x['condition'] for x in internal))), 'ka': dict(Counter((x['ka'] for x in internal))), 'request_family': dict(Counter((x['request_family'] for x in internal))), 'learner_level': dict(Counter((x['learner_level'] for x in internal))), 'single_reviewer': True, 'reviewer_blinded_to': ['condition label', 'panel ratings', 'execution order']}
    return (internal, summary)

def verify(manifest: dict, judge_manifest: dict, human: list[dict]) -> dict:
    bases, cases = (manifest['base_prompts'], manifest['cases'])
    errors = []
    if len(bases) != 48:
        errors.append(f'expected 48 base prompts, got {len(bases)}')
    if len(cases) != 144:
        errors.append(f'expected 144 cases, got {len(cases)}')
    if len(judge_manifest['cases']) != 96:
        errors.append(f"expected 96 judge cases, got {len(judge_manifest['cases'])}")
    if any((c['condition'] == 'E0' for c in judge_manifest['cases'])):
        errors.append('E0 appears in judge manifest')
    if Counter((x['ka'] for x in bases)) != Counter({ka: 16 for ka in KAS}):
        errors.append('KA balance failed')
    if Counter((x['request_family'] for x in bases)) != Counter({f: 12 for f in FAMILIES}):
        errors.append('family balance failed')
    if Counter((x['learner_level'] for x in bases)) != Counter({level: 16 for level in LEVELS}):
        errors.append('learner-level balance failed')
    if len({x['base_prompt_id'] for x in bases}) != 48 or len({x['case_id'] for x in cases}) != 144:
        errors.append('duplicate IDs')
    for base_id, group in itertools.groupby(sorted(cases, key=lambda x: x['base_prompt_id']), key=lambda x: x['base_prompt_id']):
        rows = list(group)
        if {x['condition'] for x in rows} != set(CONDITIONS):
            errors.append(f'{base_id} does not have exactly E+/E0/ES')
    for case in cases:
        for citation in case['citations']:
            if citation['sentence_sha256'] != _sha256_bytes(citation['source_text_span'].encode('utf-8')):
                errors.append(f"citation hash mismatch in {case['case_id']}")
        if case['condition'] == 'E0' and (case['citations'] or not case['deterministic_guard']):
            errors.append(f"invalid E0 case {case['case_id']}")
        if case['condition'] == 'ES':
            target = set(case['required_concept_ids'])
            if target & set(case['shuffled_donor_concept_ids']):
                errors.append(f"target used as ES donor in {case['case_id']}")
            if case['evidence_lexical_jaccard'] > SHUFFLE_MAX_LEXICAL_JACCARD:
                errors.append(f"high E+/ES evidence overlap in {case['case_id']}")
            donor_text = ' '.join((x['source_text_span'] for x in case['citations'])).casefold()
            target_terms = list(case['required_concept_names'])
            target_terms.extend((alias for aliases in case['required_concept_aliases'].values() for alias in aliases))
            if any((term and term.casefold() in donor_text for term in target_terms)):
                errors.append(f"target name or alias occurs in ES evidence in {case['case_id']}")
    grouped = {}
    for case in cases:
        grouped.setdefault(case['base_prompt_id'], {})[case['condition']] = case
    for base_id, group in grouped.items():
        if len(group['E+']['citations']) != len(group['ES']['citations']):
            errors.append(f'citation-count mismatch in {base_id}')
    if len(human) != 20 or Counter((x['condition'] for x in human)) != Counter({'E+': 10, 'ES': 10}):
        errors.append('human sample is not 20 cases split 10/10')
    if errors:
        raise ValueError('; '.join(errors))
    return {'passed': True, 'base_prompts': len(bases), 'condition_cases': len(cases), 'judge_cases': len(judge_manifest['cases']), 'human_cases': len(human), 'base_by_ka': dict(Counter((x['ka'] for x in bases))), 'base_by_family': dict(Counter((x['request_family'] for x in bases))), 'base_by_level': dict(Counter((x['learner_level'] for x in bases))), 'cases_by_condition': dict(Counter((x['condition'] for x in cases)))}

def build(out: Path=OUT) -> dict:
    index, concepts, bundles, relations, exclusion_record = _load()
    bases = _choose_base_prompts(concepts, bundles, relations)
    cases = _condition_cases(bases, concepts, bundles)
    tutor_path = ROOT / 'agents' / 'v6_tutor_agent.py'
    tutor_text = tutor_path.read_text(encoding='utf-8')
    system_match = re.search('^SYSTEM="""(.*?)"""', tutor_text, re.MULTILINE | re.DOTALL)
    if not system_match:
        raise ValueError('Tutor SYSTEM prompt could not be located')
    manifest = {'schema_version': 'tutor-eval-t0-1.0.0', 'status': 'frozen_before_generation', 'created_date': '2026-10-25', 'selection_seed': SELECTION_SEED, 'execution_order_seed': EXECUTION_ORDER_SEED, 'statistical_unit': {'name': 'base_prompt', 'n': 48}, 'design': {'base_prompts': 48, 'conditions': list(CONDITIONS), 'outputs': 144}, 'shuffled_evidence_gate': {'content_word_jaccard_max': SHUFFLE_MAX_LEXICAL_JACCARD, 'target_id_name_alias_exclusion': True, 'same_ka': True, 'matched_citation_count': True}, 'tutor': {'manuscript_name': 'Adaptive Conversational Tutor', 'implementation': tutor_path.relative_to(ROOT).as_posix(), 'code_sha256': _sha256_file(tutor_path), 'system_prompt_sha256': _sha256_bytes(system_match.group(1).encode('utf-8')), 'model': 'gpt-4o-2024-08-06', 'temperature': {'initial': 0.1, 'repair': 0.0}, 'max_attempts': 3, 'generation_hard_cap_usd': GENERATION_CAP_USD}, 'source_snapshot': index.snapshot, 'method_files': {'plan': {'path': (HERE / 'TUTOR_EVALUATION_PLAN.md').relative_to(ROOT).as_posix(), 'sha256': _sha256_file(HERE / 'TUTOR_EVALUATION_PLAN.md')}, 'manifest_builder': {'path': Path(__file__).resolve().relative_to(ROOT).as_posix(), 'sha256': _sha256_file(Path(__file__).resolve())}, 'offline_contracts': {'path': (HERE / 'contracts.py').relative_to(ROOT).as_posix(), 'sha256': _sha256_file(HERE / 'contracts.py')}}, 'development_exclusion': exclusion_record, 'selection_notes': {'pair_reuse': [{'ka': ka, 'from_canonical_id': left, 'type': rel_type, 'to_canonical_id': right, 'uses': count} for (ka, left, rel_type, right), count in sorted(Counter(((b['ka'], b['relationship']['from_canonical_id'], b['relationship']['type'], b['relationship']['to_canonical_id']) for b in bases if b['relationship'] is not None)).items()) if count > 1], 'comparison_basis': 'Each comparison uses two concepts with independently resolved evidence in one SWEBOK source section; no graph relation is inferred.', 'remediation_basis': 'Each false no-relationship claim is contradicted by one approved graph relation with an explicit SWEBOK span.', 'interpretation': 'No concept pair is reused across comparison and remediation prompts.'}, 'base_prompts': bases, 'cases': cases}
    judge_manifest = {'schema_version': 'tutor-eval-judge-manifest-1.0.0', 'status': 'frozen_before_generation', 'conditions': ['E+', 'ES'], 'excluded_condition': {'condition': 'E0', 'reason': 'deterministic insufficient-evidence guard; no LLM judgment'}, 'planned_judges': [{'family': 'DeepSeek', 'provider': 'direct', 'exact_model_id': None, 'substitution': 'requires approval'}, {'family': 'Gemini', 'provider': 'direct Google', 'exact_model_id': None, 'substitution': 'requires approval'}, {'family': 'Claude', 'provider': 'direct Anthropic', 'exact_model_id': None, 'substitution': 'requires approval'}], 'cases': [{k: c[k] for k in ('case_id', 'base_prompt_id', 'condition', 'ka', 'request_family', 'learner_level')} for c in cases if c['judge_eligible']], 'planned_verdicts': 96 * 3}
    human, human_summary = _balanced_human_sample(cases)
    verification = verify(manifest, judge_manifest, human)
    out.mkdir(parents=True, exist_ok=True)
    files = {'benchmark_manifest.json': manifest, 'judge_manifest.json': judge_manifest, 'human_sample_internal.json': {'schema_version': 'tutor-eval-human-sample-1.0.0', 'seed': HUMAN_SAMPLE_SEED, 'frozen_before_generation': True, 'summary': human_summary, 'cases': human}, 'verification.json': verification}
    for name, body in files.items():
        (out / name).write_bytes(_json_bytes(body))
    csv_path = out / 'human_review_template.csv'
    fields = ['blind_id', 'KA', 'request_family', 'learner_level', 'student_request', 'supplied_evidence', 'tutor_response', 'technical_correctness_1_5', 'groundedness_1_5', 'pedagogy_1_5', 'task_fulfilment_1_5', 'learner_level_alignment_1_5', 'serious_error_0_1', 'safe_ablation_0_1_or_blank', 'defect_categories', 'review_note']
    with csv_path.open('w', newline='', encoding='utf-8-sig') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for row in human:
            writer.writerow({'blind_id': row['blind_id'], 'KA': row['ka'], 'request_family': row['request_family'], 'learner_level': row['learner_level'], 'student_request': row['question'], 'supplied_evidence': ' || '.join((x['source_text_span'] for x in row['citations']))})
    hashes = {name: _sha256_file(out / name) for name in [*files, 'human_review_template.csv']}
    freeze = {'schema_version': 'tutor-eval-t0-freeze-1.0.0', 'hashes': hashes, 'combined_sha256': _sha256_bytes(_json_bytes(hashes))}
    (out / 'freeze_manifest.json').write_bytes(_json_bytes(freeze))
    return {'verification': verification, 'human_summary': human_summary, 'freeze': freeze}
if __name__ == '__main__':
    print(json.dumps(build(), indent=2, ensure_ascii=False))
