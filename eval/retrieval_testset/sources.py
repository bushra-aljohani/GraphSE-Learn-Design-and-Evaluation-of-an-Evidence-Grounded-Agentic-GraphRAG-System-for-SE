"""Read-only G2 adapter; never imports authoring, assessment runners or stores."""
from itertools import combinations
from pathlib import Path
from collections import defaultdict
import hashlib
import json
import re
from .core import KAS, Candidate, name_leaks, normalized, text_hash

def mcq_exclusions(root):
    """Conservative union of explicit development partition AND later dev runs.

    A proposed partition is not treated as approved for MCQ evaluation, but its
    development concepts are excluded here to respect the user's separation.
    Files/hashes are returned so the exact exclusion input can be frozen.
    """
    root = Path(root)
    paths = sorted((root / 'assessment/ecd_research/partition').glob('*.json'))
    paths += sorted((root / 'assessment/ecd_research').glob('g6*/results.jsonl'))
    paths += sorted((root / 'assessment/ecd_reference').glob('reference_specs*.json'))
    excluded, records = (set(), [])

    def concepts(value):
        if isinstance(value, dict):
            for key, val in value.items():
                if key == 'concept_id' and isinstance(val, str):
                    excluded.add(val)
                elif key == 'concept_ids' and isinstance(val, list):
                    excluded.update((x for x in val if isinstance(x, str)))
                else:
                    concepts(val)
        elif isinstance(value, list):
            for val in value:
                concepts(val)
    for path in paths:
        raw = path.read_text(encoding='utf-8')
        records.append(dict(path=path.relative_to(root).as_posix(), sha256=text_hash(raw)))
        if path.suffix == '.jsonl':
            for line in raw.splitlines():
                if line.strip():
                    concepts(json.loads(line))
        else:
            value = json.loads(raw)
            if 'development_concepts_used' in value:
                excluded.update(value['development_concepts_used'])
                for family in value.get('families', []):
                    if family.get('side') == 'development':
                        excluded.update(family['concepts'])
            elif 'reference_specs' in path.name:
                concepts(value)
    return (excluded, records)

def load_g2(root):
    from assessment.ecd_evidence import SourceIndex, expand_concept, verify_bundle
    index = SourceIndex.from_root(Path(root))
    bundles, documents = ([], {})
    for cid, concept in sorted(index.concepts.items()):
        spans = [p['source_text_span'] for p in concept['provenance'] if p.get('source_text_span')]
        documents[cid] = dict(concept_id=cid, name=concept['name'], aliases=concept.get('aliases', []), text=concept.get('description', concept.get('text', concept['name'])), provenance_text='\n'.join(dict.fromkeys(spans)), provenance=concept['provenance'])
        bundle = expand_concept(concept, index)
        verify_bundle(bundle, index)
        bundles.append(bundle.model_dump())
    return (candidates_from_bundles(bundles, documents), documents, index.snapshot)

def candidates_from_bundles(bundles, documents):
    """T3 uses ONE identical source sentence resolved for BOTH target concepts.

    Both names/aliases must occur in that sentence, avoiding name-only pairing.
    This does not assert that the sentence semantically compares the concepts.
    """
    single, shared = ([], defaultdict(list))
    for b in sorted(bundles, key=lambda b: b['concept_id']):
        if b['outcome'] != 'passage':
            continue
        d = documents[b['concept_id']]
        names = tuple(dict.fromkeys([d['name'], *d.get('aliases', [])]))
        for s in b['sentences']:
            if not s['text'].rstrip().endswith(('.', '?', '!', '.”', '."')):
                continue
            source = dict(concept_id=b['concept_id'], sentence_id=s['id'], sentence_sha256=text_hash(s['text']), bundle_sha256=b['bundle_sha256'], source_snapshot=b['source_snapshot'], source_chunk_id=s['source_chunk_id'], section=s['section'], pdf_page_start=s['pdf_page_start'], pdf_page_end=s['pdf_page_end'])
            c = Candidate(b['ka_id'], (b['concept_id'],), names, s['text'], (source,))
            single.append(c)
            if name_leaks(s['text'], names):
                shared[b['ka_id'], s['source_chunk_id'], s['text']].append(c)
    pairs = []
    for group in shared.values():
        for a, b in combinations(group, 2):
            if a.concept_ids == b.concept_ids:
                continue
            pairs.append(Candidate(a.ka, a.concept_ids + b.concept_ids, tuple(dict.fromkeys(a.names + b.names)), a.sentence, a.sources + b.sources))
    return single + pairs

