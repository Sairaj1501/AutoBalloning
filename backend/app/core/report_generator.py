from __future__ import annotations

from copy import copy
from pathlib import Path
import html
import re
from typing import Dict, List, Optional, Tuple

import openpyxl
from openpyxl.drawing.image import Image as XLImage
from openpyxl.styles import Font as XLFont, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image as RLImage, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..models import DetectionItem, DetectionType, PageInfo, PageType, ReportMetadata, ReportRow
from .dimension_detector import compute_min_max_limits
from .engineering_notes_detector import default_checking_method
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

ABB_LOGO_PNG = Path(__file__).resolve().parent.parent / "assets" / "abb-logo.png"
ABB_TEMPLATE_XLSX = Path(__file__).resolve().parent.parent / "assets" / "Inspection_Report_Template.xlsx"
ABB_RED_HEX = "#FF000F"
BALLOON_INDIGO_HEX = "#312E81"
ABB_CHARCOAL_HEX = "#1F2328"


def extract_drawing_metadata(
    spans: List[TextSpan],
    source_filename: str,
    pages: List[PageInfo],
    geom_contexts: Optional[Dict[int, PageGeometryContext]] = None,
) -> Dict[str, str]:
    """Extract Part Name, Drawing No., Revision, and Sheet No. from title block spans when present ('' when absent)."""
    drawing_no = ""
    revision = ""
    part_name = ""
    sheet_no = ""

    drawing_pages = [p for p in pages if p.page_type == PageType.PRODUCTION_DRAWING] or pages

    tb_spans: List[TextSpan] = []
    for sp in spans:
        ctx = geom_contexts.get(sp.page_number) if geom_contexts else None
        tb = ctx.title_block_bounds if ctx else None
        if tb and (tb.x0 - 8.0) <= sp.bbox.cx <= (tb.x1 + 8.0) and (tb.y0 - 8.0) <= sp.bbox.cy <= (tb.y1 + 8.0):
            tb_spans.append(sp)
    if not tb_spans:
        tb_spans = list(spans)

    for sp in tb_spans:
        m = re.search(r"\b(2RAA\d{4,}P\d{3,}[A-Z0-9-]*)\b", sp.text, re.IGNORECASE)
        if m:
            drawing_no = m.group(1).upper()
            break
    if not drawing_no:
        m = re.search(r"(2RAA\d{4,}P\d{3,})", source_filename, re.IGNORECASE)
        if m:
            drawing_no = m.group(1).upper()

    for sp in tb_spans:
        m = re.match(r"^\s*(\d{1,2}\s*/\s*\d{1,2})\s*$", sp.text)
        if m:
            sheet_no = m.group(1).replace(" ", "")
            break
    if not sheet_no and drawing_pages:
        sheet_no = f"1/{len(drawing_pages)}"

    rev_anchors = [s for s in tb_spans if "revision" in s.text.lower()]
    for anc in rev_anchors:
        for sp in tb_spans:
            t = sp.text.strip()
            if re.match(r"^[A-Z]$", t) and abs(sp.bbox.cx - anc.bbox.cx) < 28.0 and abs(sp.bbox.cy - anc.bbox.cy) < 40.0:
                revision = t
                break
        if revision:
            break
    if not revision:
        m = re.search(r"(?:2RAA\d+P\d+|APPROVED|SLDDRW)[_-]([A-F])(?:[_.\-]|$)", source_filename, re.IGNORECASE)
        if m:
            revision = m.group(1).upper()

    skip_labels = {
        "title", "subtitle", "revisions", "revision", "description", "material", "weight",
        "scale", "drawn", "checked", "approved", "date", "format", "language", "location",
        "responsible", "type", "name", "zone", "ec no.", "ecno.", "surface", "surface code",
        "surfacecode", "drawing no.", "drawing status", "rel. for production", "rel.for production",
        "derived from", "abb", "abb switzerland ltd", "group technology management",
        "group technology managemert", "no-ski", "en", "a2", "a3", "sheet", "document id", "documentid",
    }
    title_anchors = [s for s in tb_spans if s.text.strip().lower() in ("title", "subtitle")]
    part_candidates: List[str] = []
    for anc in title_anchors:
        for sp in tb_spans:
            t = sp.text.strip()
            tl = t.lower()
            if not t or tl in skip_labels or len(t) < 3:
                continue
            if re.match(r"^(?:2RAA|2RBA|\d{4}-\d{2}-\d{2}|[\d.,]+\s*(?:kg|g|mm|mm2|mm²)|\d+/\d+|1:\d+|[A-Z])$", t, re.I):
                continue
            if re.match(r"^(?:[A-Z]\.){1,2}\s*[A-Z][a-z]+$", t) or "steelsheet" in tl.replace(" ", ""):
                continue
            if abs(sp.bbox.cx - anc.bbox.cx) < 24.0 and abs(sp.bbox.cy - anc.bbox.cy) < 95.0 and t not in part_candidates:
                part_candidates.append(t)
    if part_candidates:
        part_name = " - ".join(part_candidates[:2])

    return {
        "part_name": part_name,
        "drawing_number": drawing_no,
        "revision": revision,
        "sheet_number": sheet_no,
    }


