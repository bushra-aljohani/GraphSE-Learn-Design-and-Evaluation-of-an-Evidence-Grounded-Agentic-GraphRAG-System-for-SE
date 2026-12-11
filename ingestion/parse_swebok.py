"""
Phase 1 structural parser for SWEBOK v4.

Deterministic, $0-cost extraction of the SWEBOK v4 PDF's structural
hierarchy (Knowledge Area -> Topic -> Subtopic[ -> Sub-subtopic]) plus
per-KA "Matrix of Topics vs. Reference Material" provenance (Source nodes
and Topic/Subtopic -> Source REFERENCES edges), and a heuristic KA-to-KA
CROSS_REF signal mined from in-text mentions of other KA names.

No LLM calls. Anything ambiguous is logged to data/parse_warnings.md
instead of being guessed.

Usage:
    python ingestion/parse_swebok.py
Outputs:
    data/swebok_structure.json
    data/parse_warnings.md
"""
import json
import re
import sys
from pathlib import Path
import fitz
REPO_ROOT = Path(__file__).resolve().parent.parent
PDF_PATH = REPO_ROOT / 'data' / 'swebok-v4.pdf'
OUT_JSON = REPO_ROOT / 'data' / 'swebok_structure.json'
OUT_WARNINGS = REPO_ROOT / 'data' / 'parse_warnings.md'
WARNINGS = []

def warn(category: str, detail: str):
    WARNINGS.append((category, detail))

def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub('[^a-z0-9]+', '-', text)
    return text.strip('-')
NUMBERED_RE = re.compile('^(\\d+(?:\\.\\d+)*)\\.?\\s+(.*)$')

def parse_numbered_title(title: str):
    """Return (dotted_number, clean_title) if title starts with a dotted
    numeral (e.g. '1.2.1. Test Case Creation' -> ('1.2.1', 'Test Case
    Creation')), else None.
    """
    title = title.replace('\n', ' ').strip()
    title = re.sub('\\s+', ' ', title)
    m = NUMBERED_RE.match(title)
    if not m:
        return None
    return (m.group(1), m.group(2).strip())
CHAPTER_RE = re.compile('^CHAPTER\\s+(\\d+):\\s*(.*)$', re.IGNORECASE)

def get_chapter_bounds(toc):
    """Return list of (start_idx, end_idx, ka_num, ka_name) for the 18
    numbered KA chapters. end_idx is the index of the next level-1 TOC
    entry (exclusive bound), which may be another chapter or an appendix.
    """
    level1_idxs = [i for i, e in enumerate(toc) if e[0] == 1]
    chapters = []
    for pos, idx in enumerate(level1_idxs):
        title = toc[idx][1]
        m = CHAPTER_RE.match(title.strip())
        if not m:
            continue
        end_idx = level1_idxs[pos + 1] if pos + 1 < len(level1_idxs) else len(toc)
        chapters.append((idx, end_idx, int(m.group(1)), m.group(2).strip()))
    return chapters

def entry_page_span(toc, idx, doc_page_count):
    """page span (1-indexed, inclusive) for toc[idx], using the next TOC
    entry (any level) as the end boundary."""
    start = toc[idx][2]
    if idx + 1 < len(toc):
        end = max(start, toc[idx + 1][2] - 1)
    else:
        end = doc_page_count
    return [start, end]

def chapter_page_span(toc, ka_idx, ka_end_idx, doc_page_count):
    """Full page span (1-indexed, inclusive) for an entire KA chapter,
    from its heading to just before the next level-1 TOC entry."""
    start = toc[ka_idx][2]
    end = toc[ka_end_idx][2] - 1 if ka_end_idx < len(toc) else doc_page_count
    return [start, max(start, end)]
SPECIAL_SECTION_RE = re.compile('matrix of\\s*t?\\s*opics|further reading|r+eferences?', re.IGNORECASE)

