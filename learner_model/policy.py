"""
Deterministic ZPD (Zone of Proximal Development) policy - NOT an LLM. Picks
which concept to teach next, given a student's current BKT mastery and the
graph's structure. See PROJECT_STATUS.md Phase 4 for the two data-source
decisions this module encodes explicitly rather than silently assuming:

PREREQUISITE SIGNAL (proxy, not a claim): real prerequisite_of relations
(252 of them) sit unreviewed in data/validation_queue.jsonl by the
project's own provenance-review rule (STEP 8 routing - never auto-load a
relation without a verbatim span AND judge sign-off AND, for this type,
expert review). Loading them into Neo4j to make this phase's demo easier
would break that rule. Instead, get_prerequisite_ids() uses the already-
loaded, already-validated SEQUENCE_PRECEDES structural edges (reading
order) as a stand-in signal. This is a PROXY for "comes before" pedagogically,
not a claim SWEBOK states a prerequisite relationship - swap this one
function's body for a real PREREQUISITE_OF Cypher query once the queue is
expert-reviewed and loaded; nothing else in this module needs to change.

MISCONCEPTION ROUTING: the routing table has a misconception_about relation
type, but zero were ever extracted for the pilot KAs (checked
data/validation_queue.jsonl - 0 rows). What DOES exist is 134 AI-proposed
contrasts_with pairs (57 within KA05 alone, e.g. Fault <-> Failure, Offline
Testing <-> Online Testing) from the same unreviewed queue. find_contrasting_concept()
uses those as the practical signal for "route a wrong answer to the
concept it's likely being confused with" - read-only, used only to steer
which concept gets taught next, never presented to the student as a SWEBOK
fact and never written into the graph.
"""
from __future__ import annotations
import json
import os
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / '.env')
VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
MASTERY_THRESHOLD = 0.95

def _get_driver():
    from neo4j import GraphDatabase
    return GraphDatabase.driver(os.environ['NEO4J_URI'], auth=(os.environ['NEO4J_USER'], os.environ['NEO4J_PASSWORD']))

def get_ka_concept_ids(ka_id: str, driver=None) -> list[dict]:
    """Every domain node with at least one provenance span from this KA -
    the candidate pool the ZPD policy picks from."""
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        with driver.session() as session:
            rows = session.run('\n                MATCH (n)-[:HAS_PROVENANCE]->(:Provenance)-[:FROM_NODE]->(layerA)\n                WHERE layerA.ka_id = $ka_id\n                RETURN DISTINCT n.id AS id, n.name AS name\n                ORDER BY n.name\n                ', ka_id=ka_id).data()
        return rows
    finally:
        if own_driver:
            driver.close()

def get_prerequisite_ids(concept_id: str, driver=None) -> list[str]:
    """PROXY (see module docstring): SEQUENCE_PRECEDES stand-in for a real
    prerequisite_of edge."""
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        with driver.session() as session:
            rows = session.run('MATCH (pre)-[:SEQUENCE_PRECEDES]->(n {id: $id}) RETURN DISTINCT pre.id AS id', id=concept_id).data()
        return [r['id'] for r in rows]
    finally:
        if own_driver:
            driver.close()

def get_structured_ka(ka_id: str, driver=None) -> dict:
    """The KA's concept pool grouped into its real SWEBOK v4 numbered
    sections (Topic nodes - see graph/schema.cypher), for the student
    Course page's unit-by-unit path view.

    A concept can be cited from more than one section (e.g. a quality
    attribute discussed in both the fundamentals and the evaluation
    section); it is placed under the LOWEST-numbered section it appears
    in only, so the path stays one linear sequence instead of repeating
    the concept. Within a unit, concepts are ordered by a topological
    sort over this KA's SEQUENCE_PRECEDES edges (same reading-order proxy
    get_prerequisite_ids uses - see the module docstring), tie-broken by
    name for determinism; any residual cycle just falls back to name
    order for the concepts still unplaced.
    """
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        candidates = get_ka_concept_ids(ka_id, driver=driver)
        names = {c['id']: c['name'] for c in candidates}
        concept_ids = list(names)
        with driver.session() as session:
            units = session.run('MATCH (t:Topic {ka_id: $ka_id}) RETURN t.number AS number, t.name AS name ORDER BY toInteger(t.number)', ka_id=ka_id).data()
            placements = session.run('\n                MATCH (t:Topic {ka_id: $ka_id})\n                OPTIONAL MATCH (t)-[:HAS_SUBTOPIC*0..4]->(layer)\n                WITH t, collect(DISTINCT layer) + [t] AS layers\n                UNWIND layers AS ln\n                MATCH (n)-[:HAS_PROVENANCE]->(:Provenance)-[:FROM_NODE]->(ln)\n                RETURN DISTINCT n.id AS concept_id, toInteger(t.number) AS unit_number\n                ', ka_id=ka_id).data()
            edges = session.run('MATCH (a)-[:SEQUENCE_PRECEDES]->(b) WHERE a.id IN $ids AND b.id IN $ids RETURN a.id AS from_id, b.id AS to_id', ids=concept_ids).data()
    finally:
        if own_driver:
            driver.close()
    primary_unit: dict[str, int] = {}
    for row in placements:
        cid, unit_number = (row['concept_id'], row['unit_number'])
        if cid not in names:
            continue
        if cid not in primary_unit or unit_number < primary_unit[cid]:
            primary_unit[cid] = unit_number
    predecessors: dict[str, list[str]] = {}
    successors: dict[str, list[str]] = {}
    indegree: dict[str, int] = {cid: 0 for cid in names}
    adjacency: dict[str, list[str]] = {cid: [] for cid in names}
    for edge in edges:
        a, b = (edge['from_id'], edge['to_id'])
        if a not in names or b not in names:
            continue
        predecessors.setdefault(b, []).append(a)
        successors.setdefault(a, []).append(b)
        adjacency[a].append(b)
        indegree[b] += 1
    order: list[str] = []
    ready = sorted([cid for cid, deg in indegree.items() if deg == 0], key=lambda cid: names[cid])
    remaining_indegree = dict(indegree)
    while ready:
        ready.sort(key=lambda cid: names[cid])
        cid = ready.pop(0)
        order.append(cid)
        for nxt in adjacency[cid]:
            remaining_indegree[nxt] -= 1
            if remaining_indegree[nxt] == 0:
                ready.append(nxt)
    for cid in sorted(names, key=lambda c: names[c]):
        if cid not in order:
            order.append(cid)
    rank = {cid: i for i, cid in enumerate(order)}
    grouped: dict[int, list[str]] = {}
    for cid in order:
        unit_number = primary_unit.get(cid)
        if unit_number is None:
            continue
        grouped.setdefault(unit_number, []).append(cid)
    result_units = []
    for unit in units:
        number = int(unit['number'])
        members = sorted(grouped.get(number, []), key=lambda cid: rank[cid])
        result_units.append({'number': unit['number'], 'name': unit['name'], 'concepts': [{'id': cid, 'name': names[cid], 'predecessors': [{'id': p, 'name': names[p]} for p in predecessors.get(cid, []) if p in names], 'successors': [{'id': s, 'name': names[s]} for s in successors.get(cid, []) if s in names]} for cid in members]})
    return {'ka_id': ka_id, 'units': result_units}
