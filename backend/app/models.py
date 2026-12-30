from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Dict, List, Optional
from pydantic import BaseModel, Field


class PageType(str, Enum):
    PRODUCTION_DRAWING = "production_drawing"
    INSPECTION_REPORT = "inspection_report"
    TECHNICAL_NOTES = "technical_notes"
    SUPPORTING = "supporting"


class DetectionType(str, Enum):
    DIMENSION = "Dim"
    TOLERANCE = "Tol"
    SURFACE_ROUGHNESS = "Roughness"
    SPECIAL_NOTE = "Note"
    MATERIAL = "Material"
    SURFACE_CODE = "SurfaceCode"
    SURFACE_TREATMENT = "Surface"
    GDT = "GD&T"


class DetectionStatus(str, Enum):
    AUTO_DETECTED = "auto_detected"
    NEEDS_VERIFICATION = "needs_verification"
    CONFIRMED = "confirmed"
    EDITED = "edited"
    MANUAL = "manual"


class ProcessingStage(str, Enum):
    QUEUED = "queued"
    PDF_ANALYSIS = "pdf_analysis"
    TEXT_EXTRACTION = "text_extraction"
    OCR_PROCESSING = "ocr_processing"
    DIMENSION_DETECTION = "dimension_detection"
    TOLERANCE_DETECTION = "tolerance_detection"
    NUMBERING = "numbering"
    REPORT_GENERATION = "report_generation"
    VALIDATION = "validation"
    COMPLETED = "completed"
    FAILED = "failed"


class BBox(BaseModel):
    x0: float
    y0: float
    x1: float
    y1: float

    @property
    def width(self) -> float:
        return max(0.0, self.x1 - self.x0)

    @property
    def height(self) -> float:
        return max(0.0, self.y1 - self.y0)

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0


class ExcludedRegionInfo(BaseModel):
    label: str
    bbox: BBox


class CandidateAuditRecord(BaseModel):
    id: str
    page_number: int = 1
    raw_text: str
    normalized_value: str = ""
    bbox: BBox
    angle: float = 0.0
    source: str = "native_pdf"
    classification: str = "Non-dimension information"
    unit: str = ""
    outcome: str = "rejected"  # accepted, rejected, uncertain, excluded_region, duplicate
    confidence: float = 0.0
    reason: str = ""
    engineering_context: str = ""


class PageInfo(BaseModel):
    page_number: int  # 1-based
    width: float
    height: float
    rotation: int = 0
    mediabox: Optional[List[float]] = None
    cropbox: Optional[List[float]] = None
    aspect_ratio: float = 1.0
    template_name: str = "GENERIC_ENGINEERING_SHEET"
    page_type: PageType = PageType.PRODUCTION_DRAWING
    is_scanned: bool = False
    native_text_count: int = 0
    image_count: int = 0
    drawing_grid_bounds: Optional[BBox] = None
    title_block_bounds: Optional[BBox] = None
    excluded_regions: List[ExcludedRegionInfo] = Field(default_factory=list)


class DetectionItem(BaseModel):
    id: str
    balloon_no: str = ""
    type: DetectionType = DetectionType.DIMENSION
    subtype: str = "linear"  # linear, diameter, radius, angular, slot, chamfer, thread, roughness, note, material, surface_treatment, gdt
    category: str = "Valid linear dimension"
    parameter: str = ""
    specification: str = ""
    applicable_general_tolerance: str = ""
    checking_method: str = ""
    page_number: int = 1
    raw_text: str
    nominal: str = ""
    tolerance: str = ""
    min_limit: str = ""
    max_limit: str = ""
    classification: str = ""
    zone: str = ""
    unit: str = "mm"
    bbox: BBox
    balloon_pos: Optional[List[float]] = None  # [cx, cy] in PDF page coordinates
    angle: float = 0.0  # text orientation in degrees (0, 90, 180, 270)
    confidence: float = 0.9
    status: DetectionStatus = DetectionStatus.AUTO_DETECTED
    source: str = "native_pdf"  # native_pdf, ocr, manual, existing_report, title_block, auto_rule
    source_history: List[str] = Field(default_factory=list)
    linked_dim_id: Optional[str] = None
    manual_modified: bool = False
    is_critical: bool = False
    notes: str = ""


