from datetime import date
from html import escape
import json

import streamlit as st

import database
from pipeline import refresh_review_checks, verify_existing_remittance
from rules import bank_master_fingerprint
from ui.desk import PROFILES
from ui.payment_desk import show_invoice_payment
from ui.decision_steps import show_steps


def label(row):
    return row["invoice_number"] or row["filename"]


def facts(row):
    fields = json.loads(row["extracted_json"])
    currency = (fields.get("currency") or {}).get("value")
    amount = f"{currency or 'Currency unknown'} {row['total']:,.2f}" if row["total"] is not None else "Amount unknown"
    due = (fields.get("due_date") or {}).get("value")
    return amount, due


def flags(row):
    return [rule["reason"] for rule in json.loads(row["rules_json"]) if rule["status"] in {"review", "reject"}]


def choose(run_id):
    st.session_state["review_selection"] = run_id


def case_tag(row):
    if row.get("reviewer_action") == "Approved by reviewer":
        return "Approved", "approve"
    if row["decision"] == "reject" or row.get("reviewer_action") == "Rejected by reviewer":
        return "Rejected", "reject"
    if row.get("review_status") == "waiting":
        return "Waiting for vendor", "review"
    if row["decision"] == "approve":
        return "Ready for reviewer approval", "approve"
    flagged = {rule["rule"] for rule in json.loads(row["rules_json"]) if rule["status"] == "review"}
    if flagged & {"bank", "urgent_bank_change"}:
        return "Bank verification needed", "review"
    if flagged & {"extraction_evidence", "completeness", "invoice_total_selection", "line_items"}:
        return "Fields need attention", "review"
    if flagged & {"purchase_order", "po_balance", "po_line_match"}:
        return "PO check needed", "review"
    if "possible_duplicate" in flagged:
        return "Possible duplicate", "review"
    return "Needs review", "review"


def show_tag(row):
    title, kind = case_tag(row)
    st.html(f'<span class="recent-badge recent-{kind}">{escape(title)}</span>')


def queue_card(row, section, selected):
    with st.container(border=True):
        st.button(f"{label(row)} · {row['vendor'] or 'Unknown supplier'}", key=f"review-{section}-{row['run_id']}",
                  type="primary" if selected == row["run_id"] else "tertiary", on_click=choose, args=(row["run_id"],),
                  width="stretch")
        show_tag(row)
        amount, due = facts(row)
        st.caption(f"{amount} · Due {due or 'unknown'}")
        reasons = flags(row)
        if reasons:
            st.caption(reasons[0])
        if row.get("review_assignee"):
            st.caption(f"Assigned to {database.REVIEW_ROLES[row['review_assignee']]}")


def action_panel(row, actor):
    run_id = row["run_id"]
    assigned = row.get("review_assignee")
    waiting = row["review_status"] == "waiting"
    available = []
    if database.can_review(row, actor) and not waiting:
        available.extend([("Approve", "Approved by reviewer"), ("Reject", "Rejected by reviewer")])
    if (actor == "clerk" and not assigned) or (actor == "controller" and assigned != "cfo"):
        available.append(("Escalate to Controller" if actor == "clerk" else "Escalate to CFO", "escalate"))
    if not assigned or actor in {assigned, "cfo"}:
        available.append(("Resume review" if waiting else "Mark waiting for vendor", "resume" if waiting else "request"))
    if actor == "clerk" and not database.can_review(row, actor):
        st.info("Hand this case to the Controller. The AP clerk can decide low-risk exceptions up to USD 10,000.")
    if not available:
        st.caption("The assigned reviewer owns the next action.")
        return
    note_key = f"review-reason-{run_id}-{actor}"
    if error := st.session_state.pop("review-action-error", None):
        st.error(error)
    with st.form(f"review-action-{run_id}-{actor}", enter_to_submit=False):
        st.text_area("Decision or handoff reason", placeholder="Explain what you verified and what happens next.", key=note_key)
        options = st.columns(len(available))
        for col, (title, action) in zip(options, available):
            col.form_submit_button(title, type="primary" if action == "Approved by reviewer" else "secondary",
                                   on_click=submit_review, args=(run_id, actor, action, note_key))
    if not waiting:
        st.caption("Approval reruns the current checks and PO capacity. Marking a case waiting records an internal handoff.")


