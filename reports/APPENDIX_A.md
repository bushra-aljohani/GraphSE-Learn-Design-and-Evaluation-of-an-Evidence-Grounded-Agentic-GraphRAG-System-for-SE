# Appendix A — reproducibility configuration

All values come from saved logs/manifests or source defaults; no current-provider lookup or new model call is used.

- Embeddings: `text-embedding-3-small`, 1,536 dimensions. Per-vector original model provenance is not stored.
- Extraction: logged `gpt-4o-2024-08-06`; strict JSON schema; temperature omitted, therefore not explicitly pinned.
- Original Evidence Judge: logged `deepseek-chat`; JSON object; temperature omitted. This alias must not be retrospectively renamed to the panel model.
- T2 DeepSeek Flash: requested `deepseek-flash`; the saved contract documents revision `DeepSeek-V4.1-Flash-1017`; temperature 0 and thinking disabled. This documented revision is not a guarantee of an immutable provider snapshot.
- T2 Gemini: `google/gemini-2.5-flash`, Google AI Studio pinned, temperature 0, reasoning disabled. Claude: `anthropic/claude-haiku-5.5`, Anthropic pinned, temperature omitted (`null`), reasoning disabled. Provider fallback disabled by the runner.
- Tutor T1: `gpt-4o-2024-08-06`; temperature 0.1 initially, 0 on repairs; JSON object; at most three attempts; no-evidence branch makes no model call. Initial lesson agent uses a separately defined `LESSON_TEMPERATURE`; see prompt inventory and code.
- Graph retriever defaults: top-k seeds 3, minimum score 0.40, 2 hops, maximum selected nodes 30, neighbor relevance threshold 0.40; semantic weight 1.0, structural weight 0.6, hop decay 0.7. Score = cosine relevance × best incident edge weight × decay^hop. These are seed/expansion settings, distinct from reporting Recall@5.
- Research RRF: top 20 from each component, fusion constant 10, fixed before the final 24-query test.
- MCQ generation: `gpt-4o-2024-08-06`, temperature 0.2; v4 item judge requested `deepseek-flash`, temperature 0, thinking disabled. Direct and ECD settings are separate ProviderCall definitions.
- BKT simulation seed: 20261019; 10,000 simulated learners per scenario, 30 opportunities. Integration suite seed: 20261028.

See APPENDIX_A.json for exact saved component settings and source references; PROMPT_SCHEMA_PATHS.csv lists every identified prompt/schema path, symbol and source line. Prompts are embedded in the listed Python files; they are not falsely described as separate external prompt files.