class ReportMetadata(BaseModel):
    supplier_name: str = ""
    po_no: str = ""
    po_date: str = ""
    drg_no: str = ""
    rev_no: str = ""
    inv_no: str = ""
    inv_date: str = ""
    description: str = ""
    inspection_plan: str = ""
    remarks: str = ""
    visual_status: str = ""
    raw_material_tc: str = ""
    mech_elec_func_test: str = ""
    other_supporting_docs: str = ""
    next_process: str = ""
    conclusion: str = ""
    vendor_representative: str = ""
    abb_representative: str = ""
    qty_offered: str = ""
    qty_checked: str = ""
    qty_accepted: str = ""
    qty_rejected: str = ""
    qty_rej: str = ""


class ReportRow(BaseModel):
    sr_no: str = ""
    parameter: str = ""
    specification: str = ""
    tolerance: str = ""
    min_limit: str = ""
    max_limit: str = ""
    unit: str = ""
    checking_method: str = ""
    actual_dim_1: str = ""
    actual_dim_2: str = ""
    actual_dim_3: str = ""
    actual_dim_4: str = ""
    actual_dim_5: str = ""
    supplier_remark: str = ""
    abb_remark: str = ""
    not_measurable: bool = False
    not_measurable_text: str = "Not Measurable"
    # Traceability fields (kept synced with central DetectionItem registry; not extra report columns)
    detection_id: str = ""
    zone: str = ""
    category: str = ""
    is_critical: bool = False


class ValidationSummary(BaseModel):
    total_detected_dimensions: int = 0
    total_numbered_dimensions: int = 0
    total_detected_tolerances: int = 0
    total_numbered_tolerances: int = 0
    total_characteristics: int = 0
    t_prefixed_ids: int = 0
    unmatched_dimensions: int = 0
    duplicate_ids: List[str] = Field(default_factory=list)
    missing_report_fields: int = 0
    low_confidence_detections: int = 0
    overlapping_balloons: int = 0
    material_included: bool = False
    surface_treatment_included: bool = False
    natural_surface_used: bool = False
    surface_roughness_count: int = 0
    special_notes_count: int = 0
    general_tolerance_tables_excluded: int = 0
    warnings: List[str] = Field(default_factory=list)


class StageProgress(BaseModel):
    stage: ProcessingStage
    label: str
    status: str = "pending"  # pending, running, completed, skipped, error
    detail: str = ""


class JobRecord(BaseModel):
    job_id: str
    filename: str
    file_size: int
    page_count: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat(timespec="seconds"))
    current_stage: ProcessingStage = ProcessingStage.QUEUED
    progress_percent: int = 0
    error_message: Optional[str] = None
    approved: bool = False
    stages: List[StageProgress] = Field(default_factory=list)
    pages: List[PageInfo] = Field(default_factory=list)
    detections: List[DetectionItem] = Field(default_factory=list)
    debug_candidates: List[CandidateAuditRecord] = Field(default_factory=list)
    report_rows: List[ReportRow] = Field(default_factory=list)
    validation: ValidationSummary = Field(default_factory=ValidationSummary)
    drawing_metadata: Dict[str, str] = Field(default_factory=dict)
    report_metadata: ReportMetadata = Field(default_factory=ReportMetadata)
    general_tolerance_standard: str = ""
    balloon_scale: float = 1.0
    outputs: Dict[str, str] = Field(default_factory=dict)  # combined, ballooned_drawing, inspection_report, inspection_report_xlsx, debug_pdf


class DetectionCreateRequest(BaseModel):
    page_number: int = 1
    type: DetectionType = DetectionType.DIMENSION
    subtype: str = "linear"
    parameter: str = ""
    specification: str = ""
    checking_method: str = ""
    raw_text: str
    nominal: Optional[str] = None
    tolerance: str = ""
    min_limit: str = ""
    max_limit: str = ""
    classification: str = ""
    zone: str = ""
    bbox: BBox
    balloon_pos: Optional[List[float]] = None
    angle: float = 0.0
    is_critical: bool = False


class DetectionUpdateRequest(BaseModel):
    balloon_no: Optional[str] = None
    type: Optional[DetectionType] = None
    subtype: Optional[str] = None
    parameter: Optional[str] = None
    specification: Optional[str] = None
    checking_method: Optional[str] = None
    raw_text: Optional[str] = None
    nominal: Optional[str] = None
    tolerance: Optional[str] = None
    min_limit: Optional[str] = None
    max_limit: Optional[str] = None
    classification: Optional[str] = None
    zone: Optional[str] = None
    bbox: Optional[BBox] = None
    balloon_pos: Optional[List[float]] = None
    manual_modified: Optional[bool] = None
    status: Optional[DetectionStatus] = None
    is_critical: Optional[bool] = None
    notes: Optional[str] = None
