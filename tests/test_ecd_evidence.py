"""Offline G2 tests: deterministic SWEBOK evidence expansion.

They test locating, segmentation, locators and hashing. Passing them does not
show that any expanded passage is sufficient to assess a concept.
"""
import copy
import json
from pathlib import Path
import pytest
from assessment.ecd_evidence import EvidenceBundle, SourceIndex, clean, expand_concept, heading, is_page_marker, sentence_spans, verify_bundle
from assessment.ecd_spec import EcdSpec, Sentence, bundle_digest, check_spec, concept_context, load_registry
ROOT = Path(__file__).resolve().parents[1]
REGISTRY = ROOT / 'assessment/ecd_reference/reference_specs.v1.json'
COVERAGE = ROOT / 'assessment/ecd_evidence/coverage.v1.json'
COUPLING, COHESION = ('CONCEPT::Principle::0476', 'CONCEPT::Principle::0477')
ABSTRACTION, ENCAPSULATION, SEPARATION = ('CONCEPT::Principle::0471', 'CONCEPT::Principle::0474', 'CONCEPT::Principle::0475')
EQUIVALENCE_PARTITIONING, ASSERTION = ('CONCEPT::Concept::0326', 'CONCEPT::Concept::0214')
ORG_DOCS, TEST_MGMT_DOCS, DYNAMIC_DOCS = ('CONCEPT::Artifact::0029', 'CONCEPT::Artifact::0030', 'CONCEPT::Artifact::0031')
EBSE_PHASES, ERROR_GUESSING = ('CONCEPT::Concept::0332', 'CONCEPT::Concept::0345')
APPLICATION_FRAMEWORKS, ANTICIPATING_CHANGE, API = ('CONCEPT::Artifact::0002', 'CONCEPT::Concept::0148', 'CONCEPT::Concept::0204')
FEATURE_MODELS, SOFTWARE_TESTING = ('CONCEPT::Artifact::0004', 'CONCEPT::Concept::0267')

@pytest.fixture(scope='module')
def index():
    return SourceIndex.from_root(ROOT)

@pytest.fixture(scope='module')
def bundles(index):
    return {cid: expand_concept(c, index) for cid, c in index.concepts.items()}

def texts(bundle):
    return [s.text for s in bundle.sentences]

def test_identical_inputs_give_identical_bundles(index, bundles):
    fresh = SourceIndex.from_root(ROOT)
    for cid in sorted(index.concepts):
        again = expand_concept(fresh.concepts[cid], fresh)
        assert again == bundles[cid]
        assert again.record_sha256 == bundles[cid].record_sha256

def test_a_bundle_does_not_depend_on_what_was_expanded_before(bundles):
    alone = SourceIndex.from_root(ROOT)
    assert expand_concept(alone.concepts[EQUIVALENCE_PARTITIONING], alone) == bundles[EQUIVALENCE_PARTITIONING]

def test_changed_source_text_or_snapshot_changes_the_hashes(index, bundles):
    chunks = [copy.deepcopy(c) for c in index.chunks.values()]
    for c in chunks:
        if c['chunk_id'] == 'KA03_1.4':
            c['text'] = c['text'].replace('loosely or weakly coupled', 'loosely coupled')
    edited = SourceIndex(chunks, list(index.concepts.values()), {**index.snapshot, 'chunks_sha256': '0' * 64})
    changed = expand_concept(edited.concepts[COUPLING], edited)
    assert changed.bundle_sha256 != bundles[COUPLING].bundle_sha256
    assert changed.record_sha256 != bundles[COUPLING].record_sha256
    same_text = SourceIndex(list(index.chunks.values()), list(index.concepts.values()), {**index.snapshot, 'chunks_sha256': '0' * 64})
    restamped = expand_concept(same_text.concepts[COUPLING], same_text)
    assert restamped.bundle_sha256 == bundles[COUPLING].bundle_sha256
    assert restamped.record_sha256 != bundles[COUPLING].record_sha256

