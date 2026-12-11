# Item 1 — filtering and routing audit

Computed from the frozen local JSONL files; no graph writes or model calls. `kg_input_manifest.json` exactly matches the saved A1 input manifest. `kg_audit_recomputed.json`, `FILTERING_FUNNEL.csv`, and `KG_RELATION_LINEAGE.json` are the generated evidence. Counts describe the reproducible local graph build, not a newly queried live Neo4j snapshot.

## Relation proposals and additions

The final 85 edges are **not solely a filtered subset of the original 402**: a later topic-level extraction pass contributed 21 approval rows. This addition must appear in the manuscript funnel.

| Stage | Remaining | Removed / other outcome |
|---|---:|---|
| Initial recorded relation proposals | 402 | — |
| Schema-conformant | 402 | 0 schema failures |
| Source span and page valid | 299 | 103 non-verbatim spans |
| Endpoint names resolve among provenance-passed node proposals | 266 | 33 endpoint-name failures |
| Canonical snapshot | 265 | One recovered relation is absent from this earlier snapshot |
| Canonical snapshot plus recovered relation | 266 | The recovered Boundary Value Analysis → robustness testing record is present in gate/judge files |
| Evidence Judge passes | 115 | 151 rejected by the automated judge |
| Permitted EXPLICIT types (`related_to`, `improves`) | 105 | 10 higher-risk relations held, not loaded |
| Plus topic-level additions | 126 | +21 rows (20 related_to, 1 improves) |
| Endpoints resolve in final 516-node approval set | 87 | 39 rows have at least one absent endpoint ID |
| Unique loader MERGE keys | **85** | 2 duplicate keys across initial/topic rows |

All 265 canonical-snapshot relations resolve against the 718-node canonical set; all 115 judge-passed relations also resolve there. The later loss of 39 rows is measured against the **final accepted 516-node set**, after judging, routing and cross-type merging, and is a separate endpoint check. No rows were silently repaired for this report.

The 105 initial approved rows produce 66 loadable keys. The topic pass contributes 21 loadable keys, two overlapping those initial keys: **66 + 21 − 2 = 85**. If each graph edge is assigned to its last approval row, the lineage ledger contains 64 initial-origin edges and 21 topic-origin edges. Final types: **80 RELATED_TO and 5 IMPROVES**. A MERGE key includes type, canonical endpoints, page and source span; it is not merely an endpoint pair.

Sources: `E:/GraphSE-Learn/data/extracted_raw.jsonl`, `gate_passed.jsonl`, `gate_rejected.jsonl`, `canonical_relations.jsonl`, `judge_passed.jsonl`, `judge_rejected.jsonl`, and `approved_for_neo4j.jsonl`; `ingestion/route_items.py:59` and `:105`; `ingestion/extract_topic_relations.py:234–289`; `data/topic_relations_report.md` (topic additions); `data/gate_recovery_report.md` (recovered relation). Endpoint/key definitions: `eval/system_validation/a1_knowledge_integrity/audit_a1.py:148` and `:282–303`. Exact per-edge source lines are in the public lineage artifact.

## Concept proposals

| Stage | Remaining | Removed / merged |
|---|---:|---|
| Raw concept/node proposals | 857 | — |
| Schema-conformant | 857 | 0 |
| Source span and page valid | 781 | 74 span failures + 2 page failures |
| Within-type canonical nodes | 718 | 63 merges, retaining all 781 provenance records |
| Nodes with at least one judge-passed span | 553 | 165 nodes lose every span |
| Final accepted nodes after cross-type merging/recovery | **516** | Net reduction of 37 |

The judge evaluated **781 node-span claims**, accepting 584 and rejecting 197; these are span verdicts, not 781 distinct canonical nodes. The final 516 nodes retain **573 provenance spans**. Cross-type deduplication merges same-name nodes while preserving distinct spans; it is not another semantic rejection stage. The historical dedup report records 551 → 514 nodes (34 groups, reduction 37), and the recovery report adds two recovered Technique nodes, giving 516. The current snapshots already contain those recovered rows: 553 − 37 = 516. Final primary types: 327 Concept, 139 Technique, 27 Artifact, 18 Principle, 5 Definition.

Sources: `data/canonical_nodes.jsonl`, `data/judge_passed.jsonl`, `data/judge_rejected.jsonl`, `data/dedup_report.md:3`, `data/gate_recovery_report.md`, `ingestion/dedup_cross_type_nodes.py:87`, and `kg_audit_recomputed.json` → `canonicalization`, `automated_judge`, `routing`.

## Held relations and human-review boundary

The 390 queue rows are **not 390 rejected proposals from the initial 402**:

- 10 initial-pass higher-risk relations;
- 8 topic-level relations;
- 372 later expert-queue seeds (`_pass=expert_queue_seed`), proposed specifically for review.

The queue contains 16 EXPLICIT and 374 INFERRED_CANDIDATE relations: 252 prerequisite_of, 134 contrasts_with and 4 assessed_by. They were retained separately, **not added to the accepted graph**. The 151 Evidence-Judge rejections are a different population and were not routed as accepted relations.

Reviewer exports contain zero completed expert verdicts. The 42 saved review-result rows are described in `PROJECT_STATUS.md:1628–1636` as simulated workflow traffic, not expert validation; the rows lack a simulation flag. They must not be presented as completed human review. The new workbook is a separate, prospective expert audit; no ratings have been filled in.

Sources: `data/validation_queue.jsonl` (`_pass`, `support_status`); `ingestion/seed_expert_queue.py:142–160`; `data/review_export_reviewer_1.csv`, `data/review_export_reviewer_2.csv`, `data/review_results.jsonl`; `kg_audit_recomputed.json` → `human_review_queue`, `review_evidence`.

## Suggested reviewer-response wording

The recorded initial extraction contained 857 node and 402 relation proposals, all schema-conformant. Provenance checks retained 781 node proposals and 299 relations; endpoint-name checks reduced relations to 266. After within-type canonicalization and recovery, the Evidence Judge retained at least one span for 553 nodes and accepted 115 relations. Cross-type consolidation produced 516 nodes. Restricting initial accepted relations to explicit permitted types yielded 105 rows; 21 later topic-level rows increased the approval file to 126. Of these, 39 had endpoint IDs absent from the final accepted node set and two duplicated loader keys, leaving 85 unique loadable semantic edges. Higher-risk and inferred candidates remained outside the graph pending review; the study did not complete human review of that queue.