def submit_review(run_id, actor, action, note_key):
    note = st.session_state[note_key].strip()
    try:
        if action in {"Approved by reviewer", "Rejected by reviewer"}:
            if not note:
                raise ValueError("Enter a reason before recording a decision.")
            database.review_run(run_id, action, f"[{PROFILES[actor][0]} · {database.REVIEW_ROLES[actor]}] {note}", actor=actor)
            st.session_state.pop("review-repair-result", None)
            section = "Closed"
        else:
            database.handoff_review(run_id, actor, action, note)
            section = "Waiting" if action == "request" else "Open"
    except ValueError as error:
        st.session_state["review-action-error"] = str(error)
        return
    st.session_state[note_key] = ""
    st.session_state["review-target-section"] = section
    st.session_state["review-notice"] = "Review activity saved."
    choose(run_id)


def bank_callback_panel(row, actor, vendors):
    checks = {rule["rule"]: rule for rule in json.loads(row["rules_json"])}
    change = checks.get("urgent_bank_change")
    bank_check = checks.get("bank") or {}
    if not change and bank_check.get("status") != "review":
        return
    vendor_id = (checks.get("vendor", {}).get("evidence") or {}).get("vendor_id")
    master = next((vendor for vendor in vendors if vendor["vendor_id"] == vendor_id), {})
    run_id = row["run_id"]
    if not change:
        st.info("Bank account ending can be fixed below if the PDF was misread. A genuine mismatch needs independent vendor verification before payment.")
        return
    with database.connect() as conn:
        event = database.latest_bank_verification(conn, run_id)
    verified = event and change["status"] == "pass" and event["master_fingerprint"] == bank_master_fingerprint(master)
    with st.container(border=True, key="review-bank-callback"):
        st.subheader("Verify bank-change request")
        if verified:
            st.success(f"Callback recorded by {database.REVIEW_ROLES[event['actor']]} · {event['recorded_at']}")
            st.caption("The vendor confirmed the existing account. Any remaining checks still apply.")
            return
        if actor not in {"controller", "cfo"} or not database.can_review(row, actor):
            st.caption("The assigned Controller or CFO can record this callback.")
            return
        invoice_bank = (checks.get("bank", {}).get("evidence") or {}).get("invoice_last4")
        if not master.get("phone") or not invoice_bank or invoice_bank != master.get("bank_account_last4"):
            st.info("The existing account could not be matched to the current vendor master. Keep the case on hold for vendor onboarding.")
            return
        st.write(f"Vendor master contact: {master.get('remit_contact_name') or master['legal_name']} · {master['phone']}")
        st.caption(f"Existing account ends in {invoice_bank}. Use the phone number above and record the outcome under the demo profile.")
        with st.form(f"bank-verification-{run_id}", enter_to_submit=False):
            contact = st.text_input("Who answered the callback?")
            note = st.text_area("Callback record", placeholder="Record the date and reference. Leave account numbers out of the note.")
            called = st.checkbox("I called the phone number in the vendor master.")
            confirmed = st.checkbox("The vendor withdrew the change request and confirmed the existing account remains valid.")
            submitted = st.form_submit_button("Save verification and rerun checks", type="primary")
        if submitted:
            try:
                remaining = verify_existing_remittance(run_id, actor, contact, note,
                                                        called_master=called, request_withdrawn=confirmed)
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state["review_target"] = run_id
                st.session_state.pop("review-repair-open", None)
                next_action = ("Resume review to record approval." if row.get("review_status") == "waiting"
                               else "The invoice is ready for reviewer approval.")
                st.session_state["review-notice"] = (f"Bank verification saved. {len(remaining)} other checks still need attention."
                    if remaining else f"Bank verification saved. Checks passed. {next_action}")
                st.rerun()


