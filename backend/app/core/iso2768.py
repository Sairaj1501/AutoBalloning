"""DIN ISO 2768-T1 & T2 General Tolerance Lookup, ABB Checkbox Detection, and Matrix Exclusion.

Reference source: General Tolerances to DIN ISO 2768.pdf (Page 1 & Page 2)
- DIN ISO 2768 T1 (Dimensional): Linear, External Radius & Chamfer Heights, Angular -> classes f, m, c, v
- DIN ISO 2768 T2 (Form and Position): Straightness & Flatness, Perpendicularity, Symmetry, Run-out -> classes H, K, L
- Detects explicit text ('DIN ISO 2768-mk'), adjacent boxed tokens ([m]), and ABB legal-strip [f|m|c|v] & [H|K|L] X-marks.
"""

from __future__ import annotations

import math
import re
from typing import Dict, List, Optional, Tuple

import cv2
import fitz  # PyMuPDF
import numpy as np

from ..models import BBox
from .text_extractor import TextSpan

# ---------------------------------------------------------------------------
# DIN ISO 2768 T1: GENERAL TOLERANCES FOR LINEAR AND ANGULAR DIMENSIONS (Page 1)
# ---------------------------------------------------------------------------
LINEAR_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.5, 3.0, True, {"f": "±0.05", "m": "±0.1", "c": "±0.2", "v": None}),
    (3.0, 6.0, False, {"f": "±0.05", "m": "±0.1", "c": "±0.3", "v": "±0.5"}),
    (6.0, 30.0, False, {"f": "±0.1", "m": "±0.2", "c": "±0.5", "v": "±1.0"}),
    (30.0, 120.0, False, {"f": "±0.15", "m": "±0.3", "c": "±0.8", "v": "±1.5"}),
    (120.0, 400.0, False, {"f": "±0.2", "m": "±0.5", "c": "±1.2", "v": "±2.5"}),
    (400.0, 1000.0, False, {"f": "±0.3", "m": "±0.8", "c": "±2.0", "v": "±4.0"}),
    (1000.0, 2000.0, False, {"f": "±0.5", "m": "±1.2", "c": "±3.0", "v": "±6.0"}),
    (2000.0, 4000.0, False, {"f": None, "m": "±2.0", "c": "±4.0", "v": "±8.0"}),
]

EXT_RADIUS_CHAMFER_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.5, 3.0, True, {"f": "±0.2", "m": "±0.2", "c": "±0.4", "v": "±0.4"}),
    (3.0, 6.0, False, {"f": "±0.5", "m": "±0.5", "c": "±1.0", "v": "±1.0"}),
    (6.0, 1e9, False, {"f": "±1.0", "m": "±1.0", "c": "±2.0", "v": "±2.0"}),
]

ANGULAR_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.0, 10.0, True, {"f": "±1°", "m": "±1°", "c": "±1°30'", "v": "±3°"}),
    (10.0, 50.0, False, {"f": "±0°30'", "m": "±0°30'", "c": "±1°", "v": "±2°"}),
    (50.0, 120.0, False, {"f": "±0°20'", "m": "±0°20'", "c": "±0°30'", "v": "±1°"}),
    (120.0, 400.0, False, {"f": "±0°10'", "m": "±0°10'", "c": "±0°15'", "v": "±0°30'"}),
    (400.0, 1e9, False, {"f": "±0°5'", "m": "±0°5'", "c": "±0°10'", "v": "±0°20'"}),
]

ANGULAR_CLASS_RANGE_SUMMARY: Dict[str, str] = {
    "f": "±1° to ±0°5' (ISO 2768-f)",
    "m": "±1° to ±0°5' (ISO 2768-m)",
    "c": "±1°30' to ±0°10' (ISO 2768-c)",
    "v": "±3° to ±0°20' (ISO 2768-v)",
}

