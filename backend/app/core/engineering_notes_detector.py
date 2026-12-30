"""Extraction of Special Engineering Comments, Material Specifications, Surface Code,
Surface Treatments, and Auto-Natural fallbacks from ABB engineering drawings.

Rules:
- Serial priority (when present on a populated drawing):
  1 -> Material Specification (from title block or drawing notes)
  2 -> Surface Code (from title block 'Surface code' field, or 'Natural surface code' if not mentioned)
  3 -> Surface Treatment (from drawing coating specification, or 'Surface condition: Natural surface (no specified surface treatment).')
- Extract special inspectable engineering notes ('No sharp edge', 'Remove burrs', 'Break sharp edges', 'Deburr all edges', etc.).
- Return consumed span keys so numbers inside material/surface-code/coating notes (12, 25, 19598, 57, F25) are never double-detected as dims.
"""

from __future__ import annotations

import re
import uuid
from typing import Dict, List, Optional, Set, Tuple

from ..models import BBox, CandidateAuditRecord, DetectionItem, DetectionStatus, DetectionType
from .gdt_detector import span_key
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

# Inspectable Special Engineering Comment patterns
RE_SPECIAL_NOTE = re.compile(
    r"(?:"
    r"no\s+sharp\s+edge[s]?|"
    r"break\s+(?:all\s+)?sharp\s+edge[s]?|"
    r"remove\s+(?:all\s+)?burr[s]?|"
    r"deburr\s+(?:all\s+)?edge[s]?|"
    r"edges?\s+(?:free\s+of|without)\s+burr[s]?|"
    r"free\s+(?:of|from)\s+burr[s]?|"
    r"edges?\s+chamfered|"
    r"all\s+(?:external\s+)?edges?.*(?:sharp|burr|chamfer|round)|"
    r"heat\s+treat(?:ment|ed)?|"
    r"stress\s+reliev(?:e|ed)|"
    r"case\s+harden(?:ed|ing)?"
    r")",
    re.IGNORECASE,
)

# Material specifications (title block or drawing notes — tolerates glued OCR tokens like STEELSHEET / CURODE-CU57F25)
RE_MATERIAL_VALUE = re.compile(
    r"(?:"
    r"STEEL\s*SHEET\s*(?:ALUZINC\s*)?EN\s*\d+[- ]?\d*\s*[A-Z0-9+]*|"
    r"EN\s*10149[- ]?\d*\s*S\d+[A-Z]*|"
    r"CU\s*ROD\s*E[-\s]?CU\s*\d+.*|"
    r"CURODE[-\s]?CU\s*\d+.*|"
    r"CU[-\s]?ETP.*|CW\d{3}[A-Z].*|EN\s*13601.*|"
    r"EN\s*AW[-\s]?\d{4}.*|"
    r"AISI\s*\d{3}[L]?.*|"
    r"S\d{3}[A-Z]{1,3}|DX5\dD.*|"
    r"SS\s*\d{3,4}|ALUMINIUM.*|BRASS.*|COPPER.*"
    r")",
    re.IGNORECASE,
)

# Surface code values (e.g. Fe/Zn12 D/Cr-III or ABB OBS 101..993 codes)
OBS_SURFACE_CODES: Dict[str, str] = {
    "101": "Sand blasting",
    "102": "Sand blasting",
    "103": "Brushing",
    "104": "Grinding",
    "105": "Trowal Smoothing",
    "107": "Complete roughing",
    "108": "Filling",
    "110": "Glass Blasting",
    "201": "Degreasing",
    "202": "Washing",
    "203": "Washing",
    "301": "Freeze",
    "302": "Greasing oiling (Corrosion protection)",
    "304": "Greasing with silicone grease",
    "305": "Greasing (Corrosion protection)",
    "401": "Primer RAL 7035 (light grey)",
    "402": "Red Primer",
    "403": "RAL 9005 Black",
    "404": "Single Component Primer",
    "405": "DD lacquer, Black (Insulating lacquer)",
    "417": "RAL 7035 S (light grey)",
    "418": "RAL 7035 (light grey)",
    "419": "RAL 3002 (Carmine red)",
    "420": "RAL 9005 (deep black)",
    "422": "Passivation Primer Similar to RAL 6012 (Reed green)",
    "423": "RAL 6011 (Reseda green)",
    "424": "RAL 1004",
    "425": "RAL 7035 primer with subsequent top coat",
    "426": "RAL 1018",
    "451": "DO lacquer RAL 6016",
    "452": "DD lacquer Colourless",
    "454": "DD lacquer Pingmented",
    "461": "RAL 1021 cadmiuri yellow",
    "462": "RAL 3000 fire red",
    "463": "RAL 4001 red lilac",
    "464": "RAL 5015",
    "465": "RAL 6018 yellow-green",
    "466": "RAL 9001 cream white",
    "467": "RAL 9005 deep black",
    "468": "RAL 5012 light blue",
    "470": "Acrylic lacquer. transparent",
    "481": "Cutomized Paint work",
    "482": "Iron mica paint similar to RAL 7033 cement",
    "483": "Iron mica paint similar to RAL 7033 cement",
    "484": "RAL 7033 cement grey",
    "485": "RAL 7033 cement grey",
    "486": "RAL 7033 cement grey",
    "487": "RAL 7033 cement grey",
    "501": "Hot dip galvanizing",
    "502": "Hot dip tinning",
    "503": "Vitreous enamelling",
    "504": "Aluminium Spraying",
    "505": "Copper spraying",
    "506": "Zinc spraying",
    "507": "Ftuidised bed sintering with polyamide",
    "508": "FB sintering with pvc",
    "509": "FB sintering with epoxy resin brown",
    "510": "Spray galvanising 100-150 microns",
    "601": "High polish galvanising and passivation",
    "602": "High polish galvanising without passivation",
    "603": "Silver Plating",
    "604": "Silver Plating",
    "605": "Copper plating",
    "606": "Tinning",
    "607": "High polish nikel plating",
    "608": "Copper plating and high polish nickel plating",
    "609": "Matt nickel plating",
    "610": "Copper plating and matt nickel plating",
    "611": "High polish nickel plating",
    "612": "High polish chromium plating",
    "613": "Matt Chromium plating",
    "614": "Hard Chroming (gloss)",
    "615": "Hard chroming (matt)",
    "616": "Protective chroming",
    "617": "Gold Plating",
    "619": "Silver Plating",
    "620": "Copper plating and silver plating",
    "621": "Copper plating and silver plating",
    "622": "Copper plating and silver plating",
    "623": "Copper plating and silver plating",
    "624": "Copper plating and silver plating",
    "626": "Gold plating",
    "631": "High polish galavanized and yellow chromatising",
    "638": "Copper plating and nikel plating without Chroming",
    "701": "Phosphating",
    "702": "Pickling",
    "703": "Electrolytic oxidation",
    "704": "Bondorising and Oiling",
    "705": "pre pickling, firing and passivation",
    "706": "Lubricating varnish",
    "707": "Lubricating varnish",
    "708": "Chemical Nickel",
    "709": "Lubricating varnish coating",
    "801": "Brush application of conductive varnish",
    "802": "Brush application of hetro varnish 105",
    "803": "Internal Paintwork grey",
    "804": "Brush application of conductive silver",
    "943": "DD lacquer",
    "961": "Silver Plating",
    "976": "Anneling of Steel parts",
    "990": "Combined Process for steel",
    "991": "Combined Process for copper",
    "992": "Combined Process for bellows",
    "993": "Combined Process for ceramics",
}

