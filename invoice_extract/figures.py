"""PNG figures: invoice-vs-extraction side-by-side and per-field accuracy chart."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.image as mpimg  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import FancyBboxPatch  # noqa: E402
from pypdf import PdfReader  # noqa: E402

from .validation import ProcessedInvoice  # noqa: E402

BLUE = "#257de0"
TEXT = "#191919"
TEXT2 = "#666666"
GRID = "#e6e6e6"
GOOD = "#008a17"
WARN = "#c25e00"
ORANGE = "#f47230"


def _render_page(pdf: Path, ax) -> None:
    """Rasterise page 1 with pdftoppm if present, else draw the PDF text layer."""
    if shutil.which("pdftoppm"):
        with tempfile.TemporaryDirectory() as tmp:
            stem = Path(tmp) / "page"
            subprocess.run(["pdftoppm", "-png", "-r", "110", "-f", "1", "-l", "1", "-singlefile",
                            str(pdf), str(stem)], check=True)
            ax.imshow(mpimg.imread(str(stem) + ".png"))
            ax.set_xticks([])
            ax.set_yticks([])
            return
    page = PdfReader(str(pdf)).pages[0]
    w, h = float(page.mediabox.width), float(page.mediabox.height)
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.set_facecolor("white")

    def visit(text, cm, tm, font_dict, size):  # noqa: ANN001
        if text.strip():
            ax.text(tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5], text, fontsize=max(size, 6) * 0.55,
                    family="monospace", va="baseline")

    page.extract_text(visitor_text=visit)
    ax.set_xticks([])
    ax.set_yticks([])


def side_by_side(pdf: Path, result: ProcessedInvoice, out: Path) -> None:
    """Left: the invoice page. Right: a 'review screen' of extracted fields + confidence."""
    fig = plt.figure(figsize=(15, 9.4), dpi=110)
    fig.patch.set_facecolor("#f4f6f9")
    ax_l = fig.add_axes([0.02, 0.04, 0.44, 0.86])
    _render_page(pdf, ax_l)
    for s in ax_l.spines.values():
        s.set_color("#c8ccd2")
    ax_r = fig.add_axes([0.49, 0.04, 0.49, 0.86])
    ax_r.set_xlim(0, 1)
    ax_r.set_ylim(0, 1)
    ax_r.axis("off")
    ax_r.add_patch(FancyBboxPatch((0, 0), 1, 1, boxstyle="round,pad=0,rounding_size=0.015",
                                  fc="white", ec="#c8ccd2"))
    fig.text(0.02, 0.945, f"Invoice extraction - {pdf.name}", fontsize=17, weight="bold", color=TEXT)
    status = "NEEDS REVIEW" if result.needs_review else "AUTO-APPROVED"
    fig.text(0.98, 0.945, status, fontsize=13, weight="bold", ha="right",
             color=WARN if result.needs_review else GOOD)
    fig.text(0.02, 0.915, "Left: source PDF   |   Right: extracted JSON fields with confidence "
             "(rule engine + pydantic + arithmetic checks)", fontsize=10, color=TEXT2)

    v, c = result.values, result.confidence
    rows = [("Invoice number", v.get("invoice_number"), "invoice_number"),
            ("Vendor", v.get("vendor_name"), "vendor_name"),
            ("Bill to", v.get("bill_to"), "bill_to"),
            ("Invoice date", v.get("invoice_date"), "invoice_date"),
            ("Due date", v.get("due_date") or "(on receipt / none)", "due_date"),
            ("Currency", v.get("currency"), "currency"),
            ("Subtotal", f"{v.get('subtotal'):,.2f}" if v.get("subtotal") is not None else None, "subtotal"),
            ("Tax rate", f"{v.get('tax_rate')}%" if v.get("tax_rate") is not None else None, "tax_rate"),
            ("Tax", f"{v.get('tax'):,.2f}" if v.get("tax") is not None else None, "tax"),
            ("Total", f"{v.get('total'):,.2f}" if v.get("total") is not None else None, "total")]
    y = 0.95
    ax_r.text(0.04, y, "FIELD", fontsize=9, color=TEXT2, weight="bold")
    ax_r.text(0.30, y, "VALUE", fontsize=9, color=TEXT2, weight="bold")
    ax_r.text(0.74, y, "CONFIDENCE", fontsize=9, color=TEXT2, weight="bold")
    y -= 0.045
    for label, val, key in rows:
        conf = c.get(key, 0.0)
        ax_r.text(0.04, y, label, fontsize=10.5, color=TEXT2, va="center")
        ax_r.text(0.30, y, str(val), fontsize=10.5, color=TEXT, va="center", weight="bold")
        ax_r.add_patch(FancyBboxPatch((0.74, y - 0.009), 0.16, 0.018, boxstyle="round,pad=0,rounding_size=0.004",
                                      fc=GRID, ec="none"))
        ax_r.add_patch(FancyBboxPatch((0.74, y - 0.009), 0.16 * conf, 0.018,
                                      boxstyle="round,pad=0,rounding_size=0.004",
                                      fc=BLUE if conf >= 0.7 else WARN, ec="none"))
        ax_r.text(0.92, y, f"{conf:.2f}", fontsize=9.5, color=TEXT, va="center")
        y -= 0.045
    y -= 0.01
    ax_r.plot([0.04, 0.96], [y + 0.02, y + 0.02], color=GRID, lw=1)
    items = v.get("line_items") or []
    ax_r.text(0.04, y, f"LINE ITEMS ({len(items)})   confidence {c.get('line_items', 0):.2f}",
              fontsize=9, color=TEXT2, weight="bold")
    y -= 0.04
    for li in items[:6]:
        desc = li["description"] if len(li["description"]) <= 44 else li["description"][:42] + "..."
        ax_r.text(0.04, y, desc, fontsize=9.5, color=TEXT, va="center")
        ax_r.text(0.70, y, f"{li['quantity']:g} x {li['unit_price']:,.2f}", fontsize=9.5,
                  color=TEXT2, va="center", ha="right")
        ax_r.text(0.94, y, f"{li['amount']:,.2f}", fontsize=9.5, color=TEXT, va="center", ha="right")
        y -= 0.034
    y -= 0.01
    ax_r.plot([0.04, 0.96], [y + 0.02, y + 0.02], color=GRID, lw=1)
    ax_r.text(0.04, y, "VALIDATION", fontsize=9, color=TEXT2, weight="bold")
    y -= 0.04
    msgs = result.review_reasons or ["Schema valid; line items, subtotal, tax and total all reconcile."]
    for m in msgs[:3]:
        for part in [m[i:i + 78] for i in range(0, len(m), 78)][:3]:
            ax_r.text(0.04, y, part, fontsize=9.5, color=WARN if result.needs_review else GOOD, va="center")
            y -= 0.032
    fig.savefig(out, facecolor=fig.get_facecolor())
    plt.close(fig)


def accuracy_chart(metrics: dict[str, Any], out: Path) -> None:
    """Per-field accuracy: the 40-invoice set (4 known layouts) vs. the unseen-layout holdout."""
    import numpy as np

    acc = metrics["field_accuracy"]
    hold = metrics.get("holdout_unseen_layout", {}).get("field_accuracy")
    names = list(acc.keys())[::-1]
    y = np.arange(len(names))
    h = 0.38 if hold else 0.6
    fig, ax = plt.subplots(figsize=(10.5, 7), dpi=110)
    series = [(f"Main set: {metrics['n_invoices']} invoices, 4 known layouts", acc, BLUE)]
    if hold:
        n_h = metrics["holdout_unseen_layout"]["n_invoices"]
        series.append((f"Holdout: {n_h} invoices, unseen 5th layout", hold, ORANGE))
    for k, (label, data, color) in enumerate(series):
        offs = (h / 2 + 0.01) * (1 if k == 0 else -1) if hold else 0
        vals = [data[n] * 100 for n in names]
        bars = ax.barh(y + offs, vals, height=h, color=color, label=label)
        for b, val in zip(bars, vals):
            ax.text(val + 0.8, b.get_y() + b.get_height() / 2, f"{val:.0f}%", va="center",
                    fontsize=8.5, color=TEXT)
    ax.set_yticks(y, names)
    ax.set_xlim(0, 112)
    ax.set_xlabel("Field accuracy vs. ground truth (%)", color=TEXT2)
    ax.xaxis.grid(True, color=GRID)
    ax.set_axisbelow(True)
    for s_ in ("top", "right", "left"):
        ax.spines[s_].set_visible(False)
    ax.spines["bottom"].set_color("#bbbbbb")
    ax.tick_params(colors=TEXT2, length=0)
    ax.legend(loc="upper center", bbox_to_anchor=(0.45, -0.09), ncol=2, frameon=False, fontsize=9.5)
    ax.set_title("Field-level extraction accuracy (offline rule engine)", loc="left", fontsize=13,
                 weight="bold", color=TEXT)
    an = metrics["arithmetic_anomaly_detection"]
    foot = (f"Main set: mean field accuracy {metrics['mean_field_accuracy'] * 100:.1f}%, "
            f"line-item cells {metrics['line_item_cell_accuracy'] * 100:.1f}%, "
            f"arithmetic-error flags precision {an['precision']:.2f} / recall {an['recall']:.2f}.")
    if hold:
        hh = metrics["holdout_unseen_layout"]
        foot += (f"  Holdout: mean {hh['mean_field_accuracy'] * 100:.1f}%, "
                 f"{hh['review_queue_size']}/{hh['n_invoices']} routed to review, "
                 f"{hh['silent_error_invoices']} silent errors.")
    fig.text(0.01, 0.01, foot, fontsize=8.5, color=TEXT2)
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(out)
    plt.close(fig)
