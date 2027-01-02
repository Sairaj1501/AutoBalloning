from __future__ import annotations

import os
from pathlib import Path
import shutil
from typing import List, Optional

from .models import JobRecord

BASE_DIR = Path(__file__).resolve().parents[2]


def _resolve_storage_dir() -> Path:
    env_dir = os.environ.get("AUTOBALLONING_STORAGE_DIR", "").strip()
    if env_dir:
        return Path(env_dir)
    if os.environ.get("WEBSITE_SITE_NAME") and os.name != "nt" and Path("/home").exists():
        return Path("/home/autoballoning_storage")
    return BASE_DIR / "storage"


STORAGE_DIR = _resolve_storage_dir()
UPLOADS_DIR = STORAGE_DIR / "uploads"
OUTPUTS_DIR = STORAGE_DIR / "outputs"
JOBS_DIR = STORAGE_DIR / "jobs"


def ensure_storage_dirs() -> None:
    for d in (STORAGE_DIR, UPLOADS_DIR, OUTPUTS_DIR, JOBS_DIR):
        d.mkdir(parents=True, exist_ok=True)


def get_upload_path(job_id: str, filename: str) -> Path:
    ensure_storage_dirs()
    job_upload_dir = UPLOADS_DIR / job_id
    job_upload_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    return job_upload_dir / safe_name


def get_output_dir(job_id: str) -> Path:
    ensure_storage_dirs()
    out_dir = OUTPUTS_DIR / job_id
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def save_job(job: JobRecord) -> None:
    ensure_storage_dirs()
    job_file = JOBS_DIR / f"{job.job_id}.json"
    job_file.write_text(job.model_dump_json(indent=2), encoding="utf-8")


def load_job(job_id: str) -> Optional[JobRecord]:
    job_file = JOBS_DIR / f"{job_id}.json"
    if not job_file.exists():
        return None
    return JobRecord.model_validate_json(job_file.read_text(encoding="utf-8"))


def list_jobs() -> List[JobRecord]:
    ensure_storage_dirs()
    jobs: List[JobRecord] = []
    for f in JOBS_DIR.glob("*.json"):
        try:
            jobs.append(JobRecord.model_validate_json(f.read_text(encoding="utf-8")))
        except Exception:
            continue
    jobs.sort(key=lambda j: j.created_at, reverse=True)
    return jobs


def delete_job(job_id: str) -> bool:
    """Remove persisted job JSON metadata, uploaded source PDF directory, and generated outputs directory."""
    ensure_storage_dirs()
    job_file = JOBS_DIR / f"{job_id}.json"
    upload_dir = UPLOADS_DIR / job_id
    output_dir = OUTPUTS_DIR / job_id
    existed = job_file.exists() or upload_dir.exists() or output_dir.exists()
    if not existed:
        return False
    if job_file.exists():
        job_file.unlink()
    if upload_dir.exists():
        shutil.rmtree(upload_dir, ignore_errors=True)
    if output_dir.exists():
        shutil.rmtree(output_dir, ignore_errors=True)
    return True