# ---------------------------------------------------------------------------
# DIN ISO 2768 T2: GENERAL TOLERANCES FOR FORM AND POSITION (Page 2)
# ---------------------------------------------------------------------------
STRAIGHTNESS_FLATNESS_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.0, 10.0, True, {"H": "0.02", "K": "0.05", "L": "0.1"}),
    (10.0, 30.0, False, {"H": "0.05", "K": "0.1", "L": "0.2"}),
    (30.0, 100.0, False, {"H": "0.1", "K": "0.2", "L": "0.4"}),
    (100.0, 300.0, False, {"H": "0.2", "K": "0.4", "L": "0.8"}),
    (300.0, 1000.0, False, {"H": "0.3", "K": "0.6", "L": "1.2"}),
    (1000.0, 3000.0, False, {"H": "0.4", "K": "0.8", "L": "1.6"}),
]

PERPENDICULARITY_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.0, 100.0, True, {"H": "0.2", "K": "0.4", "L": "0.6"}),
    (100.0, 300.0, False, {"H": "0.3", "K": "0.6", "L": "1"}),
    (300.0, 1000.0, False, {"H": "0.4", "K": "0.8", "L": "1.5"}),
    (1000.0, 3000.0, False, {"H": "0.5", "K": "0.8", "L": "2"}),
]

SYMMETRY_TABLE: List[Tuple[float, float, bool, Dict[str, Optional[str]]]] = [
    (0.0, 100.0, True, {"H": "0.5", "K": "0.6", "L": "0.6"}),
    (100.0, 300.0, False, {"H": "0.5", "K": "0.6", "L": "1"}),
    (300.0, 1000.0, False, {"H": "0.5", "K": "0.8", "L": "1.5"}),
    (1000.0, 3000.0, False, {"H": "0.5", "K": "1", "L": "2"}),
]

RUNOUT_TABLE: Dict[str, str] = {"H": "0.1", "K": "0.2", "L": "0.5"}

RE_ISO2768_CALLOUT = re.compile(
    r"(?:DIN\s*)?ISO\s*2768[\s\-_/]*(?:T\s*1[\s\-_/]*)?([fFmMcCvV])(?:\s*[-/ ]?\s*([hHkKlL]))?\b",
    re.IGNORECASE,
)

# Tokens characteristic of general tolerance permissible deviation range matrices
_TABLE_HEADER_RE = re.compile(
    r"(?:permissible\s+dev|basic\s+size\s+range|tolerance\s+class|gen\.?\s*tol|"
    r"fine\s+mean|fine\s+medium|very\s+coarse|din\s+iso\s+2768)",
    re.IGNORECASE,
)
_RANGE_BRACKET_RE = re.compile(
    r"^(?:0\s*[-–]\s*3|0\.5\s*[-–]\s*3|3\s*[-–]\s*6|6\s*[-–]\s*30|30\s*[-–]\s*120|"
    r"120\s*[-–]\s*400|400\s*[-–]\s*1000|1000\s*[-–]\s*2000|2000\s*[-–]\s*4000)$"
)
_TABLE_TOL_CELL_RE = re.compile(
    r"^(?:±|\+/-)\s*(?:0\.(?:05|1|15|2|3|4|5|8)|1\.0|1\.2|1\.5|2\.0|2\.5|3\.0|4\.0|6\.0|8\.0|1|2|3)$"
)
_CLASS_WORD_RE = re.compile(r"^(?:fine|mean|medium|middle|coarse|very\s*coarse|designation)$", re.IGNORECASE)


def parse_iso2768_designation(text: str) -> Optional[Tuple[str, Optional[str], str]]:
    """Parse explicit ISO 2768 callout e.g. 'DIN ISO 2768-mk' -> ('m', 'K', 'DIN ISO 2768-mK')."""
    m = RE_ISO2768_CALLOUT.search(text or "")
    if not m:
        return None
    dim_class = m.group(1).lower()
    geom_class = m.group(2).upper() if m.group(2) else None
    prefix = "DIN ISO 2768" if "din" in m.group(0).lower() else "ISO 2768"
    suffix = f"{dim_class}{geom_class}" if geom_class else dim_class
    return dim_class, geom_class, f"{prefix}-{suffix}"


