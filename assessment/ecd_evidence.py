"""Phase 1 deterministic SWEBOK evidence expansion (G2).

Offline only: no agents, database, network or model calls, and nothing at
runtime imports this module yet. It resolves a concept's graph provenance (short
text spans in a SWEBOK chunk) to the bounded source passage that contains them,
splits that passage into numbered evidence sentences E1..En, and hashes them with
the G1 ``bundle_digest`` so a specification can bind to the bundle (V2, V8).

Expansion LOCATES text; it does not judge it. A longer passage is not evidence
that a concept can be assessed: every bundle says
``semantic_sufficiency: "unassessed"``. Provenance that cannot be resolved
(missing, ambiguous, heading-only, name-only) contributes no sentences; text and
locators are never invented or substituted.

Rules, in order:
1. Parsing. Each chunk is split into units (heading, page marker, paragraph,
   list item, quote, table, citation). A paragraph broken by a page break is
   rejoined when the previous unit has no sentence end and the next starts in
   lower case or completes an open parenthesis.
2. Pages. Each running header/footer marks one page break. If the number of
   markers equals the chunk's page span, each sentence gets its own page range;
   otherwise it gets the chunk's whole range (``page_resolution``).
3. Sections. Chunk text overlaps neighbouring sections. A block's section is the
   chunk's breadcrumb only inside the chunk's own section (after its heading, or
   from the start of a continuation part). After another heading, it is the
   breadcrumb that heading has elsewhere in the corpus, if exactly one exists.
   Otherwise the block has no section and cannot be cited. The provenance is
   then relocated only to the one other chunk holding the same text on the same
   PDF page under a confirmed section, or else to the one section titled by the
   concept; the relocation is recorded. Nothing else is substituted.
4. Section rule. If the concept's name or span is the title of a section in the
   chunk, the passage is that section's body (bounded), minus list items whose
   subject is another concept.
5. Block rule. Otherwise the passage is the paragraph or list item containing the
   span. Neighbouring list items are never included. Inside a block, a sentence
   whose subject is another graph concept from the same chunk (and which does
   not mention the target) ends the passage on that side. Long blocks are cut
   to a window round the span.
6. Ambiguity. A span found in several blocks is narrowed to the chunk's own
   section, then to blocks where it is the sentence subject; if several remain,
   it is ``ambiguous``. Graph-recorded pages are not used: they disagree with the
   PDF for some concepts.
7. Form. A resolved passage with no complete sentence (a list fragment or bare
   phrase) is ``name_only`` and contributes no sentences.
"""
from __future__ import annotations
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from pydantic import Field
from assessment.ecd_spec import MIN_SENTENCE_WORDS, Sentence, bundle_digest
from assessment.foundation import Contract, digest
EXPANDER_VERSION = '1.0.0'
MAX_BLOCK_SENTENCES = 8
WINDOW_BEFORE, WINDOW_AFTER = (1, 3)
MAX_SECTION_SENTENCES = 10
RICH_SPAN_WORDS = MIN_SENTENCE_WORDS
Outcome = Literal['passage', 'ambiguous', 'heading_only', 'name_only', 'missing']
Rule = Literal['section_body', 'containing_block', 'block_window']
Stratum = Literal['rich', 'expandable', 'sparse', 'insufficient']
PageResolution = Literal['per_page_marker', 'chunk_range']
_MARKER_LINE = re.compile('(?:[A-Z][A-Z &,/-]+ \\d+-\\d+|\\d+-\\d+(?: SWEBOK\\W{0,2} GUIDE V\\d\\.\\d\\w?)?)')
_HASH_HEADING = re.compile('^#{1,6}\\s+(.*)$')
_NUMBER_LINE = re.compile('^(\\d+(?:\\.\\d+)*)(\\.?)\\s+(.*)$')
_PLAIN_TITLE = re.compile('[A-Z][^*,.;:()]{1,80}')
_CITATION = re.compile('^\\s*(?:(?:<sup>\\s*)?\\[[^\\]]*\\](?:\\s*</sup>)?[\\s,;]*)+$')
_STUB = re.compile('^\\s*#+\\s*$')
_LIST_MARKER = re.compile('^[ \\t]*(?:[-•]|\\*(?=\\s))[ \\t]+(?:o[ \\t]+)?')
_QUOTE_MARKER = re.compile('^[ \\t]*>[ \\t]?', re.MULTILINE)
_FOOTNOTE = re.compile('<sup>\\s*\\d+\\s*</sup>')
_HTML_TAG = re.compile('</?(?:sup|u|br)\\s*/?>')
_TERMINAL = re.compile('[.!?:]["\')\\]]*$')
_SENTENCE_END = re.compile('[.!?]["\')\\]]*$')
_BOUNDARY = re.compile('[.!?]["\')\\]]*\\s+(?=[A-Z"(])')
_ABBREVIATIONS = ('e.g', 'i.e', 'cf', 'vs', 'al', 'fig', 'no', 'dr', 'mr', 'ms', 'st', 'approx', 'ca', 'sec', 'ch', 'ref')

