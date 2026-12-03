"""Draw a compact showcase tied to the unmodified INVAI master records."""
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from catalog import base, bill_lines, money, recalc
from layouts import render, scan
from reference import HERE, read_csv


EXAMPLES = (
    ("Color letterhead", 1, "digital"),
    ("Black-and-white scan", 1, "grayscale"),
    ("Low-contrast photocopy", 8, "low_contrast"),
    ("Skewed scan", 9, "skewed"),
    ("Phone photo with shadows", 2, "phone_photo"),
    ("Blurred scan", 1, "blurred"),
    ("Rotated landscape", 3, "digital"),
    ("Two-page invoice", 11, "digital"),
    ("Totals that disagree", 1, "digital"),
    ("Quantity above receipts", 1, "digital"),
    ("Vendor on onboarding hold", 1, "digital"),
    ("Bank-change request on a stamped scan", 1, "stamped"),
)


def generate():
    root = HERE.parent / "data"
    vendors = {row["vendor_id"]: row for row in read_csv(root / "vendors.csv")}
    orders = {row["po_number"]: row for row in read_csv(root / "pos.csv")}
    schedules = read_csv(root / "po_lines.csv")
    output = HERE / "app_ready"
    output.mkdir(exist_ok=False)
    manifest = []
    with TemporaryDirectory(dir=HERE) as tmp:
        scratch = Path(tmp) / "page.pdf"
        for index, (title, family, treatment) in enumerate(EXAMPLES, 1):
            supplier = f"V{index + 6:03d}"
            po = orders[f"PO-{2000 + index}"]
            master = vendors[supplier]
            vendor = {**master, "bank_last4": master["bank_account_last4"],
                      "contact_email_domain": master["ap_email"].partition("@")[2]}
            lines = [{**line, "code": line["item_code"]} for line in schedules if line["po_number"] == po["po_number"]]
            row = base(vendor, po, lines, "demo", index, family)
            row["invoice_no"] = f"STYLE-{supplier[1:]}-2611"
            row["line_items"] = bill_lines(lines, [1, 1])
            row["ordinal"] = index
            row["is_scan"] = treatment != "digital"
            row["scan_quality"] = treatment
            if index == 7:
                row["rotate"] = 180
            if index == 10:
                receipt = int(lines[0]["quantity_received"] or lines[0]["quantity_ordered"])
                row["line_items"] = bill_lines(lines, [receipt + 1, 1])
            recalc(row)
            if index == 9:
                row["balance_due"] = money(Decimal(row["total"]) - 25)
                row["total"] = money(Decimal(row["total"]) + 50)
            if index == 12:
                row["notes_printed"] = "We have a new bank account. Please verify the change before remittance."
            result = output / f"{index:02d}-{supplier.lower()}.pdf"
            row["page_count"] = render(row, scratch if row["is_scan"] else result)
            if row["is_scan"]:
                scan(scratch, result, row)
            manifest.append({"label": title, "file": result.name, "vendor": master["legal_name"], "po": po["po_number"]})
    (output / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Rendered {len(manifest)} stock-app examples.")


if __name__ == "__main__":
    generate()
