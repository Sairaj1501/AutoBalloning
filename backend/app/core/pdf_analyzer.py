from __future__ import annotations

from typing import List
import fitz  # PyMuPDF

from ..models import PageInfo, PageType


REPORT_KEYWORDS = (
    "balloon no",
    "inspection report",
    "min limit",
    "max limit",
    "nominal",
    "classification",
    "characteristic",
)

DRAWING_KEYWORDS = (
    "drawing no",
    "sheet no",
    "scale",
    "iso 2768",
    "surface treatment",
    "abb",
    "revisions",
    "material",
    "proprietary",
)


def analyze_pdf(pdf_path: str) -> List[PageInfo]:
    """Analyze every page of the PDF for dimensions, orientation, vector/raster content, and page type."""
    doc = fitz.open(pdf_path)
    pages: List[PageInfo] = []

    try:
        for idx, page in enumerate(doc):
            rect = page.rect
            text = page.get_text("text") or ""
            text_lower = text.lower()
            words = page.get_text("words") or []
            images = page.get_images(full=True) or []
            drawings = page.get_drawings() or []

            native_text_count = len(words)
            image_count = len(images)
            drawing_count = len(drawings)

            # A page needs OCR if it has very little native text (either raster-scanned or vector-outlined CAD text)
            is_scanned = native_text_count < 15

            # Classify page type
            report_hits = sum(1 for kw in REPORT_KEYWORDS if kw in text_lower)
            drawing_hits = sum(1 for kw in DRAWING_KEYWORDS if kw in text_lower)

            if report_hits >= 3 and drawing_hits < 2:
                page_type = PageType.INSPECTION_REPORT
            elif drawing_count > 40 or drawing_hits >= 2 or is_scanned:
                page_type = PageType.PRODUCTION_DRAWING
            elif native_text_count > 80 and drawing_count < 20:
                page_type = PageType.TECHNICAL_NOTES
            elif drawing_count > 10:
                page_type = PageType.PRODUCTION_DRAWING
            else:
                page_type = PageType.SUPPORTING

            mb = page.mediabox
            cb = page.cropbox
            pages.append(
                PageInfo(
                    page_number=idx + 1,
                    width=float(rect.width),
                    height=float(rect.height),
                    rotation=int(page.rotation or 0),
                    mediabox=[float(mb.x0), float(mb.y0), float(mb.x1), float(mb.y1)],
                    cropbox=[float(cb.x0), float(cb.y0), float(cb.x1), float(cb.y1)],
                    aspect_ratio=round(float(rect.width) / max(1.0, float(rect.height)), 6),
                    page_type=page_type,
                    is_scanned=is_scanned,
                    native_text_count=native_text_count,
                    image_count=image_count,
                )
            )
    finally:
        doc.close()

    return pages
