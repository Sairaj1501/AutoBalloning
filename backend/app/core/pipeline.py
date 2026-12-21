from __future__ import annotations

from datetime import datetime
from typing import Dict, List, Tuple

from ..models import (
    CandidateAuditRecord,
    DetectionItem,
    ExcludedRegionInfo,
    JobRecord,
    PageType,
    ProcessingStage,
    StageProgress,
)
from ..storage import get_output_dir, save_job
from .balloon_placer import compute_balloon_positions
from .debug_visualizer import render_detection_debug_pdf
from .dimension_detector import detect_dimensions_with_audit
from .exporter import export_pdfs
from .gdt_detector import detect_tolerances_on_page
from .geometry_analyzer import PageGeometryContext, analyze_page_geometry
from .numbering import assign_sequential_numbers
from .ocr_engine import run_ocr_on_pages
from .pdf_analyzer import analyze_pdf
from .report_extractor import extract_existing_report_rows
from .report_generator import build_report_rows, extract_drawing_metadata
from .text_extractor import TextSpan, extract_native_text_spans
from .validator import validate_detections_and_report


STAGE_DEFS = [
    (ProcessingStage.PDF_ANALYSIS, "1. PDF Analysis"),
    (ProcessingStage.TEXT_EXTRACTION, "2. Text Extraction"),
    (ProcessingStage.OCR_PROCESSING, "3. OCR Processing"),
    (ProcessingStage.DIMENSION_DETECTION, "4. Dimension Detection"),
    (ProcessingStage.TOLERANCE_DETECTION, "5. Tolerance & GD&T Detection"),
    (ProcessingStage.NUMBERING, "6. Sequential Numbering"),
    (ProcessingStage.REPORT_GENERATION, "7. Report Generation"),
    (ProcessingStage.VALIDATION, "8. Validation & Export"),
]


def init_stages() -> List[StageProgress]:
    return [StageProgress(stage=s, label=lbl, status="pending") for s, lbl in STAGE_DEFS]


def _set_stage(job: JobRecord, stage: ProcessingStage, status: str, pct: int, detail: str = "") -> None:
    job.current_stage = stage
    job.progress_percent = pct
    job.updated_at = datetime.now().isoformat(timespec="seconds")
    for st in job.stages:
        if st.stage == stage:
            st.status = status
            st.detail = detail
    save_job(job)


