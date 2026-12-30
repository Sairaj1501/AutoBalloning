from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple
import fitz  # PyMuPDF

from ..models import BBox, DetectionItem, DetectionType
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

BALLOON_RADIUS = 7.2
NORMAL_BALLOON_COLOR = (49.0 / 255.0, 46.0 / 255.0, 129.0 / 255.0)  # Dark Indigo (#312E81)
CRITICAL_BALLOON_COLOR = NORMAL_BALLOON_COLOR  # Same dark indigo color for capsule rhombus balloons
DIM_COLOR = NORMAL_BALLOON_COLOR


def _balloon_radius(it: DetectionItem, balloon_scale: float = 1.0) -> float:
    label = it.balloon_no or ""
    r = BALLOON_RADIUS
    if len(label) == 3:
        r += 1.4
    elif len(label) >= 4:
        r += 2.2
    if it.is_critical:
        r *= 1.32
    sc = max(0.5, min(2.0, float(balloon_scale or 1.0)))
    return r * sc


def _boxes_overlap(a: BBox, b: BBox, pad: float = 1.5) -> bool:
    return not (
        a.x1 + pad < b.x0
        or a.x0 - pad > b.x1
        or a.y1 + pad < b.y0
        or a.y0 - pad > b.y1
    )


def _balloon_bbox(cx: float, cy: float, r: float) -> BBox:
    return BBox(x0=cx - r, y0=cy - r, x1=cx + r, y1=cy + r)


def _dist_point_to_bbox(px: float, py: float, b: BBox) -> Tuple[float, float, float]:
    """Return (distance, nearest_x, nearest_y) from point (px, py) to bbox edge."""
    nx = min(max(px, b.x0), b.x1)
    ny = min(max(py, b.y0), b.y1)
    return math.hypot(px - nx, py - ny), nx, ny


def _dist_point_to_segment(px: float, py: float, x0: float, y0: float, x1: float, y1: float) -> float:
    dx, dy = x1 - x0, y1 - y0
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-6:
        return math.hypot(px - x0, py - y0)
    t = max(0.0, min(1.0, ((px - x0) * dx + (py - y0) * dy) / len_sq))
    return math.hypot(px - (x0 + t * dx), py - (y0 + t * dy))


def _count_segment_hits(cx: float, cy: float, r: float, segments: List[Tuple[float, float, float, float]]) -> int:
    """Count vector drawing segments actually intersecting the balloon circle (true Euclidean clearance)."""
    if not segments:
        return 0
    bx0, by0, bx1, by1 = cx - r - 1.0, cy - r - 1.0, cx + r + 1.0, cy + r + 1.0
    hits = 0
    for x0, y0, x1, y1 in segments:
        if max(x0, x1) < bx0 or min(x0, x1) > bx1:
            continue
        if max(y0, y1) < by0 or min(y0, y1) > by1:
            continue
        if _dist_point_to_segment(cx, cy, x0, y0, x1, y1) <= r + 0.8:
            hits += 1
            if hits >= 8:
                break
    return hits


def _segments_intersect(
    ax0: float, ay0: float, ax1: float, ay1: float,
    bx0: float, by0: float, bx1: float, by1: float,
) -> bool:
    """Return True if segment A crosses segment B cleanly."""
    if max(ax0, ax1) < min(bx0, bx1) or max(bx0, bx1) < min(ax0, ax1):
        return False
    if max(ay0, ay1) < min(by0, by1) or max(by0, by1) < min(ay0, ay1):
        return False

    def orient(px: float, py: float, qx: float, qy: float, rx: float, ry: float) -> float:
        return (qx - px) * (ry - py) - (qy - py) * (rx - px)

    o1 = orient(ax0, ay0, ax1, ay1, bx0, by0)
    o2 = orient(ax0, ay0, ax1, ay1, bx1, by1)
    o3 = orient(bx0, by0, bx1, by1, ax0, ay0)
    o4 = orient(bx0, by0, bx1, by1, ax1, ay1)
    return (o1 * o2 < -1e-4) and (o3 * o4 < -1e-4)


