import hashlib
from contextlib import contextmanager
from contextvars import ContextVar
import csv
import json
import uuid
import time
import os
import re
import shutil
from pathlib import Path

import database
from extract import (
    GROQ_DEFAULT_MODEL, blank_invoice_reason, extract_invoice, extract_text,
    extract_text_with_ocr, extract_with_groq, ocr_line_conflicts, preserves_ocr_evidence,
    table_reconciles, validate_extraction_evidence,
)
from models import FieldValue, InvoiceData
from rules import _po_reservations, bank_master_fingerprint, load_policy, run_rules, vendor_identity_keys

ROOT = Path(__file__).parent


def _local_extractor_profile():
    """Include OCR availability in cache identity so enabling OCR refreshes old blanks."""
    return "local-patterns-v10-tesseract" if shutil.which("tesseract") else "local-patterns-v10-no-tesseract"


_reference_override = ContextVar("ap_reference_override", default=None)


@contextmanager
def isolated_reference(records):
    token = _reference_override.set(records)
    try:
        yield
    finally:
        _reference_override.reset(token)


def _records(path):
    override = _reference_override.get()
    if override is not None and path.name in override:
        return override[path.name]
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def _prepare_invoice(filename, content, on_stage, extraction_mode):
    method_label = {
        "local": "local text and OCR",
        "groq": "Groq vision",
    }.get(extraction_mode)
    if not method_label:
        raise ValueError("Choose Local / OCR or Groq vision.")

    started = time.perf_counter()
    def emit(stage, state, detail):
        if on_stage:
            on_stage(stage, state, detail)

    emit("File validation", "running", "Checking file type, size, and payload.")
    if not content:
        raise ValueError("The uploaded file is empty.")
    policy = load_policy()
    if len(content) > policy["max_upload_bytes"]:
        raise ValueError("File is larger than the 15 MB demo limit.")
    if Path(filename).suffix.lower() != ".pdf":
        raise ValueError("Upload a PDF invoice.")
    emit("File validation", "complete", f"Accepted PDF · {len(content) / 1024:.1f} KB.")
    emit("Text extraction", "running", "Reading selectable text from the PDF.")
    text = extract_text(filename, content, max_pages=policy.get("max_pdf_pages", 100))
    blank_reason = blank_invoice_reason(content, text)
    if blank_reason:
        emit("Text extraction", "complete", blank_reason)
        return InvoiceData(), text, "local-document-validation", None, [], started, blank_reason
    had_text = bool(text.strip())
    if had_text:
        emit("Text extraction", "complete", f"Selectable text PDF. Read {len(text)} characters from the document.")
    else:
        emit("Text extraction", "complete", "No selectable text layer found; trying configured visual extraction path.")

    extraction_warning = None
    ocr_conflicts = []
    replaced = []
    # Sparse text layers (for example, a searchable footer over a scanned page)
    # can exceed the length threshold while containing none of the invoice.
    # Try OCR when the text is short or extraction cannot find critical facts
    # or any item rows. OCR output is still evidence-checked below.
    issuer_names = [name for row in _records(ROOT / "data/vendors.csv")
                    for name in (row["legal_name"], row.get("dba_name")) if name]
    selectable_pages = [page.strip() for page in text.split("\f")]
    preliminary = extract_invoice(text, issuer_names) if had_text else InvoiceData()
    critical_for_ocr = ("vendor", "invoice_number", "invoice_date", "po_number", "currency", "total", "bank_last4")
    missing_from_text = [name for name in critical_for_ocr if not getattr(preliminary, name).value]
    empty_pages = {index for index, page in enumerate(selectable_pages) if not page}
    incomplete_table = preliminary.subtotal.value is not None and not table_reconciles(preliminary)
    should_try_ocr = len(text.strip()) < 80 or missing_from_text or not preliminary.line_items or empty_pages or incomplete_table
    if should_try_ocr:
        try:
            # With blank scan pages, keep the selectable pages and OCR only the gaps.
            scan_pages = empty_pages if len(selectable_pages) > 1 and empty_pages else None
            ocr_text = extract_text_with_ocr(content, page_indexes=scan_pages, conflicts=ocr_conflicts)
            ocr_pages = [page.strip() for page in ocr_text.split("\f")]
            unreadable = []
            for index, original in enumerate(selectable_pages):
                candidate = ocr_pages[index] if index < len(ocr_pages) else ""
                if not original and not candidate:
                    unreadable.append(index + 1)
                    continue
                if not candidate:
                    continue
                if original:
                    if empty_pages:
                        continue
                    old = extract_invoice(original, issuer_names)
                    new = extract_invoice(candidate, issuer_names)
                    disagreements = list(ocr_line_conflicts(old, new, index + 1))
                    if disagreements:
                        ocr_conflicts.extend(disagreements)
                        continue
                    old_fields = {key for key in critical_for_ocr if getattr(old, key).value}
                    new_fields = {key for key in critical_for_ocr if getattr(new, key).value}
                    if not old_fields <= new_fields or len(new.line_items) < len(old.line_items):
                        continue
                    if len(new_fields) == len(old_fields) and len(new.line_items) == len(old.line_items):
                        continue
                    if not preserves_ocr_evidence(original, candidate):
                        continue
                selectable_pages[index] = candidate
                replaced.append(index + 1)
            if replaced:
                text = "\n\f\n".join(selectable_pages)
                emit("Text extraction", "complete", f"OCR text used on pages {', '.join(map(str, replaced))}. Selectable text retained on other pages.")
            if unreadable:
                extraction_warning = f"Unreadable scan: OCR could not read pages {', '.join(map(str, unreadable))}."
                emit("Text extraction", "complete", extraction_warning)
            elif not replaced:
                emit("Text extraction", "complete", "OCR did not improve the selectable evidence.")
        except ValueError as exc:
            extraction_warning = str(exc)
            emit("Text extraction", "complete", extraction_warning)
        except Exception:
            extraction_warning = "OCR failed while reading this scan. Review the PDF manually or use vision extraction."
            emit("Text extraction", "complete", extraction_warning)

    emit("Field extraction", "running", f"Extracting structured fields with {method_label}.")
    if extraction_mode == "groq":
        digest = hashlib.sha256(content).hexdigest()
        model_name = os.getenv("GROQ_MODEL", GROQ_DEFAULT_MODEL)
        model_used = f"groq:{model_name}:pages={os.getenv('GROQ_MAX_PAGES', '3')}"
        cached = database.get_cached_extraction(digest, "groq", model_used)
        if cached is None:
            invoice, _ = extract_with_groq(filename, content)
            database.cache_extraction(digest, "groq", model_used, invoice.model_dump())
        else:
            invoice = InvoiceData.model_validate(cached)
        emit("Field extraction", "running", f"{'Cached result' if cached is not None else 'Vision result'} from {model_used}.")
    else:
        invoice = extract_invoice(text, issuer_names) if text.strip() else InvoiceData()
        model_used = _local_extractor_profile()
    emit("Field extraction", "complete", model_used)
    emit("Evidence validation", "running", "Checking extracted values and line items against their quoted source evidence.")
    evidence_issues = validate_extraction_evidence(invoice, text, extraction_mode) + ocr_conflicts
    for index, item in enumerate(invoice.line_items):
        if item.source_page in replaced and ("\ufffd" in item.evidence or
                any(item.description.startswith(opening) and closing not in item.description
                    for opening, closing in (("\u2018", "\u2019"), ("\u201c", "\u201d")))):
            evidence_issues.append({"field": f"line_items[{index}]",
                                    "issue": "OCR left an uncertain character or an unmatched quotation mark in this line."})
    threshold = policy["confidence_review_threshold"]
    critical = policy["required_fields"]
    unverified = {issue["field"] for issue in evidence_issues}
    unverified.update(name for name in critical if not getattr(invoice, name).value
                      or getattr(invoice, name).confidence < threshold)
    if not invoice.line_items:
        unverified.add("line_items")
    verified = sorted(set(critical) - unverified)
    detail = "Verified: " + (", ".join(verified) or "none") + "."
    if unverified:
        detail += " Unverified or missing: " + ", ".join(sorted(unverified)) + "."
    emit("Evidence validation", "complete", detail)
    return invoice, text, model_used, extraction_warning, evidence_issues, started, None


