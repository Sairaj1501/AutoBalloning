from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import cv2
import fitz  # PyMuPDF
import numpy as np

from ..models import BBox, ExcludedRegionInfo
from .iso2768 import detect_general_tolerance_table_boxes
from .sheet_templates import identify_sheet_template
from .text_extractor import TextSpan

EXTRA_NOTE_KEYWORDS = (
    "detail ",
    "scale ",
    "origin point",
    "end point",
    "bending coordinates",
    "total length",
)


@dataclass
class PageGeometryContext:
    page_number: int
    page_width: float
    page_height: float
    page_rotation: int = 0
    template_name: str = "GENERIC_ENGINEERING_SHEET"
    inner_frame: Optional[BBox] = None
    outer_frame: Optional[BBox] = None
    title_block_bounds: Optional[BBox] = None
    excluded_regions: List[ExcludedRegionInfo] = field(default_factory=list)
    excluded_zones: List[BBox] = field(default_factory=list)
    line_segments: List[Tuple[float, float, float, float]] = field(default_factory=list)
    roi_segments: List[Tuple[float, float, float, float]] = field(default_factory=list)
    arrowheads: List[Tuple[float, float]] = field(default_factory=list)
    arc_boxes: List[BBox] = field(default_factory=list)
    small_circles: List[Tuple[float, float, float]] = field(default_factory=list)
    gdt_frame_boxes: List[BBox] = field(default_factory=list)
    roughness_symbols: List[BBox] = field(default_factory=list)
    capsule_boxes: List[BBox] = field(default_factory=list)
    general_tol_table_count: int = 0

    def is_inside_active_frame(self, bbox: BBox) -> bool:
        cx, cy = bbox.cx, bbox.cy
        if self.inner_frame is not None:
            return (
                (self.inner_frame.x0 + 2.5) <= cx <= (self.inner_frame.x1 - 2.5)
                and (self.inner_frame.y0 + 2.5) <= cy <= (self.inner_frame.y1 - 2.5)
            )
        mx = max(36.0, self.page_width * 0.05)
        my = max(36.0, self.page_height * 0.04)
        return mx <= cx <= (self.page_width - mx) and my <= cy <= (self.page_height - my)

    def get_exclusion_reason(self, bbox: BBox) -> Optional[str]:
        if not self.is_inside_active_frame(bbox):
            return "Outside active inner drawing frame (border/grid region)"
        cx, cy = bbox.cx, bbox.cy
        for er in self.excluded_regions:
            b = er.bbox
            if b.x0 <= cx <= b.x1 and b.y0 <= cy <= b.y1:
                return f"Inside excluded template region: {er.label}"
        for z in self.excluded_zones:
            if z.x0 <= cx <= z.x1 and z.y0 <= cy <= z.y1:
                return "Inside excluded note/table region"
        return None

    def is_in_excluded_zone(self, bbox: BBox) -> bool:
        return self.get_exclusion_reason(bbox) is not None

    def assess_engineering_context(self, bbox: BBox, angle: float = 0.0) -> Tuple[str, float, str]:
        """
        Evaluate real dimension-line, extension-line, arrowhead, and leader-line geometry around bbox.
        Returns (strength: 'strong'|'weak'|'none', confidence_score, description).
        """
        segs = self.roi_segments or self.line_segments
        if not segs:
            return ("none", 0.55, "No vector lines on page")

        # 1. Check nearby arrowheads within 55 pt of text center
        nearby_arrows = sum(
            1 for ax, ay in self.arrowheads
            if math.hypot(ax - bbox.cx, ay - bbox.cy) <= 55.0
        )

        # 2. Check aligned dimension/leader lines (parallel to text orientation) and perpendicular extension lines
        ex0, ey0 = bbox.x0 - 20.0, bbox.y0 - 20.0
        ex1, ey1 = bbox.x1 + 20.0, bbox.y1 + 20.0
        text_is_vertical = abs(angle - 90.0) < 20.0 or abs(angle - 270.0) < 20.0

        aligned_lines = 0
        perp_lines = 0
        any_lines = 0

        for x0, y0, x1, y1 in segs:
            if max(x0, x1) < ex0 or min(x0, x1) > ex1:
                continue
            if max(y0, y1) < ey0 or min(y0, y1) > ey1:
                continue
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len < 3.0:
                continue
            any_lines += 1
            seg_ang = abs(math.degrees(math.atan2(y1 - y0, x1 - x0))) % 180.0
            is_vert_seg = abs(seg_ang - 90.0) < 18.0
            is_horiz_seg = seg_ang < 18.0 or seg_ang > 162.0

            if text_is_vertical:
                if is_vert_seg:
                    aligned_lines += 1
                elif is_horiz_seg:
                    perp_lines += 1
            else:
                if is_horiz_seg:
                    aligned_lines += 1
                elif is_vert_seg:
                    perp_lines += 1

        has_arc = self.has_nearby_arc(bbox, radius=24.0)

        if nearby_arrows >= 1 or (aligned_lines >= 1 and perp_lines >= 1) or has_arc:
            parts = []
            if nearby_arrows:
                parts.append(f"{nearby_arrows} arrowhead(s)")
            if aligned_lines:
                parts.append(f"{aligned_lines} aligned dim line(s)")
            if perp_lines:
                parts.append(f"{perp_lines} extension line(s)")
            if has_arc:
                parts.append("arc geometry")
            return ("strong", 0.93, ", ".join(parts))

        if any_lines >= 1:
            return ("weak", 0.80, f"{any_lines} nearby vector line(s) without confirmed arrowhead/extension pair")

        return ("none", 0.55, "No nearby dimension, extension, or leader lines")

    def has_nearby_line(self, bbox: BBox, radius: float = 24.0) -> bool:
        strength, _, _ = self.assess_engineering_context(bbox)
        return strength in ("strong", "weak")

    def has_nearby_diameter_glyph(self, bbox: BBox, angle: float = 0.0) -> bool:
        """Check for a genuine Ø vector glyph (small circle + diagonal slash) strictly on the leading side of bbox."""
        ang = angle % 360.0
        if min(abs(ang - 45.0), abs(ang - 135.0), abs(ang - 225.0), abs(ang - 315.0)) < 20.0:
            lx0, ly0, lx1, ly1 = bbox.x0 - 11.0, bbox.y0 - 11.0, bbox.x1 + 11.0, bbox.y1 + 11.0
        elif abs(ang - 270.0) < 15.0:
            lx0, ly0, lx1, ly1 = bbox.x0 - 4.0, bbox.y1 - 5.0, bbox.x1 + 4.0, bbox.y1 + 10.0
        elif abs(ang - 90.0) < 15.0:
            lx0, ly0, lx1, ly1 = bbox.x0 - 4.0, bbox.y0 - 10.0, bbox.x1 + 4.0, bbox.y0 + 5.0
        elif abs(ang - 180.0) < 15.0:
            lx0, ly0, lx1, ly1 = bbox.x1 - 5.0, bbox.y0 - 4.0, bbox.x1 + 10.0, bbox.y1 + 4.0
        else:
            lx0, ly0, lx1, ly1 = bbox.x0 - 10.0, bbox.y0 - 4.0, bbox.x0 + 5.0, bbox.y1 + 4.0

        segs = self.roi_segments or self.line_segments
        for cx, cy, r in self.small_circles:
            if not (1.6 <= r <= 3.8):
                continue
            if not (lx0 <= cx <= lx1 and ly0 <= cy <= ly1):
                continue
            for x0, y0, x1, y1 in segs:
                if max(x0, x1) < cx - 4.0 or min(x0, x1) > cx + 4.0:
                    continue
                if max(y0, y1) < cy - 4.0 or min(y0, y1) > cy + 4.0:
                    continue
                if abs(x1 - x0) > 1.0 and abs(y1 - y0) > 1.0:
                    return True
        return False

    def has_nearby_degree_glyph(self, bbox: BBox, angle: float = 0.0) -> bool:
        """Check for a tiny degree circle (°) strictly on the trailing side of bbox."""
        if abs(angle - 270.0) < 15.0:
            tx0, ty0, tx1, ty1 = bbox.x0 - 3.0, bbox.y0 - 8.0, bbox.x1 + 3.0, bbox.y0 + 4.0
        elif abs(angle - 90.0) < 15.0:
            tx0, ty0, tx1, ty1 = bbox.x0 - 3.0, bbox.y1 - 4.0, bbox.x1 + 3.0, bbox.y1 + 8.0
        elif abs(angle - 180.0) < 15.0:
            tx0, ty0, tx1, ty1 = bbox.x0 - 8.0, bbox.y0 - 3.0, bbox.x0 + 4.0, bbox.y1 + 3.0
        else:
            tx0, ty0, tx1, ty1 = bbox.x1 - 4.0, bbox.y0 - 3.0, bbox.x1 + 8.0, bbox.y1 + 3.0

        for cx, cy, r in self.small_circles:
            if 0.45 <= r <= 2.1 and tx0 <= cx <= tx1 and ty0 <= cy <= ty1:
                return True
        return False

    def has_nearby_arc(self, bbox: BBox, radius: float = 20.0) -> bool:
        ax0, ay0 = bbox.x0 - radius, bbox.y0 - radius
        ax1, ay1 = bbox.x1 + radius, bbox.y1 + radius
        for ab in self.arc_boxes:
            if not (ab.x1 < ax0 or ab.x0 > ax1 or ab.y1 < ay0 or ab.y0 > ay1):
                return True
        return False

    def has_nearby_roughness_symbol(self, bbox: BBox, radius: float = 26.0) -> bool:
        ax0, ay0 = bbox.x0 - radius, bbox.y0 - radius
        ax1, ay1 = bbox.x1 + radius, bbox.y1 + radius
        for rb in self.roughness_symbols:
            if not (rb.x1 < ax0 or rb.x0 > ax1 or rb.y1 < ay0 or rb.y0 > ay1):
                return True
        return False

    def is_inside_capsule(self, bbox: BBox) -> bool:
        """Return True when bbox is enclosed inside a CAD capsule/stadium critical-dimension frame."""
        if not self.capsule_boxes:
            return False
        b_area = max(1.0, bbox.width * bbox.height)
        for cb in self.capsule_boxes:
            # Capsule must be a dimension-sized frame, not a large part contour
            if min(cb.width, cb.height) > 38.0 or max(cb.width, cb.height) > 135.0:
                continue
            if cb.width > bbox.width + 42.0 or cb.height > bbox.height + 42.0:
                continue
            # Full containment (with small padding) or >= 45% overlap around span center
            ix0, iy0 = max(cb.x0, bbox.x0), max(cb.y0, bbox.y0)
            ix1, iy1 = min(cb.x1, bbox.x1), min(cb.y1, bbox.y1)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            inter = (ix1 - ix0) * (iy1 - iy0)
            contained = (
                cb.x0 - 2.5 <= bbox.x0
                and cb.x1 + 2.5 >= bbox.x1
                and cb.y0 - 2.5 <= bbox.y0
                and cb.y1 + 2.5 >= bbox.y1
            )
            if contained or (inter / b_area >= 0.45 and cb.x0 - 4.0 <= bbox.cx <= cb.x1 + 4.0 and cb.y0 - 4.0 <= bbox.cy <= cb.y1 + 4.0):
                return True
        return False

    def get_zone(self, bbox: BBox) -> str:
        """Map coordinate inside inner_frame to ABB grid zone (e.g., A1..H12 or A1..F8)."""
        fx0 = self.inner_frame.x0 if self.inner_frame else 0.0
        fy0 = self.inner_frame.y0 if self.inner_frame else 0.0
        fw = self.inner_frame.width if self.inner_frame else self.page_width
        fh = self.inner_frame.height if self.inner_frame else self.page_height

        rx = min(0.999, max(0.0, (bbox.cx - fx0) / max(1.0, fw)))
        ry = min(0.999, max(0.0, (bbox.cy - fy0) / max(1.0, fh)))

        if "A2" in self.template_name:
            cols = ("A", "B", "C", "D", "E", "F", "G", "H")
            num_rows = 12
        else:
            cols = ("A", "B", "C", "D", "E", "F")
            num_rows = 8

        if self.page_height > self.page_width:
            col_idx = min(len(cols) - 1, int(rx * len(cols)))
            row_idx = min(num_rows, max(1, int((1.0 - ry) * num_rows) + 1))
            return f"{cols[col_idx]}{row_idx}"
        else:
            row_letters = list(reversed(cols))
            row_idx = min(len(row_letters) - 1, int(ry * len(row_letters)))
            col_idx = min(num_rows, max(1, int((1.0 - rx) * num_rows) + 1))
            return f"{row_letters[row_idx]}{col_idx}"


