import json
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

from invoice_extract.evaluate import evaluate, field_correct
from invoice_extract.exporter import export_excel, export_json
from invoice_extract.extractor import FIELDS, chunks, extract_fields, parse_date, parse_number
from invoice_extract.generator import generate
from invoice_extract.llm_adapter import ClaudeExtractor
from invoice_extract.schema import Invoice, arithmetic_issues
from invoice_extract.validation import validate


@pytest.mark.parametrize("token,expected", [
    ("1,234.56", 1234.56), ("1.234,56", 1234.56), ("$9,878.82", 9878.82), ("27,80", 27.8),
    ("7,5", 7.5), ("2626.83", 2626.83), ("12", 12.0), ("1,500", 1500.0), ("6.638,27 €", 6638.27),
])
def test_parse_number_us_and_european(token, expected):
    assert parse_number(token) == pytest.approx(expected)


@pytest.mark.parametrize("text,iso", [
    ("2026-03-17", "2026-03-17"), ("March 27, 2026", "2026-03-27"), ("Date: 14.02.2026", "2026-02-14"),
    ("Date: 13-Jul-2026", "2026-07-13"),
])
def test_parse_date_formats(text, iso):
    assert parse_date(text).isoformat() == iso


def test_chunks_keep_columns():
    cs = chunks("Bill To:            Invoice No:   BFP-1")
    assert [c.text for c in cs] == ["Bill To:", "Invoice No:", "BFP-1"]
    assert cs[0].col == 0 and cs[1].col == 20


def test_generator_is_deterministic(tmp_path):
    a = generate(tmp_path / "a", n=8, seed=3)
    b = generate(tmp_path / "b", n=8, seed=3)
    assert [x.invoice_number for x in a] == [x.invoice_number for x in b]
    assert [x.total for x in a] == [x.total for x in b]
    assert len(list((tmp_path / "a" / "invoices").glob("*.pdf"))) == 8
    assert {x.layout for x in a} == {"classic", "modern", "european", "receipt"}


def test_all_fields_match_ground_truth_on_known_layouts(dataset):
    _, truths, results = dataset
    m = evaluate(results, truths)
    assert m["n_invoices"] == 40
    # every field on every invoice of the 4 known layouts must be correct
    assert m["mean_field_accuracy"] == 1.0, m["field_errors"][:5]
    assert set(m["document_exact_match_by_layout"]) == {"classic", "modern", "european", "receipt"}


def test_injected_vendor_errors_are_flagged_and_only_those(dataset):
    _, truths, results = dataset
    by_file = {r.file: r for r in results}
    for t in truths:
        r = by_file[t["file"]]
        assert bool(r.arithmetic_issues) == t["has_arithmetic_error"], (t["file"], r.arithmetic_issues)
        if t["has_arithmetic_error"]:
            assert r.needs_review
            assert r.confidence["total"] <= 0.5
        else:
            assert r.confidence["total"] >= 0.98


def test_wrapped_descriptions_and_due_on_receipt(dataset):
    _, truths, results = dataset
    wrapped = [t for t in truths if any(len(li["description"]) > 36 for li in t["line_items"])
               and t["layout"] in ("classic", "european")]
    assert wrapped, "dataset should contain wrapped table rows"
    no_due = [t for t in truths if t["due_date"] is None]
    by_file = {r.file: r for r in results}
    for t in no_due:
        assert by_file[t["file"]].values["due_date"] is None
        assert by_file[t["file"]].confidence["due_date"] >= 0.7


def test_schema_rejects_incomplete_extraction():
    text = "Some Company\nTotal 100.00 USD"
    res = validate(extract_fields(text, "broken.pdf"))
    assert res.invoice is None
    assert res.schema_errors and res.needs_review
    assert res.confidence["invoice_number"] == 0.0


def test_arithmetic_checks_catch_each_error_type():
    base = dict(invoice_number="X-001", invoice_date="2026-01-01", due_date="2026-01-31",
                vendor_name="Acme", bill_to="Client", currency="USD",
                line_items=[{"description": "a", "quantity": 2, "unit_price": 10, "amount": 20}],
                subtotal=20, tax_rate=10, tax=2, total=22)
    assert arithmetic_issues(Invoice(**base)) == []
    assert any("total" in i for i in arithmetic_issues(Invoice(**{**base, "total": 23})))
    assert any("tax" in i for i in arithmetic_issues(Invoice(**{**base, "tax": 3, "total": 23})))
    bad_line = {**base, "line_items": [{"description": "a", "quantity": 2, "unit_price": 10, "amount": 25}]}
    assert any("line 1" in i for i in arithmetic_issues(Invoice(**bad_line)))
    assert any("due date" in i for i in arithmetic_issues(Invoice(**{**base, "due_date": "2025-12-01"})))


def test_evaluate_penalises_wrong_field(dataset):
    _, truths, results = dataset
    assert field_correct("vendor_name", "CALDERWICK IT SERVICES", "Calderwick IT Services")
    assert not field_correct("total", 100.0, 100.02)
    import copy
    broken = copy.deepcopy(results[:4])
    broken[0].values["total"] = 0.0
    m = evaluate(broken, truths)
    assert m["field_accuracy"]["total"] == 0.75


def test_unseen_layout_goes_to_review_not_silently_wrong(holdout):
    truths, results = holdout
    m = evaluate(results, truths)
    assert m["mean_field_accuracy"] < 1.0  # honest: rules do not fully generalise
    assert m["review_queue_size"] == m["n_invoices"]
    assert m["silent_error_invoices"] == 0


def test_json_and_excel_export(dataset, tmp_path):
    _, truths, results = dataset
    export_json(results, tmp_path / "out.json")
    data = json.loads((tmp_path / "out.json").read_text())
    assert len(data) == 40 and set(FIELDS) <= set(data[0]["data"])
    m = evaluate(results, truths)
    export_excel(results, tmp_path / "out.xlsx", m)
    wb = load_workbook(tmp_path / "out.xlsx")
    assert wb.sheetnames == ["Invoices", "Line Items", "Review Queue", "Accuracy"]
    assert wb["Invoices"].max_row == 41
    assert wb["Review Queue"].max_row - 1 == sum(r.needs_review for r in results)
    n_items = sum(len(r.values["line_items"]) for r in results)
    assert wb["Line Items"].max_row - 1 == n_items


def test_claude_adapter_maps_structured_output_with_fake_client():
    """No network: a fake client returns a parsed object shaped like messages.parse output."""
    from invoice_extract.llm_adapter import LLMInvoice

    parsed = LLMInvoice(invoice_number="Q-1", invoice_date="2026-02-01", due_date=None,
                        vendor_name="Acme", bill_to="Client", currency="EUR",
                        line_items=[{"description": "a", "quantity": 1, "unit_price": 5, "amount": 5}],
                        subtotal=5, tax_rate=20, tax=1, total=6)
    calls = {}

    class FakeMessages:
        def parse(self, **kw):
            calls.update(kw)
            return SimpleNamespace(stop_reason="end_turn", parsed_output=parsed)

    eng = ClaudeExtractor(model="claude-sonnet-5-5", client=SimpleNamespace(messages=FakeMessages()))
    out = validate(eng("invoice text", "x.pdf"))
    assert calls["model"] == "claude-sonnet-5-5" and calls["output_format"] is LLMInvoice
    assert out.values["invoice_date"] == "2026-02-01" and out.values["due_date"] is None
    assert out.arithmetic_issues == [] and not out.needs_review
