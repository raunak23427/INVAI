import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import database
from pipeline import ROOT, run_and_save, run_invoice


def evaluate_samples(extraction_mode="local"):
    expected = json.loads((ROOT / "expected.json").read_text(encoding="utf-8"))
    ocr_available = bool(shutil.which("tesseract"))
    duplicate_seed = []
    rows = []
    for case in expected:
        path = ROOT / "sample_invoices" / case["file"]
        decision_key = f"decision_{extraction_mode}_ocr" if extraction_mode == "local" and ocr_available else f"decision_{extraction_mode}"
        expected_decision = case.get(decision_key, case.get(f"decision_{extraction_mode}", case["decision"]))
        try:
            # Keep examples independent. Only duplicate-specific cases receive
            # an explicit prior invoice, so incidental equal totals elsewhere
            # in the corpus do not contaminate their expected decisions.
            prior_runs = duplicate_seed if path.name in {"possible_duplicate.pdf", "exact_duplicate.pdf"} else []
            result = run_invoice(path.name, path.read_bytes(), prior_runs=prior_runs, extraction_mode=extraction_mode)
        except Exception as exc:
            rows.append({"file": path.name, "expected": expected_decision, "actual": "error",
                         "correct": False, "note": case["note"], "fields": {},
                         "error": str(exc), "run": None, "review_reasons": []})
            continue
        extracted = result["extracted"]
        comparisons = {}
        for field, expected_value in case.get("truth", {}).items():
            if field == "line_item_count":
                actual_value = len(extracted.get("line_items") or [])
                matched = actual_value == expected_value
            else:
                actual_value = (extracted.get(field) or {}).get("value")
                matched = None
            if field != "line_item_count" and field in {"subtotal", "tax", "shipping", "other_charges", "total"} and actual_value is not None and expected_value is not None:
                matched = float(actual_value) == float(expected_value)
            elif field != "line_item_count":
                matched = actual_value == expected_value
            comparisons[field] = {"expected": expected_value, "actual": actual_value, "correct": matched}
        rows.append({"file": path.name, "expected": expected_decision, "actual": result["decision"],
                     "correct": result["decision"] == expected_decision, "note": case["note"],
                     "fields": comparisons, "error": None,
                     "review_reasons": [{"rule": rule["rule"], "status": rule["status"], "reason": rule["reason"]}
                                        for rule in result["rules"] if rule["status"] in {"review", "reject"}]})
        if path.name == "happy_path.pdf":
            duplicate_seed = [{"run_id": result["run_id"], "vendor": result["vendor"],
                               "invoice_number": result["invoice_number"], "total": result["total"],
                               "invoice_date": result["invoice_date"], "currency": (extracted.get("currency") or {}).get("value")}]
    labels = ["approve", "review", "reject"]
    confusion = {expected_label: {actual_label: 0 for actual_label in labels + ["error"]} for expected_label in labels}
    for row in rows:
        if row["expected"] in confusion:
            confusion[row["expected"]][row["actual"] if row["actual"] in labels else "error"] += 1
    return rows


def critical_field_metrics(rows):
    """Return labeled accuracy for critical fields; line_items is count-only."""
    names = ("vendor", "invoice_number", "invoice_date", "po_number", "currency",
             "total", "bank_last4", "line_item_count")
    metrics = []
    for name in names:
        comparisons = [row.get("fields", {}).get(name) for row in rows]
        comparisons = [item for item in comparisons if item is not None]
        correct = sum(bool(item["correct"]) for item in comparisons)
        metrics.append({"field": "line_items (count)" if name == "line_item_count" else name,
                        "correct": correct, "labeled": len(comparisons),
                        "accuracy": correct / len(comparisons) if comparisons else None})
    return metrics


def evaluate_uploads(invoices, extraction_mode="local", ordered=False, on_progress=None):
    """Process each uploaded PDF in a private ledger scoped to this evaluation."""
    rows = []
    with TemporaryDirectory(prefix="invai-evaluation-") as directory, \
            database.isolated_database(Path(directory) / "invoices.db"):
        database.initialize()
        for index, (filename, content, expected) in enumerate(invoices, start=1):
            if on_progress:
                on_progress(index, filename)
            row = {"file": filename, "expected": expected, "actual": "error",
                   "invoice": None, "supplier": None, "po": None, "total": None,
                   "reasons": [], "error": None}
            try:
                if ordered:
                    result = run_and_save(filename, content, extraction_mode=extraction_mode)
                    if result.get("already_processed"):
                        row["actual"] = "replay"
                        row["reasons"] = ["Identical file already processed in this batch."]
                        rows.append(row)
                        continue
                else:
                    result = run_invoice(filename, content, prior_runs=[], extraction_mode=extraction_mode)
                currency = (result["extracted"].get("currency") or {}).get("value")
                amount = result["total"]
                row.update(
                    actual=result["decision"], invoice=result["invoice_number"], supplier=result["vendor"],
                    po=(result["extracted"].get("po_number") or {}).get("value"),
                    total=f"{currency or 'Unknown currency'} {amount:,.2f}" if amount is not None else None,
                    reasons=[rule["reason"] for rule in result["rules"] if rule["status"] in {"review", "reject"}],
                )
            except (ValueError, OSError) as error:
                row["error"] = str(error)
            except Exception:
                row["error"] = "This invoice could not be processed."
            rows.append(row)
    return rows
