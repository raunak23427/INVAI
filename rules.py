from datetime import date
from difflib import SequenceMatcher
from hashlib import sha256
import re
import math
from collections import defaultdict
import json
from pathlib import Path

from extract import FIELD_PATTERNS, document_risk_signals, invoice_total_policy, po_candidates, tax_mode
from models import InvoiceData, RuleResult

POLICY_PATH = Path(__file__).parent / "config/policy.json"


def load_policy():
    return json.loads(POLICY_PATH.read_text(encoding="utf-8"))


def bank_master_fingerprint(vendor):
    fields = ("vendor_id", "legal_name", "approved", "vendor_status", "bank_account_last4", "bank_name",
              "bank_country", "bank_change_verified_on", "phone", "remit_contact_name")
    return sha256(json.dumps([vendor.get(field) for field in fields]).encode()).hexdigest()


def _value(invoice: InvoiceData, name: str):
    return getattr(invoice, name).value


def _normalize(value: str | None) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


def vendor_matches(name, vendors):
    key = _normalize(name)
    if not key:
        return []
    legal = [vendor for vendor in vendors if _normalize(vendor["legal_name"]) == key]
    return legal or [vendor for vendor in vendors if _normalize(vendor.get("dba_name")) == key]


def vendor_identity_keys(name, vendors):
    matched = vendor_matches(name, vendors)
    if len(matched) != 1:
        return {_normalize(name)} - {""}
    vendor = matched[0]
    return {_normalize(value) for value in (vendor["legal_name"], vendor.get("dba_name"))
            if value and vendor_matches(value, vendors) == [vendor]}


def _parsed_date(value):
    try:
        return date.fromisoformat(value or "")
    except ValueError:
        return None


def _line_baseline_is_reconciled(po_number, po, po_lines):
    opening_amount = _number(po.get("amount_invoiced")) or 0.0
    if opening_amount <= 0.0:
        return True
    schedule = [line for line in (po_lines or []) if line.get("po_number", "").casefold() == po_number.casefold()]
    if str(po.get("line_baseline_reconciled", "false")).casefold() != "true" or not schedule:
        return False
    for line in schedule:
        opening_qty = _number(line.get("quantity_invoiced_before_app"))
        ordered = _number(line.get("quantity_ordered"))
        if opening_qty is None or opening_qty < 0 or ordered is None or opening_qty > ordered:
            return False
        line_receiving_setting = (line.get("receiving_required") or "").strip()
        receipt_required = (line_receiving_setting.casefold() == "true" if line_receiving_setting
                            else str(po.get("receiving_required", "false")).casefold() == "true")
        if receipt_required:
            received = _number(line.get("quantity_received"))
            if received is None or opening_qty > received:
                return False
    return True


def _po_line_matches(item_code, line_number, schedule_by_code, description=None):
    key = (item_code or "").strip().casefold()
    matches = schedule_by_code.get(key, [])
    if not key and description:
        name = " ".join(description.casefold().split())
        matches = [line for rows in schedule_by_code.values() for line in rows
                   if " ".join(line.get("description", "").casefold().split()) == name]
    if line_number:
        matches = [line for line in matches if line.get("line_number") == line_number.strip()]
    return matches


