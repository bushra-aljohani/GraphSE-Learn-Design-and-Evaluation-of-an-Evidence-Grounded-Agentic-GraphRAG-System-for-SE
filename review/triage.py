"""
PHASE 4c - triage. Reads data/validation_queue.jsonl (390 items as of this
writing - NEVER modified by anything in this module; the file stays the
one append-only expert-review inbox every phase has written to) and splits
it into two review queues, each prioritized.

queue_verify: items that HAVE a source_text_span (text-supported relations
    the routing table sent here anyway, e.g. prerequisite_of/contrasts_with
    - see ingestion/route_items.py - because the RELATION TYPE is always
    high-epistemic-risk regardless of how well-grounded the span is).
    Reviewer's job: does this span really support the claim.
queue_judge: INFERRED_CANDIDATE items with no span, only a `rationale`
    field (data/expert_queue_seed_report.md's proposals) - the LLM's own
    reasoning when it proposed the pair, no verbatim text to check against.
    Reviewer's job: does this claim plausibly hold, by domain judgment.

The split is on `bool(item.get("source_text_span"))`, not on `_pass` or
`support_status` - checked directly against the data: every one of the 390
items has exactly one of {source_text_span, rationale}, never both, never
neither.

RANKING (documented explicitly, not left implicit):
  1. type priority: contrasts_with, then prerequisite_of, then everything
     else (assessed_by) - per the Phase 4c spec.
  2. endpoint centrality: sum of both endpoints' total edge degree already
     in Neo4j (RELATED_TO/IMPROVES/CO_LOCATED/SEQUENCE_PRECEDES) - a proxy
     for "how connected/foundational is this concept already", so getting
     a well-connected concept's relations right first has more downstream
     value.
  3. section depth ("pilot-core first"): fewer numeric segments in the
     relation's originating section (e.g. "1" or "1.2" vs "3.1.2") ranks
     higher - shallower sections are the KA's Fundamentals/Principles
     material, deeper ones are enumerated technique lists.

item_id is the item's 0-based line number in validation_queue.jsonl
(f"VQ{idx:04d}") - stable as long as the file is only ever appended to,
which is the same invariant every other phase already relies on.
"""
from __future__ import annotations
import json
import os
import re
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / '.env')
VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
TYPE_PRIORITY = {'contrasts_with': 0, 'prerequisite_of': 1}
DEFAULT_TYPE_PRIORITY = 2
_SECTION_NUM_RE = re.compile('(\\d+(?:\\.\\d+)*)')

def _section_depth(item: dict) -> int:
    """Fewer numeric segments = shallower/more foundational section."""
    ref = item.get('source_chunk_id') or item.get('basis_leaf_id') or ''
    m = _SECTION_NUM_RE.search(ref)
    if not m:
        return 99
    return m.group(1).count('.') + 1

def _load_items() -> list[dict]:
    items = []
    for idx, line in enumerate(VALIDATION_QUEUE.read_text(encoding='utf-8').splitlines()):
        if not line.strip():
            continue
        item = json.loads(line)
        item['item_id'] = f'VQ{idx:04d}'
        item['_line_index'] = idx
        items.append(item)
    return items

def _endpoint_degrees(item_ids: set[str], driver) -> dict[str, int]:
    if not item_ids:
        return {}
    with driver.session() as session:
        rows = session.run('\n            MATCH (n) WHERE n.id IN $ids\n            OPTIONAL MATCH (n)-[r:RELATED_TO|IMPROVES|CO_LOCATED|SEQUENCE_PRECEDES]-()\n            RETURN n.id AS id, count(r) AS degree\n            ', ids=list(item_ids)).data()
    return {r['id']: r['degree'] for r in rows}

def _get_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.environ['NEO4J_URI'], auth=(os.environ['NEO4J_USER'], os.environ['NEO4J_PASSWORD']))

def load_and_prioritize(driver=None) -> dict:
    """Returns {"queue_verify": [...], "queue_judge": [...]}, each item
    carrying item_id, centrality, section_depth, batch_key (for batch
    mode - see review/README or api/main.py's /admin/review/batch), and
    the original fields untouched."""
    items = _load_items()
    verify = [i for i in items if i.get('source_text_span')]
    judge = [i for i in items if not i.get('source_text_span')]
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        all_endpoint_ids = set()
        for it in items:
            for key in ('from_canonical_id', 'to_canonical_id'):
                if it.get(key):
                    all_endpoint_ids.add(it[key])
        degrees = _endpoint_degrees(all_endpoint_ids, driver)
    finally:
        if own_driver:
            driver.close()

    def enrich(it: dict) -> dict:
        centrality = degrees.get(it.get('from_canonical_id'), 0) + degrees.get(it.get('to_canonical_id'), 0)
        it['centrality'] = centrality
        it['section_depth'] = _section_depth(it)
        it['batch_key'] = f"{it.get('type')}::{it.get('from_canonical_id')}"
        return it
    verify = [enrich(it) for it in verify]
    judge = [enrich(it) for it in judge]

    def sort_key(it: dict):
        return (TYPE_PRIORITY.get(it.get('type'), DEFAULT_TYPE_PRIORITY), -it['centrality'], it['section_depth'])
    verify.sort(key=sort_key)
    judge.sort(key=sort_key)
    return {'queue_verify': verify, 'queue_judge': judge}
