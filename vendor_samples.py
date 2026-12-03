"""Create searchable sample invoices tied to the portfolio PO and receipt data."""
from datetime import date, timedelta
from decimal import Decimal
import re
from zlib import crc32

from make_sample_pdfs import invoice_pdf


def is_portfolio_order(po):
    vendor = re.fullmatch(r"V(\d{3})", po["vendor_id"])
    return bool(vendor and 7 <= int(vendor[1]) <= 200
                and po["po_number"] == f"PO-{1994 + int(vendor[1])}")


def portfolio_invoice(vendor, po, lines):
    if not lines or po["vendor_id"] != vendor["vendor_id"]:
        raise ValueError("This sample needs a matching vendor, PO, and line schedule.")
    invoice_date = max(date(2026, 11, 1), date.fromisoformat(po["po_date"]))
    terms_days = int(vendor["payment_terms"].split()[-1])
    invoice_number = f"AP-{vendor['vendor_id'][1:]}-2611"
    fields = {
        "Vendor": vendor["legal_name"], "Vendor Address": vendor["vendor_address"],
        "Vendor Tax ID": vendor["tax_id"], "Accounts Payable Contact": vendor["ap_email"],
        "Invoice Number": invoice_number, "Invoice Date": invoice_date,
        "Due Date": invoice_date + timedelta(days=terms_days), "Payment Terms": vendor["payment_terms"],
        "PO Number": po["po_number"], "Currency": po["currency"], "Bill To": "Zamp Labs, Inc.",
        "Ship To Address": po["delivery_address"], "Service Period": "November 2026",
        "Remit To": vendor["remit_address"], "Buyer Contact": po["requester_email"],
        "Order Reference": po["approval_reference"], "Bank Account Ending": vendor["bank_account_last4"],
        "Payment Method": vendor["payment_method"],
    }
    text = [f"{label}: {value}" for label, value in fields.items()]
    subtotal = Decimal("0")
    for line in lines:
        quantity = min(Decimal(line["quantity_received"] or line["quantity_ordered"]), Decimal(2))
        price = Decimal(line["unit_price"])
        amount = quantity * price
        subtotal += amount
        text.append(f"Line Item: {line['item_code']} | {line['description']} | {quantity:g} | {price:.2f} | {amount:.2f}")
    rate = Decimal(("0", "0.05", "0.0675", "0.0825")[crc32(vendor["vendor_id"].encode()) % 4])
    tax = (subtotal * rate).quantize(Decimal("0.01"))
    text.extend((f"Tax Rate: {rate:.2%}", f"Subtotal: {subtotal:.2f}", f"Tax: {tax:.2f}",
                 f"Total: {subtotal + tax:.2f}", "Fictional supplier portfolio example."))
    return f"{invoice_number}.pdf", invoice_pdf("\n".join(text), palette_index=crc32(vendor["legal_name"].encode()))