def _decision_history(conn, invoice, exclude_run_id=None):
    rows = database.decision_history(conn, vendor_identity_keys(invoice.vendor.value, _records(ROOT / "data/vendors.csv")),
                                     invoice.po_number.value, exclude_run_id)
    for row in rows:
        data = json.loads(row.pop("extracted_json"))
        row["fields"] = data
        row["rules"] = json.loads(row.pop("rules_json"))
        for field in ("vendor", "invoice_number", "po_number", "currency", "total", "invoice_date"):
            row[field] = (data.get(field) or {}).get("value")
        row["line_items"] = data.get("line_items") or []
    return rows


def po_snapshot(po, vendor, lines):
    from collections import defaultdict

    schedule = defaultdict(list)
    for line in lines:
        schedule[line["item_code"].strip().casefold()].append(line)
    name = (vendor or {}).get("legal_name")
    invoice = InvoiceData(vendor=FieldValue(value=name), po_number=FieldValue(value=po["po_number"]))
    with database.connect() as conn:
        history = _decision_history(conn, invoice)
        pending = {row["run_id"] for row in history if not row.get("reviewer_action") and database.is_review_case(conn, row)}
    vendor_keys = vendor_identity_keys(name, _records(ROOT / "data/vendors.csv"))
    reservations, unresolved = _po_reservations(history, vendor_keys, po,
                                                  load_policy()["confidence_review_threshold"], schedule)
    allocated = [row for row in reservations if row["run_id"] not in pending]
    held = [row for row in reservations if row["run_id"] in pending]
    return allocated, held, unresolved


