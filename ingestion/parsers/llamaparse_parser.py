"""
LlamaParse adapter (https://cloud.llamaindex.ai). Paid API - needs
LLAMA_CLOUD_API_KEY in .env. Used only in the Step 0 bake-off unless it wins
and becomes PARSER_CHOICE=llamaparse for Step 1.

Uses `llama_parse.LlamaParse` (an alias of `llama_cloud_services.parse.base.LlamaParse`
in the installed llama-cloud-services==0.6.54) - the high-level, documented
client. NOTE: the user's own reference project (OCR_Code_LandingAI_LlamaParse)
used a lower-level `llama_cloud.LlamaCloud` client instead; that class does
not exist in the `llama-cloud` version actually installed here (0.1.35, a
generated low-level API client with no such facade) - `llama_parse.LlamaParse`
is what's confirmed importable and working in this environment.

LlamaParse's API takes a whole PDF, not an arbitrary page list, so this
adapter first extracts the requested pages into a temporary subset PDF (via
PyMuPDF, $0 cost, purely mechanical) and sends that subset. Page numbers in
the returned ParseResult are remapped back to the ORIGINAL document's page
numbers so they line up with data/swebok_structure.json page_span values.
"""
from __future__ import annotations
import os
import tempfile
import time
from pathlib import Path
import fitz
from .base import ParseResult, Timer, now_iso
PAGE_SEP = '\n\n<<<GRAPHSE_PAGE_BREAK>>>\n\n'

def _safe_unlink(path: str, attempts: int=5, delay: float=0.3):
    """Windows sometimes holds a brief lock on a just-used temp file (AV
    scan, SDK's own file handle not yet released) - retry instead of
    failing the whole bake-off case over a cleanup step."""
    for i in range(attempts):
        try:
            os.unlink(path)
            return
        except PermissionError:
            if i == attempts - 1:
                return
            time.sleep(delay)

def parse_pages(pdf_path: Path, pages: list[int]) -> ParseResult:
    api_key = os.environ.get('LLAMA_CLOUD_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('LLAMA_CLOUD_API_KEY is not set in .env - add it before running the LlamaParse arm of the bake-off.')
    from llama_parse import LlamaParse
    src = fitz.open(pdf_path)
    subset = fitz.open()
    for page_num in pages:
        subset.insert_pdf(src, from_page=page_num - 1, to_page=page_num - 1)
    src.close()
    tmp = tempfile.NamedTemporaryFile(suffix='.pdf', delete=False)
    tmp_path = tmp.name
    tmp.close()
    subset.save(tmp_path)
    subset.close()
    parser = LlamaParse(api_key=api_key, result_type='markdown', page_separator=PAGE_SEP)
    with Timer() as t:
        documents = parser.load_data(tmp_path)
    _safe_unlink(tmp_path)
    if len(documents) == len(pages):
        page_texts = [d.text for d in documents]
    else:
        full_markdown = '\n'.join((d.text for d in documents))
        page_texts = full_markdown.split(PAGE_SEP)
    page_results = []
    for i, page_num in enumerate(pages):
        text = page_texts[i].strip() if i < len(page_texts) else ''
        page_results.append({'page': page_num, 'text': text, 'blocks': [{'type': 'text', 'bbox': None, 'text': text, 'table_rows': None}]})
    estimated_cost = round(len(pages) * 3 * 0.00125, 4)
    return {'parser': 'llamaparse', 'parser_model': 'llamaparse (result_type=markdown)', 'generated_at': now_iso(), 'runtime_seconds': t.elapsed, 'reported_cost': estimated_cost, 'pages': page_results, 'raw_response': {'num_documents': len(documents)}}
