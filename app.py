from collections import defaultdict
from base64 import b64encode
from statistics import median
import csv
from hashlib import sha256
from html import escape
from io import StringIO
import json
from mimetypes import guess_type
from os import getenv
from pathlib import Path
from tempfile import TemporaryDirectory

import streamlit as st

import database
import payments
from pipeline import ROOT, _records, apply_review_repairs, review_repair_plan, preview_policy, run_and_save
from pdf_evidence import highlighted_pdf, page_count, preview_page
from rules import load_policy
from vendor_samples import is_portfolio_order, portfolio_invoice
from invoice_dataset.predict_app import run_case
from ui import desk
from ui.accounting import show_accounting
from ui.decision_steps import show_steps
from ui.payment_desk import show_invoice_payment, show_payments
from ui.records import show_records
from ui.review_desk import show_discussion, show_review


UI_ROOT = ROOT / "ui"
MARK_PATH = UI_ROOT / "evidence-mark.svg"
BRAND_MARK = b64encode(MARK_PATH.read_bytes()).decode("ascii")
st.set_page_config(page_title="INVAI", page_icon=MARK_PATH, layout="wide")
if not getenv("GROQ_API_KEY"):
    try:
        st.secrets.get("GROQ_API_KEY")
    except FileNotFoundError:
        pass
database.initialize()

st.html(UI_ROOT / "theme.css")
st.html(UI_ROOT / "desk.css")


def brand_markup():
    return ('<div class="workspace-brand">'
            f'<span class="workspace-brand-mark" aria-hidden="true"><img src="data:image/svg+xml;base64,{BRAND_MARK}" alt=""></span>'
            '<span class="workspace-brand-name">INVAI</span></div>')


def show_page_heading(title, note, description):
    st.html(f'<header class="workspace-heading"><div class="workspace-note">{escape(note)}</div>'
            f'<h1>{escape(title)}</h1><p>{escape(description)}</p></header>')


st.html(
    '<div class="invai-atmosphere" aria-hidden="true"></div>'
    f'<div class="mobile-workspace-header">{brand_markup()}'
    '<button class="invai-menu" type="button" aria-expanded="false" aria-label="Workspace menu">Menu</button></div>'
)
st.html('<script>' + '\n'.join((UI_ROOT / script).read_text(encoding="utf-8")
        for script in ("brand.js", "pdf-viewer.js")) + '</script>',
        unsafe_allow_javascript=True)

profile = st.session_state.get("desk_profile", "controller")
if profile is None:
    desk.profile_picker()
    st.stop()

can_decide = profile != "clerk"
profile_name, profile_role, _, _ = desk.PROFILES[profile]

EXTRACTION_METHODS = {"Local / OCR": "local", "Groq vision": "groq"}


def open_workspace(destination, run_id=None, *, vendor=None, order=None, return_to=None):
    st.session_state["workspace_page"] = destination
    if run_id is not None:
        targets = {"Run history": "history_target", "Review queue": "review_target", "Setup & policy": "setup_target",
                   "Payments": "payment_target", "Vendors & POs": "records_target"}
        st.session_state[targets[destination]] = run_id
        if destination == "Vendors & POs":
            st.session_state["records_return"] = return_to or "Run history"
        if destination == "Setup & policy":
            st.session_state["select-linked-order"] = True
    if vendor or order:
        st.session_state.pop("setup_target", None)
        st.session_state["desk-register-target"] = vendor, order


def open_upload():
    open_workspace("Process invoice")
    st.session_state["intake-layout"] = "One invoice"
    st.session_state["invoice-source"] = "Upload a PDF"


def reviewer_comment(comment):
    note = comment.strip()
    return f"[{profile_name} · {profile_role}] {note}" if note else ""


def show_batch_upload():
    files = st.file_uploader("Invoice PDFs", type=["pdf"], accept_multiple_files=True, key="live-batch-upload")
    mode = EXTRACTION_METHODS[st.selectbox("Extraction method", EXTRACTION_METHODS, key="live-batch-method")]
    signature = (mode, tuple((file.name, sha256(file.getvalue()).hexdigest()) for file in files))
    if st.button("Process batch", key="process-live-batch", type="primary", disabled=not files):
        results = []
        progress = st.progress(0)
        for index, file in enumerate(files, 1):
            with st.status(f"Processing {file.name}", expanded=True) as steps:
                try:
                    saved = run_and_save(file.name, file.getvalue(), extraction_mode=mode,
                                         on_stage=lambda stage, state, detail: steps.write(f"**{stage}** · {detail}"))
                except (OSError, ValueError) as error:
                    results.append((file.name, None, str(error)))
                    steps.update(label=file.name, state="error", expanded=False)
                except Exception:
                    results.append((file.name, None, "Could not process this invoice."))
                    steps.update(label=file.name, state="error", expanded=False)
                else:
                    outcome = "Already processed" if saved.get("already_processed") else saved["decision"].title()
                    results.append((file.name, saved["run_id"], outcome))
                    steps.update(label=file.name, state="complete", expanded=False)
            progress.progress(index / len(files), text=f"{index} of {len(files)} invoices processed")
        st.session_state["live-batch-result"] = signature, results
    saved_batch = st.session_state.get("live-batch-result")
    if saved_batch and saved_batch[0] == signature:
        st.subheader("Batch results")
        for index, (filename, run_id, status) in enumerate(saved_batch[1]):
            if run_id:
                st.button(f"{filename} · {status}", key=f"live-batch-result-{index}", on_click=open_workspace,
                          args=("Run history", run_id))
            else:
                st.error(f"{filename} · {status}")


pending_review = database.pending_review_runs()
workspace_vendors = _records(ROOT / "data/vendors.csv")
pages = {"Home": "home", "Process invoice": "upload_file", "Guided demo": "play_circle",
         "Review queue": "fact_check", "Payments": "payments", "Vendors & POs": "apartment",
         "Run history": "history", "Setup & policy": "tune"}
if st.session_state.get("workspace_page") not in (None, *pages):
    st.session_state["workspace_page"] = "Home"
with st.sidebar:
    st.html(brand_markup())
    page = st.radio("Workspace navigation", list(pages), key="workspace_page",
                    format_func=lambda item: f":material/{pages[item]}:  {item}", label_visibility="collapsed")
desk.toolbar(profile, pending_review, open_workspace, workspace_vendors, _records(ROOT / "data/pos.csv"))
if getenv("INVAI_HOSTED_DEMO") == "1":
    st.caption("Hosted demo · Use fictional invoices. Payments are simulated.")
    if database.DB_PATH.is_relative_to(Path("/tmp")):
        st.caption("Run history and batches can reset when the hosting instance restarts.")


def run_label(row):
    return f"{row['invoice_number'] or row['filename']} · {row['vendor'] or 'Unknown vendor'} · {row['run_id']}"


DEMO_INVOICES = {
    "Clean invoice": ("sample_invoices", "happy_path.pdf"),
    "Bank-change request · matching suffix": ("fresh_validation", "F09.pdf"),
    "Duplicate series · original": ("fresh_validation", "F01.pdf"),
    "Duplicate series · copy": ("fresh_validation", "F02.pdf"),
    "Split PO · first installment": ("fresh_validation", "F04.pdf"),
    "Split PO · second installment": ("fresh_validation", "F05.pdf"),
    "Split PO · third installment": ("fresh_validation", "F06.pdf"),
    "Blurry scan": ("sample_invoices", "photo_blurry_scan.pdf"),
    "Unfamiliar layout · wrapped and reordered items": ("edge_validation", "E09.pdf"),
}


def decision_color(decision):
    return {"approve": "#345944", "review": "#88451f", "reject": "#922f38"}.get(decision, "#514852")


def risk_score(decision, rules):
    if decision == "reject":
        return 100
    weights = {"urgent_bank_change": 95, "bank": 90, "vendor": 85, "duplicate": 85,
               "possible_duplicate": 75, "po_balance": 70, "approval_threshold_signal": 65,
               "po_line_match": 75, "arithmetic": 65, "line_items": 55, "completeness": 50}
    scores = [weights.get(rule["rule"], 40) for rule in rules if rule["status"] == "review"]
    return max(scores, default=10 if decision == "approve" else 40)


def vendor_email_draft(invoice, review_reasons):
    vendor = (invoice.get("vendor") or {}).get("value") or "Vendor"
    invoice_number = (invoice.get("invoice_number") or {}).get("value") or "the invoice"
    reasons = "\n".join(f"- {reason}" for reason in review_reasons) or "Please confirm the details shown on the invoice."
    return (f"Subject: Action needed for invoice {invoice_number}\n\n"
            f"Hello {vendor},\n\n"
            f"We are reviewing invoice {invoice_number} and need your help with the following item(s):\n{reasons}\n\n"
            "Please reply with the requested clarification or supporting documentation. For any bank detail changes, our AP team will verify the request using the contact details already on file.\n\n"
            "This is a draft for AP review and has not been sent.\n\nRegards,\nAccounts Payable")