def run_invoice(filename: str, content: bytes, prior_runs=None, on_stage=None, extraction_mode="local"):
    prepared = _prepare_invoice(filename, content, on_stage, extraction_mode)
    if prior_runs is None:
        with database.connect() as conn:
            prior_runs = _decision_history(conn, prepared[0])
    return _decide_invoice(filename, content, prepared, prior_runs, on_stage, extraction_mode)


def _decide_invoice(filename, content, prepared, prior_runs, on_stage, extraction_mode):
    invoice, text, model_used, extraction_warning, evidence_issues, started, document_rejection = prepared
    vendors, pos = _records(ROOT / "data/vendors.csv"), _records(ROOT / "data/pos.csv")
    po_lines = _records(ROOT / "data/po_lines.csv")
    current_hash = hashlib.sha256(content).hexdigest()
    normalized_prior = [item for item in prior_runs if item.get("file_hash") != current_hash]

    def emit(stage, state, detail):
        if on_stage:
            on_stage(stage, state, detail)

    emit("Policy checks", "running", "Applying vendor, bank, duplicate, PO, date, currency, and arithmetic rules.")
    decision, checks, vendor, po = run_rules(invoice, vendors, pos, normalized_prior, document_text=text, po_lines=po_lines,
                                             extraction_warning=extraction_warning, evidence_issues=evidence_issues,
                                             document_rejection=document_rejection)
    emit("Policy checks", "complete", f"Completed {len(checks)} deterministic checks.")
    emit("Recommendation", "complete", f"Rules recommend {decision.upper()}.")
    return {
        "run_id": str(uuid.uuid4())[:8].upper(), "created_at": database.now_iso(),
        "filename": Path(filename).name, "file_hash": hashlib.sha256(content).hexdigest(),
        "vendor": invoice.vendor.value, "invoice_number": invoice.invoice_number.value,
        "invoice_date": invoice.invoice_date.value,
        "total": float(invoice.total.value) if invoice.total.value else None,
        "decision": decision, "extracted": invoice.model_dump(),
        "rules": [r.model_dump() for r in checks], "text_content": text,
        "document": content,
        "extraction_method": extraction_mode, "model_used": model_used,
        "processing_ms": round((time.perf_counter() - started) * 1000, 1),
        "matched_vendor": vendor, "matched_po": po,
    }