def is_page_marker(line: str) -> bool:
    """A running header/footer line, e.g. 'SOFTWARE TESTING 5-11',
    '3-4 SWEBOK GUIDE V4.0a' (with or without emphasis or '#'), or '4-1'."""
    core = line.strip().lstrip('#').replace('*', '').strip()
    return bool(core) and bool(_MARKER_LINE.fullmatch(core))

def clean(text: str) -> str:
    """Evidence and comparison form: page markers, quote/list markers, emphasis,
    numeric footnote superscripts and HTML tags removed (tag content kept),
    whitespace collapsed. Words are never changed."""
    lines = [_LIST_MARKER.sub('', l) for l in text.splitlines() if not is_page_marker(l)]
    text = _QUOTE_MARKER.sub('', '\n'.join(lines))
    text = _HTML_TAG.sub('', _FOOTNOTE.sub('', text.replace('<br/>', ' ')))
    return ' '.join(text.replace('*', '').split())

def _fold(text: str) -> str:
    return clean(text).casefold().replace('-', ' ')

def _strip_marks(text: str) -> str:
    """Heading title without emphasis, superscripts or citations."""
    text = re.sub('<[^>]*>', '', text)
    text = re.sub('\\[[^\\]]*(?:\\]|$)', '', text)
    return ' '.join(text.replace('*', '').split())

def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Deterministic sentence boundaries in cleaned text: '.', '!' or '?'
    (optionally followed by a closing quote or bracket), whitespace, then a
    capital, quote or bracket. Not after common abbreviations, initials or an
    ellipsis."""
    spans, start = ([], 0)
    for m in _BOUNDARY.finditer(text):
        before = text[start:m.start()].split()
        last = before[-1].casefold().rstrip('.') if before else ''
        if last in _ABBREVIATIONS or re.fullmatch('[a-z]', last) or text[max(0, m.start() - 2):m.start() + 1] == '. .':
            continue
        spans.append((start, m.start() + len(m.group(0).rstrip())))
        start = m.end()
    if text[start:].strip():
        spans.append((start, len(text)))
    return spans

def heading(line: str) -> tuple[str | None, str] | None:
    """(number, title) when the line is a section heading, else None.

    Accepted: '## 2. Software Design Processes', '[PASSAGE:8c5f59d60d411162de23c222645f73bd88830403ea8ac5be66b60edb1e41ea00]]', '5.10. Domain-Driven Design*', '1.2.13 Test
    Effectiveness'. Rejected: cross-reference fragments such as '4.6 *Design
    Rationale*). These work products ...' or '3.5 Reuse in Construction, ...'."""
    s = line.strip()
    m = _HASH_HEADING.match(s)
    if m:
        body = _strip_marks(m.group(1))
        n = _NUMBER_LINE.match(body)
        if n:
            return (n.group(1), n.group(3).strip())
        return (None, body) if body else None
    m = _NUMBER_LINE.match(s)
    if not m:
        return None
    number, dot, rest = m.groups()
    title = _strip_marks(rest)
    if not title or len(title) > 100 or (not title[0].isupper()):
        return None
    if title.endswith('.') or title.count(')') > title.count('('):
        return None
    emphasised = bool(re.fullmatch('\\*{1,2}[^*]+\\*{1,2}', re.sub('<[^>]*>|\\[[^\\]]*(?:\\]|$)', '', rest).strip()))
    multi_level = '.' in number
    if multi_level and dot or emphasised:
        return (number, title)
    if multi_level and '*' not in rest and _PLAIN_TITLE.fullmatch(title):
        return (number, title)
    return None