def exception_next_steps(row, actor, open_workspace):
    flags = {rule["rule"]: rule.get("evidence") or {} for rule in json.loads(row["rules_json"])
             if rule["status"] in {"review", "reject"}}
    if item_issues := flags.get("extraction_evidence", {}).get("issues"):
        for issue in item_issues[:4]:
            name = issue.get("field", "")
            if name.startswith("line_items[") and name[11:-1].isdigit():
                st.warning(f"PDF item row {int(name[11:-1]) + 1} · {issue['issue']}")
    if flags.keys() & {"po_balance", "po_line_match", "purchase_order", "po_reservation"}:
        for issue in flags.get("po_line_match", {}).get("issues", [])[:5]:
            st.write(f"**{issue.get('item_code') or 'PO line'}** · {issue['issue']}")
        st.info("If the PDF is correct, compare the order and receiving record. Record additional received units only when procurement confirms them.")
        st.button("Inspect PO and receipts", key=f"fix-po-{row['run_id']}", type="primary", icon=":material/receipt_long:",
                  on_click=open_workspace, args=("Vendors & POs", row["run_id"]), kwargs={"return_to": "Review queue"})
    if flags.keys() & {"duplicate", "possible_duplicate"}:
        st.info("Compare the original run in the decision trace before treating this as a separate invoice.")
    if flags.keys() & {"currency", "credit_note", "untrusted_document_instruction", "document_readability"}:
        st.info("This exception needs a verified document or a reviewer decision. Editing an unrelated field won’t resolve it.")
    if st.button("Recheck current records", key=f"review-refresh-{row['run_id']}", icon=":material/refresh:"):
        try:
            outcome = refresh_review_checks(row["run_id"], actor)
        except ValueError as error:
            st.error(str(error))
        else:
            st.session_state["review-notice"] = ("Checks passed. Record the reviewer decision before payment." if outcome == "approve"
                                                else f"Checks rerun. Current recommendation: {outcome.title()}.")
            st.session_state["review_target"] = row["run_id"]
            st.session_state.pop("review-repair-open", None)
            st.rerun()


