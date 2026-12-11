"""
Deterministically select ~15-20 "hard" pages for the Step 0 parser bake-off,
from the pilot KAs only (KA03 Software Design, KA04 Software Construction,
KA05 Software Testing), per PROJECT_STATUS.md Phase 2 plan.

Selection targets (mirrors the plan's explicit list):
  - several headings landing on one page
  - a heading spanning multiple pages
  - pages containing a real ruled table (via PyMuPDF find_tables(), $0 cost)
  - pages containing an image/figure (proxy for figure/UML content)
  - nested X.Y.Z (depth-3) leaf subtopics
  - the known KA05 "3.1.5 Decision Table" missing-TOC-bookmark case
    (see data/parse_warnings.md matrix_row_unmatched) - page 147

No LLM calls, no paid API calls. Safe to (re)run any time.

Usage:
    python scripts/select_bakeoff_pages.py
"""
import json
from pathlib import Path
import fitz
REPO_ROOT = Path(__file__).resolve().parent.parent
STRUCTURE_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
PDF_PATH = REPO_ROOT / 'data' / 'swebok-v4.pdf'
OUT_JSON = REPO_ROOT / 'data' / 'parser_bakeoff_pages.json'
PILOT_KAS = ['KA03', 'KA04', 'KA05']
TARGET_COUNT = 18

def flatten_leaves(node, ka_id, out):
    """Collect leaf Topic/Subtopic nodes (no children) with breadcrumb + page_span."""
    children = node.get('children', [])
    if not children:
        out.append({'ka_id': ka_id, 'node_id': node['id'], 'number': node['number'], 'title': node['title'], 'breadcrumb': node['breadcrumb'], 'page_span': tuple(node['page_span']), 'depth': node['depth']})
        return
    for c in children:
        flatten_leaves(c, ka_id, out)

def main():
    data = json.loads(STRUCTURE_JSON.read_text(encoding='utf-8'))
    kas = {ka['id']: ka for ka in data['knowledge_areas']}
    leaves = []
    for ka_id in PILOT_KAS:
        ka = kas[ka_id]
        for topic in ka['topics']:
            flatten_leaves(topic, ka_id, leaves)
    by_start_page = {}
    for leaf in leaves:
        by_start_page.setdefault(leaf['page_span'][0], []).append(leaf)
    doc = fitz.open(PDF_PATH)

    def page_signals(page_num):
        page = doc[page_num - 1]
        try:
            n_tables = len(page.find_tables().tables)
        except Exception:
            n_tables = 0
        n_images = len(page.get_images())
        return (n_tables, n_images)
    pages_seen = {}
    for leaf in leaves:
        p0, p1 = leaf['page_span']
        entry = pages_seen.setdefault(p0, {'ka_id': leaf['ka_id'], 'page_span': (p0, p1), 'leaf_ids': [], 'depths': set()})
        entry['leaf_ids'].append(leaf['node_id'])
        entry['depths'].add(leaf['depth'])
        if p1 > entry['page_span'][1]:
            entry['page_span'] = (p0, p1)
    candidates = []
    for p0, entry in pages_seen.items():
        p1 = entry['page_span'][1]
        n_tables, n_images = page_signals(p0)
        reasons = []
        if p1 > p0:
            reasons.append('heading_spans_multiple_pages')
        if len(by_start_page[p0]) > 1:
            reasons.append('multiple_headings_on_one_page')
        if n_tables > 0:
            reasons.append('contains_table')
        if n_images > 0:
            reasons.append('contains_image_or_figure')
        if 3 in entry['depths']:
            reasons.append('nested_X.Y.Z_depth3')
        if reasons:
            candidates.append({'ka_id': entry['ka_id'], 'node_ids': entry['leaf_ids'], 'page_span': (p0, p1), 'reasons': reasons})
    doc.close()
    selected = []
    covered_reasons = set()
    ka_floor = {ka: 0 for ka in PILOT_KAS}
    budget = TARGET_COUNT - 1
    min_per_ka = 3

    def sort_key(c):
        needs_floor = 0 if ka_floor[c['ka_id']] < min_per_ka else 1
        new_reasons = len(set(c['reasons']) - covered_reasons)
        return (needs_floor, -new_reasons, c['page_span'][0])
    remaining = list(candidates)
    while remaining and len(selected) < budget:
        remaining.sort(key=sort_key)
        pick = remaining.pop(0)
        selected.append(pick)
        covered_reasons.update(pick['reasons'])
        ka_floor[pick['ka_id']] += 1
    selected.sort(key=lambda c: (c['ka_id'], c['page_span'][0]))
    cases = []
    for i, c in enumerate(selected, start=1):
        p0, p1 = c['page_span']
        cases.append({'case_id': f'C{i:02d}', 'ka_id': c['ka_id'], 'node_ids': c['node_ids'], 'pages': list(range(p0, p1 + 1)), 'reasons': c['reasons']})
    cases.append({'case_id': f'C{len(cases) + 1:02d}', 'ka_id': 'KA05', 'node_ids': [], 'note': 'Software Testing > 3. Test Techniques > 3.1 ... > 3.1.5. Decision Table (no TOC bookmark - see data/parse_warnings.md)', 'pages': [147], 'reasons': ['known_missing_toc_bookmark_gap']})
    out = {'pilot_kas': PILOT_KAS, 'target_count': TARGET_COUNT, 'selected_count': len(cases), 'cases': cases}
    OUT_JSON.write_text(json.dumps(out, indent=2), encoding='utf-8')
    print(f'Selected {len(cases)} bake-off cases -> {OUT_JSON}')
    reason_counts = {}
    for c in cases:
        for r in c['reasons']:
            reason_counts[r] = reason_counts.get(r, 0) + 1
    for r, n in sorted(reason_counts.items()):
        print(f'  {r}: {n}')
if __name__ == '__main__':
    main()
