"""End-to-end pipeline: PDF -> text -> fields -> validated record."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from .extractor import ExtractionResult, extract_fields
from .pdf_text import extract_text
from .validation import ProcessedInvoice, validate

Engine = Callable[[str, str], ExtractionResult]


def process_pdf(path: Path, engine: Optional[Engine] = None) -> ProcessedInvoice:
    """Extract and validate a single invoice PDF. ``engine`` defaults to the rule extractor."""
    text = extract_text(path)
    res = (engine or extract_fields)(text, path.name)
    return validate(res)


def process_folder(folder: Path, engine: Optional[Engine] = None) -> list[ProcessedInvoice]:
    """Process every ``*.pdf`` in ``folder`` in sorted order."""
    return [process_pdf(p, engine) for p in sorted(folder.glob("*.pdf"))]