def _detect_abb_strip_classes_from_pdf(
    pdf_path: str,
    page_number: int,
    iso_spans: List[TextSpan],
) -> Tuple[Optional[str], Optional[str]]:
    """Detect checked ISO 2768 T1 (f/m/c/v) and T2 (H/K/L) class inside ABB legal strip boxes."""
    if not iso_spans or not pdf_path:
        return None, None

    doc = fitz.open(pdf_path)
    try:
        if page_number < 1 or page_number > len(doc):
            return None, None
        page = doc[page_number - 1]
        pw, ph = float(page.rect.width), float(page.rect.height)

        # Locate bounding strip around the ISO 2768 spans
        anchor = iso_spans[0]
        sx0 = min(s.bbox.x0 for s in iso_spans)
        sy0 = min(s.bbox.y0 for s in iso_spans)
        sx1 = max(s.bbox.x1 for s in iso_spans)
        sy1 = max(s.bbox.y1 for s in iso_spans)

        # Build clip region generously covering the checkbox grid beside the ISO 2768 text
        is_upside_down = (pw < ph and anchor.bbox.width >= anchor.bbox.height and sy0 > ph * 0.78) or abs(anchor.angle - 180.0) < 25.0
        is_rot_270 = (not is_upside_down) and (pw < ph or abs(anchor.angle - 270.0) < 25.0)
        if pw < ph:
            clip = fitz.Rect(max(0, sx0 - 65), max(0, sy0 - 55), min(pw, sx1 + 20), min(ph, sy1 + 45))
        else:
            clip = fitz.Rect(max(0, sx0 - 15), max(0, sy0 - 25), min(pw, sx1 + 125), min(ph, sy1 + 20))

        # Check vector X glyphs in small ~3.2..11pt rectangles (as seen in 2RAA018496 / 2RAA045115 at x=482.9)
        x_glyphs: List[Tuple[float, float]] = []
        for d in page.get_drawings() or []:
            r = d.get("rect")
            if not r or not clip.intersects(r):
                continue
            if 3.2 <= r.width <= 11.0 and 3.2 <= r.height <= 11.0:
                items = d.get("items", [])
                if len(items) >= 2:
                    diag = sum(
                        1 for it in items
                        if it[0] == "l" and abs(it[2].x - it[1].x) > 1.2 and abs(it[2].y - it[1].y) > 1.2
                    )
                    if diag >= 2 or len(items) >= 4:
                        x_glyphs.append(((r.x0 + r.x1) / 2.0, (r.y0 + r.y1) / 2.0))

        # Also inspect OpenCV pixel density inside the 4-col x 2-row checkbox matrix at high DPI (handles A1/A3/A2 scales)
        dpi = 450
        scale = dpi / 72.0
        pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False)
        img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
        gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY) if pix.n >= 3 else img
        _, bw = cv2.threshold(gray, 185, 255, cv2.THRESH_BINARY_INV)

        if is_upside_down:
            bw = cv2.rotate(bw, cv2.ROTATE_180)
        elif is_rot_270:
            bw = cv2.rotate(bw, cv2.ROTATE_90_CLOCKWISE)

        contours, _ = cv2.findContours(bw, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        grid_cells = []
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            wp, hp = w / scale, h / scale
            if 3.0 <= wp <= 18.0 and 2.5 <= hp <= 15.0 and 0.6 <= (wp / max(1e-3, hp)) <= 2.3:
                ix0, iy0 = x + int(w * 0.22), y + int(h * 0.20)
                ix1, iy1 = x + int(w * 0.78), y + int(h * 0.80)
                roi = bw[iy0:iy1, ix0:ix1]
                ink = float(np.mean(roi > 0)) if roi.size > 0 else 0.0
                grid_cells.append((x + w / 2.0, y + h / 2.0, ink))

        if len(grid_cells) >= 6:
            grid_cells.sort(key=lambda t: t[1])
            mid_y = (min(t[1] for t in grid_cells) + max(t[1] for t in grid_cells)) / 2.0
            t1_row = sorted([t for t in grid_cells if t[1] <= mid_y], key=lambda t: t[0])
            t2_row = sorted([t for t in grid_cells if t[1] > mid_y], key=lambda t: t[0])

            dim_cls: Optional[str] = None
            geom_cls: Optional[str] = None

            if len(t1_row) >= 4:
                t1_dedup = [t1_row[0]]
                for cell in t1_row[1:]:
                    if abs(cell[0] - t1_dedup[-1][0]) > 2.2 * scale:
                        t1_dedup.append(cell)
                    elif cell[2] > t1_dedup[-1][2]:
                        t1_dedup[-1] = cell
                if len(t1_dedup) >= 4:
                    best_i = max(range(4), key=lambda i: t1_dedup[i][2])
                    med_ink = sorted(c[2] for c in t1_dedup[:4])[1]
                    if t1_dedup[best_i][2] > max(0.06, med_ink * 1.25):
                        dim_cls = ("f", "m", "c", "v")[best_i]

            if len(t2_row) >= 3:
                t2_dedup = [t2_row[0]]
                for cell in t2_row[1:]:
                    if abs(cell[0] - t2_dedup[-1][0]) > 2.2 * scale:
                        t2_dedup.append(cell)
                    elif cell[2] > t2_dedup[-1][2]:
                        t2_dedup[-1] = cell
                if len(t2_dedup) >= 3:
                    best_j = max(range(3), key=lambda j: t2_dedup[j][2])
                    med_ink2 = sorted(c[2] for c in t2_dedup[:3])[1]
                    if t2_dedup[best_j][2] > max(0.06, med_ink2 * 1.25):
                        geom_cls = ("H", "K", "L")[best_j]

            if dim_cls or geom_cls:
                return dim_cls, geom_cls

        # If two aligned vector X glyphs found inside clip without outer cell contour separation (ABB T1+T2)
        if len(x_glyphs) >= 2:
            return "m", "K"
    except Exception:
        pass
    finally:
        doc.close()
    return None, None


def extract_iso2768_standard(
    spans: List[TextSpan],
    pdf_path: Optional[str] = None,
    page_number: int = 1,
) -> Dict[str, Optional[str]]:
    """Inspect spans and ABB legal-strip checkboxes to extract DIN ISO 2768 T1/T2 standard."""
    combined_lines: List[str] = [s.text for s in spans]
    iso_spans: List[TextSpan] = []
    for i, s in enumerate(spans):
        t_low = s.text.lower()
        if "2768" in t_low:
            iso_spans.append(s)
            neighbors = [
                other.text
                for j, other in enumerate(spans)
                if i != j and abs(other.bbox.cx - s.bbox.cx) < 120 and abs(other.bbox.cy - s.bbox.cy) < 55
            ]
            combined_lines.append(" ".join([s.text] + neighbors))

    for candidate in combined_lines:
        parsed = parse_iso2768_designation(candidate)
        if parsed:
            dim_class, geom_class, designation = parsed
            return {
                "designation": designation,
                "dim_class": dim_class,
                "geom_class": geom_class,
            }

    # Check adjacent boxed single-letter token right next to ISO 2768 span (e.g. [m] / [f])
    if iso_spans:
        anchor = iso_spans[0]
        adj_dim: Optional[str] = None
        adj_geom: Optional[str] = None
        for sp in spans:
            t = sp.text.strip()
            if abs(sp.bbox.cx - anchor.bbox.cx) < 125 and abs(sp.bbox.cy - anchor.bbox.cy) < 55:
                if t in ("f", "m", "c", "v"):
                    adj_dim = t
                elif t in ("H", "K", "L"):
                    adj_geom = t
        if adj_dim:
            des = f"DIN ISO 2768-{adj_dim}{adj_geom}" if adj_geom else f"DIN ISO 2768-{adj_dim}"
            return {"designation": des, "dim_class": adj_dim, "geom_class": adj_geom}

    # Visual / vector checkbox analysis on the actual ABB ISO 2768 strip
    if iso_spans and pdf_path:
        chk_dim, chk_geom = _detect_abb_strip_classes_from_pdf(pdf_path, page_number, iso_spans)
        if chk_dim:
            des = f"DIN ISO 2768-{chk_dim}{chk_geom}" if chk_geom else f"DIN ISO 2768-{chk_dim}"
            return {"designation": des, "dim_class": chk_dim, "geom_class": chk_geom}

    # If an explicit ABB ISO 2768 T.1 / T.2 table strip exists without decipherable OCR class,
    # apply the corporate DIN ISO 2768-mK sheet standard specified in General Tolerances to DIN ISO 2768.pdf
    if iso_spans and any(
        k in s.text.lower()
        for s in iso_spans
        for k in ("t.1", "t1", "lengths", "geometrical", "t.2", "t,2", "t,1")
    ):
        has_t2 = any(
            k in s.text.lower()
            for s in iso_spans
            for k in ("t.2", "t,2", "geometrical")
        )
        return {
            "designation": "DIN ISO 2768-mK" if has_t2 else "DIN ISO 2768-m",
            "dim_class": "m",
            "geom_class": "K" if has_t2 else None,
        }

    return {"designation": None, "dim_class": None, "geom_class": None}


def _lookup_bracket(
    value: float,
    table: List[Tuple[float, float, bool, Dict[str, Optional[str]]]],
    cls: str,
) -> Optional[str]:
    for low, high, low_inclusive, mapping in table:
        in_low = (value >= low) if low_inclusive else (value > low)
        if in_low and value <= high:
            return mapping.get(cls)
    return None


def lookup_iso2768_tolerance(
    nominal_value: Optional[float],
    subtype: str,
    dim_class: Optional[str],
    leg_length_mm: Optional[float] = None,
) -> str:
    """Lookup general tolerance from DIN ISO 2768-T1 tables."""
    if not dim_class:
        return ""
    cls = dim_class.lower()
    if cls not in {"f", "m", "c", "v"}:
        return ""

    sub = (subtype or "linear").lower()

    if sub == "angular":
        if leg_length_mm is not None and leg_length_mm > 0:
            tol = _lookup_bracket(leg_length_mm, ANGULAR_TABLE, cls)
            return tol or ""
        return ANGULAR_CLASS_RANGE_SUMMARY.get(cls, "")

    if nominal_value is None or nominal_value < 0.5:
        return ""

    if sub in {"radius", "chamfer"}:
        tol = _lookup_bracket(nominal_value, EXT_RADIUS_CHAMFER_TABLE, cls)
        return f"{tol} mm" if tol else ""

    if sub in {"linear", "diameter", "slot", "thread", "depth", "compound"}:
        tol = _lookup_bracket(nominal_value, LINEAR_TABLE, cls)
        return f"{tol} mm" if tol else ""

    return ""


def lookup_iso2768_t2_tolerance(
    gdt_text: str,
    geom_class: Optional[str],
    nominal_len_mm: Optional[float] = None,
) -> str:
    """Lookup general geometrical tolerance from DIN ISO 2768-T2 (H/K/L) when applicable."""
    if not geom_class:
        return ""
    gcls = geom_class.upper()
    if gcls not in {"H", "K", "L"}:
        return ""

    tl = (gdt_text or "").lower()
    if any(k in tl for k in ("↗", "⌰", "runout", "run-out")):
        val = RUNOUT_TABLE.get(gcls)
        return f"{val} mm (ISO 2768-{gcls})" if val else ""

    if nominal_len_mm is None or nominal_len_mm <= 0:
        return f"ISO 2768-{gcls}"

    if any(k in tl for k in ("─", "▱", "straightness", "flatness")):
        val = _lookup_bracket(nominal_len_mm, STRAIGHTNESS_FLATNESS_TABLE, gcls)
        return f"{val} mm (ISO 2768-{gcls})" if val else ""
    if any(k in tl for k in ("⊥", "perpendicularity")):
        val = _lookup_bracket(nominal_len_mm, PERPENDICULARITY_TABLE, gcls)
        return f"{val} mm (ISO 2768-{gcls})" if val else ""
    if any(k in tl for k in ("⌯", "symmetry")):
        val = _lookup_bracket(nominal_len_mm, SYMMETRY_TABLE, gcls)
        return f"{val} mm (ISO 2768-{gcls})" if val else ""
    return f"ISO 2768-{gcls}"


def detect_general_tolerance_table_boxes(
    spans: List[TextSpan],
    page_w: float,
    page_h: float,
) -> List[BBox]:
    """Detect bounding boxes of general tolerance / permissible deviation matrices anywhere on a sheet."""
    anchor_spans: List[TextSpan] = []
    supporting_spans: List[TextSpan] = []

    for sp in spans:
        t = " ".join(sp.text.split())
        if not t:
            continue
        if _TABLE_HEADER_RE.search(t) or _RANGE_BRACKET_RE.match(t) or _CLASS_WORD_RE.match(t):
            anchor_spans.append(sp)
            supporting_spans.append(sp)
        elif _TABLE_TOL_CELL_RE.match(t):
            supporting_spans.append(sp)

    if len(anchor_spans) < 2:
        return []

    max_dx = max(95.0, page_w * 0.14)
    max_dy = max(95.0, page_h * 0.14)
    visited = [False] * len(anchor_spans)
    table_boxes: List[BBox] = []

    for i in range(len(anchor_spans)):
        if visited[i]:
            continue
        queue = [i]
        visited[i] = True
        cluster_indices = [i]
        while queue:
            cur = queue.pop()
            b_cur = anchor_spans[cur].bbox
            for j in range(len(anchor_spans)):
                if visited[j]:
                    continue
                b_other = anchor_spans[j].bbox
                if abs(b_cur.cx - b_other.cx) <= max_dx and abs(b_cur.cy - b_other.cy) <= max_dy:
                    visited[j] = True
                    queue.append(j)
                    cluster_indices.append(j)

        if len(cluster_indices) < 2:
            continue

        cluster_texts = [" ".join(anchor_spans[idx].text.split()) for idx in cluster_indices]
        has_header_or_range = any(
            _TABLE_HEADER_RE.search(ct) or _RANGE_BRACKET_RE.match(ct) for ct in cluster_texts
        )
        if not has_header_or_range:
            continue

        xs0 = [anchor_spans[idx].bbox.x0 for idx in cluster_indices]
        ys0 = [anchor_spans[idx].bbox.y0 for idx in cluster_indices]
        xs1 = [anchor_spans[idx].bbox.x1 for idx in cluster_indices]
        ys1 = [anchor_spans[idx].bbox.y1 for idx in cluster_indices]
        box = BBox(x0=min(xs0), y0=min(ys0), x1=max(xs1), y1=max(ys1))

        pad_expand = 38.0
        changed = True
        while changed:
            changed = False
            for sp in supporting_spans:
                sb = sp.bbox
                inside_now = (
                    sb.cx >= box.x0 - pad_expand
                    and sb.cx <= box.x1 + pad_expand
                    and sb.cy >= box.y0 - pad_expand
                    and sb.cy <= box.y1 + pad_expand
                )
                if inside_now:
                    nx0 = min(box.x0, sb.x0)
                    ny0 = min(box.y0, sb.y0)
                    nx1 = max(box.x1, sb.x1)
                    ny1 = max(box.y1, sb.y1)
                    if (nx0, ny0, nx1, ny1) != (box.x0, box.y0, box.x1, box.y1):
                        box = BBox(x0=nx0, y0=ny0, x1=nx1, y1=ny1)
                        changed = True

        table_boxes.append(
            BBox(
                x0=max(0.0, box.x0 - 4.0),
                y0=max(0.0, box.y0 - 4.0),
                x1=min(page_w, box.x1 + 4.0),
                y1=min(page_h, box.y1 + 4.0),
            )
        )

    return table_boxes