RE_OBS_CODE = re.compile(r"\b[O0][B8]S\s*[-:]?\s*(\d{3})\b", re.IGNORECASE)

RE_SURFACE_CODE_VALUE = re.compile(
    r"^(?:Fe\s*/+\s*Zn\s*\d+\s*(?:D\s*/?\s*Cr[-\s]?[Il1]{2,3}|Dicr[-\s]?[Il1]{2,3}|Cn\s*/?\s*T\d+)?|"
    r"[O0][B8]S\s*[-:]?\s*\d{3}(?:\s*[/,]\s*[O0][B8]S\s*[-:]?\s*\d{3})*)$",
    re.IGNORECASE,
)


def resolve_obs_surface_code(raw_val: str) -> str:
    """Resolve ABB OBS surface code(s) (e.g. 'OBS 601') using the official OBS description mapping."""
    s = " ".join((raw_val or "").split())
    if not s:
        return s
    # Avoid double-expanding if already formatted as 'OBS XXX - <description>'
    if re.search(r"\bOBS\s+\d{3}\s*-\s*\S+", s, re.IGNORECASE):
        return s

    def _repl(m: re.Match) -> str:
        code = m.group(1)
        desc = OBS_SURFACE_CODES.get(code)
        return f"OBS {code} - {desc}" if desc else f"OBS {code}"

    return RE_OBS_CODE.sub(_repl, s)

# Surface treatment / coating patterns (on drawing canvas notes)
RE_SURFACE_TREATMENT = re.compile(
    r"(?:"
    r"electroplated\s+coating|"
    r"surface\s+treatment\s*(?:[:=-]|acc)|"
    r"fe\s*/+\s*zn\s*\d+\s*/+\s*[dc]|fe\s+l/\s*zn|"
    r"cn\s*/+\s*t0|"
    r"zn\s*\d*\s*(?:coating|plat)|"
    r"zinc\s*(?:plat|coat)|"
    r"hot[- ]?dip\s+galvaniz|"
    r"powder\s+coat|anodiz|passivat|chromate|nickel\s+plat|tin\s+plat|"
    r"9adh\d*|iso\s*19598|iso\s*2081"
    r")",
    re.IGNORECASE,
)

RE_ADMIN_NOISE = re.compile(
    r"(?:proprietary|copyright|reserved|forbidden|strictly\s+confidential|switzerland\s+ltd|"
    r"group\s+technology|drawn|checked|approved|responsible|rel\.\s*for\s*production|"
    r"ec\s*no|scale|format|sheet\s*no|bending\s+coordinates|derived\s*from|drawing\s*status)",
    re.IGNORECASE,
)


def _extract_tolerance_value_mm(tolerance: Optional[str]) -> Optional[float]:
    """Return the largest deviation magnitude in mm from a dimensional tolerance string, or None."""
    if not tolerance:
        return None
    s = tolerance.strip()
    if not s or any(tok in s.lower() for tok in ("°", "'", "deg")):
        return None
    # Remove ISO 2768 tags and fit codes (e.g. H7, g6) before extracting numeric mm values.
    cleaned = re.sub(r"\(?\b(?:DIN\s*)?ISO\s*2768[^)]*\)?", "", s, flags=re.IGNORECASE)
    cleaned = re.sub(r"\b[A-Za-z]{1,2}\d{1,2}\b", "", cleaned)
    cleaned = re.sub(r"(\d)\s*mm\b", r"\1", cleaned, flags=re.IGNORECASE)
    nums = re.findall(r"(?<![A-Za-z])(\d+(?:[.,]\d+)?)(?![A-Za-z])", cleaned)
    if not nums:
        return None
    vals: List[float] = []
    for n in nums:
        try:
            vals.append(abs(float(n.replace(",", "."))))
        except ValueError:
            continue
    max_val = max(vals) if vals else 0.0
    return max_val if max_val > 0.0 else None