@dataclass
class Segment:
    start: int
    end: int
    page_start: int
    page_end: int

@dataclass
class Block:
    kind: str
    segments: list[Segment] = field(default_factory=list)
    section: str | None = None
    section_source: str | None = None
    own: bool = False
    number: str | None = None
    title: str | None = None

@dataclass
class ParsedChunk:
    chunk: dict
    blocks: list[Block]
    page_resolution: PageResolution
    own_heading: Block | None
    aligned: bool
    _texts: dict = field(default_factory=dict)

    def raw(self, seg: Segment) -> str:
        return self.chunk['text'][seg.start:seg.end]

    def text(self, block: Block) -> str:
        if id(block) not in self._texts:
            self._texts[id(block)] = ' '.join((clean(self.raw(s)) for s in block.segments))
        return self._texts[id(block)]

    def under(self, head: Block) -> list[Block]:
        """Body blocks after a heading, up to the next heading."""
        i = self.blocks.index(head) + 1
        out = []
        while i < len(self.blocks) and self.blocks[i].kind != 'heading':
            if self.blocks[i].kind in ('paragraph', 'list_item', 'quote'):
                out.append(self.blocks[i])
            i += 1
        return out

def _units(text: str):
    """Yield (kind, start, end). Blank lines separate units; inside a block, a
    list marker, heading, page marker or citation line starts a new unit."""
    for block in re.finditer('[^\\n]+(?:\\n[^\\n]+)*', text):
        pos, current = (block.start(), None)
        for line in block.group(0).split('\n'):
            start, end = (pos, pos + len(line))
            pos = end + 1
            if not line.strip() or _STUB.match(line):
                continue
            if is_page_marker(line):
                kind = 'page_marker'
            elif _CITATION.match(line):
                if current and current[0] == 'heading':
                    current[2] = end
                    continue
                kind = 'citation'
            elif heading(line):
                kind = 'heading'
            elif _LIST_MARKER.match(line):
                kind = 'list_item'
            elif line.lstrip().startswith('>'):
                kind = 'quote'
            elif line.lstrip().startswith('|'):
                kind = 'table'
            elif current and current[0] in ('paragraph', 'list_item', 'quote'):
                current[2] = end
                continue
            else:
                kind = 'paragraph'
            if current:
                yield tuple(current)
            current = [kind, start, end]
        if current:
            yield tuple(current)

def section_paths(chunks: list[dict]) -> dict[tuple[str, str], str | None]:
    """(number, folded title) -> breadcrumb prefix, from every chunk breadcrumb.
    None marks a key that maps to more than one path."""
    paths: dict[tuple[str, str], str | None] = {}
    for c in chunks:
        parts = [p.strip() for p in c['breadcrumb'].split('>')]
        for i, part in enumerate(parts):
            m = _NUMBER_LINE.match(part)
            if m:
                key, path = ((m.group(1), _fold(m.group(3))), ' > '.join(parts[:i + 1]))
                paths[key] = path if paths.get(key, path) == path else None
    return paths

def parse_chunk(chunk: dict, paths: dict[tuple[str, str], str | None]) -> ParsedChunk:
    text = chunk['text']
    units = list(_units(text))
    per_page = sum((u[0] == 'page_marker' for u in units)) == chunk['page_end'] - chunk['page_start']
    page = chunk['page_start']
    blocks: list[Block] = []
    for kind, start, end in units:
        if kind == 'page_marker':
            page += 1 if per_page else 0
            continue
        if kind == 'citation':
            continue
        p0, p1 = (page, page) if per_page else (chunk['page_start'], chunk['page_end'])
        seg = Segment(start, end, p0, p1)
        prev = blocks[-1] if blocks else None
        before = clean(text[prev.segments[-1].start:prev.segments[-1].end]) if prev else ''
        if kind == 'paragraph' and prev and (prev.kind in ('paragraph', 'list_item', 'quote')) and (not _TERMINAL.search(before)) and (clean(text[start:end])[:1].islower() or before.count('(') > before.count(')') or re.fullmatch('\\d+(?:\\.\\d+)*\\.?\\)?\\.?', clean(text[start:end]))):
            prev.segments.append(seg)
            continue
        block = Block(kind, [seg])
        if kind == 'heading':
            block.number, block.title = heading(text[start:end].split('\n')[0])
        blocks.append(block)
    own_number = chunk['node_id'].split('::', 1)[1]
    own_heading = next((b for b in blocks if b.kind == 'heading' and b.number == own_number), None)
    continuation = own_heading is None and chunk.get('part_index', 1) > 1
    current = (chunk['breadcrumb'], 'chunk_breadcrumb', True) if continuation else (None, None, False)
    for b in blocks:
        if b.kind == 'heading':
            if b is own_heading:
                current = (chunk['breadcrumb'], 'chunk_breadcrumb', True)
            else:
                path = paths.get((b.number, _fold(b.title))) if b.number else None
                current = (path, 'heading_breadcrumb' if path else None, False)
        b.section, b.section_source, b.own = current
    return ParsedChunk(chunk, blocks, 'per_page_marker' if per_page else 'chunk_range', own_heading, own_heading is not None or continuation)

