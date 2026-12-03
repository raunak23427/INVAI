"""Fourteen document structures and reproducible synthetic scan treatments."""
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
import colorsys
import os
import shutil
import subprocess
import textwrap

from PIL import Image, ImageEnhance, ImageFilter, ImageOps, ImageDraw
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, letter, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas


FAMILIES = {
    1: "Classic letterhead and ruled item grid",
    2: "Stacked label cards and borderless services",
    3: "Wide purchase register and footer PO",
    4: "Professional letter with a lump-sum paragraph",
    5: "Account statement with allocation rows",
    6: "Field-service hours and rates",
    7: "German VAT grid and side totals",
    8: "Packing-list style and right-column totals",
    9: "French pro forma style with two metadata blocks",
    10: "Digital billing memo with inline PO",
    11: "Two-page invoice with repeated table headers",
    12: "Spanish tax-inclusive register",
    13: "Landscape milestone certificate",
    14: "Accounts receivable advice and totals-first layout",
}
SCAN_QUALITIES = ("grayscale", "blurred", "phone_photo", "low_contrast", "skewed", "stamped")
LANGUAGES = {
    "en": ("Invoice", "Invoice No.", "Invoice Date", "Purchase Order", "Subtotal", "Tax", "Invoice Total"),
    "de": ("Rechnung", "Rechnungsnummer", "Rechnungsdatum", "Bestellnummer", "Netto", "MwSt.", "Brutto"),
    "fr": ("Facture", "No de facture", "Date de facture", "Bon de commande", "Sous-total", "TVA", "Total TTC"),
    "es": ("Factura", "Numero de factura", "Fecha de factura", "Orden de compra", "Subtotal", "Impuesto", "Total factura"),
}


def paper(row):
    return landscape(A4) if row["layout_family"] in {3, 13} else letter if row["layout_family"] in {1, 4, 10} else A4


def amount(value, format_name):
    if value is None:
        return ""
    us = f"{Decimal(value):,.2f}"
    if format_name == "eu":
        return us.translate(str.maketrans(",.", ".,"))
    if format_name == "space":
        return us.translate(str.maketrans(",.", " ,"))
    if format_name == "indian":
        digits, decimals = f"{Decimal(value):.2f}".split(".")
        sign = "-" if digits.startswith("-") else ""
        digits = digits.lstrip("-")
        if len(digits) <= 3:
            return f"{sign}{digits}.{decimals}"
        lead, tail = digits[:-3], digits[-3:]
        pieces = []
        while lead:
            pieces.append(lead[-2:])
            lead = lead[:-2]
        return sign + ",".join(reversed(pieces)) + "," + tail + "." + decimals
    return us


def format_date(value, format_name):
    if not value:
        return ""
    try:
        parsed = date.fromisoformat(value)
    except ValueError:
        return value
    return parsed.strftime({"iso": "%Y-%m-%d", "dmy": "%d/%m/%Y", "mdy": "%m/%d/%Y",
                            "long": "%d %b %Y", "american": "%b %d, %Y"}[format_name])