def test_every_bundle_verifies_against_the_local_sources(index, bundles):
    for bundle in bundles.values():
        verify_bundle(bundle, index)
        assert [s.id for s in bundle.sentences] == [f'E{i}' for i in range(1, len(bundle.sentences) + 1)]
        assert bundle.bundle_sha256 == bundle_digest(bundle.sentences)

def test_tampered_bundles_fail_verification(index, bundles):
    b = bundles[COUPLING]
    edited = [b.sentences[0].model_copy(update={'text': 'Most design methods advocate tightly coupled modules.'}), *b.sentences[1:]]
    with pytest.raises(ValueError, match='not found in source chunk'):
        verify_bundle(b.model_copy(update={'sentences': edited, 'bundle_sha256': bundle_digest(edited)}), index)
    with pytest.raises(ValueError, match='record_sha256'):
        verify_bundle(b.model_copy(update={'stratum': 'sparse'}), index)
    moved = [b.sentences[0].model_copy(update={'pdf_page_start': 200, 'pdf_page_end': 200}), *b.sentences[1:]]
    with pytest.raises(ValueError, match='page range'):
        verify_bundle(b.model_copy(update={'sentences': moved, 'bundle_sha256': bundle_digest(moved)}), index)

def test_coverage_report_is_reproducible_and_bound_to_the_sources(index):
    from scripts.report_ecd_evidence_coverage import build
    stored = json.loads(COVERAGE.read_text(encoding='utf-8'))
    assert build() == stored
    assert stored['source_snapshot'] == index.snapshot
    assert stored['totals']['concepts'] == len(index.concepts) == 516
    keys = {k for row in stored['concepts'] for k in row} | {k for row in stored['concepts'] for p in row['provenance'] for k in p}
    assert not keys & {'text', 'sentences_text', 'raw_text', 'paragraphs', 'question', 'options'}

def test_report_refuses_to_overwrite_a_different_file(tmp_path, monkeypatch):
    from scripts import report_ecd_evidence_coverage as report
    monkeypatch.setattr(report, 'OUT', tmp_path)
    (tmp_path / report.NAME).write_text('a previous report')
    with pytest.raises(ValueError, match='Refusing to overwrite'):
        report.main()
    assert (tmp_path / report.NAME).read_text() == 'a previous report'

def test_expansion_never_claims_semantic_sufficiency(bundles):
    assert set(EvidenceBundle.model_fields) >= {'semantic_sufficiency', 'stratum'}
    assert not {'assessable', 'eligible', 'sufficient', 'accepted'} & set(EvidenceBundle.model_fields)
    assert {b.semantic_sufficiency for b in bundles.values()} == {'unassessed'}

def test_unresolved_provenance_contributes_no_text(bundles):
    for bundle in bundles.values():
        for r in bundle.provenance:
            if r.outcome != 'passage':
                assert not r.sentence_ids and (not r.paragraphs)
        if bundle.outcome != 'passage':
            assert not bundle.sentences and bundle.stratum == 'insufficient'

def test_a_longer_passage_is_not_labelled_rich(bundles):
    ep = bundles[EQUIVALENCE_PARTITIONING]
    assert ep.span_words == 2 and len(ep.sentences) == 5
    assert ep.stratum == 'expandable' and ep.semantic_sufficiency == 'unassessed'

def test_coupling_is_its_own_list_item_without_cohesion(bundles):
    coupling = bundles[COUPLING]
    assert texts(coupling) == ['[PASSAGE:cdcfcb7634175ea3b015b88eef080e67bd0821414563d36dc3f9a064fb550554]].', '[PASSAGE:747a57aa9e93586dca6248d9e05c88c7a63410e000259bf90f26ac67b17cc1b9].']
    assert {(s.pdf_page_start, s.pdf_page_end) for s in coupling.sentences} == {(86, 86)}
    assert coupling.sentences[0].section == 'Software Design > 1. Software Design Fundamentals > 1.4. Software Design Principles'
    r = coupling.provenance[0]
    assert (r.rule, r.block_kind, r.anchor_role, r.section_source) == ('containing_block', 'list_item', 'subject', 'chunk_breadcrumb')
    assert not any(('ohesion' in t for t in texts(coupling)))
    assert not any(('oupl' in t for t in texts(bundles[COHESION])))

