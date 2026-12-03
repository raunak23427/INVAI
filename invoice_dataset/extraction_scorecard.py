"""Compare extraction modes on an independently labeled, frozen cohort."""

import argparse
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
import os
from pathlib import Path

from invoice_dataset.predict_app import run_case
from pipeline import ROOT

DATA = ROOT / "invoice_dataset" / "output"
AUDIT = ROOT / "invoice_dataset" / "extraction_audit"
REQUIRED_FIELDS = {"vendor", "invoice_number", "invoice_date", "po_number", "currency",
                   "subtotal", "tax", "total", "bank_last4"}
LINE_FIELDS = {"item_code", "description", "quantity", "unit_price", "amount"}
NUMBERS = {"subtotal", "tax", "total", "quantity", "unit_price", "amount"}


def same(field, expected, observed):
    if expected is None or observed is None:
        return expected is observed
    if field in NUMBERS:
        try:
            return Decimal(str(expected)) == Decimal(str(observed))
        except InvalidOperation:
            return False
    return " ".join(str(expected).casefold().split()) == " ".join(str(observed).casefold().split())


def facts_match(label, run):
    extracted = run["extracted"]
    for field, expected in label["fields"].items():
        observed = extracted.get(field) or {}
        if not same(field, expected, observed.get("value")) or (expected is not None and not observed.get("evidence")):
            return False
    expected = label["line_items"]
    observed = extracted["line_items"]
    return (len(expected) == len(observed) and all(
        item.get("evidence") and item.get("source_page")
        and all(same(field, value, item.get(field)) for field, value in line.items())
        for line, item in zip(expected, observed)
    ))


def read_frozen_inputs(labels_path):
    manifest = json.loads((AUDIT / "frozen_cases.json").read_text(encoding="utf-8"))
    reviewed = json.loads(labels_path.read_text(encoding="utf-8"))
    reviewer = reviewed.get("reviewer", "").strip()
    if not reviewer:
        raise ValueError("Enter the independent reviewer's name or ID before scoring.")
    cases = manifest["cases"]
    labels = {item["file"]: item for item in reviewed["cases"]}
    if len(labels) != len(reviewed["cases"]) or labels.keys() != {item["file"] for item in cases}:
        raise ValueError("Provide exactly one independent label per frozen PDF.")
    for name, label in labels.items():
        decision = label["expected"]
        if decision not in {"approve", "review", "reject"}:
            raise ValueError(f"{name}: supply an expected decision.")
        if decision == "review" and not label["required_review_checks"]:
            raise ValueError(f"{name}: supply the review reason keys.")
        if decision == "approve" and (
                not REQUIRED_FIELDS <= label["fields"].keys()
                or any(label["fields"][key] in {None, ""} for key in REQUIRED_FIELDS)
                or not label["line_items"] or any(
                    any(field not in item or item[field] is None for field in LINE_FIELDS)
                    for item in label["line_items"])):
            raise ValueError(f"{name}: supply verified header and per-row facts for the approval.")

    def verify(path, digest):
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Frozen input changed: {path.name}")

    verify(ROOT / "config/policy.json", manifest["policy_sha256"])
    verify(ROOT / "rules.py", manifest["rules_sha256"])
    for name, digest in manifest["reference_sha256"].items():
        verify(DATA / name, digest)
    for case in cases:
        verify(DATA / case["file"], case["sha256"])
    return reviewer, cases, labels


def score(cases, labels, mode):
    rows = []
    for case in cases:
        name = case["file"]
        observed = next(row for row in run_case(DATA, case, cases, mode) if row["file"] == name)
        label = labels[name]
        route = observed["route"]
        run = observed.get("run", {})
        review_checks = {check["rule"] for check in run.get("rules", []) if check["status"] == "review"}
        rows.append({
            "file": name, "expected": label["expected"], "actual": route,
            "verified_approval": label["expected"] == route == "approve" and facts_match(label, run),
            "correct_review_reason": label["expected"] == route == "review"
            and set(label["required_review_checks"]) <= review_checks,
            "observed_review_checks": sorted(review_checks),
            "error": observed.get("message"),
        })
    return {
        "route_matches": sum(row["expected"] == row["actual"] for row in rows),
        "total": len(rows),
        "verified_approvals": sum(row["verified_approval"] for row in rows),
        "expected_approvals": sum(row["expected"] == "approve" for row in rows),
        "false_approvals": sum(row["actual"] == "approve" and row["expected"] != "approve" for row in rows),
        "expected_exceptions": sum(row["expected"] != "approve" for row in rows),
        "correct_review_reasons": sum(row["correct_review_reason"] for row in rows),
        "expected_reviews": sum(row["expected"] == "review" for row in rows),
        "processing_errors": sum(row["actual"] == "error" for row in rows),
        "cases": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--mode", choices=("local", "groq", "both"), default="both")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Output already exists. Choose a new output path.")
    try:
        reviewer, cases, labels = read_frozen_inputs(args.labels)
        modes = ("local", "groq") if args.mode == "both" else (args.mode,)
        results = {}
        for mode in modes:
            if mode == "groq" and not os.getenv("GROQ_API_KEY"):
                results[mode] = {"status": "pending", "reason": "GROQ_API_KEY is unavailable."}
            else:
                results[mode] = score(cases, labels, mode)
        args.out.write_text(json.dumps({"reviewer": reviewer, "modes": results}, indent=2) + "\n", encoding="utf-8")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
