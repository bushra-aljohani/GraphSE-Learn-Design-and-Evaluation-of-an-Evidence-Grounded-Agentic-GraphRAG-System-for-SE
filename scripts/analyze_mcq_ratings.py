"""Analysis of the held-out MCQ ratings under the D-3 rating design (protocol v2 §5.1, §9).

Acceptance of an item = single best answer AND key correct AND grounded in the evidence
shown AND tests the named concept, all "yes", from the MAIN rater. It is never asked
directly. Outputs (CSV and LaTeX), with the subsets and ablations pre-registered in §5.1:

- acceptance per arm with Wilson 95% intervals: original 57 / eligible 40 / pooled;
- A1, ECD vs legacy paired on the eligible concepts where both arms have an item:
  McNemar's exact test and a family-cluster bootstrap interval for the difference;
- A2, no gate: legacy acceptance on the 15-concept abstention subsample (scope b);
- A3, no judge: acceptance of all ECD items vs the auto-gated ECD items, plus the judge
  gate against human acceptance (sensitivity, specificity, precision);
- agreement on the 25 overlap items: Cohen's kappa and Gwet's AC1, with bootstrap
  intervals, per criterion and for acceptance;
- abstention sheet: the shares of no / yes / unsure;
- RQ2 yield per arm by KA x evidence stratum (all 77 concepts, from the run results);
- RQ3: the share of ECD items where the judge's own answer differs from the key;
- descriptive: the share of items where the main rater's Step 1 answer matches the key.

Tables are paper-ready: readable labels, CIs as "[low, high]", booktabs rules, and
"—" for undefined values (never "nan"). ``analysis.json`` keeps the raw numbers.

``analyze(...)`` takes every input explicitly, so it can be tested on synthetic data.
``load_real_inputs(...)`` reads the sealed key. Call it ONLY after both raters have
finished; it is not used by the tests.

    python -m scripts.analyze_mcq_ratings --confirm-rating-complete     # after rating only

D-6 (protocol v2 §9): the real analysis uses the 25 overlap items rated by both raters and
the 37 abstention judgments; A1 inference runs only with >= MIN_PAIRS_FOR_TEST concept pairs.
"""
from __future__ import annotations
import argparse
import csv
import json
import math
import random
import re
import sys
from collections import Counter
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CRITERIA = ('p1_single_best_answer', 'p2_key_correct', 'p2_grounded', 'p2_tests_named_concept')
BOOT = 10000
MIN_PAIRS_FOR_TEST = 20
SEED = 20261019

def _answer(row: dict, criterion: str) -> str:
    return (row.get(criterion) or '').strip().lower()

def accepted(row: dict) -> bool:
    return all((_answer(row, c) == 'yes' for c in CRITERIA))

def wilson(k: int, n: int, z: float=1.96) -> tuple[float, float]:
    if n == 0:
        return (float('nan'), float('nan'))
    p = k / n
    centre, half = (p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)))
    return (max(0.0, (centre - half) / (1 + z * z / n)), min(1.0, (centre + half) / (1 + z * z / n)))

def rate(k: int, n: int) -> dict:
    lo, hi = wilson(k, n)
    return {'k': k, 'n': n, 'rate': k / n if n else float('nan'), 'ci_low': lo, 'ci_high': hi}

def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value: binomial test on the discordant pairs."""
    n = b + c
    if n == 0:
        return 1.0
    tail = sum((math.comb(n, i) for i in range(min(b, c) + 1))) / 2 ** n
    return min(1.0, 2 * tail)

def kappa(x: list[str], y: list[str]) -> float:
    n = len(x)
    cats = sorted(set(x) | set(y))
    po = sum((a == b for a, b in zip(x, y))) / n
    pe = sum((x.count(c) / n * (y.count(c) / n) for c in cats))
    return float('nan') if pe == 1 else (po - pe) / (1 - pe)

def ac1(x: list[str], y: list[str]) -> float:
    """Gwet's AC1 for two raters."""
    n = len(x)
    cats = sorted(set(x) | set(y))
    q = max(len(cats), 2)
    po = sum((a == b for a, b in zip(x, y))) / n
    pi = {c: (x.count(c) + y.count(c)) / (2 * n) for c in cats}
    pe = sum((p * (1 - p) for p in pi.values())) / (q - 1)
    return float('nan') if pe == 1 else (po - pe) / (1 - pe)

