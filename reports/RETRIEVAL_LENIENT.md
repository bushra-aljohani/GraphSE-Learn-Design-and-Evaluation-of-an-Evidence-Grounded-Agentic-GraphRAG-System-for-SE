# Saved-ranking lenient retrieval sensitivity analysis

Post-hoc; no reranking or model calls. Relevance is gold plus undirected one-hop concept neighbors. Recall@5 below is any-hit coverage, extending the paper's single-target measure. Expanded-set recall is separately available in the CSV. Any-edge expansion is a lenient navigation criterion, not proof of semantic equivalence.

| Variant | Method | n | Hits@5 | Recall@5 | MRR |
|---|---|---:|---:|---:|---:|
| strict | hybrid | 24 | 12 | 0.500000 | 0.317729 |
| strict | embedding | 24 | 13 | 0.541667 | 0.350246 |
| strict | bm25 | 24 | 14 | 0.583333 | 0.582745 |
| strict | rrf | 24 | 21 | 0.875000 | 0.596402 |
| semantic_1hop | hybrid | 24 | 12 | 0.500000 | 0.317729 |
| semantic_1hop | embedding | 24 | 13 | 0.541667 | 0.350246 |
| semantic_1hop | bm25 | 24 | 14 | 0.583333 | 0.582745 |
| semantic_1hop | rrf | 24 | 21 | 0.875000 | 0.596402 |
| any_1hop | hybrid | 24 | 15 | 0.625000 | 0.353840 |
| any_1hop | embedding | 24 | 16 | 0.666667 | 0.383591 |
| any_1hop | bm25 | 24 | 15 | 0.625000 | 0.594151 |
| any_1hop | rrf | 24 | 21 | 0.875000 | 0.603241 |

Sources and conventions: RETRIEVAL_LENIENT.json. Per-query values: RETRIEVAL_LENIENT_PER_QUERY.csv. Graph-only method is stored as hybrid; RRF is the separate lexical-semantic fusion method.
