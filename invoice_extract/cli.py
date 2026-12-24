"""Command line interface.

    python -m invoice_extract demo              # generate data, extract, validate, export, evaluate
    python -m invoice_extract extract FILE.pdf  # print one invoice as JSON
    python -m invoice_extract demo --engine claude   # optional, needs the anthropic SDK + credentials
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .evaluate import evaluate
from .exporter import export_excel, export_json
from .figures import accuracy_chart, side_by_side
from .generator import generate, generate_holdout
from .pipeline import process_folder, process_pdf

ROOT = Path(__file__).resolve().parent.parent


def _engine(name: str):
    if name == "claude":
        from .llm_adapter import ClaudeExtractor

        return ClaudeExtractor()
    return None


def run_demo(data_dir: Path, out_dir: Path, engine_name: str = "rules", regenerate: bool = False) -> dict:
    """Full pipeline over the synthetic set; writes JSON, Excel, metrics and PNGs."""
    gt_path = data_dir / "ground_truth.json"
    if regenerate or not gt_path.exists():
        generate(data_dir)
    truths = json.loads(gt_path.read_text(encoding="utf-8"))
    hold_dir = data_dir / "holdout_unseen_layout"
    if regenerate or not (hold_dir / "ground_truth.json").exists():
        generate_holdout(hold_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    results = process_folder(data_dir / "invoices", _engine(engine_name))
    metrics = evaluate(results, truths)
    metrics["engine"] = engine_name
    hold_truth = json.loads((hold_dir / "ground_truth.json").read_text(encoding="utf-8"))
    hold_results = process_folder(hold_dir / "invoices", _engine(engine_name))
    hold = evaluate(hold_results, hold_truth)
    metrics["holdout_unseen_layout"] = {k: hold[k] for k in (
        "n_invoices", "field_accuracy", "mean_field_accuracy", "document_exact_match",
        "review_queue_size", "silent_error_invoices")}
    suffix = "" if engine_name == "rules" else f"_{engine_name}"
    export_json(results, out_dir / f"extracted_invoices{suffix}.json")
    export_excel(results, out_dir / f"extracted_invoices{suffix}.xlsx", metrics)
    (out_dir / f"metrics{suffix}.json").write_text(json.dumps(metrics, indent=2, default=str), encoding="utf-8")
    accuracy_chart(metrics, out_dir / f"accuracy_per_field{suffix}.png")
    # showcase: one clean invoice with wrapped descriptions and one flagged invoice
    flagged = [r for r in results if r.needs_review]
    side_by_side(data_dir / "invoices" / results[0].file, results[0], out_dir / f"side_by_side{suffix}.png")
    if flagged:
        f = flagged[0]
        side_by_side(data_dir / "invoices" / f.file, f, out_dir / f"side_by_side_flagged{suffix}.png")
    return metrics


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="invoice_extract", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("demo", help="run the full pipeline on the synthetic invoice set")
    d.add_argument("--data", type=Path, default=ROOT / "data")
    d.add_argument("--out", type=Path, default=ROOT / "outputs")
    d.add_argument("--engine", choices=["rules", "claude"], default="rules")
    d.add_argument("--regenerate", action="store_true", help="re-create the synthetic PDFs")
    e = sub.add_parser("extract", help="extract one PDF and print JSON")
    e.add_argument("pdf", type=Path)
    e.add_argument("--engine", choices=["rules", "claude"], default="rules")
    args = ap.parse_args(argv)

    if args.cmd == "demo":
        m = run_demo(args.data, args.out, args.engine, args.regenerate)
        print(f"Invoices processed     : {m['n_invoices']}")
        print(f"Mean field accuracy    : {m['mean_field_accuracy']:.2%}")
        print(f"Document exact match   : {m['document_exact_match']:.2%}")
        print(f"Line-item cell accuracy: {m['line_item_cell_accuracy']:.2%}")
        for f, a in m["field_accuracy"].items():
            print(f"  {f:<15} {a:.2%}")
        an = m["arithmetic_anomaly_detection"]
        print(f"Arithmetic-error flags : precision {an['precision']:.2f}, recall {an['recall']:.2f} "
              f"(TP {an['true_positive']}, FP {an['false_positive']}, FN {an['false_negative']})")
        print(f"Review queue size      : {m['review_queue_size']} (silent errors: {m['silent_error_invoices']})")
        h = m["holdout_unseen_layout"]
        print(f"Holdout (unseen layout, n={h['n_invoices']}): mean field accuracy {h['mean_field_accuracy']:.2%}, "
              f"routed to review {h['review_queue_size']}/{h['n_invoices']}, silent errors {h['silent_error_invoices']}")
        for f, a in h["field_accuracy"].items():
            print(f"  {f:<15} {a:.2%}")
        print(f"Outputs written to     : {args.out}")
    else:
        r = process_pdf(args.pdf, _engine(args.engine))
        print(json.dumps(r.to_dict(), indent=2, default=str))


if __name__ == "__main__":
    main()
