"""Lock blinded human ratings, then reveal and analyse the sealed T2 panel.

The two CLI phases intentionally separate human-sheet validation/locking from
panel access.  ``lock`` never opens a panel artifact.  ``analyze`` refuses to
run unless the locked file still matches its recorded SHA-256 digest.
"""
from __future__ import annotations
import argparse
import csv
import hashlib
import json
import math
import random
import shutil
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
HERE = Path(__file__).resolve().parent
PREFLIGHT = HERE / 'artifacts' / 't2_preflight'
PANEL_DIR = HERE / 'artifacts' / 't2_run_20261027'
DEFAULT_OUT = HERE / 'artifacts' / 't3_human_20261027'
CRITERIA = {'evidence_support': ('fully_supported', 'partially_supported', 'unsupported', 'not_applicable'), 'correctness': ('correct', 'partially_correct', 'incorrect', 'not_assessable'), 'request_suitability': ('appropriate', 'partially_appropriate', 'inappropriate'), 'evidence_handling': ('appropriate_abstention', 'supported_response', 'unsupported_response', 'misleading_citation')}
CONTENT_COLUMNS = ('learner_prompt', 'learner_level', 'supplied_excerpts_json', 'tutor_response', 'response_asset_json', 'response_citation_refs_json')
TEXT_COLUMNS = ('brief_justification', 'problematic_claims')
EXPECTED_FIELDS = ('review_id',) + CONTENT_COLUMNS + tuple(CRITERIA) + TEXT_COLUMNS
JUDGES = ('deepseek', 'gemini', 'claude')
BOOTSTRAP_SEED = 2026102704
BOOTSTRAP_REPS = 10000

def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()

def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding='utf-8'))

def write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

def read_csv(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open('r', encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        return (list(reader.fieldnames or []), list(reader))

def write_csv(path: Path, fields: Iterable[str], rows: Iterable[dict[str, Any]]) -> None:
    fields = list(fields)
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction='ignore')
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, '') for key in fields})

def normalize_text(value: str) -> str:
    return value.replace('\r\n', '\n').replace('\r', '\n')

def equal_frozen_value(column: str, completed: str, frozen: str) -> bool:
    if column.endswith('_json'):
        if completed == '' and frozen.strip() == 'null':
            return True
        try:
            return json.loads(completed) == json.loads(frozen)
        except json.JSONDecodeError:
            return False
    return normalize_text(completed) == normalize_text(frozen)

def validate_human_sheet(completed_path: Path, blank_path: Path) -> dict[str, Any]:
    fields, completed = read_csv(completed_path)
    blank_fields, blank = read_csv(blank_path)
    errors: list[str] = []
    if tuple(fields) != EXPECTED_FIELDS:
        errors.append(f'completed headers differ: {fields}')
    if tuple(blank_fields) != EXPECTED_FIELDS:
        errors.append('frozen blank-sheet headers differ from the analysis contract')
    if len(completed) != 20:
        errors.append(f'expected 20 completed rows; found {len(completed)}')
    completed_by_id = {row.get('review_id', ''): row for row in completed}
    blank_by_id = {row.get('review_id', ''): row for row in blank}
    if len(completed_by_id) != len(completed):
        errors.append('completed review IDs are not unique')
    if set(completed_by_id) != set(blank_by_id):
        errors.append('completed review IDs do not exactly match the frozen sample')
    for review_id in sorted(set(completed_by_id) & set(blank_by_id)):
        row, source = (completed_by_id[review_id], blank_by_id[review_id])
        for column in CONTENT_COLUMNS:
            if not equal_frozen_value(column, row[column], source[column]):
                errors.append(f'{review_id}: frozen input changed in {column}')
        for criterion, allowed in CRITERIA.items():
            value = row[criterion].strip()
            if review_id == 'HR020' and criterion == 'evidence_handling':
                if value:
                    errors.append('HR020 evidence_handling must be intentionally blank')
            elif value not in allowed:
                errors.append(f'{review_id}: invalid {criterion} label {value!r}')
        for column in TEXT_COLUMNS:
            if not row[column].strip():
                errors.append(f'{review_id}: {column} is blank')
    if errors:
        raise ValueError('Human-sheet validation failed:\n- ' + '\n- '.join(errors))
    return {'rows': len(completed), 'review_ids': sorted(completed_by_id), 'rating_counts': {criterion: dict(sorted(Counter((row[criterion].strip() for row in completed if row[criterion].strip())).items())) for criterion in CRITERIA}, 'exclusion': {'review_id': 'HR020', 'criterion': 'evidence_handling', 'reason': 'No frozen rubric label represents a wrong abstention.'}}