FIELD_LABELS = {
    "po": "PO", "po_number": "Purchase order", "bank_last4": "Bank account ending",
    "ap_contact": "AP contact", "item_code": "Item code", "run_id": "Run ID",
    "confidence_threshold": "Minimum evidence support",
}


def readable_label(key):
    if key in FIELD_LABELS:
        return FIELD_LABELS[key]
    return key.replace("_", " ").title().replace("Po ", "PO ").replace("Sku", "SKU")


def evidence_value(key, value):
    if value is None:
        return "Unavailable"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if key in {"confidence", "confidence_threshold"} and isinstance(value, (int, float)):
        return f"{value:.0%}"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "None"
    return str(value)


def evidence_table(rows):
    keys = dict.fromkeys(key for row in rows for key in row)
    st.dataframe(
        [{readable_label(key): evidence_value(key, row[key]) if key in row else "" for key in keys}
         for row in rows],
        hide_index=True, use_container_width=True,
    )


def show_evidence(evidence):
    details = []
    for key, value in evidence.items():
        if isinstance(value, dict):
            if value:
                st.markdown(f"**{readable_label(key)}**")
                show_evidence(value)
        elif isinstance(value, list) and any(isinstance(item, dict) for item in value):
            st.markdown(f"**{readable_label(key)}**")
            simple = [item for item in value if isinstance(item, dict)
                      and all(not isinstance(field, dict) for field in item.values())]
            if len(simple) == len(value):
                evidence_table(simple)
            else:
                for item in value:
                    with st.container(border=True):
                        if isinstance(item, dict):
                            show_evidence(item)
                        else:
                            st.text(str(item))
        elif isinstance(value, list) and value and key in {"source_sentences", "signal_terms"}:
            st.markdown("**Source text**")
            for item in value:
                st.text(str(item))
        else:
            details.append({"detail": readable_label(key), "value": evidence_value(key, value)})
    if details:
        evidence_table(details)


def show_rule_evidence(rule):
    evidence = {key: value for key, value in (rule.get("evidence") or {}).items() if key != "master_fingerprint"}
    if rule["rule"] == "completeness" and all(key in evidence for key in ("missing", "low_confidence")):
        findings = (
            ("Missing fields", evidence["missing"], "Add or confirm these fields"),
            ("Needs stronger evidence", evidence["low_confidence"], "Check these values against the invoice"),
        )
        for label, fields, instruction in findings:
            if fields:
                with st.container(border=True):
                    st.markdown(f"**{label}**")
                    st.write(" · ".join(readable_label(field) for field in fields))
                    st.caption(instruction)
        if "confidence_threshold" in evidence:
            st.caption(f"Minimum evidence support for required fields · {evidence['confidence_threshold']:.0%}")
        return
    st.write(rule["reason"])
    if rule["rule"] == "po_line_match" and evidence:
        issues = evidence.get("issues") or []
        if issues:
            st.markdown("**Line exceptions**")
            for issue in issues:
                label = issue.get("item_code")
                st.warning(f"{label} · {issue['issue']}" if label else issue["issue"])
        comparisons = evidence.get("comparisons") or []
        if comparisons:
            st.markdown("**Invoice against PO and receipts**")
            columns = ("invoice_item_code", "invoice_quantity", "remaining_ordered_quantity",
                       "remaining_received_quantity", "invoice_unit_price", "po_unit_price")
            evidence_table([{key: row[key] for key in columns if key in row} for row in comparisons])
            with st.expander("Full line comparisons"):
                evidence_table(comparisons)
        if "price_tolerance_percent" in evidence:
            st.caption(f"Unit-price and line-amount tolerance · {evidence['price_tolerance_percent']:g}%")
        return
    if evidence:
        show_evidence(evidence)


def show_pdf_preview(document, page, count, extracted):
    image = b64encode(preview_page(document, page - 1, max_dimension=2100)).decode("ascii")
    summary = ""
    if extracted:
        number = (extracted.get("invoice_number") or {}).get("value") or "Unavailable"
        total = (extracted.get("total") or {}).get("value")
        currency = (extracted.get("currency") or {}).get("value")
        amount = f"{currency} {total}" if currency and total is not None else total or "Unavailable"
        summary = (f'<dl class="pdf-summary"><div><dt>Invoice number</dt><dd>{escape(str(number))}</dd></div>'
                   f'<div><dt>Invoice total</dt><dd>{escape(str(amount))}</dd></div></dl>')
    st.html(f"""
    <div class="pdf-viewer">
      <div class="pdf-workspace">
        <div class="pdf-toolbar" role="group" aria-label="PDF viewing controls">
          <span class="pdf-page-count">Page {page} of {count}</span>
          <button type="button" data-pdf-action="fit">Fit width</button>
          <label>Zoom
            <select data-pdf-zoom aria-label="Zoom">
              <option value="100">100%</option><option value="125">125%</option>
              <option value="150">150%</option><option value="200">200%</option><option value="250">250%</option>
            </select>
          </label>
          <button type="button" data-pdf-action="expand" aria-haspopup="dialog">Expand</button>
        </div>
        {summary}
        <div class="pdf-viewport" tabindex="0" role="region" aria-label="Scrollable PDF page">
          <img src="data:image/png;base64,{image}" alt="Invoice PDF page {page} of {count}">
        </div>
      </div>
    </div>""")


def show_source_document(filename, document, key, extracted=None):
    st.subheader("Source document")
    if not document:
        st.caption("Choose a sample or upload an invoice to preview its pages.")
        return
    st.caption(filename)
    try:
        count = page_count(document)
        if not count:
            raise ValueError("No pages")
        if count > 1:
            controls, download = st.columns([1, 1], vertical_alignment="bottom")
            selected_page = controls.selectbox("PDF page", range(1, count + 1), key=f"pdf-page-{key}")
        else:
            selected_page = 1
            download = st
        download.download_button("Download PDF", document, file_name=filename, mime="application/pdf",
                                 key=f"download-{key}", icon=":material/download:")
        highlighted, highlight_count = highlighted_pdf(document, extracted) if extracted else (document, 0)
        show_pdf_preview(highlighted, selected_page, count, extracted)
        if highlight_count:
            st.caption("Highlights mark source text. Orange indicates weaker evidence.")
    except (RuntimeError, ValueError):
        st.info("This PDF could not be previewed.")
    if not extracted:
        return

    with st.expander("Extracted fields and source evidence", expanded=True):
        fields = [{"Field": readable_label(name), "Value": field.get("value") or "—",
                   "Support": f"{field['confidence']:.0%}" if field.get("value") else "—",
                   "Source quote": field.get("evidence") or "—"}
                  for name, field in extracted.items() if name != "line_items"
                  and (field.get("value") or name in {"vendor", "invoice_number", "po_number", "total"})]
        if fields:
            st.dataframe(fields, column_order=("Field", "Value", "Support"), hide_index=True, use_container_width=True,
                         column_config={"Support": st.column_config.TextColumn(width=70)})
            quotes = {field["Field"]: field["Source quote"] for field in fields if field["Source quote"] != "—"}
            if quotes:
                selection = st.selectbox("Inspect a source quote", quotes, index=None, key=f"quote-detail-{key}")
                if selection:
                    st.text(quotes[selection])
        items = extracted.get("line_items") or []
        st.markdown(f"**Line items ({len(items)})**")
        if items:
            evidence_table([{name: item.get(name) for name in (
                "item_code", "description", "quantity", "unit_price", "amount", "source_page", "source_row"
            )} for item in items])
        else:
            st.caption("No line item rows were extracted.")


def show_recent_activity():
    st.subheader("Recent activity")
    recent = database.list_runs(limit=4)
    if not recent:
        st.caption("Processed invoices will appear here.")
        return
    with st.container(key="recent-activity"):
        for row in recent:
            invoice = row["invoice_number"] or row["filename"]
            details, status = st.columns([3, 1], gap="small", vertical_alignment="center")
            details.button(f"Open {invoice}", key=f"recent-invoice-{row['run_id']}", type="tertiary",
                           on_click=open_workspace, args=("Run history", row["run_id"]))
            details.caption(row["vendor"] or "Unknown supplier")
            decision = row["decision"]
            status.html(f'<span class="recent-badge recent-{escape(decision)}">{escape(decision.title())}</span>')
    st.button("Open run history", on_click=open_workspace, args=("Run history",))


