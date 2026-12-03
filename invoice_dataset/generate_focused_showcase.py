"""Generate focused PDFs using the app's stock vendor and PO records."""
from datetime import date
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import base, bill_lines, money, recalc
from layouts import render, scan
from reference import HERE, read_csv


# Each fixture targets a specific check. A separate vendor/PO keeps the
# live demo cases from consuming each other's receipts.
CASES = (
    ("judge-scan-missing", "Judge · Black-and-white scan with no invoice number", 22, 1, "grayscale",
     {"invoice_no": None}, "review", "completeness"),
    ("placeholder-number", "Placeholder invoice number · TBD", 23, 1, "digital",
     {"invoice_no": "TBD"}, "review", "invoice_number_placeholder"),
    ("future-date", "Future invoice date", 24, 1, "digital",
     {"invoice_date": "2027-01-24", "due_date": "2027-02-23"}, "review", "invoice_date"),
    ("due-before-invoice", "Due date before invoice date", 25, 1, "digital",
     {"due_date": "2026-11-21"}, "review", "due_date_before_invoice"),
    ("po-missing", "Missing purchase order · two-page invoice", 26, 11, "digital",
     {"po_number": None, "printed_po": None}, "review", "purchase_order"),
    ("wrong-currency", "EUR invoice against a USD purchase order", 27, 1, "digital",
     {"currency": "EUR"}, "review", "currency"),
    ("bank-suffix-missing", "Bank account suffix omitted", 28, 1, "digital",
     {"bank_last4": "", "notes_printed": "Licensing service period: November 2026."}, "review", "bank"),
    ("non-invoice", "Quote with invoice-like fields", 30, 1, "digital",
     {"document_state": "non_invoice", "document_title": "Quote"}, "review", "non_invoice_document"),
    ("multiple-invoices", "Two invoices in one PDF", 31, 1, "digital",
     {"document_state": "multiple_invoices"}, "review", "multiple_invoice_numbers"),
    ("po-multiple", "Two competing purchase order references", 32, 1, "digital",
     {"notes_printed": "Invoice billed against purchase order PO-2027."}, "review", "po_reference_conflict"),
    ("lookalike-supplier", "Lookalike supplier name", 33, 1, "digital",
     {"vendor_name_as_printed": "Crown Aider Data Services Co."}, "review", "vendor"),
    ("bank-remit-reordered", "Landscape milestone layout with a bank-change note", 35, 13, "digital",
     {"notes_printed": "We changed our bank account. Verify this payment change with our usual contact."},
     "review", "urgent_bank_change"),
    ("mixed-language-photo", "French invoice photographed with shadows", 36, 9, "phone_photo",
     {"language": "fr", "number_format": "eu", "date_format": "dmy"}, "review", None),
    ("low-contrast-service", "Low-contrast service invoice with stacked labels", 38, 2, "low_contrast",
     {}, "review", None),
)


def generate():
    master = HERE.parent / "data"
    vendors = {row["vendor_id"]: row for row in read_csv(master / "vendors.csv")}
    orders = {row["po_number"]: row for row in read_csv(master / "pos.csv")}
    lines = read_csv(master / "po_lines.csv")
    output = HERE / "app_ready"
    manifest_path = output / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    new_files = {f"{key}.pdf" for key, *_ in CASES}
    manifest = [entry for entry in manifest if entry["file"] not in new_files]
    with TemporaryDirectory(dir=HERE) as temp:
        stage = Path(temp)
        for ordinal, (key, label, number, family, treatment, changes, expected, check) in enumerate(CASES, 120):
            vendor = vendors[f"V{number:03d}"]
            po = orders[f"PO-{1994 + number}"]
            schedule = [{**line, "code": line["item_code"]} for line in lines if line["po_number"] == po["po_number"]]
            issuer = {**vendor, "bank_last4": vendor["bank_account_last4"],
                      "contact_email_domain": vendor["ap_email"].partition("@")[2]}
            row = base(issuer, po, schedule, "demo", ordinal, family)
            row.update(ordinal=ordinal, invoice_no=f"CASE-{number:03d}-26",
                       invoice_date=max(date.fromisoformat(po["po_date"]), date(2026, 11, 24)).isoformat(),
                       is_scan=treatment != "digital", scan_quality=treatment)
            row["line_items"] = bill_lines(schedule, [1, 1])
            recalc(row)
            row.update(changes)
            filename = f"{key}.pdf"
            path = stage / filename
            source = stage / "original.pdf" if row["is_scan"] else path
            row["page_count"] = render(row, source)
            if row["is_scan"]:
                scan(source, path, row)
            manifest.append({"file": filename, "label": label, "vendor": vendor["legal_name"],
                             "po": po["po_number"], "treatment": treatment,
                             "expected_route": expected, "expected_check": check})
        for filename in new_files:
            (stage / filename).replace(output / filename)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Added {len(CASES)} focused samples; {len(manifest)} files in the live menu.")


if __name__ == "__main__":
    generate()
