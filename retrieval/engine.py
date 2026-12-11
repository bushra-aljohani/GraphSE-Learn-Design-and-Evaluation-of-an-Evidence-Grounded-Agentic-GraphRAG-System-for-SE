"""
PHASE 3a - Query-trace retrieval engine. retrieve(query) runs the hybrid
vector+graph pipeline against the CURRENT pilot Neo4j graph (514 Layer-B
domain nodes; RELATED_TO/IMPROVES text-supported edges + CO_LOCATED/
SEQUENCE_PRECEDES structural edges - see PROJECT_STATUS.md Phase 2/2b/2c)
and returns a STRUCTURED TRACE of every stage, not just a final answer -
this is the transparency/debug view for api/main.py and web/.

No expert-review dependency: reads directly from what's already loaded in
Neo4j. No mastery/BKT model exists yet (Phase 4) - stage3 leaves a
mastery_gate hook, hardcoded to "unseen" for every node.

Usage (standalone):
    python -c "from retrieval.engine import RetrievalEngine; import json;
               e = RetrievalEngine(); print(json.dumps(e.retrieve('coupling'), indent=2))"
"""
from __future__ import annotations
import os
from pathlib import Path
import numpy as np
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(REPO_ROOT / '.env')
DOMAIN_LABELS = ['Concept', 'Definition', 'Principle', 'Technique', 'Artifact']
TEXT_SUPPORTED_REL_TYPES = ['RELATED_TO', 'IMPROVES']
STRUCTURAL_REL_TYPES = ['CO_LOCATED', 'SEQUENCE_PRECEDES']
ALL_REL_TYPES = TEXT_SUPPORTED_REL_TYPES + STRUCTURAL_REL_TYPES
DEFAULT_RELEVANCE_THRESHOLD = 0.4
DEFAULT_STRUCTURAL_WEIGHT = 0.6
DEFAULT_HOP_DECAY = 0.7
PROVENANCE_BY_TYPE = {'RELATED_TO': 'text-supported', 'IMPROVES': 'text-supported', 'CO_LOCATED': 'structural', 'SEQUENCE_PRECEDES': 'structural'}

def cosine_sim(query_vec: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    q = query_vec / (np.linalg.norm(query_vec) + 1e-09)
    m = matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-09)
    return m @ q