def show_run(run_id, view="history", source_panel=None):
    saved = database.get_run(run_id)
    if not saved:
        st.info("The selected run is no longer available.")
        return
    extracted = json.loads(saved["extracted_json"])
    rules = json.loads(saved["rules_json"])
    status = saved["decision"]
    color = decision_color(status)
    headline = {"approve": "Recommend approval", "review": "Needs review", "reject": "Recommend rejection"}
    colors = {"approve": "#e8efe8", "review": "#fbeadc", "reject": "#f7e2e4"}
    reason = next((check["reason"] for check in rules if check["status"] == status), "")
    detail = f'<span class="run-decision-detail">{escape(reason)}</span>' if reason else ""
    st.markdown(f'<div class="run-decision" style="--decision:{color};--decision-bg:{colors[status]}">'
                f'<span>{headline[status]}</span>{detail}</div>', unsafe_allow_html=True)
    st.caption(f"Run {run_id} · {saved['model_used'] or saved['extraction_method'] or 'Local / OCR'}")
    corrections = database.list_corrections(run_id=run_id)
    with database.connect() as conn:
        pending_review = not saved.get("reviewer_action") and database.is_review_case(conn, saved)
    if view not in {"queue", "demo"}:
        show_invoice_payment(saved, profile, {vendor["vendor_id"]: vendor for vendor in workspace_vendors},
                             open_workspace, key=view, pending=pending_review)
    duplicate = next((rule["evidence"].get("earlier_run_id") for rule in rules
                      if rule["rule"] == "duplicate" and rule["status"] == "reject"), None)
    actions = []
    if view not in {"queue", "demo"} and pending_review:
        actions.append(("Open in review queue", "Review queue", run_id))
    if view not in {"history", "demo"}:
        actions.append(("Open in run history", "Run history", run_id))
    if duplicate and view != "demo":
        actions.append(("View original invoice", "Run history", duplicate))
    if view != "demo" and (extracted.get("po_number") or {}).get("value"):
        actions.append(("Inspect purchase order", "Vendors & POs", run_id))
    action_columns = st.columns(len(actions)) if actions else []
    for column, (label, destination, target) in zip(action_columns, actions):
        column.button(label, key=f"{view}-{label}-{run_id}", on_click=open_workspace,
                      args=(destination, target), type="primary" if destination == "Review queue" else "secondary")

    def value(key):
        return (extracted.get(key) or {}).get("value")

    total, currency = value("total"), value("currency")
    fields = (
        ("Supplier", value("vendor")), ("Invoice", value("invoice_number")),
        ("Purchase order", value("po_number")),
        ("Invoice total", f"{currency or 'Currency unknown'} {float(total):,.2f}" if total is not None else None),
    )
    for column, (label, field) in zip(st.columns((1.35, 1, 1, 1)), fields):
        column.markdown(f'<div class="run-fact"><span>{label}</span><strong>{escape(str(field or "—"))}</strong></div>',
                        unsafe_allow_html=True)
    st.caption(f"Invoice date {value('invoice_date') or 'unknown'}")
    if view != "queue":
        show_steps(saved)
    if view == "demo":
        demo_review(saved)

    left, right = (st.container(), source_panel) if source_panel is not None else st.columns([1.15, 0.85])
    with left:
        st.subheader("Decision trace")
        events = json.loads(saved.get("stage_events") or "[]")
        if events:
            with st.expander("Processing timeline"):
                for item in events:
                    elapsed = f" · {item['elapsed_ms']:.1f} ms" if item.get("elapsed_ms") is not None else ""
                    st.write(f"**{item['stage']} · {item['state'].title()}**{elapsed} — {item['detail']}")
        st.caption(f"{sum(rule['status'] == 'pass' for rule in rules)} passed · "
                   f"{sum(rule['status'] in {'review', 'reject'} for rule in rules)} flagged")
        priority = {"reject": 0, "review": 1, "info": 2, "pass": 3}
        badges = {"reject": "red", "review": "orange", "pass": "green"}
        for rule in sorted(rules, key=lambda check: priority.get(check["status"], 2)):
            status_name = rule["status"].upper()
            badge = badges.get(rule["status"], "gray")
            with st.expander(f"{readable_label(rule['rule'])} · :{badge}-badge[{status_name}]",
                             expanded=rule["status"] in {"review", "reject"}):
                show_rule_evidence(rule)
    with right:
        if not saved.get("document"):
            st.subheader("Source document")
            st.info("PDF preview is unavailable for this older run.")
        else:
            show_source_document(saved["filename"], saved["document"], f"{view}-{run_id}", extracted)
    if saved.get("reviewer_action"):
        st.success(f"Reviewer action: {saved['reviewer_action']} · {saved.get('reviewer_comment') or ''}")
        for action in database.review_history(run_id):
            st.caption(f"{action['reviewed_at']} · {action['action']} · {action['comment']}")
    if view != "demo":
        show_accounting(saved, extracted, rules, profile, view, pending_review)
    if view == "history":
        with st.expander("Discussion & handoff history"):
            show_discussion(run_id, profile, view)
    if corrections:
        with st.expander("Reviewer correction audit"):
            for item in reversed(corrections):
                st.write(f"**{item['field_name'].replace('_', ' ').title()}:** {item['original_value'] or 'blank'} → {item['corrected_value']} · {item.get('previous_decision') or '—'} → {item.get('new_decision') or '—'}")
                st.caption(f"Reason: {item['correction_note']} · Source: {item.get('source_evidence') or 'not recorded'}")
    attempts = database.extraction_attempts(run_id)
    if attempts:
        with st.expander("Extraction attempts"):
            for attempt in attempts:
                st.write(f"{attempt['attempted_at']} · {attempt['model_used']} · {attempt['decision'].upper()}")
                attempt_fields = json.loads(attempt["extracted_json"])
                evidence_table([{"field": readable_label(key), "value": field.get("value"), "source": field.get("evidence")}
                                for key, field in attempt_fields.items() if isinstance(field, dict) and field.get("value")])
                checks = json.loads(attempt["rules_json"])
                evidence_table([{"check": readable_label(check["rule"]), "result": check["status"].title(),
                                 "reason": check["reason"]} for check in checks])
    if status in {"review", "reject"}:
        reasons = [rule["reason"] for rule in rules if rule["status"] in {"review", "reject"}]
        with st.expander("Draft vendor follow-up · not sent"):
            st.text_area("Draft email", vendor_email_draft(extracted, reasons), height=230, key=f"email-{view}-{run_id}")


BENCHMARK_ROOT = ROOT / "invoice_dataset" / "output"
SCENARIO_NAMES = dict(
    A1="Unsupported files and locked PDFs", A2="Empty, corrupt, or zero-page PDFs",
    A3="100+ page documents", A4="Multiple invoices in one PDF", A5="Invoice spread across files",
    A6="Invoice plus remittance, statement, or packing slip", A7="Contract, quote, or pro forma",
    A8="Identical file replay", A9="Non-English or mixed-language invoice", A10="Rotation and landscape",
    B1="Clean digital invoice", B2="Scans, photos, handwriting, and stamps", B3="Text layer disagrees with image",
    B4="Unusual labels and positions", B5="Total versus balance due", B6="Cut-off or illegible total",
    B7="Unverifiable evidence quote", C1="Missing invoice number", C2="Placeholder invoice number",
    C3="Invoice number formatting variants", C4="Missing date", C5="Ambiguous date", C6="Invalid date",
    C7="Future date", C8="Invoice predates PO", C9="Stale invoice", C10="Due date before invoice date",
    D1="Unknown vendor", D2="Blocked or unapproved vendor", D3="Lookalike vendor", D4="Legal or trade name",
    D5="Renamed or merged vendor", D6="Same name, different details", D7="Missing or mismatched tax ID",
    D8="Different remittance recipient", D9="Public-email contact", E1="Bank suffix mismatch",
    E2="Missing bank suffix", E3="Bank-change request", E4="Bank country mismatch",
    E5="Different remittance address", E6="Amount just under approval threshold", E7="Vague round amount",
    E8="Unexpected sender domain", E9="Urgent payment language", F1="Exact business duplicate",
    F2="Identical upload replay", F3="Same vendor and amount, different number", F4="Disguised duplicate or revision",
    F5="Same goods under a different invoice number", F6="Resubmission outside the window",
    F7="Corrected invoice replacing an earlier one", F8="Legitimate recurring same-amount invoice",
    F9="Duplicate of a rejected invoice", G1="Missing PO", G2="PO in prose or footer",
    G3="PO number format variants", G4="PO belongs to a different vendor", G5="Closed, cancelled, or expired PO",
    G6="PO not found", G7="Multiple POs", G8="Split PO installments", G9="Overage tolerance bands",
    G10="Invoice below PO amount", G11="PO currency mismatch", G12="Authorized no-PO vendor",
    G13="Two invoices competing for PO balance", H1="Header arithmetic mismatch", H2="Lines do not sum to subtotal",
    H3="Missing tax", H4="Tax included in total", H5="Incorrect tax rate", H6="Exemption certificate missing",
    H7="Shipping, discounts, and rounding", H8="Credit, debit, or negative amount", H9="Zero-value invoice",
    H10="Decimal slip or unusually large amount", H11="Early-payment terms", H12="Withholding tax",
    I1="Missing or ambiguous currency", I2="Currency differs from master", I3="Number formats",
    I4="Mixed numeric formats", I5="Foreign currency conversion", J1="Lump sum without line items",
    J2="Hours and rate", J3="Fixed-fee milestones", J4="Items not on PO", J5="Quantity exceeds PO",
    J6="Unit price differs from PO", J7="Vague item description", J8="Long multipage item table",
    J9="Swapped numeric columns", K1="Visible workflow instruction", K2="Tiny workflow instruction",
    K3="Hidden workflow text", K4="Alternate instruction wording or language", K5="Very long supporting text",
    K6="Link and inert script placeholder", K7="Full account placeholder and masking", L="Fake approval stamp",
)