class PassageSegment(Contract):
    """Exact source location of one piece of a passage; raw text preserved."""
    source_chunk_id: str
    char_start: int = Field(ge=0)
    char_end: int = Field(gt=0)
    pdf_page_start: int = Field(gt=0)
    pdf_page_end: int = Field(gt=0)
    raw_text: str

class ProvenanceResolution(Contract):
    source_chunk_id: str
    resolved_chunk_id: str | None
    recorded_page: int | None
    span: str
    outcome: Outcome
    detail: str
    rule: Rule | None = None
    relocation: Literal['same_text_other_chunk', 'titled_section'] | None = None
    section: str | None = None
    section_source: Literal['chunk_breadcrumb', 'heading_breadcrumb'] | None = None
    block_kind: str | None = None
    anchor_role: Literal['subject', 'mention'] | None = None
    page_resolution: PageResolution | None = None
    paragraphs: list[list[PassageSegment]] = Field(default_factory=list)
    sentence_ids: list[str] = Field(default_factory=list)
    excluded_neighbours: list[str] = Field(default_factory=list)
    truncated: bool = False

class EvidenceBundle(Contract):
    bundle_schema: Literal['1.0.0']
    expander_version: str
    concept_id: str
    concept_name: str
    ka_id: str | None
    source_snapshot: dict[str, str]
    outcome: Outcome
    provenance: list[ProvenanceResolution]
    sentences: list[Sentence]
    bundle_sha256: str
    span_words: int
    complete_sentences: int
    stratum: Stratum
    semantic_sufficiency: Literal['unassessed']
    record_sha256: str

def _record_digest(body: dict) -> str:
    return digest(json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(',', ':')))

class SourceIndex:
    """Local chunks and graph export, parsed once. In-memory lookups only."""

    def __init__(self, chunks: list[dict], concepts: list[dict], snapshot: dict[str, str]):
        self.chunks = {c['chunk_id']: c for c in chunks}
        self.order = {c['chunk_id']: i for i, c in enumerate(chunks)}
        self.concepts = {c['canonical_id']: c for c in concepts}
        self.snapshot = dict(snapshot)
        self.paths = section_paths(chunks)
        self._parsed: dict[str, ParsedChunk] = {}
        self.by_chunk: dict[str, list[dict]] = {}
        for c in sorted(concepts, key=lambda c: c['canonical_id']):
            for p in c['provenance']:
                self.by_chunk.setdefault(p['source_chunk_id'], []).append(c)

    @classmethod
    def from_root(cls, root: Path) -> 'SourceIndex':
        chunk_path, graph_path = (root / 'data/chunks_pilot.jsonl', root / 'data/approved_for_neo4j.jsonl')
        chunks = [json.loads(l) for l in chunk_path.read_text(encoding='utf-8').splitlines() if l.strip()]
        concepts = [n for n in (json.loads(l) for l in graph_path.read_text(encoding='utf-8').splitlines() if l.strip()) if 'canonical_id' in n]
        snapshot = {'chunks_sha256': hashlib.sha256(chunk_path.read_bytes()).hexdigest(), 'graph_sha256': hashlib.sha256(graph_path.read_bytes()).hexdigest()}
        return cls(chunks, concepts, snapshot)

    def parsed(self, chunk_id: str) -> ParsedChunk:
        if chunk_id not in self._parsed:
            self._parsed[chunk_id] = parse_chunk(self.chunks[chunk_id], self.paths)
        return self._parsed[chunk_id]