def _bootstrap(values_fn, units, reps=BOOT, seed=SEED):
    rng = random.Random(seed)
    out = []
    for _ in range(reps):
        sample = [units[rng.randrange(len(units))] for _ in units]
        v = values_fn(sample)
        if v == v:
            out.append(v)
    if not out:
        return (float('nan'), float('nan'))
    out.sort()
    return (out[int(0.025 * (len(out) - 1))], out[int(0.975 * (len(out) - 1))])

def analyze(items: list[dict], main: dict[str, dict], second: dict[str, dict], abstentions: list[dict], original: set[str], eligible: set[str], family: dict[str, str], reps: int=BOOT, coverage: list[dict] | None=None, min_pairs_for_test: int=MIN_PAIRS_FOR_TEST) -> dict:
    """items: one dict per rated item: review_id, arm ('ecd' or 'legacy'), concept_id,
    scope ('a' or 'b'), key (letter shown to raters), auto_check_passed and
    judge_key_agreement (ECD only). main / second: rater rows keyed by review_id.
    abstentions: main-rater abstention rows. coverage: one row per concept and arm over
    all 77 concepts: concept_id, arm, ka_id, stratum, produced (an item was recorded)."""
    blank_main = sorted((f'{rid}:{c}' for rid, r in main.items() for c in CRITERIA if not _answer(r, c)))
    if blank_main:
        raise ValueError(f'Main-rater labels are incomplete: {blank_main}')
    for it in items:
        it['accepted'] = accepted(main[it['review_id']])
    out = {}
    subsets = {'original_57': lambda it: it['concept_id'] in original, 'eligible_40': lambda it: it['concept_id'] in eligible, 'pooled': lambda it: True}
    out['acceptance'] = [{'subset': name, 'arm': arm, **rate(sum((it['accepted'] for it in items if keep(it) and it['arm'] == arm)), sum((1 for it in items if keep(it) and it['arm'] == arm)))} for name, keep in subsets.items() for arm in ('ecd', 'legacy')]
    by_concept = {}
    for it in items:
        if it['concept_id'] in eligible:
            by_concept.setdefault(it['concept_id'], {})[it['arm']] = it['accepted']
    pairs = [(cid, v['ecd'], v['legacy']) for cid, v in sorted(by_concept.items()) if 'ecd' in v and 'legacy' in v]
    b = sum((e and (not l) for _, e, l in pairs))
    c = sum((l and (not e) for _, e, l in pairs))
    diff = lambda ps: (sum((e for _, e, _ in ps)) - sum((l for _, _, l in ps))) / len(ps) if ps else float('nan')
    families = sorted({family[cid] for cid, _, _ in pairs})
    pairs_by_family = {f: [p for p in pairs if family[p[0]] == f] for f in families}
    inferential = len(pairs) >= min_pairs_for_test
    lo, hi = _bootstrap(lambda fs: diff([p for f in fs for p in pairs_by_family[f]]), families, reps) if inferential else (None, None)
    out['a1'] = {'pairs': len(pairs), 'families': len(families), 'ecd_accepted': sum((e for _, e, _ in pairs)), 'legacy_accepted': sum((l for _, _, l in pairs)), 'ecd_only': b, 'legacy_only': c, 'difference_ecd_minus_legacy': diff(pairs), 'cluster_bootstrap_ci_low': lo, 'cluster_bootstrap_ci_high': hi, 'mcnemar_exact_p': mcnemar_exact(b, c) if inferential else None, 'inference': 'tested' if inferential else f'descriptive only (n pairs < {min_pairs_for_test})'}
    a2 = [it for it in items if it['scope'] == 'b' and it['arm'] == 'legacy']
    out['a2'] = {**rate(sum((it['accepted'] for it in a2)), len(a2)), 'subsample_concepts_rated': len(a2)}
    ecd = [it for it in items if it['arm'] == 'ecd' and it['scope'] == 'a']
    gated = [it for it in ecd if it.get('auto_check_passed')]
    tp = sum((it['accepted'] and it.get('auto_check_passed') for it in ecd))
    fp = sum((not it['accepted'] and it.get('auto_check_passed') for it in ecd))
    fn = sum((it['accepted'] and (not it.get('auto_check_passed')) for it in ecd))
    tn = sum((not it['accepted'] and (not it.get('auto_check_passed')) for it in ecd))
    out['a3'] = {'all_ecd': rate(sum((it['accepted'] for it in ecd)), len(ecd)), 'auto_gated_ecd': rate(sum((it['accepted'] for it in gated)), len(gated)), 'confusion': {'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn}, 'sensitivity': rate(tp, tp + fn), 'specificity': rate(tn, tn + fp), 'precision': rate(tp, tp + fp)}
    overlap = sorted(set(second) & set(main))
    agreement = []
    for label, get in [*((c, lambda r, c=c: _answer(r, c)) for c in CRITERIA), ('acceptance', lambda r: ('yes' if accepted(r) else 'no') if all((_answer(r, c) for c in CRITERIA)) else ''), ('own_answer', lambda r: (r.get('p1_own_answer') or '').strip())]:
        units = [(get(main[i]), get(second[i])) for i in overlap if get(main[i]) and get(second[i])]
        x, y = ([a for a, _ in units], [b for _, b in units])
        k_lo, k_hi = _bootstrap(lambda u: kappa([a for a, _ in u], [b for _, b in u]), units, min(reps, 2000))
        a_lo, a_hi = _bootstrap(lambda u: ac1([a for a, _ in u], [b for _, b in u]), units, min(reps, 2000))
        agreement.append({'criterion': label, 'n': len(units), 'overlap_items': len(overlap), 'blank_cells': {'main': sum((not get(main[i]) for i in overlap)) if label in CRITERIA else 0, 'second': sum((not get(second[i]) for i in overlap)) if label in CRITERIA else 0}, 'percent_agreement': sum((a == b for a, b in units)) / len(units) if units else float('nan'), 'kappa': kappa(x, y) if units else float('nan'), 'kappa_ci_low': k_lo, 'kappa_ci_high': k_hi, 'ac1': ac1(x, y) if units else float('nan'), 'ac1_ci_low': a_lo, 'ac1_ci_high': a_hi})
    out['agreement'] = agreement
    answers = Counter(((r.get('supports_knowledge_item') or '').strip().lower() for r in abstentions))
    out['abstention'] = [{'answer': a, **rate(answers[a], len(abstentions))} for a in ('no', 'yes', 'unsure')]
    judged = [it for it in ecd if it.get('judge_key_agreement') is not None]
    out['judge_key_disagreement'] = rate(sum((not it['judge_key_agreement'] for it in judged)), len(judged))
    out['step1_key_match'] = []
    for arm in ('ecd', 'legacy'):
        keyed = [it for it in items if it['arm'] == arm and it.get('key')]
        hits = sum(((main[it['review_id']].get('p1_own_answer') or '').strip().upper() == it['key'] for it in keyed))
        out['step1_key_match'].append({'arm': arm, **rate(hits, len(keyed))})
    out['yield'] = []
    if coverage:
        cells = sorted({(r['ka_id'], r['stratum']) for r in coverage}, key=lambda c: (c[0], _stratum_rank(c[1])))
        for ka, stratum in [*cells, ('all', 'all')]:
            for arm in ('ecd', 'legacy'):
                rows = [r for r in coverage if r['arm'] == arm and ka in ('all', r['ka_id']) and (stratum in ('all', r['stratum']))]
                out['yield'].append({'ka_id': ka, 'stratum': stratum, 'arm': arm, **rate(sum((bool(r['produced']) for r in rows)), len(rows))})
    return out
STRATA = ('rich', 'expandable', 'sparse', 'insufficient')

def _stratum_rank(s):
    return STRATA.index(s) if s in STRATA else len(STRATA)
DASH = '—'
ARMS = {'ecd': 'ECD', 'legacy': 'Legacy'}
SUBSETS = {'original_57': 'Original sample (57)', 'eligible_40': 'Gate-eligible (40)', 'pooled': 'Pooled (77)'}
CRITERION_LABELS = {'p1_single_best_answer': 'Single best answer', 'p2_key_correct': 'Key correct', 'p2_grounded': 'Grounded in the evidence', 'p2_tests_named_concept': 'Tests the named concept', 'acceptance': 'Acceptance (computed)', 'own_answer': 'Step 1 answer'}
ABSTENTION_LABELS = {'no': 'No (does not support an item)', 'yes': 'Yes', 'unsure': 'Unsure'}
KAPPA_NOTE = 'κ undefined when ratings show no variation; AC1 reported.'
RATER_NAMES = {'main': 'rater A', 'second': 'rater B'}

def _blank_note(agreement: list[dict], reduced: list[dict]) -> str:
    """E.g. "n = 21 for single best answer and computed acceptance; 4 cells left blank by rater B."
    Computed acceptance is missing whenever one of its criteria is, so it is reduced too."""
    labels = ['computed acceptance' if r['criterion'] == 'acceptance' else CRITERION_LABELS[r['criterion']].lower() for r in reduced]
    ns = {r['n'] for r in reduced}
    blanks = {who: sum((r['blank_cells'][who] for r in agreement)) for who in RATER_NAMES}
    by = ' and '.join((f"{k} cell{('s' if k != 1 else '')} left blank by {RATER_NAMES[who]}" for who, k in blanks.items() if k))
    head = f'n = {ns.pop()}' if len(ns) == 1 else 'n as shown'
    return f"{head} for {' and '.join(labels)}; {by}."

def _defined(v) -> bool:
    return v is not None and (not (isinstance(v, float) and math.isnan(v)))

def _num(v, digits: int=3) -> str:
    if not _defined(v):
        return DASH
    return f'{v:.{digits}f}' if isinstance(v, float) else str(v)

def _ci(lo, hi) -> str:
    return f'[{lo:.3f}, {hi:.3f}]' if _defined(lo) and _defined(hi) else DASH

def _p(v) -> str:
    return DASH if not _defined(v) else '< 0.001' if v < 0.001 else f'{v:.3f}'
NOT_ESTIMABLE = 'not estimable'

def _rate_cells(r: dict) -> list[str]:
    if not r['n']:
        return [str(r['k']), '0', NOT_ESTIMABLE, DASH]
    return [str(r['k']), str(r['n']), _num(r['rate']), _ci(r['ci_low'], r['ci_high'])]
RATE_HEAD = ['Count', 'n', 'Proportion', '95% CI']

def _tex(s: str) -> str:
    for a, b in (('\\', '\\textbackslash{}'), ('&', '\\&'), ('%', '\\%'), ('_', '\\_'), ('#', '\\#'), ('—', '---'), ('–', '--'), ('−', '$-$'), ('κ', '$\\kappa$'), ('×', '$\\times$'), ('<', '$<$')):
        s = s.replace(a, b)
    return s
FOOTNOTE_MARK = '†'
_MARK = re.compile(FOOTNOTE_MARK + '([a-z])')

def _write(out_dir: Path, name: str, caption: str, head: list[str], rows: list[list[str]], align: str | None=None, notes: list[tuple[str, str]] | None=None):
    with (out_dir / f'{name}.csv').open('w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(head)
        w.writerows(([_MARK.sub(' (\\1)', c) for c in row] for row in rows))
        for letter, note in notes or []:
            w.writerow([f'Note: ({letter}) {note}'])
    align = align or 'l' + 'r' * (len(head) - 1)
    mark = lambda s: _MARK.sub('\\\\textsuperscript{\\1}', _tex(s))
    body = [' & '.join((mark(c) for c in row)) + ' \\\\' for row in rows]
    tex = ['\\begin{table}[t]', '\\centering\\small', f'\\caption{{{_tex(caption)}}}', f'\\label{{tab:{name}}}', f'\\begin{{tabular}}{{{align}}}', '\\toprule', ' & '.join((_tex(h) for h in head)) + ' \\\\', '\\midrule', *body, '\\bottomrule', '\\end{tabular}']
    for letter, note in notes or []:
        tex.append(f'\\par\\smallskip{{\\footnotesize \\textsuperscript{{{letter}}}\\,{_tex(note)}\\par}}')
    tex.append('\\end{table}')
    (out_dir / f'{name}.tex').write_text('\n'.join(tex) + '\n', encoding='utf-8')

def _json_safe(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    if isinstance(v, dict):
        return {k: _json_safe(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_json_safe(x) for x in v]
    return v

def write_tables(result: dict, out_dir: Path, caption_prefix: str='') -> list[str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    tables = []

    def table(name, caption, head, rows, **kw):
        _write(out_dir, name, caption_prefix + caption, head, rows, **kw)
        tables.append(name)
    table('acceptance_by_arm', 'Human acceptance by arm (main rater), with Wilson 95% intervals.', ['Subset', 'Arm', 'Accepted', 'n', 'Rate', '95% CI'], [[SUBSETS[r['subset']], ARMS[r['arm']], *_rate_cells(r)] for r in result['acceptance']], align='llrrrr')
    a1 = result['a1']
    table('a1_paired', 'A1: ECD versus legacy, paired by concept on the gate-eligible concepts.', ['Metric', 'Value'], [['Concept pairs', str(a1['pairs'])], ['Concept families', str(a1['families'])], ['ECD accepted', str(a1['ecd_accepted'])], ['Legacy accepted', str(a1['legacy_accepted'])], ['Accepted for ECD only', str(a1['ecd_only'])], ['Accepted for legacy only', str(a1['legacy_only'])], ['Difference in acceptance (ECD − legacy)', _num(a1['difference_ecd_minus_legacy'])], *([['95% CI (family-cluster bootstrap)', _ci(a1['cluster_bootstrap_ci_low'], a1['cluster_bootstrap_ci_high'])], ['McNemar exact p', _p(a1['mcnemar_exact_p'])]] if a1.get('mcnemar_exact_p') is not None else [['Inference', 'Descriptive only (fewer than %d concept pairs)' % MIN_PAIRS_FOR_TEST]])], align='lr')
    table('a2_no_gate', 'A2: acceptance of legacy items on the sampled gate-abstention concepts.', ['Set', *RATE_HEAD], [['Legacy items, gate-abstention sample', *_rate_cells(result['a2'])]])
    a3 = result['a3']
    table('a3_no_judge', 'A3: human acceptance of all ECD items and of judge-passed ECD items; judge against human acceptance.', ['Measure', *RATE_HEAD], [[label, *_rate_cells(a3[key])] for label, key in (('Accepted, all ECD items', 'all_ecd'), ('Accepted, judge-passed ECD items', 'auto_gated_ecd'), ('Judge sensitivity', 'sensitivity'), ('Judge specificity', 'specificity'), ('Judge precision', 'precision'))])
    table('judge_key_disagreement', "RQ3: ECD items on which the judge's own answer differs from the key.", ['Set', *RATE_HEAD], [['ECD items with a judge verdict', *_rate_cells(result['judge_key_disagreement'])]])
    rows, undefined, reduced = ([], False, [])
    for r in result['agreement']:
        k_ok = _defined(r['kappa'])
        undefined |= not k_ok
        short = r['n'] < r.get('overlap_items', r['n'])
        if short:
            reduced.append(r)
        rows.append([CRITERION_LABELS.get(r['criterion'], r['criterion']), str(r['n']) + (FOOTNOTE_MARK + 'b' if short else ''), _num(r['percent_agreement']), _num(r['kappa']) if k_ok else DASH + FOOTNOTE_MARK + 'a', _ci(r['kappa_ci_low'], r['kappa_ci_high']) if k_ok else DASH, _num(r['ac1']), _ci(r['ac1_ci_low'], r['ac1_ci_high'])])
    notes = [('a', KAPPA_NOTE)] if undefined else []
    if reduced:
        notes.append(('b', _blank_note(result['agreement'], reduced)))
    table('agreement', "Inter-rater agreement on the double-rated items (Cohen's κ, Gwet's AC1; bootstrap 95% intervals).", ['Criterion', 'n', 'Agreement', 'κ', '95% CI', 'AC1', '95% CI'], rows, notes=notes)
    table('abstention', 'Abstention sheet (main rater): does the evidence support a knowledge-level item?', ['Answer', *RATE_HEAD], [[ABSTENTION_LABELS[r['answer']], *_rate_cells(r)] for r in result['abstention']])
    table('step1_key_match', "Descriptive: items on which the main rater's Step 1 answer matches the key (unsure counts as no match).", ['Arm', *RATE_HEAD], [[ARMS[r['arm']], *_rate_cells(r)] for r in result['step1_key_match']])
    if result.get('yield'):
        cells = {}
        for r in result['yield']:
            cells.setdefault((r['ka_id'], r['stratum']), {})[r['arm']] = r
        rows = []
        for (ka, stratum), arms in cells.items():
            n = arms['ecd']['n'] if 'ecd' in arms else arms['legacy']['n']
            rows.append(['All' if ka == 'all' else ka, 'All' if stratum == 'all' else stratum, str(n), *(f"{arms[a]['k']} ({_num(arms[a]['rate'], 2)})" if a in arms else DASH for a in ('ecd', 'legacy'))])
        table('yield_by_cell', 'RQ2: concepts with an item (yield) per arm, by knowledge area and evidence stratum.', ['KA', 'Stratum', 'Concepts', 'ECD items (yield)', 'Legacy items (yield)'], rows, align='llrrr')
    (out_dir / 'analysis.json').write_text(json.dumps(_json_safe(result), indent=1), encoding='utf-8')
    return sorted(tables)

def _read_csv(path: Path) -> dict[str, dict]:
    with path.open(encoding='utf-8') as f:
        return {r['review_id']: r for r in csv.DictReader(f)}

def _check_lock(review: Path) -> dict:
    """The rating inputs must match ratings_lock.json, committed before unsealing (D-6)."""
    import hashlib
    lock = json.loads((review / 'ratings_lock.json').read_text(encoding='utf-8'))
    received = review / 'distribution/_received'
    for name, want in lock['imported_csv_sha256'].items():
        if hashlib.sha256((received / name).read_bytes()).hexdigest() != want:
            raise SystemExit(f'{name} differs from ratings_lock.json')
    return lock

def load_real_inputs(review: Path):
    """Reads the SEALED key. Do not call before rating is complete.

    D-6: the analysis set is the 25 overlap items rated by both raters (main-rater labels from
    the first sitting, D-4) and the 37 abstention judgments; the other 49 items are unrated."""
    _check_lock(review)
    from scripts.prepare_heldout_review import arm_of
    key = json.loads((review / 'review_pack/sealed/review_key.json').read_text(encoding='utf-8'))
    partition = json.loads((ROOT / 'assessment/ecd_research/partition/heldout-partition-v1.json').read_text(encoding='utf-8'))
    from assessment.ecd_pipeline import Pipeline
    pipeline = Pipeline()
    concepts = [r['concept_id'] for r in partition['evaluation_sample'] + partition['supplementary_sample']['concepts']]
    eligible = {c for c in concepts if pipeline.path(c, 'derive') == 'derived'}
    original = {r['concept_id'] for r in partition['evaluation_sample']}
    family = {c: f['family_id'] for f in partition['families'] for c in f['concepts']}
    items = [{'review_id': rid, 'arm': arm_of(k['arm']), 'concept_id': k['concept_id'], 'scope': k['scope'], 'key': 'ABCD'[k['correct_option']], 'auto_check_passed': bool((k.get('judge') or {}).get('auto_check_passed')), 'judge_key_agreement': (k.get('judge') or {}).get('key_agreement')} for rid, k in key.items()]
    received = review / 'distribution/_received'
    main = _read_csv(received / 'ratings_main_rater_part1.csv')
    second = _read_csv(received / 'ratings_second_rater.csv')
    overlap = set(json.loads((review / 'second_rater_sample.json').read_text(encoding='utf-8'))['items'])
    if set(main) != overlap or set(second) != overlap:
        raise SystemExit("Both raters' rows must be exactly the 25 overlap items")
    items = [it for it in items if it['review_id'] in overlap]
    with (received / 'abstention_ratings_main.csv').open(encoding='utf-8') as f:
        abstentions = list(csv.DictReader(f))
    from scripts.prepare_heldout_review import RUNS
    cell = {r['concept_id']: r for r in partition['evaluation_sample'] + partition['supplementary_sample']['concepts']}
    coverage = []
    for run in RUNS:
        for line in (review.parent / run / 'results.jsonl').read_text(encoding='utf-8').splitlines():
            r = json.loads(line)
            coverage.append({'concept_id': r['concept_id'], 'arm': arm_of(r['arm']), 'ka_id': cell[r['concept_id']]['ka_id'], 'stratum': cell[r['concept_id']]['stratum'], 'produced': r.get('status') == 'recorded'})
    starts = Counter(((r['concept_id'], r['arm']) for r in coverage))
    if any((v != 1 for v in starts.values())) or len(starts) != 2 * len(cell):
        raise ValueError('Coverage must hold exactly one start per concept and arm')
    return (items, main, second, abstentions, original, eligible, family, coverage)

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', type=Path, default=ROOT / 'eval/mcq_heldout_analysis')
    parser.add_argument('--confirm-rating-complete', action='store_true', help='required: the sealed key is opened only after both raters have finished')
    args = parser.parse_args(argv)
    if not args.confirm_rating_complete:
        raise SystemExit('Refusing to open the sealed key without --confirm-rating-complete')
    *inputs, coverage = load_real_inputs(ROOT / 'assessment/ecd_research/heldout-v1-review')
    result = analyze(*inputs, coverage=coverage)
    print(write_tables(result, args.out))
if __name__ == '__main__':
    main()