def build_ka_tree(toc, doc, ka_idx, ka_end_idx, ka_num, ka_name, ka_id, doc_page_count):
    """Build the Topic/Subtopic/Sub-subtopic tree for one KA from its TOC
    slice. Returns (topics, special_sections) where special_sections maps
    a normalized label ('matrix', 'further_readings', 'references') to the
    toc index of that heading (if present as a bookmark)."""
    entries = toc[ka_idx + 1:ka_end_idx]
    special = {}
    numbered = []
    for offset, entry in enumerate(entries):
        global_idx = ka_idx + 1 + offset
        level, title, page = entry
        parsed = parse_numbered_title(title)
        if parsed is None:
            low = title.lower()
            if 'matrix' in low and 'topic' in low:
                special['matrix'] = global_idx
            elif 'further reading' in low:
                special['further_readings'] = global_idx
            elif re.match('^r+eferences?\\b', low):
                special['references'] = global_idx
            elif level == 2:
                warn('unrecognized_level2_section', f"KA{ka_num:02d} {ka_name}: unrecognized non-numeric level-2 heading '{title}' (page {page}) - not treated as Topic or special section.")
            continue
        dotted, clean_title = parsed
        numbered.append((global_idx, level, dotted, clean_title))
    nodes_by_number = {}
    topics = []
    seen_dotted = set()
    for global_idx, level, dotted, clean_title in numbered:
        if dotted in seen_dotted:
            warn('duplicate_toc_bookmark', f"KA{ka_num:02d} {ka_name}: heading '{dotted} {clean_title}' (page {toc[global_idx][2]}) is a duplicate TOC bookmark (SWEBOK v4 PDF authoring artifact); second occurrence skipped, first kept.")
            continue
        seen_dotted.add(dotted)
        depth = dotted.count('.') + 1
        page_span = entry_page_span(toc, global_idx, doc_page_count)
        node_id = f'{ka_id}::{dotted}'
        node = {'id': node_id, 'number': dotted, 'title': clean_title, 'toc_level': level, 'depth': depth, 'page_span': page_span, 'children': []}
        nodes_by_number[dotted] = node
        if depth == 1:
            topics.append(node)
        else:
            parent_dotted = dotted.rsplit('.', 1)[0]
            parent = nodes_by_number.get(parent_dotted)
            if parent is None:
                warn('orphan_numbered_heading', f"KA{ka_num:02d} {ka_name}: heading '{dotted} {clean_title}' (page {page_span[0]}) has no parent '{parent_dotted}' in the TOC; skipped.")
                continue
            parent['children'].append(node)
    return (topics, special, nodes_by_number)
HEADER_REF_RE = re.compile('\\[(\\d+)(\\*?)\\]')
BARE_REF_RE = re.compile('^\\s*(\\d+)(\\*?)\\s*$')

def parse_header_cell(cell: str):
    cell = cell.replace('\n', ' ').strip()
    m = BARE_REF_RE.match(cell)
    if m:
        return (int(m.group(1)), bool(m.group(2)))
    m = HEADER_REF_RE.search(cell)
    if m:
        return (int(m.group(1)), bool(m.group(2)))
    return None
LOC_SPLIT_RE = re.compile('[;,]|\\n')

