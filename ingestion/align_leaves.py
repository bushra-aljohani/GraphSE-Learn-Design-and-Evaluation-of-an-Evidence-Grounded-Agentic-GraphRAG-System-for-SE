"""
STEP 2 - Deterministic leaf alignment. Layer-A (data/swebok_structure.json)
is the source of truth for WHICH leaves exist; this step only locates each
leaf's heading in the Step 1 parser output and cuts its text span at the
NEXT structural heading (not at a page boundary, since headings frequently
share a page with several siblings - see PROJECT_STATUS.md).

For each leaf Topic/Subtopic (a node with no children) in the pilot KAs:
  1. build a whitespace-tolerant regex from its number + title
  2. search for it in document order in the Step 1 raw text
  3. if found, its span runs from that match to the NEXT matched leaf's
     match (global document order, not per-KA)
  4. if NOT found, flag it - do not guess a boundary. Downstream steps
     (chunking, extraction) simply skip flagged leaves.

Writes:
    data/leaf_alignment.json          - matched leaves with text spans + pages
    data/leaf_alignment_warnings.md   - unmatched/ambiguous leaves for manual review

Usage:
    python ingestion/align_leaves.py
"""
import json
import os
import re
import sys
from pathlib import Path
from dotenv import load_dotenv
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
load_dotenv(REPO_ROOT / '.env')
STRUCTURE_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
PARSED_DIR = REPO_ROOT / 'data' / 'parsed'
ALIAS_MAP_JSON = REPO_ROOT / 'data' / 'heading_alias_map.json'
OUT_JSON = REPO_ROOT / 'data' / 'leaf_alignment.json'
OUT_WARNINGS = REPO_ROOT / 'data' / 'leaf_alignment_warnings.md'
PILOT_KAS = ['KA03', 'KA04', 'KA05']
PAGE_MARK_RE = re.compile('<<<PAGE:(\\d+)>>>')

def flatten_leaves_ordered(node, ka_id, out):
    children = node.get('children', [])
    if not children:
        out.append({'node_id': node['id'], 'ka_id': ka_id, 'number': node['number'], 'title': node['title'], 'breadcrumb': node['breadcrumb'], 'page_span': tuple(node['page_span'])})
        return
    for c in children:
        flatten_leaves_ordered(c, ka_id, out)

def heading_pattern(number: str, title: str) -> re.Pattern:
    num_re = re.escape(number).replace('\\.', '\\.?')
    words = title.split()
    title_re = '\\s+'.join((re.escape(w) for w in words))
    return re.compile(f'{num_re}\\.?[\\s*_#]*{title_re}', re.IGNORECASE)

def build_full_text(parser_name: str) -> tuple[str, list[tuple[int, int]]]:
    """Returns (full_text, [(char_offset, page_num), ...]) sorted by char_offset."""
    raw = json.loads((PARSED_DIR / f'swebok_{parser_name}_raw.json').read_text(encoding='utf-8'))
    parts = []
    offset = 0
    page_offsets = []
    for p in raw['pages']:
        marker = f"<<<PAGE:{p['page']}>>>\n\n"
        parts.append(marker)
        page_offsets.append((offset, p['page']))
        offset += len(marker)
        parts.append(p['text'])
        parts.append('\n\n')
        offset += len(p['text']) + 2
    return (''.join(parts), page_offsets)

def page_at(offset: int, page_offsets: list[tuple[int, int]]) -> int:
    page = page_offsets[0][1]
    for off, pg in page_offsets:
        if off <= offset:
            page = pg
        else:
            break
    return page

def main():
    parser_name = os.environ.get('PARSER_CHOICE', 'pymupdf').strip()
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    alias_map = json.loads(ALIAS_MAP_JSON.read_text(encoding='utf-8'))['aliases'] if ALIAS_MAP_JSON.exists() else {}
    leaves = []
    for ka_id in PILOT_KAS:
        for topic in kas[ka_id]['topics']:
            flatten_leaves_ordered(topic, ka_id, leaves)
    full_text, page_offsets = build_full_text(parser_name)
    matched, unmatched = ([], [])
    seen_spans: dict[tuple[int, int], str] = {}
    for leaf in leaves:
        alias = alias_map.get(leaf['node_id'])
        search_title = alias['search_title'] if alias else leaf['title']
        pattern = heading_pattern(leaf['number'], search_title)
        m = pattern.search(full_text)
        if m is None:
            unmatched.append({**leaf, 'reason': 'heading_not_found_in_parsed_text'})
            continue
        span = (m.start(), m.end())
        if span in seen_spans:
            unmatched.append({**leaf, 'reason': f'duplicate_match_span_also_claimed_by_{seen_spans[span]}'})
            continue
        seen_spans[span] = leaf['node_id']
        entry = {**leaf, 'match_start': m.start(), 'match_end': m.end()}
        if alias:
            entry['matched_via_alias'] = True
            entry['alias_reason'] = alias['reason']
        matched.append(entry)
    matched.sort(key=lambda x: x['match_start'])
    aligned = []
    for i, leaf in enumerate(matched):
        span_start = leaf['match_start']
        span_end = matched[i + 1]['match_start'] if i + 1 < len(matched) else len(full_text)
        text = full_text[span_start:span_end]
        text = PAGE_MARK_RE.sub('', text).strip()
        page_start = page_at(span_start, page_offsets)
        page_end = page_at(max(span_end - 1, span_start), page_offsets)
        entry = {'node_id': leaf['node_id'], 'ka_id': leaf['ka_id'], 'breadcrumb': leaf['breadcrumb'], 'page_start': page_start, 'page_end': page_end, 'text': text, 'char_len': len(text), 'parser': parser_name}
        if leaf.get('matched_via_alias'):
            entry['matched_via_alias'] = True
            entry['alias_reason'] = leaf['alias_reason']
        aligned.append(entry)
    OUT_JSON.write_text(json.dumps(aligned, indent=2), encoding='utf-8')
    warn_lines = ['# Leaf Alignment Warnings (Step 2)', '', f'Parser: {parser_name}. Total leaves: {len(leaves)}. Matched: {len(matched)}. Unmatched: {len(unmatched)}.', '']
    if unmatched:
        warn_lines.append('## Unmatched (heading not found in parsed text - not guessed, not chunked)')
        warn_lines.append('')
        for u in unmatched:
            warn_lines.append(f"- **{u['node_id']}** ({u['ka_id']}) `{u['number']} {u['title']}` (page_span {u['page_span']}): {u['reason']}")
    else:
        warn_lines.append('None - every leaf in the pilot KAs was matched.')
    OUT_WARNINGS.write_text('\n'.join(warn_lines) + '\n', encoding='utf-8')
    alias_count = sum((1 for m in matched if m.get('matched_via_alias')))
    print(f'{len(leaves)} leaves total, {len(matched)} matched ({alias_count} via alias map), {len(unmatched)} unmatched')
    print(f'Wrote {OUT_JSON}')
    print(f'Wrote {OUT_WARNINGS}')
    if unmatched:
        print(f'\nHALT: {len(unmatched)} leaves still unmatched - not proceeding automatically:')
        for u in unmatched:
            print(f"  - {u['node_id']}: {u['number']} {u['title']}")
        sys.exit(1)
if __name__ == '__main__':
    main()
