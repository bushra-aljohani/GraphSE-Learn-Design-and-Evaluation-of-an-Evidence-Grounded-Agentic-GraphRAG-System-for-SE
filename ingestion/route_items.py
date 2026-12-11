"""
STEP 8 - Routing. Everything that survived STEP 7 (data/judge_passed.jsonl)
gets sorted into exactly one destination, per the routing table in
PROJECT_STATUS.md's Phase 2 plan. This protects the "every loaded item has
verbatim provenance" claim: high-epistemic-risk relation types and anything
LLM-generated NEVER land in Neo4j silently.

Routing:
  - EXPLICIT Concept/Definition/Principle/Technique/Artifact/IndustrialScenario
      -> approved_for_neo4j.jsonl
  - relation type related_to/improves, EXPLICIT               -> approved_for_neo4j.jsonl
  - relation type prerequisite_of/contrasts_with/assessed_by/
      misconception_about (any support_status)                -> validation_queue.jsonl
  - Misconception node (any support_status)                    -> validation_queue.jsonl
  - AssessmentItem/LearningOutcome, EXPLICIT                    -> validation_queue.jsonl
      (verbatim SWEBOK exercise/outcome - still needs an expert's sign-off
      before it's presented as an assessment, not a bare fact)
  - AssessmentItem/LearningOutcome, INFERRED_CANDIDATE           -> generated_instructional_queue.jsonl
      (LLM-authored - never a SWEBOK fact)
  - CodeExample/UMLExample, EXPLICIT                             -> approved_for_neo4j.jsonl
      (with box grounding from the originating chunk, when the parser
      recorded one - see chunk["source_boxes"])
  - CodeExample/UMLExample, INFERRED_CANDIDATE                   -> data/generated_artifacts/*.json
      (LLM-authored, never loaded as if it were SWEBOK content)
  - IndustrialScenario, INFERRED_CANDIDATE                       -> validation_queue.jsonl
      (not in the original routing table verbatim - treated as
      expert-review-by-default since an LLM-invented "real-world scenario"
      presented as fact is exactly the kind of thing that needs a human
      check before it reaches a student)

Usage:
    python ingestion/route_items.py
"""
import json
import sys
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
JUDGE_PASSED = REPO_ROOT / 'data' / 'judge_passed.jsonl'
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
OUT_APPROVED = REPO_ROOT / 'data' / 'approved_for_neo4j.jsonl'
OUT_VALIDATION_QUEUE = REPO_ROOT / 'data' / 'validation_queue.jsonl'
OUT_GENERATED_INSTRUCTIONAL = REPO_ROOT / 'data' / 'generated_instructional_queue.jsonl'
GENERATED_ARTIFACTS_DIR = REPO_ROOT / 'data' / 'generated_artifacts'
DIRECT_NODE_TYPES = {'Concept', 'Definition', 'Principle', 'Technique', 'Artifact', 'IndustrialScenario'}
VISUAL_NODE_TYPES = {'CodeExample', 'UMLExample'}
INSTRUCTIONAL_NODE_TYPES = {'AssessmentItem', 'LearningOutcome'}
RELATION_NEO4J_IF_EXPLICIT = {'related_to', 'improves'}
RELATION_ALWAYS_EXPERT_QUEUE = {'prerequisite_of', 'contrasts_with', 'assessed_by', 'misconception_about'}

def has_explicit_provenance(node: dict) -> bool:
    return any((p['support_status'] == 'EXPLICIT' for p in node['provenance']))

def chunk_boxes(chunk_id: str, chunks_by_id: dict) -> list:
    c = chunks_by_id.get(chunk_id)
    return c['source_boxes'] if c else []

def route_node(node: dict, chunks_by_id: dict):
    node_type = node['type']
    explicit = has_explicit_provenance(node)
    if node_type == 'Misconception':
        return ('validation_queue', node)
    if node_type in INSTRUCTIONAL_NODE_TYPES:
        return ('validation_queue' if explicit else 'generated_instructional', node)
    if node_type in VISUAL_NODE_TYPES:
        if explicit:
            boxes = []
            for p in node['provenance']:
                boxes.extend(chunk_boxes(p['source_chunk_id'], chunks_by_id))
            return ('approved_for_neo4j', {**node, 'source_boxes': boxes})
        return ('generated_artifact', node)
    if node_type in DIRECT_NODE_TYPES:
        return ('approved_for_neo4j' if explicit else 'validation_queue', node)
    return ('validation_queue', node)

def route_relation(rel: dict):
    rel_type = rel['type']
    if rel_type in RELATION_ALWAYS_EXPERT_QUEUE:
        return ('validation_queue', rel)
    if rel_type in RELATION_NEO4J_IF_EXPLICIT:
        if rel['support_status'] == 'EXPLICIT':
            return ('approved_for_neo4j', rel)
        return ('validation_queue', rel)
    return ('validation_queue', rel)

def main():
    if not JUDGE_PASSED.exists():
        raise SystemExit(f'{JUDGE_PASSED} does not exist - run ingestion/judge_pass.py first.')
    chunks_by_id = {}
    if CHUNKS_JSONL.exists():
        chunks_by_id = {c['chunk_id']: c for c in (json.loads(l) for l in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines())}
    items = [json.loads(line) for line in JUDGE_PASSED.read_text(encoding='utf-8').splitlines()]
    buckets = {'approved_for_neo4j': [], 'validation_queue': [], 'generated_instructional': []}
    generated_artifacts = []
    for item in items:
        if 'canonical_id' in item:
            dest, payload = route_node(item, chunks_by_id)
        else:
            dest, payload = route_relation(item)
        if dest == 'generated_artifact':
            generated_artifacts.append(payload)
        else:
            buckets[dest].append(payload)
    GENERATED_ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    for ga in generated_artifacts:
        (GENERATED_ARTIFACTS_DIR / f"{ga['canonical_id'].replace('::', '_')}.json").write_text(json.dumps(ga, indent=2), encoding='utf-8')
    for dest, path in [('approved_for_neo4j', OUT_APPROVED), ('validation_queue', OUT_VALIDATION_QUEUE), ('generated_instructional', OUT_GENERATED_INSTRUCTIONAL)]:
        with path.open('w', encoding='utf-8') as f:
            for item in buckets[dest]:
                f.write(json.dumps(item) + '\n')
    print(f'{len(items)} judge-passed items routed:')
    print(f"  approved_for_neo4j: {len(buckets['approved_for_neo4j'])} -> {OUT_APPROVED}")
    print(f"  validation_queue: {len(buckets['validation_queue'])} -> {OUT_VALIDATION_QUEUE}")
    print(f"  generated_instructional_queue: {len(buckets['generated_instructional'])} -> {OUT_GENERATED_INSTRUCTIONAL}")
    print(f'  generated_artifacts: {len(generated_artifacts)} -> {GENERATED_ARTIFACTS_DIR}/')
if __name__ == '__main__':
    main()