def extract_matrix(doc, toc, ka_num, ka_name, ka_id, matrix_idx, end_idx, nodes_by_number):
    """Extract the Matrix of Topics vs. Reference Material for one KA.
    Returns (columns: {col_idx: ref_num}, starred: {ref_num: bool},
    edges: list of dict)."""
    start_page = toc[matrix_idx][2]
    end_page = toc[end_idx][2] - 1 if end_idx < len(toc) else len(doc)
    columns = None
    starred = {}
    edges = []
    unmatched_rows = []
    for page_no in range(start_page - 1, end_page):
        if page_no < 0 or page_no >= len(doc):
            continue
        page = doc[page_no]
        try:
            tabs = page.find_tables()
        except Exception as exc:
            warn('table_extraction_error', f'KA{ka_num:02d} {ka_name}: page {page_no + 1}: {exc}')
            continue
        if not tabs.tables:
            continue
        for table in tabs.tables:
            rows = table.extract()
            if not rows:
                continue
            first_row = rows[0]
            nonempty_cells = [c for c in first_row[1:] if c.strip()]
            ref_like_cells = [c for c in nonempty_cells if HEADER_REF_RE.search(c)]
            looks_like_header = first_row[0].strip().lower() in ('', 'topic', 'topics') and any((parse_header_cell(c) for c in first_row[1:] if c.strip()))
            if not looks_like_header and nonempty_cells and (len(ref_like_cells) >= max(1, len(nonempty_cells) - 1)):
                looks_like_header = True
            if looks_like_header:
                new_columns = {}
                for ci, cell in enumerate(first_row[1:], start=1):
                    parsed = parse_header_cell(cell)
                    if parsed is None:
                        continue
                    ref_num, is_star = parsed
                    new_columns[ci] = ref_num
                    starred[ref_num] = starred.get(ref_num, False) or is_star
                if columns is None:
                    columns = new_columns
                elif new_columns and new_columns != columns:
                    warn('matrix_header_mismatch', f'KA{ka_num:02d} {ka_name}: matrix header changed across pages (page {page_no + 1}): {new_columns} vs {columns}. Using first-seen header.')
                data_rows = rows[1:]
            else:
                data_rows = rows
            if columns is None:
                warn('matrix_no_header', f'KA{ka_num:02d} {ka_name}: could not find a header row on page {page_no + 1}; skipping table.')
                continue
            for row in data_rows:
                if not row or not row[0].strip():
                    continue
                row_label = row[0].replace('\n', ' ').strip()
                row_label = re.sub('\\s+', ' ', row_label)
                if row_label.lower() in ('topic', ''):
                    continue
                parsed = parse_numbered_title(row_label)
                if parsed is None:
                    unmatched_rows.append((page_no + 1, row_label, 'no leading number'))
                    continue
                dotted, _clean = parsed
                node = nodes_by_number.get(dotted)
                if node is None:
                    unmatched_rows.append((page_no + 1, row_label, f"no TOC node for '{dotted}'"))
                    continue
                for ci, cell in enumerate(row[1:], start=1):
                    cell = (cell or '').strip()
                    if not cell:
                        continue
                    ref_num = columns.get(ci)
                    if ref_num is None:
                        continue
                    locations = [loc.strip() for loc in LOC_SPLIT_RE.split(cell) if loc.strip()]
                    for loc in locations:
                        edges.append({'from': node['id'], 'ref_num': ref_num, 'location': loc, 'page': page_no + 1})
    for page_no, label, reason in unmatched_rows:
        warn('matrix_row_unmatched', f"KA{ka_num:02d} {ka_name}: matrix row '{label}' (page {page_no}) could not be matched to a hierarchy node ({reason}).")
    return (columns or {}, starred, edges)
REF_ENTRY_RE = re.compile('\\[(\\d+)(\\*?)\\]\\s*')

def extract_references(doc, ka_start_page, ka_end_page, ka_num, ka_name):
    """Locate the References section by scanning page text for a
    standalone 'References' heading (bookmarks are missing for at least
    one KA in this PDF), then regex-split '[n]' / '[n*]' citation entries.
    Returns {ref_num: {"starred": bool, "citation": str, "page": int}}.
    """
    heading_re = re.compile('^\\s*R+eferences?\\s*$', re.IGNORECASE)
    ref_start_page = None
    for page_no in range(ka_start_page - 1, ka_end_page):
        if page_no < 0 or page_no >= len(doc):
            continue
        text = doc[page_no].get_text()
        for line in text.splitlines():
            if heading_re.match(line):
                ref_start_page = page_no
                break
        if ref_start_page is not None:
            break
    if ref_start_page is None:
        warn('references_section_not_found', f"KA{ka_num:02d} {ka_name}: could not locate a 'References' heading in pages {ka_start_page}-{ka_end_page}; Source citation text will be missing.")
        return {}
    full_text = ''
    page_of_offset = []
    for page_no in range(ref_start_page, ka_end_page):
        text = doc[page_no].get_text()
        if page_no == ref_start_page:
            m = heading_re_search(text)
            text = text[m:] if m is not None else text
        page_of_offset.append((len(full_text), page_no + 1))
        full_text += text + '\n'
    matches = list(REF_ENTRY_RE.finditer(full_text))
    refs = {}
    for i, m in enumerate(matches):
        ref_num = int(m.group(1))
        is_star = bool(m.group(2))
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(full_text)
        citation = full_text[start:end]
        citation = re.sub('\\s+', ' ', citation).strip()
        page = 1
        for offset, pg in page_of_offset:
            if m.start() >= offset:
                page = pg
        if ref_num in refs:
            warn('duplicate_reference_number', f'KA{ka_num:02d} {ka_name}: reference [{ref_num}] appears more than once; keeping first occurrence.')
            continue
        refs[ref_num] = {'starred': is_star, 'citation': citation, 'page': page}
    return refs

