from __future__ import annotations

from typing import List, Tuple

from ..models import DetectionItem, DetectionStatus, DetectionType, PageInfo


def _priority_rank(item: DetectionItem) -> int:
    """Enforce ABB inspection order: 1=Material, 2=Surface Code, 3=Surface Treatment, 4..N=Dimensions/Other."""
    if item.type == DetectionType.MATERIAL:
        return 0
    if item.type == DetectionType.SURFACE_CODE:
        return 1
    if item.type == DetectionType.SURFACE_TREATMENT:
        return 2
    return 3


def _sort_key(item: DetectionItem, page_map: dict[int, PageInfo]) -> Tuple[int, int, int, int, str]:
    """Deterministic ordering: Priority (Material=1, Surface Code=2, Surface Treatment=3), then top-to-bottom / left-to-right."""
    prio = _priority_rank(item)
    if prio < 3:
        return (prio, item.page_number, 0, 0, item.id)

    pinfo = page_map.get(item.page_number)
    if pinfo and pinfo.height > pinfo.width and abs(item.angle - 270.0) < 15.0:
        primary = int(item.bbox.cx // 18)
        secondary = int(-item.bbox.cy // 18)
    else:
        primary = int(item.bbox.cy // 18)
        secondary = int(item.bbox.cx // 18)

    return (prio, item.page_number, primary, secondary, item.id)


def assign_sequential_numbers(
    detections: List[DetectionItem],
    pages: List[PageInfo],
    preserve_manual_numbers: bool = False,
) -> List[DetectionItem]:
    """Assign one unified sequential integer sequence (1..N) across ALL inspectable characteristics.

    Rules:
    - No T-prefixed balloon IDs (T1, T2, ...).
    - Separate genuine identical values retain separate sequential IDs.
    - Uncertain detections remain unnumbered until verified.
    """
    page_map = {p.page_number: p for p in pages}

    verified = [d for d in detections if d.status != DetectionStatus.NEEDS_VERIFICATION]
    uncertain = [d for d in detections if d.status == DetectionStatus.NEEDS_VERIFICATION]

    verified.sort(key=lambda d: _sort_key(d, page_map))
    uncertain.sort(key=lambda d: _sort_key(d, page_map))

    # Uncertain candidates must NOT receive automatic balloons until verified by user
    for u in uncertain:
        u.balloon_no = ""
        u.balloon_pos = None

    if not preserve_manual_numbers:
        for idx, d in enumerate(verified, start=1):
            d.balloon_no = str(idx)
    else:
        # Preserve only pure integer IDs if unambiguous; strip any legacy T-prefix
        used_nums = set()
        for d in verified:
            if d.balloon_no and d.balloon_no.isdigit() and d.balloon_no not in used_nums:
                used_nums.add(d.balloon_no)
            else:
                d.balloon_no = ""
        next_num = 1
        for d in verified:
            if not d.balloon_no:
                while str(next_num) in used_nums:
                    next_num += 1
                d.balloon_no = str(next_num)
                used_nums.add(d.balloon_no)

    return verified + uncertain
