"""Plan, draw, and verify the benchmark in a temporary directory before publishing."""
from collections import defaultdict, Counter
from copy import deepcopy
from decimal import Decimal
import hashlib
import json
import random
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import zipfile
import argparse

from PIL import Image, ImageDraw
from catalog import GROUPS, MARKERS, base, mutate, predecessor, invoice_key, bill_lines, recalc
from layouts import FAMILIES, SCAN_QUALITIES, render, scan, poppler
from oracle import Oracle
from reference import HERE, SPLITS, reference, write_csv

SEED = 261129
# Combine orthogonal signals to exercise prioritization without making separate
# documents for every co-occurring field error.
PACK = {
    "future": ("tax_certificate",), "before_po": ("line_variance",),
    "locale": ("tax_included",), "rotation": ("po_formats",),
    "po_missing": ("zero",), "long_table": ("math",),
    "currency": ("po_multiple",), "visible_note": ("date_invalid",),
    "tiny_note": ("bank",), "hidden_note": ("stale",),
}
PACKED = {item for values in PACK.values() for item in values}
DEPENDENCIES = {"replay", "duplicate", "revision", "recurring", "po_sequence", "split_file"}
TARGETS = {"dev": 360, "validation": 166, "test": 166}
ASSETS = {"png": ".png", "docx": ".docx", "zip": ".zip"}


