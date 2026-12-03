from collections import Counter
from html import escape
import json
from urllib.parse import urlsplit

import streamlit as st

import database
import payments
from pipeline import po_snapshot
from rules import _line_baseline_is_reconciled, _normalize, _number


def show_records(vendors, orders, lines, open_workspace, show_evidence, profile):
    by_vendor = {row["vendor_id"]: row for row in vendors}
    with database.connect() as conn:
        vendor_runs = Counter()
        for row in conn.execute("SELECT vendor,count(*) AS n FROM runs WHERE vendor IS NOT NULL GROUP BY vendor"):
            vendor_runs[_normalize(row["vendor"])] += row["n"]
        ledger = list(payments.approved_rows(conn))
        paid = {item["run_id"]: batch for batch, rows in payments.batches(conn) if batch["status"] != "cancelled" for item in rows}
    open_counts = Counter(row["vendor_id"] for row in orders if row["status"].casefold() == "open")
    linked_run = st.session_state.pop("records_target", None)
    linked_return = st.session_state.pop("records_return", "Run history")
    target = st.session_state.pop("desk-register-target", None)
    if linked_run or target:
        st.session_state.update({"records-search": "", "records-status": "All", "records-vendor": None, "records-order": None})
    if linked_run:
        row = database.get_run(linked_run)
        if row:
            extracted = json.loads(row["extracted_json"])
            number = (extracted.get("po_number") or {}).get("value") or ""
            order = next((po for po in orders if po["po_number"].casefold() == number.casefold()), None)
            if order:
                st.session_state["records-order"] = order["po_number"]
            elif number:
                st.warning(f"{number} is absent from the PO register.")
            st.session_state["records-back"] = linked_return, linked_run
    elif target:
        st.session_state["records-vendor"], st.session_state["records-order"] = target
        st.session_state.pop("records-back", None)
    if back := st.session_state.get("records-back"):
        def return_to_case():
            st.session_state.pop("review-repair-open", None)
            open_workspace(*back)

        st.button(f"Back to {'reviewer actions' if back[0] == 'Review queue' else 'invoice record'}", type="primary",
                  icon=":material/arrow_back:", on_click=return_to_case)
    if profile == "controller":
        st.button("Edit vendor and receiving records", icon=":material/edit_note:", on_click=open_workspace,
                  args=("Setup & policy", back[1]) if back else ("Setup & policy",))

    totals = st.columns(3)
    for col, label, count in zip(totals, ("Vendors", "Open purchase orders", "Approved invoices"),
                                  (len(vendors), sum(open_counts.values()), len(ledger))):
        col.metric(label, count)

    st.subheader("Vendor register")
    left, right = st.columns([2, 1])
    needle = left.text_input("Search vendors", placeholder="Name, vendor ID, or category", key="records-search").strip().casefold()
    status = right.selectbox("Status", ["All", *sorted({row["vendor_status"] for row in vendors})], key="records-status")
    matching = [row for row in vendors if (status == "All" or row["vendor_status"] == status) and needle in
                " ".join(row.get(key, "") for key in ("legal_name", "vendor_id", "service_category", "dba_name")).casefold()]
    if matching:
        page_no = st.selectbox("Vendor page", list(range(1, (len(matching) - 1) // 6 + 2)), key="records-page")
        cards = matching[(page_no - 1) * 6:page_no * 6]
        for start in range(0, len(cards), 3):
            for column, row in zip(st.columns(3), cards[start:start + 3]):
                with column.container(border=True):
                    label = row["vendor_status"].replace("_", " ").title()
                    kind = "approve" if row["approved"] == "true" and label == "Active" else "review"
                    st.html(f'<span class="recent-badge recent-{kind}">{escape(label)}</span>')
                    st.markdown(f"**{row['legal_name']}**")
                    st.caption(f"{row['vendor_id']} · {row.get('service_category') or 'Uncategorized'} · {row.get('payment_terms') or 'Terms unavailable'}")
                    st.write(f"{row.get('bank_name') or 'Bank unavailable'} · ••{row.get('bank_account_last4') or '—'}")
                    try:
                        domain = urlsplit(row.get("website") or "").hostname
                    except ValueError:
                        domain = None
                    st.caption(f"{domain or 'Domain unavailable'} · {row.get('phone') or 'Callback unavailable'}")
                    count = sum(vendor_runs[key] for key in {_normalize(row['legal_name']), _normalize(row.get('dba_name'))} - {''})
                    st.caption(f"{open_counts[row['vendor_id']]} open POs · {count} invoice runs")
                    st.button("View profile", key=f"record-vendor-{row['vendor_id']}", icon=":material/arrow_forward:",
                              on_click=st.session_state.__setitem__, args=("records-vendor", row["vendor_id"]))
    else:
        st.info("No vendor matches the selected filters.")
    selected_vendor = st.selectbox("Inspect vendor profile", [None, *by_vendor], key="records-vendor",
                                  format_func=lambda item: by_vendor[item]["legal_name"] if item else "Select a vendor")
    if selected_vendor:
        with st.expander(f"{by_vendor[selected_vendor]['legal_name']} · vendor profile", expanded=True):
            show_evidence(by_vendor[selected_vendor])

    st.subheader("Purchase orders and receipts")
    available = {row["po_number"]: row for row in orders if not selected_vendor or row["vendor_id"] == selected_vendor}
    if st.session_state.get("records-order") not in available:
        st.session_state["records-order"] = None
    selected_order = st.selectbox("Inspect PO and receiving", [None, *available], key="records-order",
                                  format_func=lambda item: f"{item} · {available[item]['description']}" if item else "Select a purchase order")
    if selected_order:
        po = available[selected_order]
        selected_lines = [line for line in lines if line["po_number"] == selected_order]
        posted, holds, unresolved = po_snapshot(po, by_vendor.get(po["vendor_id"]), selected_lines)
        value = _number(po["amount"]) or 0
        opening_amount = _number(po.get("amount_invoiced")) or 0
        billed = opening_amount + sum(entry["amount"] for entry in posted)
        opening_unknown = opening_amount > 0 and not _line_baseline_is_reconciled(selected_order, po, selected_lines)
        reserved = sum(entry["amount"] for entry in holds)
        for col, title, amount in zip(st.columns(4), ("PO value", "Billed", "Reserved for review", "Available"),
                                     (value, billed, reserved, value - billed - reserved)):
            col.metric(title, f"{po['currency']} {amount:,.2f}")
        st.caption(f"{po['status'].title()} · Buyer {po.get('buyer_contact') or po.get('requester') or 'unavailable'} · {len(unresolved)} unresolved holds")
        rows = []
        for line in selected_lines:
            key = line["item_code"].strip().casefold(), line.get("line_number")
            ordered = _number(line.get("quantity_ordered"))
            received = _number(line.get("quantity_received"))
            opening = None if opening_unknown else (_number(line.get("quantity_invoiced_before_app")) or 0)
            billed_units = (opening or 0) + sum(entry["quantities"].get(key, 0) for entry in posted)
            held_units = sum(entry["quantities"].get(key, 0) for entry in holds)
            rows.append({"SKU": line["item_code"], "Item": line["description"], "Ordered": ordered, "Received": received,
                         "Billed": billed_units if opening is not None else None, "Held": held_units,
                         "Received available": received - billed_units - held_units if received is not None and opening is not None else None,
                         "Receipt": line.get("receipt_or_service_reference")})
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch")
        for hold in unresolved:
            st.caption(hold["reason"])

    st.subheader("Approved invoice ledger")
    st.caption("INVAI approvals and simulated payment status.")
    entries = []
    for row in reversed(ledger):
        if selected_vendor and _normalize(row["vendor"]) not in {_normalize(by_vendor[selected_vendor].get(key)) for key in ("legal_name", "dba_name")} - {""}:
            continue
        po_number = (json.loads(row["extracted_json"]).get("po_number") or {}).get("value")
        batch = paid.get(row["run_id"], {})
        entries.append({"Invoice": row["invoice_number"], "Vendor": row["vendor"], "PO": po_number,
                        "Invoice date": row["invoice_date"], "Total": row["total"],
                        "Status": f"Simulated {batch['status']}" if batch else "Approved", "Run ID": row["run_id"]})
    if entries:
        st.dataframe(entries, hide_index=True, width="stretch")
        run_id = st.selectbox("Open an approved invoice", [row["Run ID"] for row in entries], index=None,
                              format_func=lambda key: next(row["Invoice"] or key for row in entries if row["Run ID"] == key))
        if run_id:
            st.button("Open run details", on_click=open_workspace, args=("Run history", run_id))
    else:
        st.info("No approved invoices for this selection.")
