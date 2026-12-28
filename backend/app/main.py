from __future__ import annotations

from datetime import datetime
import mimetypes
import uuid
from pathlib import Path
from typing import List

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")

from .core.dimension_detector import compute_min_max_limits, evaluate_supplier_remark
from .core.engineering_notes_detector import default_checking_method, resolve_obs_surface_code
from .core.exporter import build_combined_pdf, export_pdfs
from .core.iso2768 import lookup_iso2768_t2_tolerance, lookup_iso2768_tolerance, parse_iso2768_designation
from .core.pipeline import init_stages, rebuild_outputs_after_edit, run_processing_pipeline
from .core.report_generator import (
    evaluate_supplier_remark_for_row,
    infer_report_unit,
    init_report_metadata_from_drawing,
    strip_unit_for_report,
)
from .models import (
    CandidateAuditRecord,
    DetectionCreateRequest,
    DetectionItem,
    DetectionStatus,
    DetectionType,
    DetectionUpdateRequest,
    JobRecord,
    ReportMetadata,
    ReportRow,
)
from .storage import delete_job, ensure_storage_dirs, get_output_dir, get_upload_path, list_jobs, load_job, save_job

app = FastAPI(
    title="ABB Automated Engineering Drawing Ballooning & Inspection Report API",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
def on_startup() -> None:
    ensure_storage_dirs()


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


def _hydrate_job_report_rows(job: JobRecord) -> JobRecord:
    """Backfill Min/Max limits, Unit, auto Supplier Remark, and 'NA' metadata defaults on loaded jobs."""
    job.report_metadata = init_report_metadata_from_drawing(job.drawing_metadata, job.report_metadata)
    det_by_id = {d.id: d for d in job.detections}
    det_by_no = {d.balloon_no: d for d in job.detections if d.balloon_no}
    for r in job.report_rows:
        det = det_by_id.get(r.detection_id) if r.detection_id else det_by_no.get(r.sr_no)
        subtype = det.subtype if det is not None else ""
        unit = det.unit if det is not None else "mm"
        is_dim = det is None or det.type == DetectionType.DIMENSION
        if not r.unit and det is not None:
            r.unit = infer_report_unit(det.type, subtype, r.specification or det.specification, r.tolerance, unit)
        if is_dim and r.specification and r.tolerance and (not r.min_limit or not r.max_limit):
            c_min, c_max = compute_min_max_limits(r.specification, r.tolerance, subtype, unit)
            if c_min and c_max:
                r.min_limit = r.min_limit or strip_unit_for_report(c_min, r.unit)
                r.max_limit = r.max_limit or strip_unit_for_report(c_max, r.unit)
                if det is not None:
                    det.min_limit = det.min_limit or c_min
                    det.max_limit = det.max_limit or c_max
        evaluate_supplier_remark_for_row(r)
    return job


@app.get("/api/jobs", response_model=List[JobRecord])
def get_jobs() -> List[JobRecord]:
    return [_hydrate_job_report_rows(j) for j in list_jobs()]


@app.get("/api/jobs/{job_id}", response_model=JobRecord)
def get_job(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return _hydrate_job_report_rows(job)


@app.delete("/api/jobs/{job_id}")
def remove_job(job_id: str) -> dict:
    if not delete_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    return {"status": "deleted", "deleted": job_id, "job_id": job_id}


@app.post("/api/upload", response_model=JobRecord)
async def upload_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
) -> JobRecord:
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Only PDF files are supported.")

    content = await file.read()
    if len(content) == 0:
        raise HTTPException(status_code=400, detail="Uploaded PDF is empty.")

    job_id = str(uuid.uuid4())[:8]
    upload_path = get_upload_path(job_id, file.filename)
    upload_path.write_bytes(content)

    job = JobRecord(
        job_id=job_id,
        filename=Path(file.filename).name,
        file_size=len(content),
        stages=init_stages(),
    )
    save_job(job)

    background_tasks.add_task(run_processing_pipeline, job, str(upload_path))
    return job


@app.get("/api/jobs/{job_id}/source-pdf")
def get_source_pdf(job_id: str) -> FileResponse:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    upload_path = get_upload_path(job_id, job.filename)
    if not upload_path.exists():
        raise HTTPException(status_code=404, detail="Source PDF not found")
    return FileResponse(str(upload_path), media_type="application/pdf", filename=job.filename)


@app.get("/api/jobs/{job_id}/export/{export_kind}")
def download_export(
    job_id: str,
    export_kind: str,
    drawing_orientation: str = "landscape",
    report_orientation: str = "portrait",
) -> FileResponse:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    allowed_kinds = (
        "combined",
        "ballooned_drawing",
        "ballooned_drawing_landscape",
        "ballooned_drawing_portrait",
        "inspection_report",
        "inspection_report_portrait",
        "inspection_report_landscape",
        "inspection_report_xlsx",
        "debug_pdf",
    )
    if export_kind not in allowed_kinds:
        raise HTTPException(status_code=400, detail="Invalid export_kind")

    d_ori = "portrait" if (drawing_orientation or "").lower() == "portrait" else "landscape"
    r_ori = "landscape" if (report_orientation or "").lower() == "landscape" else "portrait"

    if export_kind == "ballooned_drawing":
        resolved_key = f"ballooned_drawing_{d_ori}"
        file_path = job.outputs.get(resolved_key) or job.outputs.get("ballooned_drawing")
    elif export_kind == "inspection_report":
        resolved_key = f"inspection_report_{r_ori}"
        file_path = job.outputs.get(resolved_key) or job.outputs.get("inspection_report")
    elif export_kind == "combined" and (d_ori != "landscape" or r_ori != "portrait"):
        draw_p = job.outputs.get(f"ballooned_drawing_{d_ori}") or job.outputs.get("ballooned_drawing")
        rep_p = job.outputs.get(f"inspection_report_{r_ori}") or job.outputs.get("inspection_report")
        if draw_p and rep_p and Path(draw_p).exists() and Path(rep_p).exists():
            custom_combined = get_output_dir(job_id) / f"Combined_Drawing_{d_ori.title()}_Report_{r_ori.title()}.pdf"
            build_combined_pdf(draw_p, rep_p, str(custom_combined))
            file_path = str(custom_combined)
        else:
            file_path = job.outputs.get("combined")
    else:
        file_path = job.outputs.get(export_kind)

    if not file_path or not Path(file_path).exists():
        raise HTTPException(status_code=404, detail="Exported file not ready")

    media_type = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if export_kind == "inspection_report_xlsx"
        else "application/pdf"
    )
    return FileResponse(file_path, media_type=media_type, filename=Path(file_path).name)