def checking_method_for_tolerance(tolerance: Optional[str]) -> Optional[str]:
    """Map a dimensional mm tolerance magnitude to the required inspection instrument."""
    tol_val = _extract_tolerance_value_mm(tolerance)
    if tol_val is None:
        return None
    if tol_val <= 0.1:
        return "Micrometer"
    if tol_val < 1.0:
        return "Vernier / Height Gauge"
    return "Measuring Tape"


def default_checking_method(
    subtype: str,
    det_type: Optional[DetectionType] = None,
    tolerance: Optional[str] = None,
) -> str:
    sub = (subtype or "").lower()
    if det_type == DetectionType.SURFACE_ROUGHNESS or sub in ("roughness", "surface_finish"):
        return "Surface Roughness Tester"
    if det_type == DetectionType.MATERIAL or sub == "material":
        return "Material Certificate (EN 10204 3.1)"
    if det_type == DetectionType.SURFACE_CODE or sub in ("surface_code", "natural_surface_code"):
        return "Visual Inspection" if sub == "natural_surface_code" else "Visual / Coating Identification"
    if sub == "natural_surface":
        return "Visual Inspection"
    if det_type == DetectionType.SURFACE_TREATMENT or sub == "surface_treatment":
        return "Visual / Coating Thickness Gauge"
    if det_type == DetectionType.SPECIAL_NOTE or sub == "note":
        return "Visual / Edge Gauge"
    if det_type == DetectionType.GDT or sub == "gdt":
        return "CMM / Surface Plate & Dial Gauge"
    if sub in ("angular", "compound"):
        return "Angle Protractor"
    if sub in ("thread",):
        return "Thread Plug / Ring Gauge"
    if sub in ("radius",):
        return "Radius Gauge"

    tol_method = checking_method_for_tolerance(tolerance)
    if tol_method:
        return tol_method

    if sub in ("diameter",):
        return "Pin Gauge / Vernier Caliper"
    return "Vernier Caliper / Micrometer"