def test_neighbouring_list_items_are_not_pulled_in(bundles):
    assert not any(('Separation of interface' in t for t in texts(bundles[ENCAPSULATION])))
    assert texts(bundles[SEPARATION])[0].startswith('[PASSAGE:ec5005c925d4714a7a2f77117744efb2ba11a9d2ebfd3ea49527c86eeb33f6dc]')

def test_equivalence_partitioning_resolves_from_a_name_only_span_to_its_section(bundles):
    ep = bundles[EQUIVALENCE_PARTITIONING]
    r = ep.provenance[0]
    assert r.span == 'Equivalence partitioning' and r.rule == 'section_body' and (r.outcome == 'passage')
    assert texts(ep)[0].startswith('Equivalence partitioning involves partitioning the input domain')
    assert texts(ep)[-1].startswith('A representative test suite')
    assert (ep.sentences[0].pdf_page_start, ep.sentences[0].pdf_page_end) == (126, 127)
    assert 'specified criterion or relation' in texts(ep)[0]
    assert not any(('SOFTWARE TESTING' in t for t in texts(ep)))

def test_multiple_definitions_in_one_paragraph_are_separated(bundles):
    mgmt = bundles[TEST_MGMT_DOCS]
    assert texts(mgmt) == ['[PASSAGE:74d37dd8f6f44a0999ae227cd2f189a766bd87ef97fa742cdceb08b1fbb7aa10].']
    assert set(mgmt.provenance[0].excluded_neighbours) == {ORG_DOCS, DYNAMIC_DOCS}
    assert not any(('Test management documentation includes' in t for t in texts(bundles[ORG_DOCS])))

def test_a_paragraph_split_by_a_page_break_is_rejoined(bundles):
    abstraction = bundles[ABSTRACTION]
    s = abstraction.sentences[1]
    assert s.text.startswith('"The abstraction principle . . . helps to identify essential properties')
    assert (s.pdf_page_start, s.pdf_page_end) == (85, 86)
    assert not any(('SWEBOK' in t and 'GUIDE' in t for t in texts(abstraction)))

def test_a_span_over_a_lead_in_and_its_list_is_a_multi_block_passage(bundles):
    ebse = bundles[EBSE_PHASES]
    r = ebse.provenance[0]
    assert r.block_kind == 'multi_block' and len(r.paragraphs) == 4
    assert 'EBSE includes the following phases:' in texts(ebse)
    assert texts(ebse)[-1].startswith('Critically analyzing the evidence')

def test_construction_definition_keeps_the_source_em_dash(bundles):
    text = texts(bundles[ASSERTION])[0]
    assert '[PASSAGE:880fa266b1c7d3a2f9be738dc689c93891b6d3e8672bc42dccf577d544c6ff4b]' in text
    assert not any(('�' in s.text for b in bundles.values() for s in b.sentences))

def test_passage_segments_preserve_raw_source_text_and_offsets(index, bundles):
    r = bundles[EQUIVALENCE_PARTITIONING].provenance[0]
    raw = ''.join((seg.raw_text for para in r.paragraphs for seg in para))
    assert 'SOFTWARE TESTING 5-11' not in raw
    for para in r.paragraphs:
        for seg in para:
            assert index.chunks[seg.source_chunk_id]['text'][seg.char_start:seg.char_end] == seg.raw_text

