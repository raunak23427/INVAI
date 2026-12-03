import json
import re
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from uuid import uuid4

import database
from rules import bank_master_fingerprint


CONTROLLER_LIMIT_CENTS = 5_000_000
BATCH_PREPARERS = {"clerk", "controller", "cfo"}
BATCH_RELEASERS = {"controller", "cfo"}


def money_cents(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def money(cents, currency="USD"):
    return f"{currency} {Decimal(cents) / 100:,.2f}"


def invoice_date(value):
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def inspect_invoice(row, vendors, conn):
    rules = {rule["rule"]: rule for rule in json.loads(row["rules_json"])}
    vendor_evidence = rules.get("vendor", {}).get("evidence") or {}
    bank_evidence = rules.get("bank", {}).get("evidence") or {}
    vendor_id = vendor_evidence.get("vendor_id")
    master = vendors.get(vendor_id, {})
    approved_bank = master.get("bank_account_last4", "")
    change = rules.get("urgent_bank_change")
    if change:
        event = database.latest_bank_verification(conn, row["run_id"])
        if (change["status"] != "pass" or not event or not row["file_hash"]
                or event["verification_id"] != (change.get("evidence") or {}).get("verification_id")
                or event["document_hash"] != row["file_hash"] or event["vendor_id"] != vendor_id
                or event["invoice_number"] != (row["invoice_number"] or "").strip().casefold()
                or event["master_fingerprint"] != bank_master_fingerprint(master)):
            return None, "The recorded bank callback no longer matches the current invoice or vendor master."
    if any(rule["status"] == "reject" for rule in rules.values()):
        return None, "A policy rejection still blocks payment."
    if (rules.get("vendor", {}).get("status") != "pass" or master.get("approved", "").casefold() != "true"
            or master.get("vendor_status", "active").casefold() != "active"):
        return None, "The vendor is no longer verified and approved in the current master."
    if (rules.get("bank", {}).get("status") != "pass" or not re.fullmatch(r"[0-9]{4}", approved_bank)
            or bank_evidence.get("master_last4") != approved_bank):
        return None, "The approved bank account no longer matches the invoice verification."
    fingerprint = bank_master_fingerprint(master)
    if bank_evidence.get("master_fingerprint") and bank_evidence["master_fingerprint"] != fingerprint:
        return None, "The vendor remittance record changed after the invoice checks. Reverify the account before batching."
    extracted = json.loads(row["extracted_json"])
    currency = str((extracted.get("currency") or {}).get("value") or "").upper()
    number = str(row["invoice_number"] or "").strip()
    key = re.sub(r"[^a-z0-9]", "", number.casefold())
    try:
        gross = money_cents(row["total"])
    except (InvalidOperation, ValueError, OverflowError):
        return None, "The approved amount is invalid."
    if not key or gross <= 0:
        return None, "Payment requires an invoice number and a positive approved amount."
    if currency != "USD" or master.get("currency", "").upper() != currency:
        return None, "Invoice and vendor must both use USD in this payment workspace."
    terms = master.get("payment_terms", "").strip()
    dated = invoice_date(row["invoice_date"])
    net = re.search(r"\bnet\s*(\d{1,3})\b", terms, re.I)
    due_field = extracted.get("due_date") or {}
    due = invoice_date(due_field.get("value")) if (due_field.get("confidence") or 0) >= .85 else None
    if not due or (dated and due < dated):
        due = dated + timedelta(days=int(net[1])) if dated and net else None
    discount = re.search(r"\b(\d{1,2}(?:\.\d{1,2})?)\s*%?\s*/\s*(\d{1,3})\b", terms)
    deadline = dated + timedelta(days=int(discount[2])) if dated and discount and net and int(discount[2]) < int(net[1]) else None
    remittance = sha256(json.dumps([fingerprint, master.get("payment_method")]).encode()).hexdigest()
    return {
        "run_id": row["run_id"], "vendor_id": vendor_id, "invoice_key": key, "vendor_name": master["legal_name"],
        "invoice_number": number, "bank_last4": approved_bank, "bank_name": master.get("bank_name", ""),
        "method": master.get("payment_method", ""), "currency": currency, "gross_cents": gross,
        "due": due, "terms": terms, "deadline": deadline, "rate": Decimal(discount[1]) if deadline else Decimal(0),
        "remittance_fingerprint": remittance,
    }, None


def discount_on(invoice, pay_date):
    if invoice["deadline"] and pay_date <= invoice["deadline"]:
        return int((invoice["gross_cents"] * invoice["rate"] / 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return 0


def approved_rows(conn):
    return conn.execute("""SELECT r.run_id, r.vendor, r.invoice_number, r.invoice_date, r.total, r.file_hash,
        r.extracted_json, r.rules_json FROM runs AS r
        WHERE r.decision != 'reject' AND (r.reviewer_action = 'Approved by reviewer' OR
          (r.decision = 'approve' AND coalesce(r.reviewer_action, '') = '' AND NOT EXISTS (
            SELECT 1 FROM reviewer_corrections AS c WHERE c.run_id = r.run_id AND c.previous_decision = 'review'
          ) AND NOT EXISTS (SELECT 1 FROM bank_verifications AS v WHERE v.run_id=r.run_id)
            AND NOT EXISTS (SELECT 1 FROM review_work AS w WHERE w.run_id=r.run_id))) ORDER BY r.created_at ASC, r.rowid ASC""")


def payment_queue(conn, vendors):
    active_rows = conn.execute("SELECT run_id,vendor_id,invoice_key FROM payment_items WHERE active=1").fetchall()
    active = {(row["vendor_id"], row["invoice_key"]) for row in active_rows}
    batched = {row["run_id"] for row in active_rows}
    ready, blocked = [], []
    for row in approved_rows(conn):
        if row["run_id"] in batched:
            continue
        invoice, reason = inspect_invoice(row, vendors, conn)
        if invoice:
            identity = invoice["vendor_id"], invoice["invoice_key"]
            if identity not in active:
                ready.append(invoice)
                active.add(identity)
                continue
            reason = "Another run with this supplier and invoice number is already ready, batched, or settled."
        blocked.append({"run_id": row["run_id"], "invoice_number": row["invoice_number"], "reason": reason})
    return sorted(ready, key=lambda invoice: (invoice["due"] or date.max, invoice["invoice_number"])), blocked


def ready_invoices(conn, vendors):
    return payment_queue(conn, vendors)[0]


def prepare(run_ids, pay_date, actor, vendors, today):
    if actor not in BATCH_PREPARERS or not run_ids or pay_date < today or pay_date.weekday() >= 5:
        raise ValueError("Select eligible invoices and a weekday pay date on or after today.")
    with database.connect(write=True) as conn:
        ready = {invoice["run_id"]: invoice for invoice in ready_invoices(conn, vendors)}
        if not set(run_ids).issubset(ready):
            raise ValueError("An invoice is no longer ready or already belongs to an active batch.")
        if actor not in preparation_roles(sum(ready[run_id]["gross_cents"] for run_id in set(run_ids))):
            raise ValueError("Ask the AP clerk or Controller to prepare this batch so the CFO can release it.")
        batch_id = uuid4().hex[:12].upper()
        conn.execute("""INSERT INTO payment_batches(batch_id,pay_date,currency,status,prepared_by,prepared_at)
                         VALUES (?,?,'USD','prepared',?,?)""", (batch_id, pay_date.isoformat(), actor, database.now_iso()))
        conn.executemany("""INSERT INTO payment_items(batch_id,run_id,vendor_id,invoice_key,vendor_name,
            invoice_number,bank_last4,gross_cents,discount_cents,discount_deadline,remittance_fingerprint) VALUES (?,?,?,?,?,?,?,?,?,?,?)""", [
                (batch_id, run_id, ready[run_id]["vendor_id"], ready[run_id]["invoice_key"], ready[run_id]["vendor_name"],
                 ready[run_id]["invoice_number"], ready[run_id]["bank_last4"], ready[run_id]["gross_cents"],
                 discount_on(ready[run_id], pay_date), ready[run_id]["deadline"].isoformat() if ready[run_id]["deadline"] else None,
                 ready[run_id]["remittance_fingerprint"])
                for run_id in dict.fromkeys(run_ids)
        ])
        return batch_id


def preparation_roles(gross_cents):
    return BATCH_PREPARERS - {"cfo"} if gross_cents > CONTROLLER_LIMIT_CENTS else BATCH_PREPARERS


def release_roles(prepared_by, gross_cents):
    return tuple(role for role in ("controller", "cfo") if role != prepared_by
                 and (role == "cfo" or gross_cents <= CONTROLLER_LIMIT_CENTS))


def can_release(batch, items, actor):
    return actor in release_roles(batch["prepared_by"], sum(item["gross_cents"] for item in items))


def change_batch(batch_id, action, actor, vendors, today, *, new_date=None):
    with database.connect(write=True) as conn:
        batch = conn.execute("SELECT * FROM payment_batches WHERE batch_id=?", (batch_id,)).fetchone()
        if not batch:
            raise ValueError("The batch could not be found.")
        items = conn.execute("SELECT * FROM payment_items WHERE batch_id=?", (batch_id,)).fetchall()
        stamp = database.now_iso()
        if action == "cancel" and ((batch["status"] == "prepared" and (actor == batch["prepared_by"] or can_release(batch, items, actor)))
                                   or (batch["status"] == "scheduled" and can_release(batch, items, actor))):
            conn.execute("UPDATE payment_batches SET status='cancelled', cancelled_by=?, cancelled_at=? WHERE batch_id=?",
                         (actor, stamp, batch_id))
            conn.execute("UPDATE payment_items SET active=0 WHERE batch_id=?", (batch_id,))
            return
        pay_date = date.fromisoformat(batch["pay_date"])
        if action == "reschedule":
            if (batch["status"] != "prepared" or actor != batch["prepared_by"] or not new_date
                    or new_date == pay_date or new_date < today or new_date.weekday() >= 5):
                raise ValueError("The preparer can move this unreleased batch to a different weekday on or after today.")
        elif action not in {"release", "settle"} or not can_release(batch, items, actor):
            raise ValueError("Release and settlement require a separate Controller or CFO. Over USD 50,000 requires the CFO.")
        if action == "release" and (batch["status"] != "prepared" or pay_date < today):
            raise ValueError("Only a prepared batch with a current pay date can be released. Cancel and rebuild an expired batch.")
        if action == "settle" and (batch["status"] != "scheduled" or today < pay_date or today.weekday() >= 5):
            raise ValueError("Settle a scheduled batch on a weekday on or after its pay date.")
        current = {row["run_id"]: row for row in approved_rows(conn)}
        new_discounts = []
        for item in items:
            row = current.get(item["run_id"])
            invoice, reason = inspect_invoice(row, vendors, conn) if row else (None, "Reviewer approval is no longer active.")
            if not invoice:
                raise ValueError(f"{item['invoice_number']}: {reason} Cancel the batch and recheck the invoice.")
            if (any(item[key] != invoice[key] for key in ("vendor_id", "invoice_key", "gross_cents", "bank_last4", "remittance_fingerprint"))
                    or item["discount_cents"] != discount_on(invoice, pay_date)
                    or item["discount_deadline"] != (invoice["deadline"].isoformat() if invoice["deadline"] else None)):
                raise ValueError("An invoice or its payment details changed. Cancel the batch and verify the invoice again.")
            if action == "reschedule":
                new_discounts.append((discount_on(invoice, new_date), batch_id, item["run_id"]))
        if action == "reschedule":
            conn.execute("UPDATE payment_batches SET pay_date=? WHERE batch_id=?", (new_date.isoformat(), batch_id))
            conn.executemany("UPDATE payment_items SET discount_cents=? WHERE batch_id=? AND run_id=?", new_discounts)
            conn.execute("INSERT INTO payment_date_changes(batch_id,original_date,new_date,actor,recorded_at) VALUES (?,?,?,?,?)",
                         (batch_id, pay_date.isoformat(), new_date.isoformat(), actor, stamp))
        elif action == "release":
            conn.execute("UPDATE payment_batches SET status='scheduled', released_by=?, released_at=? WHERE batch_id=?",
                         (actor, stamp, batch_id))
        else:
            conn.execute("""UPDATE payment_batches SET status='settled', settled_by=?, settled_at=?, settled_date=?
                         WHERE batch_id=?""", (actor, stamp, today.isoformat(), batch_id))


def batches(conn):
    items_by_batch = {}
    for row in conn.execute("SELECT * FROM payment_items ORDER BY invoice_number"):
        items_by_batch.setdefault(row["batch_id"], []).append(dict(row))
    return [(dict(row), items_by_batch[row["batch_id"]]) for row in conn.execute(
        "SELECT * FROM payment_batches ORDER BY prepared_at DESC")]


def invoice_payment(run_id):
    with database.connect() as conn:
        row = conn.execute("""SELECT b.batch_id, b.status, b.pay_date, b.settled_date, b.prepared_by,
            b.released_by, b.settled_by,
            (SELECT sum(gross_cents) FROM payment_items WHERE batch_id=b.batch_id) AS gross_cents,
            EXISTS(SELECT 1 FROM payment_items WHERE batch_id=b.batch_id AND remittance_fingerprint IS NULL) AS needs_rebuild
            FROM payment_batches b
            JOIN payment_items i ON b.batch_id=i.batch_id WHERE i.run_id=? AND i.active=1""", (run_id,)).fetchone()
    return dict(row) if row else None


def payment_date_changes(conn):
    history = {}
    for row in conn.execute("SELECT * FROM payment_date_changes ORDER BY change_id"):
        history.setdefault(row["batch_id"], []).append(dict(row))
    return history
