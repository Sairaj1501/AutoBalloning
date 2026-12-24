from __future__ import annotations

from collections import Counter
from typing import List

from ..models import DetectionItem, DetectionType, ReportRow, ValidationSummary


def validate_detections_and_report(
    detections: List[DetectionItem],
    report_rows: List[ReportRow],
    overlapping_balloons: int = 0,
    extra_warnings: List[str] | None = None,
    general_tolerance_tables_excluded: int = 0,
) -> ValidationSummary:
    """Central 12-point synchronization validation between ballooned drawing and ABB inspection report."""
    dims = [d for d in detections if d.type == DetectionType.DIMENSION]
    tols = [d for d in detections if d.type in (DetectionType.GDT, DetectionType.TOLERANCE)]
    roughness_items = [d for d in detections if d.type == DetectionType.SURFACE_ROUGHNESS]
    note_items = [d for d in detections if d.type == DetectionType.SPECIAL_NOTE]
    material_items = [d for d in detections if d.type == DetectionType.MATERIAL]
    surface_code_items = [d for d in detections if d.type == DetectionType.SURFACE_CODE]
    surface_items = [d for d in detections if d.type == DetectionType.SURFACE_TREATMENT]
    natural_surface_used = any(
        d.subtype in ("natural_surface", "natural_surface_code")
        for d in (surface_items + surface_code_items)
    )

    numbered = [d for d in detections if d.balloon_no]
    t_prefixed = [d.balloon_no for d in numbered if not d.balloon_no.isdigit()]

    id_counts = Counter(d.balloon_no for d in numbered)
    duplicate_ids = [bid for bid, cnt in id_counts.items() if cnt > 1]

    low_conf = sum(1 for d in detections if d.confidence < 0.75 or not d.balloon_no)
    unmatched = sum(1 for d in detections if not d.balloon_no)

    missing_fields = sum(1 for r in report_rows if not r.specification or not r.checking_method)

    warnings = list(extra_warnings or [])

    # 1 & 2. 1-to-1 correspondence between drawing balloons and inspection report rows
    det_ids = Counter(d.balloon_no for d in numbered)
    rep_ids = Counter(r.sr_no for r in report_rows)
    if det_ids != rep_ids:
        warnings.append("Sync error: Drawing balloon IDs do not match inspection report SR. NO. rows.")

    # 3. Unified integer sequence 1..N (zero gaps, zero duplicates)
    expected_ids = {str(i) for i in range(1, len(numbered) + 1)}
    actual_ids = {d.balloon_no for d in numbered}
    if expected_ids != actual_ids:
        warnings.append("Numbering sequence has gaps or non-sequential IDs; click Auto-Renumber to fix.")

    # 4. No T-prefixed balloons allowed
    if t_prefixed:
        warnings.append(f"Legacy T-prefixed balloon IDs present ({', '.join(t_prefixed)}); renumbering required.")

    # 5. Check unit consistency (angular never carries mm)
    for d in detections:
        if d.unit == "deg" and ("mm" in d.nominal.lower() or "mm" in d.specification.lower()):
            warnings.append(f"Unit mismatch on #{d.balloon_no or d.raw_text}: angular characteristic carries 'mm'.")
        if d.type == DetectionType.SURFACE_ROUGHNESS and "mm" in d.specification.lower():
            warnings.append(f"Classification mismatch on #{d.balloon_no or d.raw_text}: roughness carries 'mm'.")

    # 6. Material & Surface Treatment checks on populated drawings
    if len(detections) > 0:
        if not material_items:
            warnings.append("No Material specification detected; verify title block or add manually if present.")
        if not surface_items:
            warnings.append("Missing Surface Treatment / Natural Surface entry; re-run or verify manually.")

    if duplicate_ids:
        warnings.append(f"Duplicate balloon IDs detected: {', '.join(duplicate_ids)}")
    if low_conf > 0:
        warnings.append(f"{low_conf} uncertain candidate(s) withheld from auto-ballooning; review & confirm in Review Drawing.")
    if overlapping_balloons > 0:
        warnings.append(f"{overlapping_balloons} balloon(s) have collision or crowded placement warnings; drag to adjust.")
    if len(detections) == 0:
        warnings.append("No component dimensions or characteristics detected on this sheet.")

    return ValidationSummary(
        total_detected_dimensions=len(dims),
        total_numbered_dimensions=sum(1 for d in dims if d.balloon_no),
        total_detected_tolerances=len(tols),
        total_numbered_tolerances=sum(1 for t in tols if t.balloon_no),
        total_characteristics=len(numbered),
        t_prefixed_ids=len(t_prefixed),
        unmatched_dimensions=unmatched,
        duplicate_ids=duplicate_ids,
        missing_report_fields=missing_fields,
        low_confidence_detections=low_conf,
        overlapping_balloons=overlapping_balloons,
        material_included=len(material_items) > 0,
        surface_treatment_included=len(surface_items) > 0,
        natural_surface_used=natural_surface_used,
        surface_roughness_count=len(roughness_items),
        special_notes_count=len(note_items),
        general_tolerance_tables_excluded=general_tolerance_tables_excluded,
        warnings=warnings,
    )
