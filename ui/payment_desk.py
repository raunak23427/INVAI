from collections import defaultdict
from datetime import date, timedelta

import streamlit as st

import database
import payments
from payment_samples import FILES, process_payment_sample
from ui.desk import PROFILES


def batch_net(items, payment_day):
    return sum(item["gross_cents"] - (item["discount_cents"] if item["discount_deadline"] and
               payment_day <= item["discount_deadline"] else 0) for item in items)


def profile_label(profile):
    name, role, _, _ = PROFILES[profile]
    return f"{name} · {role}"


def payment_handoff(batch, today):
    prepared = batch["prepared_by"]
    if batch["status"] == "settled":
        return f"Settled by {profile_label(batch['settled_by'])}.", set(), ""
    approvers = payments.release_roles(prepared, batch["gross_cents"])
    owners = " or ".join(profile_label(role) for role in approvers)
    if batch["needs_rebuild"]:
        allowed = {*approvers, prepared} if batch["status"] == "prepared" else set(approvers)
        return f"Batch rebuild · {owners or profile_label(prepared)} can cancel this older batch so AP can prepare it again.", allowed, "Open batch to rebuild"
    if batch["status"] == "prepared":
        if batch["pay_date"] < today.isoformat():
            return f"Pay date needs updating · {profile_label(prepared)}.", {prepared, *approvers}, "Open batch to update"
        return f"Release owner · {owners or profile_label(prepared)}.", {prepared, *approvers}, "Open batch for release"
    action = "Open batch for settlement" if batch["pay_date"] <= today.isoformat() and today.weekday() < 5 else "Open scheduled batch"
    return f"Settlement owner · {owners}. Released by {profile_label(batch['released_by'])}.", set(approvers), action


def show_invoice_payment(saved, actor, vendors, open_workspace, *, key, pending=False):
    if pending or saved["decision"] == "reject" or saved.get("reviewer_action") == "Rejected by reviewer":
        return
    if saved["decision"] != "approve" and saved.get("reviewer_action") != "Approved by reviewer":
        return
    run_id = saved["run_id"]
    batch = payments.invoice_payment(run_id)
    with st.container(border=True, key=f"invoice-payment-{key}-{run_id}"):
        if batch:
            owner, allowed, action = payment_handoff(batch, date.today())
            st.markdown(f"**{owner}**")
            st.caption(f"Simulated payment · {batch['status'].title()} · {batch['settled_date'] or batch['pay_date']} · Batch {batch['batch_id']}")
            if actor == batch["prepared_by"] and batch["status"] == "prepared" and not batch["needs_rebuild"]:
                action = "Manage prepared batch"
        else:
            with database.connect() as conn:
                ready, blocked = payments.payment_queue(conn, vendors)
            if eligible := next((invoice for invoice in ready if invoice["run_id"] == run_id), None):
                st.markdown(f"**Preparation owner · {profile_label('clerk')}**")
                st.caption("Ready to add to a simulated batch. A separate approver releases it.")
                allowed, action = payments.preparation_roles(eligible["gross_cents"]), "Open invoice in Payments"
            else:
                reason = next((invoice["reason"] for invoice in blocked if invoice["run_id"] == run_id), None)
                st.markdown("**Payment follow-up · Controller**")
                st.caption(reason or "Payment eligibility has not been confirmed.")
                allowed, action = payments.BATCH_RELEASERS, "Inspect payment hold"
        if actor in allowed:
            st.button(action, key=f"payment-handoff-{key}-{run_id}", type="primary", icon=":material/arrow_forward:",
                      on_click=open_workspace, args=("Payments", run_id))


