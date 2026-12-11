"""
STEP 5 - Deterministic provenance gate. Runs BEFORE the judge (STEP 7) on
purpose - it's string-matching, not an LLM call, so it's free and catches
the majority of hallucinated spans before spending judge tokens on them.

For every item in data/extracted_raw.jsonl:
  - normalize unicode (NFKC), collapse whitespace, and drop decorative
    markdown asterisks (LlamaParse renders many SWEBOK terms as
    "*Abstraction*"; the extractor's span correctly reproduces the words
    but not the markdown noise around them, e.g. "Abstraction is..." - a
    real chunk had "*Abstraction* is..." literally, which a stricter check
    would reject as non-verbatim even though the actual words match
    exactly). Only asterisks NOT touching a digit are dropped, so SWEBOK's
    own starred-citation notation ("[3*, c16]") is left untouched - this
    mirrors the same safe tolerate-don't-mutate approach used in
    ingestion/align_leaves.py's heading matcher, applied here to BOTH the
    span and the chunk text so the comparison is symmetric.
  - verify source_text_span occurs LITERALLY (post-normalization) in its
    source_chunk_id's text
  - verify page is within that chunk's [page_start, page_end]
  - for relations only: verify both endpoints (from/to) name a node item
    that ALSO passed this same gate (an endpoint that was itself rejected,
    or was never extracted, fails the relation too)

Writes:
    data/gate_passed.jsonl    - items that passed (unchanged, plus "_gate": "passed")
    data/gate_rejected.jsonl  - items that failed, plus "_gate_reason"

Usage:
    python ingestion/provenance_gate.py
"""
import json
import re
import sys
import unicodedata
from pathlib import Path
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
EXTRACTED_JSONL = REPO_ROOT / 'data' / 'extracted_raw.jsonl'
CHUNKS_JSONL = REPO_ROOT / 'data' / 'chunks_pilot.jsonl'
OUT_PASSED = REPO_ROOT / 'data' / 'gate_passed.jsonl'
OUT_REJECTED = REPO_ROOT / 'data' / 'gate_rejected.jsonl'
_DECORATIVE_ASTERISK_RE = re.compile('(?<!\\d)\\*(?!\\d)')

def normalize(text: str) -> str:
    text = unicodedata.normalize('NFKC', text)
    text = _DECORATIVE_ASTERISK_RE.sub('', text)
    return re.sub('\\s+', ' ', text).strip()

def load_chunks_by_id():
    chunks = [json.loads(line) for line in CHUNKS_JSONL.read_text(encoding='utf-8').splitlines()]
    return {c['chunk_id']: c for c in chunks}
_LEADING_NUMBERING_RE = re.compile('^\\d+(\\.\\d+)*\\.?\\s*')

def strip_leading_heading_echo(span: str, chunk_text: str) -> str:
    """Some extractions write the leaf's own heading as a leading line
    before the body ("Boundary Value Analysis

Test cases are chosen...")
    even though the chunk text carries that heading with its section number
    ("3.1.2. Boundary Value Analysis") - the extractor reproduces the words
    correctly but not the numbering, which then fails the strict verbatim
    check even though the body text underneath is genuinely verbatim.

    If the span's first line matches the chunk's own first line (after
    stripping ONLY a leading section-number prefix like "3.1.2." from the
    chunk's side - never touching the span or the body), drop that leading
    line + any following blank lines from the span before the verbatim
    check. The body text itself is never altered or fuzzy-matched - this
    only excises an echoed heading, exactly like align_leaves.py's
    heading-decoration tolerance and the gate's own asterisk-stripping:
    tolerate known non-substantive noise, never mutate substantive text.
    """
    parts = span.split('\n', 1)
    if len(parts) < 2:
        return span
    span_heading, rest = (parts[0].strip(), parts[1])
    chunk_first_line = chunk_text.split('\n', 1)[0]
    chunk_heading = _LEADING_NUMBERING_RE.sub('', chunk_first_line).strip()
    if span_heading and normalize(span_heading) == normalize(chunk_heading):
        return rest.lstrip('\n').lstrip()
    return span

def check_span_and_page(item: dict, chunks_by_id: dict) -> str | None:
    """Returns a rejection reason string, or None if it passes."""
    chunk = chunks_by_id.get(item.get('source_chunk_id'))
    if chunk is None:
        return f"unknown source_chunk_id {item.get('source_chunk_id')!r}"
    raw_span = item.get('source_text_span', '')
    effective_span = strip_leading_heading_echo(raw_span, chunk['text'])
    span = normalize(effective_span)
    if not span:
        return 'empty source_text_span'
    if span not in normalize(chunk['text']):
        return 'source_text_span not found verbatim in chunk text'
    page = item.get('page')
    if not isinstance(page, int) or not chunk['page_start'] <= page <= chunk['page_end']:
        return f"page {page} outside chunk page range [{chunk['page_start']}, {chunk['page_end']}]"
    return None

def main():
    if not EXTRACTED_JSONL.exists():
        raise SystemExit(f'{EXTRACTED_JSONL} does not exist - run ingestion/extract_concepts.py first.')
    chunks_by_id = load_chunks_by_id()
    items = [json.loads(line) for line in EXTRACTED_JSONL.read_text(encoding='utf-8').splitlines()]
    nodes = [i for i in items if i['_kind'] == 'node']
    relations = [i for i in items if i['_kind'] == 'relation']
    passed, rejected = ([], [])
    passed_node_names = set()
    for node in nodes:
        reason = check_span_and_page(node, chunks_by_id)
        if reason:
            rejected.append({**node, '_gate_reason': reason})
        else:
            passed.append({**node, '_gate': 'passed'})
            passed_node_names.add(node['name'].strip().lower())
    for rel in relations:
        reason = check_span_and_page(rel, chunks_by_id)
        if reason is None:
            if rel.get('from', '').strip().lower() not in passed_node_names:
                reason = f"relation endpoint 'from'={rel.get('from')!r} did not pass the gate as a node"
            elif rel.get('to', '').strip().lower() not in passed_node_names:
                reason = f"relation endpoint 'to'={rel.get('to')!r} did not pass the gate as a node"
        if reason:
            rejected.append({**rel, '_gate_reason': reason})
        else:
            passed.append({**rel, '_gate': 'passed'})
    with OUT_PASSED.open('w', encoding='utf-8') as f:
        for r in passed:
            f.write(json.dumps(r) + '\n')
    with OUT_REJECTED.open('w', encoding='utf-8') as f:
        for r in rejected:
            f.write(json.dumps(r) + '\n')
    print(f'{len(items)} items -> {len(passed)} passed, {len(rejected)} rejected')
    print(f'Wrote {OUT_PASSED}')
    print(f'Wrote {OUT_REJECTED}')
if __name__ == '__main__':
    main()
