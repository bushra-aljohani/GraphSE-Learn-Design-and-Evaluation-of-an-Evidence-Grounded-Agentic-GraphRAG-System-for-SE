# GraphSE-Learn

**Design and Evaluation of an Evidence-Grounded Agentic GraphRAG System for Software Engineering Education**

**Bushra Salama Aljohani, Abdulaziz A. Alhubaishy, and Abdulmajeed Aljuhani**

This revision release shares the v1.1 implementation and the saved technical-evaluation artifacts accompanying the research manuscript. It includes controlled agent execution, a provenance-preserving knowledge graph, retrieval, tutoring and assessment, deterministic grading, and Bayesian Knowledge Tracing.

## Architecture

Knowledge construction extracts concepts and relations, checks schema and source provenance, canonicalizes nodes, and applies advisory evidence judging. Online tutoring resolves requests under deterministic application control, retrieves source evidence, validates output structure and citations, and repairs or declines responses when required. Assessment grades against stored keys; only graded answers update mastery. Advisory judges and human ratings are evaluated separately from operational control.

## Revision and regression

Frozen parent: `9d44109`. v1.1 fixes: `37e68d8`. The fixes reject sessions owned by another learner, prevent duplicate grading/mastery events after an interrupted result save, and require a non-empty code asset for explicit code requests. The original case contract and runner are preserved in the source project; this release applies only the documented publication redactions and formatting normalization to its copied files.

The unchanged-source v1.1 run passed **35/35 integration cases, 282/282 assertions**, and 10/10 additional regressions. See `reports/V1_1_REGRESSION_REPORT.md` and saved accepted results. The release-copy validation is reported separately in `reports/RELEASE_VALIDATION.json`. Tests use synthetic fixtures; they do not establish factual correctness, learning effectiveness, or production behavior under multiple workers.

## Source passages and rebuilding

The SWEBOK source corpus is not distributed. Passage fields contain `{chunk_id, section, page, sha256}` references. Source fragments embedded within generated responses or prompt traces use `[PASSAGE:sha256]` markers linked to the same registry. Required concept labels and section metadata remain available.

`scripts/rebuild_passages.py` restores text only from authorized local inputs and writes to a **new directory outside this release**. It never downloads a corpus, calls a model, or guesses missing text.

```powershell
python -B scripts/rebuild_passages.py --chunks authorized_chunks.jsonl --passage-map authorized_passages.jsonl --check-only
python -B scripts/rebuild_passages.py --chunks authorized_chunks.jsonl --passage-map authorized_passages.jsonl --output ../GraphSE-Learn-restored
```

The local map is JSONL containing `sha256` and `text`. Exact locators reconstruct matching source substrings directly from matching chunks. Normalized, rejected, defective, and differently formatted fragments may require the exact local mapping. Every restored string must match its recorded hash. Missing mappings cause an explicit failure before any output is written. Do not publish authorized maps or restored text.

This public bundle reproduces saved-result arithmetic without source passages. Corpus-dependent extraction, provenance replay, fresh retrieval/model generation, and semantic review require authorized inputs and their original environment. Source digest manifests refer to pre-redaction evidence; `reports/RELEASE_SOURCE_MANIFEST.json` records the transformed-copy hashes rather than pretending they are unchanged originals.

## Contents

| Path | Contents |
|---|---|
| `agents/`, `api/`, `auth/`, `learner_model/`, `retrieval/`, `ingestion/`, `assessment/`, `web/` | v1.1 implementation, provider interfaces, agent prompts, schemas, and interface source |
| `graph/`, `schemas/` | Knowledge schema, extraction output schema, statically exported agent schemas, and reference schema |
| `data/` | Redacted KG records, topology, 300 seeded defect records, 100 controls, reference registry, and metadata-only cost ledger |
| `eval/retrieval_testset/artifacts/v2_a10_pilot/` | Saved queries, rankings, configuration and results (24 in-scope queries; 3 out-of-scope records retained separately) |
| `eval/system_validation/a4_tutor/` | Tutor prompts, responses, saved judge outputs, and anonymized ratings |
| `assessment/ecd_research/` | Direct/ECD item exports, review context, answer keys and anonymized ratings |
| `eval/bkt_threshold_study/`, `scripts/bkt_threshold_study.py` | Simulation outputs, seed and BKT comparison script |
| `eval/system_validation/integration_v1/`, `revision_v11/` | Frozen 35-case contract/runner, accepted summaries and additional regressions |
| `reports/` | Filtering funnel, cost/latency, Appendix A, lenient retrieval, manifests and scan/validation results |
| `tools/` | Offline analysis and release preparation utilities |
| `GITHUB_PLAN.md` | Proposed publication commands, not executed |

No live learner database, participant configuration, reviewer identity, audit workbook/key, credential, deployment address, private bundle or embedding cache is included. Human rating IDs are pseudonyms; synthetic test accounts are fixtures, not student data. Raw expert comments are retained only after the same text/contact redaction rules.

## Offline verification

Use the recorded environment (`requirements-evaluation.txt`); packages were not installed or upgraded while preparing this release.

```powershell
python -B tools/revision_analysis.py --source . --out _build/recomputed
python -B -c "import platform; platform.platform(); platform.win32_ver(); import runpy; runpy.run_path('eval/system_validation/integration_v1/run.py',run_name='__main__')"
python -B eval/system_validation/revision_v11/regression.py
python -B scripts/scan_release.py --chunks authorized_chunks.jsonl --output reports/SCAN_RESULTS.json
```

The analysis operates on saved rankings and logs; it makes no model calls. Corpus-dependent evaluations must be run from an authorized rebuilt copy. Provider-integrated components may incur costs if deliberately invoked; none was invoked in preparing this release.

## Research interpretation

The 85 accepted semantic graph edges include 21 later topic-level approval rows before endpoint and duplicate checks; they are not solely a filtered subset of the first 402 proposals. The 390 held candidates were not human-validated or loaded. The one-hop retrieval analysis is a post-hoc sensitivity analysis, with semantic-only and semantic-plus-structural adjacency reported separately. Structural proximity is not semantic equivalence. Cost figures are saved estimates rather than provider invoices; unrecorded latency remains missing.

## License

MIT License. Copyright (c) 2026 Bushra Salama Aljohani, Abdulaziz A. Alhubaishy, and Abdulmajeed Aljuhani. Third-party source text is excluded.
