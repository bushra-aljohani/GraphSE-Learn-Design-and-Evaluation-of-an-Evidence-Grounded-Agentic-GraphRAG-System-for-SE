"""
PyMuPDF parser adapter - the existing Phase 1 dependency, $0 cost, local,
no API key. Baseline in the Step 0 bake-off; also the PARSER_CHOICE=pymupdf
fallback for Step 1 if neither paid parser wins.

Reuses the same page.find_tables() approach already proven in
ingestion/parse_swebok.py for the Matrix of Topics tables.
"""
from __future__ import annotations
from pathlib import Path
import fitz
from .base import ParseResult, Timer, now_iso

def parse_pages(pdf_path: Path, pages: list[int]) -> ParseResult:
    doc = fitz.open(pdf_path)
    page_results = []
    with Timer() as t:
        for page_num in pages:
            page = doc[page_num - 1]
            blocks = []
            text_blocks = page.get_text('blocks')
            text_blocks.sort(key=lambda b: (round(b[1], 1), round(b[0], 1)))
            full_text_parts = []
            for b in text_blocks:
                x0, y0, x1, y1, text, *_ = b
                text = text.strip()
                if not text:
                    continue
                blocks.append({'type': 'text', 'bbox': [x0, y0, x1, y1], 'text': text, 'table_rows': None})
                full_text_parts.append(text)
            try:
                tables = page.find_tables()
                for tbl in tables.tables:
                    rows = tbl.extract()
                    blocks.append({'type': 'table', 'bbox': list(tbl.bbox), 'text': None, 'table_rows': rows})
            except Exception:
                pass
            page_results.append({'page': page_num, 'text': '\n\n'.join(full_text_parts), 'blocks': blocks})
    doc.close()
    return {'parser': 'pymupdf', 'parser_model': f'pymupdf {fitz.pymupdf_version}', 'generated_at': now_iso(), 'runtime_seconds': t.elapsed, 'reported_cost': 0.0, 'pages': page_results, 'raw_response': None}
