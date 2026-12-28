from __future__ import annotations

from copy import copy
from pathlib import Path
import html
import re
from typing import Dict, List, Optional

import openpyxl
from openpyxl.drawing.image import Image as XLImage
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
BALLOON_ORANGE_HEX = "#EA580C"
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
    """Populate only drawing-verified fields; leave unavailable Supplier/PO/Invoice/Footer fields blank."""
    rm = existing.model_copy() if existing else ReportMetadata()
    if not rm.drg_no and drawing_meta.get("drawing_number"):
        rm.drg_no = drawing_meta["drawing_number"]
    if not rm.rev_no and drawing_meta.get("revision"):
        rm.rev_no = drawing_meta["revision"]
    if not rm.description and drawing_meta.get("part_name"):
        rm.description = drawing_meta["part_name"]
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


def build_report_rows(detections: List[DetectionItem]) -> List[ReportRow]:
    """Build exact 12-column ABB Inspection Report rows from numbered characteristics (1..N)."""
    rows: List[ReportRow] = []

    def sort_key(d: DetectionItem):
        try:
            return (0, int(d.balloon_no), d.id)
        except ValueError:
            return (1, 999999, d.id)

    for d in sorted(detections, key=sort_key):
        if not d.balloon_no:
            continue
        spec = _clean_blank(d.specification) or _clean_blank(d.nominal) or d.raw_text.strip()
        tol = _clean_blank(d.tolerance)
        min_lim = _clean_blank(d.min_limit)
        max_lim = _clean_blank(d.max_limit)
        if (not min_lim or not max_lim) and tol and d.type == DetectionType.DIMENSION:
            c_min, c_max = compute_min_max_limits(spec, tol, d.subtype, d.unit)
            min_lim = min_lim or c_min
            max_lim = max_lim or c_max
        chk = _clean_blank(d.checking_method) or default_checking_method(d.subtype, d.type, tolerance=tol)
        rows.append(
            ReportRow(
                sr_no=d.balloon_no,
                parameter=_infer_parameter(d),
                specification=spec,
                tolerance=tol,
                min_limit=min_lim,
                max_limit=max_lim,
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
    """Populate exact ABB Inspection Report.xls template (expanded to 14 cols with Tol/Min/Max) with logo, rows, and footer."""
    wb = openpyxl.load_workbook(str(ABB_TEMPLATE_XLSX))
    ws = wb.active
    meta = report_meta or ReportMetadata()

    def _map_old_col(c: int) -> int:
        return c if c <= 4 else c + 2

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
            c1_new = 14 if mr.max_col == 12 else _map_old_col(mr.max_col)
            footer_merges.append((mr.min_row - 25, mr.max_row - 25, c0_new, c1_new))
        ws.unmerge_cells(str(mr))

    # Apply mapped column widths across A..N (14 columns)
    for old_c, w in old_col_widths.items():
        new_c = _map_old_col(old_c)
        ws.column_dimensions[get_column_letter(new_c)].width = 10.5 if old_c == 4 else w
    ws.column_dimensions["D"].width = 10.5
    ws.column_dimensions["E"].width = 10.5
    ws.column_dimensions["F"].width = 10.5

    # Copy top 8 rows' styles into 14-column grid
    for r in range(1, 9):
        for new_c in range(1, 15):
            old_c = new_c if new_c <= 4 else (4 if new_c in (5, 6) else new_c - 2)
            cell = ws.cell(row=r, column=new_c)
            _apply_style_dict(cell, top_styles[(r, old_c)])
            cell.value = None

    # 1. Populate Header cells & 2-row table headers (Tol | Min | Max under Tolerance)
    ws["E1"].value = "INSPECTION REPORT"
    ws["A4"].value = f"Supplier Name :- {meta.supplier_name}" if meta.supplier_name else "Supplier Name :- "
    ws["H4"].value = f"P.O. No.:- {meta.po_no}" if meta.po_no else "P.O. No.:- "
    ws["L4"].value = f"Dt:- {meta.po_date}" if meta.po_date else "Dt:-"
    ws["A5"].value = f"Drg. No.:- {meta.drg_no}" if meta.drg_no else "Drg. No.:-"
    ws["E5"].value = f"REV. NO. {meta.rev_no}" if meta.rev_no else "REV. NO."
    ws["H5"].value = f"Inv. No.:- {meta.inv_no}" if meta.inv_no else "Inv. No.:- "
    ws["L5"].value = f"Dt:- {meta.inv_date}" if meta.inv_date else "Dt:-"
    ws["A6"].value = f"Description:- {meta.description}" if meta.description else "Description:-"
    ws["H6"].value = f"Inspection Plan:- {meta.inspection_plan}" if meta.inspection_plan else "Inspection Plan:-"

    ws["A7"].value = "SR. NO."
    ws["B7"].value = "Parameter"
    ws["C7"].value = "Specification"
    ws["D7"].value = "Tolerance"
    ws["D8"].value = "Tol"
    ws["E8"].value = "Min"
    ws["F8"].value = "Max"
    ws["G7"].value = "Checking Method"
    ws["H7"].value = "Actual Dimension"
    for idx_ad in range(5):
        ws.cell(row=8, column=8 + idx_ad).value = idx_ad + 1
    ws["M7"].value = "Supplier Remark"
    ws["N7"].value = "ABB Remark"

    for rng in (
        "A1:D3", "E1:N3",
        "A4:G4", "H4:K4", "L4:N4",
        "A5:D5", "E5:G5", "H5:K5", "L5:N5",
        "A6:G6", "H6:N6",
        "A7:A8", "B7:B8", "C7:C8",
        "D7:F7", "G7:G8", "H7:L7",
        "M7:M8", "N7:N8",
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
        for c_idx in range(1, 15):
            c = ws.cell(row=r_idx, column=c_idx)
            c.value = None

    # 4. Write all characteristics into rows 9..(8 + total_data_slots)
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
                row_obj.checking_method,
                row_obj.actual_dim_1,
                row_obj.actual_dim_2,
                row_obj.actual_dim_3,
                row_obj.actual_dim_4,
                row_obj.actual_dim_5,
                row_obj.supplier_remark,
                row_obj.abb_remark,
            ]
            if row_obj
            else [""] * 14
        )
        max_lines = 1
        for c_idx in range(1, 15):
            cell = ws.cell(row=r_num, column=c_idx)
            _apply_style_dict(cell, row9_styles[c_idx - 1])
            v = vals[c_idx - 1]
            cell.value = int(v) if (c_idx == 1 and v.isdigit()) else (v or None)
            if c_idx == 1 and row_obj:
                sr_font = copy(cell.font)
                sr_font.color = "FF000F" if row_obj.is_critical else "EA580C"
                sr_font.bold = True
                cell.font = sr_font
                if row_obj.is_critical:
                    from openpyxl.styles import PatternFill
                    cell.fill = PatternFill(start_color="FEE2E2", end_color="FEE2E2", fill_type="solid")
            al = copy(cell.alignment)
            al.wrap_text = True
            cell.alignment = al
            if v and c_idx in (2, 3, 4, 5, 6, 7):
                col_w = ws.column_dimensions[get_column_letter(c_idx)].width or 12
                lines = max(1, (len(str(v)) // max(8, int(col_w - 1))) + 1)
                if lines > max_lines:
                    max_lines = lines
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
                for extra_c in (5, 6):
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
        ws.cell(row=footer_start + 8, column=10).value = f"ABB Representative :- {meta.abb_representative}"
    qty_vals = [meta.qty_offered, meta.qty_checked, meta.qty_accepted, meta.qty_rejected, meta.qty_rej]
    for q_off, qv in enumerate(qty_vals):
        if qv:
            ws.cell(row=footer_start + 8 + q_off, column=9).value = qv

    # 6. Configure multi-page print setup with repeated rows 1..8
    last_footer_row = footer_start + 12
    ws.print_area = f"A1:N{last_footer_row}"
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
        fontSize=7.4 if is_landscape else 6.0,
        leading=9.2 if is_landscape else 7.4,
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
        textColor=colors.HexColor(BALLOON_ORANGE_HEX),
    )
    sr_critical_style = ParagraphStyle(
        "ABBSrCritVal",
        parent=sr_style,
        textColor=colors.HexColor(ABB_RED_HEX),
    )

    elements = []

    # 14 cols: SR, Param, Spec, Tol, Min, Max, Check, Act 1..5, SuppRem, ABBRem
    if is_landscape:
        # Usable width = 281 mm (A4 landscape 297mm - 16mm margins)
        cw = [12 * mm, 29 * mm, 32 * mm, 20 * mm, 18 * mm, 18 * mm, 30 * mm, 12 * mm, 12 * mm, 12 * mm, 12 * mm, 12 * mm, 31 * mm, 31 * mm]
        logo_h = 10.5 * mm
    else:
        # Usable width = 196 mm (A4 portrait 210mm - 14mm margins)
        cw = [10 * mm, 20 * mm, 23 * mm, 15 * mm, 14 * mm, 14 * mm, 22 * mm, 8 * mm, 8 * mm, 8 * mm, 8 * mm, 8 * mm, 20 * mm, 18 * mm]
        logo_h = 8.5 * mm

    if ABB_LOGO_PNG.exists():
        logo_w = logo_h * (88.2 / 35.0)
        logo_cell = RLImage(str(ABB_LOGO_PNG), width=logo_w, height=logo_h)
    else:
        logo_cell = Paragraph("<font color='#FF000F'><b>ABB</b></font>", title_style)

    # Top template block (Header Box + Supplier/Drg/Desc metadata grid) matching A1:N6
    top_rows = [
        [logo_cell, "", "", "", Paragraph("<b>INSPECTION REPORT</b>", title_style), "", "", "", "", "", "", "", "", ""],
        [
            Paragraph(f"<b>Supplier Name :-</b> {html.escape(rm.supplier_name)}", lbl_style), "", "", "", "", "", "",
            Paragraph(f"<b>P.O. No.:-</b> {html.escape(rm.po_no)}", lbl_style), "", "", "",
            Paragraph(f"<b>Dt:-</b> {html.escape(rm.po_date)}", lbl_style), "", "",
        ],
        [
            Paragraph(f"<b>Drg. No.:-</b> {html.escape(rm.drg_no)}", lbl_style), "", "", "",
            Paragraph(f"<b>REV. NO.</b> {html.escape(rm.rev_no)}", lbl_style), "", "",
            Paragraph(f"<b>Inv. No.:-</b> {html.escape(rm.inv_no)}", lbl_style), "", "", "",
            Paragraph(f"<b>Dt:-</b> {html.escape(rm.inv_date)}", lbl_style), "", "",
        ],
        [
            Paragraph(f"<b>Description:-</b> {html.escape(rm.description)}", lbl_style), "", "", "", "", "", "",
            Paragraph(f"<b>Inspection Plan:-</b> {html.escape(rm.inspection_plan)}", lbl_style), "", "", "", "", "", "",
        ],
    ]
    top_tbl = Table(top_rows, colWidths=cw)
    top_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("SPAN", (0, 0), (3, 0)),
                ("SPAN", (4, 0), (13, 0)),
                ("SPAN", (0, 1), (6, 1)),
                ("SPAN", (7, 1), (10, 1)),
                ("SPAN", (11, 1), (13, 1)),
                ("SPAN", (0, 2), (3, 2)),
                ("SPAN", (4, 2), (6, 2)),
                ("SPAN", (7, 2), (10, 2)),
                ("SPAN", (11, 2), (13, 2)),
                ("SPAN", (0, 3), (6, 3)),
                ("SPAN", (7, 3), (13, 3)),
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

    # 14-column Main Inspection Table with 2-row repeating header (Tol / Min / Max inside Tolerance)
    table_data = [
        [
            Paragraph("SR. NO.", lbl_center),
            Paragraph("Parameter", lbl_center),
            Paragraph("Specification", lbl_center),
            Paragraph("Tolerance", lbl_center),
            "", "",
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
            "",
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
            if r.is_critical:
                critical_row_styles.append(("BACKGROUND", (0, i + 2), (0, i + 2), colors.HexColor("#FEE2E2")))
            table_data.append(
                [
                    Paragraph(html.escape(r.sr_no), sr_critical_style if r.is_critical else sr_style),
                    Paragraph(html.escape(r.parameter), cell_style),
                    Paragraph(html.escape(r.specification), cell_style),
                    Paragraph(html.escape(r.tolerance), cell_style),
                    Paragraph(html.escape(r.min_limit), cell_style),
                    Paragraph(html.escape(r.max_limit), cell_style),
                    Paragraph(html.escape(r.checking_method), cell_style),
                    Paragraph(html.escape(r.actual_dim_1), cell_style),
                    Paragraph(html.escape(r.actual_dim_2), cell_style),
                    Paragraph(html.escape(r.actual_dim_3), cell_style),
                    Paragraph(html.escape(r.actual_dim_4), cell_style),
                    Paragraph(html.escape(r.actual_dim_5), cell_style),
                    Paragraph(html.escape(r.supplier_remark), cell_style),
                    Paragraph(html.escape(r.abb_remark), cell_style),
                ]
            )
        else:
            table_data.append(["" for _ in range(14)])

    main_tbl = Table(table_data, colWidths=cw, repeatRows=2, splitByRow=1)
    main_tbl.setStyle(
        TableStyle(
            [
                ("BOX", (0, 0), (-1, -1), 0.9, colors.black),
                ("INNERGRID", (0, 0), (-1, -1), 0.55, colors.black),
                ("BACKGROUND", (0, 0), (-1, 1), colors.HexColor("#F5F6F7")),
                ("SPAN", (3, 0), (5, 0)),
                ("SPAN", (7, 0), (11, 0)),
                ("LINEBELOW", (0, 1), (-1, 1), 1.1, colors.black),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 3.5 if is_landscape else 1.8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 3.5 if is_landscape else 1.8),
                *critical_row_styles,
            ]
        )
    )
    elements.append(main_tbl)

    # Exact Footer Section matching rows 25..37 of Inspection Report.xls
    footer_rows = [
        [Paragraph(f"<b>Remarks :-</b> {html.escape(rm.remarks)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Visual :-</b> Acceptable / Non Acceptable. {html.escape(rm.visual_status)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Submission Of Raw Material T.C (S) :</b> Yes / No / Ref. No. {html.escape(rm.raw_material_tc)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Report On Mech. Test / Electrical Test / Functional Test . As Per the drg. :-</b> Yes / No / N.A. / Ref. No:- {html.escape(rm.mech_elec_func_test)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Any Other Supporting Documents :-</b> Yes / No / N.A. / Ref . No. {html.escape(rm.other_supporting_docs)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Next Process :-</b> {html.escape(rm.next_process)}", lbl_style)] + [""] * 13,
        [Paragraph(f"<b>Conclusion:-</b> {html.escape(rm.conclusion)}", lbl_style)] + [""] * 13,
        [
            Paragraph(f"<b>Vendor Representative :-</b> {html.escape(rm.vendor_representative)}", lbl_style), "", "", "", "", "",
            Paragraph("<b>Qty. Offered (Lot Size)</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_offered), cell_style),
            Paragraph(f"<b>ABB Representative :-</b> {html.escape(rm.abb_representative)}", lbl_style), "", "", "", "",
        ],
        [
            "", "", "", "", "", "",
            Paragraph("<b>Qty Checked as per sampling/I.P. No</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_checked), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "",
            Paragraph("<b>Qty. Accepted</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_accepted), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "",
            Paragraph("<b>Qty. Rejected</b>", lbl_style), "",
            Paragraph(html.escape(rm.qty_rejected), cell_style),
            "", "", "", "", "",
        ],
        [
            "", "", "", "", "", "",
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
                *[("SPAN", (0, r), (13, r)) for r in range(7)],
                ("SPAN", (0, 7), (5, 11)),
                ("SPAN", (9, 7), (13, 11)),
                *[("SPAN", (6, r), (7, r)) for r in range(7, 12)],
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
