import io
import re
from collections import Counter

from extract import extract_invoice, preserves_ocr_evidence, table_reconciles, validate_extraction_evidence


FIELDS = ("vendor", "invoice_number", "invoice_date", "po_number", "currency", "subtotal", "tax", "total", "bank_last4")


def reread_rows(document, original, po_codes):
    """Read horizontally aligned scan rows and flag narrow, reviewer-confirmed SKU substitutions."""
    import fitz
    import pytesseract
    from PIL import Image, ImageOps

    pages = original.split("\f")
    substitutions = []
    try:
        with fitz.open(stream=document, filetype="pdf") as pdf:
            if len(pdf) > 12:
                raise ValueError("Automatic table reread supports up to 12 pages. Verify individual fields or request a clearer copy.")
            if len(pages) != len(pdf):
                raise ValueError("The saved OCR pages cannot be aligned to the document. Request a clearer copy.")
            for index, page in enumerate(pdf):
                if page.get_text().strip():
                    continue
                image = page.get_pixmap(matrix=fitz.Matrix(3, 3), colorspace=fitz.csGRAY, alpha=False)
                with Image.open(io.BytesIO(image.tobytes("png"))) as source:
                    aligned = pytesseract.image_to_string(ImageOps.autocontrast(source), config="--psm 6", timeout=15)
                in_table = False
                output = []
                for line in aligned.splitlines():
                    if re.match(r"^\s*(?:sku|item code)\s+description\b", line, re.I):
                        in_table = True
                    if re.match(r"^\s*(?:subtotal|tax|invoice total|total)\b", line, re.I):
                        in_table = False
                    match = re.match(r"^(\s*)\$(\d[\w-]*)(?=\s)", line) if in_table else None
                    if match and (candidate := "S" + match[2]) in po_codes:
                        corrected = match[1] + candidate + line[match.end():]
                        substitutions.append((index + 1, line.strip(), corrected.strip()))
                        line = corrected
                    output.append(line)
                revised = "\n".join(output)
                if revised.strip() and preserves_ocr_evidence(pages[index], revised):
                    pages[index] = revised
                else:
                    substitutions = [item for item in substitutions if item[0] != index + 1]
    except (pytesseract.TesseractNotFoundError, RuntimeError) as error:
        raise ValueError("A local OCR reread could not finish. Use saved PDF evidence or request a clearer copy.") from error
    return "\n\f\n".join(pages), substitutions


def suggested_repairs(row, current, issues, text, substitutions=()):
    candidate = extract_invoice(text, issuer_names=(row["vendor"],) if row["vendor"] else ())
    invalid = {issue["field"] for issue in validate_extraction_evidence(candidate, text)}
    fields = {}
    for name in FIELDS:
        field = getattr(candidate, name)
        if (name in issues and name not in invalid and field.value is not None and field.evidence
                and field.evidence in text and field.confidence >= .85):
            fields[name] = (field.value, field.evidence)
    table = []
    if "line_items" in issues and table_reconciles(candidate) and not any(key.startswith("line_items") for key in invalid):
        def signature(items):
            return Counter((item.item_code, item.description, item.quantity, item.unit_price, item.amount) for item in items)
        checked = current.model_copy(deep=True)
        broken = {issue["field"] for issue in validate_extraction_evidence(checked, row["text_content"] or "")}
        verified_rows = [item for index, item in enumerate(checked.line_items)
                         if item.source_page is not None and f"line_items[{index}]" not in broken]
        if (signature(verified_rows) <= signature(candidate.line_items)
                and signature(candidate.line_items) != signature(current.line_items)):
            table = candidate.line_items
    return {"fields": fields, "table": table, "text": text, "substitutions": substitutions}
