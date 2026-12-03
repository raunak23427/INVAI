"""Create actual INVAI predictions in isolated scratch databases."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from invoice_dataset.reference import HERE, SPLITS, read_csv, read_labels

import database
from pipeline import isolated_reference, run_and_save


def app_reference(root):
    vendors = [
        {"vendor_id": row["vendor_id"], "legal_name": row["legal_name"], "dba_name": row["trade_name"],
         "approved": "true" if row["status"] == "approved" else "false",
         "vendor_status": "active" if row["status"] == "approved" else "blocked",
         "bank_account_last4": row["bank_last4"], "currency": row["currency"],
         "ap_email": f"invoices@{row['contact_email_domain']}"}
        for row in read_csv(root / "vendors.csv")
    ]
    orders = [
        dict(row, po_date=row["issue_date"], status="open" if row["status"] == "partial" else row["status"],
             receiving_required="false", line_baseline_reconciled="true")
        for row in read_csv(root / "pos.csv")
    ]
    lines = [
        {"po_number": row["po_number"], "line_number": row["code"], "item_code": row["code"],
         "description": row["description"], "quantity_ordered": row["qty"], "unit_price": row["unit_price"],
         "quantity_invoiced_before_app": "0", "receiving_required": "false", "line_status": "open"}
        for row in read_csv(root / "po_lines.csv")
    ]
    return {"vendors.csv": vendors, "pos.csv": orders, "po_lines.csv": lines}


def run_case(root, target, rows, extraction_mode="local"):
    """Run the selected case and its prerequisites in a fresh, private database."""
    lookup = {row["file"]: row for row in rows}
    needed = set()

    def include(row):
        if row["file"] not in needed:
            needed.add(row["file"])
            for predecessor in row["depends_on"]:
                include(lookup[predecessor])

    include(target)
    ordered = sorted((lookup[file] for file in needed), key=lambda row: row["processing_order"])
    with TemporaryDirectory() as scratch, isolated_reference(app_reference(root)), \
         database.isolated_database(Path(scratch) / "case.db"):
        database.initialize()
        results = [observe(root, row, extraction_mode) for row in ordered]
    return results


def observe(root, row, extraction_mode="local"):
    path = root / row["file"]
    try:
        result = run_and_save(path.name, path.read_bytes(), extraction_mode=extraction_mode)
    except ValueError as error:
        return {"file": row["file"], "route": "error", "message": str(error), "fields": {}}
    except OSError:
        return {"file": row["file"], "route": "error", "message": "The invoice file could not be read.", "fields": {}}
    return {"file": row["file"], "route": "replay" if result.get("already_processed") else result["decision"],
            "run": result, "fields": {}}


def predict(root, split, limit=None):
    rows = [row for row in read_labels(root) if row["split"] == split]
    if limit is not None:
        rows = rows[:limit]
    records = app_reference(root)
    filenames = {}
    predictions = []
    with TemporaryDirectory() as scratch, isolated_reference(records):
        for row in rows:
            sequence = row.get("sequence") or row["file"]
            if sequence not in filenames:
                filenames[sequence] = len(filenames) + 1
            with database.isolated_database(Path(scratch) / f"{filenames[sequence]}.db"):
                database.initialize()
                prediction = predict_row(root, row)
            predictions.append(prediction)
    return predictions


def predict_row(root, row):
    path = root / row["file"]
    prediction = {"file": row["file"], "route": "error", "fields": {}}
    try:
        run = run_and_save(path.name, path.read_bytes(), extraction_mode="local")
        if run.get("already_processed"):
            prediction["route"] = "replay"
        else:
            extraction = run["extracted"]
            fields = {
                key: extraction[key]["value"] for key in (
                    "invoice_date", "due_date", "po_number", "currency", "subtotal", "tax",
                    "shipping", "total", "bank_last4"
                )
            }
            fields["invoice_no"] = extraction["invoice_number"]["value"]
            fields["vendor_id"] = (run.get("matched_vendor") or {}).get("vendor_id")
            fields["tax_id"] = extraction["vendor_tax_id"]["value"]
            fields["remit_to"] = extraction["remit_to"]["value"]
            fields["line_items"] = [
                {"code": line["item_code"], "description": line["description"], "qty": line["quantity"],
                 "unit_price": f"{line['unit_price']:.2f}", "amount": f"{line['amount']:.2f}"}
                for line in extraction.get("line_items", [])
            ]
            prediction.update(route=run["decision"], fields=fields)
    except (ValueError, OSError):
        pass
    except Exception as exc:
        prediction["error_type"] = type(exc).__name__
    return prediction

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=HERE / "output")
    parser.add_argument("--split", choices=tuple(SPLITS), default="dev")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.out.exists():
        raise FileExistsError(args.out)
    predictions = predict(args.dataset, args.split, args.limit)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(predictions, stream, ensure_ascii=False, indent=2)
    print(f"Wrote {len(predictions)} observed {args.split} predictions.")