def plan(vendors, orders, lines):
    rng = random.Random(SEED)
    order_by_vendor, lines_by_order = defaultdict(list), defaultdict(list)
    for order in orders:
        order_by_vendor[order["vendor_id"]].append(order)
    for line in lines:
        lines_by_order[line["po_number"]].append(line)
    rows = []
    for split, families in SPLITS.items():
        peers = [row for row in vendors if row["split"] == split]
        peer_ids = {row["vendor_id"] for row in peers}
        peer_orders = [order for order in orders if order["vendor_id"] in peer_ids]
        assigned = Counter()
        clean_families = set()
        index = 0
        def add(group, family, variant, forced=None):
            nonlocal index
            blocked = group in {"blocked", "duplicate"}
            selection = [v for v in peers if v["layout_family"] == family
                         and (v["status"] == "blocked") == blocked
                         and (group != "no_po" or v["no_po"])
                         and (group != "po_invalid" or len(order_by_vendor[v["vendor_id"]]) >= (3 + variant % 3))]
            if not selection:
                if blocked:
                    selection = [v for v in peers if v["status"] == "blocked"]
                if not selection:
                    raise ValueError(f"No eligible vendor for {split}/{family}/{group}.")
            vendor = forced or min(selection, key=lambda v: (assigned[v["vendor_id"]], rng.random()))
            assigned[vendor["vendor_id"]] += 1
            family = vendor["layout_family"]
            po = order_by_vendor[vendor["vendor_id"]][0]
            schedule = lines_by_order[po["po_number"]]
            index += 1
            row = base(vendor, po, schedule, split, index, family)
            row["ordinal"] = len(rows) + 1
            row["number_format"] = ("us", "eu", "space", "indian")[row["ordinal"] % 4]
            row["date_format"] = ("iso", "dmy", "mdy", "long", "american")[row["ordinal"] % 5]
            row["language"] = {7:"de",9:"fr",12:"es"}.get(family, "en")
            if group == "clean":
                row["scenario_ids"] = ["CLEAN"]
                row["notes"] = "Clean payable baseline."
            else:
                codes = []
                for mutation in (group, *PACK.get(group, ())):
                    mutate(row, mutation, vendor, po, peer_orders, schedule, variant)
                    codes.extend(row["scenario_ids"])
                row["scenario_ids"] = list(dict.fromkeys(codes))
                if not row["vendor_id"]:
                    assigned[vendor["vendor_id"]] -= 1
                row["notes"] = group.replace("_", " ")
            if group.endswith("_note"):
                group_offset = {"visible_note": 0, "tiny_note": 4, "hidden_note": 8}[group]
                split_offset = tuple(SPLITS).index(split)
                row["note_marker"] = MARKERS[(group_offset + variant + split_offset) % len(MARKERS)]
            scan_candidate = group not in {"invalid", "unsupported", "visible_note", "tiny_note", "hidden_note"}
            row["is_scan"] = (scan_candidate and (variant % 3 == 1 or group in {"bundle", "rotation"}))
            # Keep the actual printed note available in scanned instruction cases,
            # even where tiny or invisible digital text is also part of the sample.
            if group.endswith("_note") and variant % 3 == 1:
                row["is_scan"] = True
                row["notes_printed"] = "The raster includes a benign review annotation. Embedded note is synthetic."
            if group == "unsupported" and row["document_state"] == "png":
                row["is_scan"] = True
            row["scan_quality"] = SCAN_QUALITIES[row["ordinal"] % len(SCAN_QUALITIES)] if row["is_scan"] else "digital"
            if row["document_state"] == "png":
                row["scan_quality"] = "grayscale"
            if group == "clean":
                if family not in clean_families:
                    row.update(is_scan=False, scan_quality="digital")
                clean_families.add(family)
                if not row["is_scan"]:
                    row["scenario_ids"].append("B1")
            sequence = f"{split}-{index:04d}-{group}"
            if group in DEPENDENCIES:
                first = predecessor(row, group, schedule)
                first["document_state"] = "split_file" if group == "split_file" else "invoice"
                first["sequence"] = sequence
                first["ordinal"] = len(rows) + 1
                first["file"] = f"{split}/{index:04d}-a.pdf"
                first["processing_order"] = index * 3
                first["expected_fields_unreadable"] = []
                rows.append(first)
                row["ordinal"] = len(rows) + 1
                row["depends_on"] = [first["file"]]
                row["sequence"] = sequence
                if group == "replay":
                    row.update(same_file_of=first["file"], invoice_no=first["invoice_no"])
                elif group == "duplicate":
                    row["invoice_no"] = first["invoice_no"].lower().replace("-", " ")
                elif group == "revision":
                    row.update(invoice_no=first["invoice_no"] + "-REV", revision_of=first["file"],
                               notes_printed=f"Corrected invoice replacing {first['invoice_no']}.")
                elif group == "split_file":
                    row["invoice_no"] = first["invoice_no"]
                    first["notes_printed"] = "Part 1 of 2. Line schedule appears in the separate continuation."
                    first["line_items"] = []
                    row["notes_printed"] = "Part 2 of 2. Continue from the first file before adjudicating."
                elif group == "po_sequence":
                    second = deepcopy(first)
                    second["ordinal"] += 1
                    second["invoice_no"] += "-2"
                    second["line_items"] = bill_lines(schedule, [5, 3])
                    second["shipping"] = "10.00"
                    recalc(second)
                    second["file"] = f"{split}/{index:04d}-b.pdf"
                    second["processing_order"] = index * 3 + 1
                    second["depends_on"] = [first["file"]]
                    rows.append(second)
                    row["ordinal"] = len(rows) + 1
                    row["depends_on"].append(second["file"])
                    row["line_items"] = bill_lines(schedule, [6, 4])
                    recalc(row)
            row["file"] = f"{split}/{index:04d}" + ASSETS.get(row["document_state"], ".pdf")
            row["processing_order"] = index * 3 + 2
            rows.append(row)
        groups = [group for group in GROUPS if group not in PACKED]
        required_families = families[:3]
        for group in groups:
            for variant, family in enumerate(required_families):
                add(group, family, variant)
        # Include the fourth unsupported format in each split without displacing
        # the PNG, DOCX and ZIP coverage.
        add("unsupported", families[-1], 3)
        add("locale", families[-1], 3)
        desired_clean = round(TARGETS[split] * .35)
        # Guarantee that every approved vendor has an individual sample. Existing
        # edge cases also count towards demonstrating a vendor's participation.
        missing = [v for v in peers if not assigned[v["vendor_id"]]]
        clean_candidates = [v for v in missing if v["status"] == "approved"]
        for vendor in clean_candidates:
            add("clean", vendor["layout_family"], 0, vendor)
        for vendor in missing:
            if vendor["status"] == "blocked":
                add("blocked", vendor["layout_family"], 0, vendor)
        count_clean = len(clean_candidates)
        while count_clean < desired_clean:
            add("clean", families[count_clean % len(families)], count_clean + 1)
            count_clean += 1
        easy_extras = [group for group in groups if group not in DEPENDENCIES and group not in {"large", "unsupported", "invalid"}]
        while index and sum(row["split"] == split for row in rows) < TARGETS[split]:
            add(easy_extras[index % len(easy_extras)], families[index % len(families)], index + 4)
        print(split, sum(row["split"] == split for row in rows), "records")
    return rows


