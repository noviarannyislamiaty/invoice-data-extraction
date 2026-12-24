"""Synthetic invoice generator: 4 vendor layouts rendered to PDF with reportlab.

Every vendor and customer name is invented. Generation is fully deterministic for a
given seed. Ground truth records the values *as printed* on the document, so a few
invoices deliberately contain vendor arithmetic mistakes (``has_arithmetic_error``)
that the validation step should catch.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas

W, H = A4


@dataclass
class Vendor:
    name: str
    address: list[str]
    layout: str  # classic | modern | european | receipt
    currency: str
    tax_rate: float
    catalog: list[tuple[str, float, float]]  # description, min price, max price
    prefix: str


VENDORS: list[Vendor] = [
    Vendor("Brightfern Paper & Print", ["410 Linden Row", "Ashford Falls, OR 97001"], "classic", "USD", 8.25,
           [("A4 copy paper, 80gsm (box of 5 reams)", 28, 45), ("Toner cartridge, black", 55, 95),
            ("Business cards, 500 pcs", 30, 60), ("Spiral notebooks", 2, 6), ("Tri-fold brochures, full colour print run", 120, 300),
            ("Envelopes C5 (pack of 250)", 14, 22), ("Laminating pouches", 9, 16)], "BFP"),
    Vendor("Calderwick IT Services", ["88 Quarry Lane, Suite 4", "Millbrook, TX 75001"], "modern", "USD", 6.5,
           [("Managed endpoint support (per device)", 18, 35), ("On-site engineer, hourly", 85, 140),
            ("Microsoft-compatible license seat", 9, 15), ("Network switch, 24-port", 180, 320),
            ("Firewall configuration and hardening review", 400, 900), ("Cloud backup storage, 1 TB", 20, 40)], "CIS"),
    Vendor("Ostrava Lagerhaus Logistik GmbH", ["Kranichweg 17", "40210 Duesselstadt"], "european", "EUR", 19.0,
           [("Pallet storage, per pallet / month", 11, 19), ("Pick & pack service", 1.2, 2.8),
            ("Freight forwarding, regional zone B", 150, 420), ("Shrink wrapping", 3, 7),
            ("Customs documentation handling fee", 35, 80)], "OLL"),
    Vendor("Mapleton Facilities Ltd", ["Unit 6, Harrow Yard", "Kestwick KW3 9PL"], "receipt", "GBP", 20.0,
           [("Office deep clean", 90, 220), ("Window cleaning", 40, 95), ("Washroom supplies", 12, 30),
            ("HVAC filter replacement", 60, 140), ("Waste collection (weekly)", 25, 55)], "MFL"),
]

CUSTOMERS = [
    "Lumora Home Goods", "Pinecrest Dental Group", "Saltmarsh Brewing Co.", "Veridian Arch Studio",
    "Quillon Legal Partners", "Harborlight Yoga", "Tessaly Bakery", "Northgate Veterinary Clinic",
    "Oakhaven Property Mgmt", "Bluewren Tutoring Ltd",
]

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


@dataclass
class TruthItem:
    description: str
    quantity: float
    unit_price: float
    amount: float


@dataclass
class TruthInvoice:
    file: str
    layout: str
    invoice_number: str
    invoice_date: str
    due_date: Optional[str]
    vendor_name: str
    bill_to: str
    currency: str
    line_items: list[TruthItem]
    subtotal: float
    tax_rate: float
    tax: float
    total: float
    has_arithmetic_error: bool = False
    error_note: str = ""
    extra: dict = field(default_factory=dict)


# ---------------------------------------------------------------- formatting helpers
def fmt_us(x: float) -> str:
    return f"{x:,.2f}"


def fmt_eu(x: float) -> str:
    return f"{x:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")


def fmt_qty(q: float, eu: bool = False) -> str:
    s = str(int(q)) if float(q).is_integer() else f"{q:.1f}"
    return s.replace(".", ",") if eu else s


def _wrap(text: str, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    lines.append(cur)
    return lines


# ---------------------------------------------------------------- invoice synthesis
def _make_truth(rng: random.Random, idx: int, vendor: Vendor) -> TruthInvoice:
    inv_date = date(2026, 1, 5) + timedelta(days=rng.randint(0, 300))
    terms = rng.choice([14, 30, 30, 45])
    due: Optional[date] = inv_date + timedelta(days=terms)
    if vendor.layout == "receipt" and rng.random() < 0.3:
        due = None  # "Payment due on receipt"
    n_items = rng.randint(2, 6)
    picks = rng.sample(vendor.catalog, k=min(n_items, len(vendor.catalog)))
    items: list[TruthItem] = []
    for desc, lo, hi in picks:
        hourly = "hourly" in desc
        qty = rng.choice([1.5, 2.5, 4, 7.5, 3]) if hourly else float(rng.randint(1, 24))
        price = round(rng.uniform(lo, hi), 2)
        items.append(TruthItem(desc, qty, price, round(qty * price, 2)))
    subtotal = round(sum(i.amount for i in items), 2)
    tax = round(subtotal * vendor.tax_rate / 100, 2)
    total = round(subtotal + tax, 2)
    year = inv_date.year
    if vendor.layout == "classic":
        number = f"{vendor.prefix}-{year}-{1000 + idx * 7:04d}"
    elif vendor.layout == "modern":
        number = f"{vendor.prefix}{year % 100}{idx * 13 + 200:05d}"
    elif vendor.layout == "european":
        number = f"RE/{year}/{idx * 11 + 50:04d}"
    else:
        number = f"{vendor.prefix}/{idx * 3 + 700}"
    labels = {
        "no": rng.choice(["Invoice No:", "Invoice #:", "Inv. Number:"]),
        "date": rng.choice(["Invoice Date:", "Date of Issue:"]),
        "billto": rng.choice(["Bill To:", "Invoice To:"]),
        "client": rng.choice(["BILLED TO", "CLIENT"]),
    }
    return TruthInvoice(
        extra={"labels": labels},
        file=f"invoice_{idx:03d}.pdf", layout=vendor.layout, invoice_number=number,
        invoice_date=inv_date.isoformat(), due_date=due.isoformat() if due else None,
        vendor_name=vendor.name, bill_to=rng.choice(CUSTOMERS), currency=vendor.currency,
        line_items=items, subtotal=subtotal, tax_rate=vendor.tax_rate, tax=tax, total=total,
    )


def _inject_error(rng: random.Random, t: TruthInvoice) -> None:
    """Simulate a vendor mistake on the printed document."""
    kind = rng.choice(["total", "line", "tax"])
    if kind == "total":
        t.total = round(t.total + rng.choice([10.0, 100.0, -1.0]), 2)
        t.error_note = "printed total does not equal subtotal + tax"
    elif kind == "line":
        li = t.line_items[0]
        li.amount = round(li.amount + 5.0, 2)
        t.error_note = "line 1 amount does not equal qty x unit price"
    else:
        t.tax = round(t.tax * 1.1, 2)
        t.total = round(t.subtotal + t.tax, 2)
        t.error_note = "tax amount does not match the stated rate"
    t.has_arithmetic_error = True


# ---------------------------------------------------------------- renderers
def _d_iso(s: Optional[str]) -> Optional[date]:
    return date.fromisoformat(s) if s else None


def _render_classic(c: Canvas, v: Vendor, t: TruthInvoice) -> None:
    c.setFont("Helvetica-Bold", 17)
    c.drawString(50, H - 60, v.name)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(v.address):
        c.drawString(50, H - 76 - 12 * i, line)
    c.setFont("Helvetica-Bold", 24)
    c.drawRightString(W - 50, H - 62, "INVOICE")
    c.setFont("Helvetica", 10)
    lab = t.extra["labels"]
    meta = [(lab["no"], t.invoice_number), (lab["date"], t.invoice_date),
            ("Due Date:", t.due_date or "")]
    for i, (k, val) in enumerate(meta):
        c.drawString(W - 230, H - 100 - 14 * i, k)
        c.drawRightString(W - 50, H - 100 - 14 * i, val)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, H - 150, lab["billto"])
    c.setFont("Helvetica", 10)
    c.drawString(50, H - 164, t.bill_to)
    c.drawString(50, H - 176, "Accounts Payable")
    y = H - 220
    c.setFillGray(0.9)
    c.rect(45, y - 4, W - 90, 16, stroke=0, fill=1)
    c.setFillGray(0)
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "Description")
    c.drawRightString(360, y, "Qty")
    c.drawRightString(450, y, "Unit Price")
    c.drawRightString(W - 50, y, "Amount")
    c.setFont("Helvetica", 10)
    y -= 20
    for li in t.line_items:
        lines = _wrap(li.description, 36)
        c.drawString(50, y, lines[0])
        c.drawRightString(360, y, fmt_qty(li.quantity))
        c.drawRightString(450, y, fmt_us(li.unit_price))
        c.drawRightString(W - 50, y, fmt_us(li.amount))
        for extra in lines[1:]:
            y -= 13
            c.drawString(50, y, extra)
        y -= 18
    c.line(300, y + 6, W - 50, y + 6)
    y -= 10
    rows = [("Subtotal", fmt_us(t.subtotal)), (f"Sales Tax ({t.tax_rate}%)", fmt_us(t.tax)),
            (f"Total Due ({t.currency})", fmt_us(t.total))]
    for k, val in rows:
        c.setFont("Helvetica-Bold" if k.startswith("Total") else "Helvetica", 10)
        c.drawString(330, y, k)
        c.drawRightString(W - 50, y, val)
        y -= 16
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(50, 60, "Thank you for your business. Please quote the invoice number with payment.")


def _render_modern(c: Canvas, v: Vendor, t: TruthInvoice) -> None:
    c.setFillColorRGB(0.12, 0.23, 0.42)
    c.rect(0, H - 110, W, 110, stroke=0, fill=1)
    c.setFillColorRGB(1, 1, 1)
    c.setFont("Helvetica-Bold", 20)
    c.drawString(40, H - 55, v.name.upper())
    c.setFont("Helvetica", 9)
    c.drawString(40, H - 72, "  |  ".join(v.address))
    c.setFillColorRGB(0, 0, 0)
    d = _d_iso(t.invoice_date)
    due = _d_iso(t.due_date)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, H - 145, t.extra["labels"]["client"])
    c.drawString(330, H - 145, "Invoice #")
    c.drawString(330, H - 160, "Issued")
    c.drawString(330, H - 175, "Due")
    c.setFont("Helvetica", 10)
    c.drawString(40, H - 160, t.bill_to)
    c.drawString(40, H - 174, "Attn: Finance Department")
    c.drawRightString(W - 40, H - 145, t.invoice_number)
    c.drawRightString(W - 40, H - 160, f"{MONTHS[d.month - 1]} {d.day}, {d.year}")
    c.drawRightString(W - 40, H - 175, f"{MONTHS[due.month - 1]} {due.day}, {due.year}" if due else "-")
    y = H - 225
    c.setFont("Helvetica-Bold", 9)
    c.drawString(40, y, "ITEM")
    c.drawRightString(370, y, "QTY")
    c.drawRightString(460, y, "RATE")
    c.drawRightString(W - 40, y, "LINE TOTAL")
    c.line(40, y - 5, W - 40, y - 5)
    c.setFont("Helvetica", 10)
    y -= 22
    for li in t.line_items:
        c.drawString(40, y, li.description)
        c.drawRightString(370, y, fmt_qty(li.quantity))
        c.drawRightString(460, y, "$" + fmt_us(li.unit_price))
        c.drawRightString(W - 40, y, "$" + fmt_us(li.amount))
        y -= 18
    y -= 10
    for k, val in [("Subtotal", t.subtotal), (f"Tax {t.tax_rate}%", t.tax)]:
        c.drawString(360, y, k)
        c.drawRightString(W - 40, y, "$" + fmt_us(val))
        y -= 16
    c.setFont("Helvetica-Bold", 12)
    c.drawString(360, y - 4, "Amount Due")
    c.drawRightString(W - 40, y - 4, f"$" + fmt_us(t.total) + " USD")
    c.setFont("Helvetica", 8)
    c.drawString(40, 60, "Payment by bank transfer within the stated terms.")


def _render_european(c: Canvas, v: Vendor, t: TruthInvoice) -> None:
    c.setFont("Helvetica", 8)
    c.drawString(50, H - 40, f"{v.name} - {', '.join(v.address)}")
    c.setFont("Helvetica", 10)
    c.drawString(50, H - 90, "Customer:")
    c.drawString(50, H - 104, t.bill_to)
    c.drawString(50, H - 116, "Purchasing Dept.")
    c.setFont("Helvetica-Bold", 14)
    c.drawRightString(W - 50, H - 60, v.name)
    c.setFont("Helvetica", 9)
    for i, line in enumerate(v.address):
        c.drawRightString(W - 50, H - 74 - 11 * i, line)
    d = _d_iso(t.invoice_date)
    due = _d_iso(t.due_date)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(50, H - 170, "Invoice / Rechnung")
    c.setFont("Helvetica", 10)
    c.drawString(50, H - 190, f"Invoice Number: {t.invoice_number}")
    c.drawString(50, H - 204, f"Date: {d.strftime('%d.%m.%Y')}")
    c.drawString(250, H - 204, f"Payment due: {due.strftime('%d.%m.%Y') if due else 'on receipt'}")
    y = H - 245
    c.setFont("Helvetica-Bold", 10)
    c.drawString(50, y, "Pos.")
    c.drawString(85, y, "Description")
    c.drawRightString(390, y, "Quantity")
    c.drawRightString(470, y, "Unit price")
    c.drawRightString(W - 50, y, "Total")
    c.setFont("Helvetica", 10)
    y -= 20
    for n, li in enumerate(t.line_items, 1):
        lines = _wrap(li.description, 40)
        c.drawString(50, y, str(n))
        c.drawString(85, y, lines[0])
        c.drawRightString(390, y, fmt_qty(li.quantity, eu=True))
        c.drawRightString(470, y, fmt_eu(li.unit_price))
        c.drawRightString(W - 50, y, fmt_eu(li.amount))
        for extra in lines[1:]:
            y -= 13
            c.drawString(85, y, extra)
        y -= 17
    y -= 8
    rate = fmt_qty(t.tax_rate, eu=True)
    for k, val, bold in [("Net amount", t.subtotal, False), (f"VAT {rate}%", t.tax, False),
                         ("Gross total EUR", t.total, True)]:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", 10)
        c.drawString(330, y, k)
        c.drawRightString(W - 50, y, fmt_eu(val) + " €")
        y -= 15
    c.setFont("Helvetica", 8)
    c.drawString(50, 60, "Please transfer the gross total within the payment period stated above.")


def _render_receipt(c: Canvas, v: Vendor, t: TruthInvoice) -> None:
    cx = W / 2
    c.setFont("Courier-Bold", 15)
    c.drawCentredString(cx, H - 60, v.name)
    c.setFont("Courier", 9)
    c.drawCentredString(cx, H - 75, " / ".join(v.address))
    c.drawCentredString(cx, H - 87, "TAX INVOICE")
    d = _d_iso(t.invoice_date)
    due = _d_iso(t.due_date)
    c.setFont("Courier", 10)
    x = 120
    c.drawString(x, H - 120, f"Ref: {t.invoice_number}")
    c.drawString(x, H - 134, f"Date: {d.strftime('%d-%b-%Y')}")
    c.drawString(x, H - 148, f"Due: {due.strftime('%d-%b-%Y') if due else 'Payment due on receipt'}")
    c.drawString(x, H - 166, f"Sold to: {t.bill_to}")
    c.drawString(x, H - 184, "-" * 56)
    y = H - 200
    for li in t.line_items:
        c.drawString(x, y, f"{fmt_qty(li.quantity)} x {li.description} @ {li.unit_price:.2f} = {li.amount:.2f}")
        y -= 14
    c.drawString(x, y, "-" * 56)
    y -= 16
    c.drawString(x, y, f"Sub-total {'.' * 26} {t.currency} {t.subtotal:.2f}")
    c.drawString(x, y - 14, f"VAT @ {t.tax_rate:g}% {'.' * 25} {t.currency} {t.tax:.2f}")
    c.setFont("Courier-Bold", 11)
    c.drawString(x, y - 32, f"TOTAL {'.' * 28} {t.currency} {t.total:.2f}")


HOLDOUT_VENDOR = Vendor(
    "Fennimore Print Studio", ["2/14 Wattle Arcade", "Bramblecote 4870"], "unseen", "USD", 10.0,
    [("Large-format poster printing", 18, 40), ("Design consultation", 70, 110),
     ("Vinyl banner, 3m", 90, 160), ("Proof copies", 4, 9), ("Mounting and lamination", 25, 60)], "FPS")


def _render_unseen(c: Canvas, v: Vendor, t: TruthInvoice) -> None:
    """A layout the rule set was NOT written for (used only as a generalisation check)."""
    d = _d_iso(t.invoice_date)
    due = _d_iso(t.due_date)
    c.setFont("Times-Bold", 13)
    c.drawString(60, H - 70, "TAX INVOICE")
    c.setFont("Times-Roman", 10)
    c.drawString(60, H - 95, f"Document No. {t.invoice_number}")
    c.drawString(60, H - 109, f"Billing date {d.strftime('%Y/%m/%d')}")
    c.drawString(60, H - 123, f"Pay by {due.strftime('%Y/%m/%d') if due else '-'}")
    c.drawString(60, H - 150, f"Customer {t.bill_to}")
    c.setFont("Times-Bold", 16)
    c.drawRightString(W - 60, H - 70, v.name)
    c.setFont("Times-Roman", 9)
    c.drawRightString(W - 60, H - 84, ", ".join(v.address))
    y = H - 200
    c.setFont("Times-Bold", 10)
    for x, label in [(60, "Service"), (380, "Hours"), (460, "Rate"), (W - 60, "Fee")]:
        (c.drawString if x == 60 else c.drawRightString)(x, y, label)
    c.setFont("Times-Roman", 10)
    y -= 18
    for li in t.line_items:
        c.drawString(60, y, li.description)
        c.drawRightString(380, y, fmt_qty(li.quantity))
        c.drawRightString(460, y, fmt_us(li.unit_price))
        c.drawRightString(W - 60, y, fmt_us(li.amount))
        y -= 16
    y -= 10
    for k, val in [("Net", t.subtotal), (f"GST {t.tax_rate:g}%", t.tax), ("Invoice total USD", t.total)]:
        c.drawString(360, y, k)
        c.drawRightString(W - 60, y, fmt_us(val))
        y -= 15


RENDERERS = {"unseen": _render_unseen, "classic": _render_classic, "modern": _render_modern,
             "european": _render_european, "receipt": _render_receipt}


def render_pdf(vendor: Vendor, truth: TruthInvoice, path: Path) -> None:
    """Render one invoice to ``path``."""
    c = Canvas(str(path), pagesize=A4)
    c.setTitle(f"Invoice {truth.invoice_number}")
    c.setAuthor(f"{vendor.name} (fictional)")
    RENDERERS[vendor.layout](c, vendor, truth)
    c.showPage()
    c.save()


def generate(out_dir: Path, n: int = 40, seed: int = 42, n_errors: int = 5) -> list[TruthInvoice]:
    """Generate ``n`` invoice PDFs into ``out_dir/invoices`` and ``ground_truth.json``."""
    rng = random.Random(seed)
    pdf_dir = out_dir / "invoices"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    error_idx = set(rng.sample(range(1, n + 1), k=n_errors))
    truths: list[TruthInvoice] = []
    for i in range(1, n + 1):
        vendor = VENDORS[(i - 1) % len(VENDORS)]
        t = _make_truth(rng, i, vendor)
        if i in error_idx:
            _inject_error(rng, t)
        render_pdf(vendor, t, pdf_dir / t.file)
        truths.append(t)
    (out_dir / "ground_truth.json").write_text(
        json.dumps([asdict(t) for t in truths], indent=2), encoding="utf-8"
    )
    return truths


def generate_holdout(out_dir: Path, n: int = 12, seed: int = 7) -> list[TruthInvoice]:
    """Generate ``n`` invoices in a layout the extractor rules have never seen."""
    rng = random.Random(seed)
    pdf_dir = out_dir / "invoices"
    pdf_dir.mkdir(parents=True, exist_ok=True)
    truths = []
    for i in range(1, n + 1):
        t = _make_truth(rng, 500 + i, HOLDOUT_VENDOR)
        t.invoice_number = f"FPS-{t.invoice_date[:4]}-{80 + i:03d}"
        t.file = f"holdout_{i:03d}.pdf"
        render_pdf(HOLDOUT_VENDOR, t, pdf_dir / t.file)
        truths.append(t)
    (out_dir / "ground_truth.json").write_text(
        json.dumps([asdict(t) for t in truths], indent=2), encoding="utf-8")
    return truths
