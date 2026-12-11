"""
LandingAI ADE (Agentic Document Extraction) adapter. Paid API - needs
LANDINGAI_API_KEY in .env. Used only in the Step 0 bake-off unless it wins
and becomes PARSER_CHOICE=landingai for Step 1.

Uses the official `landingai-ade` SDK (pip install landingai-ade), the same
client shape confirmed working in the user's own reference project
(OCR_Code_LandingAI_LlamaParse) rather than a hand-rolled REST call:

    from landingai_ade import LandingAIADE
    client = LandingAIADE(apikey=...)
    result = client.parse(document=<file object>)
    data = result.model_dump()   # {"chunks": [{"id","grounding","markdown","type"}, ...]}
    # grounding: {"page": <0-indexed int>, "box": {...}}

LandingAI ADE's box-level grounding is exactly what STEP 4/STEP 8 need for
CodeExample/UMLExample "visual provenance" if this parser wins the bake-off.

Cost: LandingAI's response doesn't reliably report a $ figure, so this
adapter falls back to the reference project's estimate of $0.30/page.
"""
from __future__ import annotations
import os
import tempfile
import time
from pathlib import Path
import fitz
from .base import ParseResult, Timer, now_iso
COST_PER_PAGE_ESTIMATE = 0.3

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

def _extract_page(chunks: list[dict], page_num: int) -> dict:
    """page_num is 1-indexed (matches the rest of this codebase); ADE's
    grounding.page is 0-indexed, so we compare against page_num - 1."""
    blocks = []
    text_parts = []
    for chunk in chunks:
        grounding = chunk.get('grounding')
        groundings = grounding if isinstance(grounding, list) else [grounding] if grounding else []
        for g in groundings:
            if not isinstance(g, dict):
                continue
            g_page = g.get('page')
            if g_page is None or g_page + 1 != page_num:
                continue
            text = chunk.get('markdown') or chunk.get('text') or ''
            box = g.get('box') or g.get('bbox')
            ctype = chunk.get('type') or chunk.get('chunk_type') or 'text'
            blocks.append({'type': 'table' if ctype == 'table' else 'figure' if ctype in ('figure', 'image') else 'text', 'bbox': box, 'text': text, 'table_rows': None})
            if text:
                text_parts.append(text)
    return {'page': page_num, 'text': '\n\n'.join(text_parts), 'blocks': blocks}

def parse_pages(pdf_path: Path, pages: list[int]) -> ParseResult:
    api_key = os.environ.get('LANDINGAI_API_KEY2', '').strip() or os.environ.get('LANDINGAI_API_KEY', '').strip()
    if not api_key:
        raise RuntimeError('Neither LANDINGAI_API_KEY nor LANDINGAI_API_KEY2 is set in .env - add one before running the LandingAI ADE arm of the bake-off.')
    try:
        from landingai_ade import LandingAIADE
    except ImportError as exc:
        raise RuntimeError('Please install landingai-ade: pip install landingai-ade') from exc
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
    client = LandingAIADE(apikey=api_key)
    with Timer() as t:
        with open(tmp_path, 'rb') as pdf_file:
            result = client.parse(document=pdf_file)
    _safe_unlink(tmp_path)
    raw = result.model_dump() if hasattr(result, 'model_dump') else result
    chunks = raw.get('chunks') or (raw.get('data') or {}).get('chunks') or []
    page_results = [_extract_page(chunks, i + 1) for i in range(len(pages))]
    for pr, orig_page in zip(page_results, pages):
        pr['page'] = orig_page
    metadata = raw.get('metadata', {}) if isinstance(raw, dict) else {}
    reported_cost = metadata.get('cost_usd') if isinstance(metadata, dict) else None
    if reported_cost is None:
        reported_cost = round(len(pages) * COST_PER_PAGE_ESTIMATE, 4)
    return {'parser': 'landingai', 'parser_model': 'landingai-ade (LandingAIADE.parse)', 'generated_at': now_iso(), 'runtime_seconds': t.elapsed, 'reported_cost': reported_cost, 'pages': page_results, 'raw_response': raw}