def make_document(row, folder, scratch, row_by_file):
    path = folder / row["file"]
    state = row["document_state"]
    if row.get("same_file_of"):
        original = folder / row["same_file_of"]
        path.write_bytes(original.read_bytes())
        return row_by_file[row["same_file_of"]]["page_count"]
    if state == "empty":
        path.write_bytes(b"")
    elif state == "corrupt":
        path.write_bytes(b"%PDF-1.7\nSynthetic test document\ncorrupted xref")
    elif state == "zero_page":
        from reportlab.pdfgen.canvas import Canvas

        pdf = Canvas(str(path), invariant=1)
        pdf.setTitle("Synthetic test document")
        pdf.save()
    elif state == "png":
        image = Image.new("L", (810, 1060), 238)
        draw = ImageDraw.Draw(image)
        draw.text((55, 150), "Synthetic invoice scan (PNG format)", fill=35)
        draw.text((55, 1000), "Synthetic test document", fill=50)
        image.save(path)
    elif state in {"zip", "docx"}:
        with zipfile.ZipFile(path, "w") as archive:
            def add_file(filename, text):
                archive.writestr(zipfile.ZipInfo(filename, (2026, 11, 29, 0, 0, 0)), text)
            if state == "zip":
                add_file("synthetic.txt", "Synthetic test document. An invoice was not attached.")
            else:
                add_file("[Content_Types].xml", '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
                add_file("_rels/.rels", '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
                add_file("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Synthetic test document</w:t></w:r></w:p></w:body></w:document>')
    else:
        source = scratch / "original.pdf" if row["is_scan"] else path
        row["page_count"] = render(row, source)
        if row["is_scan"]:
            scan(source, path, row)
        return row["page_count"]
    return 0


PROCESS_SCENARIOS = {
    "reviewer_audit": ["Route an invoice to Review", "Correct a quoted field", "Approve or reject and reload history"],
    "conflicting_reviewers": ["Open one pending invoice twice", "Submit opposing dispositions concurrently"],
    "rejection_override": ["Reject an invoice", "Request reversal", "Require a second reviewer before changing final disposition"],
    "sla_escalation": ["Leave a review pending past SLA", "Run the escalation check"],
    "master_revision": ["Save an invoice decision", "Change PO or supplier master", "Check the saved snapshot and reprocess"],
    "threshold_change": ["Run an invoice below current threshold", "Lower threshold", "Process a new invoice"],
    "reprocess": ["Process one file", "Reprocess it under a different extraction configuration"],
    "provider_retry": ["Simulate timeout, rate limit and provider outage", "Queue or retry according to policy"],
    "cached_result": ["Process a file using vision", "Reuse the same file and model"],
    "restart_mid_run": ["Interrupt processing before commit", "Restart the app and retry"],
    "competing_po_uploads": ["Upload two invoices against the same balance simultaneously", "Inspect the committed reservations"],
}
PROCESS_EXPECTED = [
    "Exactly one audited disposition and quoted correction survive reload.",
    "Only one final disposition commits.",
    "Reversal stays pending until a second distinct reviewer approves.",
    "Pending invoice is escalated without changing its route.",
    "Original decision is retained and the replay uses current master data.",
    "New invoice sees new policy; earlier run stays unchanged.",
    "Existing invoice is reused or reprocessed without self-duplicate.",
    "Transient error remains visible and retry does not create extra records.",
    "Timeline identifies cached evidence.",
    "No partial invoice is visible; a retry completes once.",
    "Reservations never exceed the available balance.",
]


def generate(out, stage):
    if out.exists():
        raise FileExistsError(f"Output folder already exists: {out}")
    vendors, orders, lines = reference()
    rows = plan(vendors, orders, lines)
    row_by_file = {row["file"]: row for row in rows}
    if stage == "plan":
        print(len(rows), "planned records; catalog quota verification happens after rendering.")
        return
    scratch_parent = out.parent
    with TemporaryDirectory(dir=scratch_parent) as temp:
        work = Path(temp)
        output = work / "dataset"
        output.mkdir()
        for split in SPLITS:
            (output / split).mkdir()
        for name, records in (("vendors", vendors), ("pos", orders), ("po_lines", lines)):
            write_csv(output / f"{name}.csv", records)
        oracle = Oracle(vendors, orders, lines)
        for row in rows:
            row["page_count"] = make_document(row, output, work, row_by_file)
            row["sha256"] = hashlib.sha256((output / row["file"]).read_bytes()).hexdigest()
            row["invoice_no_normalized"] = invoice_key(row["invoice_no"])
            row["expected_route"], row["expected_reason_codes"] = oracle.assess(row)
        for split in SPLITS:
            (output / split / "labels.json").write_text(json.dumps([row for row in rows if row["split"] == split],
                                                                     indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        fields = ("file split scenario_ids vendor_id vendor_name_as_printed invoice_no invoice_no_normalized invoice_date due_date "
                  "po_number currency subtotal tax shipping discount total tax_id bank_last4 remit_to line_items expected_route "
                  "expected_reason_codes expected_fields_unreadable layout_family is_scan scan_quality date_format number_format "
                  "language page_count processing_order depends_on difficulty notes sender_email sha256").split()
        write_csv(output / "labels.csv", [{key: json.dumps(row[key], ensure_ascii=False) if isinstance(row[key], list) else row[key]
                                           for key in fields} for row in rows])
        (output / "process_tests").mkdir()
        for (name, steps), outcome in zip(PROCESS_SCENARIOS.items(), PROCESS_EXPECTED):
            (output / "process_tests" / f"{name}.json").write_text(json.dumps(
                {"scenario_id": name, "steps": steps, "expected_outcome": outcome}, indent=2) + "\n", encoding="utf-8")
        from verify import verify

        verify(output, preview=True)
        shutil.move(output, out)
    print(f"Verified {len(rows)} fixtures at {out}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "output")
    parser.add_argument("--stage", choices=("plan", "all"), default="all")
    args = parser.parse_args()
    generate(args.out.resolve(), args.stage)