def heading_re_search(text):
    heading_re = re.compile('^\\s*R+eferences?\\s*$', re.IGNORECASE | re.MULTILINE)
    m = heading_re.search(text)
    return m.end() if m else None

def flatten_nodes(nodes, out):
    for n in nodes:
        out.append(n)
        flatten_nodes(n['children'], out)

def add_breadcrumbs(nodes, prefix_crumb, prefix_parts):
    for n in nodes:
        label = f"{n['number']}. {n['title']}"
        parts = prefix_parts + [label]
        n['breadcrumb'] = ' > '.join(parts)
        add_breadcrumbs(n['children'], n['breadcrumb'], parts)

def main():
    if not PDF_PATH.exists():
        print(f'ERROR: {PDF_PATH} not found.', file=sys.stderr)
        sys.exit(1)
    doc = fitz.open(str(PDF_PATH))
    toc = doc.get_toc()
    doc_page_count = len(doc)
    chapters = get_chapter_bounds(toc)
    if len(chapters) != 18:
        warn('chapter_count_mismatch', f'Expected 18 Knowledge Area chapters, found {len(chapters)} via TOC parsing.')
    knowledge_areas = []
    ka_name_lookup = []
    for ka_idx, ka_end_idx, ka_num, ka_name in chapters:
        ka_id = f'KA{ka_num:02d}'
        ka_slug = slugify(ka_name)
        ka_page_span = chapter_page_span(toc, ka_idx, ka_end_idx, doc_page_count)
        ka_name_lookup.append((ka_id, ka_name))
        topics, special, nodes_by_number = build_ka_tree(toc, doc, ka_idx, ka_end_idx, ka_num, ka_name, ka_id, doc_page_count)
        add_breadcrumbs(topics, ka_name, [ka_name])
        sources = {}
        edges_raw = []
        if 'matrix' in special:
            next_idx = None
            for key in ('further_readings', 'references'):
                if key in special:
                    next_idx = special[key]
                    break
            if next_idx is None:
                next_idx = ka_end_idx
            columns, starred, edges_raw = extract_matrix(doc, toc, ka_num, ka_name, ka_id, special['matrix'], next_idx, nodes_by_number)
        else:
            warn('matrix_section_missing', f"KA{ka_num:02d} {ka_name}: no 'Matrix of Topics vs. Reference Material' heading found in TOC; no Source/REFERENCES data extracted.")
            columns, starred = ({}, {})
        refs = extract_references(doc, ka_page_span[0], ka_page_span[1], ka_num, ka_name)
        matrix_ref_nums = set(columns.values())
        for ref_num in matrix_ref_nums:
            src_id = f'{ka_id}::src::{ref_num}'
            meta = refs.get(ref_num)
            is_star = starred.get(ref_num, False) or (meta['starred'] if meta else False)
            if meta is None:
                warn('source_citation_missing', f'KA{ka_num:02d} {ka_name}: matrix references [{ref_num}] but no matching citation text was found in the References section.')
                citation, page = (None, None)
            else:
                citation, page = (meta['citation'], meta['page'])
            sources[src_id] = {'id': src_id, 'ref_num': ref_num, 'starred': is_star, 'citation': citation, 'page': page}
        references_edges = []
        for e in edges_raw:
            src_id = f"{ka_id}::src::{e['ref_num']}"
            if src_id not in sources:
                warn('matrix_cell_unmapped_column', f"KA{ka_num:02d} {ka_name}: matrix cell on page {e['page']} references [{e['ref_num']}] which is not a recognized matrix column; edge skipped.")
                continue
            references_edges.append({'from': e['from'], 'to': src_id, 'location': e['location'], 'page': e['page']})
        all_nodes_flat = []
        flatten_nodes(topics, all_nodes_flat)
        knowledge_areas.append({'id': ka_id, 'number': ka_num, 'name': ka_name, 'slug': ka_slug, 'breadcrumb': ka_name, 'page_span': ka_page_span, 'topics': topics, 'sources': list(sources.values()), 'references_edges': references_edges, 'counts': {'topics': len(topics), 'subtopics_l3': sum((1 for n in all_nodes_flat if n['depth'] == 2)), 'subsubtopics_l4': sum((1 for n in all_nodes_flat if n['depth'] == 3)), 'sources': len(sources), 'references_edges': len(references_edges)}})
    cross_references = []
    names_sorted = sorted(ka_name_lookup, key=lambda t: -len(t[1]))
    for ka_idx, ka_end_idx, ka_num, ka_name in chapters:
        ka_id = f'KA{ka_num:02d}'
        ka_page_span = chapter_page_span(toc, ka_idx, ka_end_idx, doc_page_count)
        text_parts = []
        for page_no in range(ka_page_span[0] - 1, ka_page_span[1]):
            if 0 <= page_no < len(doc):
                text_parts.append(doc[page_no].get_text())
        body_text = ' '.join(text_parts)
        body_text = re.sub('\\s+', ' ', body_text)
        for other_id, other_name in names_sorted:
            if other_id == ka_id:
                continue
            pattern = re.compile('\\b' + re.escape(other_name) + '\\b')
            count = len(pattern.findall(body_text))
            if count > 0:
                cross_references.append({'from_ka': ka_id, 'to_ka': other_id, 'mentions': count})
    meta = {'source_pdf': str(PDF_PATH.relative_to(REPO_ROOT)), 'doc_page_count': doc_page_count, 'knowledge_area_count': len(knowledge_areas), 'topic_count': sum((ka['counts']['topics'] for ka in knowledge_areas)), 'subtopic_l3_count': sum((ka['counts']['subtopics_l3'] for ka in knowledge_areas)), 'subsubtopic_l4_count': sum((ka['counts']['subsubtopics_l4'] for ka in knowledge_areas)), 'source_count': sum((ka['counts']['sources'] for ka in knowledge_areas)), 'references_edge_count': sum((ka['counts']['references_edges'] for ka in knowledge_areas)), 'cross_reference_pair_count': len(cross_references), 'warning_count': len(WARNINGS)}
    output = {'meta': meta, 'knowledge_areas': knowledge_areas, 'cross_references': cross_references}
    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    with open(OUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(output, f, indent=2, ensure_ascii=False)
    write_warnings_md()
    print('=== SWEBOK v4 structural parse complete ===')
    for k, v in meta.items():
        print(f'{k}: {v}')

def write_warnings_md():
    lines = ['# SWEBOK v4 Phase 1 Parse Warnings', '']
    if not WARNINGS:
        lines.append('No warnings - nothing was skipped or ambiguous.')
    else:
        by_cat = {}
        for cat, detail in WARNINGS:
            by_cat.setdefault(cat, []).append(detail)
        lines.append(f'Total: {len(WARNINGS)} warnings across {len(by_cat)} categories.')
        lines.append('')
        for cat in sorted(by_cat):
            items = by_cat[cat]
            lines.append(f'## {cat} ({len(items)})')
            lines.append('')
            for detail in items:
                lines.append(f'- {detail}')
            lines.append('')
    OUT_WARNINGS.write_text('\n'.join(lines), encoding='utf-8')
if __name__ == '__main__':
    main()
