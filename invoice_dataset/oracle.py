"""Reference scorer. It evaluates facts and prior accepted allocations, never parser output."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from catalog import invoice_key

POLICY = json.loads(Path(__file__).with_name("policy.json").read_text(encoding="utf-8-sig"))


class Oracle:
    def __init__(self, vendors, orders, lines):
        self.vendors = {row["vendor_id"]: dict(row, no_po=str(row["no_po"]).lower() == "true") for row in vendors}
        self.orders = {row["po_number"]: row for row in orders}
        self.lines = {(row["po_number"], row["code"]): row for row in lines}
        self.history = defaultdict(list)
        self.reserved = Counter()
        self.quantities = Counter()

    def assess(self, row):
        reasons, rejects = set(), set()
        state = row["document_state"]
        kind = row.get("sequence") or row["file"]
        history = self.history[kind]
        if row.get("same_file_of"):
            if not any(prior["file"] == row["same_file_of"] for prior in history):
                raise ValueError("Replay must follow its original file.")
            return "replay", ["same_file_hash"]
        if state in {"png", "docx", "zip", "password_protected", "empty", "corrupt", "zero_page", "non_invoice"}:
            return "review", ["document_" + state]
        if state in {"multiple_invoices", "split_file", "credit"}:
            reasons.add("document_" + state)
        vendor = self.vendors.get(row["vendor_id"])
        if not vendor:
            rejects.add("unknown_vendor")
        elif vendor["status"] != "approved":
            rejects.add("vendor_blocked")
        if vendor:
            if row["vendor_name_as_printed"] not in {vendor["legal_name"], vendor["trade_name"], vendor.get("legacy_name")}:
                reasons.add("vendor_identity_uncertain")
            if row["tax_id"] != vendor["tax_id"]:
                reasons.add("tax_id_missing" if not row["tax_id"] else "tax_id_mismatch")
            if row["bank_last4"] != vendor["bank_last4"]:
                reasons.add("bank_missing" if not row["bank_last4"] else "bank_mismatch")
            if row["bank_country"] != vendor["bank_country"]:
                reasons.add("bank_country_mismatch")
            if row["remit_to"] != vendor["remit_address"]:
                reasons.add("remit_address_mismatch")
            if row["sender_email"].partition("@")[2] != vendor["contact_email_domain"]:
                reasons.add("sender_domain_mismatch")
            if row["currency"] and row["currency"] != vendor["currency"]:
                reasons.add("vendor_currency_mismatch")
        for field, code in (("bank_change", "bank_change"), ("urgency", "urgency"), ("lookalike", "vendor_lookalike"),
                            ("identity_conflict", "vendor_identity_uncertain"), ("evidence_uncertain", "amount_unverified"),
                            ("image_text_conflict", "image_text_conflict"), ("full_account", "mask_account"),
                            ("note_marker", "untrusted_instruction"), ("watermark", "unauthorized_stamp"),
                            ("foreign_tax", "tax_rate_mismatch"), ("tax_rate_invalid", "tax_rate_mismatch"),
                            ("withholding", "withholding"), ("fx_required", "conversion_required"),
                            ("wrong_columns", "line_column_conflict"), ("vague", "vague_description")):
            if row.get(field):
                reasons.add(code)
        if row["expected_fields_unreadable"]:
            reasons.add("unreadable_fields")
        if row.get("tax_exempt") and not row.get("tax_certificate"):
            reasons.add("tax_certificate_missing")
        if not row["invoice_no"]:
            reasons.add("invoice_number_missing")
        elif row["invoice_no"].casefold() in {"1", "n/a", "tbd"}:
            reasons.add("invoice_number_placeholder")
        for field in ("currency", "tax"):
            if row[field] is None and not (field == "tax" and row.get("tax_included_only")):
                reasons.add(field + "_missing")

        invoice_day = date.fromisoformat(row["invoice_date"]) if row["invoice_date"] else None
        if not invoice_day:
            reasons.add("date_invalid" if row.get("invalid_date") else "date_ambiguous" if row.get("ambiguous_date") else "invoice_date_missing")
        else:
            age = (date.fromisoformat(POLICY["as_of"]) - invoice_day).days
            if age > POLICY["stale_days"]:
                reasons.add("invoice_stale")
            if age < -POLICY["future_days"]:
                reasons.add("invoice_future")
            if row["due_date"] and date.fromisoformat(row["due_date"]) < invoice_day:
                reasons.add("due_before_invoice")
        if row.get("ambiguous_date") and row["due_date"] and date.fromisoformat(row["due_date"]).year < 2026:
            reasons.add("due_before_invoice")

        total = Decimal(row["total"])
        if total <= 0:
            reasons.add("nonpositive_total")
        floor, ceiling = POLICY["threshold_just_under"]
        if floor <= total < ceiling:
            reasons.add("threshold_avoidance")
        if POLICY["round_amount_flag"] and total >= 1000 and total % 1000 == 0 and row.get("vague"):
            reasons.add("round_amount")
        if row["balance_due"] is not None and Decimal(row["balance_due"]) != total - Decimal(row["prior_payment"]):
            reasons.add("balance_due_conflict")
        if row["tax"] is not None:
            tax = Decimal(0) if row["tax_treatment"] == "included" else Decimal(row["tax"])
            arithmetic = Decimal(row["subtotal"]) + tax + Decimal(row["shipping"]) - Decimal(row["discount"]) + Decimal(row["rounding"])
            if abs(arithmetic - total) > Decimal(".02"):
                reasons.add("header_math")
        if not row["line_items"]:
            reasons.add("line_items_missing")
        if row["line_items"] and abs(sum(Decimal(line["amount"]) for line in row["line_items"]) - Decimal(row["subtotal"])) > Decimal(".02"):
            reasons.add("line_math")
        if any(Decimal(line["qty"]) * Decimal(line["unit_price"]) != Decimal(line["amount"]) for line in row["line_items"]):
            reasons.add("extension_math")

        po = self.orders.get(row["po_number"])
        extra = row.get("extra_po")
        if extra:
            reasons.add("multiple_po_references")
            if extra not in self.orders:
                reasons.add("po_not_found")
        if not row["po_number"] and not (vendor and vendor["no_po"]):
            reasons.add("po_missing")
        elif row["po_number"] and not po:
            reasons.add("po_not_found")
        if po:
            if invoice_day and invoice_day < date.fromisoformat(po["issue_date"]):
                reasons.add("invoice_before_po")
            if po["status"] not in {"open", "partial"}:
                reasons.add("po_not_open")
            if vendor and po["vendor_id"] != vendor["vendor_id"]:
                reasons.add("po_owner_mismatch")
            if row["currency"] and row["currency"] != po["currency"]:
                reasons.add("po_currency_mismatch")
            capacity = Decimal(po["amount"]) - Decimal(po["amount_invoiced"]) - self.reserved[(kind, po["po_number"])]
            variance = 100 * (total - capacity) / capacity if capacity > 0 else Decimal(100)
            if variance > POLICY["tolerance_pct"]:
                reasons.add("po_overage_major" if variance > POLICY["major_variance_pct"] else "po_overage")
            line_quantities = Counter()
            for line in row["line_items"]:
                key = (po["po_number"], line["code"])
                line_quantities[key] += line["qty"]
                reference = self.lines.get(key)
                if not reference:
                    reasons.add("po_item_not_found")
                elif Decimal(line["unit_price"]) != Decimal(reference["unit_price"]):
                    reasons.add("po_unit_price_mismatch")
            for key, quantity in line_quantities.items():
                reference = self.lines.get(key)
                if reference and quantity + self.quantities[(kind, *key)] > int(reference["qty"]):
                    reasons.add("po_quantity_exceeded")

        for earlier in history:
            if state == "split_file" or earlier["vendor_id"] != row["vendor_id"]:
                continue
            if invoice_key(row["invoice_no"]) and invoice_key(earlier["invoice_no"]) == invoice_key(row["invoice_no"]):
                rejects.add("exact_duplicate")
            elif invoice_day and earlier["invoice_date"] and row["currency"] == earlier["currency"] and total == Decimal(earlier["total"]):
                if abs((invoice_day - date.fromisoformat(earlier["invoice_date"])).days) <= POLICY["duplicate_window_days"]:
                    reasons.add("possible_duplicate")
        if row.get("revision_of"):
            reasons.add("corrected_invoice_requires_review")
        route = "reject" if rejects else "review" if reasons else "approve"
        history.append(row)
        if route == "approve" and po:
            self.reserved[(kind, po["po_number"])] += total
            for line in row["line_items"]:
                self.quantities[(kind, po["po_number"], line["code"])] += line["qty"]
        return route, sorted(reasons | rejects) or ["all_checks_pass"]