@app.get("/api/jobs/{job_id}/debug-candidates", response_model=List[CandidateAuditRecord])
def get_debug_candidates(job_id: str) -> List[CandidateAuditRecord]:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job.debug_candidates


@app.post("/api/jobs/{job_id}/detections", response_model=JobRecord)
def add_detection(job_id: str, payload: DetectionCreateRequest) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    max_int = max(
        (int(d.balloon_no) for d in job.detections if d.balloon_no.isdigit()),
        default=0,
    )
    next_no = str(max_int + 1)

    spec_val = payload.specification or payload.nominal or payload.raw_text
    param_val = payload.parameter or (
        "Surface Roughness"
        if payload.type == DetectionType.SURFACE_ROUGHNESS
        else "Special Requirement"
        if payload.type == DetectionType.SPECIAL_NOTE
        else "Material Specification"
        if payload.type == DetectionType.MATERIAL
        else "Surface Code"
        if payload.type == DetectionType.SURFACE_CODE
        else "Surface Treatment"
        if payload.type == DetectionType.SURFACE_TREATMENT
        else f"{payload.subtype.title()} Dimension"
    )
    chk_val = payload.checking_method or default_checking_method(payload.subtype, payload.type, tolerance=payload.tolerance)
    min_lim = payload.min_limit
    max_lim = payload.max_limit
    if (not min_lim or not max_lim) and payload.tolerance and payload.type == DetectionType.DIMENSION:
        c_min, c_max = compute_min_max_limits(spec_val, payload.tolerance, payload.subtype)
        min_lim = min_lim or c_min
        max_lim = max_lim or c_max

    new_item = DetectionItem(
        id=str(uuid.uuid4())[:8],
        balloon_no=next_no,
        type=payload.type,
        subtype=payload.subtype,
        parameter=param_val,
        specification=spec_val,
        checking_method=chk_val,
        page_number=payload.page_number,
        raw_text=payload.raw_text,
        nominal=payload.nominal or payload.raw_text,
        tolerance=payload.tolerance,
        min_limit=min_lim,
        max_limit=max_lim,
        classification=payload.classification,
        zone=payload.zone,
        bbox=payload.bbox,
        balloon_pos=payload.balloon_pos,
        angle=payload.angle,
        confidence=1.0,
        status=DetectionStatus.MANUAL,
        source="manual",
        manual_modified=bool(payload.balloon_pos),
        is_critical=bool(payload.is_critical),
    )
    job.detections.append(new_item)
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False)