class RetrievalEngine:

    def __init__(self):
        from neo4j import GraphDatabase
        from openai import OpenAI
        uri = os.environ.get('NEO4J_URI')
        user = os.environ.get('NEO4J_USER')
        password = os.environ.get('NEO4J_PASSWORD')
        if not all([uri, user, password]):
            raise RuntimeError('NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD must be set (see .env.example).')
        self.driver = GraphDatabase.driver(uri, auth=(user, password))
        api_key = os.environ.get('OPENAI_API_KEY', '').strip()
        if not api_key:
            raise RuntimeError('OPENAI_API_KEY is not set - required to embed the query.')
        self.openai = OpenAI(api_key=api_key)
        self.embed_model = os.environ.get('EMBEDDING_MODEL', 'text-embedding-3-small')
        self._load_node_embeddings()

    def _load_node_embeddings(self):
        """Cache {id, name, labels, embedding} for every domain node at
        startup - 514 nodes is trivial to hold in memory, avoids relying on
        Neo4j's native vector index (which is only declared on :Concept)
        and keeps cosine similarity a simple, inspectable numpy operation."""
        label_filter = ' OR '.join((f'c:{l}' for l in DOMAIN_LABELS))
        with self.driver.session() as session:
            rows = session.run(f'\n                MATCH (c) WHERE ({label_filter}) AND c.embedding IS NOT NULL\n                RETURN c.id AS id, c.name AS name, labels(c) AS labels, c.embedding AS embedding\n                ').data()
        if not rows:
            raise RuntimeError('No domain nodes with embeddings found in Neo4j - run scripts/load_layer_b.py (it embeds every Concept/Definition/Principle/Technique/Artifact node).')
        self.node_ids = [r['id'] for r in rows]
        self.node_names = [r['name'] for r in rows]
        self.node_labels = [r['labels'] for r in rows]
        self.embedding_matrix = np.array([r['embedding'] for r in rows], dtype=np.float32)
        self.node_index_by_id = {nid: i for i, nid in enumerate(self.node_ids)}

    def close(self):
        self.driver.close()

    def citations_for_node(self, node_id: str) -> list[dict]:
        """Return provenance for an already-selected graph node.

        Assessment code knows the exact concept id, so routing that lookup
        through semantic entity linking can accidentally select a neighbour
        and discard the requested concept's evidence. Keep semantic retrieval
        for open-ended queries; use this exact lookup for grounded item writing.
        """
        return self._stage5_citations([node_id])['citations']

    def _embed_query(self, query: str) -> np.ndarray:
        resp = self.openai.embeddings.create(model=self.embed_model, input=[query])
        return np.array(resp.data[0].embedding, dtype=np.float32)

    def retrieve(self, query: str, top_k: int=3, min_score: float=0.4, max_hops: int=2, max_nodes: int=30, relevance_threshold: float=DEFAULT_RELEVANCE_THRESHOLD, structural_weight: float=DEFAULT_STRUCTURAL_WEIGHT, hop_decay: float=DEFAULT_HOP_DECAY) -> dict:
        query_vec = self._embed_query(query)
        sims = cosine_sim(query_vec, self.embedding_matrix)
        stage1 = self._stage1_entity_linking(sims, top_k, min_score)
        matched_ids = [m['id'] for m in stage1['matched_concepts']]
        if not matched_ids:
            return {'query': query, 'stages': {'stage1_entity_linking': stage1, 'stage2_traversal': {'edges': [], 'note': 'no entities matched - traversal skipped'}, 'stage3_selection': {'selected_node_ids': [], 'note': 'no entities matched - selection skipped'}, 'stage4_evidence': {'evidence': [], 'note': 'no entities matched - evidence skipped'}, 'stage5_citations': {'citations': [], 'note': 'no entities matched - citations skipped'}}, 'subgraph': {'nodes': [], 'edges': []}, 'citations': []}
        stage2 = self._stage2_traversal(matched_ids, max_hops)
        stage3 = self._stage3_selection(matched_ids, stage2, max_nodes, sims, relevance_threshold, structural_weight, hop_decay)
        stage4 = self._stage4_evidence(stage3['selected_node_ids'])
        stage5 = self._stage5_citations(stage3['selected_node_ids'])
        subgraph_nodes = self._build_subgraph_nodes(stage3['selected_node_ids'], stage4)
        subgraph_edges = [{'src': e['from'], 'dst': e['to'], 'type': e['type'], 'provenance': e['provenance']} for e in stage2['edges'] if e['from'] in stage3['selected_node_ids'] and e['to'] in stage3['selected_node_ids']]
        return {'query': query, 'stages': {'stage1_entity_linking': stage1, 'stage2_traversal': stage2, 'stage3_selection': stage3, 'stage4_evidence': stage4, 'stage5_citations': stage5}, 'subgraph': {'nodes': subgraph_nodes, 'edges': subgraph_edges}, 'citations': stage5['citations']}

    def _stage1_entity_linking(self, sims: np.ndarray, top_k: int, min_score: float) -> dict:
        order = np.argsort(-sims)[:top_k]
        matched = []
        for i in order:
            score = float(sims[i])
            if score < min_score:
                continue
            matched.append({'id': self.node_ids[i], 'name': self.node_names[i], 'labels': self.node_labels[i], 'score': round(score, 4)})
        return {'embedding_model': self.embed_model, 'top_k': top_k, 'min_score': min_score, 'matched_concepts': matched}

    def _stage2_traversal(self, seed_ids: list[str], max_hops: int) -> dict:
        rel_pattern = '|'.join(ALL_REL_TYPES)
        with self.driver.session() as session:
            rows = session.run(f'\n                MATCH (seed) WHERE seed.id IN $seed_ids\n                MATCH path = (seed)-[:{rel_pattern}*1..{max_hops}]-(other)\n                UNWIND relationships(path) AS r\n                WITH DISTINCT startNode(r) AS a, endNode(r) AS b, type(r) AS rel_type\n                RETURN a.id AS from_id, b.id AS to_id, rel_type\n                ', seed_ids=seed_ids).data()
        edges = []
        seen = set()
        for row in rows:
            key = (row['from_id'], row['to_id'], row['rel_type'])
            if key in seen:
                continue
            seen.add(key)
            edges.append({'from': row['from_id'], 'to': row['to_id'], 'type': row['rel_type'], 'provenance': PROVENANCE_BY_TYPE.get(row['rel_type'], 'unknown')})
        touched_ids = sorted({e['from'] for e in edges} | {e['to'] for e in edges} | set(seed_ids))
        return {'max_hops': max_hops, 'edges': edges, 'touched_node_ids': touched_ids}

    def _stage3_selection(self, seed_ids: list[str], stage2: dict, max_nodes: int, sims: np.ndarray, relevance_threshold: float, structural_weight: float, hop_decay: float) -> dict:
        """TRAVERSAL-RELEVANCE FIX (see eval/retrieval_report_v3.md for the
        before/after measurement). 1-2 hop expansion runs mostly over
        CO_LOCATED/SEQUENCE_PRECEDES edges (structural = "same section",
        not "the text relates these"), which was pulling same-section but
        off-topic concepts into results. Three combined levers, applied to
        every touched node (not just seeds):

        1. query_relevance = cosine(node_embedding, query_embedding), reused
           from the same `sims` array stage1 already computed. Any node
           below relevance_threshold is DROPPED outright regardless of hop
           distance or edge type - this is the main fix, since a same-
           section node that isn't actually about the query gets pruned
           here rather than diluting the result set.
        2. edge_weight: a node gets the weight of the BEST (highest-weight)
           edge touching it in the traversal - text-supported edges
           (RELATED_TO/IMPROVES) weight 1.0, structural edges weight
           structural_weight (<1.0 by default). Computed per-node from the
           whole touched edge set, not a single BFS parent edge, so it
           doesn't depend on traversal/discovery order. Seeds (hop 0) are
           the match itself, not reached via any edge, so they always get
           1.0.
        3. hop_decay: final score multiplies in hop_decay**hop, so hop-2
           nodes score lower than equally-relevant hop-1 nodes.

        final_score = query_relevance * edge_weight * hop_decay**hop.
        Nodes are ranked by that score (ties broken by degree) and trimmed
        to max_nodes. mastery_gate is a placeholder hook - Phase 4's BKT
        model will replace the hardcoded "unseen" with a real per-student
        mastery state; nothing here is filtered by mastery yet.
        """
        degree = {}
        for e in stage2['edges']:
            degree[e['from']] = degree.get(e['from'], 0) + 1
            degree[e['to']] = degree.get(e['to'], 0) + 1
        hop = {sid: 0 for sid in seed_ids}
        frontier = list(seed_ids)
        adjacency: dict[str, set[str]] = {}
        for e in stage2['edges']:
            adjacency.setdefault(e['from'], set()).add(e['to'])
            adjacency.setdefault(e['to'], set()).add(e['from'])
        while frontier:
            nxt = []
            for node_id in frontier:
                for neighbor in adjacency.get(node_id, ()):
                    if neighbor not in hop:
                        hop[neighbor] = hop[node_id] + 1
                        nxt.append(neighbor)
            frontier = nxt
        best_edge_weight: dict[str, float] = {}
        for e in stage2['edges']:
            w = 1.0 if e['type'] in TEXT_SUPPORTED_REL_TYPES else structural_weight
            for nid in (e['from'], e['to']):
                best_edge_weight[nid] = max(best_edge_weight.get(nid, 0.0), w)

        def query_relevance(nid: str) -> float:
            idx = self.node_index_by_id.get(nid)
            return float(sims[idx]) if idx is not None else 0.0

        def edge_weight(nid: str) -> float:
            if hop.get(nid) == 0:
                return 1.0
            return best_edge_weight.get(nid, structural_weight)
        scored = []
        for nid in stage2['touched_node_ids']:
            h = hop.get(nid, 99)
            rel = query_relevance(nid)
            if h != 0 and rel < relevance_threshold:
                continue
            score = rel * edge_weight(nid) * hop_decay ** h
            scored.append((nid, score, rel, edge_weight(nid), h))
        scored.sort(key=lambda t: (-t[1], -degree.get(t[0], 0)))
        selected = [nid for nid, *_ in scored[:max_nodes]]
        mastery_gate = {nid: 'unseen' for nid in selected}
        return {'ranking': 'query_relevance_filtered_then_edge_weight_hop_decay_score', 'relevance_threshold': relevance_threshold, 'structural_weight': structural_weight, 'hop_decay': hop_decay, 'max_nodes': max_nodes, 'selected_node_ids': selected, 'node_scores': {nid: {'score': round(score, 4), 'query_relevance': round(rel, 4), 'edge_weight': ew, 'hop': h} for nid, score, rel, ew, h in scored[:max_nodes]}, 'mastery_gate': mastery_gate, 'touched_before_relevance_filter': len(stage2['touched_node_ids']), 'pruned_by_relevance_filter': len(stage2['touched_node_ids']) - len(scored), 'trimmed_count': max(0, len(scored) - len(selected))}

    def _stage4_evidence(self, node_ids: list[str]) -> dict:
        with self.driver.session() as session:
            rows = session.run('\n                MATCH (n) WHERE n.id IN $ids\n                OPTIONAL MATCH (n)-[:HAS_PROVENANCE]->(prov:Provenance)\n                RETURN n.id AS node_id, n.name AS name,\n                       collect({page: prov.page, source_text_span: prov.source_text_span,\n                                support_status: prov.support_status, confidence: prov.confidence}) AS spans\n                ', ids=node_ids).data()
        evidence = [{'node_id': r['node_id'], 'name': r['name'], 'spans': [s for s in r['spans'] if s['page'] is not None]} for r in rows]
        return {'evidence': evidence}

    def _stage5_citations(self, node_ids: list[str]) -> dict:
        with self.driver.session() as session:
            rows = session.run('\n                MATCH (n) WHERE n.id IN $ids\n                MATCH (n)-[:HAS_PROVENANCE]->(prov:Provenance)-[:FROM_NODE]->(layerA)\n                WHERE layerA:Topic OR layerA:Subtopic\n                RETURN n.id AS node_id, n.name AS name, layerA.ka_id AS ka_id,\n                       layerA.breadcrumb AS breadcrumb, layerA.number AS section_number,\n                       layerA.name AS section_title, prov.page AS page, prov.source_text_span AS source_text_span\n                ORDER BY n.name, prov.page, layerA.id\n                ', ids=node_ids).data()
        citations = []
        for r in rows:
            citations.append({'node_id': r['node_id'], 'concept': r['name'], 'ka': r['ka_id'], 'section': r['breadcrumb'], 'section_number': r['section_number'], 'section_title': r['section_title'], 'page': r['page'], 'source_text_span': r['source_text_span'], 'source_ref': f"SWEBOK v4 · {r['ka_id']} · Sec {r['section_number']} {r['section_title']} · p.{r['page']}"})
        return {'citations': citations}

    def _build_subgraph_nodes(self, node_ids: list[str], stage4: dict) -> list[dict]:
        evidence_by_id = {e['node_id']: e for e in stage4['evidence']}
        with self.driver.session() as session:
            rows = session.run('MATCH (n) WHERE n.id IN $ids RETURN n.id AS id, n.name AS name, labels(n) AS labels', ids=node_ids).data()
        nodes = []
        for r in rows:
            spans = evidence_by_id.get(r['id'], {}).get('spans', [])
            page = spans[0]['page'] if spans else None
            nodes.append({'id': r['id'], 'label': r['name'], 'type': r['labels'], 'page': page, 'mastery': 'unseen'})
        return nodes
