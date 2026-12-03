from collections import defaultdict
from decimal import InvalidOperation

import streamlit as st

import database
from extract import tax_mode
from payments import money, money_cents


ACCOUNTS = {
    "": "Unassigned",
    "6100": "Office supplies",
    "6200": "Software and technology",
    "6300": "Freight and logistics",
    "6400": "Facilities and services",
    "6500": "Other operating expense",
}


def show_accounting(saved, fields, rules, actor, view, pending_review):
    run_id = saved["run_id"]
    rows = fields.get("line_items") or []
    if not rows:
        return
    vendor_id = next((rule["evidence"].get("vendor_id") for rule in rules
                      if rule["rule"] == "vendor" and rule["status"] == "pass"), None)
    with database.connect() as conn:
        coding = dict(conn.execute("SELECT line_index,account FROM invoice_coding WHERE run_id=?", (run_id,)).fetchall())
        defaults = dict(conn.execute("SELECT item_code,account FROM coding_defaults WHERE vendor_id=?", (vendor_id,)).fetchall())
    with st.expander("GL coding & journal preview"):
        st.caption("Demo chart of accounts. Vendor defaults apply by item code. The journal is a preview.")
        with st.form(f"accounting-{view}-{run_id}"):
            choice = []
            for index, row in enumerate(rows):
                item = row.get("item_code", "").strip().upper()
                account = coding.get(index, defaults.get(item, ""))
                choice.append(st.selectbox(f"Line {index + 1} · {row['description']}", tuple(ACCOUNTS),
                                           index=tuple(ACCOUNTS).index(account),
                                           format_func=lambda key: f"{key} · {ACCOUNTS[key]}" if key else ACCOUNTS[key]))
            remember = st.checkbox("Remember these accounts for this supplier’s item codes", disabled=not vendor_id or actor == "clerk")
            save = st.form_submit_button("Save GL coding")
        if save:
            with database.connect(write=True) as conn:
                conn.executemany("INSERT OR REPLACE INTO invoice_coding VALUES (?,?,?)",
                                 [(run_id, index, code) for index, code in enumerate(choice)])
                if remember and vendor_id and actor != "clerk":
                    conn.executemany("INSERT OR REPLACE INTO coding_defaults VALUES (?,?,?)",
                                     [(vendor_id, row["item_code"].strip().upper(), code) for row, code in zip(rows, choice)
                                      if code and row.get("item_code", "").strip()])
        elif any(code != coding.get(index, defaults.get(rows[index]["item_code"].strip().upper(), ""))
                 for index, code in enumerate(choice)):
            st.caption("Save the coding to keep it with this invoice.")

        def value(name):
            return (fields.get(name) or {}).get("value")

        if not value("total") or not value("currency") or not all(choice):
            st.info("Assign every line and confirm the invoice total and currency to preview the journal.")
            return
        approved = saved["reviewer_action"] == "Approved by reviewer" or (
            saved["decision"] == "approve" and not saved["reviewer_action"] and not pending_review)
        debits = defaultdict(int)
        try:
            for row, account in zip(rows, choice):
                debits[f"{account} · {ACCOUNTS[account]}"] += money_cents(row["amount"])
            treatment = tax_mode(value("tax_treatment"))
            if treatment == "unclear":
                st.warning("Confirm the invoice’s tax treatment before preparing the journal.")
                return
            if treatment != "included":
                debits["6950 · Tax"] += money_cents(value("tax") or 0)
            debits["6300 · Freight and logistics"] += money_cents(value("shipping") or 0)
            debits["6500 · Other operating expense"] += money_cents(value("other_charges") or 0)
            total = money_cents(value("total"))
        except (InvalidOperation, ValueError, OverflowError):
            st.warning("An extracted amount is unusable for the journal preview.")
            return
        if total <= 0 or sum(debits.values()) != total or any(amount < 0 for amount in debits.values()):
            st.warning("The coded invoice does not reconcile to a positive payable amount. Review the extracted amounts.")
            return
        currency = value("currency")
        entries = [{"Account": name, "Debit": money(amount, currency), "Credit": ""} for name, amount in debits.items() if amount]
        entries.append({"Account": "2100 · Accounts payable", "Debit": "", "Credit": money(total, currency)})
        st.dataframe(entries, hide_index=True, width="stretch")
        st.caption("Balanced · approval recorded" if approved else "Balanced preview · invoice approval required before posting")
