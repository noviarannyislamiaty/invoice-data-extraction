"""Schema validation, arithmetic checks and confidence calibration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from pydantic import ValidationError

from .extractor import ExtractionResult
from .schema import Invoice, arithmetic_issues

REVIEW_THRESHOLD = 0.70
MONEY_FIELDS = ("subtotal", "tax", "total", "tax_rate", "line_items")


@dataclass
class ProcessedInvoice:
    """Final record for one document: values, confidences and review decision."""

    file: str
    values: dict[str, Any]
    confidence: dict[str, float]
    method: dict[str, str]
    schema_errors: list[str] = field(default_factory=list)
    arithmetic_issues: list[str] = field(default_factory=list)
    review_reasons: list[str] = field(default_factory=list)
    invoice: Optional[Invoice] = None

    @property
    def needs_review(self) -> bool:
        return bool(self.review_reasons)

    @property
    def overall_confidence(self) -> float:
        return round(min(self.confidence.values()), 3) if self.confidence else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "file": self.file,
            "status": "needs_review" if self.needs_review else "auto_approved",
            "overall_confidence": self.overall_confidence,
            "data": self.values,
            "confidence": self.confidence,
            "extraction_method": self.method,
            "schema_errors": self.schema_errors,
            "arithmetic_issues": self.arithmetic_issues,
            "review_reasons": self.review_reasons,
        }


def validate(res: ExtractionResult) -> ProcessedInvoice:
    """Validate an extraction against the pydantic schema and the invoice arithmetic.

    Confidence calibration:
    * arithmetic fully consistent -> money fields raised to >= 0.98 (independent
      numbers agree with each other, which is strong evidence they were read right);
    * arithmetic inconsistent -> money fields capped at 0.5 and the invoice is routed
      to the review queue (either a read error or a genuine vendor mistake);
    * schema failure on a field -> that field's confidence set to 0.
    """
    conf = dict(res.confidence)
    out = ProcessedInvoice(file=res.file, values=dict(res.values), confidence=conf,
                           method=dict(res.method))
    try:
        inv = Invoice.model_validate(res.values)
        out.invoice = inv
    except ValidationError as exc:
        for err in exc.errors():
            loc = str(err["loc"][0]) if err["loc"] else "?"
            out.schema_errors.append(f"{loc}: {err['msg']}")
            if loc in conf:
                conf[loc] = 0.0
        inv = None

    if inv is not None:
        issues = arithmetic_issues(inv)
        out.arithmetic_issues = issues
        for f in MONEY_FIELDS:
            if f in conf and conf[f] > 0:
                conf[f] = max(conf[f], 0.98) if not issues else min(conf[f], 0.5)

    if out.schema_errors:
        out.review_reasons.append("schema: " + "; ".join(out.schema_errors))
    if out.arithmetic_issues:
        out.review_reasons.append("arithmetic: " + "; ".join(out.arithmetic_issues))
    low = [f for f, c in conf.items() if c < REVIEW_THRESHOLD and f not in MONEY_FIELDS
           and not (f == "due_date" and c > 0)]
    if low:
        out.review_reasons.append("low confidence: " + ", ".join(sorted(low)))
    return out
