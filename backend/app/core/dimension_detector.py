from __future__ import annotations

import math
import re
import uuid
from decimal import Decimal, InvalidOperation
from typing import List, Optional, Set, Tuple

from ..models import BBox, CandidateAuditRecord, DetectionItem, DetectionStatus, DetectionType
from .engineering_notes_detector import default_checking_method
from .gdt_detector import span_key
from .geometry_analyzer import PageGeometryContext
from .iso2768 import lookup_iso2768_tolerance
from .text_extractor import TextSpan

# Non-dimension filters
RE_DATE = re.compile(r"^\d{4}[-./]\d{2}[-./]\d{2}$|^\d{2}[-./]\d{2}[-./]\d{4}$")
RE_PART_OR_DWG = re.compile(r"^[A-Z0-9]{3,}[-_][A-Z0-9]+|^\d[A-Z]{3,}\d+[A-Z0-9]*$", re.IGNORECASE)
RE_SCALE = re.compile(r"^\d+\s*:\s*\d+$")
RE_RATIO_OR_SHEET = re.compile(r"^\d+\s*/\s*\d+$")
RE_RANGE = re.compile(r"^\d+\s*-\s*\d+$")
RE_STANDALONE_TOL = re.compile(r"^[±+-]\s*\d+(?:[.,]\d+)?$")
RE_NEGATIVE_COORD = re.compile(r"^-\d+(?:[.,]\d+)?$")
RE_BORDER_TOKEN = re.compile(r"^(?:[1-9]|1[0-6]|[A-H])$")

# Engineering dimension patterns
RE_SLOT = re.compile(r"^Slot\s+(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)(.*)$", re.IGNORECASE)
RE_DIAMETER = re.compile(r"^(?:(\d+)\s*[xX×]\s*)?(?:[Ø∅øΦφ①]|DIA\.?\s*)(\d+(?:[.,]\d+)?)(.*)$", re.IGNORECASE)
RE_DIAMETER_OCR_ZERO = re.compile(r"^(\d+)\s*[xX×]\s*0(\d+[.,]\d+)$", re.IGNORECASE)
RE_RADIUS = re.compile(r"^(?:(\d+)\s*[xX×]\s*)?[Rr]\s*(\d+(?:[.,]\d+)?)(.*)$")
RE_THREAD = re.compile(r"^M\s*(\d+(?:[.,]\d+)?)(?:\s*[xX×]\s*(\d+(?:[.,]\d+)?))?(.*)$", re.IGNORECASE)
RE_DEPTH = re.compile(r"^(?:[↧⌵⌴]|DP\.?\s*|CSK\.?\s*)(\d+(?:[.,]\d+)?(?:\s*[xX×]\s*\d+(?:[.,]\d+)?°?)?)(.*)$", re.IGNORECASE)

# Angular patterns (degree unit, never mm)
RE_COMPOUND_ANGULAR = re.compile(r"^(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)\s*(?:[°º]|DEG)\s*(.*)$", re.IGNORECASE)
RE_ANGULAR_WITH_DM_TOL = re.compile(r"^(\d+(?:[.,]\d+)?)\s*[°º]\s*(±\s*\d+\s*[°º]\s*\d+\s*['′])$")
RE_ANGULAR_WITH_TOL = re.compile(
    r"^(\d+(?:[.,]\d+)?)\s*(?:[°º]|DEG)\s*(±\s*\d+(?:[.,]\d+)?\s*[°º]?|[+-]\d+(?:[.,]\d+)?\s*[°º]?(?:\s*/\s*[+-]\d+(?:[.,]\d+)?\s*[°º]?)?)$",
    re.IGNORECASE,
)
RE_STANDALONE_ANGULAR_TOL = re.compile(r"^(±\s*\d+(?:[.,]\d+)?\s*[°º])$")
RE_ANGULAR = re.compile(r"^(\d+(?:[.,]\d+)?)\s*(?:[°º]|DEG)\s*(.*)$", re.IGNORECASE)
RE_ANGULAR_OCR_O = re.compile(r"^(\d+(?:[.,]\d+)?)\s*[oO]$")

RE_CHAMFER = re.compile(r"^(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)$|^C\s*(\d+(?:[.,]\d+)?)$", re.IGNORECASE)
RE_LINEAR_WITH_TOL = re.compile(
    r"^(\d+(?:[.,]\d+)?)\s*(±\s*\d+(?:[.,]\d+)?|[+-]\d+(?:[.,]\d+)?(?:\s*/\s*[+-]\d+(?:[.,]\d+)?)?)$"
)
RE_PAREN_DIM = re.compile(r"^\((\d+(?:[.,]\d+)?)\)$")
RE_PURE_NUMBER = re.compile(r"^(\d+(?:[.,]\d+)?)$")


