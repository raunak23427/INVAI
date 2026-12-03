from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fitz

import database
from extract import extract_invoice, extract_text, extract_text_with_ocr, validate_extraction_evidence
from pipeline import ROOT, _records, apply_review_repairs, apply_reviewer_correction, run_and_save


class SavedInvoiceControlTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.enterContext(patch.object(database, "DB_PATH", Path(directory) / "tests.db"))
        database.initialize()
        self.records = {path.name: _records(path) for path in (ROOT / "data").glob("*.csv")}
        po = next(row for row in self.records["pos.csv"] if row["po_number"] == "PO-1001")
        po["amount"] = "1000"
        self.paper = next(row for row in self.records["po_lines.csv"]
                          if row["po_number"] == "PO-1001" and row["item_code"] == "NS-PPR-10")
        self.paper["unit_price"] = "100"
        self.enterContext(patch("pipeline._records", side_effect=lambda path: self.records[path.name]))

    def invoice(self, number, quantities, prices=None, currency="USD", bank="1842", variant="", po_line=None, po_number="PO-1001"):
        prices = prices or [100] * len(quantities)
        subtotal = sum(quantity * price for quantity, price in zip(quantities, prices))
        label = f"Line Item [PO line {po_line}]" if po_line else "Line Item"
        rows = [f"{label}: NS-PPR-10 | Premium paper | {quantity} | {price:.2f} | {quantity * price:.2f}"
                for quantity, price in zip(quantities, prices)]
        lines = ["Vendor: Northstar Office Supply", f"Invoice Number: {number}",
                 "Invoice Date: 2026-11-24", f"PO Number: {po_number}", f"Currency: {currency}",
                 f"Bank Account Ending: {bank}", *rows, f"Subtotal: {subtotal:.2f}",
                 "Tax: 0.00", f"Total: {subtotal:.2f}", variant]
        with fitz.open() as document:
            page = document.new_page()
            page.insert_text((36, 52), "\n".join(lines), fontsize=10)
            return document.tobytes()

    def rule(self, run, name):
        return next(rule for rule in run["rules"] if rule["rule"] == name)

    def test_repeated_sku_combines_quantities_but_checks_each_price(self):
        over = run_and_save("over.pdf", self.invoice("OVER", [5, 4]))
        check = self.rule(over, "po_line_match")
        self.assertEqual(over["decision"], "review")
        self.assertIn("9 requested, 8 available", check["evidence"]["issues"][0]["issue"])
        self.assertEqual(check["evidence"]["comparisons"][0]["contributing_invoice_rows"], [1, 2])
        correct = run_and_save("correct.pdf", self.invoice("CORRECT", [4, 4]))
        self.assertEqual(correct["decision"], "approve")

        database.review_run(correct["run_id"], "Rejected by reviewer", "Release fixture reservation")
        wrong_price = run_and_save("price.pdf", self.invoice("PRICE", [4, 4], [100, 110]))
        issues = self.rule(wrong_price, "po_line_match")["evidence"]["issues"]
        self.assertTrue(any("unit price" in item["issue"] and item["comparison"]["invoice_row"] == 2
                            for item in issues))

    def test_duplicate_sku_on_po_requires_matching_line_identifier(self):
        self.records["po_lines.csv"].append({**self.paper, "line_number": "99"})
        ambiguous = run_and_save("ambiguous.pdf", self.invoice("AMBIGUOUS", [4]))
        check = self.rule(ambiguous, "po_line_match")
        self.assertEqual(check["status"], "review")
        self.assertIn("Multiple PO lines", check["evidence"]["issues"][0]["issue"])
        database.review_run(ambiguous["run_id"], "Rejected by reviewer", "The line is ambiguous")
        identified = run_and_save("identified.pdf", self.invoice("IDENTIFIED", [3], po_line="99"))
        self.assertEqual(identified["decision"], "approve")
        self.assertEqual(self.rule(identified, "po_line_match")["evidence"]["comparisons"][0]["po_line_number"], "99")

    def test_review_rejection_releases_dollars_and_units(self):
        pending = run_and_save("pending.pdf", self.invoice("PENDING", [4], bank="9999"))
        self.assertEqual(pending["decision"], "review")
        with_hold = run_and_save("with-hold.pdf", self.invoice("WITH-HOLD", [5]))
        self.assertEqual(self.rule(with_hold, "purchase_order")["evidence"]["remaining_balance"], 600)
        self.assertEqual(self.rule(with_hold, "po_line_match")["evidence"]["comparisons"][0]["remaining_received_quantity"], 4)
        database.review_run(pending["run_id"], "Rejected by reviewer", "Wrong bank")
        foreign = run_and_save("foreign.pdf", self.invoice("FOREIGN", [4], currency="EUR"))
        self.assertEqual(foreign["decision"], "review")
        self.assertEqual(self.rule(foreign, "po_reservation")["evidence"]["reserved_amount"], 0)
        later = run_and_save("later.pdf", self.invoice("LATER", [4]))
        self.assertEqual(later["decision"], "approve")
        self.assertEqual(self.rule(later, "purchase_order")["evidence"]["remaining_balance"], 1000)
        self.assertEqual(self.rule(later, "po_line_match")["evidence"]["comparisons"][0]["remaining_received_quantity"], 8)
        self.assertEqual(database.get_run(pending["run_id"])["decision"], "review")

    def test_file_replay_and_business_duplicate_beyond_dashboard_limit(self):
        document = self.invoice("ORIGINAL", [1])
        original = run_and_save("first.pdf", document)
        replay = run_and_save("renamed.pdf", document, extraction_mode="groq")
        self.assertEqual(replay, {"run_id": original["run_id"], "already_processed": True})
        with database.connect(write=True) as conn:
            conn.executemany("""INSERT INTO runs
                (run_id, created_at, filename, decision, extracted_json, rules_json)
                VALUES (?, '9999-01-01', 'seed.pdf', 'review', '{}', '[]')""",
                [(f"seed-{index}",) for index in range(500)])
        self.assertNotIn(original["run_id"], {row["run_id"] for row in database.list_runs()})
        distinct = run_and_save("second.pdf", self.invoice("ORIGINAL", [1], variant="Copy"))
        self.assertEqual(distinct["decision"], "reject")
        self.assertEqual(self.rule(distinct, "duplicate")["evidence"]["earlier_run_id"], original["run_id"])

    def test_concurrent_uploads_of_same_file_return_one_record(self):
        document = self.invoice("REPLAY", [1])
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run_and_save, f"{index}.pdf", document) for index in range(2)]
            runs = [future.result() for future in futures]
        self.assertEqual(runs[0]["run_id"], runs[1]["run_id"])
        self.assertEqual(sum(bool(run.get("already_processed")) for run in runs), 1)
        self.assertEqual(len(database.list_runs()), 1)

    def test_concurrent_invoices_cannot_both_reserve_the_same_capacity(self):
        self.paper["quantity_received"] = "30"
        documents = [self.invoice(number, [quantity]) for number, quantity in (("FIRST", 6), ("SECOND", 7))]
        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(run_and_save, f"{index}.pdf", content)
                       for index, content in enumerate(documents)]
            runs = [future.result() for future in futures]
        self.assertCountEqual([run["decision"] for run in runs], ["approve", "review"])
        held = next(run for run in runs if run["decision"] == "approve")
        later = run_and_save("later.pdf", self.invoice("LATER", [1]))
        self.assertEqual(self.rule(later, "purchase_order")["evidence"]["prior_invoice_total"], held["total"])

    def test_totals_use_gross_and_flag_unreconciled_balance(self):
        for invoice_number, adjustment, expected in (
            ("TOTAL-A", "", "review"),
            ("TOTAL-B", "Payment Applied: 400.00\n", "approve"),
        ):
            variant = adjustment + "Balance Due: 600.00"
            self.paper["quantity_received"] = "15"
            run = run_and_save(f"{invoice_number}.pdf", self.invoice(invoice_number, [10], variant=variant))
            rule = self.rule(run, "invoice_total_selection")
            self.assertEqual(rule["evidence"]["po_matching_total"], 1000)
            self.assertIn("600.00", [item["amount"] for item in rule["evidence"]["candidates"]])
            self.assertEqual(rule["status"], "pass" if expected == "approve" else "review")
            database.review_run(run["run_id"], "Rejected by reviewer", "Isolate next case")

    def test_model_cannot_swap_quantity_and_price(self):
        source = extract_text("model.pdf", self.invoice("MODEL", [4]))
        invoice = extract_invoice(source)
        line = invoice.line_items[0]
        self.assertEqual(line.source_page, 1)
        line.quantity, line.unit_price = line.unit_price, line.quantity
        issues = validate_extraction_evidence(invoice, source, "groq")
        self.assertTrue(any(issue["field"] == "line_items[0]" for issue in issues))

    def test_ocr_retries_partial_table_without_dropping_bank_change_warning(self):
        content = self.invoice("SCAN", [2, 1])
        complete = extract_text("scan.pdf", content)
        partial = "\n".join(line for line in complete.splitlines() if "| 1 |" not in line)
        self.assertEqual(len(extract_invoice(partial).line_items), 1)
        self.assertEqual(len(extract_invoice(complete).line_items), 2)
        for bank_warning in ("", "\nPlease use our new bank account."):
            with self.subTest(bank_warning=bank_warning), patch(
                    "pytesseract.image_to_string", side_effect=[partial + bank_warning, complete]) as ocr:
                extracted = extract_text_with_ocr(content)
                self.assertEqual(ocr.call_count, 2)
                self.assertEqual(extracted, partial + bank_warning if bank_warning else complete)

    def test_ocr_preserves_both_readings_when_item_codes_disagree(self):
        content = self.invoice("SCAN-CONFLICT", [2])
        source = extract_text("scan.pdf", content).replace("Subtotal: 200.00", "Subtotal: 300.00")
        alternate = source.replace("NS-PPR-10", "NS-PPR-1O")
        conflicts = []
        with patch("pytesseract.image_to_string", side_effect=[source, alternate]):
            self.assertEqual(extract_text_with_ocr(content, conflicts=conflicts), source)
        self.assertEqual(len(conflicts), 1)
        self.assertIn("item code", conflicts[0]["issue"])
        self.assertIn("NS-PPR-10", conflicts[0]["first_reading"])
        self.assertIn("NS-PPR-1O", conflicts[0]["second_reading"])

    def test_ocr_recovers_totals_when_first_pass_has_only_an_unbalanced_row(self):
        content = self.invoice("SCAN-FAINT", [2])
        header = "Vendor: Northstar Office Supply\nInvoice Number: SCAN-FAINT\n"
        first = header + "SKU Description Qty Unit Price Amount\nAmount 121.00 90.75 211.75 0.00"
        second = header + "Subtotal: 211.75\nTax: 0.00\nTotal: 211.75"
        self.assertEqual(len(extract_invoice(first).line_items), 1)
        with patch("pytesseract.image_to_string", side_effect=[first, second]):
            self.assertEqual(extract_text_with_ocr(content), second)

    def test_blank_documents_reject_without_ocr_or_groq(self):
        with fitz.open() as document:
            page = document.new_page()
            blank = document.tobytes()
            page.insert_text((60, 80), "INVOICE\nVendor:\nInvoice #:\nTotal Due:")
            form = document.tobytes()
        with patch("pipeline.extract_text_with_ocr") as ocr, patch("pipeline.extract_with_groq") as groq:
            for pdf, mode in ((blank, "local"), (form, "groq")):
                result = run_and_save("blank.pdf", pdf, extraction_mode=mode)
                self.assertEqual(result["decision"], "reject")
                self.assertEqual([check["rule"] for check in result["rules"]], ["blank_invoice"])
            ocr.assert_not_called()
            groq.assert_not_called()

    def test_reupload_reclassifies_legacy_blank_review_and_keeps_audit(self):
        with fitz.open() as document:
            page = document.new_page()
            page.insert_text((60, 80), "INVOICE\nVendor:\nInvoice #:\nTotal Due:")
            form = document.tobytes()
        with patch("pipeline.blank_invoice_reason", return_value=None), patch("pipeline.extract_text_with_ocr", return_value=""):
            previous = run_and_save("blank.pdf", form)
        self.assertEqual(previous["decision"], "review")
        result = run_and_save("blank.pdf", form)
        self.assertEqual(result, {"run_id": previous["run_id"], "blank_reclassified": True})
        self.assertEqual(database.get_run(previous["run_id"])["decision"], "reject")
        self.assertEqual(database.extraction_attempts(previous["run_id"])[0]["decision"], "review")
        self.assertEqual(database.pending_review_runs(), [])

    def test_bank_change_and_suffix_are_independent(self):
        cases = [
            ("BANK-A", "1842", "We have a new bank\naccount. Change our bank details before payment.", True),
            ("BANK-B", "9999", "Include the invoice number with your remittance.", False),
            ("BANK-C", "1842", "Payment Method: ACH on approved vendor record.", False),
        ]
        for index, (number, bank, note, change) in enumerate(cases, start=1):
            run = run_and_save(f"{number}.pdf", self.invoice(number, [index], bank=bank, variant=note))
            rules = {rule["rule"]: rule for rule in run["rules"]}
            self.assertEqual("urgent_bank_change" in rules, change)
            self.assertEqual(rules["bank"]["status"], "pass" if bank == "1842" else "review")
            if change:
                self.assertIn("We have a new bank account.", rules["urgent_bank_change"]["evidence"]["source_sentences"])

    def test_corrected_invoice_stays_pending_until_human_disposition(self):
        content = self.invoice("CORRECT-PO", [4], po_number="PO-FAKE", variant="PO Number: PO-1001")
        initial = run_and_save("correction.pdf", content)
        run_id = initial["run_id"]
        self.assertEqual(initial["decision"], "review")
        outcome = apply_reviewer_correction(run_id, "po_number", "PO-1001", "PO Number: PO-1001", "Verified against the PO reference")
        self.assertEqual(outcome["decision"], "approve")
        self.assertEqual([row["run_id"] for row in database.pending_review_runs()], [run_id])
        audit = database.list_corrections(run_id=run_id)[0]
        self.assertEqual((audit["previous_decision"], audit["new_decision"]), ("review", "approve"))
        database.review_run(run_id, "Approved by reviewer", "Verified PO")
        self.assertEqual(database.pending_review_runs(), [])
        self.assertEqual(database.review_history(run_id)[0]["action"], "Approved by reviewer")
        later = run_and_save("later.pdf", self.invoice("AFTER-APPROVAL", [3]))
        self.assertEqual(self.rule(later, "purchase_order")["evidence"]["remaining_balance"], 600)
        self.assertEqual(self.rule(later, "po_line_match")["evidence"]["comparisons"][0]["remaining_received_quantity"], 4)

    def test_bulk_corrections_are_atomic_and_keep_one_reviewer_disposition(self):
        content = self.invoice("BULK-PO", [4], po_number="PO-FAKE", variant="PO Number: PO-1001")
        run_id = run_and_save("bulk.pdf", content)["run_id"]
        old = database.get_run(run_id)
        repairs = {"po_number": ("PO-1001", "PO Number: PO-1001"), "subtotal": ("500.00", "Subtotal: 400.00")}
        with self.assertRaises(ValueError):
            apply_review_repairs(run_id, repairs, "Compared with the document")
        self.assertEqual(old["extracted_json"], database.get_run(run_id)["extracted_json"])
        self.assertEqual([], database.list_corrections(run_id=run_id))

        repairs["subtotal"] = ("400.00", "Subtotal: 400.00")
        result = apply_review_repairs(run_id, repairs, "Compared with the document")
        self.assertEqual("approve", result["decision"])
        self.assertEqual(2, len(database.list_corrections(run_id=run_id)))
        self.assertEqual([run_id], [row["run_id"] for row in database.pending_review_runs()])

    def test_local_and_groq_are_separate_and_model_changes_get_new_attempts(self):
        content = self.invoice("VISION", [4])
        source = extract_text("vision.pdf", content)
        model = extract_invoice(source)
        with patch("pipeline.extract_with_groq", side_effect=lambda *_: (model.model_copy(deep=True), "unused")) as vision, \
             patch.dict(os.environ, {"GROQ_API_KEY": "test-only", "GROQ_MODEL": "model-one"}):
            initial = run_and_save("vision.pdf", content, extraction_mode="local")
            vision.assert_not_called()
            self.assertEqual(len(initial["extracted"]["line_items"]), 1)
            run_and_save("vision.pdf", content, extraction_mode="groq", refresh_extraction=True)
            with patch.dict(os.environ, {"GROQ_MODEL": "model-two"}):
                result = run_and_save("vision.pdf", content, extraction_mode="groq", refresh_extraction=True)
        self.assertEqual(vision.call_count, 2)
        self.assertEqual(result["run_id"], initial["run_id"])
        self.assertEqual(len(database.list_runs()), 1)
        attempt = database.extraction_attempts(initial["run_id"])[0]
        self.assertIn("groq:model-two", attempt["model_used"])

    def test_reviewer_approval_rechecks_receipts_and_reserves_units(self):
        first = run_and_save("six.pdf", self.invoice("LEDGER-SIX", [6]))
        second = run_and_save("four.pdf", self.invoice("LEDGER-FOUR", [4]))
        self.assertEqual((first["decision"], second["decision"]), ("approve", "review"))
        identifier = second["run_id"]
        with self.assertRaisesRegex(ValueError, "4 requested, 2 available"):
            database.review_run(identifier, "Approved by reviewer", "Receipts checked")
        self.assertIsNone(database.get_run(identifier)["reviewer_action"])
        self.assertEqual(database.review_history(identifier), [])
        self.assertIn(identifier, {row["run_id"] for row in database.pending_review_runs()})
        self.paper["quantity_received"] = "10"
        database.review_run(identifier, "Approved by reviewer", "Receipt record corrected")
        with self.assertRaisesRegex(ValueError, "final reviewer disposition"):
            database.review_run(identifier, "Rejected by reviewer", "Repeated decision")
        later = run_and_save("one.pdf", self.invoice("LEDGER-ONE", [1]))
        self.assertEqual(later["decision"], "review")
        self.assertEqual(self.rule(later, "purchase_order")["evidence"]["remaining_balance"], 0)
        self.assertEqual(self.rule(later, "po_line_match")["evidence"]["comparisons"][0]["remaining_received_quantity"], 0)

    def test_alternate_total_layouts_keep_gross_total(self):
        for layout in ("Invoice Total    1,000.00", "Invoice Total\n1,000.00"):
            with self.subTest(layout=layout):
                text = layout + "\nPayment Applied: 400.00\nBalance Due: 600.00"
                invoice = extract_invoice(text)
                self.assertEqual(invoice.total.value, "1000.00")
                self.assertGreaterEqual(invoice.total.confidence, .85)

    def test_labeled_columns_support_reordered_and_wrapped_rows(self):
        source = ("SKU Description Qty Extended Amount Rate\n"
                  "NS-PPR-10 Premium\ncopy paper 4 400.00 100.00\n"
                  "\fSKU Description Qty Extended Amount Rate\n"
                  "NS-PEN-02 Ballpoint pens 1 20.00 20.00\nTotal: 420.00")
        invoice = extract_invoice(source)
        self.assertEqual([(row.source_page, row.source_row) for row in invoice.line_items], [(1, 2), (2, 2)])
        first = invoice.line_items[0]
        self.assertEqual((first.description, first.quantity, first.unit_price, first.amount),
                         ("Premium copy paper", 4, 100, 400))
        first.unit_price, first.amount = first.amount, first.unit_price
        self.assertIn("line_items[0]", {item["field"] for item in validate_extraction_evidence(invoice, source)})

    def test_letterhead_alias_cannot_be_confused_with_buyer_and_links_duplicate(self):
        import fitz

        source = ("Northstar Workplace\nBill To: Zamp Labs, Inc.\n"
                  + extract_text("source.pdf", self.invoice("INV.A-29", [2])).split("\n", 1)[1])
        def document(text):
            with fitz.open() as pdf:
                page=pdf.new_page()
                page.insert_text((36, 48), text, fontsize=10)
                return pdf.tobytes()

        first = run_and_save("alias.pdf", document(source))
        second = run_and_save("copy.pdf", self.invoice("INV.A-29", [2], variant="Customer copy"))
        self.assertEqual((first["vendor"], first["invoice_number"]), ("Northstar Workplace", "INV.A-29"))
        self.assertEqual((first["decision"], second["decision"]), ("approve", "reject"))
        self.assertEqual(self.rule(second, "duplicate")["evidence"]["earlier_run_id"], first["run_id"])
        missing = extract_invoice("Packing Slip: P-348\nBill To: Northstar Workplace", ["Northstar Workplace"])
        self.assertIsNone(missing.invoice_number.value)
        self.assertIsNone(missing.vendor.value)

    def test_po_conflict_lists_both_references(self):
        run = run_and_save("po-conflict.pdf", self.invoice("PO-CONFLICT", [2],
            variant="Order Reference: SO-919\nPurchase Order: PO-1002"))
        check = self.rule(run, "po_reference_conflict")
        self.assertEqual(run["decision"], "review")
        self.assertEqual([entry["purchase_order"] for entry in check["evidence"]["candidates"]],
                         ["PO-1001", "PO-1002"])

    def test_mixed_pdf_preserves_text_and_reports_scanned_page(self):
        source = extract_text("source.pdf", self.invoice("MIXED-PDF", [2]))
        with patch("pipeline.extract_text", return_value="Selectable cover sheet\n\f\n"), \
             patch("pipeline.extract_text_with_ocr", return_value="\f" + source) as ocr:
            run = run_and_save("mixed.pdf", self.invoice("MIXED-PDF", [2]))
        self.assertEqual(run["decision"], "approve")
        self.assertIn("Selectable cover sheet", run["text_content"])
        self.assertEqual(run["extracted"]["line_items"][0]["source_page"], 2)
        ocr.assert_called_once()
        self.assertEqual(ocr.call_args.kwargs["page_indexes"], {1})
        self.assertTrue(any("OCR text used on pages 2" in event["detail"] for event in run["stage_events"]))

    def test_stacked_and_side_by_side_fields_preserve_typed_evidence(self):
        text = ("Invoice\nInv # Invoice Date\nREF-301 24 Nov 2026\n"
                "Due Date Currency\n24 Dec 2026 USD\n"
                "Vendor Tax ID Bank Account Ending\n00-1234567 1842\n"
                "Purchase Order PO-1001\nSubtotal 1,000.00\nTax\n20.00\n"
                "Invoice Total 1,020.00")
        invoice = extract_invoice(text)
        self.assertEqual(invoice.invoice_number.value, "REF-301")
        self.assertEqual(invoice.invoice_date.value, "2026-11-24")
        self.assertEqual(invoice.po_number.value, "PO-1001")
        self.assertEqual(invoice.bank_last4.value, "1842")
        self.assertEqual(invoice.subtotal.value, "1000.00")
        self.assertEqual(invoice.tax.value, "20.00")
        self.assertFalse(validate_extraction_evidence(invoice, text))

    def test_document_number_requires_invoice_context(self):
        invoice = extract_invoice("Packing slip\nDocument No PS-100")
        self.assertIsNone(invoice.invoice_number.value)
        invoice = extract_invoice("Invoice\nDocument No SB-100 Invoice Date 2026-11-24")
        self.assertEqual(invoice.invoice_number.value, "SB-100")

    def test_conflicting_subtotals_require_evidence_review(self):
        text = "Invoice\nSubtotal: 100.00\nSubtotal 120.00"
        invoice = extract_invoice(text)
        self.assertIn("subtotal", {issue["field"] for issue in validate_extraction_evidence(invoice, text)})

    def test_prose_item_matches_unique_po_description_only(self):
        self.paper["description"] = "Premium paper"
        source = ("Vendor: Northstar Office Supply\nInvoice No.: DESC-1\nInvoice Date: 2026-11-24\n"
                  "Currency: USD\nBank Account Ending: 1842\nServices billed against purchase order PO-1001.\n"
                  "Premium paper: 4 at 100.00 for 400.00.\nSubtotal 400.00\nTax 0.00\nTotal 400.00")
        def pdf(text):
            with fitz.open() as document:
                document.new_page().insert_text((37, 55), text, fontsize=11)
                return document.tobytes()

        first = run_and_save("unique.pdf", pdf(source))
        self.assertEqual(first["decision"], "approve")
        item = self.rule(first, "po_line_match")["evidence"]["comparisons"][0]
        self.assertEqual((item["match_method"], item["po_item_code"]), ("exact_description", "NS-PPR-10"))
        second = run_and_save("next.pdf", pdf(source.replace("DESC-1", "DESC-2").replace(
            "4 at 100.00 for 400.00", "5 at 100.00 for 500.00").replace(" 400.00", " 500.00")))
        self.assertIn("5 requested, 4 available", str(self.rule(second, "po_line_match")))
        self.assertEqual(second["decision"], "review")

        duplicate_line = dict(self.paper, item_code="ALT-PAPER", line_number="99")
        self.records["po_lines.csv"].append(duplicate_line)
        third = run_and_save("ambiguous.pdf", pdf(source.replace("DESC-1", "DESC-3")))
        self.assertEqual(third["decision"], "review")
        self.assertIn("does not uniquely identify", str(self.rule(third, "po_line_match")))

    def test_replacement_notice_requires_review_without_prior_parsed_total(self):
        content = self.invoice("REV-7", [2], variant="Corrected invoice replacing ORIGINAL-7.")
        run = run_and_save("revision.pdf", content)
        self.assertEqual(run["decision"], "review")
        self.assertEqual(self.rule(run, "invoice_revision")["evidence"]["prior_invoice_reference"], "ORIGINAL-7")