def _complete(text: str) -> bool:
    return len(text.split()) >= MIN_SENTENCE_WORDS and bool(_SENTENCE_END.search(text))

def _starts_with(sentence: str, name: str) -> bool:
    """The name is in the sentence's subject position (after an optional
    one-word connective such as 'Finally,' and an article)."""
    s = re.sub('^(?:\\w+,\\s+)?(?:(?:an?|the)\\s+)?', '', _fold(sentence))
    n = _fold(name)
    return bool(n) and s.startswith(n) and (len(s) == len(n) or not s[len(n)].isalnum())

def _find(haystack: str, needle: str) -> int:
    i = haystack.find(needle)
    return i if i >= 0 else haystack.casefold().find(needle.casefold())

def _terms(concept: dict) -> list[str]:
    return [t for t in [concept['name'], *(concept.get('aliases') or [])] if t and t.strip()]

def _titles(title: str) -> set[str]:
    """A title such as 'Attitudes/Egoless Programming' names each alternative."""
    return {_fold(title)} | {_fold(t) for t in title.split('/') if t.strip()}

def _neighbour(sentence: str, concept: dict, index: SourceIndex, chunk_ids: tuple[str, ...]) -> str | None:
    """Id of another concept from the same chunk that is this sentence's subject,
    when the sentence does not also refer to the target concept."""
    own = [_fold(t) for t in _terms(concept)] + [_fold(p['source_text_span']) for p in concept['provenance']]
    folded = _fold(sentence)
    if any((t and t in folded for t in own)):
        return None
    for cid in chunk_ids:
        for other in index.by_chunk.get(cid, []):
            if other['canonical_id'] != concept['canonical_id'] and any((_starts_with(sentence, t) for t in _terms(other))):
                return other['canonical_id']
    return None

def _block_sentences(pc: ParsedChunk, block: Block) -> list[tuple[str, int, int, int, int]]:
    """(text, page_start, page_end, offset_start, offset_end) over the block's cleaned text."""
    parts = [(clean(pc.raw(s)), s) for s in block.segments]
    bounds, pos = ([], 0)
    for t, s in parts:
        bounds.append((pos, pos + len(t), s))
        pos += len(t) + 1
    text = ' '.join((t for t, _ in parts))
    out = []
    for a, b in sentence_spans(text):
        segs = [s for lo, hi, s in bounds if lo < b and a < hi] or [bounds[-1][2]]
        out.append((text[a:b].strip(), segs[0].page_start, segs[-1].page_end, a, b))
    return out

def _window(sentences, anchors: list[int], concept, index, chunk_ids):
    """Bounded run of sentence indexes round the anchors, cut at neighbours."""
    lo, hi = (min(anchors), max(anchors))
    if len(sentences) > MAX_BLOCK_SENTENCES:
        start, end = (max(0, lo - WINDOW_BEFORE), min(len(sentences), hi + 1 + WINDOW_AFTER))
    else:
        start, end = (0, len(sentences))
    truncated = start > 0 or end < len(sentences)
    excluded = []
    for i in range(lo - 1, start - 1, -1):
        n = _neighbour(sentences[i][0], concept, index, chunk_ids)
        if n:
            excluded.append(n)
            start = i + 1
            break
    for i in range(hi + 1, end):
        n = _neighbour(sentences[i][0], concept, index, chunk_ids)
        if n:
            excluded.append(n)
            end = i
            break
    return (list(range(start, end)), 'block_window' if truncated else 'containing_block', sorted(set(excluded)))

@dataclass
class _Piece:
    block: Block
    sentences: list[tuple[str, int, int]]

def _section_body(pc: ParsedChunk, head: Block, concept, index, chunk_ids):
    pieces, count, excluded, truncated = ([], 0, [], False)
    for b in pc.under(head):
        sents = _block_sentences(pc, b)
        if b.kind == 'list_item' and sents:
            n = _neighbour(sents[0][0], concept, index, chunk_ids)
            if n:
                excluded.append(n)
                continue
        room = MAX_SECTION_SENTENCES - count
        if room <= 0:
            truncated = True
            break
        if len(sents) > room:
            sents, truncated = (sents[:room], True)
        pieces.append(_Piece(b, [s[:3] for s in sents]))
        count += len(sents)
    return (pieces, sorted(set(excluded)), truncated)