def _fmt_dec(val: Decimal) -> str:
    q = val.quantize(Decimal("0.0001"))
    s = format(q, "f").rstrip("0").rstrip(".")
    return s if s and s != "-0" else "0"


def _parse_tol_limits(nominal_str: str, tol_str: str, unit_suffix: str = " mm") -> Tuple[str, str]:
    try:
        nom = Decimal(nominal_str.strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return "", ""

    t = tol_str.strip()
    if not t:
        return "", ""

    m_dm = re.match(r"^±\s*(\d+)\s*[°º]\s*(\d+)\s*['′]$", t)
    if m_dm:
        deg_off = int(m_dm.group(1)) + int(m_dm.group(2)) / 60.0
        nom_f = float(nom)
        lo = nom_f - deg_off
        hi = nom_f + deg_off
        def fmt_dm(v: float) -> str:
            sign = "-" if v < 0 else ""
            av = abs(v)
            d = int(av)
            m = int(round((av - d) * 60))
            if m == 60:
                d += 1
                m = 0
            return f"{sign}{d}°{m:02d}'" if m else f"{sign}{d}°"
        return fmt_dm(lo), fmt_dm(hi)

    t_clean = re.sub(r"\(?\b(?:DIN\s*)?ISO\s*2768[^)]*\)?", "", t, flags=re.IGNORECASE)
    t_clean = re.sub(r"\bmm\b", "", t_clean, flags=re.IGNORECASE)
    t_clean = t_clean.replace("°", "").replace("º", "").strip()

    if t_clean.startswith("±") or t_clean.startswith("+/-") or t_clean.startswith("-/+"):
        num_part = re.sub(r"^(?:±|\+/-|-/\+)", "", t_clean).strip().replace(",", ".")
        try:
            val = abs(Decimal(num_part))
            return f"{_fmt_dec(nom - val)}{unit_suffix}", f"{_fmt_dec(nom + val)}{unit_suffix}"
        except (InvalidOperation, ValueError):
            return "", ""

    m_asym = re.match(r"^([+-]?\s*\d+(?:[.,]\d+)?)\s*/\s*([+-]?\s*\d+(?:[.,]\d+)?)$", t_clean)
    if m_asym:
        try:
            d1 = Decimal(m_asym.group(1).replace(" ", "").replace(",", "."))
            d2 = Decimal(m_asym.group(2).replace(" ", "").replace(",", "."))
            lo, hi = min(d1, d2), max(d1, d2)
            return f"{_fmt_dec(nom + lo)}{unit_suffix}", f"{_fmt_dec(nom + hi)}{unit_suffix}"
        except (InvalidOperation, ValueError):
            return "", ""

    m_single_signed = re.match(r"^([+-]\s*\d+(?:[.,]\d+)?)$", t_clean)
    if m_single_signed:
        try:
            d = Decimal(m_single_signed.group(1).replace(" ", "").replace(",", "."))
            lo, hi = min(Decimal("0"), d), max(Decimal("0"), d)
            return f"{_fmt_dec(nom + lo)}{unit_suffix}", f"{_fmt_dec(nom + hi)}{unit_suffix}"
        except (InvalidOperation, ValueError):
            return "", ""

    return "", ""


def compute_min_max_limits(
    specification: str,
    tolerance: str,
    subtype: str = "",
    unit: str = "mm",
) -> Tuple[str, str]:
    """Compute exact (min_limit, max_limit) from specification/nominal and tolerance."""
    spec = (specification or "").strip()
    tol = (tolerance or "").strip()
    sub = (subtype or "").lower()
    if not spec or not tol:
        return "", ""
    if sub in (
        "thread",
        "material",
        "surface_code",
        "natural_surface_code",
        "surface_treatment",
        "natural_surface",
        "note",
        "gdt",
        "roughness",
        "surface_finish",
        "reference",
    ):
        return "", ""

    unit_suffix = "°" if (unit == "deg" or "°" in spec or "°" in tol) else " mm"

    if sub == "slot":
        m_slot = re.search(r"(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)", spec, re.IGNORECASE)
        if m_slot:
            min1, max1 = _parse_tol_limits(m_slot.group(1), tol, unit_suffix="")
            min2, max2 = _parse_tol_limits(m_slot.group(2), tol, unit_suffix="")
            if min1 and min2:
                return f"{min1} x {min2}{unit_suffix}", f"{max1} x {max2}{unit_suffix}"

    # Strip leading quantity multiplier like '4x ' or '2× ' before extracting nominal value
    cleaned_spec = re.sub(r"^\s*\d+\s*[x×]\s*", "", spec, flags=re.IGNORECASE)
    m_num = re.search(r"(\d+(?:[.,]\d+)?)", cleaned_spec)
    if not m_num:
        return "", ""
    return _parse_tol_limits(m_num.group(1), tol, unit_suffix=unit_suffix)


def _parse_limit_scalar(limit_str: str) -> Optional[float]:
    """Parse a scalar mm or degree/degree-minute limit string into a float."""
    s = (limit_str or "").strip()
    if not s:
        return None
    m_dm = re.match(r"^(-?)(\d+)\s*[°º]\s*(\d+)\s*['′]$", s)
    if m_dm:
        sign = -1.0 if m_dm.group(1) == "-" else 1.0
        return sign * (int(m_dm.group(2)) + int(m_dm.group(3)) / 60.0)
    m_num = re.search(r"(-?\d+(?:[.,]\d+)?)", s)
    if not m_num:
        return None
    try:
        return float(m_num.group(1).replace(",", "."))
    except ValueError:
        return None


def evaluate_supplier_remark(
    min_limit: str,
    max_limit: str,
    actual_dims: List[str],
) -> Optional[str]:
    """Return 'Okay' if all entered actual dimensions lie within [min_limit, max_limit], 'Not Okay' if any is outside, '' if none entered, or None if limits absent."""
    min_s = (min_limit or "").strip()
    max_s = (max_limit or "").strip()
    if not min_s or not max_s:
        return None

    non_empty = [str(v).strip() for v in actual_dims if str(v or "").strip()]
    if not non_empty:
        return ""

    # Slot pair limits: "5.7 x 23.7 mm" .. "6.7 x 24.7 mm"
    m_slot_min = re.search(r"(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)", min_s, re.IGNORECASE)
    m_slot_max = re.search(r"(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)", max_s, re.IGNORECASE)
    if m_slot_min and m_slot_max:
        lo1, lo2 = float(m_slot_min.group(1).replace(",", ".")), float(m_slot_min.group(2).replace(",", "."))
        hi1, hi2 = float(m_slot_max.group(1).replace(",", ".")), float(m_slot_max.group(2).replace(",", "."))
        checked = 0
        for raw in non_empty:
            m_val = re.search(r"(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)", raw, re.IGNORECASE)
            if not m_val:
                continue
            checked += 1
            v1 = float(m_val.group(1).replace(",", "."))
            v2 = float(m_val.group(2).replace(",", "."))
            if v1 < lo1 - 1e-9 or v1 > hi1 + 1e-9 or v2 < lo2 - 1e-9 or v2 > hi2 + 1e-9:
                return "Not Okay"
        return "Okay" if checked > 0 else None

    lo = _parse_limit_scalar(min_s)
    hi = _parse_limit_scalar(max_s)
    if lo is None or hi is None:
        return None
    if lo > hi:
        lo, hi = hi, lo

    checked = 0
    for raw in non_empty:
        val = _parse_limit_scalar(raw)
        if val is None:
            continue
        checked += 1
        if val < lo - 1e-9 or val > hi + 1e-9:
            return "Not Okay"
    return "Okay" if checked > 0 else None


def _numeric_signature(nominal: str) -> str:
    nums = re.findall(r"\d+(?:\.\d+)?", nominal.replace(",", "."))
    return "|".join(nums)


def _bbox_iou(a: BBox, b: BBox) -> float:
    ix0, iy0 = max(a.x0, b.x0), max(a.y0, b.y0)
    ix1, iy1 = min(a.x1, b.x1), min(a.y1, b.y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    return inter / max(1e-6, min(max(1e-6, a.width * a.height), max(1e-6, b.width * b.height)))


def _bbox_edge_gap(a: BBox, b: BBox) -> float:
    dx = max(0.0, max(a.x0 - b.x1, b.x0 - a.x1))
    dy = max(0.0, max(a.y0 - b.y1, b.y0 - a.y1))
    return math.hypot(dx, dy)


def deduplicate_detections_with_audit(
    detections: List[DetectionItem],
) -> Tuple[List[DetectionItem], List[CandidateAuditRecord]]:
    """Merge duplicate physical annotations while keeping separate repeated values and logging duplicate markers."""
    def rank_key(d: DetectionItem) -> Tuple[int, int, int, int, float]:
        is_native = 1 if d.source == "native_pdf" else 0
        has_sym = 1 if any(c in d.nominal for c in ("°", "Ø", "R", "M", "Slot")) else 0
        is_verified = 1 if d.status != DetectionStatus.NEEDS_VERIFICATION else 0
        return (is_verified, is_native, has_sym, len(d.raw_text.strip()), d.confidence)

    kept: List[DetectionItem] = []
    dup_audits: List[CandidateAuditRecord] = []

    for cand in sorted(detections, key=rank_key, reverse=True):
        cand_sig = _numeric_signature(cand.nominal)
        matched_parent: Optional[DetectionItem] = None

        for prev in kept:
            if prev.page_number != cand.page_number or prev.type != cand.type:
                continue
            if prev.type == DetectionType.TOLERANCE and prev.subtype != cand.subtype:
                continue

            dist = math.hypot(prev.bbox.cx - cand.bbox.cx, prev.bbox.cy - cand.bbox.cy)
            iou = _bbox_iou(prev.bbox, cand.bbox)
            edge_gap = _bbox_edge_gap(prev.bbox, cand.bbox)
            proximity_limit = max(12.0, min(20.0, max(prev.bbox.width, prev.bbox.height, cand.bbox.width, cand.bbox.height) * 0.65))

            if iou >= 0.25 or edge_gap <= 6.0 or dist <= proximity_limit:
                prev_sig = _numeric_signature(prev.nominal)
                if prev_sig == cand_sig or prev.raw_text.strip() == cand.raw_text.strip():
                    matched_parent = prev
                    break
                cand_t = cand.raw_text.strip()
                prev_t = prev.raw_text.strip()
                if len(cand_t) == 1 and cand_t.isdigit() and len(prev_t) >= 3 and iou >= 0.35:
                    mirror = "9" if cand_t == "6" else ("6" if cand_t == "9" else cand_t)
                    if cand_t in prev_t or mirror in prev_t:
                        matched_parent = prev
                        break

        if matched_parent is not None:
            matched_parent.is_critical = matched_parent.is_critical or cand.is_critical
            for src in ([cand.source] + cand.source_history):
                if src and src not in matched_parent.source_history:
                    matched_parent.source_history.append(src)
            dup_audits.append(
                CandidateAuditRecord(
                    id=cand.id,
                    page_number=cand.page_number,
                    raw_text=cand.raw_text,
                    normalized_value=cand.nominal,
                    bbox=cand.bbox,
                    angle=cand.angle,
                    source=cand.source,
                    classification="Duplicate",
                    unit=cand.unit,
                    outcome="duplicate",
                    confidence=cand.confidence,
                    reason=f"Merged duplicate of physical annotation '{matched_parent.nominal}' at ({round(matched_parent.bbox.cx,1)}, {round(matched_parent.bbox.cy,1)})",
                )
            )
            continue

        if not cand.source_history:
            cand.source_history = [cand.source]
        kept.append(cand)

    return kept, dup_audits


def deduplicate_detections(detections: List[DetectionItem]) -> List[DetectionItem]:
    kept, _ = deduplicate_detections_with_audit(detections)
    return kept


def _is_adjacent_view_label_number(sp: TextSpan, label_spans: List[TextSpan]) -> bool:
    """Reject isolated scale/point digits like '2' inside split 'SCALE 2 : 1' or 'Point 2'."""
    t = sp.text.strip()
    if not re.match(r"^\d{1,2}$", t):
        return False
    for lb in label_spans:
        if lb.page_number != sp.page_number:
            continue
        same_col = abs(sp.bbox.cx - lb.bbox.cx) <= 10.0 and not (
            sp.bbox.y1 < lb.bbox.y0 - 22.0 or sp.bbox.y0 > lb.bbox.y1 + 22.0
        )
        same_row = abs(sp.bbox.cy - lb.bbox.cy) <= 10.0 and not (
            sp.bbox.x1 < lb.bbox.x0 - 22.0 or sp.bbox.x0 > lb.bbox.x1 + 22.0
        )
        if same_col or same_row:
            return True
    return False


def detect_dimensions_with_audit(
    spans: List[TextSpan],
    ctx: PageGeometryContext,
    consumed_by_gdt: Optional[Set[Tuple[int, float, float, str]]] = None,
    iso2768_dim_class: Optional[str] = None,
) -> Tuple[List[DetectionItem], List[CandidateAuditRecord]]:
    """Detect engineering dimensions and emit full Green/Red/Yellow/Blue/Purple audit records."""
    detections: List[DetectionItem] = []
    audits: List[CandidateAuditRecord] = []
    consumed = consumed_by_gdt or set()

    label_spans = [
        s
        for s in spans
        if s.page_number == ctx.page_number
        and re.search(r"\b(?:scale|detail|point|origin|sheet)\b", s.text, re.IGNORECASE)
    ]

    for sp in spans:
        if sp.page_number != ctx.page_number:
            continue
        if span_key(sp) in consumed:
            continue

        txt = sp.text.strip()
        if not txt:
            continue

        if len(txt) > 38:
            audits.append(
                CandidateAuditRecord(
                    id=str(uuid.uuid4())[:8],
                    page_number=ctx.page_number,
                    raw_text=txt[:40],
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification="Non-dimension information",
                    outcome="rejected",
                    confidence=sp.confidence,
                    reason="Text length > 38 chars (note/paragraph text)",
                )
            )
            continue

        # 1. Template/border exclusion check
        excl_reason = ctx.get_exclusion_reason(sp.bbox)
        if excl_reason is not None:
            audits.append(
                CandidateAuditRecord(
                    id=str(uuid.uuid4())[:8],
                    page_number=ctx.page_number,
                    raw_text=txt,
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification="Non-dimension information",
                    outcome="rejected",
                    confidence=sp.confidence,
                    reason=excl_reason,
                )
            )
            continue

        if RE_BORDER_TOKEN.match(txt) and ctx.inner_frame is not None:
            ifr = ctx.inner_frame
            if (
                sp.bbox.cx < ifr.x0 + 10.0
                or sp.bbox.cx > ifr.x1 - 10.0
                or sp.bbox.cy < ifr.y0 + 10.0
                or sp.bbox.cy > ifr.y1 - 10.0
            ):
                audits.append(
                    CandidateAuditRecord(
                        id=str(uuid.uuid4())[:8],
                        page_number=ctx.page_number,
                        raw_text=txt,
                        bbox=sp.bbox,
                        angle=sp.angle,
                        source=sp.source,
                        classification="Non-dimension information",
                        outcome="rejected",
                        confidence=sp.confidence,
                        reason="Border grid token adjacent to inner drawing frame",
                    )
                )
                continue

        # 2. Non-dimension metadata regex filters
        non_dim_reason: Optional[str] = None
        if RE_DATE.match(txt):
            non_dim_reason = "Non-dimension pattern: Date"
        elif RE_SCALE.match(txt):
            non_dim_reason = "Non-dimension pattern: Drawing Scale"
        elif RE_RATIO_OR_SHEET.match(txt):
            non_dim_reason = "Non-dimension pattern: Sheet/Ratio"
        elif RE_PART_OR_DWG.match(txt):
            non_dim_reason = "Non-dimension pattern: Part/Drawing/EC number"
        elif RE_RANGE.match(txt):
            non_dim_reason = "Non-dimension pattern: Basic range cell"
        elif RE_STANDALONE_TOL.match(txt):
            non_dim_reason = "Non-dimension pattern: Standalone deviation table value"
        elif RE_NEGATIVE_COORD.match(txt):
            non_dim_reason = "Non-dimension pattern: Negative coordinate value"
        elif _is_adjacent_view_label_number(sp, label_spans):
            non_dim_reason = "Non-dimension pattern: Digit belonging to adjacent SCALE/DETAIL/Point label"
        elif re.search(r"\b[O0][B8]S\s*[-:]?\s*\d{3}\b", txt, re.IGNORECASE) or any(
            k in txt.lower()
            for k in (
                "iso ", "iso2", "en 10149", "9adh", "kg", "mm²", "mm2",
                "sheet", "scale", "2raa", "e0o-", "edo-", "point ",
                "origin point", "end point", "detail ", "ip class", "total length",
            )
        ):
            non_dim_reason = "Non-dimension keyword (metadata/material/view label)"

        if non_dim_reason:
            audits.append(
                CandidateAuditRecord(
                    id=str(uuid.uuid4())[:8],
                    page_number=ctx.page_number,
                    raw_text=txt,
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification="Non-dimension information",
                    outcome="rejected",
                    confidence=sp.confidence,
                    reason=non_dim_reason,
                )
            )
            continue

        ctx_strength, ctx_conf, ctx_desc = ctx.assess_engineering_context(sp.bbox, sp.angle)
        has_dia_glyph = ctx.has_nearby_diameter_glyph(sp.bbox, sp.angle)
        has_deg_glyph = ctx.has_nearby_degree_glyph(sp.bbox, sp.angle)
        has_arc = ctx.has_nearby_arc(sp.bbox)
        zone = ctx.get_zone(sp.bbox)

        subtype: Optional[str] = None
        category = "Valid linear dimension"
        parameter = "Linear Dimension"
        classification = "Linear"
        nominal = txt
        nominal_num: Optional[float] = None
        tol = ""
        applicable_gen_tol = ""
        min_lim = ""
        max_lim = ""
        unit = "mm"
        conf = sp.confidence
        has_explicit_tol = False
        uncertain_note = ""

        # A. Standalone angular tolerance (±0.5°) -> attach to unified GD&T/Angular tolerance record (no T-prefix!)
        if (m := RE_STANDALONE_ANGULAR_TOL.match(txt)) is not None:
            tol_item = DetectionItem(
                id=str(uuid.uuid4())[:8],
                type=DetectionType.GDT,
                subtype="angular",
                category="Angular Tolerance",
                parameter="Angular Tolerance",
                specification=m.group(1).strip(),
                checking_method="Angle Protractor",
                page_number=ctx.page_number,
                raw_text=txt,
                nominal=m.group(1).strip(),
                tolerance=m.group(1).strip(),
                min_limit="",
                max_limit="",
                classification="Angular Tolerance",
                zone=zone,
                unit="deg",
                bbox=sp.bbox,
                angle=sp.angle,
                confidence=round(min(0.95, conf), 2),
                status=DetectionStatus.AUTO_DETECTED,
                source=sp.source,
                source_history=[sp.source],
            )
            detections.append(tol_item)
            audits.append(
                CandidateAuditRecord(
                    id=tol_item.id,
                    page_number=ctx.page_number,
                    raw_text=txt,
                    normalized_value=tol_item.tolerance,
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification=tol_item.category,
                    unit="deg",
                    outcome="accepted",
                    confidence=tol_item.confidence,
                    reason="Accepted: Standalone angular tolerance (°)",
                    engineering_context=ctx_desc,
                )
            )
            continue

        # B. Compound angular chamfer (2x45°, 0.5 x 45°)
        if (m := RE_COMPOUND_ANGULAR.match(txt)) is not None:
            subtype = "compound"
            category = "Valid compound dimension"
            parameter = "Chamfer / Compound Dimension"
            classification = "Compound / Angular"
            unit = "deg"
            c_qty = m.group(1).replace(",", ".")
            ang_v = m.group(2).replace(",", ".")
            nominal = f"{c_qty} x {ang_v}°"
            try:
                nominal_num = float(c_qty)
            except ValueError:
                nominal_num = None
            conf = min(0.96, conf)

        # C. Angular with degree-minute tolerance (45° ±0°30')
        elif (m := RE_ANGULAR_WITH_DM_TOL.match(txt)) is not None:
            subtype = "angular"
            category = "Valid angular dimension"
            parameter = "Angular Dimension"
            classification = "Angular"
            unit = "deg"
            val = m.group(1).replace(",", ".")
            tol = m.group(2).strip()
            nominal = f"{val}°"
            nominal_num = float(val)
            min_lim, max_lim = _parse_tol_limits(val, tol, unit_suffix="°")
            has_explicit_tol = True
            conf = min(0.97, conf)

        # D. Angular with explicit tolerance (45° ±0.5°)
        elif (m := RE_ANGULAR_WITH_TOL.match(txt)) is not None:
            subtype = "angular"
            category = "Valid angular dimension"
            parameter = "Angular Dimension"
            classification = "Angular"
            unit = "deg"
            val = m.group(1).replace(",", ".")
            tol_raw = m.group(2).strip()
            tol = tol_raw if "°" in tol_raw else f"{tol_raw}°"
            nominal = f"{val}°"
            nominal_num = float(val)
            min_lim, max_lim = _parse_tol_limits(val, tol, unit_suffix="°")
            has_explicit_tol = True
            conf = min(0.97, conf)

        # E. Simple angular (45°, 90°, 30.5°, 45 DEG)
        elif (m := RE_ANGULAR.match(txt)) is not None:
            subtype = "angular"
            category = "Valid angular dimension"
            parameter = "Angular Dimension"
            classification = "Angular"
            unit = "deg"
            val = m.group(1).replace(",", ".")
            nominal = f"{val}°"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            conf = min(0.96, conf)

        elif (m := RE_ANGULAR_OCR_O.match(txt)) is not None and (has_deg_glyph or has_arc):
            subtype = "angular"
            category = "Valid angular dimension"
            parameter = "Angular Dimension"
            classification = "Angular"
            unit = "deg"
            val = m.group(1).replace(",", ".")
            nominal = f"{val}°"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            conf = 0.88

        # F. Slot
        elif (m := RE_SLOT.match(txt)) is not None:
            subtype = "slot"
            category = "Valid compound dimension"
            parameter = "Slot Dimension"
            classification = "Compound / Slot"
            nominal = f"Slot {m.group(1).replace(',', '.')} x {m.group(2).replace(',', '.')} mm"
            try:
                nominal_num = float(m.group(1).replace(",", "."))
            except ValueError:
                nominal_num = None
            conf = min(0.97, conf)

        # G. Diameter
        elif (m := RE_DIAMETER.match(txt)) is not None:
            subtype = "diameter"
            category = "Valid diameter dimension"
            parameter = "Diameter Dimension"
            classification = "Diameter"
            val = m.group(2).replace(",", ".")
            prefix = f"{m.group(1)}x " if m.group(1) else ""
            nominal = f"{prefix}Ø{val} mm"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            rest = (m.group(3) or "").strip()
            if rest and ("±" in rest or "+" in rest or "-" in rest):
                tol = rest
                min_lim, max_lim = _parse_tol_limits(val, rest, unit_suffix=" mm")
                has_explicit_tol = True
            conf = min(0.98, conf)

        # G2. Diameter where OCR misread 'Ø' as leading zero in 'Nx05.45'
        elif (m := RE_DIAMETER_OCR_ZERO.match(txt)) is not None:
            subtype = "diameter"
            category = "Valid diameter dimension"
            parameter = "Diameter Dimension"
            classification = "Diameter"
            val = m.group(2).replace(",", ".")
            nominal = f"{m.group(1)}x Ø{val} mm"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            conf = min(0.92, conf)

        # H. Radius
        elif (m := RE_RADIUS.match(txt)) is not None:
            subtype = "radius"
            category = "Valid radius dimension"
            parameter = "Radius Dimension"
            classification = "Radius"
            val = m.group(2).replace(",", ".")
            prefix = f"{m.group(1)}x " if m.group(1) else ""
            nominal = f"{prefix}R{val} mm"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            conf = min(0.96, conf)

        # I. Thread
        elif (m := RE_THREAD.match(txt)) is not None:
            subtype = "thread"
            category = "Valid thread/depth/other engineering callout"
            parameter = "Thread Dimension"
            classification = "Thread"
            nominal = txt
            try:
                nominal_num = float(m.group(1).replace(",", "."))
            except ValueError:
                nominal_num = None
            conf = min(0.94, conf)

        # I2. Depth / Countersink / Counterbore
        elif (m := RE_DEPTH.match(txt)) is not None:
            subtype = "depth"
            category = "Valid thread/depth/other engineering callout"
            parameter = "Depth / Hole Callout"
            classification = "Depth / Feature"
            nominal = txt
            conf = min(0.92, conf)

        # J. Linear with explicit tolerance
        elif (m := RE_LINEAR_WITH_TOL.match(txt)) is not None:
            subtype = "linear"
            category = "Valid linear dimension"
            parameter = "Linear Dimension"
            classification = "Toleranced Linear"
            val = m.group(1).replace(",", ".")
            tol = m.group(2).strip()
            nominal = f"{val} mm"
            try:
                nominal_num = float(val)
            except ValueError:
                nominal_num = None
            min_lim, max_lim = _parse_tol_limits(val, tol, unit_suffix=" mm")
            has_explicit_tol = True
            conf = min(0.96, conf)

        # K. Chamfer / Compound
        elif (m := RE_CHAMFER.match(txt)) is not None:
            subtype = "chamfer"
            category = "Valid compound dimension"
            parameter = "Chamfer / Compound Dimension"
            classification = "Compound / Chamfer"
            nominal = txt
            try:
                c_val = m.group(1) or m.group(3)
                nominal_num = float(c_val.replace(",", ".")) if c_val else None
            except ValueError:
                nominal_num = None
            conf = min(0.90, conf)

        # L. Reference / parenthesized
        elif (m := RE_PAREN_DIM.match(txt)) is not None:
            val_str = m.group(1).replace(",", ".")
            subtype = "reference"
            category = "Valid linear dimension"
            parameter = "Reference Dimension"
            classification = "Reference Linear"
            nominal = f"({val_str}) mm"
            conf = 0.88

        # M. Pure numeric callout (requires engineering context!)
        elif (m := RE_PURE_NUMBER.match(txt)) is not None:
            val_str = m.group(1).replace(",", ".")
            val = float(val_str)
            if val <= 0 or (val >= 1900 and "." not in val_str):
                audits.append(
                    CandidateAuditRecord(
                        id=str(uuid.uuid4())[:8],
                        page_number=ctx.page_number,
                        raw_text=txt,
                        bbox=sp.bbox,
                        angle=sp.angle,
                        source=sp.source,
                        classification="Non-dimension information",
                        outcome="rejected",
                        confidence=sp.confidence,
                        reason="Implausible dimension value (<=0 or year-like >=1900)",
                    )
                )
                continue

            # Check vector degree glyph right next to integer angle (when OCR omitted '°')
            if has_deg_glyph and not has_dia_glyph and "." not in val_str and val in (30.0, 45.0, 60.0, 90.0, 120.0, 135.0, 150.0):
                subtype = "angular"
                category = "Valid angular dimension"
                classification = "Angular"
                unit = "deg"
                nominal = f"{val_str}°"
                conf = 0.90

            # Check for OCR degree-symbol confusion (450/900 near arc or degree circle)
            elif (
                "." not in val_str
                and val_str.endswith("0")
                and len(val_str) in (2, 3)
                and int(val_str[:-1]) in (30, 45, 60, 90, 120, 135)
            ):
                if has_deg_glyph:
                    subtype = "angular"
                    category = "Valid angular dimension"
                    classification = "Angular"
                    unit = "deg"
                    nominal = f"{val_str[:-1]}°"
                    conf = 0.88
                elif has_arc:
                    subtype = "angular"
                    category = "Uncertain candidate"
                    classification = "Needs Verification (Angular vs Linear)"
                    unit = "uncertain"
                    nominal = f"{val_str} (verify {val_str[:-1]}°?)"
                    conf = 0.55
                    uncertain_note = "Possible degree symbol (°) misread as 0 near arc; verify manually."

            if subtype is None and sp.uncertain_inversion:
                subtype = "linear"
                category = "Uncertain candidate"
                classification = "Needs Verification (6 vs 9)"
                nominal = f"{val_str} mm (verify 6/9)"
                conf = 0.60
                uncertain_note = "Single digit detected upside-down on 90° pass (6 vs 9 ambiguous); verify manually."

            if subtype is None and has_dia_glyph:
                subtype = "diameter"
                category = "Valid diameter dimension"
                parameter = "Diameter Dimension"
                classification = "Diameter"
                nominal = f"Ø{val_str} mm"
                nominal_num = val
                conf = 0.90
            elif subtype is None:
                nominal_num = val
                if ctx_strength == "strong" or (ctx_strength == "weak" and len(txt) >= 2) or sp.source == "native_pdf":
                    subtype = "linear"
                    category = "Valid linear dimension"
                    parameter = "Linear Dimension"
                    classification = "Linear"
                    nominal = f"{val_str} mm"
                    conf = ctx_conf if ctx_strength != "none" else 0.82
                else:
                    subtype = "linear"
                    category = "Uncertain candidate"
                    parameter = "Linear Dimension"
                    classification = "Uncertain"
                    nominal = f"{val_str} mm"
                    conf = 0.58
                    uncertain_note = f"Insufficient engineering line context ({ctx_desc})"

            if subtype == "angular" and nominal_num is None:
                nominal_num = val

        if subtype is None:
            audits.append(
                CandidateAuditRecord(
                    id=str(uuid.uuid4())[:8],
                    page_number=ctx.page_number,
                    raw_text=txt,
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification="Non-dimension information",
                    outcome="rejected",
                    confidence=sp.confidence,
                    reason="Text does not match any engineering dimension pattern",
                )
            )
            continue

        status = (
            DetectionStatus.NEEDS_VERIFICATION
            if conf < 0.75
            else DetectionStatus.AUTO_DETECTED
        )

        # Apply explicit drawing DIN ISO 2768 tolerance ONLY when no explicit tolerance is on the callout
        if not has_explicit_tol and not tol and iso2768_dim_class and subtype != "reference":
            iso_tol = lookup_iso2768_tolerance(nominal_num, subtype or "linear", iso2768_dim_class)
            if iso_tol:
                tol = iso_tol
                applicable_gen_tol = iso_tol
                if nominal_num is not None and subtype in ("linear", "diameter", "radius", "chamfer", "depth", "slot"):
                    min_lim, max_lim = compute_min_max_limits(nominal, iso_tol, subtype=subtype or "linear", unit=unit)

        dim_id = str(uuid.uuid4())[:8]
        item = DetectionItem(
            id=dim_id,
            type=DetectionType.DIMENSION,
            subtype=subtype,
            category=category,
            parameter=parameter,
            specification=nominal,
            applicable_general_tolerance=applicable_gen_tol,
            checking_method=default_checking_method(subtype, DetectionType.DIMENSION, tolerance=tol),
            page_number=ctx.page_number,
            raw_text=txt,
            nominal=nominal,
            tolerance=tol,
            min_limit=min_lim,
            max_limit=max_lim,
            classification=classification,
            zone=zone,
            unit=unit,
            bbox=sp.bbox,
            angle=sp.angle,
            confidence=round(conf, 2),
            status=status,
            source=sp.source,
            source_history=[sp.source],
            is_critical=ctx.is_inside_capsule(sp.bbox),
            notes=uncertain_note,
        )
        detections.append(item)

        audits.append(
            CandidateAuditRecord(
                id=dim_id,
                page_number=ctx.page_number,
                raw_text=txt,
                normalized_value=nominal,
                bbox=sp.bbox,
                angle=sp.angle,
                source=sp.source,
                classification=category,
                unit=unit,
                outcome="uncertain" if status == DetectionStatus.NEEDS_VERIFICATION else "accepted",
                confidence=round(conf, 2),
                reason=uncertain_note if uncertain_note else f"Accepted: {category} ({ctx_desc})",
                engineering_context=ctx_desc,
            )
        )

    deduped, dup_audits = deduplicate_detections_with_audit(detections)
    dup_ids = {da.id for da in dup_audits}
    # Update original accepted audit outcome to 'duplicate' for merged items
    for a in audits:
        if a.id in dup_ids:
            matching_dup = next(da for da in dup_audits if da.id == a.id)
            a.outcome = "duplicate"
            a.classification = "Duplicate"
            a.reason = matching_dup.reason

    return deduped, audits


def detect_dimensions_on_page(
    spans: List[TextSpan],
    ctx: PageGeometryContext,
    consumed_by_gdt: Optional[Set[Tuple[int, float, float, str]]] = None,
    iso2768_dim_class: Optional[str] = None,
) -> List[DetectionItem]:
    items, _ = detect_dimensions_with_audit(spans, ctx, consumed_by_gdt, iso2768_dim_class=iso2768_dim_class)
    return items