def run_and_save(filename, content, on_stage=None, extraction_mode="local", refresh_extraction=False):
    digest = hashlib.sha256(content).hexdigest()
    existing = database.get_run_by_hash(digest)
    recheck_blank = (existing and existing["decision"] == "review" and not existing["reviewer_action"]
                     and blank_invoice_reason(content, existing.get("text_content") or ""))
    if existing and not refresh_extraction and not recheck_blank:
        return {"run_id": existing["run_id"], "already_processed": True}
    events = []
    started_at = {}

    def emit(stage, state, detail):
        now = time.perf_counter()
        if state == "running":
            started_at[stage] = now
        elapsed = round((now - started_at[stage]) * 1000, 1) if state == "complete" and stage in started_at else None
        events.append({"stage": stage, "state": state, "detail": detail, "elapsed_ms": elapsed})
        if on_stage:
            on_stage(stage, state, detail)

    try:
        prepared = _prepare_invoice(filename, content, emit, extraction_mode)
        with database.connect(write=True) as conn:
            existing = database.get_run_by_hash(digest, conn=conn)
            reclassify = existing and prepared[-1] and existing["decision"] == "review" and not existing["reviewer_action"]
            if existing and not refresh_extraction and not reclassify:
                return {"run_id": existing["run_id"], "already_processed": True}
            history = _decision_history(conn, prepared[0])
            result = _decide_invoice(filename, content, prepared, history, emit, extraction_mode)
            if reclassify:
                emit("Audit log", "complete", "Reclassified the same invoice after confirming that the PDF is blank.")
                database.reclassify_blank_invoice(conn, existing, result, events)
                return {"run_id": existing["run_id"], "blank_reclassified": True}
            if existing:
                database.save_extraction_attempt(conn, existing["run_id"], result, events)
                emit("Audit log", "complete", "Saved a new extraction attempt on the existing invoice.")
                return {"run_id": existing["run_id"], "extraction_attempt": True}
            emit("Audit log", "running", "Saving extracted data, rule outcomes, and recommendation.")
            result["stage_events"] = events
            database.save_run(result, conn)
            emit("Audit log", "complete", f"Saved run {result['run_id']} to local history.")
            conn.execute("UPDATE runs SET stage_events=? WHERE run_id=?", (json.dumps(events), result["run_id"]))
    except ValueError as exc:
        database.record_failure(Path(filename).name, digest, "input or extraction", str(exc))
        raise
    except Exception:
        database.record_failure(Path(filename).name, digest, "processing", "Unexpected processing error; technical details withheld.")
        raise
    return result


def _has_confirmed_po(conn, run_id, invoice):
    correction = conn.execute("""
        SELECT corrected_value FROM reviewer_corrections
        WHERE run_id=? AND field_name='po_number' ORDER BY correction_id DESC LIMIT 1
    """, (run_id,)).fetchone()
    return bool(correction and (correction["corrected_value"] or "").casefold()
                == (invoice.po_number.value or "").casefold())


def _bank_verification(conn, saved):
    event = database.latest_bank_verification(conn, saved["run_id"])
    return event if event and saved["file_hash"] and event["document_hash"] == saved["file_hash"] else None


def check_saved_invoice(conn, saved, *, strict_po_capacity=False, policy=None):
    invoice = InvoiceData.model_validate(json.loads(saved["extracted_json"]))
    previous = {rule["rule"]: rule for rule in json.loads(saved["rules_json"])}
    decision, checks, _, _ = run_rules(
        invoice, _records(ROOT / "data/vendors.csv"), _records(ROOT / "data/pos.csv"),
        _decision_history(conn, invoice, exclude_run_id=saved["run_id"]),
        document_text=saved["text_content"] or "", po_lines=_records(ROOT / "data/po_lines.csv"),
        extraction_warning=previous.get("document_readability", {}).get("reason"),
        evidence_issues=previous.get("extraction_evidence", {}).get("evidence", {}).get("issues"),
        strict_po_capacity=strict_po_capacity, confirmed_po=_has_confirmed_po(conn, saved["run_id"], invoice),
        document_rejection=previous.get("blank_invoice", {}).get("reason"),
        policy=policy, bank_verification=_bank_verification(conn, saved),
    )
    return decision, checks


