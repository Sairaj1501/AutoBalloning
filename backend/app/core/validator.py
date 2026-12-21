from __future__ import annotations

from collections import Counter
from typing import List

from ..models import DetectionItem, DetectionType, ReportRow, ValidationSummary


def validate_detections_and_report(
    detections: List[DetectionItem],
    report_rows: List[ReportRow],
    overlapping_balloons: int = 0,
    extra_warnings: List[str] | None = None,
) -> ValidationSummary:
    """Cross-validate drawing balloons vs inspection report rows and sequence continuity."""
    dims = [d for d in detections if d.type == DetectionType.DIMENSION]
    tols = [d for d in detections if d.type == DetectionType.TOLERANCE]
    numbered_dims = [d for d in dims if d.balloon_no]
    numbered_tols = [t for t in tols if t.balloon_no]

    id_counts = Counter(d.balloon_no for d in detections if d.balloon_no)
    duplicate_ids = [bid for bid, cnt in id_counts.items() if cnt > 1]

    low_conf = sum(1 for d in detections if d.confidence < 0.75 or not d.balloon_no)
    unmatched = sum(1 for d in detections if not d.balloon_no)

    missing_fields = 0
    for r in report_rows:
        for val in (r.zone, r.nominal, r.tolerance, r.min_limit, r.max_limit, r.classification):
            if val in ("", "Not specified", "Requires verification"):
                missing_fields += 1

    warnings = list(extra_warnings or [])

    # Check 1-to-1 correspondence between ballooned items and report rows
    det_ids = Counter(d.balloon_no for d in detections if d.balloon_no)
    rep_ids = Counter(r.balloon_no for r in report_rows)
    if det_ids != rep_ids:
        warnings.append("Mismatch detected between drawing balloon IDs and inspection report rows.")

    # Check continuous sequential numbering for Dim (1..N) and Tol (T1..Tn)
    expected_dim_ids = {str(i) for i in range(1, len(numbered_dims) + 1)}
    actual_dim_ids = {d.balloon_no for d in numbered_dims}
    if expected_dim_ids != actual_dim_ids:
        warnings.append("Dimension sequence has gaps or non-standard numbering; click Auto-Renumber to fix.")

    expected_tol_ids = {f"T{i}" for i in range(1, len(numbered_tols) + 1)}
    actual_tol_ids = {t.balloon_no for t in numbered_tols}
    if expected_tol_ids != actual_tol_ids:
        warnings.append("Tolerance sequence has gaps or non-standard numbering; click Auto-Renumber to fix.")

    # Check unit consistency: angular dimensions (deg) must never have 'mm' in nominal or limits
    for d in detections:
        if d.unit == "deg" and ("mm" in d.nominal.lower() or "mm" in d.min_limit.lower() or "mm" in d.max_limit.lower()):
            warnings.append(f"Unit mismatch on {d.balloon_no or d.raw_text}: angular dimension carries 'mm'.")

    if duplicate_ids:
        warnings.append(f"Duplicate balloon IDs detected: {', '.join(duplicate_ids)}")
    if low_conf > 0:
        warnings.append(f"{low_conf} uncertain detection(s) withheld from auto-ballooning; review & confirm in Review Drawing.")
    if overlapping_balloons > 0:
        warnings.append(f"{overlapping_balloons} balloon(s) were placed in crowded areas; verify visibility.")
    if len(detections) == 0:
        warnings.append("No component dimensions or tolerances detected on this sheet.")

    return ValidationSummary(
        total_detected_dimensions=len(dims),
        total_numbered_dimensions=sum(1 for d in dims if d.balloon_no),
        total_detected_tolerances=len(tols),
        total_numbered_tolerances=sum(1 for t in tols if t.balloon_no),
        unmatched_dimensions=unmatched,
        duplicate_ids=duplicate_ids,
        missing_report_fields=missing_fields,
        low_confidence_detections=low_conf,
        overlapping_balloons=overlapping_balloons,
        warnings=warnings,
    )
