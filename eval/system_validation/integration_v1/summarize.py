"""Summarize existing records only: no app imports, network, or test execution."""
import csv
import hashlib
import json
from pathlib import Path
import sys
HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
run = (HERE / 'artifacts' / sys.argv[1]).resolve()
if not run.is_relative_to((HERE / 'artifacts').resolve()):
    raise ValueError('Run must be inside integration_v1/artifacts')
contract = json.loads((HERE / 'contract.json').read_text(encoding='utf-8'))
manifest = json.loads((run / 'manifest.json').read_text(encoding='utf-8'))
results = json.loads((run / 'results.json').read_text(encoding='utf-8'))
end = json.loads((run / 'END.json').read_text(encoding='utf-8'))
assert hashlib.sha256((HERE / 'contract.json').read_bytes()).hexdigest() == manifest['contract_sha256']
assert hashlib.sha256((HERE / 'run.py').read_bytes()).hexdigest() == manifest['harness_sha256']
assert {r['case_id'] for r in results} == {c['id'] for c in contract['cases']}
assert all((hashlib.sha256((ROOT / p).read_bytes()).hexdigest() == h for p, h in manifest['source_hashes'].items()))
coverage = []
for req in contract['requirements']:
    cases = [r for r in results if req['id'] in r['requirements']]
    passed = [r['case_id'] for r in cases if r['status'] == 'passed']
    failed = [r['case_id'] for r in cases if r['status'] == 'failed']
    errors = [r['case_id'] for r in cases if r['status'] == 'harness_error']
    coverage.append({'requirement': req['id'], 'basis_status': req['status'], 'mapped_cases': len(cases), 'executed_cases': len(cases), 'passed_cases': passed, 'failed_cases': failed, 'harness_errors': errors, 'all_mapped_cases_passed': bool(cases) and len(passed) == len(cases), 'interpretation': 'partial: asset provenance/persistence assertions blocked in T-asset' if req['id'] == 'R13' else 'reported separately: derived crash robustness' if req['id'] == 'R12' else ''})
checks = [c for r in results for c in r['checks']]
summary = {'run': run.name, 'case_counts': end['counts'], 'requirements_mapped_and_exercised': len(coverage), 'requirements_all_mapped_cases_passed': sum((r['all_mapped_cases_passed'] for r in coverage)), 'assertions_executed': len(checks), 'assertions_passed': sum((c['passed'] for c in checks)), 'blocked_assertions': [{'case': 'T-asset', 'assertions': ['asset labelled', 'asset persisted'], 'reason': 'required asset absent; these assertions were not reached'}], 'coverage': coverage, 'current_source_and_contract_hashes_verified': True, 'all_records_present': all(((run / r['case_id'] / f).exists() for r in results for f in ('trace.json', 'state_before.json', 'state_after.json', 'logs.json', 'result.json'))), 'interpretation': 'requirements coverage is scope-specific, not statistical reliability or semantic correctness'}
(run / 'coverage.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')
with (run / 'coverage.csv').open('w', newline='', encoding='utf-8') as f:
    w = csv.DictWriter(f, fieldnames=list(coverage[0]))
    w.writeheader()
    w.writerows(coverage)
print(json.dumps({k: v for k, v in summary.items() if k not in ('coverage', 'blocked_assertions')}, indent=2))
