import { DetectionItem, DetectionType, JobRecord } from "./types";

const API_BASE = "/api";

export async function fetchJobs(): Promise<JobRecord[]> {
  const res = await fetch(`${API_BASE}/jobs`);
  if (!res.ok) throw new Error("Failed to fetch jobs");
  return res.json();
}

export async function fetchJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`);
  if (!res.ok) throw new Error("Failed to fetch job");
  return res.json();
}

export async function uploadDrawingPdf(file: File): Promise<JobRecord> {
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`${API_BASE}/upload`, {
    method: "POST",
    body: form,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: "Upload failed" }));
    throw new Error(err.detail || "Upload failed");
  }
  return res.json();
}

export async function addDetection(
  jobId: string,
  payload: {
    page_number: number;
    type: DetectionType;
    subtype: string;
    raw_text: string;
    nominal?: string;
    tolerance?: string;
    min_limit?: string;
    max_limit?: string;
    classification?: string;
    zone?: string;
    bbox: { x0: number; y0: number; x1: number; y1: number };
    angle?: number;
  }
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/detections`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to add detection");
  return res.json();
}

export async function updateDetection(
  jobId: string,
  detId: string,
  payload: Partial<DetectionItem>
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/detections/${detId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to update detection");
  return res.json();
}

export async function deleteDetection(jobId: string, detId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/detections/${detId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error("Failed to delete detection");
  return res.json();
}

export async function renumberJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/renumber`, {
    method: "POST",
  });
  if (!res.ok) throw new Error("Failed to renumber");
  return res.json();
}

export async function approveJob(jobId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/approve`, {
    method: "POST",
  });
  if (!res.ok) throw new Error("Failed to approve job");
  return res.json();
}

export function getSourcePdfUrl(jobId: string): string {
  return `${API_BASE}/jobs/${jobId}/source-pdf`;
}

export function getExportPdfUrl(
  jobId: string,
  kind: "combined" | "ballooned_drawing" | "inspection_report" | "debug_pdf",
  cacheBust?: string
): string {
  const q = cacheBust ? `?v=${encodeURIComponent(cacheBust)}` : "";
  return `${API_BASE}/jobs/${jobId}/export/${kind}${q}`;
}