def _resolve(concept: dict, prov: dict, index: SourceIndex, chunk_id: str | None=None, pages: set[int] | None=None):
    """Resolve one provenance record in one chunk. Returns (fields, pieces).
    ``pages`` restricts the match to the same physical text when relocating."""
    recorded, span = (prov['source_chunk_id'], prov['source_text_span'])
    chunk_id = chunk_id or recorded
    base = dict(source_chunk_id=recorded, resolved_chunk_id=chunk_id, recorded_page=prov.get('page'), span=span)
    if chunk_id not in index.chunks:
        return (dict(base, resolved_chunk_id=None, outcome='missing', detail='source chunk not in the local corpus'), [])
    needle = clean(span)
    if not needle:
        return (dict(base, outcome='missing', detail='empty provenance span'), [])
    pc = index.parsed(chunk_id)
    base['page_resolution'] = pc.page_resolution
    chunk_ids = tuple(dict.fromkeys((recorded, chunk_id)))
    names = {_fold(t) for t in _terms(concept)} | {_fold(span)}
    titled = [] if pages else [b for b in pc.blocks if b.kind == 'heading' and b.section and b.title and _titles(b.title) & names]
    titled.sort(key=lambda b: not b.own)
    if titled:
        head = titled[0]
        where = dict(section=head.section, section_source=head.section_source)
        if not pc.under(head):
            return (dict(base, **where, outcome='heading_only', detail='section title has no body text before the next heading'), [])
        pieces, excluded, truncated = _section_body(pc, head, concept, index, chunk_ids)
        return (dict(base, **where, outcome='passage', detail='concept is the title of its section', rule='section_body', block_kind='section', anchor_role='subject', excluded_neighbours=excluded, truncated=truncated), pieces)
    body = [b for b in pc.blocks if b.kind in ('paragraph', 'list_item', 'quote')]
    hits = [b for b in body if _find(pc.text(b), needle) >= 0]
    located = [b for b in hits if b.section and (not pages or _pages([b]) & pages)]
    if not hits:
        run = _run_hit(pc, re.sub('\\s-\\s+(?=[A-Z])', ' ', needle))
        if run:
            pieces = [_Piece(b, [s[:3] for s in _block_sentences(pc, b)]) for b in run]
            return (dict(base, section=run[0].section, section_source=run[0].section_source, outcome='passage', detail=f'span covers {len(run)} consecutive blocks', rule='containing_block', block_kind='multi_block', anchor_role='subject'), pieces)
    if not located:
        reason = 'span is only in text whose section cannot be confirmed' if hits else 'span is only in a heading' if any((b.kind == 'heading' and _find(b.title or '', needle) >= 0 for b in pc.blocks)) else 'span is only in a table' if any((b.kind == 'table' and _find(pc.text(b), needle) >= 0 for b in pc.blocks)) else 'span not found in the chunk'
        outcome = 'heading_only' if reason == 'span is only in a heading' else 'missing'
        if chunk_id != recorded or reason == 'span not found in the chunk':
            return (dict(base, outcome=outcome, detail=reason), [])
        origin = hits or [b for b in pc.blocks if b.kind in ('heading', 'table') and _find(b.title if b.kind == 'heading' else pc.text(b), needle) >= 0]
        at = _pages(origin)
        for relocation, owners, limit in (('same_text_other_chunk', [c for c in index.chunks if c != chunk_id and _same_text(index.parsed(c), needle, at)], at), ('titled_section', [c for c in index.chunks if c != chunk_id and _titled(index.parsed(c), names)], None)):
            if len(owners) == 1:
                fields, pieces = _resolve(concept, prov, index, chunk_id=owners[0], pages=limit)
                return (dict(fields, relocation=relocation, detail=f"relocated from {recorded} ({reason}); {fields['detail']}"), pieces)
            if len(owners) > 1:
                return (dict(base, outcome='ambiguous', detail=f'{reason}; {len(owners)} chunks qualify ({relocation}); none selected'), [])
        return (dict(base, outcome=outcome, detail=f'{reason}; no other chunk holds the same text or titles the concept'), [])
    candidates, how = (located, 'unique')
    for label, keep in (('own section', lambda b: b.own), ('subject position', lambda b: any((_starts_with(s[0], span) for s in _block_sentences(pc, b))))):
        if len(candidates) == 1:
            break
        narrowed = [b for b in candidates if keep(b)]
        if narrowed:
            candidates, how = (narrowed, label)
    if len(candidates) > 1:
        return (dict(base, outcome='ambiguous', detail=f'span occurs in {len(candidates)} blocks; none selected'), [])
    block = candidates[0]
    sents = _block_sentences(pc, block)
    at = _find(pc.text(block), needle)
    anchors = [i for i, s in enumerate(sents) if s[3] < at + len(needle) and at < s[4]]
    keep, rule, excluded = _window(sents, anchors, concept, index, chunk_ids)
    role = 'subject' if any((_starts_with(sents[i][0], t) for i in anchors for t in [span, *_terms(concept)])) else 'mention'
    return (dict(base, section=block.section, section_source=block.section_source, outcome='passage', detail='located' if how == 'unique' else f'selected by {how}', rule=rule, block_kind=block.kind, anchor_role=role, excluded_neighbours=excluded, truncated=rule == 'block_window'), [_Piece(block, [sents[i][:3] for i in keep])])

