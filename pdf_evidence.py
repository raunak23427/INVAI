import fitz


def highlighted_pdf(pdf_bytes: bytes, extracted: dict) -> tuple[bytes, int]:
    """Return a review-only PDF copy with extracted evidence text highlighted."""
    document = fitz.open(stream=pdf_bytes, filetype="pdf")
    annotations = 0

    def mark(evidence, confidence=1.0):
        nonlocal annotations
        if not evidence:
            return
        rgb = (1.0, 0.58, 0.2) if confidence < 0.85 else (1.0, 0.9, 0.15)
        for page in document:
            quads = page.search_for(evidence, quads=True)
            if quads:
                annotation = page.add_highlight_annot(quads[:4])
                annotation.set_colors(stroke=rgb)
                annotation.update(opacity=0.35)
                annotations += 1

    for name, value in extracted.items():
        if name == "line_items":
            for item in value:
                mark(item.get("evidence"))
            continue
        if isinstance(value, dict):
            mark(value.get("evidence"), value.get("confidence", 1.0))
    result = document.tobytes()
    document.close()
    return result, annotations

def page_count(pdf_bytes: bytes) -> int:
    with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
        return document.page_count


def preview_page(pdf_bytes: bytes, index: int, max_dimension: int = 1400) -> bytes:
    """Render a single page for browsers without an embedded PDF viewer."""
    with fitz.open(stream=pdf_bytes, filetype="pdf") as document:
        page = document[index]
        scale = min(max_dimension / 700, max_dimension / max(page.rect.width, page.rect.height))
        return page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False).tobytes("png")
