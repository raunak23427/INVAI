from pathlib import Path
import json
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import database
import payments
from pipeline import ROOT, _records, refresh_review_checks, run_and_save, verify_existing_remittance
from rules import load_policy


class ReviewHandoffTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(TemporaryDirectory())
        self.enterContext(database.isolated_database(Path(temporary) / "review.db"))
        database.initialize()

    def save_sample(self, filename):
        sample = Path(__file__).resolve().parents[1] / filename
        return run_and_save(sample.name, sample.read_bytes())["run_id"]

    def test_high_risk_case_moves_between_roles_with_audit(self):
        run_id = self.save_sample("fresh_validation/F09.pdf")
        with self.assertRaises(ValueError):
            database.review_run(run_id, "Rejected by reviewer", "Bank change", actor="clerk")
        database.handoff_review(run_id, "clerk", "escalate", "Bank change needs review")
        database.handoff_review(run_id, "controller", "request", "Waiting on callback")
        with self.assertRaises(ValueError):
            database.review_run(run_id, "Rejected by reviewer", "Bank change", actor="controller")
        database.handoff_review(run_id, "controller", "resume", "Callback unsuccessful")
        database.handoff_review(run_id, "controller", "escalate", "CFO disposition requested")
        self.assertEqual("cfo", database.pending_review_runs()[0]["review_assignee"])
        with self.assertRaises(ValueError):
            database.review_run(run_id, "Approved by reviewer", "Resolved", actor="cfo")
        database.review_run(run_id, "Rejected by reviewer", "Unverified bank change", actor="cfo")
        self.assertEqual("Rejected by reviewer", database.completed_reviews()[0]["reviewer_action"])
        self.assertEqual(5, len(database.review_history(run_id)))

    def test_clerk_can_acknowledge_a_threshold_only_flag_under_limit(self):
        policy = dict(load_policy(), approval_threshold=1000)
        with patch("rules.load_policy", return_value=policy):
            run_id = self.save_sample("sample_invoices/happy_path.pdf")
            self.assertEqual("review", database.get_run(run_id)["decision"])
            database.review_run(run_id, "Approved by reviewer", "Verified against the PO", actor="clerk")
        self.assertEqual("Approved by reviewer", database.get_run(run_id)["reviewer_action"])

    def test_callback_clears_only_the_bank_hold_and_requires_final_review(self):
        run_id = self.save_sample("fresh_validation/F09.pdf")
        confirmation = {"called_master": True, "request_withdrawn": True}
        with self.assertRaises(ValueError):
            verify_existing_remittance(run_id, "clerk", "Elena", "Simulated callback", **confirmation)
        with self.assertRaises(ValueError):
            verify_existing_remittance(run_id, "controller", "Elena", "Simulated callback",
                                       called_master=True, request_withdrawn=False)
        self.assertEqual([], verify_existing_remittance(run_id, "controller", "Elena", "Simulated callback", **confirmation))
        self.assertEqual([run_id], [row["run_id"] for row in database.pending_review_runs()])
        self.assertEqual("Bank callback verified", database.review_history(run_id)[0]["action"])
        vendors = {row["vendor_id"]: row for row in _records(ROOT / "data/vendors.csv")}
        with database.connect() as conn:
            self.assertEqual([], payments.ready_invoices(conn, vendors))
        database.review_run(run_id, "Approved by reviewer", "Confirmed PO and callback", actor="controller")
        with database.connect() as conn:
            self.assertEqual([run_id], [row["run_id"] for row in payments.ready_invoices(conn, vendors)])
            vendors["V001"]["phone"] = "555-0101"
            self.assertEqual([], payments.ready_invoices(conn, vendors))

    def test_callback_keeps_a_receipt_shortfall_on_hold(self):
        self.save_sample("sample_invoices/happy_path.pdf")
        run_id = self.save_sample("fresh_validation/F09.pdf")
        remaining = verify_existing_remittance(run_id, "cfo", "Elena", "Simulated callback",
                                               called_master=True, request_withdrawn=True)
        self.assertEqual(1, len(remaining))
        checks = {rule["rule"]: rule for rule in json.loads(database.get_run(run_id)["rules_json"])}
        self.assertEqual("pass", checks["urgent_bank_change"]["status"])
        self.assertEqual("review", checks["po_line_match"]["status"])
        with self.assertRaisesRegex(ValueError, "1 requested, 0 available"):
            database.review_run(run_id, "Approved by reviewer", "Callback completed", actor="cfo")
        records = {name: _records(ROOT / "data" / name) for name in ("vendors.csv", "pos.csv", "po_lines.csv")}
        next(row for row in records["po_lines.csv"] if row["po_number"] == "PO-1001" and row["item_code"] == "NS-PPR-10")["quantity_received"] = "9"
        with patch("pipeline._records", side_effect=lambda path: records[path.name]):
            self.assertEqual("approve", refresh_review_checks(run_id, "controller"))
            self.assertIn(run_id, [row["run_id"] for row in database.pending_review_runs()])
            with database.connect() as conn:
                vendors = {row["vendor_id"]: row for row in records["vendors.csv"]}
                self.assertNotIn(run_id, [row["run_id"] for row in payments.ready_invoices(conn, vendors)])
            database.review_run(run_id, "Approved by reviewer", "Confirmed receipt and callback", actor="controller")
            with database.connect() as conn:
                self.assertIn(run_id, [row["run_id"] for row in payments.ready_invoices(conn, vendors)])