def _run_hit(pc: ParsedChunk, needle: str, max_blocks: int=MAX_BLOCK_SENTENCES) -> list[Block] | None:
    """Shortest run of consecutive body blocks in one located section whose
    joined text contains the span."""
    blocks = pc.blocks
    for i, first in enumerate(blocks):
        if first.kind not in ('paragraph', 'list_item', 'quote') or not first.section:
            continue
        run, text = ([], '')
        for b in blocks[i:i + max_blocks]:
            if b.kind not in ('paragraph', 'list_item', 'quote') or b.section != first.section:
                break
            run.append(b)
            text = f'{text} {pc.text(b)}'.strip()
            if len(run) > 1 and _find(text, needle) >= 0:
                rest = ' '.join((pc.text(r) for r in run[1:]))
                if _find(rest, needle) < 0:
                    return run
                break
    return None

def _pages(blocks: list[Block]) -> set[int]:
    return {p for b in blocks for s in b.segments for p in range(s.page_start, s.page_end + 1)}

def _same_text(pc: ParsedChunk, needle: str, pages: set[int]) -> bool:
    """The chunk holds the span on one of the same PDF pages, under a confirmed section."""
    return any((b.section and b.kind in ('paragraph', 'list_item', 'quote') and _pages([b]) & pages and (_find(pc.text(b), needle) >= 0) for b in pc.blocks))

def _titled(pc: ParsedChunk, names: set[str]) -> bool:
    """The chunk has a confirmed section titled by the concept."""
    return any((b.kind == 'heading' and b.section and b.title and _titles(b.title) & names for b in pc.blocks))

