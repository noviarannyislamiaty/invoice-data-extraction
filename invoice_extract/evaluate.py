"""Field-level accuracy of extracted invoices against generator ground truth."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .extractor import FIELDS
from .validation import ProcessedInvoice


def _norm_text(s: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").casefold()).strip()


def _num_eq(a: Any, b: Any, tol: float = 0.005) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= tol


def _items_eq(pred: list[dict], truth: list[dict]) -> bool:
    if not pred or len(pred) != len(truth):
        return False
    return all(
        _norm_text(p["description"]) == _norm_text(t["description"])
        and _num_eq(p["quantity"], t["quantity"]) and _num_eq(p["unit_price"], t["unit_price"])
        and _num_eq(p["amount"], t["amount"])
        for p, t in zip(pred, truth)
    )


def field_correct(name: str, pred: Any, truth: Any) -> bool:
    """Compare one field. Text: case/punctuation-insensitive. Money: within half a cent."""
    if name == "line_items":
        return _items_eq(pred or [], truth or [])
    if name in ("subtotal", "tax", "total", "tax_rate"):
        return _num_eq(pred, truth)
    if name in ("vendor_name", "bill_to"):
        return _norm_text(pred) == _norm_text(truth)
    return (pred or None) == (truth or None)


def evaluate(results: list[ProcessedInvoice], truths: list[dict]) -> dict[str, Any]:
    """Return per-field, per-layout and anomaly-detection metrics."""
    by_file = {t["file"]: t for t in truths}
    per_field = {f: 0 for f in FIELDS}
    per_layout: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    errors: list[dict[str, Any]] = []
    tp = fp = fn = tn = 0
    silent = 0
    cell_ok = cell_n = 0
    for r in results:
        t = by_file[r.file]
        all_ok = True
        for f in FIELDS:
            ok = field_correct(f, r.values.get(f), t.get(f))
            per_field[f] += ok
            all_ok &= ok
            if not ok:
                errors.append({"file": r.file, "field": f, "predicted": r.values.get(f),
                               "expected": t.get(f)})
        silent += (not all_ok) and (not r.needs_review)
        per_layout[t["layout"]][0] += all_ok
        per_layout[t["layout"]][1] += 1
        for p, g in zip(r.values.get("line_items") or [], t["line_items"]):
            for k in ("description", "quantity", "unit_price", "amount"):
                cell_n += 1
                cell_ok += (_norm_text(p[k]) == _norm_text(g[k])) if k == "description" else _num_eq(p[k], g[k])
        cell_n += abs(len(r.values.get("line_items") or []) - len(t["line_items"])) * 4
        flagged = bool(r.arithmetic_issues)
        actual = bool(t["has_arithmetic_error"])
        tp += flagged and actual
        fp += flagged and not actual
        fn += (not flagged) and actual
        tn += (not flagged) and (not actual)
    n = len(results)
    return {
        "n_invoices": n,
        "field_accuracy": {f: round(c / n, 4) for f, c in per_field.items()},
        "mean_field_accuracy": round(sum(per_field.values()) / (n * len(FIELDS)), 4),
        "line_item_cell_accuracy": round(cell_ok / cell_n, 4) if cell_n else 0.0,
        "document_exact_match": round(sum(v[0] for v in per_layout.values()) / n, 4),
        "document_exact_match_by_layout": {k: round(v[0] / v[1], 4) for k, v in sorted(per_layout.items())},
        "arithmetic_anomaly_detection": {
            "true_positive": tp, "false_positive": fp, "false_negative": fn, "true_negative": tn,
            "precision": round(tp / (tp + fp), 4) if tp + fp else 0.0,
            "recall": round(tp / (tp + fn), 4) if tp + fn else 0.0,
        },
        "review_queue_size": sum(r.needs_review for r in results),
        # invoices with at least one wrong field that were NOT routed to review
        "silent_error_invoices": silent,
        "field_errors": errors,
    }