def _leader_segment(cx: float, cy: float, r: float, bbox: BBox) -> Optional[Tuple[float, float, float, float]]:
    dist, nx, ny = _dist_point_to_bbox(cx, cy, bbox)
    if dist <= r + 9.0:
        return None
    dx, dy = nx - cx, ny - cy
    mag = max(1e-6, math.hypot(dx, dy))
    ux, uy = dx / mag, dy / mag
    return (cx + ux * r, cy + uy * r, nx - ux * 2.5, ny - uy * 2.5)


def _candidate_ring_positions(item: DetectionItem, r: float) -> List[Tuple[float, float]]:
    """Generate candidate balloon centers across 5 distance rings and 16 directions."""
    b = item.bbox
    half_w = b.width / 2.0
    half_h = b.height / 2.0

    # Preferred reading-direction angles first, then 16-point radial sweep
    if abs(item.angle - 270.0) < 15.0:
        base_angles_deg = [-90, 0, 180, 90, -45, -135, 45, 135, -67.5, -112.5, -22.5, -157.5, 22.5, 67.5, 112.5, 157.5]
    elif abs(item.angle - 90.0) < 15.0:
        base_angles_deg = [90, 0, 180, -90, 45, 135, -45, -135, 67.5, 112.5, 22.5, 157.5, -22.5, -67.5, -112.5, -157.5]
    else:
        base_angles_deg = [0, -90, 180, 90, -45, 45, -135, 135, -22.5, 22.5, -67.5, 67.5, -112.5, 112.5, -157.5, 157.5]

    rings = [r + 5.0, r + 14.0, r + 24.0, r + 36.0, r + 52.0]
    candidates: List[Tuple[float, float]] = []
    for ring_gap in rings:
        for deg in base_angles_deg:
            rad = math.radians(deg)
            ux, uy = math.cos(rad), math.sin(rad)
            # Offset from bbox boundary along unit direction
            cx = b.cx + ux * (abs(ux) * half_w + abs(uy) * half_h + ring_gap)
            cy = b.cy + uy * (abs(ux) * half_w + abs(uy) * half_h + ring_gap)
            candidates.append((cx, cy))
    return candidates