def expand_concept(concept: dict, index: SourceIndex) -> EvidenceBundle:
    """Deterministic evidence bundle for one graph concept."""
    resolutions, sentences, ids_by_key = ([], [], {})
    ordered = sorted(concept['provenance'], key=lambda p: (index.order.get(p['source_chunk_id'], len(index.order)), p['source_chunk_id'], p['source_text_span'], p.get('page') or 0))
    for prov in ordered:
        fields, pieces = _resolve(concept, prov, index)
        rows = [(fields['resolved_chunk_id'], piece.block.section, *s) for piece in pieces for s in piece.sentences]
        if fields['outcome'] == 'passage' and (not any((_complete(r[2]) for r in rows))):
            fields = dict(fields, outcome='name_only', rule=None, relocation=None, anchor_role=None, excluded_neighbours=[], truncated=False, detail=f"{fields['detail']}; the located text has no complete sentence")
            pieces, rows = ([], [])
        ids = []
        for chunk_id, section, text, p0, p1 in rows:
            key = (chunk_id, section, text, p0, p1)
            if key not in ids_by_key:
                ids_by_key[key] = f'E{len(sentences) + 1}'
                sentences.append(Sentence(id=ids_by_key[key], text=text, source_chunk_id=chunk_id, section=section, pdf_page_start=p0, pdf_page_end=p1))
            ids.append(ids_by_key[key])
        paragraphs = []
        if pieces:
            pc = index.parsed(fields['resolved_chunk_id'])
            paragraphs = [[PassageSegment(source_chunk_id=pc.chunk['chunk_id'], char_start=s.start, char_end=s.end, pdf_page_start=s.page_start, pdf_page_end=s.page_end, raw_text=pc.raw(s)) for s in piece.block.segments] for piece in pieces]
        resolutions.append(ProvenanceResolution(**fields, paragraphs=paragraphs, sentence_ids=list(dict.fromkeys(ids))))
    outcomes = {r.outcome for r in resolutions}
    outcome = next((o for o in ('passage', 'ambiguous', 'heading_only', 'name_only') if o in outcomes), 'missing')
    complete = sum((_complete(s.text) for s in sentences))
    span_words = max((len(clean(p['source_text_span']).split()) for p in concept['provenance']), default=0)
    if outcome != 'passage':
        stratum = 'insufficient'
    elif span_words >= RICH_SPAN_WORDS:
        stratum = 'rich'
    else:
        stratum = 'expandable' if complete >= 2 else 'sparse'
    ka = next((index.chunks[p['source_chunk_id']]['ka_id'] for p in ordered if p['source_chunk_id'] in index.chunks), None)
    body = dict(bundle_schema='1.0.0', expander_version=EXPANDER_VERSION, concept_id=concept['canonical_id'], concept_name=concept['name'], ka_id=ka, source_snapshot=index.snapshot, outcome=outcome, provenance=[r.model_dump() for r in resolutions], sentences=[s.model_dump() for s in sentences], bundle_sha256=bundle_digest(sentences), span_words=span_words, complete_sentences=complete, stratum=stratum, semantic_sufficiency='unassessed')
    return EvidenceBundle.model_validate({**body, 'record_sha256': _record_digest(body)})

def verify_bundle(bundle: EvidenceBundle, index: SourceIndex) -> None:
    """Each sentence occurs in its chunk's cleaned text, within the chunk's pages,
    under a section the chunk's parse confirms; each passage segment equals the
    raw chunk text; both hashes hold."""
    for s in bundle.sentences:
        chunk = index.chunks[s.source_chunk_id]
        if s.text not in clean(chunk['text']):
            raise ValueError(f'{bundle.concept_id} {s.id}: sentence not found in source chunk {s.source_chunk_id}')
        if not chunk['page_start'] <= s.pdf_page_start <= s.pdf_page_end <= chunk['page_end']:
            raise ValueError(f'{bundle.concept_id} {s.id}: page range outside source chunk')
        if s.section not in {b.section for b in index.parsed(s.source_chunk_id).blocks if b.section}:
            raise ValueError(f'{bundle.concept_id} {s.id}: section is not confirmed by the source chunk')
    for r in bundle.provenance:
        for para in r.paragraphs:
            for seg in para:
                if index.chunks[seg.source_chunk_id]['text'][seg.char_start:seg.char_end] != seg.raw_text:
                    raise ValueError(f'{bundle.concept_id}: passage segment does not match the source text')
    if bundle_digest(bundle.sentences) != bundle.bundle_sha256:
        raise ValueError(f'{bundle.concept_id}: bundle_sha256 does not match its sentences')
    if _record_digest(bundle.model_dump(exclude={'record_sha256'})) != bundle.record_sha256:
        raise ValueError(f'{bundle.concept_id}: record_sha256 does not match the bundle')

def contiguous_pairs(bundle: EvidenceBundle, index: SourceIndex) -> list[list[str]]:
    """Pairs of consecutive bundle sentences that are adjacent in ONE source
    passage: same chunk and section, and the source's cleaned text contains them
    back to back. Used only for V4's pronoun-continuation exception (G1 1.1.0)."""
    pairs = []
    for a, b in zip(bundle.sentences, bundle.sentences[1:]):
        if a.source_chunk_id == b.source_chunk_id and a.section == b.section:
            if f'{a.text} {b.text}' in clean(index.chunks[a.source_chunk_id]['text']):
                pairs.append([a.id, b.id])
    return pairs