def _po_reservations(prior_runs, vendor_keys, po, confidence_floor, schedule_by_code):
    reservations, unresolved = [], []
    seen = set()
    for row in prior_runs:
        if (row.get("po_number") or "").casefold() != po["po_number"].casefold():
            continue
        if row.get("decision") == "reject" or row.get("reviewer_action") == "Rejected by reviewer":
            continue
        fields = row.get("fields")
        rules = {rule["rule"]: rule for rule in row.get("rules", [])}
        evidence_issues = rules.get("extraction_evidence", {}).get("evidence", {}).get("issues", [])
        unsupported = {issue.get("field") for issue in evidence_issues}
        ref = {"run_id": row.get("run_id")}
        owner_matches = _normalize(row.get("vendor")) in vendor_keys
        currency_matches = row.get("currency", po["currency"] if fields is None else None) == po["currency"]
        if fields is not None:
            owner_matches = owner_matches and all(
                name not in unsupported and (fields.get(name) or {}).get("confidence", 0) >= confidence_floor
                for name in ("vendor", "po_number")
            )
            owner_matches = owner_matches and rules.get("purchase_order", {}).get("status") == "pass"
            currency_matches = currency_matches and "currency" not in unsupported and (fields.get("currency") or {}).get("confidence", 0) >= confidence_floor
        if not owner_matches or not currency_matches:
            unresolved.append({**ref, "reason": "PO ownership or currency could not be verified."})
            continue

        key = _normalize(row.get("invoice_number"))
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        amount = _number(row.get("total"))
        if rules.get("po_reference_conflict", {}).get("status") == "review":
            unresolved.append({**ref, "reason": "The invoice identifies competing purchase orders."})
            continue
        if rules.get("invoice_total_selection", {}).get("status") == "review":
            amount = None
        if fields is not None and ("total" in unsupported or (fields.get("total") or {}).get("confidence", 0) < confidence_floor):
            amount = None
        balance_rule = rules.get("po_balance", {})
        if balance_rule.get("evidence", {}).get("capacity_exceeded"):
            unresolved.append({**ref, "reason": "The invoice exceeds the available PO balance and has no reservation."})
            continue
        if rules.get("po_line_match", {}).get("evidence", {}).get("capacity_exceeded"):
            unresolved.append({**ref, "reason": "The invoice exceeds available PO units and has no reservation."})
            continue

        quantities = defaultdict(float)
        supported_rows = set()
        for index, item in enumerate(row.get("line_items", [])):
            if f"line_items[{index}]" in unsupported:
                continue
            matches = _po_line_matches(item.get("item_code"), item.get("po_line_number"), schedule_by_code, item.get("description"))
            quantity = _number(item.get("quantity"))
            if len(matches) == 1 and quantity is not None and quantity > 0:
                line = matches[0]
                supported_rows.add(index)
                quantities[(line["item_code"].strip().casefold(), line.get("line_number"))] += quantity

        if fields is not None and (amount is None or amount < 0 or not quantities or len(supported_rows) != len(row.get("line_items", []))):
            unresolved.append({**ref, "reason": "The invoice has incomplete support for its amount or item quantities."})
        reservations.append({**ref, "amount": max(0.0, amount or 0.0), "quantities": quantities})
    return reservations, unresolved