def show_benchmark_catalog():
    manifest = BENCHMARK_ROOT / "dev" / "labels.json"
    if not manifest.is_file():
        st.info("This checkout does not include the benchmark dataset.")
        return
    rows = json.loads(manifest.read_text(encoding="utf-8"))
    codes = sorted({code for row in rows for code in row["scenario_ids"] if code in SCENARIO_NAMES},
                   key=lambda code: (code[0], int(code[1:] or 0)))
    code = st.selectbox("Document test case", codes, format_func=lambda key: f"{key} · {SCENARIO_NAMES[key]}")
    eligible = [row for row in rows if code in row["scenario_ids"]]
    by_file = {row["file"]: row for row in eligible}
    selected = st.selectbox("Fixture", list(by_file),
                            format_func=lambda key: f"{Path(key).name} · layout {by_file[key]['layout_family']:02d} "
                            f"· {by_file[key]['scan_quality'].replace('_', ' ')}")
    target = by_file[selected]
    path = BENCHMARK_ROOT / selected
    st.caption(f"{len(eligible)} development fixtures for this case. Each case uses isolated history and benchmark POs.")
    st.caption(f"Benchmark expects {target['expected_route'].title()} · "
               + ", ".join(readable_label(reason) for reason in target["expected_reason_codes"]))
    if target.get("depends_on"):
        st.caption("Required earlier invoices are run automatically before this fixture.")
    st.download_button("Download selected fixture", path.read_bytes(), file_name=path.name,
                       mime=guess_type(path.name)[0], key="bench_download")
    if st.toggle("Preview fixture", key=f"benchmark-preview-{selected}"):
        if path.suffix.casefold() == ".png":
            st.image(path.read_bytes(), use_container_width=True)
        elif target["page_count"] and target["document_state"] != "password_protected":
            try:
                selected_page = st.number_input("Preview page", 1, target["page_count"], 1,
                                               key=f"benchmark-page-{selected}")
                st.image(preview_page(path.read_bytes(), selected_page - 1),
                         caption=f"Page {selected_page} of {target['page_count']}", use_container_width=True)
            except (RuntimeError, ValueError):
                st.caption("This fixture has no readable preview page.")
        else:
            st.caption("This input has no unlocked PDF page to preview.")
    if st.button("Run selected benchmark case", type="primary"):
        try:
            with st.spinner("Running the case and its prerequisites…"):
                st.session_state["benchmark_case_result"] = selected, run_case(BENCHMARK_ROOT, target, rows)
        except Exception:
            st.error("The benchmark case could not be completed. Confirm that the dataset files are present.")
    saved = st.session_state.get("benchmark_case_result")
    if not saved or saved[0] != selected:
        return
    history = {row["file"]: row for row in rows}
    observations = saved[1]
    st.subheader("Benchmark result")
    st.dataframe([{
        "Fixture": Path(entry["file"]).name,
        "Policy label": history[entry["file"]]["expected_route"].title(),
        "App outcome": entry["route"].title(),
    } for entry in observations], hide_index=True, use_container_width=True)
    observed = observations[-1]
    if observed["route"] == target["expected_route"]:
        st.success("The selected outcome matches the benchmark label.")
    else:
        st.warning("The observed app outcome differs from the benchmark label.")
    if observed.get("message"):
        st.info(observed["message"])
    for rule in observed.get("run", {}).get("rules", []):
        if rule["status"] in {"review", "reject"}:
            with st.expander(f"{readable_label(rule['rule'])} · {rule['status'].title()}"):
                show_rule_evidence(rule)


