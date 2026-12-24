# Invoice Data Extraction: PDF to validated JSON and Excel

Category: Document AI / Data Extraction

All companies, vendors, customers and invoices in this project are fictional. The data is synthetic and generated with a fixed seed.

## Client problem

Halberd & Quill Accounting (fictional) receives supplier invoices from its clients as PDFs. Each vendor uses its own layout: US-style tables, a European invoice with `1.234,56 €` amounts and `dd.mm.yyyy` dates, a till-receipt style "tax invoice", and so on. Staff retype invoice numbers, dates, parties, line items and totals into spreadsheets. It is slow, typos get through, and vendor arithmetic mistakes go unnoticed.

The firm wants:
- structured JSON for every invoice,
- an Excel file the bookkeepers can work from,
- a clear review queue for anything doubtful, so nobody has to re-check every document.

## Solution

An offline pipeline with no API keys and no network:

1. **Synthetic data**: 40 invoices from 4 fictional vendors in 4 different layouts, rendered with reportlab. Ground truth is saved alongside. Label wording varies between invoices (`Invoice No:` / `Invoice #:` / `Inv. Number:`, `Bill To:` / `Invoice To:`, `BILLED TO` / `CLIENT`). Long descriptions wrap onto a second line. Some receipts say "Payment due on receipt". 5 invoices contain deliberate vendor arithmetic mistakes.
2. **Text extraction** with `pypdf` in layout mode, so column positions survive.
3. **Rule/regex + layout-heuristic extractor**. Each line is split into chunks at runs of 2+ spaces, and every chunk keeps its column.
   - Labels match only at the start of a chunk, so `Date:` never fires inside `Due Date:`.
   - Values are read inline, from the next chunk, or from the chunk directly below the label in the same column (used for address blocks such as Bill To).
   - Line items are read from the table under the detected header row. Wrapped description lines are merged, and `Pos.` numbers are dropped. Receipts use a `q x desc @ price = amount` pattern.
   - Numbers are parsed in both US (`1,234.56`) and European (`1.234,56`) formats.
   - The vendor name is snapped to the firm's vendor master list with fuzzy matching.
4. **Validation** with a pydantic `Invoice` schema plus arithmetic checks: qty x unit = amount, line sum = subtotal, subtotal x rate = tax, subtotal + tax = total, and due date not before invoice date.
5. **Confidence scores** for each field. The score is set by how the value was found and then calibrated by validation:
   - if the arithmetic balances, the money fields rise to at least 0.98,
   - if it does not, they are capped at 0.5 and the invoice goes to review,
   - fields that fail the schema drop to 0.
6. **Export** to JSON and to Excel with four sheets: `Invoices`, `Line Items` (with a per-row qty x unit check), `Review Queue` (reasons plus empty reviewer columns) and `Accuracy`. Low-confidence cells are shaded.
7. **Evaluation** compares every field of every invoice with ground truth. It also checks a **holdout of 12 invoices in a 5th layout the rules were never written for**.
8. **Optional Claude adapter** (`--engine claude`). It calls `claude-sonnet-5-5` through the Anthropic SDK with structured output (`messages.parse` with a pydantic schema). The prompt tells the model to copy printed values and not fix arithmetic. Its output goes through the same validation, confidence and export path.

## Architecture

```
 generator.py (reportlab, seed 42)      data/invoices/*.pdf + ground_truth.json
                │                         data/holdout_unseen_layout/ (5th layout)
                ▼
 pdf_text.py ── pypdf layout-mode text (columns preserved)
                │
                ▼
 extractor.py ── chunking by column ─► label rules ─► table/receipt line-item parser
   (rules)        US/EU number + multi-format date parsing, vendor-master fuzzy match
   llm_adapter.py (optional Claude structured output, same interface)
                │  ExtractionResult(values, confidence, method)
                ▼
 validation.py ── pydantic Invoice schema + arithmetic checks ─► calibrated confidence
                │                                             ─► review reasons
                ▼
 exporter.py ── outputs/extracted_invoices.json + .xlsx (Invoices | Line Items |
                │                                       Review Queue | Accuracy)
 evaluate.py ── field accuracy, per-layout exact match, anomaly precision/recall
 figures.py  ── side_by_side*.png, accuracy_per_field.png
```

