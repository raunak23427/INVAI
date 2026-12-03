import json
import sqlite3
import os
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path

DB_PATH = Path(os.getenv("AP_DB_PATH", str(Path(__file__).with_name("ap_copilot.db"))))


_sandbox_path = ContextVar("ap_sandbox_db_path", default=None)


@contextmanager
def isolated_database(path):
    token = _sandbox_path.set(path)
    try:
        yield
    finally:
        _sandbox_path.reset(token)


@contextmanager
def connect(write=False):
    conn = sqlite3.connect(_sandbox_path.get() or DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize():
    with connect(write=True) as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, filename TEXT NOT NULL,
            vendor TEXT, invoice_number TEXT, total REAL, decision TEXT NOT NULL,
            extracted_json TEXT NOT NULL, rules_json TEXT NOT NULL, text_content TEXT,
            reviewer_action TEXT, reviewer_comment TEXT, file_hash TEXT, invoice_date TEXT,
            document BLOB, stage_events TEXT, extraction_method TEXT, model_used TEXT,
            processing_ms REAL
        )""")
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(runs)")}
        if "file_hash" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN file_hash TEXT")
        if "invoice_date" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN invoice_date TEXT")
        if "document" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN document BLOB")
        if "stage_events" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN stage_events TEXT")
        if "extraction_method" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN extraction_method TEXT")
        if "model_used" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN model_used TEXT")
        if "processing_ms" not in columns:
            conn.execute("ALTER TABLE runs ADD COLUMN processing_ms REAL")
        conn.execute("CREATE INDEX IF NOT EXISTS runs_file_hash ON runs(file_hash)")
        conn.execute("""CREATE TABLE IF NOT EXISTS review_actions (
            action_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL, action TEXT NOT NULL, comment TEXT NOT NULL,
            reviewed_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS review_work (
            run_id TEXT PRIMARY KEY REFERENCES runs(run_id),
            status TEXT NOT NULL CHECK(status IN ('open', 'waiting')),
            assignee TEXT CHECK(assignee IN ('controller', 'cfo'))
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS bank_verifications (
            verification_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL REFERENCES runs(run_id), document_hash TEXT NOT NULL,
            vendor_id TEXT NOT NULL, invoice_number TEXT NOT NULL, last4 TEXT NOT NULL,
            master_fingerprint TEXT NOT NULL, actor TEXT NOT NULL, contact TEXT NOT NULL,
            recorded_at TEXT NOT NULL
        )""")
        conn.execute("CREATE INDEX IF NOT EXISTS bank_verifications_run ON bank_verifications(run_id, verification_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS invoice_coding (
            run_id TEXT NOT NULL REFERENCES runs(run_id), line_index INTEGER NOT NULL,
            account TEXT NOT NULL, PRIMARY KEY(run_id,line_index)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS coding_defaults (
            vendor_id TEXT NOT NULL, item_code TEXT NOT NULL, account TEXT NOT NULL,
            PRIMARY KEY(vendor_id,item_code)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS processing_failures (
            failure_id INTEGER PRIMARY KEY AUTOINCREMENT,
            attempted_at TEXT NOT NULL, filename TEXT NOT NULL,
            file_hash TEXT, stage TEXT NOT NULL, message TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS extraction_cache (
            file_hash TEXT NOT NULL, extraction_method TEXT NOT NULL, model_used TEXT NOT NULL,
            extracted_json TEXT NOT NULL, created_at TEXT NOT NULL,
            PRIMARY KEY(file_hash, extraction_method, model_used)
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS extraction_attempts (
            attempt_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
            attempted_at TEXT NOT NULL, extraction_method TEXT NOT NULL, model_used TEXT NOT NULL,
            decision TEXT NOT NULL, extracted_json TEXT NOT NULL, rules_json TEXT NOT NULL, stage_events TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reviewer_corrections (
            correction_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL, field_name TEXT NOT NULL, original_value TEXT,
            corrected_value TEXT NOT NULL, correction_note TEXT NOT NULL, recorded_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reviewer_source_revisions (
            revision_id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(run_id),
            previous_text TEXT NOT NULL, recorded_at TEXT NOT NULL
        )""")
        correction_columns = {row["name"] for row in conn.execute("PRAGMA table_info(reviewer_corrections)")}
        for name, definition in {
            "source_evidence": "TEXT", "previous_decision": "TEXT", "new_decision": "TEXT"
        }.items():
            if name not in correction_columns:
                conn.execute(f"ALTER TABLE reviewer_corrections ADD COLUMN {name} {definition}")
        conn.execute("""CREATE TABLE IF NOT EXISTS evaluations (
            evaluation_id INTEGER PRIMARY KEY AUTOINCREMENT, evaluated_at TEXT NOT NULL,
            extraction_mode TEXT NOT NULL, total_cases INTEGER NOT NULL, processed_cases INTEGER NOT NULL,
            decisions_correct INTEGER NOT NULL, fields_correct INTEGER NOT NULL, fields_total INTEGER NOT NULL,
            confusion_json TEXT NOT NULL, details_json TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_batches (
            batch_id TEXT PRIMARY KEY, pay_date TEXT NOT NULL, currency TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('prepared','scheduled','settled','cancelled')),
            prepared_by TEXT NOT NULL, prepared_at TEXT NOT NULL, released_by TEXT, released_at TEXT,
            settled_by TEXT, settled_at TEXT, settled_date TEXT, cancelled_by TEXT, cancelled_at TEXT
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_date_changes (
            change_id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES payment_batches(batch_id),
            original_date TEXT NOT NULL, new_date TEXT NOT NULL, actor TEXT NOT NULL, recorded_at TEXT NOT NULL
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS payment_items (
            batch_id TEXT NOT NULL REFERENCES payment_batches(batch_id), run_id TEXT NOT NULL REFERENCES runs(run_id),
            vendor_id TEXT NOT NULL, invoice_key TEXT NOT NULL, vendor_name TEXT NOT NULL,
            invoice_number TEXT NOT NULL, bank_last4 TEXT NOT NULL, gross_cents INTEGER NOT NULL,
            discount_cents INTEGER NOT NULL, discount_deadline TEXT, active INTEGER NOT NULL DEFAULT 1,
            remittance_fingerprint TEXT,
            PRIMARY KEY(batch_id, run_id)
        )""")
        if "remittance_fingerprint" not in {row["name"] for row in conn.execute("PRAGMA table_info(payment_items)")}:
            conn.execute("ALTER TABLE payment_items ADD COLUMN remittance_fingerprint TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS active_payment_run ON payment_items(run_id) WHERE active=1")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS active_payment_invoice ON payment_items(vendor_id, invoice_key) WHERE active=1")


def save_run(run, conn=None):
    if conn is None:
        with connect(write=True) as transaction:
            return save_run(run, transaction)
    conn.execute("""INSERT INTO runs
        (run_id,created_at,filename,vendor,invoice_number,total,decision,extracted_json,rules_json,text_content,file_hash,invoice_date,document,stage_events,extraction_method,model_used,processing_ms)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
        run["run_id"], run["created_at"], run["filename"], run.get("vendor"),
        run.get("invoice_number"), run.get("total"), run["decision"],
        json.dumps(run["extracted"]), json.dumps(run["rules"]), run.get("text_content"),
        run.get("file_hash"), run.get("invoice_date"), run.get("document"), json.dumps(run.get("stage_events", [])),
        run.get("extraction_method"), run.get("model_used"), run.get("processing_ms")))

def list_runs(limit=500):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM runs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]


def search_runs(query, limit=6):
    with connect() as conn:
        rows = conn.execute(
            """SELECT run_id, filename, vendor, invoice_number FROM runs
               WHERE instr(lower(coalesce(invoice_number, '')), lower(?)) > 0
                  OR instr(lower(coalesce(vendor, '')), lower(?)) > 0
                  OR instr(lower(filename), lower(?)) > 0
                  OR instr(lower(run_id), lower(?)) > 0
                  OR instr(lower(coalesce(json_extract(extracted_json, '$.po_number.value'), '')), lower(?)) > 0
               ORDER BY created_at DESC LIMIT ?""",
            (query, query, query, query, query, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def pending_review_runs():
    with connect() as conn:
        rows = conn.execute("""
            SELECT runs.*, coalesce(review_work.status, 'open') AS review_status,
                review_work.assignee AS review_assignee FROM runs LEFT JOIN review_work USING(run_id)
            WHERE coalesce(reviewer_action, '') = '' AND decision != 'reject'
              AND (decision = 'review' OR EXISTS (
                  SELECT 1 FROM reviewer_corrections AS correction
                  WHERE correction.run_id = runs.run_id AND correction.previous_decision = 'review'
              ) OR EXISTS (SELECT 1 FROM bank_verifications WHERE bank_verifications.run_id=runs.run_id)
                OR review_work.run_id IS NOT NULL)
            ORDER BY created_at DESC
        """).fetchall()
    return [dict(row) for row in rows]


def completed_reviews(limit=100):
    with connect() as conn:
        return [dict(row) for row in conn.execute("""SELECT runs.*, review_work.assignee AS review_assignee
            FROM runs LEFT JOIN review_work USING(run_id) WHERE reviewer_action IS NOT NULL OR decision='reject'
            ORDER BY created_at DESC LIMIT ?""", (limit,))]


CLERK_LIMIT = 10_000
REVIEW_ROLES = {"clerk": "AP clerk", "controller": "Controller", "cfo": "CFO"}


def clerk_can_decide(row):
    if not 0 < (row["total"] or 0) <= CLERK_LIMIT:
        return False
    risky = {"bank", "urgent_bank_change", "vendor", "duplicate", "possible_duplicate", "currency"}
    return not any(rule["rule"] == "urgent_bank_change" or
                   (rule["rule"] in risky and rule["status"] in {"review", "reject"})
                   for rule in json.loads(row["rules_json"]))


def can_review(row, actor):
    return actor in REVIEW_ROLES and (actor != "clerk" or clerk_can_decide(row)) and (
        not row.get("review_assignee") or actor == row["review_assignee"] or actor == "cfo")


def is_review_case(conn, row):
    return row["decision"] == "review" or (row["decision"] == "approve" and conn.execute(
        "SELECT 1 FROM reviewer_corrections WHERE run_id=? AND previous_decision='review' "
        "UNION ALL SELECT 1 FROM bank_verifications WHERE run_id=? UNION ALL SELECT 1 FROM review_work WHERE run_id=?",
        (row["run_id"], row["run_id"], row["run_id"])
    ).fetchone() is not None)


def latest_bank_verification(conn, run_id):
    row = conn.execute("SELECT * FROM bank_verifications WHERE run_id=? ORDER BY verification_id DESC LIMIT 1",
                       (run_id,)).fetchone()
    return dict(row) if row else None


def handoff_review(run_id, actor, action, comment):
    if actor not in REVIEW_ROLES or not comment.strip():
        raise ValueError("Enter a reason for this handoff.")
    with connect(write=True) as conn:
        row = conn.execute("""SELECT runs.*, review_work.assignee, coalesce(review_work.status,'open') AS work_status
            FROM runs LEFT JOIN review_work USING(run_id) WHERE runs.run_id=?""", (run_id,)).fetchone()
        if not row or row["reviewer_action"] or not is_review_case(conn, row):
            raise ValueError("This invoice is no longer open for a handoff.")
        status, assignee = row["work_status"], row["assignee"]
        if action == "escalate" and actor == "clerk" and not assignee:
            status, assignee, label = "open", "controller", "Escalated to Controller"
        elif action == "escalate" and actor == "controller" and assignee != "cfo":
            status, assignee, label = "open", "cfo", "Escalated to CFO"
        elif action == "request" and status == "open" and (not assignee or actor in {assignee, "cfo"}):
            status, label = "waiting", "Marked waiting for vendor information"
        elif action == "resume" and status == "waiting" and (not assignee or actor in {assignee, "cfo"}):
            status, label = "open", "Returned to active review"
        else:
            raise ValueError("This handoff is unavailable for the current role or status.")
        conn.execute("""INSERT INTO review_work VALUES (?,?,?) ON CONFLICT(run_id) DO UPDATE
            SET status=excluded.status, assignee=excluded.assignee""", (run_id, status, assignee))
        conn.execute("INSERT INTO review_actions(run_id,action,comment,reviewed_at) VALUES(?,?,?,?)",
                     (run_id, label, f"[{REVIEW_ROLES[actor]}] {comment.strip()}", now_iso()))


def add_review_note(run_id, actor, comment):
    if actor not in REVIEW_ROLES or not comment.strip():
        raise ValueError("Write a note before posting it.")
    with connect(write=True) as conn:
        if not conn.execute("SELECT 1 FROM runs WHERE run_id=?", (run_id,)).fetchone():
            raise ValueError("This invoice is unavailable.")
        conn.execute("INSERT INTO review_actions(run_id,action,comment,reviewed_at) VALUES(?,?,?,?)",
                     (run_id, "Discussion note", f"[{REVIEW_ROLES[actor]}] {comment.strip()}", now_iso()))


def save_extraction_attempt(conn, run_id, result, events):
    conn.execute("""INSERT INTO extraction_attempts
        (run_id, attempted_at, extraction_method, model_used, decision, extracted_json, rules_json, stage_events)
        VALUES (?,?,?,?,?,?,?,?)""", (run_id, now_iso(), result["extraction_method"], result["model_used"],
        result["decision"], json.dumps(result["extracted"]), json.dumps(result["rules"]), json.dumps(events)))


def reclassify_blank_invoice(conn, previous, result, events):
    run_id = previous["run_id"]
    save_extraction_attempt(conn, run_id, {
        "extraction_method": previous["extraction_method"] or "local",
        "model_used": previous["model_used"] or "original extraction",
        "decision": previous["decision"],
        "extracted": json.loads(previous["extracted_json"]),
        "rules": json.loads(previous["rules_json"]),
    }, json.loads(previous["stage_events"] or "[]"))
    conn.execute("""UPDATE runs SET decision='reject', extracted_json=?, rules_json=?, text_content=?,
                 vendor=NULL, invoice_number=NULL, invoice_date=NULL, total=NULL, stage_events=?,
                 extraction_method=?, model_used=?, processing_ms=? WHERE run_id=?""",
                 (json.dumps(result["extracted"]), json.dumps(result["rules"]), result["text_content"],
                  json.dumps(events), result["extraction_method"], result["model_used"],
                  result["processing_ms"], run_id))


def extraction_attempts(run_id):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM extraction_attempts WHERE run_id=? ORDER BY attempt_id DESC",
                            (run_id,)).fetchall()
    return [dict(row) for row in rows]


def get_run(run_id):
    with connect() as conn:
        row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    return dict(row) if row else None


def get_run_by_hash(file_hash, extraction_method=None, conn=None):
    if conn is None:
        with connect() as transaction:
            return get_run_by_hash(file_hash, extraction_method, transaction)
    if extraction_method:
        row = conn.execute("SELECT * FROM runs WHERE file_hash=? AND extraction_method=? ORDER BY rowid LIMIT 1", (file_hash, extraction_method)).fetchone()
    else:
        row = conn.execute("SELECT * FROM runs WHERE file_hash=? ORDER BY rowid LIMIT 1", (file_hash,)).fetchone()
    return dict(row) if row else None


def decision_history(conn, vendor_keys, po_number, exclude_run_id=None):
    from rules import _normalize

    conn.create_function("normalize_invoice_key", 1, _normalize, deterministic=True)
    rows = conn.execute("""
        SELECT run_id, file_hash, vendor, invoice_number, invoice_date, total, decision,
               reviewer_action, extracted_json, rules_json
        FROM runs
        WHERE run_id IS NOT ?
          AND (normalize_invoice_key(vendor) IN (SELECT value FROM json_each(?))
            OR (? != '' AND lower(json_extract(extracted_json, '$.po_number.value')) = ?))
          AND (file_hash IS NULL OR file_hash = '' OR rowid = (
              SELECT min(original.rowid) FROM runs AS original WHERE original.file_hash = runs.file_hash
          ))
        ORDER BY rowid
    """, (exclude_run_id, json.dumps(sorted(vendor_keys)),
          (po_number or "").lower(), (po_number or "").lower()))
    return [dict(row) for row in rows]


def get_cached_extraction(file_hash, extraction_method, model_used):
    with connect() as conn:
        row = conn.execute("SELECT extracted_json FROM extraction_cache WHERE file_hash=? AND extraction_method=? AND model_used=?",
                           (file_hash, extraction_method, model_used)).fetchone()
    return json.loads(row["extracted_json"]) if row else None


def cache_extraction(file_hash, extraction_method, model_used, extracted):
    with connect() as conn:
        conn.execute("INSERT OR REPLACE INTO extraction_cache (file_hash,extraction_method,model_used,extracted_json,created_at) VALUES (?,?,?,?,?)",
                     (file_hash, extraction_method, model_used, json.dumps(extracted), now_iso()))


def review_run(run_id, action, comment, *, actor=None):
    if action not in {"Approved by reviewer", "Rejected by reviewer"} or not comment.strip():
        raise ValueError("Choose a disposition and enter a reviewer comment.")
    with connect(write=True) as conn:
        saved = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if not saved or saved["reviewer_action"]:
            raise ValueError("This invoice is missing or already has a final reviewer disposition.")
        if actor is not None:
            work = conn.execute("SELECT * FROM review_work WHERE run_id=?", (run_id,)).fetchone()
            row = dict(saved, review_assignee=work["assignee"] if work else None)
            if not is_review_case(conn, saved) or (work and work["status"] == "waiting") or not can_review(row, actor):
                raise ValueError("This review action requires the assigned reviewer and an open case.")
        if action == "Approved by reviewer":
            from pipeline import recheck_reviewer_approval

            checks = recheck_reviewer_approval(conn, saved, acknowledge_threshold=actor in REVIEW_ROLES)
            conn.execute("UPDATE runs SET rules_json=? WHERE run_id=?", (json.dumps(checks), run_id))
        conn.execute("INSERT INTO review_actions (run_id,action,comment,reviewed_at) VALUES (?,?,?,?)",
                     (run_id, action, comment.strip(), now_iso()))
        conn.execute("UPDATE runs SET reviewer_action=?, reviewer_comment=? WHERE run_id=?",
                     (action, comment.strip(), run_id))


def review_history(run_id):
    with connect() as conn:
        rows = conn.execute("SELECT action,comment,reviewed_at FROM review_actions WHERE run_id=? ORDER BY action_id", (run_id,)).fetchall()
    return [dict(row) for row in rows]


def update_stage_events(run_id, events):
    with connect() as conn:
        conn.execute("UPDATE runs SET stage_events=? WHERE run_id=?", (json.dumps(events), run_id))


def record_failure(filename, file_hash, stage, message):
    with connect() as conn:
        conn.execute("INSERT INTO processing_failures (attempted_at,filename,file_hash,stage,message) VALUES (?,?,?,?,?)",
                     (now_iso(), filename, file_hash, stage, message))


def list_failures(limit=100):
    with connect() as conn:
        rows = conn.execute("SELECT * FROM processing_failures ORDER BY failure_id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]


def record_correction(run_id, field_name, original_value, corrected_value, correction_note):
    with connect() as conn:
        conn.execute("INSERT INTO reviewer_corrections (run_id,field_name,original_value,corrected_value,correction_note,recorded_at) VALUES (?,?,?,?,?,?)",
                     (run_id, field_name, original_value, corrected_value, correction_note, now_iso()))


def apply_correction(run_id, field_name, original_value, corrected_value, correction_note,
                     source_evidence, extracted_json, rules_json, decision, vendor,
                     invoice_number, invoice_date, total, conn):
    """Atomically retain a correction audit record and save the rerun result."""
    apply_corrections(run_id, [(field_name, original_value, corrected_value, source_evidence)], correction_note,
                      extracted_json, rules_json, decision, vendor, invoice_number, invoice_date, total, conn)


def apply_corrections(run_id, edits, note, extracted_json, rules_json, decision, vendor, invoice_number,
                      invoice_date, total, conn, source_text=None):
    timestamp = now_iso()
    previous = conn.execute("SELECT decision,text_content FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if not previous:
        raise ValueError("The invoice run no longer exists.")
    if source_text is not None:
        conn.execute("INSERT INTO reviewer_source_revisions(run_id,previous_text,recorded_at) VALUES(?,?,?)",
                     (run_id, previous["text_content"] or "", timestamp))
    if any(field == "line_items" for field, *_ in edits):
        conn.execute("DELETE FROM invoice_coding WHERE run_id=?", (run_id,))
    conn.executemany("""INSERT INTO reviewer_corrections
        (run_id,field_name,original_value,corrected_value,correction_note,recorded_at,source_evidence,previous_decision,new_decision)
        VALUES (?,?,?,?,?,?,?,?,?)""",
        [(run_id, field, old, new, note, timestamp, quote, previous["decision"], decision)
         for field, old, new, quote in edits])
    conn.execute("""UPDATE runs SET extracted_json=?,rules_json=?,decision=?,vendor=?,invoice_number=?,
        invoice_date=?,total=?,text_content=coalesce(?,text_content) WHERE run_id=?""",
        (extracted_json, rules_json, decision, vendor, invoice_number, invoice_date, total, source_text, run_id))

def list_corrections(limit=1000, run_id=None):
    with connect() as conn:
        rows = conn.execute("""SELECT * FROM reviewer_corrections
            WHERE (? IS NULL OR run_id=?) ORDER BY correction_id DESC LIMIT ?""",
            (run_id, run_id, limit)).fetchall()
    return [dict(row) for row in rows]


def save_evaluation(evaluation):
    with connect() as conn:
        conn.execute("INSERT INTO evaluations (evaluated_at,extraction_mode,total_cases,processed_cases,decisions_correct,fields_correct,fields_total,confusion_json,details_json) VALUES (?,?,?,?,?,?,?,?,?)",
                     (now_iso(), evaluation["extraction_mode"], evaluation["total_cases"], evaluation["processed_cases"],
                      evaluation["decisions_correct"], evaluation["fields_correct"], evaluation["fields_total"],
                      json.dumps(evaluation["confusion"]), json.dumps(evaluation["details"])))


def latest_evaluation():
    with connect() as conn:
        row = conn.execute("SELECT * FROM evaluations ORDER BY evaluation_id DESC LIMIT 1").fetchone()
    if not row:
        return None
    item = dict(row)
    item["confusion"] = json.loads(item.pop("confusion_json"))
    item["details"] = json.loads(item.pop("details_json"))
    return item


def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