def show_process_checklist():
    scenarios = {}
    for path in sorted((BENCHMARK_ROOT / "process_tests").glob("*.json")):
        scenarios[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    scenarios.update({
        "malformed_model_output": {"steps": ["Return malformed model output with a stub.", "Verify the error, retry, or local fallback."],
                                   "expected_outcome": "The invalid model response cannot supply verified invoice facts."},
        "model_reads_wrong_total": {"steps": ["Stub a valid model response with an incorrect invoice total.", "Compare its quote and arithmetic with the PDF."],
                                    "expected_outcome": "The incorrect total is disputed and the invoice stays in Review."},
        "model_quote_missing": {"steps": ["Stub a model field with a quote absent from the PDF.", "Inspect evidence validation."],
                                "expected_outcome": "The field is marked unsupported and the invoice stays in Review."},
    })
    scenario = scenarios[st.selectbox("Process check", list(scenarios), format_func=readable_label)]
    st.caption("Runbook only. These checks require an action sequence or a simulated failure.")
    for step in scenario["steps"]:
        st.write(f"• {step}")
    st.info(scenario["expected_outcome"])


GUIDED_SCENARIOS = {
    "Duplicate detection": (
        "duplicate", "Watch a valid invoice clear, then trace a differently rendered copy to the original.",
        (
            ("Process original invoice", "fresh_validation/F01.pdf", "approve"),
            ("Process duplicate PDF", "fresh_validation/F02.pdf", "reject"),
        ),
    ),
    "Split purchase order": (
        "split", "Follow three installments against the same PO. The third asks for two units when one remains.",
        (
            ("Process first installment", "invoice_dataset/app_ready/judge-split-1.pdf", "approve"),
            ("Process second installment", "invoice_dataset/app_ready/judge-split-2.pdf", "approve"),
            ("Process third installment", "invoice_dataset/app_ready/judge-split-3.pdf", "review"),
        ),
    ),
    "Bank-change review": (
        "bank", "Inspect the flagged payment instructions and record a reviewer decision with a comment.",
        (("Process bank-change invoice", "fresh_validation/F09.pdf", "review"),),
    ),
    "Blurry scan": (
        "scan", "See how the app handles a grayscale scan with a missing invoice number.",
        (("Process scanned invoice", "invoice_dataset/app_ready/judge-scan-missing.pdf", "review"),),
    ),
    "Bring a PDF": (
        "upload", "Test an unfamiliar invoice against the configured supplier and PO records.",
        (),
    ),
}

SURPRISE_INVOICES = {
    "Credit note": ("credit", "sample_invoices/credit_note.pdf", "review",
                    "Credit notes require a reviewer to allocate the credit."),
    "EUR invoice": ("eur", "invoice_dataset/app_ready/wrong-currency.pdf", "review",
                    "A EUR invoice cannot reserve funds on a USD purchase order."),
    "Missing purchase order": ("no-po", "invoice_dataset/app_ready/po-missing.pdf", "review",
                               "The invoice needs a verified purchase order."),
    "Unknown vendor": ("unknown-vendor", "sample_invoices/judge_unknown_vendor.pdf", "review",
                       "The supplier is absent from the vendor master."),
    "Two-page invoice": ("two-pages", "edge_validation/E09.pdf", "approve",
                         "The invoice header is on page one. The item table on page two puts amount before rate."),
}

DEMO_DECISIONS = {"approve": "Approval", "review": "Review", "reject": "Rejection"}


def demo_review(run):
    if run["decision"] != "review" or run.get("reviewer_action"):
        return
    run_id = run["run_id"]
    with st.expander("Record a reviewer decision"):
        if not can_decide:
            st.caption("Switch to the Controller or CFO demo account to record a decision.")
            return
        st.caption("The saved recommendation and your decision both appear in the audit trail.")
        with st.form(f"demo-review-{run_id}"):
            note = st.text_input("Reviewer comment", key=f"demo-review-note-{run_id}")
            approve, reject = st.columns(2)
            approved = approve.form_submit_button("Approve invoice")
            rejected = reject.form_submit_button("Reject invoice")
        if approved or rejected:
            try:
                action = "Approved by reviewer" if approved else "Rejected by reviewer"
                database.review_run(run_id, action, reviewer_comment(note))
            except ValueError as error:
                st.error(str(error))
            else:
                st.rerun()


def show_guided_demo():
    show_page_heading("Guided demo", "One invoice at a time.",
                      "Explore each scenario with Local / OCR and its own session history.")
    scenario_labels = ("Approval → Rejection", "Approval → Approval → Review", "Review", "Review",
                       "Your own invoice", "Five backup invoices")
    scenario = st.radio("Scenario", [*GUIDED_SCENARIOS, "Surprise kit"], captions=scenario_labels,
                        horizontal=True, key="guided-scenario", width="stretch")
    if scenario == "Surprise kit":
        sample_name = st.radio("Backup invoice", SURPRISE_INVOICES, key="surprise-invoice", horizontal=True,
                               captions=[DEMO_DECISIONS[item[2]] for item in SURPRISE_INVOICES.values()],
                               width="stretch")
        name, filename, outcome, description = SURPRISE_INVOICES[sample_name]
        slug, steps = f"surprise-{name}", ((f"Process {sample_name.lower()}", filename, outcome),)
    else:
        slug, description, steps = GUIDED_SCENARIOS[scenario]
    st.caption(description)

    if "guided-directory" not in st.session_state:
        st.session_state["guided-directory"] = TemporaryDirectory(prefix="ap-copilot-demo-")
    if "guided-sessions" not in st.session_state:
        st.session_state["guided-sessions"] = {}
    sessions = st.session_state["guided-sessions"]
    demo = sessions.setdefault(slug, {"generation": 0, "runs": []})
    selection_key = f"guided-run-{slug}-{demo['generation']}"
    db_path = Path(st.session_state["guided-directory"].name) / f"{slug}-{demo['generation']}.db"

    def reset_scenario():
        db_path.unlink(missing_ok=True)
        sessions[slug] = {"generation": demo["generation"] + 1, "runs": []}

    with database.isolated_database(db_path):
        database.initialize()
        with st.container(border=True, key="guided-controls"):
            action, overview = st.columns([1.1, 1], gap="large")
            completed = len(demo["runs"])
            with action:
                if steps:
                    st.progress(completed / len(steps), text=f"{completed} of {len(steps)} invoices processed")
                    if completed < len(steps):
                        next_label, relative_path, expected = steps[completed]
                        clicked = st.button(next_label, type="primary", key=f"guided-next-{slug}-{completed}")
                    else:
                        st.success("All invoices in this scenario processed.")
                        clicked = False
                else:
                    uploaded = st.file_uploader("Invoice PDF", type=["pdf"], key=f"guided-upload-{demo['generation']}")
                    clicked = st.button("Process uploaded invoice", type="primary", disabled=uploaded is None)
            with overview:
                if steps:
                    st.markdown("**Expected results**")
                    for index, (label, _, decision) in enumerate(steps, 1):
                        name = label.removeprefix("Process ")
                        badge = {"approve": "green", "review": "orange", "reject": "red"}[decision]
                        st.markdown(f"**{index}. {name[0].upper() + name[1:]}** · :{badge}-badge[{DEMO_DECISIONS[decision]}]")
                else:
                    st.markdown("**Upload limit**")
                    st.write("One PDF per upload, up to 15 MB.")
                st.button("Reset scenario", key=f"guided-reset-{slug}", on_click=reset_scenario, disabled=not completed)

        if clicked:
            try:
                if steps:
                    sample = ROOT / relative_path
                    filename, content = sample.name, sample.read_bytes()
                else:
                    filename, content = uploaded.name, uploaded.getvalue()
                with st.spinner("Reading the invoice and checking policy…"):
                    result = run_and_save(filename, content, extraction_mode="local")
                run_id = result["run_id"]
                if run_id not in demo["runs"]:
                    demo["runs"].append(run_id)
                st.session_state[selection_key] = run_id
                if result.get("already_processed"):
                    demo["notice"] = "This PDF was already processed. Showing its existing record."
                st.rerun()
            except (ValueError, OSError) as error:
                st.error(f"The invoice could not be processed. {error}")
            except Exception:
                st.error("The invoice could not be processed. Check the PDF or try another sample.")

        if not demo["runs"]:
            return

        if notice := demo.pop("notice", None):
            st.info(notice)
        records = {run_id: database.get_run(run_id) for run_id in demo["runs"]}
        controls, record_actions = st.columns([1.2, 1], gap="large", vertical_alignment="bottom")
        run_id = controls.selectbox(
            "View a processed invoice", list(reversed(demo["runs"])),
            format_func=lambda key: f"{records[key]['invoice_number'] or records[key]['filename']} · "
                                    f"{DEMO_DECISIONS[records[key]['decision']]}",
            key=selection_key,
        )
        run = records[run_id]
        if steps:
            expected = steps[demo["runs"].index(run_id)][2]
            if run["decision"] != expected:
                st.warning(f"Expected {DEMO_DECISIONS[expected].lower()}. "
                           f"Policy returned {DEMO_DECISIONS[run['decision']].lower()}. Inspect the evidence below.")
        rules = json.loads(run["rules_json"])
        original = next((rule["evidence"].get("earlier_run_id") for rule in rules
                         if rule["rule"] == "duplicate" and rule["status"] == "reject"), None)
        if original in records:
            record_actions.button(
                "View original invoice",
                on_click=st.session_state.__setitem__, args=(selection_key, original),
            )
        show_run(run_id, view="demo")


if page == "Home":
    desk.home(profile, pending_review, open_workspace, open_upload, show_recent_activity, workspace_vendors)


if page == "Payments":
    show_page_heading("Payments", "Plan the next pay run.",
                      "Schedule approved invoices, review vendor terms, and release a simulated batch with a second approver.")
    show_payments(profile, {vendor["vendor_id"]: vendor for vendor in workspace_vendors}, open_workspace)


if page == "Vendors & POs":
    show_page_heading("Vendors & purchase orders", "Follow the records.",
                      "Look up supplier details, PO receipts, available balances, and approved invoices.")
    show_records(workspace_vendors, _records(ROOT / "data/pos.csv"), _records(ROOT / "data/po_lines.csv"),
                 open_workspace, show_evidence, profile)


if page == "Guided demo":
    show_guided_demo()


if page == "Process invoice":
    intake_layout = st.segmented_control("Intake", ("One invoice", "Batch upload"), default="One invoice", key="intake-layout")
    if intake_layout == "Batch upload":
        show_page_heading("Batch upload", "Handle several files together.",
                          "Process PDFs in upload order and open each saved result from the batch.")
        show_batch_upload()


if page == "Process invoice" and intake_layout != "Batch upload":
    title, demo_link = st.columns([4, 1.2], vertical_alignment="center")
    with title:
        show_page_heading("Invoice workspace", "Start with the source.",
                          "Match supplier invoices to purchase orders and review the source evidence.")
    demo_link.button("Open guided demo", on_click=open_workspace, args=("Guided demo",), icon=":material/play_circle:")
    library_view = "live"
    filename = None
    selected_document = None
    source_id = None
    with st.container(key="workspace-layout"):
        workflow, document_column = st.columns([1.26, 1], gap="medium")
        source_panel = document_column.container(border=True, key="workspace-source")
        with workflow.container(border=True, key="invoice-configuration"):
            st.subheader("Upload & extract")
            source_col, mode_col = st.columns([1.1, 1])
            with source_col:
                input_source = st.radio("Invoice source", ["Demo library", "Upload a PDF"], horizontal=True, key="invoice-source")
                uploaded = None
                portfolio_entry = None
                if input_source == "Upload a PDF":
                    uploaded = st.file_uploader("Invoice PDF", type=["pdf"], help="Maximum size 15 MB.")
                else:
                    demo = st.selectbox("Demo invoice", [*DEMO_INVOICES, "Vendor portfolio", "Realistic invoice samples", "Browse all sample PDFs"])
                    filename = None
                    if demo == "Vendor portfolio":
                        vendors = {row["vendor_id"]: row for row in _records(ROOT / "data/vendors.csv")}
                        orders = {row["vendor_id"]: row for row in _records(ROOT / "data/pos.csv")
                                  if is_portfolio_order(row) and row["vendor_id"] in vendors}
                        selection = st.selectbox(
                            "Vendor sample", sorted(orders, key=lambda key: vendors[key]["legal_name"].casefold()),
                            format_func=lambda key: f"{vendors[key]['legal_name']} · {key}",
                            index=None, placeholder="Search by vendor name or ID",
                        )
                        if selection:
                            portfolio_entry = vendors[selection], orders[selection]
                            st.caption(f"{orders[selection]['po_number']} · {vendors[selection]['service_category']} · "
                                       f"{vendors[selection]['vendor_status'].replace('_', ' ')}")
                    elif demo == "Realistic invoice samples":
                        view = st.radio("Sample collection", ["App-ready PDFs", "Benchmark cases", "Process checks"], horizontal=True)
                        if view != "App-ready PDFs":
                            library_view = view
                        else:
                            directory = "invoice_dataset/app_ready"
                            manifest = ROOT / directory / "manifest.json"
                            if manifest.is_file():
                                entries = json.loads(manifest.read_text(encoding="utf-8"))
                                group = st.selectbox("Sample group", ["All samples", "Judge walkthrough", "Scans and photos",
                                                                     "Focused field checks"])
                                def included(entry):
                                    filename = entry["file"]
                                    if group == "Judge walkthrough":
                                        return filename.startswith("judge-")
                                    if group == "Scans and photos":
                                        return (entry.get("treatment", "digital") != "digital" or
                                                filename[:3] in {"02-", "03-", "04-", "05-", "06-", "12-"})
                                    if group == "Focused field checks":
                                        return entry.get("expected_check") is not None
                                    return True

                                examples = {entry["file"]: entry for entry in entries if included(entry)}
                                filename = st.selectbox("Realistic sample PDF", list(examples),
                                                        format_func=lambda key: examples[key]["label"])
                                if filename:
                                    entry = examples[filename]
                                    st.caption(f"{entry['vendor']} · {entry['po']}")
                                    if filename == "judge-duplicate-variant.pdf":
                                        st.info("Run the Judge clean invoice first to establish the original record.")
                                    if filename.startswith("judge-split-"):
                                        st.caption("Use fresh demo history and run installments 1, 2, and 3 in order.")
                                    if entry.get("expected_route"):
                                        st.caption(f"Fixture expectation · {entry['expected_route'].title()}")
                            else:
                                st.info("This checkout does not include the realistic sample pack.")
                    elif demo == "Browse all sample PDFs":
                        directory = "sample_invoices"
                        samples = sorted(path.name for path in (ROOT / directory).glob("*.pdf")
                                         if not path.stem.endswith("_source"))
                        filename = st.selectbox("Sample PDF", samples)
                    else:
                        directory, filename = DEMO_INVOICES[demo]
                    if demo.startswith(("Duplicate series", "Split PO")):
                        st.caption("Start with fresh demo history and run this series in order. Existing PO reservations affect the outcome.")
            with mode_col:
                if library_view != "live":
                    st.caption("Benchmark runs use Local / OCR in an isolated database.")
                else:
                    extraction_mode = EXTRACTION_METHODS[st.selectbox("Extraction method", EXTRACTION_METHODS)]
                    if extraction_mode == "local":
                        st.caption("PDF text and Tesseract OCR run on this machine.")
                    with st.expander("Extraction options"):
                        refresh_extraction = st.checkbox("Save a fresh extraction attempt on an existing invoice",
                                                        help="Keeps its recorded decision and PO reservation.")

            if library_view == "live":
                try:
                    if input_source == "Upload a PDF" and uploaded is not None:
                        filename, selected_document = uploaded.name, uploaded.getvalue()
                    elif portfolio_entry:
                        vendor, order = portfolio_entry
                        lines = [row for row in _records(ROOT / "data/po_lines.csv")
                                 if row["po_number"] == order["po_number"]]
                        filename, selected_document = portfolio_invoice(vendor, order, lines)
                    elif filename:
                        selected_document = (ROOT / directory / filename).read_bytes()
                    if selected_document is not None:
                        source_id = sha256(selected_document).hexdigest()
                except (KeyError, OSError, ValueError) as exc:
                    st.error(f"Could not open the selected invoice. {exc}")

                process = st.button("Process invoice", type="primary", use_container_width=True,
                                    disabled=selected_document is None, icon=":material/arrow_forward:")
                if process:
                    try:
                        progress_slot = st.empty()
                        with progress_slot.status("Processing invoice…", expanded=True) as progress:
                            def update_stage(stage, state, detail):
                                icon = "✅" if state == "complete" else "⏳"
                                progress.write(f"{icon} **{stage}** — {detail}")
                            result = run_and_save(filename, selected_document, on_stage=update_stage,
                                                  extraction_mode=extraction_mode, refresh_extraction=refresh_extraction)
                        progress_slot.empty()
                        if result.get("already_processed"):
                            st.info("Showing the saved run for this PDF. To compare extraction methods, open Extraction options and save a fresh attempt.")
                        if result.get("blank_reclassified"):
                            st.info("The existing record was updated after confirming the invoice was blank.")
                        if result.get("extraction_attempt"):
                            st.info("Extraction attempt saved. Open Extraction attempts below to compare it with the recorded invoice.")
                        st.session_state["active_run"] = result["run_id"]
                        st.session_state["active_source"] = source_id
                    except (ValueError, OSError) as exc:
                        st.error(str(exc))
                    except Exception:
                        st.error("The invoice could not be processed. Review the file and try again.")

        active = st.session_state.get("active_run")
        if library_view != "live":
            with source_panel:
                st.subheader("Sample library")
                st.caption("Select a case below to see its document and run it in an isolated database.")
        elif active and source_id == st.session_state.get("active_source"):
            with workflow.container(border=True, key="invoice-result"):
                st.subheader("Results & trace")
                show_run(active, view="run", source_panel=source_panel)
        else:
            with source_panel:
                show_source_document(filename, selected_document, f"pending-{source_id}")
            with workflow.container(border=True, key="invoice-result"):
                show_recent_activity()

    if library_view == "Benchmark cases":
        show_benchmark_catalog()
    elif library_view == "Process checks":
        show_process_checklist()


if page == "Run history":
    show_page_heading("Run history", "Follow the paper trail.",
                      "Find processed invoices and revisit their decisions, evidence, and reviewer actions.")
    runs = database.list_runs()
    if not runs:
        st.info("Processed invoices will appear here.")
        st.button("Process an invoice", on_click=open_workspace, args=("Process invoice",))
    else:
        decisions = [r["decision"] for r in runs]
        approved = decisions.count("approve")
        reviewed = decisions.count("review")
        rejected = decisions.count("reject")
        pending_runs = pending_review
        durations = [float(r["processing_ms"]) / 1000 for r in runs if r.get("processing_ms") is not None]
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Recent runs", len(runs))
        m2.metric("Current review rate", f"{reviewed / len(runs):.1%}")
        m3.metric("Median app processing time", f"{median(durations):.2f} s" if durations else "Unavailable")
        m4.metric("Pending human review", len(pending_runs))
        st.caption("Timing and current recommendations cover the latest 500 runs. Pending human review covers the full queue.")
        st.bar_chart({"Runs": {"Approve": approved, "Review": reviewed, "Reject": rejected}})
        pending_amounts = {}
        missing_amounts = 0
        for run in pending_runs:
            currency = (json.loads(run["extracted_json"]).get("currency") or {}).get("value")
            if not currency or run["total"] is None:
                missing_amounts += 1
                continue
            pending_amounts[currency] = pending_amounts.get(currency, 0.0) + float(run["total"])
        if pending_amounts:
            st.write("Pending invoice totals by currency", " · ".join(
                f"{currency} {amount:,.2f}" for currency, amount in sorted(pending_amounts.items())))
        if missing_amounts:
            st.caption(f"{missing_amounts} pending invoice(s) lack an amount or currency.")
        correction_count = len(database.list_corrections())
        st.metric("Reviewer field corrections logged", correction_count)
        reason_counts = {}
        for run in runs:
            for rule in json.loads(run["rules_json"]):
                if rule["status"] in {"review", "reject"}:
                    reason_counts[rule["rule"].replace("_", " ")] = reason_counts.get(rule["rule"].replace("_", " "), 0) + 1
        if reason_counts:
            st.subheader("Most common review / reject reasons")
            st.bar_chart(dict(sorted(reason_counts.items(), key=lambda item: item[1], reverse=True)[:8]))
        search = st.text_input("Filter by vendor or invoice number")
        selected_decisions = st.multiselect("Recommendation", ["approve", "review", "reject"], default=["approve", "review", "reject"])
        filtered = [r for r in runs if r["decision"] in selected_decisions and search.casefold() in f"{r['vendor'] or ''} {r['invoice_number'] or ''}".casefold()]
        pending_ids = {row["run_id"] for row in pending_runs}
        report_rows = [{"Run ID": r["run_id"], "Processed": r["created_at"], "Vendor": r["vendor"] or "Unknown", "Invoice": r["invoice_number"] or "—", "Date": r.get("invoice_date") or "—", "Total": r["total"], "Recommendation": r["decision"].upper(), "Reviewer action": r["reviewer_action"] or ("Pending review" if r["run_id"] in pending_ids else "—")} for r in filtered]
        st.dataframe(report_rows, width="stretch", hide_index=True)
        if report_rows:
            csv_file = StringIO()
            writer = csv.DictWriter(csv_file, fieldnames=report_rows[0])
            writer.writeheader()
            writer.writerows({key: "'" + value if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")) else value
                              for key, value in row.items()} for row in report_rows)
            st.download_button("Export filtered runs", csv_file.getvalue(), "invai-runs.csv", "text/csv")
        by_id = {row["run_id"]: row for row in filtered}
        target = st.session_state.pop("history_target", None)
        if target:
            st.session_state["history_selection"] = target
        selected_id = st.session_state.get("history_selection")
        if selected_id and selected_id not in by_id:
            linked = database.get_run(selected_id)
            if linked:
                by_id = {selected_id: linked, **by_id}
                st.caption("The linked invoice is available below even when it falls outside these filters.")
        if by_id:
            selected_id = st.selectbox("Inspect a run", list(by_id), format_func=lambda key: run_label(by_id[key]),
                                       key="history_selection", index=None, placeholder="Select an invoice")
            if selected_id:
                show_run(selected_id)
    failures = database.list_failures()
    if failures:
        with st.expander(f"Failed attempts ({len(failures)})"):
            st.dataframe([{"Attempted": r["attempted_at"], "Filename": r["filename"], "Stage": r["stage"], "Message": r["message"]} for r in failures], use_container_width=True, hide_index=True)


def show_review_correction(row):
    from review_repairs import FIELDS

    run_id = row["run_id"]
    source_revision = (row["extracted_json"], row["text_content"] or "")
    revision = sha256(repr(source_revision).encode()).hexdigest()[:12]
    cache_key = (run_id, revision)
    cached = st.session_state.get("repair-plan")
    if not cached or cached[0] != cache_key:
        plan = review_repair_plan(row)
        missing_suggestions = set(plan["issues"]) & set(FIELDS) - set(plan["fields"])
        if row["document"] and (missing_suggestions or ("line_items" in plan["issues"] and not plan["table"])):
            with st.spinner("Rereading the PDF for suggested fixes…"):
                try:
                    reread = review_repair_plan(row, reread=True)
                    if len(reread["fields"]) >= len(plan["fields"]) and (reread["fields"] or reread["table"]):
                        plan = reread
                except ValueError as error:
                    st.info(str(error))
        st.session_state["repair-plan"] = cache_key, plan
    else:
        plan = cached[1]
    st.subheader("Fix invoice fields")
    st.caption("Compare the suggested values with the source PDF. Select the repairs you want to save together.")
    if row["document"] and st.toggle("Show source PDF alongside corrections", key=f"repair-pdf-{run_id}"):
        show_source_document(row["filename"], row["document"], f"repair-{run_id}")
    extracted = json.loads(row["extracted_json"])
    flagged = [field for field in FIELDS if field in plan["issues"]]
    manual = st.multiselect("Add another field to this correction", [field for field in FIELDS if field not in flagged],
                            format_func=readable_label, key=f"repair-extra-{run_id}-{revision}")
    if not flagged and not manual and not plan["table"]:
        if "line_items" in plan["issues"]:
            st.info("No replacement item rows could be verified from this source.")
        else:
            st.caption("There are no field edits suggested. Use the checks above for any remaining exception.")
        return
    with st.form(f"repair-{run_id}-{revision}", enter_to_submit=True):
        changes = {}
        for field in flagged + manual:
            title = readable_label(field)
            current = extracted.get(field) or {}
            proposed, quote = plan["fields"].get(field, ("", ""))
            st.markdown(f"**{title}**")
            st.caption(f"{plan['issues'].get(field, 'Manual evidence check')} · Saved value {current.get('value') or 'missing'}")
            if proposed:
                st.caption(f"Suggested {proposed} · {quote}")
            selected = st.checkbox(f"Apply {title}", value=bool(proposed), key=f"repair-select-{field}-{revision}")
            value_col, quote_col = st.columns((1, 2))
            value = value_col.text_input(f"Correct {title}", value=proposed, key=f"repair-value-{field}-{revision}")
            evidence = quote_col.text_input(f"Source quote for {title}", value=quote, key=f"repair-quote-{field}-{revision}")
            if selected:
                changes[field] = (value.strip(), evidence.strip())
        replace_table = False
        if plan["table"]:
            st.markdown("**Suggested line items**")
            st.dataframe([{"SKU": entry.item_code, "Description": entry.description, "Qty": entry.quantity,
                           "Unit price": entry.unit_price, "Amount": entry.amount, "Page": entry.source_page}
                          for entry in plan["table"]], hide_index=True, width="stretch")
            for page, before, after in plan["substitutions"]:
                st.caption(f"Page {page} · OCR read {before} · Verify on the PDF: {after}")
            replace_table = st.checkbox("I verified these item rows against the PDF. Replace the saved table.")
        elif "line_items" in plan["issues"]:
            st.info("The item table still needs a clearer source. No replacement rows could be verified.")
        note = st.text_area("Correction reason", placeholder="Example: Compared the subtotal and item rows with page 1.")
        confirm = st.checkbox("I checked the selected repairs against the PDF.")
        submitted = st.form_submit_button("Save fixes and rerun checks", type="primary")
    if submitted:
        try:
            if not confirm:
                raise ValueError("Confirm you checked the selected repairs against the PDF.")
            if plan["substitutions"] and not replace_table:
                # A SKU interpretation may only become evidence with explicit confirmation of its row.
                safe_plan = dict(plan, text=plan["text"])
                for _, raw, corrected in plan["substitutions"]:
                    safe_plan["text"] = safe_plan["text"].replace(corrected, raw)
            else:
                safe_plan = plan
            outcome = apply_review_repairs(run_id, changes, note, snapshot=source_revision, plan=safe_plan,
                                           replace_table=replace_table)
        except ValueError as error:
            st.error(str(error))
        else:
            st.session_state["review-repair-result"] = run_id, outcome
            st.session_state.pop("review-repair-open", None)
            st.session_state["review_target"] = run_id
            st.rerun()


if page == "Review queue":
    show_page_heading("Review queue", "Give exceptions a closer look.",
                      "Triage exceptions, hand them to a reviewer, and inspect the source evidence.")
    show_review(pending_review, profile, risk_score, show_run, show_review_correction, workspace_vendors, open_workspace)


if page == "Setup & policy":
    show_page_heading("Setup & policy", "Set the rules for the next run.",
                      "Manage fictional supplier records, purchase orders, receipts, and routing settings for future runs.")
    linked_run = database.get_run(st.session_state["setup_target"]) if st.session_state.get("setup_target") else None
    register_target = st.session_state.pop("desk-register-target", None)
    if register_target:
        vendor_target, order_target = register_target
        st.session_state.update({"register-vendor-search": "", "register-vendor-status": [],
                                 "register-vendor": vendor_target, "register-po-search": "",
                                 "register-order": order_target})
    linked_po = None
    if linked_run:
        linked_invoice = json.loads(linked_run["extracted_json"])
        linked_po = (linked_invoice.get("po_number") or {}).get("value")
        st.caption(f"From {run_label(linked_run)} · extracted PO {linked_po or 'unknown'}")
        st.button("Back to invoice record", on_click=open_workspace, args=("Run history", linked_run["run_id"]))

    vendor_rows = _records(ROOT / "data/vendors.csv")
    po_rows = _records(ROOT / "data/pos.csv")
    po_line_rows = _records(ROOT / "data/po_lines.csv")
    vendors_by_id = {vendor["vendor_id"]: vendor for vendor in vendor_rows}
    orders_by_number = {po["po_number"].casefold(): po for po in po_rows}
    lines_by_order = defaultdict(list)
    for line in po_line_rows:
        lines_by_order[line["po_number"]].append(line)

    active_vendors = sum(vendor["approved"].casefold() == "true" and vendor["vendor_status"] == "active"
                         for vendor in vendor_rows)
    summary = st.columns(3)
    for col, (label, count) in zip(summary, (("Registered vendors", len(vendor_rows)),
                                            ("Approved and active", active_vendors),
                                            ("Purchase orders", len(po_rows)))):
        col.metric(label, count)

    st.subheader("Vendor register")
    search_col, status_col = st.columns([2, 1])
    search = search_col.text_input("Search vendors", placeholder="Name, vendor ID, city, or category", key="register-vendor-search").strip().casefold()
    statuses = status_col.multiselect("Vendor status", sorted({row["vendor_status"] for row in vendor_rows}),
                                      format_func=lambda status: status.replace("_", " ").title(), key="register-vendor-status")
    vendor_view = {
        vendor["vendor_id"]: vendor for vendor in vendor_rows
        if (not statuses or vendor["vendor_status"] in statuses)
        and search in " ".join(vendor.get(key, "") for key in
                               ("vendor_id", "legal_name", "dba_name", "vendor_address", "service_category")).casefold()
    }
    st.caption(f"{len(vendor_view)} of {len(vendor_rows)} vendors")
    if vendor_view:
        table_keys = ("vendor_id", "legal_name", "vendor_status", "service_category", "payment_terms", "risk_tier")
        evidence_table([{key: vendor[key] for key in table_keys} for vendor in vendor_view.values()])
        vendor_id = st.selectbox("Inspect vendor profile", list(vendor_view), index=None,
                                 format_func=lambda key: f"{vendor_view[key]['legal_name']} · {key}", key="register-vendor")
        if vendor_id:
            with st.expander("Full vendor profile", expanded=True):
                show_evidence(vendor_view[vendor_id])
    else:
        vendor_id = None
        st.info("No vendors match these filters.")

    st.subheader("Purchase orders")
    po_search = st.text_input("Search purchase orders", placeholder="PO number, vendor, or description", key="register-po-search").strip().casefold()
    po_view = {
        po["po_number"]: po for po in po_rows
        if (vendor_id is None or po["vendor_id"] == vendor_id)
        and po_search in f"{po['po_number']} {po['description']} {vendors_by_id.get(po['vendor_id'], {}).get('legal_name', '')}".casefold()
    }
    linked = orders_by_number.get((linked_po or "").casefold())
    if linked_po and not linked:
        st.info(f"{linked_po} is absent from the current PO register.")
    if linked:
        po_view = {linked["po_number"]: linked, **po_view}
        if st.session_state.pop("select-linked-order", False):
            st.session_state["register-order"] = linked["po_number"]
    if vendor_id:
        st.caption(f"Orders for {vendor_view[vendor_id]['legal_name']}. A linked invoice PO also appears when available.")
    if po_view:
        table_keys = ("po_number", "vendor_id", "amount", "currency", "amount_invoiced", "status", "delivery_due")
        evidence_table([{key: po[key] for key in table_keys} for po in po_view.values()])
        po_ids = list(po_view)
        selected_order = st.selectbox("Inspect purchase order", po_ids,
                                      index=None, key="register-order",
                                      format_func=lambda key: f"{key} · {po_view[key]['description']}")
        if selected_order:
            with st.expander("Order, receiving, and line schedule", expanded=True):
                show_evidence(po_view[selected_order])
                if lines_by_order[selected_order]:
                    evidence_table(lines_by_order[selected_order])
                else:
                    st.info("No line-level schedule is recorded for this PO.")
    else:
        st.info("No purchase orders match these filters.")

    if profile != "controller":
        st.subheader("Active decision policy")
        show_evidence(load_policy())
        st.stop()

    with st.expander("Edit vendor master", expanded=False):
        vendor_edits = st.data_editor(vendor_rows, use_container_width=True, hide_index=True, num_rows="dynamic", key="vendor-editor")
        if st.button("Save vendor master"):
            required_columns = list(vendor_rows[0].keys()) if vendor_rows else ["vendor_id", "legal_name", "approved", "currency", "bank_account_last4", "tax_id", "remit_address", "ap_email", "phone", "payment_terms"]
            edited_rows = vendor_edits.to_dict(orient="records") if hasattr(vendor_edits, "to_dict") else vendor_edits
            if any(not row.get("vendor_id") or not row.get("legal_name") for row in edited_rows):
                st.error("Every vendor row needs a vendor ID and legal name.")
            else:
                with (ROOT / "data/vendors.csv").open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=required_columns)
                    writer.writeheader()
                    writer.writerows([{key: row.get(key, "") for key in required_columns} for row in edited_rows])
                st.success("Vendor master saved.")
                st.rerun()

    with st.expander("Edit purchase orders", expanded=False):
        po_edits = st.data_editor(po_rows, use_container_width=True, hide_index=True, num_rows="dynamic", key="po-editor")
        if st.button("Save purchase orders"):
            required_columns = list(po_rows[0].keys()) if po_rows else ["po_number", "vendor_id", "amount", "amount_invoiced", "status", "currency", "po_date", "description", "department", "requester", "delivery_due"]
            edited_rows = po_edits.to_dict(orient="records") if hasattr(po_edits, "to_dict") else po_edits
            if any(not row.get("po_number") or not row.get("vendor_id") for row in edited_rows):
                st.error("Every PO row needs a PO number and vendor ID.")
            else:
                with (ROOT / "data/pos.csv").open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=required_columns)
                    writer.writeheader()
                    writer.writerows([{key: row.get(key, "") for key in required_columns} for row in edited_rows])
                st.success("Purchase orders saved.")
                st.rerun()

    with st.expander("Edit PO line schedules and receiving references", expanded=False):
        line_edits = st.data_editor(po_line_rows, use_container_width=True, hide_index=True, num_rows="dynamic", key="po-line-editor")
        if st.button("Save PO line schedules"):
            line_columns = list(po_line_rows[0].keys()) if po_line_rows else ["po_number", "line_number", "item_code", "description", "category", "quantity_ordered", "unit", "unit_price", "line_total", "quantity_received", "receipt_or_service_reference", "line_status", "receiving_required", "quantity_invoiced_before_app"]
            edited_lines = line_edits.to_dict(orient="records") if hasattr(line_edits, "to_dict") else line_edits
            po_flags = {row["po_number"]: str(row.get("line_baseline_reconciled", "false")).casefold() == "true" for row in po_rows}
            baseline_missing = [line.get("item_code", "?") for line in edited_lines
                if float(orders_by_number.get((line.get("po_number") or "").casefold(), {}).get("amount_invoiced") or 0) > 0
                and po_flags.get(line.get("po_number"), False)
                and not str(line.get("quantity_invoiced_before_app", "")).strip()]
            if any(not line.get("po_number") or not line.get("item_code") for line in edited_lines):
                st.error("Every PO line needs a PO number and item code.")
            elif baseline_missing:
                st.error("A PO marked line-baseline reconciled needs a source-backed opening invoiced quantity for every line. Missing: " + ", ".join(baseline_missing))
            else:
                with (ROOT / "data/po_lines.csv").open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=line_columns)
                    writer.writeheader()
                    writer.writerows([{key: line.get(key, "") for key in line_columns} for line in edited_lines])
                st.success("PO line schedules saved.")
                st.rerun()

    st.subheader("Editable decision policy")
    active_policy = load_policy()
    with st.form("policy-settings"):
        p1, p2, p3 = st.columns(3)
        threshold = p1.number_input("Approval threshold ($)", min_value=1.0, value=float(active_policy["approval_threshold"]), step=500.0)
        tolerance = p2.number_input("PO overage review tolerance (%)", min_value=0.0, value=float(active_policy["tolerances"]["po_overage_review_percent"]), step=0.5)
        major_tolerance = p3.number_input("Major variance flag (%)", min_value=0.0, value=float(active_policy["tolerances"]["po_overage_major_percent"]), step=0.5)
        confidence = st.slider("Minimum extraction confidence for critical fields", 0.0, 1.0, float(active_policy["confidence_review_threshold"]), 0.05)
        preview_changes = st.form_submit_button("Preview effects on recent runs")
        save_policy = st.form_submit_button("Save policy", type="primary")
        if preview_changes or save_policy:
            if major_tolerance < tolerance:
                st.error("Major variance threshold must be at least the review tolerance.")
            else:
                proposed = dict(active_policy, approval_threshold=threshold, confidence_review_threshold=confidence,
                                tolerances=dict(active_policy["tolerances"], po_overage_review_percent=tolerance,
                                                po_overage_major_percent=major_tolerance))
                if preview_changes:
                    st.session_state["policy-preview"] = preview_policy(active_policy, proposed)
                else:
                    (ROOT / "config/policy.json").write_text(json.dumps(proposed, indent=2) + "\n", encoding="utf-8")
                    st.session_state.pop("policy-preview", None)
                    st.success("Policy saved. New runs will use these settings.")
                    st.rerun()
    if result := st.session_state.get("policy-preview"):
        checked, changes = result
        st.subheader(f"{len(changes)} of {checked} recommendations would change")
        st.caption("Preview compares both settings using today's vendor, PO, and reservation records. No changes are saved.")
        for change in changes:
            st.button(f"{change['invoice']} · {change['current'].title()} → {change['proposed'].title()}",
                      key=f"policy-change-{change['run_id']}", on_click=open_workspace, args=("Run history", change["run_id"]))
            st.caption(change["reason"])
    with st.expander("Full active policy"):
        show_evidence(active_policy)
    st.divider()
    st.subheader("Policy assumptions and limits")
    st.markdown((ROOT / "assumptions.md").read_text(encoding="utf-8"))
