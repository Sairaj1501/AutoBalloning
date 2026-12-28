import { DetectionItem, DetectionType, JobRecord, ReportMetadata } from "./types";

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

export async function deleteJob(jobId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}`, {
    method: "DELETE",
  });
  if (!res.ok) throw new Error("Failed to delete drawing job");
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
    parameter?: string;
    specification?: string;
    checking_method?: string;
    raw_text: string;
    nominal?: string;
    tolerance?: string;
    min_limit?: string;
    max_limit?: string;
    classification?: string;
    zone?: string;
    bbox: { x0: number; y0: number; x1: number; y1: number };
    balloon_pos?: number[];
    angle?: number;
    is_critical?: boolean;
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

export async function resetBalloons(jobId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/balloons/reset`, {
    method: "POST",
  });
  if (!res.ok) throw new Error("Failed to reset balloon placements");
  return res.json();
}

export async function autoRearrangeBalloons(jobId: string): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/balloons/rearrange`, {
    method: "POST",
  });
  if (!res.ok) throw new Error("Failed to auto-rearrange balloons");
  return res.json();
}

export async function updateBalloonSize(
  jobId: string,
  balloonScale: number
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/balloon-size`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ balloon_scale: balloonScale }),
  });
  if (!res.ok) throw new Error("Failed to update balloon size");
  return res.json();
}

export async function updateReportMetadata(
  jobId: string,
  payload: ReportMetadata
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/report-metadata`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error("Failed to update report metadata");
  return res.json();
}

export async function updateReportRows(
  jobId: string,
  rows: import("./types").ReportRow[]
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/report-rows`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(rows),
  });
  if (!res.ok) throw new Error("Failed to save report rows");
  return res.json();
}

export async function applyIso2768Standard(
  jobId: string,
  standard: string
): Promise<JobRecord> {
  const res = await fetch(`${API_BASE}/jobs/${jobId}/apply-iso2768`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ standard }),
  });
  if (!res.ok) throw new Error("Failed to apply ISO 2768 standard");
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

export type OrientationOption = "portrait" | "landscape";

export function getExportPdfUrl(
  jobId: string,
  kind:
    | "combined"
    | "ballooned_drawing"
    | "ballooned_drawing_landscape"
    | "ballooned_drawing_portrait"
    | "inspection_report"
    | "inspection_report_portrait"
    | "inspection_report_landscape"
    | "inspection_report_xlsx"
    | "debug_pdf",
  cacheBust?: string,
  options?: {
    drawingOrientation?: OrientationOption;
    reportOrientation?: OrientationOption;
  }
): string {
  const params = new URLSearchParams();
  if (cacheBust) params.set("v", cacheBust);
  if (options?.drawingOrientation) params.set("drawing_orientation", options.drawingOrientation);
  if (options?.reportOrientation) params.set("report_orientation", options.reportOrientation);
  const q = params.toString();
  return `${API_BASE}/jobs/${jobId}/export/${kind}${q ? `?${q}` : ""}`;
}
