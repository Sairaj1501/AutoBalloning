from __future__ import annotations

from typing import Dict, List
import fitz  # PyMuPDF

from ..models import CandidateAuditRecord, ExcludedRegionInfo


COLOR_MAP = {
    "accepted": (0.05, 0.65, 0.25),         # Green
    "rejected": (0.85, 0.10, 0.10),         # Red
    "uncertain": (0.90, 0.65, 0.00),        # Yellow / Amber
    "duplicate": (0.58, 0.15, 0.78),        # Purple
    "excluded_region": (0.10, 0.42, 0.85),  # Blue
}


def render_detection_debug_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    candidates: List[CandidateAuditRecord],
    excluded_by_page: Dict[int, List[ExcludedRegionInfo]],
) -> None:
    """Create a visual Detection Debug PDF BEFORE ballooning (Green/Red/Yellow/Blue/Purple overlays)."""
    doc = fitz.open(input_pdf_path)
    try:
        cand_by_page: Dict[int, List[CandidateAuditRecord]] = {}
        for c in candidates:
            cand_by_page.setdefault(c.page_number, []).append(c)

        for idx, page in enumerate(doc):
            pnum = idx + 1
            shape = page.new_shape()

            # 1. Blue regions: excluded title blocks, borders, grid strips, and metadata tables
            for ex in excluded_by_page.get(pnum, []):
                r = fitz.Rect(ex.bbox.x0, ex.bbox.y0, ex.bbox.x1, ex.bbox.y1)
                shape.draw_rect(r)
                shape.finish(
                    color=COLOR_MAP["excluded_region"],
                    fill=COLOR_MAP["excluded_region"],
                    fill_opacity=0.12,
                    width=1.0,
                )

            # 2. Candidate boxes & Purple duplicate markers
            for c in cand_by_page.get(pnum, []):
                r = fitz.Rect(c.bbox.x0, c.bbox.y0, c.bbox.x1, c.bbox.y1)
                if c.outcome == "duplicate":
                    col = COLOR_MAP["duplicate"]
                    shape.draw_rect(r)
                    shape.finish(color=col, width=1.1, dashes="[2 2] 0")
                    # Purple diamond marker at top-right of duplicate bbox
                    mx, my = c.bbox.x1 + 3.0, c.bbox.y0
                    pts = [
                        fitz.Point(mx, my - 4.0),
                        fitz.Point(mx + 4.0, my),
                        fitz.Point(mx, my + 4.0),
                        fitz.Point(mx - 4.0, my),
                    ]
                    shape.draw_polyline(pts + [pts[0]])
                    shape.finish(color=col, fill=col, width=0.8, closePath=True)
                elif c.outcome in ("accepted", "rejected", "uncertain"):
                    col = COLOR_MAP[c.outcome]
                    shape.draw_rect(r)
                    shape.finish(color=col, fill=col, fill_opacity=0.10, width=1.2)

            shape.commit(overlay=True)

            # 3. Legend bar at top-left margin for clear visual inspection
            legend = (
                "DEBUG: [GREEN]=Accepted  [RED]=Rejected  [YELLOW]=Uncertain  "
                "[BLUE]=Excluded Border/Title/Tables  [PURPLE]=Duplicate"
            )
            page.insert_text(
                fitz.Point(8, 10),
                legend,
                fontsize=6.5,
                fontname="helv",
                color=(0.1, 0.1, 0.1),
            )

        doc.save(output_pdf_path, garbage=3, deflate=True)
    finally:
        doc.close()
