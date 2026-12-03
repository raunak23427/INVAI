from datetime import date
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

import database
import payments


class PaymentWorkflowTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.enterContext(database.isolated_database(Path(temporary) / "test.db"))
        database.initialize()
        self.today = date(2026, 12, 2)
        self.vendors = {"V1": {"legal_name": "Sample vendor", "approved": "true", "currency": "USD",
                               "bank_account_last4": "1234", "payment_terms": "2/10 Net 30"}}

    def invoice(self, run_id="original", total=1000, decision="approve", *, bank="pass"):
        database.save_run({"run_id": run_id, "created_at": database.now_iso(), "filename": f"{run_id}.pdf",
                           "invoice_number": "INV-1" if run_id != "different" else "INV-2", "invoice_date": "2026-11-27",
                           "total": total, "decision": decision, "extracted": {"currency": {"value": "USD"}},
                           "rules": [{"rule": "vendor", "status": "pass", "evidence": {"vendor_id": "V1"}},
                                     {"rule": "bank", "status": bank, "evidence": {"master_last4": "1234"}}]})

    def test_discount_audit_and_separate_releaser(self):
        self.invoice()
        pay_date = date(2026, 12, 4)
        batch = payments.prepare(["original"], pay_date, "clerk", self.vendors, self.today)
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "release", "clerk", self.vendors, self.today)
        payments.change_batch(batch, "release", "controller", self.vendors, self.today)
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "settle", "controller", self.vendors, self.today)
        payments.change_batch(batch, "settle", "controller", self.vendors, pay_date)
        with database.connect() as conn:
            [(record, [item])] = payments.batches(conn)
            self.assertEqual(("settled", "clerk", "controller"), (record["status"], record["prepared_by"], record["released_by"]))
            self.assertEqual(2000, item["discount_cents"])
            self.assertEqual([], payments.ready_invoices(conn, self.vendors))

    def test_large_batch_changed_bank_and_cancel(self):
        self.invoice(total=50000.01)
        batch = payments.prepare(["original"], self.today, "clerk", self.vendors, self.today)
        with self.assertRaises(ValueError):
            payments.prepare(["original"], self.today, "controller", self.vendors, self.today)
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "release", "controller", self.vendors, self.today)
        self.vendors["V1"]["bank_account_last4"] = "5555"
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "release", "cfo", self.vendors, self.today)
        payments.change_batch(batch, "cancel", "clerk", self.vendors, self.today)
        self.vendors["V1"]["bank_account_last4"] = "1234"
        rebuilt = payments.prepare(["original"], self.today, "clerk", self.vendors, self.today)
        payments.change_batch(rebuilt, "release", "cfo", self.vendors, self.today)
        self.assertEqual("scheduled", payments.invoice_payment("original")["status"])

    def test_pending_review_and_unverified_bank_cannot_be_paid(self):
        self.invoice(decision="review")
        self.invoice("different", bank="review")
        with database.connect() as conn:
            self.assertEqual([], payments.ready_invoices(conn, self.vendors))

    def test_expired_batch_can_be_rescheduled_but_remittance_changes_block_release(self):
        self.invoice()
        batch = payments.prepare(["original"], self.today, "clerk", self.vendors, self.today)
        next_day = date(2026, 12, 8)
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "release", "controller", self.vendors, next_day)
        with self.assertRaises(ValueError):
            payments.change_batch(batch, "reschedule", "controller", self.vendors, next_day, new_date=next_day)
        payments.change_batch(batch, "reschedule", "clerk", self.vendors, next_day, new_date=next_day)
        with database.connect() as conn:
            [(record, [item])] = payments.batches(conn)
            self.assertEqual(next_day.isoformat(), record["pay_date"])
            self.assertEqual(0, item["discount_cents"])
            self.assertEqual(1, len(payments.payment_date_changes(conn)[batch]))
        self.vendors["V1"]["bank_name"] = "Different bank, same account ending"
        with self.assertRaisesRegex(ValueError, "payment details changed"):
            payments.change_batch(batch, "release", "controller", self.vendors, next_day)
        payments.change_batch(batch, "cancel", "controller", self.vendors, next_day)
        self.assertIsNone(payments.invoice_payment("original"))

    def test_blocked_payment_queue_explains_duplicate_and_changed_bank(self):
        self.invoice()
        self.invoice("copy")
        with database.connect() as conn:
            ready, blocked = payments.payment_queue(conn, self.vendors)
            self.assertEqual(["original"], [row["run_id"] for row in ready])
            self.assertIn("Another run", blocked[0]["reason"])
            self.vendors["V1"]["bank_account_last4"] = "5555"
            ready, blocked = payments.payment_queue(conn, self.vendors)
            self.assertEqual([], ready)
            self.assertTrue(all("bank account" in item["reason"] for item in blocked))