@pytest.mark.parametrize('concept_id,outcome,detail', [(APPLICATION_FRAMEWORKS, 'name_only', 'no complete sentence'), (ANTICIPATING_CHANGE, 'heading_only', 'no body text before the next heading'), (API, 'ambiguous', 'none selected'), (FEATURE_MODELS, 'missing', 'section cannot be confirmed'), (SOFTWARE_TESTING, 'missing', 'section cannot be confirmed')])
def test_unresolved_categories_are_explicit(bundles, concept_id, outcome, detail):
    bundle = bundles[concept_id]
    assert bundle.outcome == outcome and (not bundle.sentences)
    assert detail in bundle.provenance[0].detail

def test_missing_chunk_is_reported_not_substituted(index):
    concept = {'canonical_id': 'CONCEPT::test::0001', 'name': 'Coupling', 'aliases': [], 'provenance': [{'source_chunk_id': 'KA99_9.9', 'page': 1, 'source_text_span': 'Coupling is defined'}]}
    bundle = expand_concept(concept, index)
    assert bundle.outcome == 'missing' and (not bundle.sentences)
    assert bundle.provenance[0].detail == 'source chunk not in the local corpus'

def test_relocation_is_labelled_and_only_to_a_titled_section_or_the_same_text(bundles):
    relocated = [r for b in bundles.values() for r in b.provenance if r.relocation]
    assert relocated and all((r.relocation in {'same_text_other_chunk', 'titled_section'} for r in relocated))
    assert all((r.resolved_chunk_id != r.source_chunk_id and r.detail.startswith('relocated from') for r in relocated))
    eg = bundles[ERROR_GUESSING]
    assert {(r.source_chunk_id, r.relocation) for r in eg.provenance} == {('KA05_3.3.1', None), ('KA05_8.1__part_02', 'titled_section')}
    assert len(texts(eg)) == len(set(texts(eg)))

def test_unaligned_chunks_are_the_known_chunking_anomalies(index):
    assert sorted((c for c in index.chunks if not index.parsed(c).aligned)) == ['KA03_4.2', 'KA03_4.3', 'KA03_4.6', 'KA04_3.5', 'KA05_8.2']

@pytest.mark.parametrize('line', ['SOFTWARE TESTING 5-11', '3-4 SWEBOK® GUIDE V4.0a', '# SOFTWARE TESTING 5-3', '3-16 **SWEBOK® GUIDE V4.0a**', '4-1'])
def test_page_markers_are_recognised(line):
    assert is_page_marker(line)

@pytest.mark.parametrize('line', ['Software testing 5-11 is', 'See section 3-4 for details.', '3.1.1. *Equivalence Partitioning*'])
def test_ordinary_lines_are_not_page_markers(line):
    assert not is_page_marker(line)

@pytest.mark.parametrize('line,expected', [('[PASSAGE:c79606186421432a4f24b9e57a9eb157c4ec296ff27e2cc34f6f92b239a414a5]]', ('1.4', 'Software Design Principles')), ('## 2. Software Design Processes', ('2', 'Software Design Processes')), ('[PASSAGE:299973b0b5185694c849cc8cd6abbde13a9cce05807cf0a878ad061b1665b896]]', ('5.10', 'Domain-Driven Design')), ('1.2.13 Test Effectiveness', ('1.2.13', 'Test Effectiveness')), ('1.1 *Faults vs. Failures*', ('1.1', 'Faults vs. Failures')), ('[PASSAGE:d6301b07c0d91fa8373a0a6927e15f28321596c9124d8617ebc867d11aa8a6c4]]', ('5.6', 'Component-Based Design (CBD)')), ('[PASSAGE:9fad50d9145547257801ef7802aa920090cbb04041f2e3805decb961b45bf028]', None), ('[PASSAGE:0df513b4cf617fae6937bb5c70c90c223c38cff63ee06b4fb5b65146d4b89851].)', None), ('4.2 *Structural Design Descriptions* and section', None), ('[PASSAGE:0f90db3bf41ce5d4f9e3fd54bf0a58ffd5e6a7c3c3683f459a22472c95082647].*)', None), ('1. Identifying the evidence and forming a question', None), ('2.3. Testing is done before release.', None), ('4.6. Design Rationale).', None)])
def test_headings_are_told_apart_from_cross_reference_fragments(line, expected):
    assert heading(line) == expected