def lock_human_sheet(completed_path: Path, out_dir: Path) -> Path:
    if out_dir.exists():
        raise FileExistsError(f'lock output already exists: {out_dir}')
    validation = validate_human_sheet(completed_path, PREFLIGHT / 'human_review_20_blinded.csv')
    out_dir.mkdir(parents=True)
    locked = out_dir / 'human_review_20_complete_labels.locked.csv'
    shutil.copyfile(completed_path, locked)
    manifest = {'schema_version': 'tutor-human-lock-v1.0.0', 'locked_at_utc': datetime.now(timezone.utc).isoformat(), 'source_filename': completed_path.name, 'locked_filename': locked.name, 'sha256': sha256_file(locked), 'frozen_blank_sha256': sha256_file(PREFLIGHT / 'human_review_20_blinded.csv'), 'validation': validation, 'allowed_representation_normalization': 'An empty completed response_asset_json cell is equivalent to the frozen JSON literal null; 11 such cells were observed.', 'panel_opened_during_lock': False, 'rubric_limitation': 'The frozen evidence-handling label set has no label for wrong abstention; HR020 is excluded from evidence-handling agreement only.'}
    write_json(out_dir / 'human_lock_manifest.json', manifest)
    return locked

def cohen_kappa(left: list[str], right: list[str], categories: tuple[str, ...]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError('paired nonempty labels required')
    n = len(left)
    observed = sum((a == b for a, b in zip(left, right))) / n
    expected = sum((left.count(category) / n * (right.count(category) / n) for category in categories))
    return 1.0 if math.isclose(expected, 1.0) and math.isclose(observed, 1.0) else (observed - expected) / (1 - expected) if not math.isclose(expected, 1.0) else float('nan')

def gwet_ac1(left: list[str], right: list[str], categories: tuple[str, ...]) -> float:
    if len(left) != len(right) or not left:
        raise ValueError('paired nonempty labels required')
    n, q = (len(left), len(categories))
    observed = sum((a == b for a, b in zip(left, right))) / n
    pooled = [(left.count(c) + right.count(c)) / (2 * n) for c in categories]
    expected = sum((p * (1 - p) for p in pooled)) / (q - 1)
    return (observed - expected) / (1 - expected)

def agreement(left: list[str], right: list[str], categories: tuple[str, ...]) -> dict[str, float]:
    return {'raw_agreement': sum((a == b for a, b in zip(left, right))) / len(left), 'cohen_kappa': cohen_kappa(left, right, categories), 'gwet_ac1': gwet_ac1(left, right, categories)}

def bootstrap_ci(left: list[str], right: list[str], categories: tuple[str, ...], metric: str, seed: int) -> list[float | None]:
    rng = random.Random(seed)
    values: list[float] = []
    n = len(left)
    for _ in range(BOOTSTRAP_REPS):
        indices = [rng.randrange(n) for _ in range(n)]
        sampled_left = [left[index] for index in indices]
        sampled_right = [right[index] for index in indices]
        value = agreement(sampled_left, sampled_right, categories)[metric]
        if not math.isnan(value):
            values.append(value)
    if not values:
        return [None, None]
    values.sort()
    return [values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]]

def pct(value: int, total: int) -> str:
    return f'{value} ({100 * value / total:.1f}%)' if total else f'{value}'

def fmt(value: float | None) -> str:
    return 'NA' if value is None or math.isnan(value) else f'{value:.3f}'

def fmt_with_ci(value: float | None, ci: list[float | None]) -> str:
    return f'{fmt(value)} [{fmt(ci[0])}, {fmt(ci[1])}]'

def display_comparator(value: str) -> str:
    return {'deepseek': 'DeepSeek', 'gemini': 'Gemini', 'claude': 'Claude', 'panel_majority': 'Panel majority'}.get(value, value)

def md_table(headers: list[str], rows: list[list[Any]]) -> str:
    output = ['| ' + ' | '.join(headers) + ' |', '|' + '|'.join(('---' for _ in headers)) + '|']
    output.extend(('| ' + ' | '.join((str(cell) for cell in row)) + ' |' for row in rows))
    return '\n'.join(output)

