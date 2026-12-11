"""Read-only adapters; hybrid is called with exactly its unmodified defaults."""
import math
import numpy as np
from .core import SYSTEMS, normalized

def checked_ranking(rows):
    rows = [(str(cid), float(score)) for cid, score in rows]
    if len({c for c, _ in rows}) != len(rows) or any((not math.isfinite(s) for _, s in rows)):
        raise ValueError('Duplicate document or nonfinite retrieval score')
    return rows

def pool_union(runs, top_k=10):
    if set(runs) != set(SYSTEMS):
        raise ValueError('Pooling requires all three complete systems')
    return sorted({cid for rows in runs.values() for cid, _ in checked_ranking(rows)[:top_k]})

class BM25:
    """No native abstention. Keep zero/negative scores; never invent a threshold."""

    def __init__(self, documents):
        from rank_bm25 import BM25Okapi
        self.ids = sorted(documents)
        texts = [' '.join([documents[c]['name'], documents[c].get('text') or '', documents[c]['provenance_text']]) for c in self.ids]
        self.index = BM25Okapi([normalized(t).split() for t in texts])

    def rank(self, query):
        scores = self.index.get_scores(normalized(query).split())
        return sorted(zip(self.ids, map(float, scores)), key=lambda x: (-x[1], x[0]))

def engine_rankings(engine, query, bm25):
    """Engine must be an injected mock now, or an approved instrumented instance later.

    Embedding-only calls the existing Stage-1 implementation with full corpus k,
    preserving its 0.40 filter and tie behavior. This naive adapter makes a second
    query-embedding request; budget the two requests rather than hide one.
    """
    if set(engine.node_ids) != set(bm25.ids):
        raise ValueError('Engine embedding corpus differs from frozen BM25 corpus')
    trace = engine.retrieve(query)
    stage = trace['stages']['stage3_selection']
    hybrid = [(cid, stage['node_scores'][cid]['score']) for cid in stage['selected_node_ids']]
    vector = engine._embed_query(query)
    matrix = engine.embedding_matrix
    sims = matrix / (np.linalg.norm(matrix, axis=1, keepdims=True) + 1e-09) @ (vector / (np.linalg.norm(vector) + 1e-09))
    stage1 = engine._stage1_entity_linking(sims, top_k=len(engine.node_ids), min_score=0.4)
    embedding = [(c['id'], c['score']) for c in stage1['matched_concepts']]
    return (dict(hybrid=checked_ranking(hybrid), embedding=checked_ranking(embedding), bm25=bm25.rank(query)), trace)