def show_review(pending, actor, risk_score, show_run, correction, vendors, open_workspace):
    open_rows = [row for row in pending if row["review_status"] == "open"]
    waiting_rows = [row for row in pending if row["review_status"] == "waiting"]
    sections = {"Open": open_rows, "Waiting": waiting_rows, "Closed": database.completed_reviews()}
    all_rows = {row["run_id"]: row for rows in sections.values() for row in rows}
    target = st.session_state.pop("review_target", None)
    target_section = st.session_state.pop("review-target-section", None)
    if target in all_rows:
        choose(target)
        target_section = next(name for name, rows in sections.items() if any(row["run_id"] == target for row in rows))
        st.session_state["review-assigned-only"] = False
    if target_section:
        st.session_state["review-section"] = target_section
    if notice := st.session_state.pop("review-notice", None):
        st.success(notice)

    with st.container(key="review-controls", border=True):
        state, order = st.columns([2, 1])
        section = state.segmented_control("Queue", list(sections), key="review-section", default="Open",
                                          format_func=lambda name: f"{name} · {len(sections[name])}") or "Open"
        sort = order.selectbox("Sort by", ("Priority", "Due date", "Amount", "Oldest"))
        assigned_only = st.checkbox(f"Assigned to {database.REVIEW_ROLES[actor]}", key="review-assigned-only") if actor != "clerk" else False
    if assigned_only:
        sections = {name: [row for row in values if row.get("review_assignee") == actor] for name, values in sections.items()}
        all_rows = {row["run_id"]: row for values in sections.values() for row in values}
    sort_keys = {"Priority": lambda row: (-risk_score(row["decision"], json.loads(row["rules_json"])), -(row["total"] or 0)),
                 "Due date": lambda row: facts(row)[1] or date.max.isoformat(),
                 "Amount": lambda row: -(row["total"] or 0), "Oldest": lambda row: row["created_at"]}
    rows = sorted(sections[section], key=sort_keys[sort])
    selected = st.session_state.get("review_selection")
    if not rows:
        st.info(f"No {section.lower()} cases.")
        return
    by_id = {row["run_id"]: row for row in rows}
    selected = selected if selected in by_id else rows[0]["run_id"]
    row = by_id[selected]
    case_list, detail = st.columns([.9, 2.25], gap="medium")
    with case_list.container(height=565, border=True, key="review-list"):
        for entry in rows:
            queue_card(entry, section, selected)

    run_id = row["run_id"]
    with detail.container(border=True, key="review-inspector"):
        amount, due = facts(row)
        show_tag(row)
        st.subheader(f"{label(row)} · {row['vendor'] or 'Unknown supplier'}")
        st.caption(f"{amount} · Due {due or 'unknown'} · Priority {risk_score(row['decision'], json.loads(row['rules_json']))}/100")
        if row.get("review_assignee"):
            st.caption(f"Assigned to {database.REVIEW_ROLES[row['review_assignee']]}")
        show_steps(row)
        if "review_status" in row:
            who = database.REVIEW_ROLES[actor]
            if row.get("review_assignee") and not database.can_review(row, actor):
                st.info(f"Acting as {who}. The assigned reviewer owns the decision.")
            elif actor == "clerk" and not database.can_review(row, actor):
                st.info("Acting as AP clerk. Correct extracted fields or escalate this case to the Controller.")
            else:
                st.caption(f"Acting as {who}. Approval requires the current checks to pass.")
        result = st.session_state.get("review-repair-result")
        if result and result[0] == run_id:
            outcome = result[1]
            count = len(outcome["edits"])
            if outcome["decision"] == "approve":
                next_action = ("Resume review to record approval." if row.get("review_status") == "waiting"
                               else "Ready for reviewer approval.")
                st.success(f"{count} repairs saved. Checks passed. {next_action}")
            elif outcome["decision"] == "reject":
                st.error(f"{count} repairs saved. The rerun recommends rejection. See the reason below.")
            else:
                st.warning(f"{count} repairs saved. {len(outcome['remaining'])} checks still need review.")
        for reason in flags(row):
            st.write(reason)
        actions, evidence, activity = st.tabs(("Actions", "PDF & decision trace", "Activity"))
        with actions:
            if "review_status" in row:
                fixing = st.session_state.get("review-repair-open") == run_id
                if fixing:
                    if st.button("Back to reviewer actions", key=f"repair-back-{run_id}", type="primary",
                                 icon=":material/arrow_back:", width="stretch"):
                        st.session_state.pop("review-repair-open", None)
                        st.rerun()
                    bank_callback_panel(row, actor, vendors)
                    exception_next_steps(row, actor, open_workspace)
                    correction(row)
                else:
                    bank_callback_panel(row, actor, vendors)
                    if st.button("Fix fields & exceptions", type="primary", icon=":material/edit_note:", key=f"repair-open-{run_id}"):
                        st.session_state["review-repair-open"] = run_id
                        st.rerun()
                    action_panel(row, actor)
            else:
                st.caption(row.get("reviewer_action") or "Rejected by invoice policy")
                if row.get("reviewer_action") == "Approved by reviewer":
                    show_invoice_payment(row, actor, {vendor["vendor_id"]: vendor for vendor in vendors},
                                         open_workspace, key="review")
        with evidence:
            show_run(run_id, view="queue")
        with activity:
            show_discussion(run_id, actor, "queue")


def show_discussion(run_id, actor, view):
    history = database.review_history(run_id)
    if not history:
        st.caption("No reviewer activity yet.")
    for item in history:
        st.write(f"**{item['action']}** · {item['comment']}")
        st.caption(item["reviewed_at"])
    with st.form(f"discussion-{view}-{run_id}", clear_on_submit=True):
        note = st.text_area("Internal note")
        if st.form_submit_button("Post note"):
            try:
                database.add_review_note(run_id, actor, note)
            except ValueError as error:
                st.error(str(error))
            else:
                st.rerun()