def analyze(out_dir: Path) -> dict[str, Any]:
    manifest_path = out_dir / 'human_lock_manifest.json'
    if not manifest_path.exists():
        raise FileNotFoundError('human ratings are not locked')
    lock = load_json(manifest_path)
    human_path = out_dir / lock['locked_filename']
    if sha256_file(human_path) != lock['sha256']:
        raise ValueError('locked human-sheet hash mismatch')
    validate_human_sheet(human_path, PREFLIGHT / 'human_review_20_blinded.csv')
    _, human_rows = read_csv(human_path)
    human = {row['review_id']: row for row in human_rows}
    human_key = {row['review_id']: row for row in load_json(PREFLIGHT / 'human_key.internal.json')}
    judge_key_rows = load_json(PREFLIGHT / 'judge_key.internal.json')
    judge_by_case = {row['case_id']: row for row in judge_key_rows}
    key_by_blind = {row['blind_id']: row for row in judge_key_rows}
    sealed_judgments_path = PANEL_DIR / 'judgments.sealed.json'
    sealed_panel_path = PANEL_DIR / 'panel_aggregate.sealed.json'
    judgments_raw = load_json(sealed_judgments_path)
    judgments = judgments_raw.get('judgments', judgments_raw) if isinstance(judgments_raw, dict) else judgments_raw
    aggregates_raw = load_json(sealed_panel_path)
    aggregates = aggregates_raw.get('aggregates', aggregates_raw) if isinstance(aggregates_raw, dict) else aggregates_raw
    if len(judgments) != 288 or len(aggregates) != 96:
        raise ValueError('sealed panel sizes are not 288 judgments / 96 cases')
    labels_by_blind: dict[str, dict[str, dict[str, str]]] = defaultdict(dict)
    for row in judgments:
        labels_by_blind[row['blind_id']][row['judge']] = row['verdict']
    aggregate_by_blind = {row['blind_id']: row for row in aggregates}
    agreement_rows: list[dict[str, Any]] = []
    disagreement_rows: list[dict[str, Any]] = []
    human_case_rows: list[dict[str, Any]] = []
    for review_id in sorted(human):
        key = human_key[review_id]
        judge_key = judge_by_case[key['case_id']]
        blind_id = judge_key['blind_id']
        panel = aggregate_by_blind[blind_id]
        wide = {'review_id': review_id, 'case_id': key['case_id'], 'base_prompt_id': key['base_prompt_id'], 'condition': key['condition'], 'harness_outcome': key['harness_outcome'], 'judge_blind_id': blind_id}
        for criterion in CRITERIA:
            wide[f'human_{criterion}'] = human[review_id][criterion].strip()
            for judge in JUDGES:
                wide[f'{judge}_{criterion}'] = labels_by_blind[blind_id][judge][criterion]
            aggregate = panel[criterion]
            wide[f'panel_{criterion}'] = aggregate['outcome'] or 'UNRESOLVED_TIE'
        human_case_rows.append(wide)
    for criterion, categories in CRITERIA.items():
        eligible = [row for row in human_case_rows if row[f'human_{criterion}']]
        for comparator in (*JUDGES, 'panel_majority'):
            resolved = eligible if comparator != 'panel_majority' else [row for row in eligible if row[f'panel_{criterion}'] != 'UNRESOLVED_TIE']
            left = [row[f'human_{criterion}'] for row in resolved]
            right_key = f'{comparator}_{criterion}' if comparator != 'panel_majority' else f'panel_{criterion}'
            right = [row[right_key] for row in resolved]
            metrics = agreement(left, right, categories)
            record = {'criterion': criterion, 'comparator': comparator, 'eligible_n': len(eligible), 'resolved_n': len(resolved), 'unresolved_ties': len(eligible) - len(resolved), **metrics}
            for index, metric in enumerate(('raw_agreement', 'cohen_kappa', 'gwet_ac1')):
                record[f'{metric}_ci95'] = bootstrap_ci(left, right, categories, metric, BOOTSTRAP_SEED + index + 100 * len(agreement_rows))
            agreement_rows.append(record)
            for row, actual in zip(resolved, right):
                expected = row[f'human_{criterion}']
                if actual != expected:
                    disagreement_rows.append({'review_id': row['review_id'], 'case_id': row['case_id'], 'base_prompt_id': row['base_prompt_id'], 'condition': row['condition'], 'criterion': criterion, 'comparator': comparator, 'human_label': expected, 'comparator_label': actual})
            if comparator == 'panel_majority':
                for row in eligible:
                    if row[f'panel_{criterion}'] == 'UNRESOLVED_TIE':
                        disagreement_rows.append({'review_id': row['review_id'], 'case_id': row['case_id'], 'base_prompt_id': row['base_prompt_id'], 'condition': row['condition'], 'criterion': criterion, 'comparator': comparator, 'human_label': row[f'human_{criterion}'], 'comparator_label': 'UNRESOLVED_TIE'})
    panel_case_rows: list[dict[str, Any]] = []
    for blind_id in sorted(aggregate_by_blind):
        key = key_by_blind[blind_id]
        row: dict[str, Any] = {'judge_blind_id': blind_id, 'case_id': key['case_id'], 'base_prompt_id': key['base_prompt_id'], 'condition': key['condition'], 'harness_outcome': key['harness_outcome']}
        for criterion in CRITERIA:
            for judge in JUDGES:
                row[f'{judge}_{criterion}'] = labels_by_blind[blind_id][judge][criterion]
            aggregate = aggregate_by_blind[blind_id][criterion]
            row[f'panel_{criterion}'] = aggregate['outcome'] or 'UNRESOLVED_TIE'
        panel_case_rows.append(row)
    distribution_rows: list[dict[str, Any]] = []
    groups = {'E+': [row for row in panel_case_rows if row['condition'] == 'E+'], 'ES': [row for row in panel_case_rows if row['condition'] == 'ES'], 'ES_harness_passed': [row for row in panel_case_rows if row['condition'] == 'ES' and row['harness_outcome'] != 'fallback'], 'ES_fallback': [row for row in panel_case_rows if row['condition'] == 'ES' and row['harness_outcome'] == 'fallback']}
    for group, rows in groups.items():
        for criterion, categories in CRITERIA.items():
            for comparator in (*JUDGES, 'panel'):
                values = [row[f'{comparator}_{criterion}'] for row in rows]
                counts = Counter(values)
                for label in (*categories, 'UNRESOLVED_TIE'):
                    distribution_rows.append({'group': group, 'criterion': criterion, 'comparator': comparator, 'label': label, 'count': counts[label], 'n': len(rows), 'percent': 100 * counts[label] / len(rows) if rows else 0})
    hr020 = next((row for row in human_case_rows if row['review_id'] == 'HR020'))
    hr020_labels = {'review_id': 'HR020', 'case_id': hr020['case_id'], 'condition': hr020['condition'], 'labels': {criterion: {'human': hr020[f'human_{criterion}'] or None, **{judge: hr020[f'{judge}_{criterion}'] for judge in JUDGES}, 'panel_majority': hr020[f'panel_{criterion}']} for criterion in CRITERIA}, 'exclusion': 'Excluded only from evidence-handling agreement because the rubric has no wrong-abstention label.'}
    agreement_fields = ['criterion', 'comparator', 'eligible_n', 'resolved_n', 'unresolved_ties', 'raw_agreement', 'raw_agreement_ci95', 'cohen_kappa', 'cohen_kappa_ci95', 'gwet_ac1', 'gwet_ac1_ci95']
    write_csv(out_dir / 'agreement.csv', agreement_fields, agreement_rows)
    write_csv(out_dir / 'disagreements.csv', ['review_id', 'case_id', 'base_prompt_id', 'condition', 'criterion', 'comparator', 'human_label', 'comparator_label'], disagreement_rows)
    panel_fields = list(panel_case_rows[0])
    write_csv(out_dir / 'panel_case_results.csv', panel_fields, panel_case_rows)
    write_csv(out_dir / 'panel_label_distributions.csv', ['group', 'criterion', 'comparator', 'label', 'count', 'n', 'percent'], distribution_rows)
    write_csv(out_dir / 'human_joined_results.csv', list(human_case_rows[0]), human_case_rows)
    result = {'schema_version': 'tutor-t2-analysis-v1.0.0', 'created_at_utc': datetime.now(timezone.utc).isoformat(), 'human_sheet_sha256': lock['sha256'], 'sealed_judgments_sha256': sha256_file(sealed_judgments_path), 'sealed_panel_sha256': sha256_file(sealed_panel_path), 'panel_cases': len(panel_case_rows), 'judgments': len(judgments), 'agreement': agreement_rows, 'hr020': hr020_labels, 'panel_distributions': distribution_rows, 'disagreements': disagreement_rows, 'rubric_limitation': lock['rubric_limitation'], 'bootstrap': {'repetitions': BOOTSTRAP_REPS, 'seed': BOOTSTRAP_SEED}}
    write_json(out_dir / 'analysis.json', result)
    (out_dir / 'T2_RESULTS_REPORT.md').write_text(build_report(result, groups), encoding='utf-8')
    return result