def verify_existing_remittance(run_id, actor, contact, note, *, called_master, request_withdrawn):
    if actor not in {"controller", "cfo"}:
        raise ValueError("Bank verification requires the Controller or CFO.")
    if not (called_master and request_withdrawn and contact.strip() and note.strip()):
        raise ValueError("Record who you spoke to and confirm both callback checks before saving.")
    with database.connect(write=True) as conn:
        saved = conn.execute("""SELECT runs.*, review_work.assignee AS review_assignee
            FROM runs LEFT JOIN review_work USING(run_id) WHERE runs.run_id=?""", (run_id,)).fetchone()
        if not saved or saved["reviewer_action"] or not database.is_review_case(conn, saved):
            raise ValueError("This invoice is no longer open for bank verification.")
        saved = dict(saved)
        if not saved["file_hash"] or not database.can_review(saved, actor):
            raise ValueError("This case requires its assigned reviewer and the original PDF.")
        _, checks = check_saved_invoice(conn, saved)
        by_rule = {check.rule: check for check in checks}
        change, bank, vendor = (by_rule.get(rule) for rule in ("urgent_bank_change", "bank", "vendor"))
        if not change or change.status != "review":
            raise ValueError("This invoice has no unresolved bank-change request.")
        if not bank or bank.status != "pass" or not vendor or vendor.status != "pass":
            raise ValueError("The invoice and approved vendor master must agree on the existing account. Keep a new account on hold.")
        master = next(row for row in _records(ROOT / "data/vendors.csv") if row["vendor_id"] == vendor.evidence["vendor_id"])
        if not master.get("phone") or not saved["invoice_number"]:
            raise ValueError("A known phone number in the vendor master and an invoice number are required.")
        timestamp = database.now_iso()
        conn.execute("""INSERT INTO bank_verifications (run_id,document_hash,vendor_id,invoice_number,last4,
            master_fingerprint,actor,contact,recorded_at) VALUES (?,?,?,?,?,?,?,?,?)""",
            (run_id, saved["file_hash"], master["vendor_id"], saved["invoice_number"].strip().casefold(),
             bank.evidence["master_last4"], bank_master_fingerprint(master), actor, contact.strip(), timestamp))
        decision, reviewed = check_saved_invoice(conn, saved, strict_po_capacity=True)
        if not any(check.rule == "urgent_bank_change" and check.status == "pass" for check in reviewed):
            raise ValueError("The bank verification could not be validated against the current master record.")
        conn.execute("UPDATE runs SET decision=?, rules_json=? WHERE run_id=?",
                     (decision, json.dumps([check.model_dump() for check in reviewed]), run_id))
        conn.execute("INSERT INTO review_actions(run_id,action,comment,reviewed_at) VALUES(?,?,?,?)",
                     (run_id, "Bank callback verified", f"[{database.REVIEW_ROLES[actor]}] Spoke with {contact.strip()}. {note.strip()}", timestamp))
        return [check.reason for check in reviewed if check.status in {"review", "reject"}]


def refresh_review_checks(run_id, actor):
    if actor not in database.REVIEW_ROLES:
        raise ValueError("Choose a reviewer profile.")
    with database.connect(write=True) as conn:
        saved = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not saved or saved["reviewer_action"] or not database.is_review_case(conn, saved):
            raise ValueError("This invoice is no longer open for review.")
        decision, checks = check_saved_invoice(conn, saved, strict_po_capacity=True)
        conn.execute("INSERT OR IGNORE INTO review_work(run_id,status) VALUES (?,'open')", (run_id,))
        conn.execute("UPDATE runs SET decision=?,rules_json=? WHERE run_id=?",
                     (decision, json.dumps([check.model_dump() for check in checks]), run_id))
        conn.execute("INSERT INTO review_actions(run_id,action,comment,reviewed_at) VALUES(?,?,?,?)",
                     (run_id, "Review checks rerun", f"[{database.REVIEW_ROLES[actor]}] Current result: {decision.title()}.", database.now_iso()))
        return decision


def recheck_reviewer_approval(conn, saved, *, acknowledge_threshold=False):
    """Use the same write lock as invoice ingestion while checking current capacity."""
    decision, checks = check_saved_invoice(conn, saved, strict_po_capacity=True)
    blockers = [check for check in checks if check.status in {"review", "reject"}
                and not (acknowledge_threshold and check.rule == "approval_threshold_signal" and check.status == "review")]
    if decision != "approve" and blockers:
        reasons = []
        for check in blockers:
            issues = check.evidence.get("issues", []) if check.rule == "po_line_match" else []
            reasons.extend([issue["issue"] for issue in issues] or [check.reason])
        raise ValueError("Approval blocked. " + " ".join(reasons))
    return [check.model_dump() for check in checks]


