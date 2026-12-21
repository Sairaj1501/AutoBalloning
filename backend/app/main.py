from __future__ import annotations

import uuid
from pathlib import Path
from typing import List

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .core.pipeline import init_stages, rebuild_outputs_after_edit, run_processing_pipeline
from .models import (
    CandidateAuditRecord,
    DetectionCreateRequest,
    DetectionItem,
    DetectionStatus,
    DetectionType,
    DetectionUpdateRequest,
    JobRecord,
)
from .storage import ensure_storage_dirs, get_upload_path, list_jobs, load_job, save_job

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


@app.get("/api/jobs", response_model=List[JobRecord])
def get_jobs() -> List[JobRecord]:
    return list_jobs()


@app.get("/api/jobs/{job_id}", response_model=JobRecord)
def get_job(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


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
def download_export(job_id: str, export_kind: str) -> FileResponse:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if export_kind not in ("combined", "ballooned_drawing", "inspection_report", "debug_pdf"):
        raise HTTPException(status_code=400, detail="Invalid export_kind")

    file_path = job.outputs.get(export_kind)
    if not file_path or not Path(file_path).exists():
        raise HTTPException(status_code=404, detail="Exported PDF not ready")

    return FileResponse(file_path, media_type="application/pdf", filename=Path(file_path).name)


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

    dims = [d for d in job.detections if d.type == DetectionType.DIMENSION]
    tols = [d for d in job.detections if d.type == DetectionType.TOLERANCE]
    if payload.type == DetectionType.DIMENSION:
        next_no = str(len(dims) + 1)
    else:
        next_no = f"T{len(tols) + 1}"

    new_item = DetectionItem(
        id=str(uuid.uuid4())[:8],
        balloon_no=next_no,
        type=payload.type,
        subtype=payload.subtype,
        page_number=payload.page_number,
        raw_text=payload.raw_text,
        nominal=payload.nominal or payload.raw_text,
        tolerance=payload.tolerance,
        min_limit=payload.min_limit,
        max_limit=payload.max_limit,
        classification=payload.classification,
        zone=payload.zone,
        bbox=payload.bbox,
        angle=payload.angle,
        confidence=1.0,
        status=DetectionStatus.MANUAL,
        source="manual",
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
    if "status" not in data:
        target.status = DetectionStatus.EDITED
    if "bbox" in data and "balloon_pos" not in data:
        target.balloon_pos = None  # recompute collision-free position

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
    upload_path = get_upload_path(job_id, job.filename)
    return rebuild_outputs_after_edit(job, str(upload_path), renumber=True)


@app.post("/api/jobs/{job_id}/approve", response_model=JobRecord)
def approve_job(job_id: str) -> JobRecord:
    job = load_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    job.approved = True
    save_job(job)
    return job