def _normalize_material_text(txt: str) -> str:
    t = " ".join(txt.split())
    t = re.sub(r"^material\s*[:\-]\s*", "", t, flags=re.IGNORECASE).strip()
    t = re.sub(r"CURODE-?CU(\d+)(F\d+)", r"CU ROD E-CU \1 \2", t, flags=re.IGNORECASE)
    t = re.sub(r"STEELSHEET(?:ALUZINC)?", lambda m: "STEEL SHEET ALUZINC " if "aluzinc" in m.group(0).lower() else "STEEL SHEET ", t, flags=re.IGNORECASE)
    t = re.sub(r"EN(\d+)", r"EN \1", t)
    t = re.sub(r"(10149-\d+)([A-Z])", r"\1 \2", t)
    t = re.sub(r"(10215)([A-Z])", r"\1 \2", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _ocr_title_cell_value(
    pdf_path: Optional[str],
    page_number: int,
    label_span: TextSpan,
    is_rot: bool,
) -> Optional[TextSpan]:
    """Run a fast single-cell 400 DPI OCR crop right inside the value portion of a title-block field."""
    if not pdf_path:
        return None
    try:
        import cv2
        import fitz
        import numpy as np
        from .ocr_engine import _init_ocr

        engine, backend = _init_ocr()
        if engine is None:
            return None
        doc = fitz.open(pdf_path)
        try:
            if page_number < 1 or page_number > len(doc):
                return None
            page = doc[page_number - 1]
            pw, ph = float(page.rect.width), float(page.rect.height)
            b = label_span.bbox
            if is_rot:
                clip = fitz.Rect(
                    max(0.0, b.x1 + 0.8),
                    max(0.0, b.y0 - 95.0),
                    min(pw, b.x1 + 14.5),
                    min(ph, b.y1 + 14.0),
                )
            else:
                clip = fitz.Rect(
                    max(0.0, b.x0 - 4.0),
                    max(0.0, b.y1 + 0.8),
                    min(pw, b.x0 + 150.0),
                    min(ph, b.y1 + 15.0),
                )
            dpi = 400
            pix = page.get_pixmap(dpi=dpi, clip=clip, alpha=False)
            img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
            if is_rot:
                img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
            img = cv2.copyMakeBorder(img, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=(255, 255, 255))
            if backend == "rapidocr":
                res, _ = engine(img)
                if not res:
                    return None
                texts = [str(item[1]).strip() for item in res if len(item) >= 2 and str(item[1]).strip()]
            else:
                return None
            joined = " ".join(texts).strip()
            if not joined or RE_ADMIN_NOISE.search(joined):
                return None
            return TextSpan(
                page_number=page_number,
                text=joined,
                bbox=BBox(x0=clip.x0, y0=clip.y0, x1=clip.x1, y1=clip.y1),
                angle=label_span.angle,
                font_size=8.0,
                font_name="OCR_CELL",
                source="ocr_cell",
                confidence=0.91,
            )
        finally:
            doc.close()
    except Exception:
        return None


def _merge_boxes(boxes: List[BBox]) -> BBox:
    return BBox(
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )


def _cluster_related_lines(seed_idx: int, page_spans: List[TextSpan], matcher: re.Pattern, used: Set[int]) -> List[int]:
    """Group stacked multi-line note/coating spans belonging to the same callout block."""
    cluster = [seed_idx]
    used.add(seed_idx)
    changed = True
    while changed:
        changed = False
        cur_box = _merge_boxes([page_spans[i].bbox for i in cluster])
        for j, sp in enumerate(page_spans):
            if j in used:
                continue
            t = " ".join(sp.text.split())
            if not t or len(t) > 120 or RE_ADMIN_NOISE.search(t):
                continue
            dx = max(0.0, max(cur_box.x0 - sp.bbox.x1, sp.bbox.x0 - cur_box.x1))
            dy = max(0.0, max(cur_box.y0 - sp.bbox.y1, sp.bbox.y0 - cur_box.y1))
            if dx <= 28.0 and dy <= 16.0 and (matcher.search(t) or "acc. to" in t.lower() or "iso" in t.lower()):
                cluster.append(j)
                used.add(j)
                changed = True
    return cluster


def _find_adjacent_title_value(
    label_span: TextSpan,
    page_spans: List[TextSpan],
    reject_units_area: bool = False,
) -> Optional[TextSpan]:
    """Locate value span sitting strictly inside the value area of the same ABB title-block cell."""
    best: Optional[TextSpan] = None
    best_dist = 1e9
    is_rot = abs(label_span.angle - 270.0) < 25.0 or (label_span.bbox.height > label_span.bbox.width * 1.4)

    for sp in page_spans:
        if sp is label_span:
            continue
        t = " ".join(sp.text.split())
        if not t or len(t) < 2 or RE_ADMIN_NOISE.search(t):
            continue
        if re.match(r"^(?:material|surface\s*code|surfacecode|surface\s*treatm\.?|weight|surface|type|revision|drawn|checked|scale|zone)$", t, re.IGNORECASE):
            continue
        if reject_units_area and re.search(r"(?:mm²|mm2|\bkg\b|\bg\b|\bmm\b|derived)", t, re.IGNORECASE):
            continue

        if is_rot:
            # In 270-deg ABB title blocks, cell value sits strictly to the RIGHT of label (never left into Revisions)
            dx_right = sp.bbox.cx - label_span.bbox.cx
            dy = abs(sp.bbox.cy - label_span.bbox.cy)
            if 2.0 <= dx_right <= 20.0 and dy <= 65.0:
                dist = dx_right * 2.0 + dy
                if dist < best_dist:
                    best_dist = dist
                    best = sp
        else:
            # In horizontal ABB title blocks, value sits strictly below label
            dy_below = sp.bbox.cy - label_span.bbox.cy
            dx = abs(sp.bbox.cx - label_span.bbox.cx)
            if 2.0 <= dy_below <= 22.0 and dx <= 85.0:
                dist = dy_below * 2.0 + dx
                if dist < best_dist:
                    best_dist = dist
                    best = sp
    return best


def detect_engineering_notes_and_specs(
    spans: List[TextSpan],
    ctx: PageGeometryContext,
    existing_detections_count: int = 0,
    is_blank_sheet: bool = False,
    pdf_path: Optional[str] = None,
) -> Tuple[List[DetectionItem], Set[Tuple[int, float, float, str]], List[CandidateAuditRecord], Dict[str, str]]:
    """Detect Material (1), Surface Code / Natural Surface Code (2), Surface Treatment (3), and Special Engineering Notes."""
    detections: List[DetectionItem] = []
    consumed: Set[Tuple[int, float, float, str]] = set()
    audits: List[CandidateAuditRecord] = []
    meta_updates: Dict[str, str] = {}

    page_spans = [s for s in spans if s.page_number == ctx.page_number]
    used_indices: Set[int] = set()

    seen_note_texts: Set[str] = set()
    material_found = False
    surface_code_found = False
    surface_treatment_found = False
    surface_code_label_box: Optional[BBox] = None
    material_box: Optional[BBox] = None

    # 1. Extract Surface Code from title block ('Surface code' / 'Surfacecode' cell)
    for idx, sp in enumerate(page_spans):
        txt = " ".join(sp.text.split())
        if re.match(r"^surface\s*code$", txt.lower().replace("surfacecode", "surface code")):
            surface_code_label_box = sp.bbox
            is_rot = abs(sp.angle - 270.0) < 25.0 or (sp.bbox.height > sp.bbox.width * 1.4)
            adj = _find_adjacent_title_value(sp, page_spans, reject_units_area=True)
            if adj is None and not is_blank_sheet:
                adj = _ocr_title_cell_value(pdf_path, ctx.page_number, sp, is_rot)
                if adj and re.search(r"(?:material|surface|type|derived)", adj.text, re.IGNORECASE):
                    adj = None
            if adj is not None and not RE_MATERIAL_VALUE.search(adj.text):
                sc_val = " ".join(adj.text.split())
                consumed.add(span_key(adj))
                used_indices.add(idx)
                for j, other in enumerate(page_spans):
                    if other is adj:
                        used_indices.add(j)
                # Handle split OCR tokens like 'OBS' + '601' inside the same title-block cell
                if re.match(r"^[O0][B8]S$", sc_val, re.IGNORECASE):
                    for j, other in enumerate(page_spans):
                        ot = " ".join(other.text.split())
                        if other is not adj and re.match(r"^\d{3}$", ot):
                            if abs(other.bbox.cx - adj.bbox.cx) < 30.0 and abs(other.bbox.cy - adj.bbox.cy) < 30.0:
                                sc_val = f"OBS {ot}"
                                consumed.add(span_key(other))
                                used_indices.add(j)
                                break
                sc_val = resolve_obs_surface_code(sc_val)
                if not surface_code_found:
                    surface_code_found = True
                    meta_updates["surface_code"] = sc_val
                    det_id = str(uuid.uuid4())[:8]
                    item = DetectionItem(
                        id=det_id,
                        type=DetectionType.SURFACE_CODE,
                        subtype="surface_code",
                        category="Surface Code",
                        parameter="Surface Code",
                        specification=sc_val,
                        checking_method=default_checking_method("surface_code", DetectionType.SURFACE_CODE),
                        page_number=ctx.page_number,
                        raw_text=sc_val,
                        nominal=sc_val,
                        tolerance="",
                        min_limit="",
                        max_limit="",
                        classification="Surface Code",
                        zone=ctx.get_zone(adj.bbox),
                        unit="",
                        bbox=adj.bbox,
                        angle=adj.angle,
                        confidence=0.94,
                        status=DetectionStatus.AUTO_DETECTED,
                        source=adj.source,
                        source_history=[adj.source],
                    )
                    detections.append(item)
                    audits.append(
                        CandidateAuditRecord(
                            id=det_id,
                            page_number=ctx.page_number,
                            raw_text=sc_val,
                            normalized_value=sc_val,
                            bbox=adj.bbox,
                            angle=adj.angle,
                            source=adj.source,
                            classification="Surface Code",
                            outcome="accepted",
                            confidence=0.94,
                            reason=f"Accepted surface code specification: {sc_val}",
                        )
                    )
            break

    # Fallback: match explicit Surface code value token (Fe/Zn... or OBS XXX) if label text missed by OCR
    if not surface_code_found:
        for idx, sp in enumerate(page_spans):
            if idx in used_indices:
                continue
            t = " ".join(sp.text.split())
            in_tb = (
                ctx.title_block_bounds
                and (ctx.title_block_bounds.x0 - 8 <= sp.bbox.cx <= ctx.title_block_bounds.x1 + 8)
                and (ctx.title_block_bounds.y0 - 8 <= sp.bbox.cy <= ctx.title_block_bounds.y1 + 8)
            )
            has_obs = bool(RE_OBS_CODE.search(t))
            if (has_obs or (RE_SURFACE_CODE_VALUE.match(t) and in_tb)) and "9adh" not in t.lower() and "19598" not in t.lower():
                if not surface_code_found:
                    resolved_t = resolve_obs_surface_code(t)
                    surface_code_found = True
                    used_indices.add(idx)
                    consumed.add(span_key(sp))
                    meta_updates["surface_code"] = resolved_t
                    det_id = str(uuid.uuid4())[:8]
                    item = DetectionItem(
                        id=det_id,
                        type=DetectionType.SURFACE_CODE,
                        subtype="surface_code",
                        category="Surface Code",
                        parameter="Surface Code",
                        specification=resolved_t,
                        checking_method=default_checking_method("surface_code", DetectionType.SURFACE_CODE),
                        page_number=ctx.page_number,
                        raw_text=t,
                        nominal=resolved_t,
                        tolerance="",
                        min_limit="",
                        max_limit="",
                        classification="Surface Code",
                        zone=ctx.get_zone(sp.bbox),
                        unit="",
                        bbox=sp.bbox,
                        angle=sp.angle,
                        confidence=0.90,
                        status=DetectionStatus.AUTO_DETECTED,
                        source=sp.source,
                        source_history=[sp.source],
                    )
                    detections.append(item)
                    audits.append(
                        CandidateAuditRecord(
                            id=det_id,
                            page_number=ctx.page_number,
                            raw_text=t,
                            normalized_value=resolved_t,
                            bbox=sp.bbox,
                            angle=sp.angle,
                            source=sp.source,
                            classification="Surface Code",
                            outcome="accepted",
                            confidence=0.90,
                            reason=f"Accepted surface code specification: {resolved_t}",
                        )
                    )
                    break

    # 2. Extract Surface Treatment / Coating specifications (active drawing area notes)
    for idx, sp in enumerate(page_spans):
        if idx in used_indices or span_key(sp) in consumed:
            continue
        txt = " ".join(sp.text.split())
        if not txt or len(txt) > 130 or RE_ADMIN_NOISE.search(txt):
            continue
        if re.match(r"^surface\s*treatm\.?:?$", txt, re.IGNORECASE):
            adj = _find_adjacent_title_value(sp, page_spans)
            if adj and RE_SURFACE_TREATMENT.search(adj.text):
                sp = adj
                txt = " ".join(adj.text.split())
            else:
                continue

        if RE_SURFACE_TREATMENT.search(txt) and not RE_MATERIAL_VALUE.search(txt):
            cluster_idxs = _cluster_related_lines(idx, page_spans, RE_SURFACE_TREATMENT, used_indices)
            cluster_spans = [page_spans[i] for i in cluster_idxs]
            if cluster_spans and abs(cluster_spans[0].angle - 270.0) < 20.0:
                cluster_spans.sort(key=lambda s: (round(s.bbox.cx, 1), -round(s.bbox.cy, 1)))
            else:
                cluster_spans.sort(key=lambda s: (round(s.bbox.y0, 1), round(s.bbox.x0, 1)))
            full_spec = " ".join(" ".join(s.text.split()) for s in cluster_spans)
            for cs in cluster_spans:
                consumed.add(span_key(cs))
            if not surface_treatment_found:
                surface_treatment_found = True
                meta_updates["surface_treatment"] = full_spec
                bbox = _merge_boxes([s.bbox for s in cluster_spans])
                det_id = str(uuid.uuid4())[:8]
                item = DetectionItem(
                    id=det_id,
                    type=DetectionType.SURFACE_TREATMENT,
                    subtype="surface_treatment",
                    category="Surface Treatment Specification",
                    parameter="Surface Treatment",
                    specification=full_spec,
                    checking_method=default_checking_method("surface_treatment", DetectionType.SURFACE_TREATMENT),
                    page_number=ctx.page_number,
                    raw_text=full_spec,
                    nominal=full_spec,
                    tolerance="",
                    min_limit="",
                    max_limit="",
                    classification="Surface Treatment",
                    zone=ctx.get_zone(bbox),
                    unit="",
                    bbox=bbox,
                    angle=cluster_spans[0].angle,
                    confidence=0.92,
                    status=DetectionStatus.AUTO_DETECTED,
                    source=cluster_spans[0].source,
                    source_history=[cluster_spans[0].source],
                )
                detections.append(item)
                audits.append(
                    CandidateAuditRecord(
                        id=det_id,
                        page_number=ctx.page_number,
                        raw_text=full_spec,
                        normalized_value=full_spec,
                        bbox=bbox,
                        angle=cluster_spans[0].angle,
                        source=cluster_spans[0].source,
                        classification="Surface Treatment",
                        outcome="accepted",
                        confidence=0.92,
                        reason=f"Accepted surface treatment specification: {full_spec}",
                    )
                )

    # 3. Extract Material Specification (title block OR active notes)
    for idx, sp in enumerate(page_spans):
        if idx in used_indices or span_key(sp) in consumed:
            continue
        txt = " ".join(sp.text.split())
        if not txt or len(txt) > 120 or RE_ADMIN_NOISE.search(txt):
            continue

        matched_mat_span: Optional[TextSpan] = None
        if RE_MATERIAL_VALUE.search(txt) and not RE_SURFACE_TREATMENT.search(txt):
            matched_mat_span = sp
            used_indices.add(idx)
        elif re.match(r"^material\s*[:\-]?$", txt, re.IGNORECASE):
            is_rot = abs(sp.angle - 270.0) < 25.0 or (sp.bbox.height > sp.bbox.width * 1.4)
            adj = _find_adjacent_title_value(sp, page_spans)
            if adj is None and not is_blank_sheet:
                adj = _ocr_title_cell_value(pdf_path, ctx.page_number, sp, is_rot)
            if adj is not None and not RE_ADMIN_NOISE.search(adj.text) and "surface" not in adj.text.lower():
                matched_mat_span = adj
                used_indices.add(idx)

        if matched_mat_span is not None:
            mat_text = _normalize_material_text(matched_mat_span.text)
            if not mat_text or len(mat_text) < 2:
                continue
            consumed.add(span_key(matched_mat_span))
            if not material_found:
                material_found = True
                material_box = matched_mat_span.bbox
                meta_updates["material"] = mat_text
                det_id = str(uuid.uuid4())[:8]
                item = DetectionItem(
                    id=det_id,
                    type=DetectionType.MATERIAL,
                    subtype="material",
                    category="Material Specification",
                    parameter="Material Specification",
                    specification=mat_text,
                    checking_method=default_checking_method("material", DetectionType.MATERIAL),
                    page_number=ctx.page_number,
                    raw_text=mat_text,
                    nominal=mat_text,
                    tolerance="",
                    min_limit="",
                    max_limit="",
                    classification="Material",
                    zone=ctx.get_zone(matched_mat_span.bbox),
                    unit="",
                    bbox=matched_mat_span.bbox,
                    angle=matched_mat_span.angle,
                    confidence=0.92,
                    status=DetectionStatus.AUTO_DETECTED,
                    source=matched_mat_span.source,
                    source_history=[matched_mat_span.source],
                )
                detections.append(item)
                audits.append(
                    CandidateAuditRecord(
                        id=det_id,
                        page_number=ctx.page_number,
                        raw_text=mat_text,
                        normalized_value=mat_text,
                        bbox=matched_mat_span.bbox,
                        angle=matched_mat_span.angle,
                        source=matched_mat_span.source,
                        classification="Material Specification",
                        outcome="accepted",
                        confidence=0.92,
                        reason=f"Accepted material specification: {mat_text}",
                    )
                )

    # Fallback title-block OCR scan if Material OR Surface Code wasn't captured in initial full-page OCR
    if (not material_found or not surface_code_found) and not is_blank_sheet and pdf_path and ctx.title_block_bounds is not None:
        try:
            import cv2, fitz, numpy as np
            from .ocr_engine import _init_ocr

            engine, backend = _init_ocr()
            if engine is not None and backend == "rapidocr":
                doc = fitz.open(pdf_path)
                try:
                    page = doc[ctx.page_number - 1]
                    tb = ctx.title_block_bounds
                    pix = page.get_pixmap(dpi=360, clip=fitz.Rect(tb.x0, tb.y0, tb.x1, tb.y1), alpha=False)
                    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
                    is_rot_tb = ctx.page_height > ctx.page_width
                    if is_rot_tb:
                        img = cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
                    img = cv2.copyMakeBorder(img, 16, 16, 16, 16, cv2.BORDER_CONSTANT, value=(255, 255, 255))
                    res, _ = engine(img)
                    for item in (res or []):
                        t_raw = str(item[1]).strip()
                        if not surface_code_found and (
                            RE_SURFACE_CODE_VALUE.match(t_raw.replace(" ", ""))
                            or RE_SURFACE_CODE_VALUE.match(t_raw)
                            or RE_OBS_CODE.search(t_raw)
                        ):
                            sc_val = re.sub(r"Cr[-\s]?[Il1]{2,3}", "Cr-III", t_raw, flags=re.IGNORECASE)
                            sc_val = re.sub(r"Fe/Zn(\d+)([A-Z])", r"Fe/Zn\1 \2", sc_val)
                            sc_val = resolve_obs_surface_code(sc_val)
                            surface_code_found = True
                            meta_updates["surface_code"] = sc_val
                            sc_box = surface_code_label_box or BBox(
                                x0=tb.x0 + 12.0, y0=tb.y0 + tb.height * 0.52, x1=tb.x0 + 36.0, y1=tb.y0 + tb.height * 0.68
                            )
                            det_id = str(uuid.uuid4())[:8]
                            detections.append(
                                DetectionItem(
                                    id=det_id,
                                    type=DetectionType.SURFACE_CODE,
                                    subtype="surface_code",
                                    category="Surface Code",
                                    parameter="Surface Code",
                                    specification=sc_val,
                                    checking_method=default_checking_method("surface_code", DetectionType.SURFACE_CODE),
                                    page_number=ctx.page_number,
                                    raw_text=sc_val,
                                    nominal=sc_val,
                                    tolerance="",
                                    min_limit="",
                                    max_limit="",
                                    classification="Surface Code",
                                    zone=ctx.get_zone(sc_box),
                                    unit="",
                                    bbox=sc_box,
                                    angle=270.0 if is_rot_tb else 0.0,
                                    confidence=0.92,
                                    status=DetectionStatus.AUTO_DETECTED,
                                    source="ocr_tb",
                                    source_history=["ocr_tb"],
                                )
                            )
                        elif not material_found and RE_MATERIAL_VALUE.search(t_raw) and not RE_SURFACE_TREATMENT.search(t_raw):
                            mat_text = _normalize_material_text(t_raw)
                            material_found = True
                            meta_updates["material"] = mat_text
                            material_box = BBox(
                                x0=tb.x0 + 12.0,
                                y0=tb.y0 + tb.height * 0.45,
                                x1=tb.x0 + 36.0,
                                y1=tb.y0 + tb.height * 0.65,
                            )
                            det_id = str(uuid.uuid4())[:8]
                            detections.append(
                                DetectionItem(
                                    id=det_id,
                                    type=DetectionType.MATERIAL,
                                    subtype="material",
                                    category="Material Specification",
                                    parameter="Material Specification",
                                    specification=mat_text,
                                    checking_method=default_checking_method("material", DetectionType.MATERIAL),
                                    page_number=ctx.page_number,
                                    raw_text=mat_text,
                                    nominal=mat_text,
                                    tolerance="",
                                    min_limit="",
                                    max_limit="",
                                    classification="Material",
                                    zone=ctx.get_zone(material_box),
                                    unit="",
                                    bbox=material_box,
                                    angle=270.0 if is_rot_tb else 0.0,
                                    confidence=0.90,
                                    status=DetectionStatus.AUTO_DETECTED,
                                    source="ocr_tb",
                                    source_history=["ocr_tb"],
                                )
                            )
                finally:
                    doc.close()
        except Exception:
            pass

    # 4. Special Engineering Comments (inside active drawing area, NOT admin notes)
    for idx, sp in enumerate(page_spans):
        if idx in used_indices or span_key(sp) in consumed:
            continue
        if not ctx.is_inside_active_frame(sp.bbox):
            continue
        excl = ctx.get_exclusion_reason(sp.bbox)
        if excl and ("Title Block" in excl or "Border Grid" in excl or "General Tolerance" in excl or "Legal" in excl):
            continue
        txt = " ".join(sp.text.split())
        if not txt or len(txt) > 120 or RE_ADMIN_NOISE.search(txt):
            continue
        if RE_SPECIAL_NOTE.search(txt):
            used_indices.add(idx)
            consumed.add(span_key(sp))
            norm_key = re.sub(r"\s+", " ", txt.strip().lower())
            if norm_key in seen_note_texts:
                continue
            seen_note_texts.add(norm_key)
            det_id = str(uuid.uuid4())[:8]
            item = DetectionItem(
                id=det_id,
                type=DetectionType.SPECIAL_NOTE,
                subtype="note",
                category="Special Engineering Note",
                parameter="Special Requirement",
                specification=txt,
                checking_method=default_checking_method("note", DetectionType.SPECIAL_NOTE),
                page_number=ctx.page_number,
                raw_text=txt,
                nominal=txt,
                tolerance="",
                min_limit="",
                max_limit="",
                classification="Special Requirement",
                zone=ctx.get_zone(sp.bbox),
                unit="",
                bbox=sp.bbox,
                angle=sp.angle,
                confidence=0.91,
                status=DetectionStatus.AUTO_DETECTED,
                source=sp.source,
                source_history=[sp.source],
            )
            detections.append(item)
            audits.append(
                CandidateAuditRecord(
                    id=det_id,
                    page_number=ctx.page_number,
                    raw_text=txt,
                    normalized_value=txt,
                    bbox=sp.bbox,
                    angle=sp.angle,
                    source=sp.source,
                    classification="Special Engineering Note",
                    outcome="accepted",
                    confidence=0.91,
                    reason=f"Accepted inspectable engineering requirement: {txt}",
                )
            )

    # 5. Mandatory Natural Surface Code + Natural Surface Treatment fallbacks on populated sheets
    has_features = existing_detections_count > 0 or len(detections) > 0
    if has_features and not is_blank_sheet:
        # 5a. Surface Code fallback ('Natural surface code') -> SR. NO. 2
        if not surface_code_found:
            sc_spec = "Natural surface code"
            if surface_code_label_box is not None:
                sc_box = surface_code_label_box
            elif material_box is not None:
                sc_box = BBox(
                    x0=max(8.0, material_box.x0),
                    y0=max(8.0, material_box.y0 + 14.0),
                    x1=min(ctx.page_width - 8.0, material_box.x1),
                    y1=min(ctx.page_height - 8.0, material_box.y1 + 14.0),
                )
            elif ctx.title_block_bounds is not None:
                tb = ctx.title_block_bounds
                sc_box = BBox(
                    x0=max(20.0, tb.x0 + 8.0),
                    y0=max(20.0, tb.y0 + 8.0),
                    x1=min(ctx.page_width - 20.0, tb.x0 + 36.0),
                    y1=min(ctx.page_height - 20.0, tb.y0 + 24.0),
                )
            else:
                sc_box = BBox(
                    x0=max(20.0, ctx.page_width * 0.72),
                    y0=max(20.0, ctx.page_height * 0.74),
                    x1=max(36.0, ctx.page_width * 0.78),
                    y1=max(32.0, ctx.page_height * 0.77),
                )

            det_id = str(uuid.uuid4())[:8]
            detections.append(
                DetectionItem(
                    id=det_id,
                    type=DetectionType.SURFACE_CODE,
                    subtype="natural_surface_code",
                    category="Surface Code",
                    parameter="Surface Code",
                    specification=sc_spec,
                    checking_method=default_checking_method("natural_surface_code", DetectionType.SURFACE_CODE),
                    page_number=ctx.page_number,
                    raw_text="Natural surface code",
                    nominal=sc_spec,
                    tolerance="",
                    min_limit="",
                    max_limit="",
                    classification="Surface Code",
                    zone=ctx.get_zone(sc_box),
                    unit="",
                    bbox=sc_box,
                    angle=0.0,
                    confidence=0.95,
                    status=DetectionStatus.AUTO_DETECTED,
                    source="auto_rule",
                    source_history=["auto_rule"],
                    notes="Auto-generated natural surface code (surface code not specified on drawing).",
                )
            )
            meta_updates["surface_code"] = sc_spec
            audits.append(
                CandidateAuditRecord(
                    id=det_id,
                    page_number=ctx.page_number,
                    raw_text="Natural surface code",
                    normalized_value=sc_spec,
                    bbox=sc_box,
                    angle=0.0,
                    source="auto_rule",
                    classification="Surface Code",
                    outcome="accepted",
                    confidence=0.95,
                    reason="No surface code mentioned on drawing; assigned 'Natural surface code'.",
                )
            )

        # 5b. Surface Treatment fallback -> SR. NO. 3
        if not surface_treatment_found:
            nat_spec = "Surface condition: Natural surface (no specified surface treatment)."
            anchor_box: Optional[BBox] = None
            for sp in page_spans:
                if re.search(r"surface\s*treatm", sp.text, re.IGNORECASE):
                    anchor_box = BBox(
                        x0=max(8.0, sp.bbox.x0 - 4.0),
                        y0=max(8.0, sp.bbox.y0 - 4.0),
                        x1=min(ctx.page_width - 8.0, sp.bbox.x1 + 4.0),
                        y1=min(ctx.page_height - 8.0, sp.bbox.y1 + 4.0),
                    )
                    break
            if anchor_box is None:
                if ctx.title_block_bounds is not None:
                    tb = ctx.title_block_bounds
                    anchor_box = BBox(
                        x0=max(20.0, tb.x0 - 45.0),
                        y0=max(20.0, tb.y0 + 18.0),
                        x1=max(32.0, tb.x0 - 15.0),
                        y1=max(32.0, tb.y0 + 34.0),
                    )
                else:
                    anchor_box = BBox(
                        x0=max(20.0, ctx.page_width * 0.72),
                        y0=max(20.0, ctx.page_height * 0.78),
                        x1=max(32.0, ctx.page_width * 0.78),
                        y1=max(32.0, ctx.page_height * 0.82),
                    )

            det_id = str(uuid.uuid4())[:8]
            detections.append(
                DetectionItem(
                    id=det_id,
                    type=DetectionType.SURFACE_TREATMENT,
                    subtype="natural_surface",
                    category="Surface Condition",
                    parameter="Surface Treatment",
                    specification=nat_spec,
                    checking_method=default_checking_method("natural_surface", DetectionType.SURFACE_TREATMENT),
                    page_number=ctx.page_number,
                    raw_text="Natural surface",
                    nominal=nat_spec,
                    tolerance="",
                    min_limit="",
                    max_limit="",
                    classification="Surface Condition",
                    zone=ctx.get_zone(anchor_box),
                    unit="",
                    bbox=anchor_box,
                    angle=0.0,
                    confidence=0.95,
                    status=DetectionStatus.AUTO_DETECTED,
                    source="auto_rule",
                    source_history=["auto_rule"],
                    notes="Auto-generated natural surface characteristic (no coating specified on drawing).",
                )
            )
            meta_updates["surface_treatment"] = nat_spec
            audits.append(
                CandidateAuditRecord(
                    id=det_id,
                    page_number=ctx.page_number,
                    raw_text="Natural surface",
                    normalized_value=nat_spec,
                    bbox=anchor_box,
                    angle=0.0,
                    source="auto_rule",
                    classification="Surface Condition",
                    outcome="accepted",
                    confidence=0.95,
                    reason="No surface treatment specified; created mandatory natural surface characteristic.",
                )
            )

    return detections, consumed, audits, meta_updates
