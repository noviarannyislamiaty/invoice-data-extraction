"""Optional Claude extraction engine (structured output). NOT used by tests or the demo.

Requires ``pip install anthropic`` and credentials (``ANTHROPIC_API_KEY`` or
``ant auth login``). The model is ``claude-sonnet-5-5`` by default; override with
``CLAUDE_MODEL``. The response is constrained to the same pydantic schema the rule
engine validates against, so downstream validation, confidence and export are shared.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Optional

from pydantic import BaseModel

from .extractor import FIELDS, ExtractionResult

DEFAULT_MODEL = "claude-sonnet-5-5"

SYSTEM_PROMPT = (
    "You extract structured data from supplier invoices for an accounting firm. "
    "Copy values exactly as printed on the document: do not fix arithmetic, do not "
    "recompute totals, and do not guess. If a field is not printed (for example the "
    "due date says 'on receipt'), return null. Dates are ISO 8601 (YYYY-MM-DD). "
    "Amounts are plain numbers without currency symbols or thousands separators; "
    "European formats such as 1.234,56 mean 1234.56. currency is the ISO code "
    "(USD, EUR or GBP). vendor_name is the issuing company, bill_to is the customer company."
)


class _LLMLineItem(BaseModel):
    description: str
    quantity: float
    unit_price: float
    amount: float


class LLMInvoice(BaseModel):
    """Schema handed to Claude's structured output (no constraints the API may not support)."""

    invoice_number: str
    invoice_date: date
    due_date: Optional[date]
    vendor_name: str
    bill_to: str
    currency: str
    line_items: list[_LLMLineItem]
    subtotal: float
    tax_rate: Optional[float]
    tax: float
    total: float


class ClaudeExtractor:
    """Callable engine with the same signature as ``extract_fields(text, file)``."""

    def __init__(self, model: Optional[str] = None, client: object = None) -> None:
        self.model = model or os.environ.get("CLAUDE_MODEL", DEFAULT_MODEL)
        if client is None:
            import anthropic  # imported lazily: optional dependency

            client = anthropic.Anthropic()
        self.client = client

    def __call__(self, text: str, file: str = "") -> ExtractionResult:
        response = self.client.messages.parse(  # type: ignore[attr-defined]
            model=self.model,
            max_tokens=16000,
            system=SYSTEM_PROMPT,
            messages=[{"role": "user", "content": f"<invoice_text>\n{text}\n</invoice_text>"}],
            output_format=LLMInvoice,
            # Server-side fallback if the model declines (beta).
            extra_headers={"anthropic-beta": "server-side-fallback-2026-07-01"},
            extra_body={"fallbacks": "default"},
        )
        res = ExtractionResult(file=file)
        if response.stop_reason == "refusal" or response.parsed_output is None:
            for f in FIELDS:
                res.set(f, None, 0.0, f"claude:{response.stop_reason}")
            return res
        data = response.parsed_output.model_dump(mode="json")
        for f in FIELDS:
            # The LLM gives no calibrated per-field score; 0.85 is a prior that the
            # arithmetic validation then raises or lowers, as for the rule engine.
            optional = f in ("due_date", "tax_rate")
            conf = 0.85 if data.get(f) is not None else (0.8 if optional else 0.0)
            res.set(f, data.get(f), conf, f"claude:{self.model}")
        return res