def init_report_metadata_from_drawing(
    drawing_meta: Dict[str, str],
    existing: Optional[ReportMetadata] = None,
) -> ReportMetadata:
    """Populate drawing-verified fields and default other unavailable header metadata fields to 'NA' (leaving supplier_name ready for entry)."""
    rm = existing.model_copy() if existing else ReportMetadata()
    if (not rm.drg_no or rm.drg_no == "NA") and drawing_meta.get("drawing_number"):
        rm.drg_no = drawing_meta["drawing_number"]
    if (not rm.rev_no or rm.rev_no == "NA") and drawing_meta.get("revision"):
        rm.rev_no = drawing_meta["revision"]
    if (not rm.description or rm.description == "NA") and drawing_meta.get("part_name"):
        rm.description = drawing_meta["part_name"]

    if not rm.drg_no:
        rm.drg_no = "NA"
    if not rm.rev_no:
        rm.rev_no = "NA"
    if not rm.description:
        rm.description = "NA"
    if not rm.po_no:
        rm.po_no = "NA"
    if not rm.po_date:
        rm.po_date = "NA"
    if not rm.inv_no:
        rm.inv_no = "NA"
    if not rm.inv_date:
        rm.inv_date = "NA"
    if not rm.inspection_plan:
        rm.inspection_plan = "NA"
    return rm


def _infer_parameter(d: DetectionItem) -> str:
    if d.parameter:
        return d.parameter
    if d.type == DetectionType.SURFACE_ROUGHNESS or d.subtype in ("roughness", "surface_finish"):
        return "Surface Roughness"
    if d.type == DetectionType.MATERIAL or d.subtype == "material":
        return "Material Specification"
    if d.type == DetectionType.SURFACE_CODE or d.subtype in ("surface_code", "natural_surface_code"):
        return "Surface Code"
    if d.type == DetectionType.SURFACE_TREATMENT or d.subtype in ("surface_treatment", "natural_surface"):
        return "Surface Treatment"
    if d.type == DetectionType.SPECIAL_NOTE or d.subtype == "note":
        return "Special Requirement"
    if d.type == DetectionType.GDT or d.subtype == "gdt":
        return "GD&T Tolerance"
    mapping = {
        "linear": "Linear Dimension",
        "diameter": "Diameter Dimension",
        "radius": "Radius Dimension",
        "angular": "Angular Dimension",
        "slot": "Slot Dimension",
        "chamfer": "Chamfer / Compound Dimension",
        "compound": "Chamfer / Compound Dimension",
        "thread": "Thread Dimension",
        "depth": "Depth / Hole Callout",
        "reference": "Reference Dimension",
    }
    return mapping.get((d.subtype or "").lower(), d.classification or "Dimension")


def _clean_blank(val: Optional[str]) -> str:
    if not val or val.strip() in ("Not specified", "Requires verification", "As specified in the source"):
        return ""
    return val.strip()


def infer_report_unit(
    det_type: DetectionType,
    subtype: str,
    specification: str,
    tolerance: str,
    raw_unit: str = "",
) -> str:
    """Return clean display unit ('mm' or 'degree') for dimensional/applicable rows."""
    sub = (subtype or "").lower()
    ru = (raw_unit or "").strip().lower()
    combined = f"{specification} {tolerance}"
    if det_type == DetectionType.DIMENSION:
        if sub == "thread" and "mm" not in tolerance.lower() and "°" not in combined:
            return ""
        if ru in ("deg", "degree", "degrees") or sub in ("angular", "compound") or "°" in combined or "º" in combined:
            return "degree"
        if ru == "mm" or "mm" in combined.lower() or sub in (
            "linear", "diameter", "radius", "slot", "chamfer", "depth", "reference"
        ):
            return "mm"
        return ""
    if det_type == DetectionType.GDT and "mm" in tolerance.lower():
        return "mm"
    return ""


