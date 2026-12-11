# Item 3 — v1.1 fixes and regression

The branch `v1.1-fixes` is in the **independent local repository** the release root, based on frozen commit `9d44109`. No branch, file, or runtime data in `E:/GraphSE-Learn` or `E:/GraphSE-Learn-study` was changed. Nothing was pushed.

## Fixes

| Finding | v1.1 behavior | Source |
|---|---|---|
| A-session | Reject an existing session owned by another student; API returns 404 without its record | `learner_model/v6_learning.py:82`; `api/main.py:654` |
| G-crash | Persist the first valid submission before grading; supply a stable student/attempt idempotency key to the existing durable interaction/BKT API; retries replay the first answer. Unsure interactions also use the durable key | `learner_model/test_bank.py:168`; `agents/orchestrator.py:328` |
| T-asset | An explicit code-format request requires a code asset with non-empty string content, entering the existing bounded repair/fallback path when missing | `agents/v6_tutor_agent.py:209` |

The session/storage and API ownership changes are the same narrowly scoped checks as the study branch's `e57d206` implementation (`E:/GraphSE-Learn-study/learner_model/v6_learning.py:82`, `api/main.py:694`). Unrelated study-mode behavior was not transplanted.

G-crash protection uses the already existing atomic interaction/BKT DB operation and its durable unique key. It does **not** claim that all grading-related records are saved in a single transaction. The submission receipt prevents a changed answer on retry from disagreeing with an already logged grade. The tested backend is SQLite; multi-worker PostgreSQL behavior and the legacy REST storage adapter are not validated by this suite.

## Same 35-case suite

| Execution | Passed | Failed | Harness errors |
|---|---:|---:|---:|
| Original accepted frozen study run | 32 | 3 | 0 |
| Local frozen-commit replay | 32 | 3 | 0 |
| v1.1 accepted regression run | **35** | **0** | **0** |

The only outcome changes are **A-session, G-crash and T-asset: failed → passed**. Fixed-run checks: **282/282 assertions passed**, all **15/15 requirements** passed every mapped case. T-asset's asset-label and persistence assertions now execute and pass; they are no longer blocked.

Artifacts: `V1_1_CASE_COMPARISON.csv`, `V1_1_REQUIREMENT_COVERAGE.csv`, `V1_1_REGRESSION_SUMMARY.json`; full accepted traces under `eval/system_validation/integration_v1/artifacts/run_20261211_191653/`. The original accepted study artifact is `E:/GraphSE-Learn/eval/system_validation/integration_v1/artifacts/run_20261028_010849`.

The original `run.py` and `contract.json` are byte-identical: runner SHA-256 `6f46031e99696b26beac7c849795a77a2d4edf500085a78470f2c419123cd53f`, contract `a6b43d0e4697abd7b4a77545137b558a8a54a8ae13af4f44baf7519d4816485d`. All 35 case IDs, fixtures, oracles, the seed and guard rules are unchanged. The existing `summarize.py` hardcodes a blocked T-asset interpretation, so this report recomputes coverage from actual saved checks instead of propagating that stale annotation.

## Additional regressions

**10 passed, 0 failed/errors**, with 0 guard violations. They test correct/incorrect answer preservation across a result-save crash and reopen, unsure replay without duplicate interaction or mastery, owner/non-owner session access, and missing/empty/non-string/wrong-type/valid code assets. Source and results: `eval/system_validation/revision_v11/regression.py`, `eval/system_validation/revision_v11/artifacts/run_20261211_191610/summary.json`.

## Isolation and run records

The first baseline and v1.1 executions encountered six blocked `open('nul', ...)` housekeeping probes from Windows `platform` detection. They were denied; no project-data write was allowed. Both runs are preserved as diagnostics. The accepted v1.1 rerun preloads `platform.platform()` and `platform.win32_ver()` before starting the unchanged runner; it then records **0 network/path/database guard violations**. No guard exception was added. Repeated executions are engineering checks, not independent scientific samples.

The baseline clone initially differed from the saved source hashes in 18 files solely through checkout line endings. Before applying fixes, all 44 source files were restored in the **clone only** to byte-match the saved frozen manifest. The accepted fixed manifest verifies no source changes during execution. Runtime package versions are recorded in `V1_1_REGRESSION_SUMMARY.json`; no packages were installed or upgraded.

Reproduce from the release root:

```powershell
python -B -c "import platform; platform.platform(); platform.win32_ver(); import runpy; runpy.run_path('eval/system_validation/integration_v1/run.py',run_name='__main__')"
python -B eval/system_validation/revision_v11/regression.py
```

Model HTTP is replaced by the frozen mock transport; graph I/O uses synthetic fixtures; databases are fresh per case. **0 external model calls; $0 paid cost.** Results establish bounded regression behavior, not semantic correctness, learning gains, production availability, real graph behavior, or multi-worker concurrency.

Publication-copy locations: original frozen results are under `eval/system_validation/integration_v1/artifacts/frozen_v1/`; fixed results under `artifacts/v1_1_accepted/`. Historical absolute execution paths refer to the private preparation environment, not public runtime dependencies.