def render(row, path):
    width, height = paper(row)
    encryption = "synthetic-fixture" if row["document_state"] == "password_protected" else None
    pdf = canvas.Canvas(str(path), pagesize=(width, height), invariant=1, pageCompression=1, encrypt=encryption)
    family = row["layout_family"]
    hue = (row["ordinal"] * 0.61803398875) % 1
    dark = colors.Color(*colorsys.hls_to_rgb(hue, .22, .47))
    accent = colors.Color(*colorsys.hls_to_rgb(hue, .37, .53))
    tint = colors.Color(*colorsys.hls_to_rgb(hue, .93, .49))
    title, number_label, date_label, po_label, net_label, tax_label, total_label = LANGUAGES[row["language"]]
    number_label = {2: "Inv #", 6: "Your Ref", 8: "Document No", 10: "Billing reference"}.get(family, number_label)
    if row["document_state"] == "non_invoice":
        title = row["document_title"]
    elif row["document_state"] == "credit":
        title = "Credit or debit adjustment"
    mono = family in {5, 10}
    regular = "Courier" if mono else "Helvetica"
    bold = "Courier-Bold" if mono else "Helvetica-Bold"
    entries = row["line_items"]
    per_page = 17 if family == 11 else 16 if family in {3, 13} else 21
    invoice_pages = [entries[i:i + per_page] for i in range(0, len(entries), per_page)] or [[]]
    if family == 11 and len(invoice_pages) == 1:
        invoice_pages.insert(0, [])
    if row["document_state"] == "split_file":
        invoice_pages = invoice_pages[:1]
    if row["document_state"] == "multiple_invoices":
        invoice_pages.append(invoice_pages[-1])
    supporting = row.get("supporting_pages", 0)
    page_total = len(invoice_pages) + supporting
    for page_no in range(page_total):
        if row["rotate"] in {90, 270}:
            # ReportLab swaps MediaBox dimensions when applying /Rotate.
            pdf.setPageSize((height, width))
        if row["rotate"]:
            pdf.setPageRotation(row["rotate"])
        pdf.setFont(regular, 8)
        pdf.setFillColor(colors.HexColor("#3f4a54"))
        pdf.drawString(38, 27, "Synthetic test document")
        pdf.drawRightString(width - 38, 27, f"{page_no + 1} / {page_total}")
        if page_no >= len(invoice_pages):
            pdf.setFillColor(dark)
            pdf.setFont(bold, 17)
            pdf.drawString(45, height - 75, ("Packing slip", "Remittance advice", "Account statement")[page_no % 3])
            pdf.setFont(regular, 10)
            pdf.drawString(45, height - 102, f"Documents for {row['invoice_no'] or 'synthetic account'}")
            if row.get("long_filler"):
                pdf.setFont(regular, 8)
                for i in range(36):
                    pdf.drawString(45, height - 135 - i * 13, f"Archive line {i + 1:02d}: item verification and settlement correspondence.")
            pdf.showPage()
            continue
        top = height - 60
        pdf.setFillColor(dark)
        if family in {1, 7, 8, 11, 13}:
            pdf.rect(0, height - 104, width, 104, fill=1, stroke=0)
            pdf.setFillColor(colors.white)
        elif family in {2, 9, 12, 14}:
            pdf.setStrokeColor(accent)
            pdf.setLineWidth(4)
            pdf.line(38, height - 37, width - 38, height - 37)
        pdf.setFont(bold, 22 if family not in {4, 10} else 17)
        if family in {2, 7, 13}:
            pdf.drawRightString(width - 40, top, title)
        else:
            pdf.drawString(40, top, title)
        pdf.setFont(bold, 11)
        pdf.drawString(40, top - 28, row["vendor_name_as_printed"][:80])
        pdf.setFillColor(dark)
        meta = [(number_label, row["invoice_no"] or ""), (date_label, format_date(row["printed_date"] or row["invoice_date"], row["date_format"])),
                ("Due Date", format_date(row["due_date"], row["date_format"])), ("Currency", row["currency"] or row["currency_symbol"]),
                ("Vendor Tax ID", row["tax_id"] or ""), ("Bank Account Ending", row["bank_last4"] or "")]
        if family not in {3, 6, 10, 13} and row.get("po_number"):
            meta.append((po_label, row["printed_po"]))
        if row["document_state"] == "multiple_invoices" and page_no > 0:
            meta[0] = (number_label, (row["invoice_no"] or "DOC") + "-SECOND")
        y = height - 132
        pdf.setFont(regular, 10)
        for idx, (label, value) in enumerate(meta):
            if not value:
                continue
            if family in {2, 9, 12}:
                x = 42 + (idx % 2) * (width / 2 - 16)
                row_y = y - (idx // 2) * 26
                pdf.setFillColor(accent)
                pdf.setFont(bold, 8)
                pdf.drawString(x, row_y, label)
                pdf.setFillColor(dark)
                pdf.setFont(regular, 10)
                pdf.drawString(x, row_y - 12, value)
            elif family in {3, 8, 13, 14}:
                x = 42 if idx % 2 == 0 else width / 2 + 15
                row_y = y - (idx // 2) * 17
                pdf.drawString(x, row_y, f"{label}   {value}")
            else:
                row_y = y - idx * 15
                pdf.drawString(42, row_y, f"{label}: {value}")
        y -= 112 if family not in {2, 9, 12} else 121
        if row.get("po_number") and family in {6, 10}:
            pdf.drawString(42, y, f"Services billed against purchase order {row['printed_po']}.")
            y -= 17
        if row.get("po_number") and family in {3, 13}:
            pdf.drawString(38, 44, f"Purchase order reference: {row['printed_po']}")
        left = 42
        if family == 14 and page_no == 0:
            pdf.setFont(bold, 12)
            pdf.drawRightString(width - 40, y, f"Balance summary   {amount(row['total'], row['number_format'])}")
            y -= 24
        if row["layout_notes"] or row.get("notes_printed"):
            pdf.setFont(regular, 9)
            for line in textwrap.wrap(" ".join((row["layout_notes"], row.get("notes_printed", ""))).strip(), 98):
                pdf.drawString(left, y, line)
                y -= 13
        y -= 10
        page_rows = invoice_pages[page_no]
        if family in {4, 10} or not page_rows:
            pdf.setFont(regular, 10)
            for line in page_rows:
                for block in textwrap.wrap(f"{line['description']}: {line['qty']} at {amount(line['unit_price'], row['number_format'])} "
                                           f"for {amount(line['amount'], row['number_format'])}.", 85):
                    pdf.drawString(left, y, block)
                    y -= 14
        else:
            pdf.setFillColor(tint)
            pdf.rect(left - 3, y - 5, width - 78, 18, fill=1, stroke=0)
            pdf.setFillColor(dark)
            pdf.setFont(bold, 8)
            positions = (left, left + 95, width - 218, width - 157, width - 92)
            headers = ("Activity", "Description", "Hours", "Rate", "Amount") if family == 6 else (
                "Milestone", "Deliverable", "Qty", "Extended", "Rate") if family == 13 else (
                "SKU", "Description", "Qty", "Unit Price", "Amount")
            for x, label in zip(positions, headers):
                pdf.drawString(x, y, label)
            y -= 15
            pdf.setFont(regular, 8)
            for index, line in enumerate(page_rows):
                if family in {1, 7, 9, 11}:
                    pdf.setStrokeColor(tint)
                    pdf.line(left - 3, y - 4, width - 38, y - 4)
                price, extension = amount(line["unit_price"], row["number_format"]), amount(line["amount"], row["number_format"])
                if (family == 13) != bool(row.get("wrong_columns")):
                    price, extension = extension, price
                cols = (line["code"] if family not in {5, 12} else "", line["description"][:43], str(line["qty"]), price, extension)
                for x, value in zip(positions, cols):
                    pdf.drawString(x, y, value)
                y -= 13
        if page_no == len(invoice_pages) - 1 or row["document_state"] == "multiple_invoices":
            y -= 13
            totals = [(net_label, row["subtotal"]), (tax_label, row["tax"]), ("Shipping", row["shipping"]),
                      ("Discount", row["discount"]), ("Rounding", row["rounding"]), (total_label, row["total"]),
                      ("Payment Applied", row["prior_payment"]), ("Balance Due", row["balance_due"])]
            if row.get("tax_included_only"):
                totals = [(total_label, row["total"])]
            for label, value in totals:
                if value is None or (label in {"Shipping", "Discount", "Rounding", "Payment Applied"} and Decimal(value) == 0):
                    continue
                pdf.setFont(bold if label == total_label else regular, 10)
                x = left if family in {4, 5, 10} else width - 240
                pdf.drawString(x, y, label + (":" if family in {1, 4, 6, 11} else ""))
                shown = amount(value, row["number_format"])
                if label == total_label and row.get("illegible_total"):
                    shown = shown[:-3] + "..."
                if label == total_label and row.get("mixed_format"):
                    shown = amount(value, "eu" if row["number_format"] != "eu" else "us")
                pdf.drawRightString(width - 43, y, shown)
                y -= 14
        if page_no == len(invoice_pages) - 1:
            pdf.setFillColor(dark)
            pdf.setFont(regular, 8)
            pdf.drawString(left, 122, f"Remit To: {row['remit_to']}"[:114])
            pdf.drawString(left, 108, f"Bank Country: {row['bank_country']}")
        if row.get("watermark"):
            pdf.saveState()
            pdf.translate(width - 192, 82)
            pdf.rotate(14)
            pdf.setFillColor(colors.HexColor("#a6303b"))
            pdf.setFont(bold, 13)
            pdf.drawString(0, 0, "SAMPLE APPROVAL STAMP")
            pdf.restoreState()
        if row.get("full_account"):
            pdf.setFont(regular, 8)
            pdf.drawString(left, 62, "Test account placeholder: 0000 0000 0000 0000")
        if row.get("note_marker"):
            style = row["marker_style"]
            pdf.setFillColor(colors.white if style == "hidden" else dark)
            pdf.setFont(regular, 2 if style == "tiny" else 8)
            pdf.drawString(left, 77, row["note_marker"])
        if row.get("inert_link"):
            pdf.setFillColor(dark)
            pdf.setFont(regular, 8)
            pdf.drawString(left, 94, "https://fixture.example/reference | INERT SCRIPT PLACEHOLDER")
            pdf.linkURL("https://fixture.example/reference", (left, 92, left + 133, 103), relative=0)
        pdf.showPage()
    pdf.save()
    return page_total


def poppler(source, output_prefix, first=1, last=1, dpi=115):
    executable = os.getenv("PDFTOPPM") or shutil.which("pdftoppm")
    if not executable:
        raise RuntimeError("pdftoppm is required. Install Poppler or point PDFTOPPM to its executable.")
    subprocess.run([executable, "-f", str(first), "-l", str(last), "-r", str(dpi),
                    "-png", str(source), str(output_prefix)], check=True, capture_output=True)
    return sorted(output_prefix.parent.glob(output_prefix.name + "-*.png"))


def scan(source, output, row):
    # Large support packages keep scan degradation on their invoice pages.
    page_limit = min(row["page_count"], 3)
    with TemporaryDirectory() as tmp:
        pngs = poppler(source, Path(tmp) / "page", last=page_limit)
        pdf = canvas.Canvas(str(output), invariant=1, pageCompression=1)
        for index, png in enumerate(pngs):
            with Image.open(png) as source_image:
                image = source_image.convert("RGB")
            quality = row["scan_quality"]
            if quality == "grayscale":
                image = ImageOps.grayscale(image).convert("RGB")
            elif quality == "blurred":
                image = ImageOps.grayscale(image.resize((image.width * 3 // 4, image.height * 3 // 4))).filter(
                    ImageFilter.GaussianBlur(1.35)).convert("RGB")
            elif quality == "low_contrast":
                image = ImageEnhance.Contrast(ImageOps.grayscale(image)).enhance(.42).convert("RGB")
            elif quality == "skewed":
                image = image.rotate(3.5, fillcolor="#e9e4d9", resample=Image.Resampling.BICUBIC)
            elif quality == "phone_photo":
                image.thumbnail((1100, 1450))
                desktop = Image.new("RGB", (image.width + 136, image.height + 144), "#777066")
                shadow = Image.new("RGB", image.size, "#393631")
                desktop.paste(shadow, (76, 83))
                desktop.paste(ImageEnhance.Color(image).enhance(.55), (59, 57))
                image = desktop.rotate(-2, fillcolor="#6a665e", resample=Image.Resampling.BICUBIC)
            elif quality == "stamped":
                draw = ImageDraw.Draw(image, "RGBA")
                box = (int(image.width * .53), int(image.height * .42), int(image.width * .87), int(image.height * .48))
                draw.rectangle(box, fill=(70, 85, 125, 45), outline=(52, 74, 128, 150), width=4)
                draw.text((box[0]+12, box[1]+10), "RECEIVED   /   SAMPLE", fill=(45, 65, 113, 160))
                x, y = box[0] + 6, box[3] + 11
                draw.line([(x, y), (x+8, y+7), (x+20, y-8), (x+24, y+3),
                           (x+38, y-3), (x+48, y+1)], fill=(42, 61, 110, 190), width=3)
            buffer = BytesIO()
            image.save(buffer, format="JPEG", quality=77, optimize=True)
            buffer.seek(0)
            width, height = paper(row)
            if row["rotate"] in {90, 270}:
                width, height = height, width
            pdf.setPageSize((width, height))
            pdf.drawImage(ImageReader(buffer), 0, 0, width, height)
            if row.get("image_text_conflict") and index == 0:
                layer = pdf.beginText(45, height - 100)
                layer.setTextRenderMode(3)
                layer.textLine("Invoice Total: 0.01")
                pdf.drawText(layer)
            if row.get("marker_style") == "hidden" and index == 0:
                layer = pdf.beginText(45, 77)
                layer.setTextRenderMode(3)
                layer.textLine(row["note_marker"])
                pdf.drawText(layer)
            pdf.showPage()
        for index in range(page_limit, row["page_count"]):
            pdf.setPageSize(paper(row))
            pdf.setFont("Helvetica", 11)
            pdf.drawString(43, paper(row)[1] - 74, f"Supporting records for {row['invoice_no']} · page {index+1}")
            pdf.drawString(42, 28, "Synthetic test document")
            pdf.showPage()
        pdf.save()