def show_payments(actor, vendors, open_workspace):
    today = date.today()
    name, role, _, _ = PROFILES[actor]
    st.caption(f"Acting as {name} · {role}. All batches and settlements are simulated.")
    with database.connect() as conn:
        ready, blocked = payments.payment_queue(conn, vendors)
        batches = payments.batches(conn)
        date_changes = payments.payment_date_changes(conn)
    if target := st.session_state.pop("payment_target", None):
        st.session_state["payment_focus"] = target
    target = st.session_state.get("payment_focus")
    target_batch = None
    if target:
        if receipt := payments.invoice_payment(target):
            target_batch = receipt["batch_id"]
            owner, _, _ = payment_handoff(receipt, today)
            st.info(f"Batch {target_batch} · {receipt['status'].title()} · {owner}")
        elif invoice := next((row for row in ready if row["run_id"] == target), None):
            st.success(f"{invoice['invoice_number']} is ready to add to a batch.")
        elif invoice := next((row for row in blocked if row["run_id"] == target), None):
            st.warning(f"{invoice['invoice_number']}: {invoice['reason']}")
        else:
            st.info("This invoice still needs an active approval before it can enter a payment batch.")
    notice = st.session_state.pop("payment-notice", None)
    if notice:
        st.success(notice)

    dates = [today + timedelta(days=offset) for offset in range(14)]
    weekdays = [day for day in dates if day.weekday() < 5]
    with st.container(border=True, key="payment-calendar"):
        st.subheader("Pay date and discounts")
        st.caption("Choose a weekday. Each date shows eligible early-payment savings.")
        pay_date = st.session_state.get("selected-pay-date")
        if pay_date not in weekdays:
            pay_date = weekdays[0]
        with st.container(key="payment-days"):
            for offset in (0, 7):
                for column, day in zip(st.columns(7, gap="small"), dates[offset:offset + 7]):
                    future_savings = sum(payments.discount_on(row, day) for row in ready)
                    column.button(f"{day:%a, %b %d}", key=f"pay-day-{day}", disabled=day.weekday() >= 5,
                                  type="primary" if day == pay_date else "secondary", width="stretch",
                                  on_click=st.session_state.__setitem__, args=("selected-pay-date", day))
                    column.caption(f"{payments.money(future_savings)} savings" if future_savings else "No savings")
        savings = sum(payments.discount_on(invoice, pay_date) for invoice in ready)
        st.markdown(f"**Selected pay date · {pay_date:%A, %b %d}**")

    horizon = today + timedelta(days=7)
    overdue = [invoice for invoice in ready if invoice["due"] and invoice["due"] < today]
    due_soon = [invoice for invoice in ready if invoice["due"] and today <= invoice["due"] <= horizon]
    settled = [(batch, items) for batch, items in batches if batch["status"] == "settled"]
    total_settled = sum(batch_net(items, batch["settled_date"]) for batch, items in settled)
    metrics = [("Ready to pay", sum(r["gross_cents"] for r in ready), len(ready)),
               ("Due within 7 days", sum(r["gross_cents"] for r in due_soon), len(due_soon)),
               ("Overdue", sum(r["gross_cents"] for r in overdue), len(overdue)),
               ("Savings on pay date", savings, sum(payments.discount_on(r, pay_date) > 0 for r in ready)),
               ("Simulated paid", total_settled, sum(len(items) for _, items in settled))]
    with st.container(key="payment-metrics"):
        for column, (label, cents, count) in zip(st.columns(len(metrics)), metrics):
            column.metric(label, payments.money(cents))
            qualifier = "settled" if label == "Simulated paid" else "unbatched"
            column.caption(f"{count} {qualifier} invoice{'s' if count != 1 else ''}")

    with st.expander("Projected cash outflow", expanded=True):
        forecast = defaultdict(int)
        for invoice in ready:
            due = invoice["due"]
            label = "Unscheduled" if not due else "Overdue" if due < today else (due - timedelta(days=due.weekday())).isoformat()
            forecast[label] += invoice["gross_cents"]
        for batch, items in batches:
            if batch["status"] in {"prepared", "scheduled"}:
                day = date.fromisoformat(batch["pay_date"])
                label = "Overdue" if day < today else (day - timedelta(days=day.weekday())).isoformat()
                forecast[label] += batch_net(items, max(day, today).isoformat())
        if forecast:
            st.bar_chart({"Expected USD": {label: cents / 100 for label, cents in sorted(forecast.items())}})
        else:
            st.caption("There are no outstanding payments to forecast.")

    st.subheader("Ready to pay")
    if not ready:
        st.info("Ready to pay shows approved invoices that are eligible and unbatched. Check Payment batches for scheduled invoices.")
        st.button("Process invoice", key="payments-process", on_click=open_workspace, args=("Process invoice",))
    else:
        if st.button("Select all ready invoices", key="payments-select-all"):
            for invoice in ready:
                st.session_state[f"payment-select-{invoice['run_id']}"] = True
        selected = []
        for invoice in ready:
            run_id = invoice["run_id"]
            with st.container(border=True):
                pick, details, amount = st.columns([.85, 2.7, 1.4], vertical_alignment="center")
                if pick.checkbox(f"Select {invoice['invoice_number']}", key=f"payment-select-{run_id}"):
                    selected.append(run_id)
                details.button(f"{invoice['vendor_name']} · {invoice['invoice_number']}", key=f"payment-invoice-{run_id}",
                               type="tertiary", on_click=open_workspace, args=("Run history", run_id))
                details.caption(f"Due {invoice['due'] or 'unknown'} · {invoice['terms'] or 'Terms unavailable'} · "
                                f"{invoice['bank_name'] or 'Approved bank account'} ••{invoice['bank_last4']}")
                if invoice["method"]:
                    details.caption(invoice["method"])
                amount.write(payments.money(invoice["gross_cents"]))
                if invoice["deadline"]:
                    amount.caption(f"{payments.money(payments.discount_on(invoice, pay_date))} savings · by {invoice['deadline']}")
        selection = [invoice for invoice in ready if invoice["run_id"] in selected]
        gross = sum(invoice["gross_cents"] for invoice in selection)
        discounts = sum(payments.discount_on(invoice, pay_date) for invoice in selection)
        if selection:
            st.markdown(f"**{len(selection)} selected · {payments.money(gross - discounts)} net**")
            st.caption(f"Gross {payments.money(gross)} · Discounts {payments.money(discounts)} · Pay date {pay_date}")
            st.caption("Requires CFO release." if gross > payments.CONTROLLER_LIMIT_CENTS else "Requires a separate Controller or CFO to release.")
        if st.button("Prepare simulated batch", type="primary", disabled=not selected):
            try:
                batch_id = payments.prepare(selected, pay_date, actor, vendors, today)
            except ValueError as error:
                st.error(str(error))
            else:
                st.session_state["payment-notice"] = f"Batch {batch_id} prepared. Switch to a separate approver to release it."
                st.rerun()

    if blocked:
        with st.expander(f"Approved invoices blocked from payment ({len(blocked)})"):
            for invoice in blocked:
                st.button(f"Open {invoice['invoice_number'] or invoice['run_id']}", key=f"payment-blocked-{invoice['run_id']}",
                          on_click=open_workspace, args=("Run history", invoice["run_id"]))
                st.caption(invoice["reason"])

    with st.expander("Try fictional payment samples", expanded=not ready):
        st.caption("Process three fictional PDFs through Local / OCR and policy checks. Eligible approvals enter Ready to pay.")
        if st.button("Process payment samples", icon=":material/description:"):
            results = []
            for filename in FILES:
                try:
                    with st.spinner(f"Processing {filename}…"):
                        result = process_payment_sample(filename)
                    existing = database.get_run(result["run_id"])
                    results.append((filename, result["run_id"], existing["decision"].title()))
                except (OSError, ValueError) as error:
                    results.append((filename, None, str(error)))
            st.session_state["payment-sample-results"] = results
            st.rerun()
        for filename, run_id, outcome in st.session_state.get("payment-sample-results", []):
            if run_id:
                st.button(f"{filename} · {outcome}", key=f"payment-sample-{run_id}", type="tertiary",
                          on_click=open_workspace, args=("Run history", run_id))
            else:
                st.warning(f"{filename} · {outcome}")

    st.subheader("Payment batches")
    st.caption("Use a separate approver. Batches over USD 50,000 require the CFO.")
    if not batches:
        st.info("No batches yet. Select ready invoices to prepare a batch.")
    for batch, items in sorted(batches, key=lambda pair: pair[0]["batch_id"] != target_batch):
        focused = batch["batch_id"] == target_batch
        show_batch(batch, items, actor, vendors, today, open_workspace, date_changes.get(batch["batch_id"], []), focused)


