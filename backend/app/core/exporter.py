from __future__ import annotations

from pathlib import Path
from typing import Dict, List, Optional
import fitz  # PyMuPDF

from ..models import DetectionItem, PageInfo, PageType, ReportMetadata, ReportRow
from .balloon_placer import render_balloons_onto_pdf
from .report_generator import generate_inspection_report_pdf, generate_inspection_report_xlsx


def _save_oriented_drawing_pdf(
    src_doc: fitz.Document,
    drawing_page_indices: List[int],
    output_path: Path,
    target_orientation: str,
) -> None:
    """Save drawing pages in the requested orientation ('landscape' or 'portrait') while preserving MediaBox/CropBox."""
    orient = (target_orientation or "landscape").strip().lower()
    draw_doc = fitz.open()
    try:
        for idx in drawing_page_indices:
            draw_doc.insert_pdf(src_doc, from_page=idx, to_page=idx)
            spg = src_doc[idx]
            dpg = draw_doc[-1]
            dpg.set_mediabox(spg.mediabox)
            dpg.set_cropbox(spg.cropbox)
            is_currently_landscape = spg.rect.width >= spg.rect.height
            if orient == "landscape" and not is_currently_landscape:
                # ABB portrait sheets carry 90-deg rotated CAD text; +90 deg CW makes them upright landscape.
                target_rot = (spg.rotation + 90) % 360
            elif orient == "portrait" and is_currently_landscape:
                target_rot = (spg.rotation + 270) % 360
            else:
                target_rot = spg.rotation
            dpg.set_rotation(target_rot)
        draw_doc.save(str(output_path), garbage=3, deflate=True)
    finally:
        draw_doc.close()


def build_combined_pdf(drawing_path: str, report_path: str, output_path: str) -> None:
    """Combine a ballooned drawing PDF and an inspection report PDF into one PDF."""
    combined_doc = fitz.open(drawing_path)
    rep_doc = fitz.open(report_path)
    try:
        combined_doc.insert_pdf(rep_doc)
        combined_doc.save(output_path, garbage=3, deflate=True)
    finally:
        rep_doc.close()
        combined_doc.close()


def export_pdfs(
    input_pdf_path: str,
    output_dir: Path,
    source_filename: str,
    pages: List[PageInfo],
    detections: List[DetectionItem],
    report_rows: List[ReportRow],
    drawing_metadata: Dict[str, str] | None = None,
    report_metadata: Optional[ReportMetadata] = None,
    balloon_scale: float = 1.0,
) -> Dict[str, str]:
    """Generate Separate PDFs (Landscape & Portrait Drawing + Portrait & Landscape Report), Excel (.xlsx), and Combined PDF."""
    output_dir.mkdir(parents=True, exist_ok=True)

    ballooned_full_tmp = output_dir / "_tmp_ballooned_all.pdf"
    ballooned_landscape_path = output_dir / "Ballooned_Production_Drawing_Landscape.pdf"
    ballooned_portrait_path = output_dir / "Ballooned_Production_Drawing_Portrait.pdf"
    report_portrait_path = output_dir / "Dimension_Tolerance_Inspection_Report_Portrait.pdf"
    report_landscape_path = output_dir / "Dimension_Tolerance_Inspection_Report_Landscape.pdf"
    report_xlsx_path = output_dir / "Inspection_Report.xlsx"
    combined_path = output_dir / "Combined_Ballooned_Drawing_and_Report.pdf"

    # 1. Render unified circular/rhombus vector balloons onto a copy of the original PDF
    render_balloons_onto_pdf(
        input_pdf_path,
        str(ballooned_full_tmp),
        detections,
        balloon_scale=balloon_scale,
    )

    # 2. Export drawing pages in both Landscape (default download) and Portrait
    drawing_page_indices = [
        p.page_number - 1
        for p in pages
        if p.page_type != PageType.INSPECTION_REPORT
    ]
    if not drawing_page_indices:
        drawing_page_indices = [p.page_number - 1 for p in pages]

    src_doc = fitz.open(str(ballooned_full_tmp))
    try:
        _save_oriented_drawing_pdf(src_doc, drawing_page_indices, ballooned_landscape_path, "landscape")
        _save_oriented_drawing_pdf(src_doc, drawing_page_indices, ballooned_portrait_path, "portrait")
    finally:
        src_doc.close()

    if ballooned_full_tmp.exists():
        ballooned_full_tmp.unlink()

    # 3. Generate synced ABB Inspection Report PDF in both Portrait (default) & Landscape + Excel (.xlsx)
    generate_inspection_report_pdf(
        str(report_portrait_path),
        source_filename,
        report_rows,
        metadata=drawing_metadata,
        report_meta=report_metadata,
        orientation="portrait",
    )
    generate_inspection_report_pdf(
        str(report_landscape_path),
        source_filename,
        report_rows,
        metadata=drawing_metadata,
        report_meta=report_metadata,
        orientation="landscape",
    )
    generate_inspection_report_xlsx(
        str(report_xlsx_path),
        report_rows,
        report_meta=report_metadata,
    )

    # 4. Generate default Combined PDF (Landscape Drawing + Portrait Inspection Report)
    build_combined_pdf(str(ballooned_landscape_path), str(report_portrait_path), str(combined_path))

    return {
        "combined": str(combined_path),
        "ballooned_drawing": str(ballooned_landscape_path),
        "ballooned_drawing_landscape": str(ballooned_landscape_path),
        "ballooned_drawing_portrait": str(ballooned_portrait_path),
        "inspection_report": str(report_portrait_path),
        "inspection_report_portrait": str(report_portrait_path),
        "inspection_report_landscape": str(report_landscape_path),
        "inspection_report_xlsx": str(report_xlsx_path),
    }