def preview_policy(active, proposed, limit=20):
    with database.connect() as conn:
        conn.execute("BEGIN")
        saved = conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        changes = []
        for row in saved:
            current, _ = check_saved_invoice(conn, row, policy=active)
            preview, checks = check_saved_invoice(conn, row, policy=proposed)
            if current != preview:
                changes.append({"run_id": row["run_id"], "invoice": row["invoice_number"] or row["filename"],
                                "current": current, "proposed": preview,
                                "reason": next((check.reason for check in checks if check.status == preview), "Checks passed.")})
        return len(saved), changes


def review_repair_plan(row, reread=False):
    from review_repairs import reread_rows, suggested_repairs

    current = InvoiceData.model_validate(json.loads(row["extracted_json"]))
    checks = json.loads(row["rules_json"])
    original = row["text_content"] or ""
    issues = {}
    for check in checks:
        if check["status"] != "review":
            continue
        evidence = check.get("evidence") or {}
        if check["rule"] == "completeness":
            issues.update(dict.fromkeys(evidence.get("missing", []), "Missing from extraction"))
            issues.update(dict.fromkeys(evidence.get("low_confidence", []), "Low confidence"))
        elif check["rule"] == "extraction_evidence":
            for issue in evidence.get("issues", []):
                name = issue["field"].split("[")[0]
                issues[name] = issue["issue"]
        elif check["rule"] == "bank":
            issues.setdefault("bank_last4", "Check whether OCR misread the account ending printed on the PDF")
        elif check["rule"] == "line_items" or (check["rule"] == "po_line_match"
                and any(not entry.get("matched") for entry in evidence.get("comparisons", []))):
            issues.setdefault("line_items", "Compare item rows with the source PDF")
    text, substitutions = original, []
    if reread and row["document"]:
        verified_po = next((check["evidence"].get("po_number") for check in checks
                            if check["rule"] == "purchase_order" and check["status"] == "pass"), None)
        codes = {line["item_code"] for line in _records(ROOT / "data/po_lines.csv") if line["po_number"] == verified_po}
        text, substitutions = reread_rows(row["document"], original, codes)
    plan = suggested_repairs(row, current, issues, text, substitutions)
    if ("bank_last4" in plan["fields"] and plan["fields"]["bank_last4"][0] == current.bank_last4.value
            and current.bank_last4.confidence >= load_policy()["confidence_review_threshold"]):
        del plan["fields"]["bank_last4"]
    plan["issues"] = issues
    return plan


def apply_reviewer_correction(run_id, field_name, corrected_value, source_evidence, note):
    result = apply_review_repairs(run_id, {field_name: (corrected_value, source_evidence)}, note)
    _, old, new, _ = result["edits"][0]
    return {"decision": result["decision"], "old_value": old, "new_value": new}


def _quoted_value(field, value, quote, text, issuer_names):
    if not value.strip() or not quote.strip():
        raise ValueError(f"Enter both a value and source quote for {field.replace('_', ' ')}.")
    if quote not in text:
        raise ValueError(f"The {field.replace('_', ' ')} quote must exactly match the source text. Include the printed label.")
    candidate = getattr(extract_invoice(quote, issuer_names=issuer_names), field).value
    if field in {"subtotal", "tax", "total"}:
        normalized = getattr(extract_invoice(f"{field.title()}: {value}"), field).value
    elif field == "invoice_date":
        normalized = extract_invoice(f"Invoice Date: {value}").invoice_date.value
    elif field == "bank_last4":
        normalized = re.sub(r"\D", "", value)[-4:] if re.search(r"\d{4}", value) else None
    else:
        normalized = value.strip()
    if not candidate or not normalized or candidate.casefold() != normalized.casefold():
        raise ValueError(f"The corrected {field.replace('_', ' ')} does not agree with its source quote.")
    return candidate