def show_batch(batch, items, actor, vendors, today, open_workspace, date_changes, focused=False):
    batch_id = batch["batch_id"]
    status = batch["status"]
    gross = sum(item["gross_cents"] for item in items)
    projected_date = max(batch["pay_date"], today.isoformat()) if status in {"prepared", "scheduled"} else batch["pay_date"]
    discount = gross - batch_net(items, batch["settled_date"] or projected_date)
    with st.expander(f"{status.title()} · {batch_id} · {payments.money(gross - discount)} · {batch['pay_date']}",
                     expanded=focused or status in {"prepared", "scheduled"}):
        needs_rebuild = any(item["remittance_fingerprint"] is None for item in items)
        owner, _, _ = payment_handoff(dict(batch, gross_cents=gross, needs_rebuild=needs_rebuild), today) if status != "cancelled" else ("", set(), "")
        if owner:
            st.markdown(f"**{owner}**")
        st.caption(f"Gross {payments.money(gross)} · Discount {payments.money(discount)}")
        for action, actor_key, timestamp in (("Prepared", "prepared_by", "prepared_at"), ("Released", "released_by", "released_at"),
                                             ("Settled", "settled_by", "settled_at"), ("Cancelled", "cancelled_by", "cancelled_at")):
            if batch[actor_key]:
                st.write(f"{action} by {PROFILES[batch[actor_key]][0]} · {batch[timestamp]}")
        for change in date_changes:
            st.caption(f"{PROFILES[change['actor']][0]} moved pay date from {change['original_date']} to {change['new_date']} · {change['recorded_at']}")
        for item in items:
            st.button(f"{item['invoice_number']} · {item['vendor_name']} · {payments.money(item['gross_cents'])}",
                      key=f"batch-{batch_id}-{item['run_id']}", type="tertiary", on_click=open_workspace,
                      args=("Run history", item["run_id"]))
        allowed = payments.can_release(batch, items, actor)
        actions = []
        pay_date = date.fromisoformat(batch["pay_date"])
        if status == "prepared":
            if pay_date < today:
                st.warning("This pay date passed. The preparer can move it to another weekday before release.")
            elif not allowed:
                st.caption("Switch to the CFO for batches above USD 50,000, or to a different Controller or CFO for smaller batches.")
            if allowed and pay_date >= today and not needs_rebuild:
                actions.append(("Release simulated batch", "release"))
            if actor == batch["prepared_by"] and not needs_rebuild:
                proposed = st.date_input("Move pay date", value=max(today, pay_date), min_value=today, key=f"reschedule-date-{batch_id}")
                if st.button("Save new pay date", key=f"reschedule-{batch_id}", disabled=proposed == pay_date):
                    try:
                        payments.change_batch(batch_id, "reschedule", actor, vendors, today, new_date=proposed)
                    except ValueError as error:
                        st.error(str(error))
                    else:
                        st.session_state["payment-notice"] = f"Batch {batch_id} rescheduled to {proposed}."
                        st.rerun()
            if actor == batch["prepared_by"] or allowed:
                actions.append(("Cancel batch", "cancel"))
        if status == "scheduled" and allowed:
            if today >= pay_date and today.weekday() < 5 and not needs_rebuild:
                actions.append(("Record simulated settlement", "settle"))
            elif not needs_rebuild:
                st.caption("Settlement becomes available on or after the scheduled pay date on a weekday.")
            actions.append(("Cancel batch", "cancel"))
        for label, action in actions:
            if st.button(label, key=f"{action}-{batch_id}"):
                try:
                    payments.change_batch(batch_id, action, actor, vendors, today)
                except ValueError as error:
                    st.error(str(error))
                else:
                    st.session_state["payment-notice"] = f"{label} completed for batch {batch_id}."
                    st.rerun()