def _detect_frames_via_opencv(page: fitz.Page, pw: float, ph: float) -> List[BBox]:
    dpi = 100
    scale = dpi / 72.0
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if pix.n >= 3 else img
    _, bw = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)
    contours, _ = cv2.findContours(bw, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
    frames: List[BBox] = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        pw_c, ph_c = w / scale, h / scale
        if pw_c > pw * 0.68 and ph_c > ph * 0.68:
            frames.append(BBox(x0=x / scale, y0=y / scale, x1=(x + w) / scale, y1=(y + h) / scale))
    return frames


def _detect_capsules_via_opencv(page: fitz.Page) -> List[BBox]:
    """Detect closed capsule/stadium outlines (critical inspection dimension frames) via inner hole contours."""
    dpi = 180
    scale = dpi / 72.0
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if pix.n >= 3 else img
    _, bw = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)
    contours, hierarchy = cv2.findContours(bw, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)
    if hierarchy is None:
        return []

    capsules: List[BBox] = []
    for idx, c in enumerate(contours):
        # Inner hole contours are immune to external dimension lines touching the capsule outside
        if hierarchy[0][idx][3] == -1:
            continue
        x, y, w, h = cv2.boundingRect(c)
        pw_pt, ph_pt = w / scale, h / scale
        if not (7.0 <= min(pw_pt, ph_pt) <= 38.0 and 11.0 <= max(pw_pt, ph_pt) <= 135.0):
            continue
        if len(c) < 6:
            continue

        rect_min = cv2.minAreaRect(c)
        rw_px, rh_px = rect_min[1]
        if rw_px < 1.0 or rh_px < 1.0:
            continue
        short_px, long_px = min(rw_px, rh_px), max(rw_px, rh_px)
        if long_px / short_px < 1.20:
            continue

        cnt_area = cv2.contourArea(c)
        hull = cv2.convexHull(c)
        hull_area = cv2.contourArea(hull)
        if hull_area <= 1.0 or (cnt_area / hull_area) < 0.88:
            continue

        extent = hull_area / max(1.0, rw_px * rh_px)
        if not (0.68 <= extent <= 0.955):
            continue

        # Check all 4 corners of the minimum-area bounding box: capsules curve inward away from all 4 corners
        box_pts = cv2.boxPoints(rect_min).astype(np.float32)
        c_pts = c.reshape(-1, 2).astype(np.float32)
        min_corner_ratio = min(
            float(np.min(np.linalg.norm(c_pts - corner, axis=1))) / short_px
            for corner in box_pts
        )
        if min_corner_ratio < 0.085:
            continue

        capsules.append(
            BBox(
                x0=round(x / scale, 2),
                y0=round(y / scale, 2),
                x1=round((x + w) / scale, 2),
                y1=round((y + h) / scale, 2),
            )
        )
    return capsules