def strip_unit_for_report(val: str, report_unit: str) -> str:
    """Remove redundant 'mm' / '°' / 'deg' markers when a dedicated Unit column carries them."""
    s = (val or "").strip()
    if not s or not report_unit:
        return s
    s = re.sub(r"\s*mm\b", "", s, flags=re.IGNORECASE)
    if report_unit == "degree":
        s = re.sub(r"(\d)\s*[°º](?!\s*\d)", r"\1", s)
        s = re.sub(r"\s*\bdeg(?:rees?)?\b", "", s, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", s).strip()


def _parse_bound_number(val_str: str) -> Optional[float]:
    """Parse scalar or degree-minute (e.g. 44°30') bound string to float."""
    s = re.sub(r"(\d),(\d)", r"\1.\2", (val_str or "").strip())
    s = s.replace("\u2212", "-").replace("\u2013", "-").replace("−", "-").replace("–", "-")
    if not s:
        return None
    m_dm = re.match(r"^([+-]?\d+)\s*[°º]\s*(\d+)\s*['′]$", s)
    if m_dm:
        d = int(m_dm.group(1))
        mins = int(m_dm.group(2))
        return d - mins / 60.0 if d < 0 else d + mins / 60.0
    m_num = re.search(r"([+-]?\d+(?:\.\d+)?)", s)
    return float(m_num.group(1)) if m_num else None


def evaluate_supplier_remark_for_row(row: ReportRow) -> None:
    """Auto-evaluate all entered actual readings (1..5) against Min/Max -> 'Okay' or 'Not Okay' in Supplier Remark."""
    if row.not_measurable:
        for k in ("actual_dim_1", "actual_dim_2", "actual_dim_3", "actual_dim_4", "actual_dim_5"):
            setattr(row, k, "")
        if (row.supplier_remark or "").strip().lower() in ("ok", "not ok", "okay", "not okay"):
            row.supplier_remark = ""
        return

    readings = [
        (getattr(row, f"actual_dim_{k}", "") or "").strip()
        for k in range(1, 6)
    ]
    non_empty = [v for v in readings if v]
    if not non_empty:
        if (row.supplier_remark or "").strip().lower() in ("ok", "not ok", "okay", "not okay"):
            row.supplier_remark = ""
        return

    min_s = (row.min_limit or "").strip()
    max_s = (row.max_limit or "").strip()
    if not min_s or not max_s:
        return

    # Support dual-axis Slot bounds ("5.7 x 23.7" .. "6.7 x 24.7") as well as single scalar bounds
    if "x" in min_s.lower() and "x" in max_s.lower():
        min_parts = re.split(r"\s*[x×]\s*", min_s, flags=re.IGNORECASE)
        max_parts = re.split(r"\s*[x×]\s*", max_s, flags=re.IGNORECASE)
        lo_nums = [_parse_bound_number(p) for p in min_parts]
        hi_nums = [_parse_bound_number(p) for p in max_parts]
        if len(lo_nums) >= 2 and len(hi_nums) >= 2 and all(x is not None for x in lo_nums[:2] + hi_nums[:2]):
            checked = 0
            for val_str in non_empty:
                val_parts = re.split(r"\s*[x×]\s*", val_str, flags=re.IGNORECASE)
                v_nums = [_parse_bound_number(p) for p in val_parts]
                if len(v_nums) >= 2 and v_nums[0] is not None and v_nums[1] is not None:
                    checked += 1
                    if not (
                        (lo_nums[0] - 1e-9) <= v_nums[0] <= (hi_nums[0] + 1e-9)
                        and (lo_nums[1] - 1e-9) <= v_nums[1] <= (hi_nums[1] + 1e-9)
                    ):
                        row.supplier_remark = "Not Okay"
                        return
                elif len(v_nums) == 1 and v_nums[0] is not None:
                    checked += 1
                    if not ((lo_nums[0] - 1e-9) <= v_nums[0] <= (hi_nums[0] + 1e-9)):
                        row.supplier_remark = "Not Okay"
                        return
            if checked > 0:
                row.supplier_remark = "Okay"
        return

    lo = _parse_bound_number(min_s)
    hi = _parse_bound_number(max_s)
    if lo is None or hi is None:
        return
    lo_b, hi_b = min(lo, hi), max(lo, hi)
    checked = 0
    for val_str in non_empty:
        val = _parse_bound_number(val_str)
        if val is None:
            continue
        checked += 1
        if not ((lo_b - 1e-9) <= val <= (hi_b + 1e-9)):
            row.supplier_remark = "Not Okay"
            return
    if checked > 0:
        row.supplier_remark = "Okay"


def build_report_rows(detections: List[DetectionItem]) -> List[ReportRow]:
    """Build exact 15-column ABB Inspection Report rows from numbered characteristics (1..N)."""
    rows: List[ReportRow] = []

    def sort_key(d: DetectionItem):
        try:
            return (0, int(d.balloon_no), d.id)
        except ValueError:
            return (1, 999999, d.id)

    for d in sorted(detections, key=sort_key):
        if not d.balloon_no:
            continue
        spec_raw = _clean_blank(d.specification) or _clean_blank(d.nominal) or d.raw_text.strip()
        tol_raw = _clean_blank(d.tolerance)
        min_raw = _clean_blank(d.min_limit)
        max_raw = _clean_blank(d.max_limit)
        if (not min_raw or not max_raw) and tol_raw and d.type == DetectionType.DIMENSION:
            c_min, c_max = compute_min_max_limits(spec_raw, tol_raw, d.subtype, d.unit)
            min_raw = min_raw or c_min
            max_raw = max_raw or c_max
        chk = _clean_blank(d.checking_method) or default_checking_method(d.subtype, d.type, tolerance=tol_raw)
        rep_unit = infer_report_unit(d.type, d.subtype, spec_raw, tol_raw, d.unit)
        rows.append(
            ReportRow(
                sr_no=d.balloon_no,
                parameter=_infer_parameter(d),
                specification=strip_unit_for_report(spec_raw, rep_unit),
                tolerance=strip_unit_for_report(tol_raw, rep_unit),
                min_limit=strip_unit_for_report(min_raw, rep_unit),
                max_limit=strip_unit_for_report(max_raw, rep_unit),
                unit=rep_unit,
                checking_method=chk,
                actual_dim_1="",
                actual_dim_2="",
                actual_dim_3="",
                actual_dim_4="",
                actual_dim_5="",
                supplier_remark="",
                abb_remark="",
                detection_id=d.id,
                zone=_clean_blank(d.zone),
                category=d.category,
                is_critical=d.is_critical,
            )
        )
    return rows


def _copy_cell_style(src_cell, dst_cell) -> None:
    if src_cell.has_style:
        dst_cell.font = copy(src_cell.font)
        dst_cell.fill = copy(src_cell.fill)
        dst_cell.border = copy(src_cell.border)
        dst_cell.alignment = copy(src_cell.alignment)
        dst_cell.number_format = src_cell.number_format


def generate_inspection_report_xlsx(
    output_xlsx_path: str,
    rows: List[ReportRow],
    report_meta: Optional[ReportMetadata] = None,
) -> None:
    """Populate exact ABB Inspection Report.xls template (15 cols with Tol/Min/Max + Unit) with logo, rows, and footer."""
    wb = openpyxl.load_workbook(str(ABB_TEMPLATE_XLSX))
    ws = wb.active
    meta = report_meta or ReportMetadata()

    def _map_old_col(c: int) -> int:
        return c if c <= 4 else c + 3

    # Snapshot rows 1..8 styles, row 9 data styles, footer rows 25..37 (values, styles, heights, merges), and col widths
    old_col_widths = {c: (ws.column_dimensions[get_column_letter(c)].width or 12.0) for c in range(1, 13)}
    top_styles = {
        (r, c): _copy_cell_style_dict(ws.cell(row=r, column=c))
        for r in range(1, 9)
        for c in range(1, 13)
    }
    row9_old_styles = [_copy_cell_style_dict(ws.cell(row=9, column=c)) for c in range(1, 13)]
    row9_styles = [
        row9_old_styles[0],
        row9_old_styles[1],
        row9_old_styles[2],
        row9_old_styles[3],
        row9_old_styles[3],
        row9_old_styles[3],
        row9_old_styles[3],
        *row9_old_styles[4:],
    ]
    row9_height = ws.row_dimensions[9].height or 22.05

    footer_snapshot = []
    for r_idx in range(25, 38):
        cells_snap = []
        for c_idx in range(1, 13):
            cell = ws.cell(row=r_idx, column=c_idx)
            cells_snap.append((c_idx, cell.value, _copy_cell_style_dict(cell)))
        footer_snapshot.append((r_idx, ws.row_dimensions[r_idx].height, cells_snap))

    footer_merges = []
    for mr in list(ws.merged_cells.ranges):
        if mr.min_row >= 25:
            c0_new = _map_old_col(mr.min_col)
            c1_new = 15 if mr.max_col == 12 else _map_old_col(mr.max_col)
            footer_merges.append((mr.min_row - 25, mr.max_row - 25, c0_new, c1_new))
        ws.unmerge_cells(str(mr))

    # Apply mapped column widths across A..O (15 columns)
    for old_c, w in old_col_widths.items():
        new_c = _map_old_col(old_c)
        if old_c == 4:
            ws.column_dimensions[get_column_letter(new_c)].width = 10.0
        elif 6 <= old_c <= 10:
            ws.column_dimensions[get_column_letter(new_c)].width = 15.5
        elif old_c == 11:
            ws.column_dimensions[get_column_letter(new_c)].width = 14.0
        else:
            ws.column_dimensions[get_column_letter(new_c)].width = w
    ws.column_dimensions["D"].width = 10.0
    ws.column_dimensions["E"].width = 9.0
    ws.column_dimensions["F"].width = 9.0
    ws.column_dimensions["G"].width = 7.5

    # Copy top 8 rows' styles into 15-column grid
    for r in range(1, 9):
        for new_c in range(1, 16):
            old_c = new_c if new_c <= 4 else (4 if new_c in (5, 6, 7) else new_c - 3)
            cell = ws.cell(row=r, column=new_c)
            _apply_style_dict(cell, top_styles[(r, old_c)])
            cell.value = None

    # 1. Populate Header cells & 2-row table headers (Tol | Min | Max under Tolerance, then Unit)
    ws["E1"].value = "INSPECTION REPORT"
    ws["A4"].value = f"Supplier Name :- {meta.supplier_name}" if meta.supplier_name else "Supplier Name :- "
    ws["I4"].value = f"P.O. No.:- {meta.po_no}" if meta.po_no else "P.O. No.:- "
    ws["M4"].value = f"Dt:- {meta.po_date}" if meta.po_date else "Dt:-"
    ws["A5"].value = f"Drg. No.:- {meta.drg_no}" if meta.drg_no else "Drg. No.:-"
    ws["E5"].value = f"REV. NO. {meta.rev_no}" if meta.rev_no else "REV. NO."
    ws["I5"].value = f"Inv. No.:- {meta.inv_no}" if meta.inv_no else "Inv. No.:- "
    ws["M5"].value = f"Dt:- {meta.inv_date}" if meta.inv_date else "Dt:-"
    ws["A6"].value = f"Description:- {meta.description}" if meta.description else "Description:-"
    ws["I6"].value = f"Inspection Plan:- {meta.inspection_plan}" if meta.inspection_plan else "Inspection Plan:-"

    ws["A7"].value = "SR. NO."
    ws["B7"].value = "Parameter"
    ws["C7"].value = "Specification"
    ws["D7"].value = "Tolerance"
    ws["D8"].value = "Tol"
    ws["E8"].value = "Min"
    ws["F8"].value = "Max"
    ws["G7"].value = "Unit"
    ws["H7"].value = "Checking Method"
    ws["I7"].value = "Actual Dimension"
    for idx_ad in range(5):
        ws.cell(row=8, column=9 + idx_ad).value = idx_ad + 1
    ws["N7"].value = "Supplier Remark"
    ws["O7"].value = "ABB Remark"

    for rng in (
        "A1:D3", "E1:O3",
        "A4:H4", "I4:L4", "M4:O4",
        "A5:D5", "E5:H5", "I5:L5", "M5:O5",
        "A6:H6", "I6:O6",
        "A7:A8", "B7:B8", "C7:C8",
        "D7:F7", "G7:G8", "H7:H8", "I7:M7",
        "N7:N8", "O7:O8",
    ):
        ws.merge_cells(rng)

    for hdr_c in range(4, 7):
        al = copy(ws.cell(row=8, column=hdr_c).alignment)
        al.horizontal = "center"
        al.vertical = "center"
        ws.cell(row=8, column=hdr_c).alignment = al
        ft = copy(ws.cell(row=7, column=4).font)
        ws.cell(row=8, column=hdr_c).font = ft

    # 2. Re-attach ABB corporate logo cleanly into A1:D3
    if ABB_LOGO_PNG.exists():
        img = XLImage(str(ABB_LOGO_PNG))
        img.height = 54
        img.width = int(round(54 * (88.2 / 35.0)))
        ws.add_image(img, "A1")

    # Clear rows 9..37+ before writing dynamic N rows + shifted footer
    total_data_slots = max(16, len(rows))
    clear_until = max(37, 9 + total_data_slots + 15)
    for r_idx in range(9, clear_until + 1):
        for c_idx in range(1, 16):
            c = ws.cell(row=r_idx, column=c_idx)
            c.value = None

    # 4. Write all characteristics into rows 9..(8 + total_data_slots)
    ok_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
    ng_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
    nm_fill = PatternFill(start_color="F1F5F9", end_color="F1F5F9", fill_type="solid")
    crit_fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")

    for idx in range(total_data_slots):
        r_num = 9 + idx
        row_obj = rows[idx] if idx < len(rows) else None
        vals = (
            [
                row_obj.sr_no,
                row_obj.parameter,
                row_obj.specification,
                row_obj.tolerance,
                row_obj.min_limit,
                row_obj.max_limit,
                row_obj.unit,
                row_obj.checking_method,
                "Not Measurable" if row_obj.not_measurable else row_obj.actual_dim_1,
                "" if row_obj.not_measurable else row_obj.actual_dim_2,
                "" if row_obj.not_measurable else row_obj.actual_dim_3,
                "" if row_obj.not_measurable else row_obj.actual_dim_4,
                "" if row_obj.not_measurable else row_obj.actual_dim_5,
                row_obj.supplier_remark,
                row_obj.abb_remark,
            ]
            if row_obj
            else [""] * 15
        )
        max_lines = 1
        for c_idx in range(1, 16):
            cell = ws.cell(row=r_num, column=c_idx)
            _apply_style_dict(cell, row9_styles[c_idx - 1])
            v = vals[c_idx - 1]
            cell.value = int(v) if (c_idx == 1 and v.isdigit()) else (v or None)
            if c_idx == 1 and row_obj:
                sr_font = copy(cell.font)
                sr_font.color = "FF000F" if row_obj.is_critical else "312E81"
                sr_font.bold = True
                cell.font = sr_font
                if row_obj.is_critical:
                    cell.fill = copy(crit_fill)
            al = copy(cell.alignment)
            al.wrap_text = True
            if c_idx == 7:
                al.horizontal = "center"
            if row_obj and row_obj.not_measurable and 9 <= c_idx <= 13:
                al.horizontal = "center"
                al.vertical = "center"
                cell.fill = copy(nm_fill)
                if c_idx == 9:
                    cell.font = XLFont(
                        name=cell.font.name,
                        size=cell.font.size,
                        italic=True,
                        bold=True,
                        color="475569",
                    )
            if row_obj and c_idx == 14:
                rem_low = (v or "").strip().lower()
                if rem_low in ("okay", "ok"):
                    al.horizontal = "center"
                    cell.fill = copy(ok_fill)
                    cell.font = XLFont(name=cell.font.name, size=cell.font.size, bold=True, color="15803D")
                elif rem_low in ("not okay", "not ok"):
                    al.horizontal = "center"
                    cell.fill = copy(ng_fill)
                    cell.font = XLFont(name=cell.font.name, size=cell.font.size, bold=True, color="DC2626")
            cell.alignment = al
            if v and c_idx in (2, 3, 4, 5, 6, 8):
                col_w = ws.column_dimensions[get_column_letter(c_idx)].width or 12
                lines = max(1, (len(str(v)) // max(8, int(col_w - 1))) + 1)
                if lines > max_lines:
                    max_lines = lines
        if row_obj and row_obj.not_measurable:
            ws.merge_cells(start_row=r_num, start_column=9, end_row=r_num, end_column=13)
        ws.row_dimensions[r_num].height = max(row9_height, 14.5 * max_lines + 4.0)

    # 5. Restore footer starting cleanly after data table
    footer_start = 9 + total_data_slots
    for offset, r_height, cells_snap in footer_snapshot:
        target_r = footer_start + (offset - 25)
        if r_height is not None:
            ws.row_dimensions[target_r].height = r_height
        for c_idx, val, st in cells_snap:
            new_c = _map_old_col(c_idx)
            cell = ws.cell(row=target_r, column=new_c)
            _apply_style_dict(cell, st)
            cell.value = val
            if c_idx == 4:
                for extra_c in (5, 6, 7):
                    ecell = ws.cell(row=target_r, column=extra_c)
                    _apply_style_dict(ecell, st)
                    ecell.value = None

    for off_r0, off_r1, c0, c1 in footer_merges:
        ws.merge_cells(
            start_row=footer_start + off_r0,
            start_column=c0,
            end_row=footer_start + off_r1,
            end_column=c1,
        )

    # Populate editable footer fields ONLY when user supplied values
    if meta.remarks:
        ws.cell(row=footer_start, column=1).value = f"Remarks :- {meta.remarks}"
    if meta.next_process:
        ws.cell(row=footer_start + 5, column=1).value = f"Next Process :- {meta.next_process}"
    if meta.conclusion:
        ws.cell(row=footer_start + 6, column=1).value = f"Conclusion:- {meta.conclusion}"
    if meta.vendor_representative:
        ws.cell(row=footer_start + 8, column=1).value = f"Vendor Representative :- {meta.vendor_representative}"
    if meta.abb_representative:
        ws.cell(row=footer_start + 8, column=11).value = f"ABB Representative :- {meta.abb_representative}"
    qty_vals = [meta.qty_offered, meta.qty_checked, meta.qty_accepted, meta.qty_rejected, meta.qty_rej]
    for q_off, qv in enumerate(qty_vals):
        if qv:
            ws.cell(row=footer_start + 8 + q_off, column=10).value = qv

    # 6. Configure multi-page print setup with repeated rows 1..8
    last_footer_row = footer_start + 12
    ws.print_area = f"A1:O{last_footer_row}"
    ws.print_title_rows = "1:8"
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0

    wb.save(output_xlsx_path)


def _copy_cell_style_dict(cell) -> dict:
    if not cell.has_style:
        return {}
    return {
        "font": copy(cell.font),
        "fill": copy(cell.fill),
        "border": copy(cell.border),
        "alignment": copy(cell.alignment),
        "number_format": cell.number_format,
    }


def _apply_style_dict(cell, d: dict) -> None:
    if not d:
        return
    cell.font = copy(d["font"])
    cell.fill = copy(d["fill"])
    cell.border = copy(d["border"])
    cell.alignment = copy(d["alignment"])
    cell.number_format = d["number_format"]


def generate_inspection_report_pdf(
    output_pdf_path: str,
    source_filename: str,
    rows: List[ReportRow],
    metadata: Optional[Dict[str, str]] = None,
    report_meta: Optional[ReportMetadata] = None,
    orientation: str = "portrait",
) -> None:
    """Generate paginated ReportLab PDF reproducing exact ABB Inspection Report.xls 12-column structure & footer."""
    rm = report_meta or init_report_metadata_from_drawing(metadata or {})
    is_landscape = (orientation or "portrait").strip().lower() == "landscape"

    doc = SimpleDocTemplate(
        output_pdf_path,
        pagesize=landscape(A4) if is_landscape else A4,
        leftMargin=(8 if is_landscape else 7) * mm,
        rightMargin=(8 if is_landscape else 7) * mm,
        topMargin=8 * mm,
        bottomMargin=8 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ABBTitleMain",
        parent=styles["Heading1"],
        fontName="Times-Bold",
        fontSize=15 if is_landscape else 13,
        leading=18 if is_landscape else 16,
        alignment=1,
        textColor=colors.black,
    )
    lbl_style = ParagraphStyle(
        "ABBFormLbl",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7.4 if is_landscape else 5.8,
        leading=9.2 if is_landscape else 7.2,
        textColor=colors.black,
    )
    lbl_center = ParagraphStyle(
        "ABBFormLblC",
        parent=lbl_style,
        alignment=1,
    )
    cell_style = ParagraphStyle(
        "ABBCellVal",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=7.3 if is_landscape else 6.0,
        leading=8.8 if is_landscape else 7.4,
        textColor=colors.HexColor("#111317"),
    )
    sr_style = ParagraphStyle(
        "ABBSrVal",
        parent=cell_style,
        fontName="Helvetica-Bold",
        alignment=1,
        textColor=colors.HexColor(BALLOON_INDIGO_HEX),
    )
    sr_critical_style = ParagraphStyle(
        "ABBSrCritVal",
        parent=sr_style,
        textColor=colors.HexColor(ABB_RED_HEX),
    )
    ok_style = ParagraphStyle(
        "ABBCellOk",
        parent=cell_style,
        fontName="Helvetica-Bold",
        alignment=1,
        textColor=colors.HexColor("#15803D"),
    )
    ng_style = ParagraphStyle(
        "ABBCellNg",
        parent=cell_style,
        fontName="Helvetica-Bold",
        alignment=1,
        textColor=colors.HexColor("#DC2626"),
    )
    nm_style = ParagraphStyle(
        "ABBCellNm",
        parent=cell_style,
        fontName="Helvetica-BoldOblique",
        alignment=1,
        textColor=colors.HexColor("#475569"),
    )

    elements = []

    # 15 cols: SR, Param, Spec, Tol, Min, Max, Unit, Check, Act 1..5, SuppRem, ABBRem
    if is_landscape:
        # Usable width = 281 mm (A4 landscape 297mm - 16mm margins)
        cw = [11 * mm, 26 * mm, 26 * mm, 18 * mm, 14 * mm, 14 * mm, 13 * mm, 26 * mm, 16 * mm, 16 * mm, 16 * mm, 16 * mm, 16 * mm, 27 * mm, 26 * mm]
        logo_h = 10.5 * mm
    else:
        # Usable width = 196 mm (A4 portrait 210mm - 14mm margins)
        cw = [9.5 * mm, 17.5 * mm, 19.5 * mm, 13.5 * mm, 11 * mm, 11 * mm, 9 * mm, 19.5 * mm, 10 * mm, 10 * mm, 10 * mm, 10 * mm, 10 * mm, 19.5 * mm, 16 * mm]
        logo_h = 8.5 * mm

    if ABB_LOGO_PNG.exists():
        logo_w = logo_h * (88.2 / 35.0)
        logo_cell = RLImage(str(ABB_LOGO_PNG), width=logo_w, height=logo_h)
    else:
        logo_cell = Paragraph("<font color='#FF000F'><b>ABB</b></font>", title_style)

    # Top template block (Header Box + Supplier/Drg/Desc metadata grid) matching A1:O6
    top_rows = [
        [logo_cell, "", "", "", Paragraph("<b>INSPECTION REPORT</b>", title_style), "", "", "", "", "", "", "", "", "", ""],
        [
            Paragraph(f"<b>Supplier Name :-</b> {html.escape(rm.supplier_name)}", lbl_style), "", "", "", "", "", "",
            Paragraph(f"<b>P.O. No.:-</b> {html.escape(rm.po_no)}", lbl_style), "", "", "", "",
            Paragraph(f"<b>Dt:-</b> {html.escape(rm.po_date)}", lbl_style), "", "",
        ],
        [
            Paragraph(f"<b>Drg. No.:-</b> {html.escape(rm.drg_no)}", lbl_style), "", "", "",
            Paragraph(f"<b>REV. NO.</b> {html.escape(rm.rev_no)}", lbl_style), "", "",
            Paragraph(f"<b>Inv. No.:-</b> {html.escape(rm.inv_no)}", lbl_style), "", "", "", "",
            Paragraph(f"<b>Dt:-</b> {html.escape(rm.inv_date)}", lbl_style), "", "",
        ],
        [
            Paragraph(f"<b>Description:-</b> {html.escape(rm.description)}", lbl_style), "", "", "", "", "", "",
            Paragraph(f"<b>Inspection Plan:-</b> {html.escape(rm.inspection_plan)}", lbl_style), "", "", "", "", "", "", "",
        ],
    ]
    top_tbl = Table(top_rows, colWidths=cw)
    top_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("SPAN", (0, 0), (3, 0)),
                ("SPAN", (4, 0), (14, 0)),
                ("SPAN", (0, 1), (6, 1)),
                ("SPAN", (7, 1), (11, 1)),
                ("SPAN", (12, 1), (14, 1)),
                ("SPAN", (0, 2), (3, 2)),
                ("SPAN", (4, 2), (6, 2)),
                ("SPAN", (7, 2), (11, 2)),
                ("SPAN", (12, 2), (14, 2)),
                ("SPAN", (0, 3), (6, 3)),
                ("SPAN", (7, 3), (14, 3)),
                ("ALIGN", (0, 0), (3, 0), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(top_tbl)

    # 15-column Main Inspection Table with 2-row repeating header (Tol / Min / Max inside Tolerance, then Unit)
    table_data = [
        [
            Paragraph("SR. NO.", lbl_center),
            Paragraph("Parameter", lbl_center),
            Paragraph("Specification", lbl_center),
            Paragraph("Tolerance", lbl_center),
            "", "",
            Paragraph("Unit", lbl_center),
            Paragraph("Checking Method", lbl_center),
            Paragraph("Actual Dimension", lbl_center),
            "", "", "", "",
            Paragraph("Supplier Remark", lbl_center),
            Paragraph("ABB Remark", lbl_center),
        ],
        [
            "", "", "",
            Paragraph("Tol", lbl_center),
            Paragraph("Min", lbl_center),
            Paragraph("Max", lbl_center),
            "", "",
            Paragraph("1", lbl_center),
            Paragraph("2", lbl_center),
            Paragraph("3", lbl_center),
            Paragraph("4", lbl_center),
            Paragraph("5", lbl_center),
            "", "",
        ],
    ]

    display_slots = max(16, len(rows))
    critical_row_styles = []
    for i in range(display_slots):
        if i < len(rows):
            r = rows[i]
            tbl_r = i + 2
            if r.is_critical:
                critical_row_styles.append(("BACKGROUND", (0, tbl_r), (0, tbl_r), colors.HexColor("#FEE2E2")))
            if r.not_measurable:
                critical_row_styles.append(("SPAN", (8, tbl_r), (12, tbl_r)))
                critical_row_styles.append(("BACKGROUND", (8, tbl_r), (12, tbl_r), colors.HexColor("#F1F5F9")))
                act_cells = [Paragraph("Not Measurable", nm_style), "", "", "", ""]
            else:
                act_cells = [
                    Paragraph(html.escape(r.actual_dim_1), cell_style),
                    Paragraph(html.escape(r.actual_dim_2), cell_style),
                    Paragraph(html.escape(r.actual_dim_3), cell_style),
                    Paragraph(html.escape(r.actual_dim_4), cell_style),
                    Paragraph(html.escape(r.actual_dim_5), cell_style),
                ]

            supp_txt = (r.supplier_remark or "").strip()
            supp_low = supp_txt.lower()
            if supp_low in ("okay", "ok"):
                supp_para = Paragraph(html.escape(supp_txt), ok_style)
                critical_row_styles.append(("BACKGROUND", (13, tbl_r), (13, tbl_r), colors.HexColor("#DCFCE7")))
            elif supp_low in ("not okay", "not ok"):
                supp_para = Paragraph(html.escape(supp_txt), ng_style)
                critical_row_styles.append(("BACKGROUND", (13, tbl_r), (13, tbl_r), colors.HexColor("#FEE2E2")))
            else:
                supp_para = Paragraph(html.escape(r.supplier_remark), cell_style)

            table_data.append(
                [
                    Paragraph(html.escape(r.sr_no), sr_critical_style if r.is_critical else sr_style),
                    Paragraph(html.escape(r.parameter), cell_style),
                    Paragraph(html.escape(r.specification), cell_style),
                    Paragraph(html.escape(r.tolerance), cell_style),
                    Paragraph(html.escape(r.min_limit), cell_style),
                    Paragraph(html.escape(r.max_limit), cell_style),
                    Paragraph(html.escape(r.unit), lbl_center if r.unit else cell_style),
                    Paragraph(html.escape(r.checking_method), cell_style),
                    *act_cells,
                    supp_para,
                    Paragraph(html.escape(r.abb_remark), cell_style),
                ]
            )
        else:
            table_data.append(["" for _ in range(15)])

    main_tbl = Table(table_data, colWidths=cw, repeatRows=2, splitByRow=1)
    main_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#F5F6F7")),
                ("SPAN", (3, 0), (5, 0)),
                ("SPAN", (8, 0), (12, 0)),
                ("LINEBELOW", (0, 1), (-1, 1), 1.1, colors.black),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 3.5 if is_landscape else 1.5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3.5 if is_landscape else 1.5),
                *critical_row_styles,
            ]
        )
    )
    elements.append(main_tbl)

    # Exact Footer Section matching rows 25..37 of Inspection Report.xls
    footer_rows = [
        [Paragraph(f"<b>Remarks :-</b> {html.escape(rm.remarks)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Visual :-</b> Acceptable / Non Acceptable. {html.escape(rm.visual_status)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Submission Of Raw Material T.C (S) :</b> Yes / No / Ref. No. {html.escape(rm.raw_material_tc)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Report On Mech. Test / Electrical Test / Functional Test . As Per the drg. :-</b> Yes / No / N.A. / Ref. No:- {html.escape(rm.mech_elec_func_test)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Any Other Supporting Documents :-</b> Yes / No / N.A. / Ref . No. {html.escape(rm.other_supporting_docs)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Next Process :-</b> {html.escape(rm.next_process)}", lbl_style)] + [""] * 14,
        [Paragraph(f"<b>Conclusion:-</b> {html.escape(rm.conclusion)}", lbl_style)] + [""] * 14,
        [
            Paragraph(f"<b>Vendor Representative :-</b> {html.escape(rm.vendor_representative)}", lbl_style), "", "", "", "", "", "",
            Paragraph("<b>Qty. Offered (Lot Size)</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_offered), cell_style),
            Paragraph(f"<b>ABB Representative :-</b> {html.escape(rm.abb_representative)}", lbl_style), "", "", "", "",
        ],
        [
            "", "", "", "", "", "", "",
            Paragraph("<b>Qty Checked as per sampling/I.P. No</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_checked), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "", "",
            Paragraph("<b>Qty. Accepted</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_accepted), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "", "",
            Paragraph("<b>Qty. Rejected</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_rejected), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "", "",
            Paragraph("<b>Qty. Rej.:-</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_rej), cell_style),
            "", "", "", "", "",
        ],
    ]
    footer_tbl = Table(footer_rows, colWidths=cw)
    footer_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.55, colors.black),
                *[("SPAN", (0, r), (14, r)) for r in range(7)],
                ("SPAN", (0, 7), (6, 11)),
                ("SPAN", (10, 7), (14, 11)),
                *[("SPAN", (7, r), (8, r)) for r in range(7, 12)],
                ("VALIGN", (0, 0), (-1, 6), "MIDDLE"),
                ("VALIGN", (0, 7), (-1, 11), "TOP"),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(Spacer(1, 0.2 * mm))
    elements.append(footer_tbl)
    doc.build(elements)