def run_rules(invoice: InvoiceData, vendors: list[dict], pos: list[dict], prior_runs: list[dict], document_text: str = "",
              po_lines: list[dict] | None = None,
              extraction_warning: str | None = None, evidence_issues: list[dict] | None = None, strict_po_capacity=False,
              confirmed_po=False, document_rejection: str | None = None, policy: dict | None = None,
              bank_verification: dict | None = None):
    if document_rejection:
        return "reject", [RuleResult(rule="blank_invoice", status="reject", reason=document_rejection)], None, None
    policy = load_policy() if policy is None else policy
    results: list[RuleResult] = []
    if extraction_warning:
        results.append(RuleResult(rule="document_readability", status="review",
            reason=extraction_warning, evidence={"selectable_or_ocr_text_available": False}))
    if evidence_issues:
        results.append(RuleResult(rule="extraction_evidence", status="review",
            reason="Some extracted values or line items could not be verified against source text; review the quoted evidence before relying on them.",
            evidence={"issues": evidence_issues}))
    elif document_text.strip():
        results.append(RuleResult(rule="extraction_evidence", status="pass",
            reason="Extracted source quotes were found in the document text and support their corresponding values.",
            evidence={"selectable_or_ocr_text_available": True}))
    vendor_name = _value(invoice, "vendor") or ""
    inv_no = (_value(invoice, "invoice_number") or "").strip().casefold()
    required = policy["required_fields"]
    missing = [name for name in required if not _value(invoice, name)]
    confidence_floor = policy["confidence_review_threshold"]
    low_confidence = [name for name in required if _value(invoice, name) and getattr(invoice, name).confidence < confidence_floor]
    completeness_status = "review" if missing or low_confidence else "pass"
    reason_parts = []
    if missing:
        reason_parts.append("Missing critical fields: " + ", ".join(missing))
    if low_confidence:
        reason_parts.append("Low-confidence critical fields: " + ", ".join(low_confidence))
    results.append(RuleResult(rule="completeness", status=completeness_status,
        reason="; ".join(reason_parts) if reason_parts else "All critical fields were extracted with sufficient confidence.", evidence={"missing": missing, "low_confidence": low_confidence, "confidence_threshold": confidence_floor}))

    matches = vendor_matches(vendor_name, vendors)
    near = [] if matches else [(SequenceMatcher(None, vendor_name.casefold(), v["legal_name"].casefold()).ratio(), v) for v in vendors]
    near = sorted((x for x in near if x[0] >= 0.75), key=lambda item: item[0], reverse=True)
    vendor = matches[0] if len(matches) == 1 else None
    if vendor:
        is_approved = vendor["approved"].lower() == "true" and vendor.get("vendor_status", "active").casefold() == "active"
        status = "pass" if is_approved else "reject"
        reason = "Vendor is approved and active." if status == "pass" else "Vendor is present but not approved or not active."
        results.append(RuleResult(rule="vendor", status=status, reason=reason, evidence={"vendor_id": vendor["vendor_id"], "vendor": vendor["legal_name"]}))
    else:
        results.append(RuleResult(rule="vendor", status="review", reason=("Vendor identity matches multiple master records." if matches else "Vendor was not an exact master-data match; verify identity." if near else "Vendor was not found in the vendor master."), evidence={"submitted_name": vendor_name, "near_matches": [x[1]["legal_name"] for x in near[:2]]}))

    bank = _value(invoice, "bank_last4")
    if vendor and bank:
        bank_confidence = invoice.bank_last4.confidence
        if bank_confidence < confidence_floor:
            bank_status = "review"
            bank_reason = "Bank account suffix was extracted with low confidence; verify it against the vendor master."
        else:
            bank_status = "pass" if bank == vendor["bank_account_last4"] else "review"
            bank_reason = "Bank account ending matches the vendor master." if bank_status == "pass" else "Bank account ending differs from the vendor master; verify out of band."
        results.append(RuleResult(rule="bank", status=bank_status, reason=bank_reason, evidence={"invoice_last4": bank, "master_last4": vendor["bank_account_last4"], "confidence": bank_confidence, "confidence_threshold": confidence_floor}))
        if bank_status == "pass":
            results[-1].evidence["master_fingerprint"] = bank_master_fingerprint(vendor)
    elif vendor:
        results.append(RuleResult(rule="bank", status="review", reason="Bank details are missing from the invoice; verify against the vendor master.", evidence={"master_last4": vendor["bank_account_last4"]}))
    elif bank and not vendor:
        results.append(RuleResult(rule="bank", status="review", reason="Cannot validate bank details without an exact vendor match.", evidence={"invoice_last4": bank}))

    vendor_keys, invoice_key = vendor_identity_keys(vendor_name, vendors), _normalize(inv_no)
    disputed_fields = {issue.get("field") for issue in (evidence_issues or [])}
    identity_verified = (
        vendor is not None and not disputed_fields.intersection({"vendor", "invoice_number"}) and invoice.vendor.confidence >= confidence_floor
        and invoice.invoice_number.confidence >= confidence_floor and bool(invoice_key)
    )
    exact = [
        row for row in prior_runs
        if identity_verified and _normalize(row.get("vendor")) in vendor_keys
        and _normalize(row.get("invoice_number")) == invoice_key
        and (row.get("fields") is None or all(
            (row["fields"].get(name) or {}).get("confidence", 0) >= confidence_floor
            for name in ("vendor", "invoice_number")
        ))
    ]
    results.append(RuleResult(rule="duplicate", status="reject" if exact else "pass",
        reason="Business duplicate: the same verified supplier and invoice number appeared in an earlier run." if exact
        else "No verified business duplicate found.", evidence={"earlier_run_id": exact[0].get("run_id") if exact else None}))
    if inv_no in {"1", "n/a", "na", "tbd", "unknown"}:
        results.append(RuleResult(rule="invoice_number_placeholder", status="review",
            reason="The invoice number appears to be a placeholder. Confirm the issuer's invoice number."))
    printed_numbers = {
        _normalize(match.group(1)) for line in document_text.splitlines()
        if (match := re.fullmatch(FIELD_PATTERNS["invoice_number"], line, re.IGNORECASE))
    }
    if len(printed_numbers) > 1:
        results.append(RuleResult(rule="multiple_invoice_numbers", status="review",
            reason="Multiple invoice numbers appear in this PDF. Separate the invoices or verify the associated pages."))
    if re.search(r"^(?:contract|quote|quotation|pro\s*forma)(?:\s+(?:invoice|document))?\s*$", document_text, re.I | re.M):
        results.append(RuleResult(rule="non_invoice_document", status="review",
            reason="The document is labeled as a contract, quote, or pro forma. Verify that it is payable."))
    if re.search(r"(?im)^\s*(?:part\s+\d+\s+of\s+\d+\s*[.:]\s*(?:line schedule|continue)|invoice in\s+\w+\s+separately transmitted parts)\b", document_text):
        results.append(RuleResult(rule="split_document", status="review",
            reason="The invoice references separately transmitted parts. Collect the remaining files before approval."))
    revision = re.search(r"\b(?:corrected|revised|replacement) invoice (?:replacing|replaces|supersedes)\s+"
                         r"([A-Z0-9][A-Z0-9./_-]*)", " ".join(document_text.split()), re.I)
    if revision:
        results.append(RuleResult(rule="invoice_revision", status="review",
            reason="This invoice claims to replace an earlier invoice. Confirm which version is payable.",
            evidence={"prior_invoice_reference": revision.group(1).rstrip(".")}))
    total = _number(_value(invoice, "total"))
    if total == 0:
        results.append(RuleResult(rule="zero_total", status="review",
            reason="The invoice total is zero. Confirm the document type before approval."))
    possible = []
    invoice_date = _parsed_date(_value(invoice, "invoice_date"))
    currency = _value(invoice, "currency") or ""
    if total is not None and currency:
        for r in prior_runs:
            if r.get("decision") == "reject" or r.get("reviewer_action") == "Rejected by reviewer":
                continue
            prior_date = _parsed_date(r.get("invoice_date"))
            if not invoice_date or not prior_date:
                continue
            days = abs((invoice_date - prior_date).days)
            previous = (r.get("invoice_number") or "").strip().casefold()
            suffix = r"(?:[\s-]+)(?:rev\d*|[a-z]|\d{1,2})$"
            current_base = re.sub(suffix, "", inv_no)
            previous_base = re.sub(suffix, "", previous)
            variant = (inv_no != previous and bool(current_base)
                       and (current_base == previous or previous_base == inv_no
                            or current_base == previous_base and current_base != inv_no and previous_base != previous))
            date_close = days <= policy["tolerances"]["possible_duplicate_date_days"] or variant and days <= 14
            if _normalize(r.get("vendor")) in vendor_keys and r.get("currency") == currency and _number(r.get("total")) == total and date_close:
                possible.append(r)
    if not exact and possible:
        results.append(RuleResult(rule="possible_duplicate", status="review", reason="Same vendor and amount appeared before; this is a review signal, not proof of duplication.", evidence={"earlier_run_id": possible[0].get("run_id"), "amount": total, "currency": currency, "invoice_date": invoice_date.isoformat(), "earlier_invoice_date": possible[0].get("invoice_date")}))

    # Fraud/risk signals prompt review; they never independently establish fraud.
    approval_limit = float(policy["approval_threshold"])
    if total is not None and total > 0:
        near_threshold = approval_limit * 0.99 <= total < approval_limit
        at_or_over_threshold = total >= approval_limit
        round_signal = total >= approval_limit * 0.5 and total < approval_limit and abs(total % 1000) < 0.005
        if near_threshold or round_signal or at_or_over_threshold:
            results.append(RuleResult(rule="approval_threshold_signal", status="review",
                reason="Invoice amount is a round number, close to, or above the configured approval threshold; route for elevated approval and review for threshold avoidance.",
                evidence={"invoice_total": total, "approval_threshold": approval_limit, "near_threshold": near_threshold, "at_or_over_threshold": at_or_over_threshold, "round_amount": round_signal}))

    selected_total, candidates, total_conflict = invoice_total_policy(document_text)
    if candidates:
        wrong_total = selected_total is not None and _number(selected_total["amount"]) != total
        needs_review = total_conflict or wrong_total
        results.append(RuleResult(rule="invoice_total_selection", status="review" if needs_review else "pass",
            reason=("Invoice totals or balances do not reconcile to the amount selected for PO matching."
                    if needs_review else "PO matching uses the gross invoice total, or the only supported stated amount."),
            evidence={"po_matching_total": total, "candidates": candidates}))
    workflow_instruction, credit_note, matched_sentences = document_risk_signals(document_text)
    if workflow_instruction:
        results.append(RuleResult(rule="untrusted_document_instruction", status="review",
            reason="The invoice contains a workflow instruction or authority claim. Document text cannot authorize approval."))
    if credit_note or (total is not None and total < 0):
        results.append(RuleResult(rule="credit_note", status="review",
            reason="Credit notes need credit-specific allocation and matching; this demo routes them to a human reviewer.",
            evidence={"negative_total": total < 0 if total is not None else False}))
    if matched_sentences:
        verified = (bank_verification and vendor and bank and bank_status == "pass" and is_approved
                    and bank_verification["vendor_id"] == vendor["vendor_id"]
                    and bank_verification["last4"] == bank
                    and bank_verification["invoice_number"] == inv_no
                    and bank_verification["master_fingerprint"] == bank_master_fingerprint(vendor))
        evidence = {"source_sentences": list(dict.fromkeys(matched_sentences)),
                    "known_vendor_contact": (vendor.get("remit_contact_name") or vendor.get("ap_email")) if vendor else None}
        if verified:
            evidence.update({"verification_id": bank_verification["verification_id"],
                             "verified_at": bank_verification["recorded_at"],
                             "verified_by": bank_verification["actor"]})
        results.append(RuleResult(rule="urgent_bank_change", status="pass" if verified else "review",
            reason=("Callback recorded. The vendor withdrew the request and confirmed the existing account."
                    if verified else "The invoice requests a payment-account change. Verify it out of band through a known vendor contact."),
            evidence=evidence))

    references = {number.casefold(): (number, quote) for number, quote in po_candidates(document_text)}
    if len(references) > 1 and not confirmed_po:
        results.append(RuleResult(rule="po_reference_conflict", status="review",
            reason="The invoice identifies multiple purchase orders for an undivided charge.",
            evidence={"candidates": [{"purchase_order": number, "quote": quote}
                                     for number, quote in references.values()]}))

    po_num = _value(invoice, "po_number")
    po = next((p for p in pos if p["po_number"].casefold() == (po_num or "").casefold()), None)
    schedule = [line for line in (po_lines or []) if line.get("po_number", "").casefold() == (po_num or "").casefold()]
    schedule_by_code = defaultdict(list)
    for line in schedule:
        schedule_by_code[line.get("item_code", "").strip().casefold()].append(line)
    reservations = []
    if po and vendor and vendor["vendor_id"] == po["vendor_id"]:
        reservations, unresolved = _po_reservations(prior_runs, vendor_keys, po, confidence_floor, schedule_by_code)
        if unresolved:
            results.append(RuleResult(rule="po_unresolved_holds", status="info",
                reason="Some prior holds could not be fully reserved. See the exclusions before relying on the displayed balance.",
                evidence={"unresolved": unresolved}))
    if not po:
        results.append(RuleResult(rule="purchase_order", status="review", reason="Purchase order was not found.", evidence={"po_number": po_num}))
    elif not vendor:
        results.append(RuleResult(rule="purchase_order", status="review", reason="Cannot validate PO ownership until the invoice vendor is matched exactly.", evidence={"po_number": po_num, "po_vendor_id": po["vendor_id"]}))
    elif vendor and po["vendor_id"] != vendor["vendor_id"]:
        results.append(RuleResult(rule="purchase_order", status="review", reason="Purchase order belongs to a different vendor.", evidence={"po_number": po_num, "po_vendor_id": po["vendor_id"], "vendor_id": vendor["vendor_id"]}))
    elif po["status"].lower() != "open":
        results.append(RuleResult(rule="purchase_order", status="review", reason="Purchase order is not open.", evidence={"po_number": po_num, "status": po["status"]}))
    else:
        prior_total = sum(row["amount"] for row in reservations)
        remaining = float(po["amount"]) - float(po["amount_invoiced"]) - prior_total
        opening_amount = float(po.get("amount_invoiced") or 0.0)
        line_baseline_reconciled = _line_baseline_is_reconciled(po_num, po, po_lines)
        if opening_amount > 0 and not line_baseline_reconciled:
            results.append(RuleResult(rule="po_line_baseline", status="review",
                reason="The PO has an opening invoiced balance without item-level quantity allocation; remaining ordered and received quantities cannot be safely confirmed.",
                evidence={"opening_invoiced_amount": opening_amount, "line_baseline_reconciled": False}))
        currency = _value(invoice, "currency") or ""
        if currency != po["currency"]:
            results.append(RuleResult(rule="purchase_order", status="review", reason="Invoice currency does not match PO currency.", evidence={"invoice_currency": currency, "po_currency": po["currency"]}))
        else:
            results.append(RuleResult(rule="purchase_order", status="pass", reason="PO is open and belongs to this vendor.", evidence={"po_number": po_num, "po_amount": float(po["amount"]), "already_invoiced_in_master": float(po["amount_invoiced"]), "prior_invoice_total": round(prior_total, 2), "prior_invoice_count": len(reservations), "remaining_balance": round(remaining, 2)}))
            if total is not None:
                if remaining <= 0:
                    results.append(RuleResult(rule="po_balance", status="review", reason="Purchase order has no remaining balance.", evidence={"invoice_total": total, "remaining_balance": remaining, "capacity_exceeded": True}))
                elif total > remaining:
                    overage = (total - remaining) / remaining * 100
                    tolerance = policy["tolerances"]["po_overage_review_percent"]
                    major = policy["tolerances"]["po_overage_major_percent"]
                    status = "pass" if overage <= tolerance and not prior_total and not strict_po_capacity else "review"
                    results.append(RuleResult(rule="po_balance", status=status, reason=f"Invoice total ${total:,.2f} is {overage:.2f}% above remaining PO balance ${remaining:,.2f}." + (f" Within the {tolerance:g}% demo tolerance." if status == "pass" else " Requires review.") + (f" Major variance flag (>{major:g}%)." if overage > major else ""), evidence={"invoice_total": total, "remaining_balance": remaining, "overage_percent": round(overage, 2), "major_variance": overage > major, "capacity_exceeded": status == "review"}))
                else:
                    results.append(RuleResult(rule="po_balance", status="pass", reason="Invoice fits within the remaining PO balance.", evidence={"invoice_total": total, "remaining_balance": remaining, "unused_balance": round(remaining - total, 2)}))

    # Three-way line checks compare invoice item codes, quantities, and prices
    # to PO schedules and recorded receipts. Historical non-rejected invoices
    # consume both header value and item quantity to prevent split overbilling.
    if po and vendor and po.get("vendor_id") == vendor.get("vendor_id") and po_num:
        service_period_required = any(
            "subscription" in (line.get("category") or "").casefold()
            or "-month" in (line.get("unit") or "").casefold()
            for line in schedule
        )
        comparisons = []
        line_issues = []
        opening_amount = float(po.get("amount_invoiced") or 0.0)
        line_baseline_reconciled = _line_baseline_is_reconciled(po_num, po, po_lines)
        opening_quantity_unknown = opening_amount > 0 and not line_baseline_reconciled
        price_tolerance = float(policy["tolerances"].get("po_unit_price_review_percent", 0.0))
        rows_by_line = defaultdict(list)
        capacity_exceeded = False
        for index, item in enumerate(invoice.line_items, start=1):
            code = item.item_code.strip().casefold()
            matches = _po_line_matches(code, item.po_line_number, schedule_by_code, item.description)
            if len(matches) != 1:
                issue = ("Multiple PO lines share this SKU; verify the PO line number." if matches
                         else "Invoice item code is not present on this PO." if not item.po_line_number
                         else "The invoice SKU and PO line number do not match a PO line.")
                if not code:
                    issue = "Item description does not uniquely identify an authorized PO line."
                line_issues.append({"item_code": item.item_code, "invoice_row": index, "issue": issue})
                comparisons.append({"invoice_item_code": item.item_code, "invoice_row": index, "matched": False})
                continue
            rows_by_line[(matches[0]["item_code"].strip().casefold(), matches[0].get("line_number"))].append((index, item))

        for (code, line_number), rows in rows_by_line.items():
            line = _po_line_matches(code, line_number, schedule_by_code)[0]
            requested = sum(item.quantity for _, item in rows)
            row_numbers = [index for index, _ in rows]
            ordered = float(line["quantity_ordered"])
            received_raw = (line.get("quantity_received") or "").strip()
            received_value = _number(received_raw)
            received = max(0.0, received_value) if received_value is not None else 0.0
            po_price = float(line["unit_price"])
            app_prior_qty = sum(row["quantities"].get((code, line_number), 0.0) for row in reservations)
            opening_qty = _number(line.get("quantity_invoiced_before_app"))
            if not opening_quantity_unknown and opening_qty is None:
                opening_qty = 0.0
            prior_qty = (opening_qty or 0.0) + app_prior_qty
            ordered_available = None if opening_quantity_unknown else max(0.0, ordered - prior_qty)
            line_receiving_setting = (line.get("receiving_required") or "").strip()
            receipt_required = (line_receiving_setting.casefold() == "true" if line_receiving_setting
                                else str(po.get("receiving_required", "false")).casefold() == "true")
            receipt_available = max(0.0, received - prior_qty) if receipt_required and not opening_quantity_unknown else None
            comparison = {
                "invoice_item_code": rows[0][1].item_code, "po_item_code": line["item_code"],
                "po_line_number": line_number, "matched": True,
                "match_method": "item_code" if rows[0][1].item_code else "exact_description",
                "invoice_quantity": requested, "contributing_invoice_rows": row_numbers,
                "ordered_quantity": ordered, "prior_invoiced_quantity": None if opening_quantity_unknown else prior_qty,
                "opening_invoiced_quantity": opening_qty,
                "remaining_ordered_quantity": ordered_available,
                "received_quantity": received if receipt_required else None,
                "received_quantity_recorded": received_value is not None,
                "remaining_received_quantity": receipt_available, "receiving_required": receipt_required,
                "receipt_reference": line.get("receipt_or_service_reference"),
                "line_status": line.get("line_status"),
            }
            item_code = comparison["invoice_item_code"]
            if opening_quantity_unknown:
                line_issues.append({"item_code": item_code, "issue": "Opening PO invoices have no item-level quantity allocation; available quantity is unknown.", "comparison": comparison})
            if ordered_available is not None and requested > ordered_available + 1e-9:
                capacity_exceeded = True
                line_issues.append({"item_code": item_code, "issue": f"Invoice quantity exceeds the remaining ordered quantity: {requested:g} requested, {ordered_available:g} available.", "comparison": comparison})
            if receipt_required and receipt_available is not None and received_value is not None and requested > (receipt_available or 0.0) + 1e-9:
                capacity_exceeded = True
                line_issues.append({"item_code": item_code, "issue": f"Invoice quantity exceeds the remaining received quantity: {requested:g} requested, {receipt_available or 0:g} available.", "comparison": comparison})
            if receipt_required and received_value is None:
                line_issues.append({"item_code": item_code, "issue": "Receiving is required, but received quantity is missing from the PO line record.", "comparison": comparison})
            if receipt_required and received > 0 and not (line.get("receipt_or_service_reference") or "").strip():
                line_issues.append({"item_code": item_code, "issue": "Receiving is required, but the PO line has no receipt reference.", "comparison": comparison})
            if line.get("line_status", "").casefold() in {"closed", "cancelled", "canceled", "inactive"}:
                line_issues.append({"item_code": item_code, "issue": "PO line is not open for invoicing.", "comparison": comparison})
            for index, item in rows:
                price_delta = abs(item.unit_price - po_price) / abs(po_price) * 100 if po_price else (0 if item.unit_price == 0 else 100)
                expected_amount = item.quantity * po_price
                amount_delta = abs(item.amount - expected_amount)
                amount_delta_percent = amount_delta / abs(expected_amount) * 100 if expected_amount else (0 if item.amount == 0 else 100)
                row_comparison = {**comparison, "invoice_row": index, "row_quantity": item.quantity,
                    "invoice_unit_price": item.unit_price, "po_unit_price": po_price,
                    "unit_price_variance_percent": round(price_delta, 3), "invoice_line_amount": item.amount,
                    "expected_at_po_price": round(expected_amount, 2), "line_amount_variance": round(amount_delta, 2),
                    "line_amount_variance_percent": round(amount_delta_percent, 3)}
                if item.quantity <= 0:
                    line_issues.append({"item_code": item_code, "issue": "Invoice row quantity must be positive.", "comparison": row_comparison})
                if price_delta > price_tolerance + 1e-9:
                    line_issues.append({"item_code": item_code, "issue": "Invoice unit price exceeds the documented PO price tolerance.", "comparison": row_comparison})
                if amount_delta_percent > price_tolerance + 1e-9 and amount_delta > 0.02:
                    line_issues.append({"item_code": item_code, "issue": "Invoice line amount does not agree with quantity at the PO unit price within tolerance.", "comparison": row_comparison})
                comparisons.append(row_comparison)
        if not schedule:
            line_issues.append({"issue": "No PO item schedule is available for this PO."})
        if service_period_required and not _value(invoice, "service_period"):
            line_issues.append({"issue": "A service period is required for subscription or per-month PO lines."})
        if not invoice.line_items:
            line_issues.append({"issue": "Invoice has no extracted line items to compare against the PO."})
        results.append(RuleResult(rule="po_line_match", status="review" if line_issues else "pass",
            reason="PO line items, quantities, prices, and receiving quantities match within policy." if not line_issues else "One or more invoice lines do not match the PO schedule or receiving record; review each comparison.",
            evidence={"po_number": po_num, "receiving_required": any(c.get("receiving_required") for c in comparisons),
                      "service_period_required": service_period_required,
                      "price_tolerance_percent": price_tolerance, "comparisons": comparisons, "issues": line_issues, "capacity_exceeded": capacity_exceeded}))

    invoice_day = _parsed_date(_value(invoice, "invoice_date"))
    if _value(invoice, "invoice_date") and not invoice_day:
        results.append(RuleResult(rule="invoice_date", status="review", reason="Invoice date could not be parsed as YYYY-MM-DD.", evidence={"invoice_date": _value(invoice, "invoice_date")}))
    elif invoice_day:
        if invoice_day > date.today():
            results.append(RuleResult(rule="invoice_date", status="review", reason="Invoice date is in the future.", evidence={"invoice_date": invoice_day.isoformat()}))
        elif po and po.get("po_date"):
            po_day = _parsed_date(po["po_date"])
            if po_day and invoice_day < po_day:
                results.append(RuleResult(rule="invoice_date", status="review", reason="Invoice date is earlier than the purchase order date.", evidence={"invoice_date": invoice_day.isoformat(), "po_date": po_day.isoformat()}))

    due_day = _parsed_date(_value(invoice, "due_date"))
    if invoice_day and due_day and due_day < invoice_day:
        results.append(RuleResult(rule="due_date_before_invoice", status="review",
            reason="The due date is earlier than the invoice date."))
    if invoice_day and (date.today() - invoice_day).days > 365:
        results.append(RuleResult(rule="stale_invoice", status="review",
            reason="The invoice is more than a year old. Confirm it is still payable."))

    subtotal, tax = _number(_value(invoice, "subtotal")), _number(_value(invoice, "tax"))
    shipping = _number(_value(invoice, "shipping")) or 0.0
    other_charges = _number(_value(invoice, "other_charges")) or 0.0
    if invoice.line_items:
        extension_differences = [
            {"item_code": item.item_code, "expected": round(item.quantity * item.unit_price, 2), "stated": item.amount}
            for item in invoice.line_items
            if abs(item.quantity * item.unit_price - item.amount) > 0.02
        ]
        item_sum = sum(item.amount for item in invoice.line_items)
        line_sum_difference = round(abs(item_sum - subtotal), 2) if subtotal is not None else None
        line_items_ok = subtotal is not None and not extension_differences and line_sum_difference <= 0.02
        results.append(RuleResult(rule="line_items", status="pass" if line_items_ok else "review",
            reason="Line extensions and item sum reconcile to subtotal." if line_items_ok else "Line items do not reconcile to the stated subtotal; review the itemization.",
            evidence={"item_count": len(invoice.line_items), "line_item_sum": round(item_sum, 2), "subtotal": subtotal, "sum_difference": line_sum_difference, "extension_differences": extension_differences}))
    else:
        results.append(RuleResult(rule="line_items", status="review", reason="No line item detail was extracted; verify the invoice breakdown.", evidence={"item_count": 0}))
    if total is not None and subtotal is not None and tax is not None:
        tax_treatment = tax_mode(_value(invoice, "tax_treatment"))
        tax_included = tax_treatment == "included"
        calculated_total = subtotal + (0 if tax_included else tax) + shipping + other_charges
        delta = abs(calculated_total - total)
        ok = delta <= policy["tolerances"]["arithmetic_rounding_amount"] and tax_treatment != "unclear"
        description = "Tax is marked included; subtotal, shipping, and other charges reconcile to total." if tax_included and ok else "Subtotal, tax, shipping, and other charges reconcile to total." if ok else f"Calculated invoice amount differs from total by ${delta:.2f}."
        if tax_treatment == "unclear":
            description = "The invoice does not clearly say whether tax is included or added."
        results.append(RuleResult(rule="arithmetic", status="pass" if ok else "review", reason=description, evidence={"subtotal": subtotal, "tax": tax, "tax_treatment": tax_treatment, "tax_included": tax_included, "shipping": shipping, "other_charges": other_charges, "calculated_total": round(calculated_total, 2), "total": total, "difference": round(delta, 2)}))
    else:
        results.append(RuleResult(rule="arithmetic", status="review", reason="Cannot verify subtotal + tax = total because a value is missing.", evidence={}))

    currency = _value(invoice, "currency")
    if currency and currency != policy["base_currency"]:
        results.append(RuleResult(rule="currency", status="review", reason="This demo is configured for USD only.", evidence={"currency": currency}))

    statuses = {r.status for r in results}
    decision = "reject" if "reject" in statuses else "review" if "review" in statuses else "approve"
    if decision == "review" and not po:
        results.append(RuleResult(rule="po_reservation", status="info",
            reason="No numeric hold was placed because the PO could not be verified."))
    if decision == "review" and po:
        pending = {"run_id": None, "decision": decision, "vendor": vendor_name,
                   "invoice_number": inv_no, "currency": currency, "po_number": po_num, "total": total,
                   "fields": invoice.model_dump(), "rules": [rule.model_dump() for rule in results],
                   "line_items": [item.model_dump() for item in invoice.line_items]}
        held, unresolved = _po_reservations([pending], vendor_keys if vendor and vendor["vendor_id"] == po["vendor_id"] else set(),
                                            po, confidence_floor, schedule_by_code)
        if unresolved:
            results.append(RuleResult(rule="po_reservation", status="info",
                reason="The PO hold is unresolved or only partially reserved.",
                evidence={"reasons": [hold["reason"] for hold in unresolved],
                          "reserved_amount": held[0]["amount"] if held else 0,
                          "reserved_quantities": [
                              {"item_code": code, "po_line_number": number, "quantity": quantity}
                              for (code, number), quantity in (held[0]["quantities"].items() if held else [])
                          ]}))
    return decision, results, vendor, po


def _number(value):
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None
