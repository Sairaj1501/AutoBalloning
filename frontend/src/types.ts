export type PageType =
  | "production_drawing"
  | "inspection_report"
  | "technical_notes"
  | "supporting";

export type DetectionType = "Dim" | "Tol";

export type DetectionStatus =
  | "auto_detected"
  | "needs_verification"
  | "confirmed"
  | "edited"
  | "manual";

export interface BBox {
  x0: number;
  y0: number;
  x1: number;
  y1: number;
}

export interface PageInfo {
  page_number: number;
  width: number;
  height: number;
  rotation: number;
  page_type: PageType;
  is_scanned: boolean;
  native_text_count: number;
  image_count: number;
}

export interface DetectionItem {
  id: string;
  balloon_no: string;
  type: DetectionType;
  subtype: string;
  page_number: number;
  raw_text: string;
  nominal: string;
  tolerance: string;
  min_limit: string;
  max_limit: string;
  classification: string;
  zone: string;
  unit: string;
  bbox: BBox;
  balloon_pos?: number[] | null;
  angle: number;
  confidence: number;
  status: DetectionStatus;
  source: string;
  notes: string;
}

export interface ReportRow {
  balloon_no: string;
  type: string;
  zone: string;
  nominal: string;
  tolerance: string;
  min_limit: string;
  max_limit: string;
  classification: string;
}

export interface ValidationSummary {
  total_detected_dimensions: number;
  total_numbered_dimensions: number;
  total_detected_tolerances: number;
  total_numbered_tolerances: number;
  unmatched_dimensions: number;
  duplicate_ids: string[];
  missing_report_fields: number;
  low_confidence_detections: number;
  overlapping_balloons: number;
  warnings: string[];
}

export interface StageProgress {
  stage: string;
  label: string;
  status: "pending" | "running" | "completed" | "skipped" | "error";
  detail: string;
}

export interface JobRecord {
  job_id: string;
  filename: string;
  file_size: number;
  page_count: number;
  created_at: string;
  updated_at: string;
  current_stage: string;
  progress_percent: number;
  error_message?: string | null;
  approved: boolean;
  stages: StageProgress[];
  pages: PageInfo[];
  detections: DetectionItem[];
  report_rows: ReportRow[];
  validation: ValidationSummary;
  drawing_metadata?: Record<string, string>;
  outputs: Record<string, string>;
}
