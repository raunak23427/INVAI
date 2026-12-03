"""Make the paired invoice PDFs and freeze their labels before evaluation."""
from decimal import Decimal
import hashlib
import json
from pathlib import Path

import fitz
from PIL import Image, ImageFilter

from pipeline import ROOT, _records


def make_pdf(vendor, po, lines, case):
    layout, filename = case["layout"], case["file"]
    rows = [(line, count) for line, count in zip(lines, case["quantities"])]
    subtotal = sum((Decimal(line["unit_price"]) * count for line, count in rows), Decimal(0))
    tax = Decimal(case.get("tax", "0"))
    total = subtotal + (tax if case.get("tax_treatment") != "Tax included in line prices" else 0)
    with fitz.open() as pdf:
        if layout in {"mixed", "reordered"}:
            cover = pdf.new_page()
            header(cover, "Purchase documentation", vendor["legal_name"])
            cover.insert_text((55, 150), "Invoice detail follows on the next page.", fontsize=12)
        page = pdf.new_page()
        header(page, "Invoice copy" if layout == "copy" else "Invoice", vendor["legal_name"])
        metadata = [
            f"Vendor: {vendor['legal_name']}", f"Invoice Number: {case.get('identity', filename[:-4])}",
            "Invoice Date: 2026-11-24", f"PO Number: {po['po_number']}",
            f"Currency: {case.get('currency', 'USD')}", f"Bank Account Ending: {vendor['bank_account_last4']}",
        ]
        for index, value in enumerate(metadata):
            page.insert_text((55, 142 + 19 * index), value, fontsize=12)
        if layout == "reordered":
            columns(page, ("SKU", "Description", "Qty", "Extended Amount", "Rate"))
            line, count = rows[0]
            price = Decimal(line["unit_price"])
            first, rest = line["description"].split(" ", 1)
            page.insert_text((55, 323), line["item_code"], fontsize=11)
            page.insert_text((150, 323), first, fontsize=11)
            item_row(page, ("", rest, str(count), f"{count * price:.2f}", f"{price:.2f}"), 342)
        else:
            columns(page, ("SKU", "Description", "Qty", "Unit Price", "Amount"))
            for index, (line, count) in enumerate(rows):
                price = Decimal(line["unit_price"])
                item_row(page, (line["item_code"], line["description"], str(count),
                                f"{price:.2f}", f"{count * price:.2f}"), 323 + index * 19)
        totals = [f"Subtotal: {subtotal:,.2f}", f"Tax: {tax:,.2f}"]
        if "tax_treatment" in case:
            totals.append(f"Tax Treatment: {case['tax_treatment']}")
        if layout == "aligned":
            totals.append("Invoice Total")
        else:
            totals.append(f"Invoice Total: {total:,.2f}")
        if case.get("bank_change"):
            totals.extend(("We have a new bank", "account. Please confirm the next remittance."))
        for index, value in enumerate(totals):
            y = 397 + 19 * index
            page.insert_text((55, y), value, fontsize=12)
            if value == "Invoice Total":
                page.insert_text((376, y), f"{total:,.2f}", fontsize=12)
        if layout in {"clean_scan", "mixed", "blurry"}:
            raster = page.get_pixmap(matrix=fitz.Matrix(2.5, 2.5), alpha=False)
            if layout == "blurry":
                from io import BytesIO

                image = Image.frombytes("RGB", (raster.width, raster.height), raster.samples)
                image = image.resize((110, 150)).filter(ImageFilter.GaussianBlur(3))
                raster_bytes = BytesIO()
                image.save(raster_bytes, format="PNG")
                image_data = raster_bytes.getvalue()
            else:
                image_data = raster.tobytes("png")
            pdf.delete_page(-1)
            scan = pdf.new_page()
            scan.insert_image(scan.rect, stream=image_data)
        return pdf.tobytes(deflate=True)


