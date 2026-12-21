from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple
import fitz  # PyMuPDF

from ..models import BBox, DetectionItem, DetectionType
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

BALLOON_RADIUS = 7.2
HEX_RADIUS = 8.2
DIM_COLOR = (1.0, 0.0, 15.0 / 255.0)  # Official ABB Red (#FF000F)
TOL_COLOR = (0.12, 0.14, 0.16)  # ABB Dark Charcoal (#1F2328)


def _balloon_radius(it: DetectionItem) -> float:
    label = it.balloon_no or ""
    r = HEX_RADIUS if it.type == DetectionType.TOLERANCE else BALLOON_RADIUS
    if len(label) == 3:
        r += 1.5
    elif len(label) >= 4:
        r += 2.4
    return r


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


def _candidate_ring_positions(item: DetectionItem, r: float) -> List[Tuple[float, float]]:
    """Generate candidate balloon centers across 4 distance rings and 16 directions."""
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

    rings = [r + 5.0, r + 14.0, r + 24.0, r + 36.0]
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
) -> int:
    """Compute minimum-interference balloon centers using text, geometry, frame, and balloon collision costs."""
    overlap_count = 0
    by_page: dict[int, List[DetectionItem]] = {}
    for d in detections:
        by_page.setdefault(d.page_number, []).append(d)

    for pnum, items in by_page.items():
        pw, ph = page_sizes.get(pnum, (1190.0, 842.0))
        ctx = geom_contexts.get(pnum) if geom_contexts else None
        segs = ctx.roi_segments if ctx else []

        # Text obstacles: all extracted spans + all detection boxes on this page
        text_boxes: List[BBox] = [it.bbox for it in items]
        if all_spans:
            for sp in all_spans:
                if sp.page_number == pnum:
                    text_boxes.append(sp.bbox)

        placed_balloon_boxes: List[BBox] = []

        for it in items:
            if not it.balloon_no:
                it.balloon_pos = None
                continue
            r = _balloon_radius(it)

            if it.balloon_pos and len(it.balloon_pos) == 2:
                cx, cy = it.balloon_pos
                placed_balloon_boxes.append(_balloon_bbox(cx, cy, r))
                continue

            best_pos: Optional[Tuple[float, float]] = None
            best_cost = float("inf")
            best_hard_overlap = False

            for cx, cy in _candidate_ring_positions(it, r):
                cand_box = _balloon_bbox(cx, cy, r)
                cost = 0.0
                hard_overlap = False

                # 1. Keep strictly inside active drawing frame (or page margins)
                if cx - r < 4 or cx + r > pw - 4 or cy - r < 4 or cy + r > ph - 4:
                    cost += 100000.0
                    hard_overlap = True
                elif ctx and ctx.is_in_excluded_zone(cand_box):
                    cost += 60000.0
                    hard_overlap = True

                # 2. Avoid covering any text on the drawing
                if any(_boxes_overlap(cand_box, tb, pad=1.2) for tb in text_boxes):
                    cost += 25000.0
                    hard_overlap = True

                # 3. Avoid overlapping any previously placed balloon
                if any(_boxes_overlap(cand_box, pb, pad=2.0) for pb in placed_balloon_boxes):
                    cost += 25000.0
                    hard_overlap = True

                # 4. Avoid part geometry / dimension & extension lines
                seg_hits = _count_segment_hits(cx, cy, r - 0.5, segs)
                cost += seg_hits * 600.0

                # 5. Mild preference for proximity to the target dimension
                dist, _, _ = _dist_point_to_bbox(cx, cy, it.bbox)
                cost += dist * 2.0

                if cost < best_cost:
                    best_cost = cost
                    best_pos = (cx, cy)
                    best_hard_overlap = hard_overlap
                    # Early stop if we found a zero-collision, zero-geometry-hit nearby slot
                    if not hard_overlap and seg_hits == 0 and dist <= r + 10.0:
                        break

            if best_pos is None:
                best_pos = (it.bbox.x1 + r + 5.0, it.bbox.cy)
                best_hard_overlap = True

            if best_hard_overlap:
                overlap_count += 1

            it.balloon_pos = [round(best_pos[0], 2), round(best_pos[1], 2)]
            placed_balloon_boxes.append(_balloon_bbox(best_pos[0], best_pos[1], r))

    return overlap_count


def _hexagon_points(cx: float, cy: float, r: float) -> List[fitz.Point]:
    """Return 6 vertices of a regular hexagon centered at (cx, cy)."""
    pts: List[fitz.Point] = []
    for k in range(6):
        ang = math.radians(60.0 * k)
        pts.append(fitz.Point(cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def render_balloons_onto_pdf(
    input_pdf_path: str,
    output_pdf_path: str,
    detections: List[DetectionItem],
) -> None:
    """Overlay vector circles (Dim), regular hexagons (Tol), short leader lines, and 90-deg centered labels."""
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

            # 1. Draw leader lines first (behind balloon shapes) when balloon is offset from dimension text
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                is_tol = it.type == DetectionType.TOLERANCE
                r = _balloon_radius(it)
                color = TOL_COLOR if is_tol else DIM_COLOR

                dist, nx, ny = _dist_point_to_bbox(cx, cy, it.bbox)
                if dist > r + 9.0:
                    dx, dy = nx - cx, ny - cy
                    mag = max(1e-6, math.hypot(dx, dy))
                    ux, uy = dx / mag, dy / mag
                    p_start = fitz.Point(cx + ux * r, cy + uy * r)
                    p_end = fitz.Point(nx - ux * 2.5, ny - uy * 2.5)
                    shape.draw_line(p_start, p_end)
                    shape.finish(color=color, width=0.75)

            # 2. Draw circular (Dim) and regular hexagonal (Tol) balloons
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                is_tol = it.type == DetectionType.TOLERANCE
                color = TOL_COLOR if is_tol else DIM_COLOR
                r = _balloon_radius(it)

                if is_tol:
                    pts = _hexagon_points(cx, cy, r)
                    shape.draw_polyline(pts + [pts[0]])
                    shape.finish(color=color, fill=(1.0, 1.0, 1.0), width=1.15, closePath=True)
                else:
                    shape.draw_circle(fitz.Point(cx, cy), r)
                    shape.finish(color=color, fill=(1.0, 1.0, 1.0), width=1.15)

            shape.commit(overlay=True)

            # 3. Draw 90-degree rotated, centered labels around each balloon center (matching ABB drawing annotations)
            label_rot_matrix = fitz.Matrix(90)
            for it in items:
                if not it.balloon_no or not it.balloon_pos or len(it.balloon_pos) != 2:
                    continue
                cx, cy = it.balloon_pos
                is_tol = it.type == DetectionType.TOLERANCE
                color = TOL_COLOR if is_tol else DIM_COLOR
                label = it.balloon_no or "?"
                r = _balloon_radius(it)
                base_fs = 7.0 if len(label) <= 2 else (5.8 if len(label) == 3 else 5.0)
                max_w = r * 1.56
                tw = helv_font.text_length(label, fontsize=base_fs)
                font_size = base_fs * (max_w / tw) if tw > max_w else base_fs
                tw = helv_font.text_length(label, fontsize=font_size)

                page.insert_text(
                    fitz.Point(cx - tw / 2.0, cy + font_size * 0.36),
                    label,
                    fontsize=font_size,
                    fontname="helv",
                    color=color,
                    morph=(fitz.Point(cx, cy), label_rot_matrix),
                )

        doc.save(output_pdf_path, garbage=3, deflate=True)
    finally:
        doc.close()
