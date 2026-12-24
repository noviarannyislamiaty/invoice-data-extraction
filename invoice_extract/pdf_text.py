"""PDF text extraction with pypdf (layout mode keeps column positions)."""

from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader


def extract_text(path: str | Path) -> str:
    """Return the layout-preserving text of all pages, trailing spaces stripped."""
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        txt = page.extract_text(extraction_mode="layout") or ""
        pages.append("\n".join(line.rstrip() for line in txt.splitlines() if line.strip()))
    return "\n".join(pages)
