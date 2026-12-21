from __future__ import annotations

from pathlib import Path
from typing import Dict, List
import fitz  # PyMuPDF

from ..models import DetectionItem, PageInfo, PageType, ReportRow
from .balloon_placer import render_balloons_onto_pdf
from .report_generator import generate_inspection_report_pdf


def export_pdfs(
    input_pdf_path: str,
    output_dir: Path,
    source_filename: str,
    pages: List[PageInfo],
    detections: List[DetectionItem],
    report_rows: List[ReportRow],
    drawing_metadata: Dict[str, str] | None = None,
) -> Dict[str, str]:
    """Generate Separate PDFs (Ballooned Drawing + Inspection Report) and Combined PDF."""
    output_dir.mkdir(parents=True, exist_ok=True)

    ballooned_full_tmp = output_dir / "_tmp_ballooned_all.pdf"
    ballooned_drawing_path = output_dir / "Ballooned_Production_Drawing.pdf"
    report_path = output_dir / "Dimension_Tolerance_Inspection_Report.pdf"
    combined_path = output_dir / "Combined_Ballooned_Drawing_and_Report.pdf"

    # 1. Render vector balloons onto a copy of the original PDF
    render_balloons_onto_pdf(
        input_pdf_path,
        str(ballooned_full_tmp),
        detections,
    )

    # 2. Keep production drawing pages (or all non-existing-report pages) for Ballooned_Production_Drawing.pdf
    drawing_page_indices = [
        p.page_number - 1
        for p in pages
        if p.page_type != PageType.INSPECTION_REPORT
    ]
    if not drawing_page_indices:
        drawing_page_indices = [p.page_number - 1 for p in pages]

    src_doc = fitz.open(str(ballooned_full_tmp))
    try:
        if drawing_page_indices == list(range(len(src_doc))):
            # Direct clone preserves original PDF MediaBox, CropBox, Rotation, and page objects untouched
            src_doc.save(str(ballooned_drawing_path), garbage=3, deflate=True)
        else:
            draw_doc = fitz.open()
            try:
                for idx in drawing_page_indices:
                    draw_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
                    spg = src_doc[idx]
                    dpg = draw_doc[-1]
                    dpg.set_mediabox(spg.mediabox)
                    dpg.set_cropbox(spg.cropbox)
                    dpg.set_rotation(spg.rotation)
                draw_doc.save(str(ballooned_drawing_path), garbage=3, deflate=True)
            finally:
                draw_doc.close()
    finally:
        src_doc.close()

    if ballooned_full_tmp.exists():
        ballooned_full_tmp.unlink()

    # 3. Generate Dimension & Tolerance Inspection Report PDF
    generate_inspection_report_pdf(str(report_path), source_filename, report_rows, metadata=drawing_metadata)

    # 4. Generate Combined PDF (Ballooned Drawing + Inspection Report)
    combined_doc = fitz.open(str(ballooned_drawing_path))
    rep_doc = fitz.open(str(report_path))
    try:
        combined_doc.insert_pdf(rep_doc)
        combined_doc.save(str(combined_path), garbage=3, deflate=True)
    finally:
        rep_doc.close()
        combined_doc.close()

    return {
        "combined": str(combined_path),
        "ballooned_drawing": str(ballooned_drawing_path),
        "inspection_report": str(report_path),
    }
