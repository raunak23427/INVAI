from html import escape
from datetime import date, timedelta
from os import getenv

import streamlit as st

import database
import payments
from ui.payables_questions import questions


PROFILES = {
    "clerk": ("Avery Patel", "AP clerk", "avery.patel@invai.example",
              ("Process invoice PDFs and inspect previous runs.",
               "Decide low-risk exceptions up to USD 10,000 and escalate the rest to the Controller.",
               "Prepare simulated payment batches for a separate approver.")),
    "controller": ("Mira Santos", "Controller", "mira.santos@invai.example",
                   ("Record reviewer approvals and rejections.",
                    "Record vendor callbacks for bank-change reviews.",
                    "Maintain vendors, purchase orders, receipts, and decision policy.",
                    "Release a colleague’s simulated batch up to USD 50,000.")),
    "cfo": ("Noah Reed", "CFO", "noah.reed@invai.example",
            ("Record reviewer approvals and rejections.",
             "Record vendor callbacks for bank-change reviews.",
             "Release a colleague’s simulated payment batch at any amount.",
             "Inspect vendor records and purchase orders.")),
}

HELP = {
    "Why was an invoice sent to Review?": "Open its run and expand the flagged checks. The decision trace shows the policy reason and available source evidence.",
    "What if Groq is unavailable?": "Choose Local / OCR in the invoice workspace. It reads PDF text and uses Tesseract for scans.",
    "How do I try a clean invoice and an exception?": "Open Guided demo. Each scenario has an isolated history, so you can repeat it without changing the main queue.",
    "How do I find older work?": "Search by invoice number, filename, vendor, PO number, or run ID. Select a result to open it directly.",
    "Who can release a payment batch?": "A Controller or CFO can release a batch prepared by a different account. Above USD 50,000 the CFO must release it. All payments are simulated.",
    "How do I clear a withdrawn bank-change request?": "The assigned Controller or CFO can record a callback using the vendor master phone number. Save the confirmation that the existing account stays in use, then check the remaining invoice holds.",
}


def select_profile(profile):
    st.session_state["desk_profile"] = profile
    if not profile:
        st.session_state["workspace_page"] = "Home"


def profile_picker():
    st.title("Choose a demo account")
    st.caption("These fictional accounts share one demo workspace. No password is required.")
    for column, (profile, (name, role, email, _)) in zip(st.columns(3), PROFILES.items()):
        with column.container(border=True):
            st.subheader(name)
            st.caption(email)
            st.button(f"Continue as {role}", on_click=select_profile, args=(profile,), width="stretch")


def search_workspace(open_workspace, vendors, orders):
    with st.popover("Search workspace", icon=":material/search:", width="stretch"):
        query = st.text_input("Search invoices, vendors, and POs", placeholder="Invoice number, supplier, or PO", key="desk-search").strip()
        if not query:
            return
        needle = query.casefold()
        runs = database.search_runs(query)
        matched_vendors = [vendor for vendor in vendors if needle in
                           f"{vendor['legal_name']} {vendor['vendor_id']} {vendor.get('dba_name', '')}".casefold()][:4]
        matched_orders = [order for order in orders if needle in
                          f"{order['po_number']} {order['description']}".casefold()][:4]
        if not (runs or matched_vendors or matched_orders):
            st.caption("No matching invoices, vendors, or purchase orders.")
        for row in runs:
            st.button(f"{row['invoice_number'] or row['filename']} · {row['vendor'] or 'Unknown vendor'}",
                      key=f"desk-search-run-{row['run_id']}", on_click=open_workspace,
                      args=("Run history", row["run_id"]), icon=":material/description:")
        for vendor in matched_vendors:
            st.button(vendor["legal_name"], key=f"desk-search-vendor-{vendor['vendor_id']}",
                      on_click=open_workspace, args=("Vendors & POs",), kwargs={"vendor": vendor["vendor_id"]},
                      icon=":material/apartment:")
        for order in matched_orders:
            st.button(f"{order['po_number']} · {order['description']}", key=f"desk-search-po-{order['po_number']}",
                      on_click=open_workspace, args=("Vendors & POs",), kwargs={"order": order["po_number"]},
                      icon=":material/shopping_cart:")


