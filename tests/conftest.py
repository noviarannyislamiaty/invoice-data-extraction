import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from invoice_extract.generator import generate, generate_holdout  # noqa: E402
from invoice_extract.pipeline import process_folder  # noqa: E402


@pytest.fixture(scope="session")
def dataset(tmp_path_factory):
    root = tmp_path_factory.mktemp("data")
    generate(root, n=40, seed=42)
    truths = json.loads((root / "ground_truth.json").read_text())
    results = process_folder(root / "invoices")
    return root, truths, results


@pytest.fixture(scope="session")
def holdout(tmp_path_factory):
    root = tmp_path_factory.mktemp("holdout")
    generate_holdout(root, n=6)
    truths = json.loads((root / "ground_truth.json").read_text())
    return truths, process_folder(root / "invoices")
