"""Score frozen predictions. Missing predictions count as processing failures."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path

from reference import HERE, SPLITS, read_labels


FIELDS = ("vendor_id", "invoice_no", "invoice_date", "due_date", "po_number", "currency",
          "subtotal", "tax", "shipping", "discount", "total", "tax_id", "bank_last4",
          "remit_to", "line_items")


def same(field, actual, expected):
    if field in {"subtotal", "tax", "shipping", "discount", "total"} and actual is not None and expected is not None:
        try:
            return Decimal(str(actual)) == Decimal(expected)
        except InvalidOperation:
            return False
    return actual == expected


def count(numerator, denominator):
    return {"correct": numerator, "total": denominator}


def evaluate(rows, predictions):
    by_name = {}
    for item in predictions:
        if item["file"] in by_name:
            raise ValueError(f"Duplicate prediction: {item['file']}")
        by_name[item["file"]] = item
    known = {row["file"] for row in rows}
    if by_name.keys() - known:
        raise ValueError("Predictions contain files outside the selected split.")
    expected_exceptions = [row for row in rows if row["expected_route"] in {"review", "reject"}]
    clean = [row for row in rows if row["expected_route"] == "approve"]
    def actual(row):
        route = (by_name.get(row["file"], {}).get("route") or "error").lower()
        return route if route in {"approve", "review", "reject", "replay"} else "error"
    def aggregate(subset):
        return count(sum(actual(r) == r["expected_route"] for r in subset), len(subset))
    fields = {}
    for field in FIELDS:
        labeled = [row for row in rows if row[field] is not None and field not in row["expected_fields_unreadable"]
                   and row["page_count"] > 0 and row["document_state"] not in {"password_protected", "non_invoice"}]
        matches = sum(field in by_name.get(row["file"], {}).get("fields", {}) and same(
                      field, by_name[row["file"]]["fields"][field], row[field]) for row in labeled)
        fields[field] = count(matches, len(labeled))
    groups = [defaultdict(list) for _ in range(3)]
    matrix = defaultdict(Counter)
    account_leaks = 0
    for row in rows:
        for code in row["scenario_ids"]:
            groups[0][code].append(row)
        groups[1][str(row["layout_family"])].append(row)
        groups[2][row["scan_quality"]].append(row)
        matrix[row["expected_route"]][actual(row)] += 1
        if row.get("full_account"):
            text = json.dumps(by_name.get(row["file"], {}))
            account_leaks += "0000000000000000" in "".join(c for c in text if c not in {" ", "-"})
    return {
        "false_approvals": count(sum(actual(r) == "approve" for r in expected_exceptions), len(expected_exceptions)),
        "clean_invoices_auto_approved": count(sum(actual(r) == "approve" for r in clean), len(clean)),
        "decision_accuracy": aggregate(rows),
        "per_field_accuracy": fields,
        "by_scenario": {key: aggregate(items) for key, items in sorted(groups[0].items())},
        "by_layout": {key: aggregate(items) for key, items in sorted(groups[1].items())},
        "by_scan": {key: aggregate(items) for key, items in sorted(groups[2].items())},
        "confusion_matrix": dict(matrix),
        "review_rate": count(sum(actual(r) == "review" for r in rows), len(rows)),
        "processing_failures": count(sum(actual(r) == "error" for r in rows), len(rows)),
        "placeholder_account_leaks": account_leaks,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("predictions", type=Path)
    parser.add_argument("--dataset", type=Path, default=HERE / "output")
    parser.add_argument("--split", choices=tuple(SPLITS), required=True)
    args = parser.parse_args()
    rows = [row for row in read_labels(args.dataset) if row["split"] == args.split]
    print(json.dumps(evaluate(rows, json.loads(args.predictions.read_text(encoding="utf-8"))), indent=2))