def compute_balloon_positions(
    detections: List[DetectionItem],
    page_sizes: dict[int, Tuple[float, float]],
    geom_contexts: Optional[Dict[int, PageGeometryContext]] = None,
    all_spans: Optional[List[TextSpan]] = None,
    force_auto: bool = False,
    balloon_scale: float = 1.0,
) -> int:
    """Compute minimum-interference circular balloon centers using text, geometry, frame, balloon, and leader-crossing costs."""
    overlap_count = 0
    by_page: dict[int, List[DetectionItem]] = {}
    for d in detections:
        by_page.setdefault(d.page_number, []).append(d)

    for pnum, items in by_page.items():
        pw, ph = page_sizes.get(pnum, (1190.0, 842.0))
        ctx = geom_contexts.get(pnum) if geom_contexts else None
        segs = ctx.roi_segments if ctx else []

        text_boxes: List[BBox] = [it.bbox for it in items]
        if all_spans:
            for sp in all_spans:
                if sp.page_number == pnum:
                    text_boxes.append(sp.bbox)

        placed_balloon_boxes: List[BBox] = []
        placed_leaders: List[Tuple[float, float, float, float]] = []

        # Reserve manually positioned balloons first unless force_auto is True
        if not force_auto:
            for it in items:
                if it.balloon_no and it.balloon_pos and len(it.balloon_pos) == 2:
                    r = _balloon_radius(it, balloon_scale)
                    cx, cy = it.balloon_pos
                    placed_balloon_boxes.append(_balloon_bbox(cx, cy, r))
                    lseg = _leader_segment(cx, cy, r, it.bbox)
                    if lseg is not None:
                        placed_leaders.append(lseg)

        for it in items:
            if not it.balloon_no:
                it.balloon_pos = None
                continue
            r = _balloon_radius(it, balloon_scale)

            if not force_auto and it.balloon_pos and len(it.balloon_pos) == 2:
                continue

            best_pos: Optional[Tuple[float, float]] = None
            best_cost = float("inf")
            best_hard_overlap = False

            for cx, cy in _candidate_ring_positions(it, r):
                cand_box = _balloon_bbox(cx, cy, r)
                cost = 0.0
                hard_overlap = False

                if cx - r < 4 or cx + r > pw - 4 or cy - r < 4 or cy + r > ph - 4:
                    cost += 100000.0
                    hard_overlap = True
                elif ctx and ctx.is_in_excluded_zone(cand_box):
                    cost += 60000.0
                    hard_overlap = True

                if any(_boxes_overlap(cand_box, tb, pad=1.2) for tb in text_boxes):
                    cost += 25000.0
                    hard_overlap = True

                if any(_boxes_overlap(cand_box, pb, pad=2.0) for pb in placed_balloon_boxes):
                    cost += 28000.0
                    hard_overlap = True

                cand_leader = _leader_segment(cx, cy, r, it.bbox)
                if cand_leader is not None:
                    for pl in placed_leaders:
                        if _segments_intersect(*cand_leader, *pl):
                            cost += 18000.0

                seg_hits = _count_segment_hits(cx, cy, r - 0.5, segs)
                cost += seg_hits * 650.0

                dist, _, _ = _dist_point_to_bbox(cx, cy, it.bbox)
                cost += dist * 2.5

                if cost < best_cost:
                    best_cost = cost
                    best_pos = (cx, cy)
                    best_hard_overlap = hard_overlap
                    if not hard_overlap and seg_hits == 0 and dist <= r + 10.0:
                        break

            if best_pos is None:
                best_pos = (it.bbox.x1 + r + 5.0, it.bbox.cy)
                best_hard_overlap = True

            if best_hard_overlap:
                overlap_count += 1

            it.balloon_pos = [round(best_pos[0], 2), round(best_pos[1], 2)]
            if force_auto:
                it.manual_modified = False
            placed_balloon_boxes.append(_balloon_bbox(best_pos[0], best_pos[1], r))
            lseg = _leader_segment(best_pos[0], best_pos[1], r, it.bbox)
            if lseg is not None:
                placed_leaders.append(lseg)

    return overlap_count


def check_balloon_collisions(
    detections: List[DetectionItem],
    page_sizes: dict[int, Tuple[float, float]],
    geom_contexts: Optional[Dict[int, PageGeometryContext]] = None,
    balloon_scale: float = 1.0,
) -> Dict[str, List[str]]:
    """Evaluate balloon-to-balloon, balloon-to-text, and balloon-to-geometry collisions for UI warnings."""
    warnings_by_id: Dict[str, List[str]] = {}
    by_page: dict[int, List[DetectionItem]] = {}
    for d in detections:
        if d.balloon_no and d.balloon_pos and len(d.balloon_pos) == 2:
            by_page.setdefault(d.page_number, []).append(d)

    for pnum, items in by_page.items():
        pw, ph = page_sizes.get(pnum, (1190.0, 842.0))
        ctx = geom_contexts.get(pnum) if geom_contexts else None
        segs = ctx.roi_segments if ctx else []

        for i, it in enumerate(items):
            cx, cy = it.balloon_pos[0], it.balloon_pos[1]
            r = _balloon_radius(it, balloon_scale)
            b = _balloon_bbox(cx, cy, r)
            w: List[str] = []

            if cx - r < 2 or cx + r > pw - 2 or cy - r < 2 or cy + r > ph - 2:
                w.append("Outside drawing sheet boundary")
            for j, other in enumerate(items):
                if i == j:
                    continue
                orad = _balloon_radius(other, balloon_scale)
                ob = _balloon_bbox(other.balloon_pos[0], other.balloon_pos[1], orad)
                if _boxes_overlap(b, ob, pad=0.8):
                    w.append(f"Overlaps balloon #{other.balloon_no}")
                    break
            for other in items:
                if _boxes_overlap(b, other.bbox, pad=0.5):
                    w.append(f"Covers dimension text ({other.nominal or other.raw_text})")
                    break
            if _count_segment_hits(cx, cy, r - 0.8, segs) >= 2:
                w.append("Overlaps drawing geometry lines")
            if w:
                warnings_by_id[it.id] = w
    return warnings_by_id