@app.patch("/api/jobs/{job_id}/detections/{det_id}", response_model=JobRecord)
def update_detection(job_id: str, det_id: str, payload: DetectionUpdateRequest) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    target = next((d for d in job.detections if d.id == det_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="Detection not found")

    data = payload.model_dump(exclude_unset=True)
    for k, v in data.items():
        setattr(target, k, v)
    if "raw_text" in data and "specification" not in data:
        target.specification = target.nominal or target.raw_text
    if "nominal" in data and "specification" not in data:
        target.specification = target.nominal
    if "tolerance" in data and "checking_method" not in data:
        target.checking_method = default_checking_method(target.subtype, target.type, tolerance=target.tolerance)
    if ("tolerance" in data or "specification" in data or "nominal" in data) and "min_limit" not in data and "max_limit" not in data:
        if target.type == DetectionType.DIMENSION:
            target.min_limit, target.max_limit = compute_min_max_limits(
                target.specification or target.nominal,
                target.tolerance,
                target.subtype,
                target.unit,
            )
    if "balloon_pos" in data:
        target.manual_modified = True
    if "status" not in data:
        target.status = DetectionStatus.EDITED
    if "bbox" in data and "balloon_pos" not in data:
        target.balloon_pos = None

    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False)


@app.delete("/api/jobs/{job_id}/detections/{det_id}", response_model=JobRecord)
def delete_detection(job_id: str, det_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    before = len(job.detections)
    job.detections = [d for d in job.detections if d.id != det_id]
    if len(job.detections) == before:
        raise HTTPException(status_code=404, detail="Detection not found")

    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False)


@app.post("/api/jobs/{job_id}/renumber", response_model=JobRecord)
def renumber_detections(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    for d in job.detections:
        d.balloon_pos = None
        d.manual_modified = False
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=True, force_auto=True)


@app.post("/api/jobs/{job_id}/balloons/reset", response_model=JobRecord)
def reset_balloon_positions(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    for d in job.detections:
        d.balloon_pos = None
        d.manual_modified = False
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False, force_auto=True)


@app.post("/api/jobs/{job_id}/balloons/rearrange", response_model=JobRecord)
def auto_rearrange_balloons(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    for d in job.detections:
        d.balloon_pos = None
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False, force_auto=True)


@app.patch("/api/jobs/{job_id}/balloon-size", response_model=JobRecord)
def update_balloon_size(job_id: str, payload: dict) -> JobRecord:
    """Update job balloon scale factor (0.5..2.0) and regenerate vector balloon PDFs."""
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    raw_scale = float(payload.get("balloon_scale", 1.0))
    job.balloon_scale = round(max(0.5, min(2.0, raw_scale)), 2)
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False, force_auto=False)


@app.patch("/api/jobs/{job_id}/report-metadata", response_model=JobRecord)
def update_report_metadata(job_id: str, payload: ReportMetadata) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    job.report_metadata = payload
    upload_path = get_upload_path(job_id, job.filename)
    out_dir = get_output_dir(job_id)
    exported = export_pdfs(
        str(upload_path),
        out_dir,
        job.filename,
        job.pages,
        job.detections,
        job.report_rows,
        drawing_metadata=job.drawing_metadata,
        report_metadata=job.report_metadata,
        balloon_scale=job.balloon_scale,
    )
    job.outputs.update(exported)
    job.updated_at = datetime.now().isoformat(timespec="seconds")
    save_job(job)
    return job


