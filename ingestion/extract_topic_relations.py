"""
PHASE 2b, Task 2 - Topic-level relation pass. Per-leaf/subtopic extraction
(ingestion/extract_concepts.py) cannot link two concepts that appear in
DIFFERENT chunks - each extraction call only sees one leaf's text, so a
concept mentioned in subtopic 1.2 and a related one in 1.4 never get
connected. Result: 551(->514 post-dedup) nodes but only 65 loaded relation
edges, and "coupling" (extracted once, in isolation) has 0 neighbors.

For each Topic in the pilot KAs (19 topics total: 6 KA03 + 5 KA04 + 8 KA05),
this script:
  1. gathers every ALREADY-LOADED (data/approved_for_neo4j.jsonl, post-dedup)
     Concept/Technique/Principle/Definition/Artifact node whose provenance
     traces back to a leaf under that topic
  2. feeds the topic's full text (all its leaves' aligned text, concatenated)
     + the candidate node list to the extractor, asking ONLY for relations
     AMONG those existing nodes (never new nodes) - endpoints are
     enum-constrained to the candidate node ids, so an out-of-list endpoint
     is structurally impossible, not just discouraged by the prompt
  3. runs every proposed relation through the SAME deterministic gate logic
     as ingestion/provenance_gate.py (verbatim span check, reusing its
     normalize() so markdown-decoration tolerance stays consistent) and the
     SAME DeepSeek judge (ingestion/judge_pass.py's judge_one())
  4. routes: related_to/improves -> appended to data/approved_for_neo4j.jsonl
     for the next graph load; prerequisite_of/contrasts_with/assessed_by ->
     appended to data/validation_queue.jsonl (never straight to Neo4j,
     same rule as the original pipeline)

Page numbers are NOT trusted from the model - derived deterministically by
finding which of the topic's own leaves actually contains the matched span
(each leaf carries its own verified page_start/page_end from Step 2).

Logs every call to data/cost_ledger.csv (category "KG Construction",
steps "extract_topic_relations" / "judge_topic_relations").

Usage:
    python ingestion/extract_topic_relations.py
"""
import json
import os
import sys
import unicodedata
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
from eval.cost_ledger import log_run
from ingestion.provenance_gate import normalize
from ingestion.judge_pass import judge_one
STRUCTURE_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
LEAF_ALIGNMENT_JSON = REPO_ROOT / 'data' / 'leaf_alignment.json'
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
APPROVED_JSONL = REPO_ROOT / 'data' / 'approved_for_neo4j.jsonl'
VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
OUT_REPORT = REPO_ROOT / 'data' / 'topic_relations_report.md'
PILOT_KAS = ['KA03', 'KA04', 'KA05']
RELATION_TYPES = ['related_to', 'contrasts_with', 'prerequisite_of', 'improves', 'assessed_by']
RELATION_NEO4J_IF_EXPLICIT = {'related_to', 'improves'}
RELATION_ALWAYS_EXPERT_QUEUE = {'prerequisite_of', 'contrasts_with', 'assessed_by'}
MAX_TOPIC_CHARS = 60000

def collect_leaf_ids(node, out):
    children = node.get('children', [])
    if not children:
        out.append(node['id'])
        return
    for c in children:
        collect_leaf_ids(c, out)

def build_topic_map():
    """Returns {topic_id: {"ka_id", "number", "title", "breadcrumb", "leaf_ids": set, "page_span"}}."""
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    topics = {}
    for ka_id in PILOT_KAS:
        for topic in kas[ka_id]['topics']:
            leaf_ids = []
            collect_leaf_ids(topic, leaf_ids)
            topics[topic['id']] = {'ka_id': ka_id, 'number': topic['number'], 'title': topic['title'], 'breadcrumb': topic['breadcrumb'], 'leaf_ids': set(leaf_ids), 'page_span': tuple(topic['page_span'])}
    return topics

def build_leaf_to_topic(topics: dict) -> dict:
    out = {}
    for topic_id, t in topics.items():
        for leaf_id in t['leaf_ids']:
            out[leaf_id] = topic_id
    return out

def build_response_schema(candidate_ids: list[str]) -> dict:
    item = {'type': 'object', 'properties': {'type': {'type': 'string', 'enum': RELATION_TYPES}, 'from': {'type': 'string', 'enum': candidate_ids}, 'to': {'type': 'string', 'enum': candidate_ids}, 'source_text_span': {'type': 'string'}, 'confidence': {'type': 'number'}}, 'required': ['type', 'from', 'to', 'source_text_span', 'confidence'], 'additionalProperties': False}
    return {'type': 'object', 'properties': {'relations': {'type': 'array', 'items': item}}, 'required': ['relations'], 'additionalProperties': False}