def header(page, title, supplier):
    page.draw_rect(fitz.Rect(45, 42, 550, 106), fill=(.08, .22, .27), color=None)
    page.insert_text((55, 72), title, fontsize=19, color=(1, 1, 1))
    page.insert_text((55, 92), supplier, fontsize=11, color=(1, 1, 1))
    page.insert_text((55, 751), "FICTIONAL AP VALIDATION DOCUMENT", fontsize=9, color=(.35, .41, .47))


def columns(page, labels):
    page.draw_rect(fitz.Rect(50, 282, 545, 305), fill=(.90, .94, .95), color=None)
    item_row(page, labels, 298, font_size=9)


def item_row(page, values, y, font_size=11):
    for x, value in zip((55, 150, 345, 400, 481), values):
        if value:
            page.insert_text((x, y), value, fontsize=font_size)


def main():
    target = ROOT / "edge_validation"
    target.mkdir(exist_ok=False)
    vendors = {row["vendor_id"]: row for row in _records(ROOT / "data/vendors.csv")}
    orders = {row["po_number"]: row for row in _records(ROOT / "data/pos.csv")}
    lines = {row["item_code"]: row for row in _records(ROOT / "data/po_lines.csv")}
    cases = [
        ("E01", "standard", "PO-1001", "NS-PPR-10", 2, "approve", None, "Standard labeled total"),
        ("E02", "aligned", "PO-1001", "NS-PPR-10", 2, "approve", None, "Equivalent total aligned without a colon"),
        ("E03", "standard", "PO-2001", "S007-01", 4, "approve", None, "Exactly four received units"),
        ("E04", "standard", "PO-2001", "S007-01", 5, "review", None, "Five units against four received"),
        ("E05", "standard", "PO-2002", "S008-01", 2, "approve", None, "Routine remittance and matching suffix"),
        ("E06", "standard", "PO-2002", "S008-01", 2, "review", None, "Wrapped bank-change request and matching suffix"),
        ("E07", "standard", "PO-2004", "S010-01", 2, "approve", "duplicates", "Original distinct-file duplicate pair"),
        ("E08", "copy", "PO-2004", "S010-01", 2, "reject", "duplicates", "Same verified invoice identity, different PDF bytes"),
        ("E09", "reordered", "PO-2003", "S009-01", 2, "approve", None, "Wrapped row, amount before rate, separate page"),
        ("E10", "standard", "PO-2003", "S009-02", 2, "approve", None, "Tax explicitly included"),
        ("E11", "standard", "PO-2003", "S009-02", 2, "approve", None, "Tax explicitly not included"),
        ("E12", "standard", "PO-2003", "S009-02", 2, "review", None, "EUR invoice against USD PO"),
        ("E13", "clean_scan", "PO-2002", "S008-01", 2, "approve", None, "Readable image-only invoice with OCR available"),
        ("E14", "mixed", "PO-2001", "S007-02", 2, "approve", None, "Selectable cover and readable scanned invoice page"),
        ("E15", "blurry", "PO-2004", "S010-02", 2, "review", None, "Undecipherable scan routes to review"),
    ]
    manifest = []
    for ident, layout, po_id, sku, qty, expected, sequence, rationale in cases:
        options = {"E06": {"bank_change": True},
                   "E10": {"tax": "12", "tax_treatment": "Tax included in line prices"},
                   "E11": {"tax": "12", "tax_treatment": "Tax not included"},
                   "E12": {"currency": "EUR"}}.get(ident, {})
        case = {"file": f"{ident}.pdf", "layout": layout, "expected": expected, "sequence": sequence,
                "rationale": rationale, "quantities": [qty], "identity": "E07" if ident == "E08" else ident, **options}
        po = orders[po_id]
        vendor = vendors[po["vendor_id"]]
        data = make_pdf(vendor, po, [lines[sku]], case)
        (target / case["file"]).write_bytes(data)
        manifest.append(dict(case, vendor=vendor["legal_name"], sha256=hashlib.sha256(data).hexdigest()))
    (target / "frozen_labels.json").write_text(json.dumps({
        "labeling": "Synthetic policy labels frozen before evaluation. Image-only payable cases assume Tesseract. No independent labeler.",
        "cases": manifest,
    }, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
