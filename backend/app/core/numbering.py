from __future__ import annotations

from typing import List, Tuple

from ..models import DetectionItem, DetectionStatus, DetectionType, PageInfo


def _sort_key(item: DetectionItem, page_map: dict[int, PageInfo]) -> Tuple[int, int, int, str]:
    """Deterministic top-to-bottom, left-to-right ordering, accounting for rotated sheets."""
    pinfo = page_map.get(item.page_number)
    if pinfo and pinfo.height > pinfo.width and abs(item.angle - 270.0) < 15.0:
        primary = int(item.bbox.cx // 18)
        secondary = int(-item.bbox.cy // 18)
    else:
        primary = int(item.bbox.cy // 18)
        secondary = int(item.bbox.cx // 18)

    return (item.page_number, primary, secondary, item.id)


def assign_sequential_numbers(
    detections: List[DetectionItem],
    pages: List[PageInfo],
    preserve_manual_numbers: bool = False,
) -> List[DetectionItem]:
    """Assign deterministic 1..N to verified dimensions and T1..Tn to verified tolerances."""
    page_map = {p.page_number: p for p in pages}

    verified_dims = [
        d for d in detections
        if d.type == DetectionType.DIMENSION and d.status != DetectionStatus.NEEDS_VERIFICATION
    ]
    verified_tols = [
        t for t in detections
        if t.type == DetectionType.TOLERANCE and t.status != DetectionStatus.NEEDS_VERIFICATION
    ]
    uncertain = [d for d in detections if d.status == DetectionStatus.NEEDS_VERIFICATION]

    verified_dims.sort(key=lambda d: _sort_key(d, page_map))
    verified_tols.sort(key=lambda d: _sort_key(d, page_map))
    uncertain.sort(key=lambda d: _sort_key(d, page_map))

    # Uncertain candidates must NOT receive automatic balloons until verified by user
    for u in uncertain:
        u.balloon_no = ""
        u.balloon_pos = None

    if not preserve_manual_numbers:
        for idx, d in enumerate(verified_dims, start=1):
            d.balloon_no = str(idx)
        for idx, t in enumerate(verified_tols, start=1):
            t.balloon_no = f"T{idx}"
    else:
        used_dim = {d.balloon_no for d in verified_dims if d.balloon_no.isdigit()}
        next_dim = 1
        for d in verified_dims:
            if not d.balloon_no:
                while str(next_dim) in used_dim:
                    next_dim += 1
                d.balloon_no = str(next_dim)
                used_dim.add(d.balloon_no)

        used_tol = {t.balloon_no for t in verified_tols if t.balloon_no.startswith("T")}
        next_tol = 1
        for t in verified_tols:
            if not t.balloon_no:
                while f"T{next_tol}" in used_tol:
                    next_tol += 1
                t.balloon_no = f"T{next_tol}"
                used_tol.add(t.balloon_no)

    return verified_dims + verified_tols + uncertain