def run_detection_and_debug_stage(
    job: JobRecord, pdf_path: str
) -> Tuple[List[DetectionItem], Dict[int, PageGeometryContext], List[TextSpan], List[int], List[str]]:
    """
    Steps 1-5 (PRE-BALLOONING): Analyze PDF, extract text/OCR, apply sheet template ROI,
    detect GD&T and dimensions, and emit Detection_Debug.pdf BEFORE any balloons are placed.
    """
    extra_warnings: List[str] = []

    # 1. PDF Analysis
    _set_stage(job, ProcessingStage.PDF_ANALYSIS, "running", 10, "Classifying pages & geometry...")
    pages = analyze_pdf(pdf_path)
    job.pages = pages
    job.page_count = len(pages)
    drawing_pages = [p.page_number for p in pages if p.page_type == PageType.PRODUCTION_DRAWING]
    report_pages = [p.page_number for p in pages if p.page_type == PageType.INSPECTION_REPORT]
    _set_stage(
        job,
        ProcessingStage.PDF_ANALYSIS,
        "completed",
        20,
        f"{len(pages)} page(s): {len(drawing_pages)} drawing, {len(report_pages)} report",
    )

    # 2. Native Text Extraction
    _set_stage(job, ProcessingStage.TEXT_EXTRACTION, "running", 28, "Extracting PyMuPDF text spans & angles...")
    target_pages = drawing_pages if drawing_pages else [p.page_number for p in pages]
    spans: List[TextSpan] = extract_native_text_spans(pdf_path, target_pages)
    _set_stage(job, ProcessingStage.TEXT_EXTRACTION, "completed", 36, f"Extracted {len(spans)} native text spans")

    # 3. OCR Processing (when required)
    scanned_pages = [p.page_number for p in pages if p.is_scanned]
    if scanned_pages:
        _set_stage(job, ProcessingStage.OCR_PROCESSING, "running", 44, f"Running local OCR on page(s) {scanned_pages}...")
        ocr_spans, ocr_warnings = run_ocr_on_pages(pdf_path, scanned_pages)
        spans.extend(ocr_spans)
        extra_warnings.extend(ocr_warnings)
        _set_stage(job, ProcessingStage.OCR_PROCESSING, "completed", 52, f"OCR extracted {len(ocr_spans)} spans")
    else:
        _set_stage(job, ProcessingStage.OCR_PROCESSING, "skipped", 52, "Vector text present; OCR not required")

    # 4. Template-Based ROI & GD&T Detection FIRST
    _set_stage(job, ProcessingStage.TOLERANCE_DETECTION, "running", 60, "Identifying sheet template & GD&T frames...")
    geom_contexts: Dict[int, PageGeometryContext] = {}
    tol_detections: List[DetectionItem] = []
    consumed_by_gdt = set()
    audit_records: List[CandidateAuditRecord] = []
    excluded_by_page: Dict[int, List[ExcludedRegionInfo]] = {}

    for pnum in target_pages:
        ctx = analyze_page_geometry(pdf_path, pnum, spans)
        geom_contexts[pnum] = ctx
        excluded_by_page[pnum] = ctx.excluded_regions

        # Persist detected template & exclusion metadata onto PageInfo
        for pinfo in job.pages:
            if pinfo.page_number == pnum:
                pinfo.template_name = ctx.template_name
                pinfo.drawing_grid_bounds = ctx.inner_frame
                pinfo.title_block_bounds = ctx.title_block_bounds
                pinfo.excluded_regions = ctx.excluded_regions

        tols, consumed = detect_tolerances_on_page(spans, ctx)
        tol_detections.extend(tols)
        consumed_by_gdt.update(consumed)
        for t in tols:
            audit_records.append(
                CandidateAuditRecord(
                    id=t.id,
                    page_number=t.page_number,
                    raw_text=t.raw_text,
                    normalized_value=t.tolerance,
                    bbox=t.bbox,
                    angle=t.angle,
                    source=t.source,
                    classification=t.category or "Tolerance/GD&T characteristic",
                    unit=t.unit,
                    outcome="accepted",
                    confidence=t.confidence,
                    reason=f"Accepted: {t.classification} ({t.tolerance})",
                )
            )

    _set_stage(
        job,
        ProcessingStage.TOLERANCE_DETECTION,
        "completed",
        68,
        f"Detected {len(tol_detections)} GD&T/tolerance characteristics",
    )

    # 5. Hybrid Dimension Detection + Audit Log
    _set_stage(job, ProcessingStage.DIMENSION_DETECTION, "running", 76, "Detecting dimensions with engineering context...")
    all_detections: List[DetectionItem] = list(tol_detections)
    dim_count = 0
    for pnum in target_pages:
        dims_and_linked, dim_audits = detect_dimensions_with_audit(spans, geom_contexts[pnum], consumed_by_gdt)
        dim_count += sum(1 for d in dims_and_linked if d.type.value == "Dim")
        all_detections.extend(dims_and_linked)
        audit_records.extend(dim_audits)

    job.debug_candidates = audit_records
    out_dir = get_output_dir(job.job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    debug_pdf_path = out_dir / "Detection_Debug.pdf"
    render_detection_debug_pdf(pdf_path, str(debug_pdf_path), audit_records, excluded_by_page)
    job.outputs["debug_pdf"] = str(debug_pdf_path)

    _set_stage(
        job,
        ProcessingStage.DIMENSION_DETECTION,
        "completed",
        84,
        f"Detected {dim_count} dimension callouts & generated Detection_Debug.pdf",
    )

    return all_detections, geom_contexts, spans, report_pages, extra_warnings


def run_processing_pipeline(job: JobRecord, pdf_path: str) -> JobRecord:
    """Execute the full 8-stage local processing pipeline on an uploaded engineering PDF."""
    try:
        all_detections, geom_contexts, spans, report_pages, extra_warnings = run_detection_and_debug_stage(
            job, pdf_path
        )

        # 6. Sequential Numbering & Collision-Free Balloon Placement
        _set_stage(job, ProcessingStage.NUMBERING, "running", 88, "Assigning 1..N & T1..Tn and optimizing balloon placement...")
        numbered = assign_sequential_numbers(all_detections, job.pages)
        page_sizes = {p.page_number: (p.width, p.height) for p in job.pages}
        overlap_count = compute_balloon_positions(numbered, page_sizes, geom_contexts, spans)
        job.detections = numbered
        _set_stage(
            job,
            ProcessingStage.NUMBERING,
            "completed",
            92,
            f"Numbered {sum(1 for d in numbered if d.balloon_no)} items ({overlap_count} placement warnings)",
        )

        # 7. Report Generation
        _set_stage(job, ProcessingStage.REPORT_GENERATION, "running", 95, "Building 8-column inspection report...")
        if report_pages:
            existing_rows = extract_existing_report_rows(pdf_path, report_pages)
            if existing_rows:
                extra_warnings.append(
                    f"Existing inspection report found on page(s) {report_pages} ({len(existing_rows)} rows). "
                    "Verify numbering alignment in Review Drawing."
                )
        report_rows = build_report_rows(job.detections)
        job.report_rows = report_rows
        job.drawing_metadata = extract_drawing_metadata(spans, job.filename, job.pages, geom_contexts)
        out_dir = get_output_dir(job.job_id)
        exported = export_pdfs(
            pdf_path,
            out_dir,
            job.filename,
            job.pages,
            job.detections,
            job.report_rows,
            drawing_metadata=job.drawing_metadata,
        )
        job.outputs.update(exported)
        _set_stage(job, ProcessingStage.REPORT_GENERATION, "completed", 98, "Generated ballooned PDF & report PDFs")

        # 8. Validation
        _set_stage(job, ProcessingStage.VALIDATION, "running", 99, "Cross-validating drawing & report...")
        job.validation = validate_detections_and_report(
            job.detections, job.report_rows, overlap_count, extra_warnings
        )
        _set_stage(job, ProcessingStage.VALIDATION, "completed", 100, "Validation complete")

        job.current_stage = ProcessingStage.COMPLETED
        job.progress_percent = 100
        job.updated_at = datetime.now().isoformat(timespec="seconds")
        save_job(job)
        return job

    except Exception as exc:
        job.current_stage = ProcessingStage.FAILED
        job.error_message = str(exc)
        job.updated_at = datetime.now().isoformat(timespec="seconds")
        save_job(job)
        return job


def rebuild_outputs_after_edit(job: JobRecord, pdf_path: str, renumber: bool = False) -> JobRecord:
    """Recompute balloons, report rows, PDFs, and validation after manual user edits."""
    if renumber:
        job.detections = assign_sequential_numbers(job.detections, job.pages, preserve_manual_numbers=False)

    page_sizes = {p.page_number: (p.width, p.height) for p in job.pages}
    geom_contexts: Dict[int, PageGeometryContext] = {}
    for p in job.pages:
        ctx = analyze_page_geometry(pdf_path, p.page_number, [])
        # Preserve stored template exclusions from initial detection pass
        if p.excluded_regions:
            ctx.excluded_regions = list(p.excluded_regions)
            ctx.excluded_zones = [er.bbox for er in p.excluded_regions]
        if p.drawing_grid_bounds:
            ctx.inner_frame = p.drawing_grid_bounds
        geom_contexts[p.page_number] = ctx

    overlap_count = compute_balloon_positions(job.detections, page_sizes, geom_contexts)
    job.report_rows = build_report_rows(job.detections)

    out_dir = get_output_dir(job.job_id)
    if not job.drawing_metadata:
        job.drawing_metadata = extract_drawing_metadata([], job.filename, job.pages, geom_contexts)
    exported = export_pdfs(
        pdf_path,
        out_dir,
        job.filename,
        job.pages,
        job.detections,
        job.report_rows,
        drawing_metadata=job.drawing_metadata,
    )
    # Invalidate cached landscape exports after manual edit so next landscape download regenerates cleanly
    for lk in ("combined_landscape", "ballooned_drawing_landscape"):
        job.outputs.pop(lk, None)
    job.outputs.update(exported)
    job.validation = validate_detections_and_report(job.detections, job.report_rows, overlap_count)
    job.updated_at = datetime.now().isoformat(timespec="seconds")
    save_job(job)
    return job