def toolbar(profile, pending, open_workspace, vendors, orders):
    name, role, email, permissions = PROFILES[profile]
    with st.container(key="desk-toolbar"):
        search, mode, alerts, help_panel, account = st.columns([2.6, 1.15, 1.15, 1, 1.65], vertical_alignment="center", gap="small")
        with search:
            search_workspace(open_workspace, vendors, orders)
        mode.html('<span class="desk-mode">' + ("Groq key configured" if getenv("GROQ_API_KEY", "").strip() else "Local / OCR") + '</span>')
        with alerts.popover(f"Review ({len(pending)})", icon=":material/notifications:", width="stretch"):
            if not pending:
                st.caption("No invoices are waiting for review.")
            for row in pending[:5]:
                st.button(row["invoice_number"] or row["filename"], key=f"desk-alert-{row['run_id']}",
                          on_click=open_workspace, args=("Review queue", row["run_id"]))
            if pending:
                st.button("Open review queue", key="desk-alert-all", on_click=open_workspace, args=("Review queue",))
        with help_panel.popover("Ask INVAI", icon=":material/help:", width="stretch"):
            payables, guide = st.tabs(("Payables", "Workflow help"))
            with payables:
                questions(pending, vendors)
            with guide:
                question = st.selectbox("Choose a question", list(HELP), key="desk-help-question")
                st.write(HELP[question])
        with account.popover(name, icon=":material/account_circle:", width="stretch"):
            st.markdown(f"**{name}**")
            st.caption(f"{role} · {email}")
            st.markdown("**What you can do**")
            st.markdown("\n".join(f"- {permission}" for permission in permissions))
            st.markdown("**Switch demo account**")
            for other, (other_name, other_role, _, _) in PROFILES.items():
                if other != profile:
                    st.button(f"{other_name} · {other_role}", key=f"switch-{other}", width="stretch",
                              on_click=select_profile, args=(other,))
            st.caption("Demo accounts share this workspace.")
            st.button("Sign out", on_click=select_profile, args=(None,), type="tertiary")


def home(profile, pending, open_workspace, open_upload, show_recent_activity, vendors):
    name, role, _, _ = PROFILES[profile]
    count = len(pending)
    status = f"{count} invoice{'s' if count != 1 else ''} waiting for review" if count else "Your review queue is clear"
    with st.container(key="desk-hero"):
        st.html(f'<div class="desk-hero-copy"><div class="workspace-note">Your invoice desk.</div>'
                f'<h1>Welcome, {escape(name.split()[0])}.</h1>'
                f'<p>{escape(status)} <span>{escape(role)}</span></p></div>')
        primary, secondary, _ = st.columns([1.25, 1, 2], gap="small")
        primary.button("Upload a PDF", key="home-upload", type="primary", icon=":material/upload_file:",
                       on_click=open_upload, width="stretch")
        secondary.button("Guided demo", icon=":material/play_circle:", on_click=open_workspace,
                         args=("Guided demo",), key="home-demo", width="stretch")

    st.subheader("Workspace shortcuts")
    shortcuts = [("Review queue", "fact_check", "Inspect invoices flagged by the policy."),
                 ("Payments", "payments", "Prepare or release simulated payment batches."),
                 ("Run history", "history", "Reopen decisions and their source evidence."),
                 ("Vendors & POs", "apartment", "Look up vendors and purchase orders.")]
    with st.container(key="desk-shortcuts"):
        for column, (destination, icon, description) in zip(st.columns(len(shortcuts)), shortcuts):
            with column.container(border=True):
                st.button(destination, key=f"home-{icon}", icon=f":material/{icon}:",
                          on_click=open_workspace, args=(destination,), type="tertiary", width="stretch")
                st.caption(description)

    with database.connect() as conn:
        ready, blocked = payments.payment_queue(conn, {row["vendor_id"]: row for row in vendors})
        batches = payments.batches(conn)
    today = date.today()
    next_pay_date = next(today + timedelta(days=offset) for offset in range(3)
                         if (today + timedelta(days=offset)).weekday() < 5)
    savings = sum(payments.discount_on(row, next_pay_date) for row in ready)
    scheduled = sum(batch["status"] == "scheduled" for batch, _ in batches)
    with st.container(border=True, key="desk-overview"):
        st.subheader("Payables overview")
        review, eligible, discounts, schedule = st.columns(4)
        review.metric("Open review cases", sum(row["review_status"] == "open" for row in pending))
        eligible.metric("Ready to pay", payments.money(sum(row["gross_cents"] for row in ready)))
        discounts.metric("Discounts on next pay day", payments.money(savings))
        schedule.metric("Scheduled batches", scheduled)
        st.caption(f"{next_pay_date:%a, %b %d} · {len(ready)} ready · {len(blocked)} approved invoices blocked from payment")
        st.button("Open payments overview", type="secondary", icon=":material/arrow_forward:",
                  on_click=open_workspace, args=("Payments",))
    with st.container(key="desk-activity", border=True):
        show_recent_activity()