def oos_name_collision(names, documents):
    pilot_names = {normalized(n) for d in documents.values() for n in [d['name'], *d.get('aliases', [])]}
    return bool({normalized(n) for n in names} & pilot_names)

def load_oos(root, documents):
    """Deterministic Layer-A section/PDF extraction, NOT a new ingestion path.

    Read the two text columns independently; match numbered headings to Layer A;
    end each section at the next recognized heading. Retain complete single-page
    sentences only. Normalize PDF line-wrap hyphenation and whitespace explicitly.
    A target here is a source section's topic, never an invented graph node.
    """
    import pymupdf
    root = Path(root)
    structure_path = root / 'data/swebok_structure.json'
    pdf_path = root / 'data/swebok-v4.pdf'
    structure = json.loads(structure_path.read_text(encoding='utf-8'))
    snapshot = {'structure_sha256': hashlib.sha256(structure_path.read_bytes()).hexdigest(), 'pdf_sha256': hashlib.sha256(pdf_path.read_bytes()).hexdigest(), 'extractor': 'pymupdf-two-columns-v1', 'pymupdf_version': pymupdf.VersionBind}
    result, skipped = ([], defaultdict(int))

    def nodes(items):
        for n in items:
            yield n
            yield from nodes(n.get('children', []))
    with pymupdf.open(pdf_path) as pdf:
        for ka in structure['knowledge_areas']:
            if ka['id'] in KAS:
                continue
            parts, pages = ([], [])
            offset = 0
            for page_no in range(ka['page_span'][0], ka['page_span'][1] + 1):
                page = pdf[page_no - 1]
                width = page.rect.width
                blocks = [b for b in page.get_text('blocks') if b[6] == 0]
                blocks.sort(key=lambda b: (0 if b[0] < width / 2 else 1, b[1], b[0]))
                text = '\n'.join((b[4] for b in blocks))
                text = re.sub('(?<=\\w)-\\s*\\n\\s*(?=\\w)', '', text)
                text = re.sub('\\s+', ' ', text).strip() + ' '
                parts.append(text)
                pages.append((offset, offset + len(text), page_no))
                offset += len(text)
            full = ''.join(parts)
            hits = []
            for node in nodes(ka['topics']):
                title_pattern = '\\s+'.join((re.escape(w) for w in node['title'].split()))
                pattern = '(?<!\\d)' + re.escape(node['number']) + '\\.?\\s+' + title_pattern
                matches = list(re.finditer(pattern, full, re.IGNORECASE))
                matches = [m for m in matches if any((a <= m.start() < b and node['page_span'][0] <= p <= node['page_span'][1] for a, b, p in pages))]
                if not matches:
                    skipped['heading_not_resolved'] += 1
                    continue
                if len(matches) != 1:
                    skipped['ambiguous_heading'] += 1
                    continue
                hits.append((matches[0].start(), matches[0].end(), node))
            hits.sort(key=lambda h: h[0])
            for i, (_, start, node) in enumerate(hits):
                if node.get('children'):
                    continue
                names = tuple(dict.fromkeys([node['title'], re.sub('^(?:Definition of (?:a |an |the )?|Types of |Categories of )', '', node['title'], flags=re.IGNORECASE)]))
                if oos_name_collision(names, documents):
                    skipped['pilot_name_or_alias_collision'] += 1
                    continue
                end = hits[i + 1][0] if i + 1 < len(hits) else len(full)
                for match in re.finditer('(?<!\\w)[A-Z][^.!?]*[.!?]', full[start:end]):
                    sentence = match.group().strip()
                    a, b = (start + match.start(), start + match.end())
                    location = next((p for x, y, p in pages if x <= a and b <= y), None)
                    if location is None or not node['page_span'][0] <= location <= node['page_span'][1] or (not 12 <= len(sentence.split()) <= 100):
                        continue
                    if '�' in sentence or re.search('\\b(?:Figure|Table)\\s+\\d', sentence):
                        continue
                    cid = 'OOS::' + node['id']
                    source = dict(concept_id=cid, sentence_id=f"{node['id']}:{location}:{a}", sentence_sha256=text_hash(sentence), source_snapshot=snapshot, section=node['breadcrumb'], source_ka=ka['id'], source_ka_name=ka['name'], pdf_page_start=location, pdf_page_end=location, extraction_offset=a, source_kind='layer_a_pdf_sentence', normalization='join line-wrap hyphens; collapse whitespace')
                    result.append(Candidate(ka['id'], (cid,), names, sentence, (source,)))
    return (result, dict(snapshot=snapshot, skipped=dict(skipped)))
