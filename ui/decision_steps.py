from html import escape
import json

import streamlit as st


STEPS = (
    ("Intake", ("File validation",), {"blank_invoice", "document_readability"}),
    ("Extraction", ("Text extraction", "Field extraction"), {"extraction_evidence"}),
    ("Document checks", ("Evidence validation",), {"completeness", "arithmetic", "invoice_total_selection", "line_items", "currency", "credit_note"}),
    ("Vendor & bank", (), {"vendor", "bank", "urgent_bank_change"}),
    ("Duplicate screen", (), {"duplicate", "possible_duplicate"}),
    ("PO & receipts", (), {"purchase_order", "po_balance", "po_line_match", "po_reference_conflict"}),
    ("Decision", ("Recommendation",), set()),
)


def show_steps(row):
    checks = json.loads(row["rules_json"])
    events = json.loads(row.get("stage_events") or "[]")
    reviewer = row.get("reviewer_action")
    outcomes = {"pass": ("✓", "Passed"), "review": ("!", "Needs review"), "reject": ("×", "Rejected"), "skip": ("–", "No result")}
    parts = []
    for label, stages, rule_names in STEPS:
        completed = [event for event in events if event["stage"] in stages and event["state"] == "complete"]
        statuses = {check["status"] for check in checks if check["rule"] in rule_names}
        status = next((value for value in ("reject", "review", "pass") if value in statuses), "pass" if completed else "skip")
        if label == "Decision":
            status = {"approve": "pass", "review": "review", "reject": "reject"}[row["decision"]]
            if reviewer:
                status = "pass" if reviewer == "Approved by reviewer" else "reject"
        times = [event["elapsed_ms"] for event in completed if event.get("elapsed_ms") is not None]
        elapsed = sum(times)
        timing = f" · {elapsed / 1000:.1f} s" if elapsed >= 1000 else f" · {elapsed:.0f} ms" if times else ""
        icon, caption = outcomes[status]
        parts.append(f'<li class="invai-step invai-step-{status}"><span aria-hidden="true">{icon}</span>'
                     f'<strong>{escape(label)}</strong><small>{caption}{timing}</small></li>')
    st.html('<ol class="invai-steps" aria-label="Invoice decision timeline">' + ''.join(parts) + '</ol>')