def analyze_page_geometry(pdf_path: str, page_number: int, spans: List[TextSpan]) -> PageGeometryContext:
    """Detect frames, ABB template exclusion regions, arrowheads, GD&T frames, and ROI segments."""
    doc = fitz.open(pdf_path)
    try:
        page = doc[page_number - 1]
        rect = page.rect
        pw, ph = float(rect.width), float(rect.height)
        ctx = PageGeometryContext(
            page_number=page_number,
            page_width=pw,
            page_height=ph,
            page_rotation=int(page.rotation or 0),
        )

        big_frame_rects: List[BBox] = []
        structural_rects: List[BBox] = []
        candidate_gdt_rects: List[BBox] = []
        candidate_capsules: List[BBox] = []

        for d in page.get_drawings() or []:
            d_rect = d.get("rect")
            items = d.get("items", [])

            if d_rect:
                rw, rh = float(d_rect.width), float(d_rect.height)
                bb = BBox(x0=float(d_rect.x0), y0=float(d_rect.y0), x1=float(d_rect.x1), y1=float(d_rect.y1))

                # 1. Outer / Inner drawing frames
                if rw > pw * 0.68 and rh > ph * 0.68:
                    big_frame_rects.append(bb)
                # 2. Structural template boxes & narrow edge strips
                elif (
                    (rw < pw * 0.14 and rh > ph * 0.12 and rw > 12.0)
                    or (rh < ph * 0.14 and rw > pw * 0.12 and rh > 12.0)
                    or (
                        ((rw > pw * 0.08 and rh > 14.0) or (rh > ph * 0.08 and rw > 14.0))
                        and rw < pw * 0.45
                        and rh < ph * 0.45
                        and (rw * rh) < (pw * ph * 0.16)
                    )
                ):
                    structural_rects.append(bb)
                # 3. Arrowhead triangles (small filled or closed triangular paths, 2..12 pt)
                elif 2.0 <= max(rw, rh) <= 13.0 and 0.8 <= min(rw, rh) <= 8.0 and (d.get("fill") is not None or len(items) in (3, 4)):
                    ctx.arrowheads.append((bb.cx, bb.cy))
                # 3b. Single-path capsule / stadium critical-dimension frame (hollow curved loop)
                elif (
                    d.get("fill") is None
                    and 7.0 <= min(rw, rh) <= 38.0
                    and 11.0 <= max(rw, rh) <= 135.0
                    and (max(rw, rh) / max(1.0, min(rw, rh))) >= 1.20
                    and (any(it[0] in ("c", "qu") for it in items) or len(items) >= 8)
                ):
                    candidate_capsules.append(bb)
                # 4. Small GD&T feature-control frame rectangles
                elif (10.0 <= rw <= 32.0 and 16.0 <= rh <= 95.0) or (16.0 <= rw <= 95.0 and 10.0 <= rh <= 32.0):
                    candidate_gdt_rects.append(bb)
                # 5. Small circle glyphs (Ø or °) — both curve-based and polygonal closed loops
                elif 1.0 <= rw <= 11.5 and 1.0 <= rh <= 11.5 and abs(rw - rh) <= 2.0:
                    has_curve = any(it[0] in ("c", "qu") for it in items)
                    is_poly_loop = len(items) >= 4 and all(it[0] == "l" for it in items)
                    if has_curve or is_poly_loop:
                        ctx.small_circles.append((bb.cx, bb.cy, (rw + rh) / 4.0))
                # 6. Vector surface roughness checkmark / triangle glyph (~4..24pt, diagonal strokes)
                elif 4.5 <= rw <= 24.0 and 4.5 <= rh <= 24.0 and 2 <= len(items) <= 6:
                    diag_legs = 0
                    for it in items:
                        if it[0] == "l":
                            p1, p2 = it[1], it[2]
                            dx_l, dy_l = abs(float(p2.x) - float(p1.x)), abs(float(p2.y) - float(p1.y))
                            if dx_l >= 1.2 and dy_l >= 1.8:
                                slope_deg = math.degrees(math.atan2(dy_l, dx_l))
                                if 35.0 <= slope_deg <= 82.0:
                                    diag_legs += 1
                    if diag_legs >= 2:
                        ctx.roughness_symbols.append(bb)

            for item in items:
                kind = item[0]
                if kind == "l":
                    p1, p2 = item[1], item[2]
                    ctx.line_segments.append((float(p1.x), float(p1.y), float(p2.x), float(p2.y)))
                elif kind == "re":
                    r = item[1]
                    ctx.line_segments.append((float(r.x0), float(r.y0), float(r.x1), float(r.y0)))
                    ctx.line_segments.append((float(r.x1), float(r.y0), float(r.x1), float(r.y1)))
                    ctx.line_segments.append((float(r.x1), float(r.y1), float(r.x0), float(r.y1)))
                    ctx.line_segments.append((float(r.x0), float(r.y1), float(r.x0), float(r.y0)))
                elif kind == "c" and d_rect:
                    if d_rect.width > 12.0 or d_rect.height > 12.0:
                        ctx.arc_boxes.append(
                            BBox(x0=float(d_rect.x0), y0=float(d_rect.y0), x1=float(d_rect.x1), y1=float(d_rect.y1))
                        )

        if not big_frame_rects:
            big_frame_rects = _detect_frames_via_opencv(page, pw, ph)

        if big_frame_rects:
            big_frame_rects.sort(key=lambda b: b.width * b.height, reverse=True)
            unique_big: List[BBox] = []
            for b in big_frame_rects:
                if not any(
                    abs(u.x0 - b.x0) < 3.0 and abs(u.y0 - b.y0) < 3.0 and abs(u.x1 - b.x1) < 3.0 and abs(u.y1 - b.y1) < 3.0
                    for u in unique_big
                ):
                    unique_big.append(b)
            ctx.outer_frame = unique_big[0]
            ctx.inner_frame = unique_big[1] if len(unique_big) >= 2 else unique_big[0]

        page_spans = [s for s in spans if s.page_number == page_number]

        # Step 3: Template-based region identification (replaces fragile padding heuristics)
        template, template_exclusions = identify_sheet_template(
            pw, ph, ctx.inner_frame, page_spans, structural_rects
        )
        ctx.template_name = template.name
        ctx.excluded_regions = template_exclusions
        for er in template_exclusions:
            ctx.excluded_zones.append(er.bbox)
            if "Title Block" in er.label:
                ctx.title_block_bounds = er.bbox

        # Non-inspection view labels inside active drawing (DETAIL C, SCALE 2:1, Origin point, etc.)
        for sp in page_spans:
            if not ctx.is_inside_active_frame(sp.bbox):
                continue
            tl = sp.text.lower()
            tl_ns = tl.replace(" ", "")
            if any(k in tl or k.replace(" ", "") in tl_ns for k in EXTRA_NOTE_KEYWORDS):
                nb = BBox(x0=sp.bbox.x0 - 3, y0=sp.bbox.y0 - 3, x1=sp.bbox.x1 + 3, y1=sp.bbox.y1 + 3)
                ctx.excluded_regions.append(ExcludedRegionInfo(label="Drawing Note / View Label", bbox=nb))
                ctx.excluded_zones.append(nb)

        # Dynamically exclude General Tolerance / Permissible Deviation Range Matrices anywhere on sheet
        tol_table_boxes = detect_general_tolerance_table_boxes(page_spans, pw, ph)
        ctx.general_tol_table_count = len(tol_table_boxes)
        for tb in tol_table_boxes:
            ctx.excluded_regions.append(ExcludedRegionInfo(label="General Tolerance Reference Table", bbox=tb))
            ctx.excluded_zones.append(tb)

        for gr in candidate_gdt_rects:
            if not ctx.is_in_excluded_zone(gr):
                ctx.gdt_frame_boxes.append(gr)

        # Merge vector single-path capsules + OpenCV hole-contour capsules (handles split CAD strokes & scanned PDFs)
        all_capsule_cands = candidate_capsules + _detect_capsules_via_opencv(page)
        for cb in all_capsule_cands:
            if ctx.is_in_excluded_zone(cb):
                continue
            if not any(
                abs(ex.x0 - cb.x0) < 4.0 and abs(ex.y0 - cb.y0) < 4.0 and abs(ex.x1 - cb.x1) < 4.0 and abs(ex.y1 - cb.y1) < 4.0
                for ex in ctx.capsule_boxes
            ):
                ctx.capsule_boxes.append(cb)

        for seg in ctx.line_segments:
            mid = BBox(
                x0=(seg[0] + seg[2]) / 2.0,
                y0=(seg[1] + seg[3]) / 2.0,
                x1=(seg[0] + seg[2]) / 2.0,
                y1=(seg[1] + seg[3]) / 2.0,
            )
            if not ctx.is_in_excluded_zone(mid):
                ctx.roi_segments.append(seg)

        # Segment-pair surface roughness checkmark (V-notch) detector (works regardless of path grouping)
        short_diags = []
        for x0, y0, x1, y1 in ctx.roi_segments:
            dx, dy = x1 - x0, y1 - y0
            slen = math.hypot(dx, dy)
            if 3.5 <= slen <= 20.0 and abs(dx) >= 1.2 and abs(dy) >= 1.8:
                slope = math.degrees(math.atan2(abs(dy), abs(dx)))
                if 32.0 <= slope <= 84.0:
                    short_diags.append((x0, y0, x1, y1, dx, dy))

        for i in range(len(short_diags)):
            ax0, ay0, ax1, ay1, adx, ady = short_diags[i]
            for j in range(i + 1, len(short_diags)):
                bx0, by0, bx1, by1, bdx, bdy = short_diags[j]
                if max(ax0, ax1) + 4.0 < min(bx0, bx1) or min(ax0, ax1) - 4.0 > max(bx0, bx1):
                    continue
                if max(ay0, ay1) + 4.0 < min(by0, by1) or min(ay0, ay1) - 4.0 > max(by0, by1):
                    continue
                # Check shared vertex within 2.5pt
                verts_a = [(ax0, ay0), (ax1, ay1)]
                verts_b = [(bx0, by0), (bx1, by1)]
                shared = None
                for va in verts_a:
                    for vb in verts_b:
                        if math.hypot(va[0] - vb[0], va[1] - vb[1]) <= 2.5:
                            shared = va
                            break
                    if shared:
                        break
                if shared is None:
                    continue
                # Opposite signed slopes relative to horizontal/vertical -> genuine V-notch checkmark
                other_a = verts_a[1] if shared == verts_a[0] else verts_a[0]
                other_b = verts_b[1] if shared == verts_b[0] else verts_b[0]
                va_x, va_y = other_a[0] - shared[0], other_a[1] - shared[1]
                vb_x, vb_y = other_b[0] - shared[0], other_b[1] - shared[1]
                dot = va_x * vb_x + va_y * vb_y
                norm = max(1e-6, math.hypot(va_x, va_y) * math.hypot(vb_x, vb_y))
                cos_ang = max(-1.0, min(1.0, dot / norm))
                angle_between = math.degrees(math.acos(cos_ang))
                if 20.0 <= angle_between <= 105.0:
                    ctx.roughness_symbols.append(
                        BBox(
                            x0=min(ax0, ax1, bx0, bx1),
                            y0=min(ay0, ay1, by0, by1),
                            x1=max(ax0, ax1, bx0, bx1),
                            y1=max(ay0, ay1, by0, by1),
                        )
                    )

        return ctx
    finally:
        doc.close()