def test_sentence_boundaries_respect_abbreviations_ellipses_and_brackets():
    text = clean('Tools vary, e.g. profilers. Use them vs. guessing. "The principle . . . helps" [20]. (See also X KA.) Next one.')
    parts = [text[a:b] for a, b in sentence_spans(text)]
    assert parts == ['Tools vary, e.g. profilers.', 'Use them vs. guessing.', '"The principle . . . helps" [20].', '(See also X KA.)', 'Next one.']

def test_cleaning_removes_layout_but_never_words():
    raw = '- *Coupling* is defined\n\n\n\n3-4 SWEBOK® GUIDE V4.0a\n\nas a **measure**.'
    assert clean(raw) == 'Coupling is defined as a measure.'
    assert clean('Autosar<sup>2</sup> and the 2<sup>nd</sup> <u>ISO/IEC 25010</u> <sup>[9]</sup>.') == 'Autosar and the 2nd ISO/IEC 25010 [9].'

def test_bundle_sentences_are_g1_sentences_and_bind_a_derived_spec(bundles):
    registry = load_registry(REGISTRY)
    reviewed = next((s for s in registry.specs if s.concept_id == COUPLING)).model_dump()
    bundle = bundles[COUPLING]
    derived = dict(reviewed, origin='derived', status='candidate', review=None, trace_id='trace-test-0001', spec_id='DERIVED-coupling', spec_version='1.0.0', supersedes=None, teaching_points=[], sentences=[s.model_dump() for s in bundle.sentences], bundle_sha256=bundle.bundle_sha256)
    context = concept_context(COUPLING, ROOT, current_bundle_sha256=bundle.bundle_sha256)
    assert check_spec(derived, context).passed
    assert all((isinstance(s, Sentence) for s in bundle.sentences))
    EcdSpec.model_validate(derived)

def test_reviewed_claim_evidence_is_inside_the_expanded_bundles(bundles):
    """Eight of the nine reviewed specs cite only sentences that expansion also
    finds. LO3 cites a neighbouring list item that review added deliberately."""
    outside = {}
    for spec in load_registry(REGISTRY).specs:
        found = set(texts(bundles[spec.concept_id]))
        missing = [s.id for s in spec.sentences if s.id in spec.claim_support and s.text not in found]
        if missing:
            outside[spec.spec_id] = missing
    assert outside == {'GSE-KA03-C03': ['E2']}

def test_pages_agree_with_the_pdf(bundles):
    pymupdf = pytest.importorskip('pymupdf')

    def alnum(text):
        return ''.join((ch for ch in text.casefold() if ch.isalpha()))
    checked = 0
    with pymupdf.open(ROOT / 'data/swebok-v4.pdf') as pdf:
        pages = {}
        for bundle in bundles.values():
            for s in bundle.sentences:
                probe = alnum(s.text)
                if len(probe) < 30:
                    continue
                for p in {s.pdf_page_start, s.pdf_page_end}:
                    pages.setdefault(p, alnum(pdf[p - 1].get_text()))
                if s.pdf_page_start == s.pdf_page_end:
                    assert probe[:30] in pages[s.pdf_page_start] or probe[-30:] in pages[s.pdf_page_start], (bundle.concept_id, s.id)
                    checked += 1
    assert checked > 700

def test_no_runtime_module_imports_the_expander():
    for folder in ('agents', 'api', 'learner_model', 'retrieval', 'auth', 'review'):
        for path in (ROOT / folder).rglob('*.py'):
            assert 'ecd_evidence' not in path.read_text(encoding='utf-8', errors='ignore'), path