PROMPT_TEMPLATE = 'You are finding relations AMONG an already-verified set of\nSoftware Engineering terms, using their shared SWEBOK v4 topic text as evidence.\nDo NOT propose new terms - only relations between the CANDIDATE TERMS listed below,\nreferenced by their exact id.\n\nRelation types:\n- related_to: general topical relatedness\n- contrasts_with: commonly confused or meaningfully opposed\n- improves: applying the source improves an outcome/quality named in the target\n- prerequisite_of: source must be understood before target\n- assessed_by: source is tested/evaluated by the target\n\nOnly propose a relation if the TOPIC TEXT below directly supports it. Every\nrelation needs source_text_span: a VERBATIM substring of the topic text\n(copy-paste, no paraphrasing) that supports THIS SPECIFIC RELATION (not just\nmentioning both terms separately). If you can\'t find a genuine textual link,\npropose fewer relations - do not force coverage.\n\nCANDIDATE TERMS (reference by id in "from"/"to"):\n{candidates_block}\n\nTOPIC TEXT ({breadcrumb}):\n{topic_text}\n'

def find_page_for_span(span: str, leaves: list[dict]) -> tuple[int, int] | None:
    norm_span = normalize(span)
    for leaf in leaves:
        if norm_span in normalize(leaf['text']):
            return (leaf['page_start'], leaf['page_end'])
    return None

