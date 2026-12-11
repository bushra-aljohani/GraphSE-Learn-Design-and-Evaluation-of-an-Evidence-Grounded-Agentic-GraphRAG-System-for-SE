"""
Common interface for the Step 0 parser bake-off (PyMuPDF vs LlamaParse vs
LandingAI ADE) and Step 1 (parse pilot KAs with whichever parser wins).

Every adapter in this package exposes:

    parse_pages(pdf_path: Path, pages: list[int]) -> ParseResult

`pages` is 1-indexed (matches data/swebok_structure.json page_span values and
PDF viewer page numbers), not PyMuPDF's 0-indexed page.number.

ParseResult is intentionally a plain dict (not a class) so it serializes to
JSON with no custom encoder - the raw dict IS data/parsed/swebok_<parser>_raw.json.
"""
from __future__ import annotations
import time
from pathlib import Path
from typing import TypedDict

class Block(TypedDict, total=False):
    type: str
    bbox: list
    text: str | None
    table_rows: list | None

class PageResult(TypedDict):
    page: int
    text: str
    blocks: list

class ParseResult(TypedDict):
    parser: str
    parser_model: str
    generated_at: str
    runtime_seconds: float
    reported_cost: float | None
    pages: list
    raw_response: dict | None

def now_iso() -> str:
    return time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())

class Timer:

    def __enter__(self):
        self._start = time.monotonic()
        return self

    def __exit__(self, *exc):
        self.elapsed = time.monotonic() - self._start
