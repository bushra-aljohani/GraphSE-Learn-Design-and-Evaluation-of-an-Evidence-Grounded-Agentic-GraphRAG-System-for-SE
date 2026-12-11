# Cost and latency from saved logs

Initial, recovery and topic-addition calls are included in extraction/judge totals. MCQ generation includes direct authoring and ECD specification/item calls over 77 concepts per arm (one smoke plus 76 batch concepts). Provider attempts include repairs. Figures are saved estimates, not invoices. No new model calls.

| Component | Calls | Input tokens | Output tokens | USD | Median latency ms |
|---|---:|---:|---:|---:|---:|
| Extraction | 160 | 462936 | 84590 | 2.003242 | not recorded |
| Evidence Judge | 1129 | 195764 | 34131 | 0.090415 | not recorded |
| Tutor evaluation T1 | 126 | 176014 | 25684 | 0.696878 | 2428.55 |
| Judge panel T2 | 288 | 305005 | 55053 | 0.125117 | 1576.791 |
| MCQ generation | 178 | 113986 | 20791 | 0.492878 | 1450.3 |
| Item judge - ECD/judge | 34 | 68110 | 9985 | 0.029375 | 1888.5 |

Total recorded estimate: $3.4379046. Extraction and original Evidence Judge latency was not recorded. T1 latency is the saved attempt elapsed time; MCQ uses provider elapsed time. COST_LATENCY_BREAKDOWN.csv retains per-stage/family totals and exact source paths. T2-family breakdowns are included in the panel total, not added again.