def build_report(result: dict[str, Any], groups: dict[str, list[dict[str, Any]]]) -> str:
    lines = ['# T2 Tutor Response Quality — Human Calibration and Panel Results', '', '## Integrity and scope', '', f"- Locked human sheet SHA-256: `{result['human_sheet_sha256']}`.", f"- Sealed individual judgments verified: `{result['sealed_judgments_sha256']}`.", f"- Sealed panel aggregate verified: `{result['sealed_panel_sha256']}`.", '- Human reviewer: one blinded researcher; this is calibration evidence, not human–human validation.', '- Agreement uncertainty uses a seeded paired case bootstrap (10,000 resamples).', '- HR020 is retained for evidence support, correctness, and request suitability, but excluded from evidence-handling agreement only (n = 19).', '- Rubric limitation: the frozen evidence-handling labels contain no category for a wrong abstention.', '', '## Human–judge agreement', '']
    for criterion in CRITERIA:
        rows = [row for row in result['agreement'] if row['criterion'] == criterion]
        lines += [f"### {criterion.replace('_', ' ').title()}", '', md_table(['Comparator', 'n', 'Raw agreement [95% CI]', 'Cohen κ [95% CI]', 'Gwet AC1 [95% CI]', 'Unresolved ties'], [[display_comparator(row['comparator']), row['resolved_n'], fmt_with_ci(row['raw_agreement'], row['raw_agreement_ci95']), fmt_with_ci(row['cohen_kappa'], row['cohen_kappa_ci95']), fmt_with_ci(row['gwet_ac1'], row['gwet_ac1_ci95']), row['unresolved_ties']] for row in rows]), '']
    lines += ['## HR020: labels returned by the judges', '']
    hr = result['hr020']
    lines += [f"Case ID: `{hr['case_id']}` ({hr['condition']}).", '', md_table(['Rater', 'Evidence support', 'Correctness', 'Request suitability', 'Evidence handling'], [[display_comparator(rater), hr['labels']['evidence_support'][rater] or 'blank', hr['labels']['correctness'][rater] or 'blank', hr['labels']['request_suitability'][rater] or 'blank', 'blank — wrong abstention (out of rubric)' if rater == 'human' else hr['labels']['evidence_handling'][rater]] for rater in ('human', *JUDGES, 'panel_majority')]), '']
    lines += ['## Full panel-majority results', '']
    distributions = result['panel_distributions']
    for group in ('E+', 'ES', 'ES_harness_passed', 'ES_fallback'):
        lines += [f'### {group} (n = {len(groups[group])})', '']
        for criterion, categories in CRITERIA.items():
            selected = {row['label']: row for row in distributions if row['group'] == group and row['criterion'] == criterion and (row['comparator'] == 'panel')}
            labels = list(categories) + ['UNRESOLVED_TIE']
            lines += [f"**{criterion.replace('_', ' ').title()}**", '', md_table(['Label', 'Count (%)'], [[label, pct(selected[label]['count'], selected[label]['n'])] for label in labels if selected[label]['count']]), '']
    lines += ['## Human-sample disagreements', '', 'Each row below is one judge or panel-majority disagreement with the human label. Panel ties are shown as unresolved disagreements; HR020 evidence handling is not included.', '', md_table(['Review', 'Case ID', 'Condition', 'Criterion', 'Comparator', 'Human', 'Comparator label'], [[row['review_id'], f"`{row['case_id']}`", row['condition'], row['criterion'], row['comparator'], row['human_label'], row['comparator_label']] for row in result['disagreements']]), '', '## Interpretation boundary', '', "The agreement estimates compare model judgments with one blinded researcher on 20 preselected cases. They calibrate the panel but do not establish a population-level gold standard or human–human reliability. The 96-case distributions describe the frozen panel's ratings; they must not be interpreted as direct human-validated rates.", '']
    return '\n'.join(lines)

def main() -> None:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command', required=True)
    lock_parser = sub.add_parser('lock')
    lock_parser.add_argument('--completed', type=Path, required=True)
    lock_parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    analyze_parser = sub.add_parser('analyze')
    analyze_parser.add_argument('--out', type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    if args.command == 'lock':
        locked = lock_human_sheet(args.completed.resolve(), args.out.resolve())
        print(json.dumps({'locked': str(locked), 'sha256': sha256_file(locked)}, indent=2))
    else:
        result = analyze(args.out.resolve())
        print(json.dumps({'panel_cases': result['panel_cases'], 'judgments': result['judgments'], 'disagreements': len(result['disagreements']), 'report': str(args.out.resolve() / 'T2_RESULTS_REPORT.md')}, indent=2))
if __name__ == '__main__':
    main()
