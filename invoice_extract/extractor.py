"""Offline rule/regex + layout-heuristic invoice field extractor.

The extractor works on pypdf *layout-mode* text, where each physical line keeps its
horizontal spacing. Lines are split into "chunks" at runs of 2+ spaces; each chunk
remembers its start column. This gives three cheap layout signals:

* labels are matched at the **start of a chunk** (so ``Date:`` never matches inside
  ``Due Date:``),
* a value sits either in the same chunk after the label or in the next chunk,
* a value printed *under* a label (e.g. ``Bill To:``) is the chunk on the next line
  that starts in the same column.

Every field gets a confidence score derived from how it was found.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional

# Vendor master list kept by the (fictional) accounting firm. Names are invented.
VENDOR_MASTER = [
    "Brightfern Paper & Print",
    "Calderwick IT Services",
    "Ostrava Lagerhaus Logistik GmbH",
    "Mapleton Facilities Ltd",
]

FIELDS = ["invoice_number", "invoice_date", "due_date", "vendor_name", "bill_to",
          "currency", "subtotal", "tax_rate", "tax", "total", "line_items"]

MONEY_TOKEN = re.compile(r"(?<![\w])[-]?[$€£]?\d[\d.,]*\d(?![\w])|(?<![\w.,])\d(?![\w.,])")

DATE_FORMATS = ["%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%d.%m.%Y", "%d-%b-%Y", "%d/%m/%Y", "%d %B %Y"]

LABELS: dict[str, list[str]] = {
    "invoice_number": [r"invoice\s*(?:no\.?|number|#)\s*:?", r"inv\.?\s*(?:no\.?|number|#)\s*:?",
                       r"ref(?:erence)?\s*:", r"invoice\s*id\s*:?"],
    "invoice_date": [r"invoice\s*date\s*:?", r"date\s*of\s*issue\s*:?", r"issue(?:d|\s*date)\s*:?",
                     r"date\s*:"],
    "due_date": [r"due\s*date\s*:?", r"payment\s*due\s*:?", r"due\s*:?"],
    "bill_to": [r"bill(?:ed)?\s*to\s*:?", r"invoice\s*to\s*:?", r"sold\s*to\s*:?", r"customer\s*:",
                r"client\s*:?"],
}
SUBTOTAL_RE = re.compile(r"^(?:sub-?\s?total|net\s*(?:amount|total))\b", re.I)
TAX_RE = re.compile(r"^(?:sales\s*tax|tax|vat|gst)\b", re.I)
TOTAL_RE = re.compile(r"^(?:total(?:\s*due)?|amount\s*due|gross\s*total|balance\s*due|grand\s*total)\b", re.I)
RATE_RE = re.compile(r"(\d{1,2}(?:[.,]\d{1,2})?)\s*%")
RECEIPT_ITEM_RE = re.compile(
    r"^(\d+(?:[.,]\d+)?)\s*x\s+(.+?)\s+@\s+([\d.,]+)\s*=\s*([\d.,]+)\s*$", re.I)
HEADER_DESC_RE = re.compile(r"^(description|item|service|article)s?$", re.I)
HEADER_QTY_RE = re.compile(r"^(qty|quantity|units?|hrs|hours)$", re.I)


@dataclass
class Chunk:
    text: str
    col: int


@dataclass
class ExtractionResult:
    """Extracted values plus per-field confidence (0-1) and method notes."""

    file: str
    values: dict[str, Any] = field(default_factory=dict)
    confidence: dict[str, float] = field(default_factory=dict)
    method: dict[str, str] = field(default_factory=dict)

    def set(self, name: str, value: Any, conf: float, method: str) -> None:
        self.values[name] = value
        self.confidence[name] = round(conf, 3)
        self.method[name] = method


# ---------------------------------------------------------------- primitives
def chunks(line: str) -> list[Chunk]:
    """Split a layout line into chunks separated by 2+ spaces, keeping start columns."""
    return [Chunk(m.group(0).strip(), m.start()) for m in re.finditer(r"\S+(?: \S+)*", line)]


def parse_number(token: str) -> Optional[float]:
    """Parse US (1,234.56) or European (1.234,56) numbers; currency symbols ignored."""
    s = re.sub(r"[^\d.,-]", "", token)
    if not s or not re.search(r"\d", s):
        return None
    neg = s.startswith("-")
    s = s.lstrip("-")
    if "," in s and "." in s:
        dec = "," if s.rfind(",") > s.rfind(".") else "."
        thou = "." if dec == "," else ","
        s = s.replace(thou, "").replace(dec, ".")
    elif "," in s or "." in s:
        sep = "," if "," in s else "."
        parts = s.split(sep)
        if len(parts) > 2 or len(parts[-1]) == 3:
            s = s.replace(sep, "")  # thousands separators only
        else:
            s = s.replace(sep, ".")
    try:
        val = float(s)
    except ValueError:
        return None
    return -val if neg else val


def parse_date(text: str) -> Optional[date]:
    """Parse the first date-like substring in ``text`` using several formats."""
    candidates = re.findall(
        r"\d{4}-\d{2}-\d{2}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}-[A-Za-z]{3}-\d{4}|\d{1,2}/\d{1,2}/\d{4}"
        r"|[A-Za-z]{3,9}\.? \d{1,2}, \d{4}|\d{1,2} [A-Za-z]{3,9} \d{4}", text)
    for cand in candidates:
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(cand.replace(".,", ","), fmt).date()
            except ValueError:
                continue
    return None


def money_tokens(text: str) -> list[float]:
    vals = [parse_number(t) for t in MONEY_TOKEN.findall(text)]
    return [v for v in vals if v is not None]


def _label_value(lines: list[str], patterns: list[str], block: bool = False
                 ) -> tuple[Optional[str], float, str]:
    """Find a labelled value. Returns (raw value, confidence, method).

    ``block=True`` is for address-style fields whose value is printed *under* the
    label; then the same-column chunk on the next line wins over the next chunk to
    the right (which usually belongs to another column).
    """
    for p_idx, pat in enumerate(patterns):
        rx = re.compile(r"^" + pat, re.I)
        for li, line in enumerate(lines):
            cs = chunks(line)
            for ci, ch in enumerate(cs):
                m = rx.match(ch.text)
                if not m:
                    continue
                rest = ch.text[m.end():].strip(" :#")
                base = 0.95 if p_idx == 0 else 0.88
                if rest:
                    return rest, base, f"label '{ch.text[:m.end()].strip()}' inline"
                below = None
                for nxt in lines[li + 1: li + 3]:
                    below = next((c2 for c2 in chunks(nxt) if abs(c2.col - ch.col) <= 4), None)
                    if below:
                        break
                if block and below:
                    return below.text, base - 0.02, f"label '{ch.text.strip()}' below (col {ch.col})"
                if ci + 1 < len(cs):
                    return cs[ci + 1].text, base - 0.02, f"label '{ch.text.strip()}' next chunk"
                if below:
                    return below.text, base - 0.05, f"label '{ch.text.strip()}' below (col {ch.col})"
    return None, 0.0, "not found"


# ---------------------------------------------------------------- field extractors
def extract_vendor(lines: list[str]) -> tuple[Optional[str], float, str]:
    """Vendor = letterhead (first chunk of the first line), snapped to the vendor master."""
    if not lines:
        return None, 0.0, "empty"
    title = re.compile(r"^(tax\s+)?(invoice|rechnung|receipt|statement)\b", re.I)
    first = [c for c in chunks(lines[0]) if not title.match(c.text)]
    raw = first[0].text if first else ""
    raw = re.split(r"\s+-\s+", raw)[0]  # "Name - street, city" sender line
    best, score = None, 0.0
    for name in VENDOR_MASTER:
        r = difflib.SequenceMatcher(None, raw.casefold(), name.casefold()).ratio()
        if r > score:
            best, score = name, r
    if best and score >= 0.85:
        return best, 0.97 if score > 0.98 else 0.9, f"letterhead matched master ({score:.2f})"
    return raw.title() if raw.isupper() else raw, 0.6, "letterhead (no master match)"


def extract_currency(text: str) -> tuple[Optional[str], float, str]:
    codes = re.findall(r"\b(USD|EUR|GBP)\b", text)
    if codes:
        return max(set(codes), key=codes.count), 0.97, "ISO code"
    symbols = {"$": "USD", "€": "EUR", "£": "GBP"}
    counts = {code: text.count(sym) for sym, code in symbols.items()}
    code, n = max(counts.items(), key=lambda kv: kv[1])
    if n:
        return code, 0.8, "currency symbol"
    return None, 0.0, "not found"


def extract_totals(lines: list[str], res: ExtractionResult) -> None:
    """Subtotal / tax / total: chunk-start label + last money token on that line."""
    found: dict[str, tuple[float, str]] = {}
    rate: Optional[float] = None
    for line in lines:
        for ch in chunks(line):
            for name, rx in (("subtotal", SUBTOTAL_RE), ("tax", TAX_RE), ("total", TOTAL_RE)):
                if rx.match(ch.text):
                    after = line[ch.col + len(ch.text):]
                    label_part = ch.text
                    # receipt style: label and value in one chunk
                    nums = money_tokens(after) or money_tokens(RATE_RE.sub("", label_part)[len(label_part.split()[0]):])
                    if name == "tax":
                        m = RATE_RE.search(label_part)
                        if m:
                            rate = parse_number(m.group(1).replace(",", "."))
                    if nums:
                        found[name] = (nums[-1], label_part)
                    break
    for name in ("subtotal", "tax", "total"):
        if name in found:
            res.set(name, round(found[name][0], 2), 0.9, f"label '{found[name][1][:20]}'")
        else:
            res.set(name, None, 0.0, "not found")
    res.set("tax_rate", rate, 0.9 if rate is not None else 0.0,
            "percent in tax label" if rate is not None else "not found")


def _is_number_chunk(t: str) -> bool:
    return parse_number(t) is not None and re.fullmatch(r"[$€£]?-?[\d.,]+\s*[$€£]?", t) is not None


def extract_line_items(lines: list[str]) -> tuple[list[dict], float, str]:
    """Table rows between the column header and the totals block (or receipt lines)."""
    # receipt style: "2 x Description @ 12.00 = 24.00"
    receipt = [RECEIPT_ITEM_RE.match(l.strip()) for l in lines]
    receipt_items = [
        {"description": m.group(2).strip(), "quantity": parse_number(m.group(1)),
         "unit_price": parse_number(m.group(3)), "amount": parse_number(m.group(4))}
        for m in receipt if m
    ]
    if receipt_items:
        return receipt_items, 0.9, "receipt pattern 'q x desc @ p = a'"

    header_idx, desc_col = None, 0
    for i, line in enumerate(lines):
        cs = chunks(line)
        if any(HEADER_DESC_RE.match(c.text) for c in cs) and any(HEADER_QTY_RE.match(c.text) for c in cs):
            header_idx = i
            desc_col = next(c.col for c in cs if HEADER_DESC_RE.match(c.text))
            break
    if header_idx is None:
        return [], 0.0, "no table header"

    items: list[dict] = []
    for line in lines[header_idx + 1:]:
        cs = chunks(line)
        if not cs:
            continue
        if any(SUBTOTAL_RE.match(c.text) or TOTAL_RE.match(c.text) for c in cs):
            break
        nums: list[float] = []
        while cs and _is_number_chunk(cs[-1].text) and len(nums) < 3:
            nums.insert(0, parse_number(cs.pop().text))  # type: ignore[arg-type]
        # drop a leading position number ("Pos." column)
        if cs and re.fullmatch(r"\d{1,3}", cs[0].text) and cs[0].col < desc_col - 1:
            cs = cs[1:]
        desc = " ".join(c.text for c in cs).strip()
        if len(nums) == 3 and desc:
            items.append({"description": desc, "quantity": nums[0],
                          "unit_price": nums[1], "amount": nums[2]})
        elif not nums and desc and items and cs[0].col <= desc_col + 2:
            items[-1]["description"] += " " + desc  # wrapped description line
        elif desc and not nums:
            continue
    conf = 0.9 if items else 0.0
    return items, conf, f"table under header line {header_idx + 1}"


def extract_fields(text: str, file: str = "") -> ExtractionResult:
    """Run every rule-based field extractor over layout text."""
    lines = [l for l in text.splitlines() if l.strip()]
    res = ExtractionResult(file=file)

    val, conf, how = _label_value(lines, LABELS["invoice_number"])
    if val:
        val = val.split()[0]
    res.set("invoice_number", val, conf if val else 0.0, how)

    for name in ("invoice_date", "due_date"):
        raw, conf, how = _label_value(lines, LABELS[name])
        d = parse_date(raw) if raw else None
        if d is None and raw and "receipt" in raw.lower():
            res.set(name, None, 0.9, how + " -> due on receipt")
        elif d is None and raw and raw.strip() == "-":
            res.set(name, None, 0.75, how + " -> blank")
        else:
            res.set(name, d.isoformat() if d else None, conf if d else 0.0, how)

    v, conf, how = extract_vendor(lines)
    res.set("vendor_name", v, conf, how)
    b, conf, how = _label_value(lines, LABELS["bill_to"], block=True)
    res.set("bill_to", b, conf if b else 0.0, how)
    c, conf, how = extract_currency(text)
    res.set("currency", c, conf, how)
    extract_totals(lines, res)
    items, conf, how = extract_line_items(lines)
    res.set("line_items", items, conf, how)
    return res