@app.patch("/api/jobs/{job_id}/report-rows", response_model=JobRecord)
def update_report_rows(job_id: str, rows: List[ReportRow]) -> JobRecord:
    """Save user-edited report table cells (Actual Dimensions 1..5, Tolerance, Checking Method, Remarks) and regenerate PDF/Excel."""
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    job.report_rows = rows
    # Sync edited Parameter / Specification / Tolerance / Checking Method back to central DetectionItem registry
    by_id = {d.id: d for d in job.detections}
    by_no = {d.balloon_no: d for d in job.detections if d.balloon_no}
    for r in rows:
        target = by_id.get(r.detection_id) if r.detection_id else by_no.get(r.sr_no)
        if target is not None:
            tol_changed = r.tolerance != target.tolerance
            chk_unchanged = not r.checking_method or r.checking_method == target.checking_method
            if r.parameter:
                target.parameter = r.parameter
            if r.specification:
                spec_norm = (
                    resolve_obs_surface_code(r.specification)
                    if target.type == DetectionType.SURFACE_CODE
                    else r.specification
                )
                r.specification = spec_norm
                target.specification = spec_norm
                target.nominal = spec_norm
            target.tolerance = r.tolerance
            if r.unit:
                u_norm = r.unit.strip().lower()
                if u_norm in ("degree", "degrees", "deg"):
                    target.unit = "deg"
                elif u_norm == "mm":
                    target.unit = "mm"
            rep_unit = infer_report_unit(
                target.type,
                target.subtype,
                r.specification or target.specification,
                r.tolerance,
                r.unit or target.unit,
            )
            r.unit = rep_unit
            r.specification = strip_unit_for_report(r.specification, rep_unit)
            r.tolerance = strip_unit_for_report(r.tolerance, rep_unit)
            if target.type == DetectionType.DIMENSION:
                c_min, c_max = compute_min_max_limits(
                    target.specification or target.nominal,
                    target.tolerance,
                    target.subtype,
                    target.unit,
                )
                target.min_limit, target.max_limit = c_min, c_max
                target.min_limit, target.max_limit = c_min, c_max
                r.min_limit = strip_unit_for_report(c_min, rep_unit)
                r.max_limit = strip_unit_for_report(c_max, rep_unit)
            else:
                r.min_limit = strip_unit_for_report(r.min_limit, rep_unit)
                r.max_limit = strip_unit_for_report(r.max_limit, rep_unit)
            if tol_changed and chk_unchanged:
                updated_chk = default_checking_method(target.subtype, target.type, tolerance=r.tolerance)
                target.checking_method = updated_chk
                r.checking_method = updated_chk
            elif r.checking_method:
                target.checking_method = r.checking_method
        evaluate_supplier_remark_for_row(r)

    upload_path = get_upload_path(job_id, job.filename)
    out_dir = get_output_dir(job_id)
    exported = export_pdfs(
        str(upload_path),
        out_dir,
        job.filename,
        job.pages,
        job.detections,
        job.report_rows,
        drawing_metadata=job.drawing_metadata,
        report_metadata=job.report_metadata,
        balloon_scale=job.balloon_scale,
    )
    job.outputs.update(exported)
    job.updated_at = datetime.now().isoformat(timespec="seconds")
    save_job(job)
    return job


@app.post("/api/jobs/{job_id}/apply-iso2768", response_model=JobRecord)
def apply_iso2768_class(job_id: str, payload: dict) -> JobRecord:
    """Apply selected DIN ISO 2768 class (e.g. DIN ISO 2768-f/mK/cK/vL) to dimensions/GD&T without explicit tolerance."""
    import re
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    std_text = str(payload.get("standard") or "DIN ISO 2768-mK")
    parsed = parse_iso2768_designation(std_text)
    if not parsed:
        raise HTTPException(status_code=400, detail="Invalid ISO 2768 designation")
    dim_cls, geom_cls, norm_des = parsed
    job.general_tolerance_standard = norm_des

    for d in job.detections:
        is_auto_iso = bool(d.applicable_general_tolerance) or not d.tolerance.strip()
        if not is_auto_iso:
            continue
        if d.type == DetectionType.DIMENSION and d.subtype != "reference":
            m_num = re.search(r"\d+(?:\.\d+)?", (d.specification or d.nominal).replace(",", "."))
            val_num = float(m_num.group(0)) if m_num else None
            iso_tol = lookup_iso2768_tolerance(val_num, d.subtype, dim_cls)
            if iso_tol:
                d.tolerance = iso_tol
                d.applicable_general_tolerance = iso_tol
                d.checking_method = default_checking_method(d.subtype, d.type, tolerance=iso_tol)
                d.min_limit, d.max_limit = compute_min_max_limits(
                    d.specification or d.nominal,
                    iso_tol,
                    d.subtype,
                    d.unit,
                )
        elif d.type == DetectionType.GDT and geom_cls and not any(ch.isdigit() for ch in d.raw_text):
            t2_tol = lookup_iso2768_t2_tolerance(d.specification or d.raw_text, geom_cls)
            if t2_tol:
                d.tolerance = t2_tol
                d.applicable_general_tolerance = t2_tol

    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=False)


@app.post("/api/jobs/{job_id}/approve", response_model=JobRecord)
def approve_job(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.approved = True
    save_job(job)
    return job


FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if FRONTEND_DIST_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST_DIR), html=True), name="frontend")