## How to run

```bash
python3 -m pip install -r requirements.txt
python3 -m invoice_extract demo --regenerate      # regenerate data, run everything
python3 -m invoice_extract demo                   # reuse data/ as shipped
python3 -m invoice_extract extract data/invoices/invoice_003.pdf   # one invoice -> JSON
python3 -m pytest -q
```

Optional LLM engine (not used by tests):

```bash
python3 -m pip install anthropic
ant auth login   # or: export ANTHROPIC_API_KEY=...
python3 -m invoice_extract demo --engine claude   # writes *_claude.* files to outputs/
```

The side-by-side figure uses `pdftoppm` (poppler) to rasterise the page when it is installed. Without it, the figure falls back to drawing the PDF's text layer.

## Measured demo results

These numbers come from `python3 -m invoice_extract demo` and are stored in `outputs/metrics.json`.

| Metric | Main set (40 invoices, 4 layouts) | Holdout (12 invoices, unseen 5th layout) |
|---|---|---|
| Mean field accuracy (11 fields) | **100.0%** | 45.5% |
| Document exact match (all fields right) | 100.0% (10/10 per layout) | 0% |
| Line-item cell accuracy (166 items x 4 cells) | 100.0% | line items 100% |
| Routed to review queue | 5 / 40 | 12 / 12 |
| Silent errors (wrong field, *not* flagged) | 0 | **0** |
| Vendor arithmetic errors caught | 5 / 5 (precision 1.00, recall 1.00) | n/a |

The 5 flagged invoices in the main set are exactly the 5 with injected vendor mistakes:
- 3 have a total that does not equal subtotal + tax,
- 1 has tax that does not match the stated rate,
- 1 has a line amount that does not equal qty x unit.

How to read these numbers:
- 100% on the main set means the rules cover these four layouts and their label variants. It does not mean the system handles any invoice in the world.
- The holdout shows the honest limit. On a layout the rules were never written for (`Document No.`, `Billing date`, `Net`, `Invoice total`, `yyyy/mm/dd` dates), only vendor, currency, tax rate, tax and line items come out right.
- Every one of those holdout invoices still goes to the review queue, with missing-field schema errors and a low vendor-master score. None of them gets through silently.

The real onboarding step for a new vendor layout is to add a few label patterns or to use the Claude engine.

Output files:
- `outputs/side_by_side.png`: source invoice next to the extracted fields with confidence bars (auto-approved example).
- `outputs/side_by_side_flagged.png`: the same view for an invoice whose printed total does not reconcile (needs review).
- `outputs/accuracy_per_field.png`: per-field accuracy, main set vs unseen-layout holdout.
- `outputs/extracted_invoices.json`, `outputs/extracted_invoices.xlsx`, `outputs/metrics.json`.

## What is tested / limitations

The 24 pytest tests run offline in under a second. They cover:
- US/EU number parsing and date formats,
- column chunking,
- deterministic generation,
- 100% field accuracy across all 4 layouts,
- flagging of the injected arithmetic errors and nothing else,
- wrapped descriptions and "due on receipt",
- schema rejection of incomplete extractions,
- each arithmetic rule,
- the evaluation metric,
- the unseen-layout holdout going to review with no silent errors,
- the JSON and Excel exports (sheet names and row counts),
- the Claude adapter's mapping, using a fake client.

Not tested or known limits:
- **The real Claude API call has not been run here.** No key was used, so there is no measured LLM accuracy. The adapter is only checked against a mocked `messages.parse` response. The request includes the server-side refusal-fallback beta (`fallbacks: "default"`), sent through `extra_headers` / `extra_body`, and that path is also untested.
- Text-based PDFs only. Scanned or photographed invoices need OCR first (for example Tesseract or a vision model), which is not included.
- Single-page invoices. Discounts, shipping lines, multiple tax rates and credit notes are not modelled.
- The synthetic layouts are clean. Real vendor PDFs vary more, so expect lower accuracy until label rules are added for each vendor, as the holdout shows.
- Confidence scores are heuristic, not statistically calibrated probabilities.
