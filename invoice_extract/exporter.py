"""Export validated invoices to JSON and to an Excel workbook with a review sheet."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .validation import REVIEW_THRESHOLD, ProcessedInvoice

HEADER_FILL = PatternFill("solid", fgColor="1F3B6B")
LOW_FILL = PatternFill("solid", fgColor="FDE2C8")
REVIEW_FILL = PatternFill("solid", fgColor="FFF4CC")
HEADER_FONT = Font(bold=True, color="FFFFFF")
SUMMARY_FIELDS = ["invoice_number", "vendor_name", "bill_to", "invoice_date", "due_date",
                  "currency", "subtotal", "tax_rate", "tax", "total"]


def export_json(results: list[ProcessedInvoice], path: Path) -> None:
    path.write_text(json.dumps([r.to_dict() for r in results], indent=2, default=str), encoding="utf-8")


def _header(ws, cols: list[str]) -> None:
    ws.append(cols)
    for i, _ in enumerate(cols, 1):
        cell = ws.cell(row=1, column=i)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    ws.freeze_panes = "A2"


def _autowidth(ws, max_w: int = 60) -> None:
    for col in ws.columns:
        width = max(len(str(c.value)) if c.value is not None else 0 for c in col)
        ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(10, width + 2), max_w)


def export_excel(results: list[ProcessedInvoice], path: Path,
                 metrics: Optional[dict[str, Any]] = None) -> None:
    """Write sheets: Invoices, Line Items, Review Queue and (optionally) Accuracy.

    Cells whose extraction confidence is below the review threshold are shaded orange.
    """
    wb = Workbook()
    ws = wb.active
    ws.title = "Invoices"
    _header(ws, ["file", "status", "overall_confidence", *SUMMARY_FIELDS, "n_line_items"])
    for r in results:
        row = [r.file, "needs_review" if r.needs_review else "auto_approved", r.overall_confidence,
               *[r.values.get(f) for f in SUMMARY_FIELDS], len(r.values.get("line_items") or [])]
        ws.append(row)
        for j, f in enumerate(SUMMARY_FIELDS, start=4):
            if r.confidence.get(f, 1.0) < REVIEW_THRESHOLD and r.values.get(f) is not None:
                ws.cell(row=ws.max_row, column=j).fill = LOW_FILL
        if r.needs_review:
            ws.cell(row=ws.max_row, column=2).fill = REVIEW_FILL
    _autowidth(ws)

    wl = wb.create_sheet("Line Items")
    _header(wl, ["file", "invoice_number", "line", "description", "quantity", "unit_price", "amount",
                 "qty_x_unit_check"])
    for r in results:
        for i, li in enumerate(r.values.get("line_items") or [], 1):
            ok = abs(round(li["quantity"] * li["unit_price"], 2) - li["amount"]) <= 0.011
            wl.append([r.file, r.values.get("invoice_number"), i, li["description"], li["quantity"],
                       li["unit_price"], li["amount"], "OK" if ok else "MISMATCH"])
            if not ok:
                wl.cell(row=wl.max_row, column=8).fill = LOW_FILL
    _autowidth(wl)

    wr = wb.create_sheet("Review Queue")
    _header(wr, ["file", "invoice_number", "vendor_name", "total", "overall_confidence",
                 "review_reasons", "reviewer_decision", "reviewer_notes"])
    for r in results:
        if r.needs_review:
            wr.append([r.file, r.values.get("invoice_number"), r.values.get("vendor_name"),
                       r.values.get("total"), r.overall_confidence, " | ".join(r.review_reasons), "", ""])
            wr.cell(row=wr.max_row, column=6).alignment = Alignment(wrap_text=True, vertical="top")
    _autowidth(wr, max_w=90)

    if metrics:
        wa = wb.create_sheet("Accuracy")
        _header(wa, ["field", "accuracy"])
        for f, acc in metrics["field_accuracy"].items():
            wa.append([f, acc])
        wa.append([])
        wa.append(["mean_field_accuracy", metrics["mean_field_accuracy"]])
        wa.append(["document_exact_match", metrics["document_exact_match"]])
        wa.append(["line_item_cell_accuracy", metrics["line_item_cell_accuracy"]])
        for f in range(2, wa.max_row + 1):
            wa.cell(row=f, column=2).number_format = "0.0%"
        _autowidth(wa)
    wb.save(path)