def apply_review_repairs(run_id, changes, note, *, snapshot=None, plan=None, replace_table=False):
    from review_repairs import FIELDS

    if not note.strip():
        raise ValueError("Add a reason for the corrections.")
    if not changes and not replace_table:
        raise ValueError("Select at least one field or the verified item table.")
    if any(field not in FIELDS for field in changes):
        raise ValueError("One of these fields cannot be corrected in the review queue.")
    with database.connect(write=True) as conn:
        saved = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not saved or saved["reviewer_action"] or saved["decision"] == "reject":
            raise ValueError("This invoice is unavailable for corrections.")
        original = saved["text_content"] or ""
        if snapshot is not None and snapshot != (saved["extracted_json"], original):
            raise ValueError("This invoice changed while you were editing. Reopen it for the latest values.")
        text = plan["text"] if plan else original
        if text != original and not preserves_ocr_evidence(original, text):
            raise ValueError("The reread could not retain the original risk or invoice references.")
        invoice = InvoiceData.model_validate(json.loads(saved["extracted_json"]))
        before_issues = {item["field"] for item in validate_extraction_evidence(invoice.model_copy(deep=True), original)}
        issuer_names = (saved["vendor"],) if saved["vendor"] else ()
        edits = []
        for field, (value, quote) in changes.items():
            candidate = _quoted_value(field, value, quote, text, issuer_names)
            old = getattr(invoice, field).value
            edits.append((field, old, candidate, quote))
            setattr(invoice, field, FieldValue(value=candidate, confidence=0.98, evidence=quote))
        if replace_table:
            if not plan or not plan["table"]:
                raise ValueError("A verified replacement item table is unavailable.")
            old_rows = "; ".join(row.item_code for row in invoice.line_items)
            invoice.line_items = [row.model_copy(deep=True) for row in plan["table"]]
            new_rows = "; ".join(row.item_code for row in invoice.line_items)
            quotes = [row.evidence for row in invoice.line_items]
            quotes += [f"Page {page} · OCR read {before!r}; reviewer confirmed {after!r}" for page, before, after in plan["substitutions"]]
            edits.append(("line_items", old_rows, new_rows, "\n".join(quotes)))
        if text != original:
            reread = extract_invoice(text, issuer_names=issuer_names)
            unsupported = {issue["field"] for issue in validate_extraction_evidence(reread, text)}
            for field in InvoiceData.model_fields:
                if field == "line_items" or field in changes or field in unsupported:
                    continue
                current, updated = getattr(invoice, field), getattr(reread, field)
                if (current.value and updated.value and updated.evidence and
                        current.value.casefold() == updated.value.casefold()):
                    setattr(invoice, field, updated)
        evidence_issues = validate_extraction_evidence(invoice, text, "local")
        for issue in evidence_issues:
            name = issue["field"]
            if name in changes or (replace_table and name.startswith("line_items")):
                raise ValueError(f"{name.replace('_', ' ').title()} still has a source evidence issue. Check the PDF before saving.")
            if text != original and name not in before_issues:
                raise ValueError(f"The reread loses evidence for {name.replace('_', ' ')}. Review the issue or request a clearer copy.")
        old_rules = json.loads(saved["rules_json"])
        warning = next((check["reason"] for check in old_rules if check["rule"] == "document_readability"), None)
        vendors = _records(ROOT / "data/vendors.csv")
        pos = _records(ROOT / "data/pos.csv")
        po_lines = _records(ROOT / "data/po_lines.csv")
        prior_runs = _decision_history(conn, invoice, exclude_run_id=run_id)
        decision, checks, _, _ = run_rules(invoice, vendors, pos, prior_runs, document_text=text, po_lines=po_lines,
            evidence_issues=evidence_issues, extraction_warning=warning,
            confirmed_po="po_number" in changes or _has_confirmed_po(conn, run_id, invoice),
            bank_verification=_bank_verification(conn, saved))
        database.apply_corrections(run_id, edits, note.strip(), json.dumps(invoice.model_dump()),
            json.dumps([check.model_dump() for check in checks]), decision, invoice.vendor.value, invoice.invoice_number.value,
            invoice.invoice_date.value, float(invoice.total.value) if invoice.total.value else None, conn,
            source_text=text if text != original else None)
    return {"decision": decision, "edits": edits, "remaining": [check.reason for check in checks if check.status in {"review", "reject"}]}
