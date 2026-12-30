export type PageType =
  | "production_drawing"
  | "inspection_report"
  | "technical_notes"
  | "supporting";

export type DetectionType =
  | "Dim"
  | "Tol"
  | "Roughness"
  | "Note"
  | "Material"
  | "SurfaceCode"
  | "Surface"
  | "GD&T";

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
  category?: string;
  parameter: string;
  specification: string;
  applicable_general_tolerance?: string;
  checking_method: string;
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
  manual_modified?: boolean;
  is_critical?: boolean;
  notes: string;
}

export interface ReportMetadata {
  supplier_name: string;
  po_no: string;
  po_date: string;
  drg_no: string;
  rev_no: string;
  inv_no: string;
  inv_date: string;
  description: string;
  inspection_plan: string;
  remarks: string;
  visual_status: string;
  raw_material_tc: string;
  mech_elec_func_test: string;
  other_supporting_docs: string;
  next_process: string;
  conclusion: string;
  vendor_representative: string;
  abb_representative: string;
  qty_offered: string;
  qty_checked: string;
  qty_accepted: string;
  qty_rejected: string;
  qty_rej: string;
}

export interface ReportRow {
  sr_no: string;
  parameter: string;
  specification: string;
  tolerance: string;
  min_limit?: string;
  max_limit?: string;
  unit?: string;
  checking_method: string;
  actual_dim_1: string;
  actual_dim_2: string;
  actual_dim_3: string;
  actual_dim_4: string;
  actual_dim_5: string;
  supplier_remark: string;
  abb_remark: string;
  not_measurable?: boolean;
  not_measurable_text?: string;
  detection_id?: string;
  zone?: string;
  category?: string;
  is_critical?: boolean;
}

export interface ValidationSummary {
  total_detected_dimensions: number;
  total_numbered_dimensions: number;
  total_detected_tolerances: number;
  total_numbered_tolerances: number;
  total_characteristics: number;
  t_prefixed_ids: number;
  unmatched_dimensions: number;
  duplicate_ids: string[];
  missing_report_fields: number;
  low_confidence_detections: number;
  overlapping_balloons: number;
  material_included: boolean;
  surface_treatment_included: boolean;
  natural_surface_used: boolean;
  surface_roughness_count: number;
  special_notes_count: number;
  general_tolerance_tables_excluded: number;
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
  report_metadata?: ReportMetadata;
  general_tolerance_standard?: string;
  balloon_scale?: number;
  outputs: Record<string, string>;
}