def render_balloons_onto_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    detections: List[DetectionItem],
    balloon_scale: float = 1.0,
) -> None:
    """Overlay vector balloons (Dark Indigo circles for normal, Dark Indigo rhombuses for critical capsule dimensions) & 90-deg labels."""
    sc = max(0.5, min(2.0, float(balloon_scale or 1.0)))
    helv_font = fitz.Font("helv")
    doc = fitz.open(input_pdf_path)
    try:
        by_page: dict[int, List[DetectionItem]] = {}
        for d in detections:
            by_page.setdefault(d.page_number, []).append(d)

        for pnum, items in by_page.items():
            if pnum < 1 or pnum > len(doc):
                continue
            page = doc[pnum - 1]
            shape = page.new_shape()

            # 1. Draw leader lines first (behind balloons) when offset
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                r = _balloon_radius(it, sc)
                col = CRITICAL_BALLOON_COLOR if it.is_critical else NORMAL_BALLOON_COLOR
                lseg = _leader_segment(cx, cy, r, it.bbox)
                if lseg is not None:
                    shape.draw_line(fitz.Point(lseg[0], lseg[1]), fitz.Point(lseg[2], lseg[3]))
                    shape.finish(color=col, width=0.75 * max(0.85, sc))

            # 2. Draw circular (normal/indigo) or rhombus (critical/red) balloons
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                r = _balloon_radius(it, sc)
                col = CRITICAL_BALLOON_COLOR if it.is_critical else NORMAL_BALLOON_COLOR
                if it.is_critical:
                    pts = [
                        fitz.Point(cx, cy - r),
                        fitz.Point(cx + r, cy),
                        fitz.Point(cx, cy + r),
                        fitz.Point(cx - r, cy),
                        fitz.Point(cx, cy - r),
                    ]
                    shape.draw_polyline(pts)
                    shape.finish(color=col, fill=(1.0, 1.0, 1.0), width=1.25 * max(0.85, sc), closePath=True)
                else:
                    shape.draw_circle(fitz.Point(cx, cy), r)
                    shape.finish(color=col, fill=(1.0, 1.0, 1.0), width=1.15 * max(0.85, sc))

            shape.commit(overlay=True)

            # 3. Draw 90-degree rotated, centered integer labels around each balloon center
            label_rot_matrix = fitz.Matrix(90)
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                label = it.balloon_no or "?"
                r = _balloon_radius(it, sc)
                inner_r = (r / 1.32) if it.is_critical else r
                col = CRITICAL_BALLOON_COLOR if it.is_critical else NORMAL_BALLOON_COLOR
                base_fs = (7.0 if len(label) <= 2 else (5.8 if len(label) == 3 else 5.0)) * sc
                max_w = inner_r * 1.50
                tw = helv_font.text_length(label, fontsize=base_fs)
                font_size = base_fs * (max_w / tw) if tw > max_w else base_fs
                tw = helv_font.text_length(label, fontsize=font_size)

                page.insert_text(
                    fitz.Point(cx - tw / 2.0, cy + font_size * 0.36),
                    label,
                    fontsize=font_size,
                    fontname="helv",
                    color=col,
                    morph=(fitz.Point(cx, cy), label_rot_matrix),
                )

        doc.save(output_pdf_path, garbage=3, deflate=True)
    finally:
        doc.close()
