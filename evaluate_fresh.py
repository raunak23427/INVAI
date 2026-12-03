"""Evaluate the frozen validation cases through the saved-run entry point."""
import argparse
import hashlib
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

import database
from pipeline import ROOT, run_and_save


def evaluate(corpus=ROOT / "fresh_validation"):
    manifest = json.loads((corpus / "frozen_labels.json").read_text(encoding="utf-8"))
    documents = {}
    for case in manifest["cases"]:
        content = (corpus / case["file"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != case["sha256"]:
            raise ValueError(f"Frozen PDF hash differs for {case['file']}")
        documents[case["file"]] = content

    rows = []
    original_path = database.DB_PATH
    try:
        with TemporaryDirectory() as directory:
            for case in manifest["cases"]:
                database.DB_PATH = Path(directory) / f"{case['sequence'] or case['file']}.db"
                database.initialize()
                row = {**case}
                try:
                    result = run_and_save(case["file"], documents[case["file"]])
                    row["actual"] = result["decision"]
                    row["reasons"] = [rule["reason"] for rule in result["rules"]
                                      if rule["status"] in {"review", "reject"}]
                except Exception as error:
                    row["actual"] = "error"
                    row["reasons"] = [f"{type(error).__name__}: {error}"]
                rows.append(row)
    finally:
        database.DB_PATH = original_path

    clean = [row for row in rows if row["expected"] == "approve"]
    exceptions = [row for row in rows if row["expected"] != "approve"]
    return {
        "labeling": manifest["labeling"],
        "extractor": "local",
        "tesseract_available": bool(shutil.which("tesseract")),
        "metrics": {
            "false_approvals": [sum(row["actual"] == "approve" for row in exceptions), len(exceptions)],
            "clean_approval_recall": [sum(row["actual"] == "approve" for row in clean), len(clean)],
            "review_rate": [sum(row["actual"] == "review" for row in rows), len(rows)],
            "processing_failures": [sum(row["actual"] == "error" for row in rows), len(rows)],
            "decision_matches": [sum(row["expected"] == row["actual"] for row in rows), len(rows)],
        },
        "cases": rows,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--corpus", type=Path, default=ROOT / "fresh_validation")
    args = parser.parse_args()
    report = json.dumps(evaluate(args.corpus), indent=2) + "\n"
    if args.output:
        with args.output.open("x", encoding="utf-8") as target:
            target.write(report)
    print(report)