_contrast_map_cache: dict[str, str] | None = None

def _load_contrast_map() -> dict[str, str]:
    """{concept_id: contrasting_concept_id}, both directions, built once
    from data/validation_queue.jsonl's contrasts_with proposals (see module
    docstring for why this stands in for misconception_about)."""
    global _contrast_map_cache
    if _contrast_map_cache is not None:
        return _contrast_map_cache
    mapping: dict[str, str] = {}
    if VALIDATION_QUEUE.exists():
        for line in VALIDATION_QUEUE.read_text(encoding='utf-8').splitlines():
            item = json.loads(line)
            if item.get('type') != 'contrasts_with':
                continue
            a, b = (item.get('from_canonical_id'), item.get('to_canonical_id'))
            if a and b:
                mapping.setdefault(a, b)
                mapping.setdefault(b, a)
    _contrast_map_cache = mapping
    return mapping

def find_contrasting_concept(concept_id: str) -> str | None:
    return _load_contrast_map().get(concept_id)

def pick_next_concept(student_id: str, candidates: list[dict], just_answered_concept_id: str | None=None, just_answered_correct: bool | None=None, mastery_threshold: float=MASTERY_THRESHOLD, driver=None) -> dict:
    """The ZPD rule. `candidates` is the KA's concept pool (from
    get_ka_concept_ids). Returns {"concept_id", "name", "reason"} or
    {"concept_id": None, "reason": ...} if nothing is currently eligible.

    1. Misconception override: if the last answer was wrong AND the
       concept it was about has a known contrasting concept, teach that
       contrasting concept next (this turn only - normal ZPD resumes after).
    2. Otherwise: skip anything already mastered. A concept is ZPD-eligible
       if ALL of its prerequisites (SEQUENCE_PRECEDES proxy) are mastered
       (or it has none). Among eligible concepts, pick the one with the
       HIGHEST current mastery that's still below threshold - the one
       closest to being mastered is the actual zone of proximal
       development sweet spot, not an arbitrary or alphabetical pick.
    3. If nothing is eligible (everything mastered, or everything blocked
       on unmet prerequisites), defer: report the blocked concept with the
       fewest unmet prerequisites, rather than silently returning nothing.
    """
    from learner_model.bkt import get_mastery
    if just_answered_correct is False and just_answered_concept_id:
        contrast_id = find_contrasting_concept(just_answered_concept_id)
        if contrast_id:
            match = next((c for c in candidates if c['id'] == contrast_id), None)
            if match:
                return {'concept_id': contrast_id, 'name': match['name'], 'reason': f'misconception route: wrong answer on {just_answered_concept_id} contrasts with this concept'}
    own_driver = driver is None
    driver = driver or _get_driver()
    try:
        mastery = {c['id']: get_mastery(student_id, c['id']) for c in candidates}
        eligible = []
        blocked = []
        for c in candidates:
            cid = c['id']
            if mastery[cid] >= mastery_threshold:
                continue
            prereqs = get_prerequisite_ids(cid, driver=driver)
            unmet = [p for p in prereqs if mastery.get(p, 0.0) < mastery_threshold]
            if unmet:
                blocked.append((c, unmet))
            else:
                eligible.append(c)
        if eligible:
            best = max(eligible, key=lambda c: mastery[c['id']])
            return {'concept_id': best['id'], 'name': best['name'], 'reason': f"ZPD: prerequisites met, mastery={mastery[best['id']]:.2f} (closest to threshold {mastery_threshold})"}
        if blocked:
            c, unmet = min(blocked, key=lambda pair: len(pair[1]))
            return {'concept_id': None, 'name': None, 'reason': f"deferred: all candidates blocked; closest is {c['name']!r} with {len(unmet)} unmet prerequisite(s)"}
        return {'concept_id': None, 'name': None, 'reason': 'all candidate concepts already mastered'}
    finally:
        if own_driver:
            driver.close()