def main():
    api_key = os.environ.get('OPENAI_API_KEY', '').strip()
    judge_key = os.environ.get('DEEPSEEK_API_KEY', '').strip()
    if not api_key or not judge_key:
        raise SystemExit('Both OPENAI_API_KEY and DEEPSEEK_API_KEY are required.')
    from openai import OpenAI
    extractor_client = OpenAI(api_key=api_key)
    extractor_model = os.environ.get('EXTRACTOR_MODEL', 'gpt-4o-2024-08-06')
    judge_client = OpenAI(api_key=judge_key, base_url='https://api.deepseek.com')
    judge_model = os.environ.get('JUDGE_MODEL', 'deepseek-chat')
    topics = build_topic_map()
    leaf_to_topic = build_leaf_to_topic(topics)
    all_leaves = json.loads(LEAF_ALIGNMENT_JSON.read_text(encoding='utf-8'))
    leaves_by_id = {l['node_id']: l for l in all_leaves}
    chunks_by_id = {c['chunk_id']: c for c in (json.loads(l) for l in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines())}
    items = [json.loads(line) for line in APPROVED_JSONL.read_text(encoding='utf-8').splitlines()]
    nodes = [i for i in items if 'canonical_id' in i]
    existing_relations = [i for i in items if 'canonical_id' not in i]
    node_by_id = {n['canonical_id']: n for n in nodes}
    topic_candidates: dict[str, list[str]] = {tid: [] for tid in topics}
    for n in nodes:
        touched_topics = set()
        for p in n['provenance']:
            chunk = chunks_by_id.get(p['source_chunk_id'])
            if not chunk:
                continue
            leaf_id = chunk['logical_leaf_id']
            topic_id = leaf_to_topic.get(leaf_id)
            if topic_id:
                touched_topics.add(topic_id)
        for tid in touched_topics:
            topic_candidates[tid].append(n['canonical_id'])
    new_graph_relations = []
    new_validation_items = []
    report_lines = ['# Topic-Level Relation Pass (Phase 2b, Task 2)', '']
    for topic_id, t in sorted(topics.items()):
        candidate_ids = sorted(set(topic_candidates[topic_id]))
        if len(candidate_ids) < 2:
            report_lines.append(f"- **{topic_id}** ({t['title']}): skipped, only {len(candidate_ids)} candidate node(s)")
            continue
        leaves = [leaves_by_id[lid] for lid in t['leaf_ids'] if lid in leaves_by_id]
        leaves.sort(key=lambda l: l['page_start'])
        topic_text = '\n\n'.join((f"### {l['breadcrumb']}\n{l['text']}" for l in leaves))
        topic_text = unicodedata.normalize('NFKC', topic_text)[:MAX_TOPIC_CHARS]
        candidates_block = '\n'.join((f"- {cid}: {node_by_id[cid]['name']} ({'/'.join(node_by_id[cid].get('types', [node_by_id[cid]['type']]))})" for cid in candidate_ids))
        prompt = PROMPT_TEMPLATE.format(candidates_block=candidates_block, breadcrumb=t['breadcrumb'], topic_text=topic_text)
        schema = build_response_schema(candidate_ids)
        resp = extractor_client.chat.completions.create(model=extractor_model, messages=[{'role': 'user', 'content': prompt}], response_format={'type': 'json_schema', 'json_schema': {'name': 'topic_relations', 'strict': True, 'schema': schema}})
        payload = json.loads(resp.choices[0].message.content)
        proposed = payload.get('relations', [])
        log_run(category='KG Construction', provider='openai', model=extractor_model, step='extract_topic_relations', ref_id=topic_id, input_tokens=resp.usage.prompt_tokens, output_tokens=resp.usage.completion_tokens, notes=f'{len(candidate_ids)} candidates, {len(proposed)} proposed')
        kept_this_topic = {'related_to': 0, 'improves': 0, 'expert_queue': 0, 'gate_rejected': 0, 'judge_rejected': 0}
        for rel in proposed:
            if normalize(rel['source_text_span']) not in normalize(topic_text):
                kept_this_topic['gate_rejected'] += 1
                continue
            if rel['from'] not in node_by_id or rel['to'] not in node_by_id or rel['from'] == rel['to']:
                kept_this_topic['gate_rejected'] += 1
                continue
            page_info = find_page_for_span(rel['source_text_span'], leaves)
            if page_info is None:
                kept_this_topic['gate_rejected'] += 1
                continue
            page_start, page_end = page_info
            verdict, in_tok, out_tok = judge_one(judge_client, judge_model, rel['type'], f"{node_by_id[rel['from']]['name']} -> {node_by_id[rel['to']]['name']}", page_start, rel['source_text_span'])
            log_run(category='KG Construction', provider='deepseek', model=judge_model, step='judge_topic_relations', ref_id=f"{rel['from']}::{rel['type']}::{rel['to']}", input_tokens=in_tok, output_tokens=out_tok, notes=verdict.get('reason', ''))
            if not verdict.get('supported'):
                kept_this_topic['judge_rejected'] += 1
                continue
            final_rel = {'type': rel['type'], 'from_canonical_id': rel['from'], 'to_canonical_id': rel['to'], 'source_chunk_id': f'topic::{topic_id}', 'page': page_start, 'page_end': page_end, 'source_text_span': rel['source_text_span'], 'support_status': 'EXPLICIT', 'confidence': rel['confidence'], '_pass': 'topic_level'}
            if rel['type'] in RELATION_NEO4J_IF_EXPLICIT:
                new_graph_relations.append(final_rel)
                kept_this_topic[rel['type']] += 1
            else:
                new_validation_items.append(final_rel)
                kept_this_topic['expert_queue'] += 1
        report_lines.append(f"- **{topic_id}** ({t['title']}): {len(candidate_ids)} candidates, {len(proposed)} proposed -> {kept_this_topic['related_to']} related_to, {kept_this_topic['improves']} improves loaded, {kept_this_topic['expert_queue']} to validation_queue, {kept_this_topic['gate_rejected']} gate-rejected, {kept_this_topic['judge_rejected']} judge-rejected")
        print(report_lines[-1])
    with APPROVED_JSONL.open('a', encoding='utf-8') as f:
        for r in new_graph_relations:
            f.write(json.dumps(r) + '\n')
    if new_validation_items:
        with VALIDATION_QUEUE.open('a', encoding='utf-8') as f:
            for r in new_validation_items:
                f.write(json.dumps(r) + '\n')
    total_line = f"\nTotal: {len(new_graph_relations)} new graph relations ({sum((1 for r in new_graph_relations if r['type'] == 'related_to'))} related_to, {sum((1 for r in new_graph_relations if r['type'] == 'improves'))} improves), {len(new_validation_items)} to validation_queue."
    report_lines.append(total_line)
    print(total_line)
    OUT_REPORT.write_text('\n'.join(report_lines) + '\n', encoding='utf-8')
    print(f'Wrote {OUT_REPORT}')
    print(f'Appended to {APPROVED_JSONL} and {VALIDATION_QUEUE}')
if __name__ == '__main__':
    main()
