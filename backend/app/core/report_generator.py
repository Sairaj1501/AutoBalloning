from __future__ import annotations

from datetime import datetime
import html
from pathlib import Path
import re
from typing import Dict, List, Optional
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..models import DetectionItem, DetectionType, PageInfo, PageType, ReportRow
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

ABB_LOGO_PNG = Path(__file__).resolve().parent.parent / "assets" / "abb-logo.png"
ABB_RED_HEX = "#FF000F"
ABB_CHARCOAL_HEX = "#1F2328"


def extract_drawing_metadata(
    spans: List[TextSpan],
    source_filename: str,
    pages: List[PageInfo],
    geom_contexts: Optional[Dict[int, PageGeometryContext]] = None,
) -> Dict[str, str]:
    """Extract Part Name, Drawing No., Revision, and Sheet No. from title block spans when present."""
    drawing_no = "Not specified"
    revision = "Not specified"
    part_name = "Not specified"
    sheet_no = "Not specified"

    drawing_pages = [p for p in pages if p.page_type == PageType.PRODUCTION_DRAWING] or pages

    tb_spans: List[TextSpan] = []
    for sp in spans:
        ctx = geom_contexts.get(sp.page_number) if geom_contexts else None
        tb = ctx.title_block_bounds if ctx else None
        if tb and (tb.x0 - 8.0) <= sp.bbox.cx <= (tb.x1 + 8.0) and (tb.y0 - 8.0) <= sp.bbox.cy <= (tb.y1 + 8.0):
            tb_spans.append(sp)
    if not tb_spans:
        tb_spans = list(spans)

    # 1. Drawing Number (e.g. 2RAA018496P0001)
    for sp in tb_spans:
        m = re.search(r"\b(2RAA\d{4,}P\d{3,}[A-Z0-9-]*)\b", sp.text, re.IGNORECASE)
        if m:
            drawing_no = m.group(1).upper()
            break
    if drawing_no == "Not specified":
        m = re.search(r"(2RAA\d{4,}P\d{3,})", source_filename, re.IGNORECASE)
        if m:
            drawing_no = m.group(1).upper()

    # 2. Sheet Number (e.g. 1/1)
    for sp in tb_spans:
        m = re.match(r"^\s*(\d{1,2}\s*/\s*\d{1,2})\s*$", sp.text)
        if m:
            sheet_no = m.group(1).replace(" ", "")
            break
    if sheet_no == "Not specified" and drawing_pages:
        sheet_no = f"1/{len(drawing_pages)}"

    # 3. Revision (near 'Revision' header or filename suffix _C / _B / _A)
    rev_anchors = [s for s in tb_spans if "revision" in s.text.lower()]
    for anc in rev_anchors:
        for sp in tb_spans:
            t = sp.text.strip()
            if re.match(r"^[A-Z]$", t) and abs(sp.bbox.cx - anc.bbox.cx) < 28.0 and abs(sp.bbox.cy - anc.bbox.cy) < 40.0:
                revision = t
                break
        if revision != "Not specified":
            break
    if revision == "Not specified":
        m = re.search(r"(?:2RAA\d+P\d+|APPROVED|SLDDRW)[_-]([A-F])(?:[_.\-]|$)", source_filename, re.IGNORECASE)
        if m:
            revision = m.group(1).upper()

    # 4. Part Name (title-block span adjacent to 'Title' label)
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
            if re.match(r"^(?:2RAA|\d{4}-\d{2}-\d{2}|[\d.,]+\s*(?:kg|g|mm|mm2|mm²)|\d+/\d+|1:\d+|[A-Z])$", t, re.I):
                continue
            if abs(sp.bbox.cx - anc.bbox.cx) < 34.0 and abs(sp.bbox.cy - anc.bbox.cy) < 110.0 and t not in part_candidates:
                part_candidates.append(t)
    if part_candidates:
        part_name = " — ".join(part_candidates[:2])

    return {
        "part_name": part_name,
        "drawing_number": drawing_no,
        "revision": revision,
        "sheet_number": sheet_no,
    }


def build_report_rows(detections: List[DetectionItem]) -> List[ReportRow]:
    """Build exact 8-column inspection report rows from numbered detections."""
    rows: List[ReportRow] = []

    def sort_key(d: DetectionItem):
        if d.type == DetectionType.DIMENSION:
            try:
                return (0, int(d.balloon_no), d.balloon_no)
            except ValueError:
                return (0, 99999, d.balloon_no)
        else:
            try:
                return (1, int(d.balloon_no.lstrip("T")), d.balloon_no)
            except ValueError:
                return (1, 99999, d.balloon_no)

    for d in sorted(detections, key=sort_key):
        if not d.balloon_no:
            continue
        rows.append(
            ReportRow(
                balloon_no=d.balloon_no,
                type=d.type.value,
                zone=d.zone or "Not specified",
                nominal=d.nominal or "Not specified",
                tolerance=d.tolerance or "Not specified",
                min_limit=d.min_limit or "Not specified",
                max_limit=d.max_limit or "Not specified",
                classification=d.classification or "Not specified",
            )
        )
    return rows


def generate_inspection_report_pdf(
    output_pdf_path: str,
    source_filename: str,
    rows: List[ReportRow],
    metadata: Optional[Dict[str, str]] = None,
) -> None:
    """Generate the cleanly paginated ABB-branded 8-column Dimension & Tolerance Inspection Report PDF."""
    doc = SimpleDocTemplate(
        output_pdf_path,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=9 * mm,
        bottomMargin=9 * mm,
    )

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ABBTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=13.5,
        leading=16,
        textColor=colors.HexColor(ABB_CHARCOAL_HEX),
        spaceAfter=1,
    )
    subtitle_style = ParagraphStyle(
        "ABBSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.0,
        leading=10,
        textColor=colors.HexColor("#59606A"),
    )
    meta_right_style = ParagraphStyle(
        "ABBMetaRight",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.0,
        leading=10,
        alignment=2,
        textColor=colors.HexColor("#59606A"),
    )
    kv_label_style = ParagraphStyle(
        "ABBKVLabel",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=7.2,
        leading=8.5,
        textColor=colors.HexColor("#59606A"),
    )
    kv_val_style = ParagraphStyle(
        "ABBKVVal",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.2,
        leading=9.8,
        textColor=colors.HexColor(ABB_CHARCOAL_HEX),
    )
    cell_style = ParagraphStyle(
        "ABBCell",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=7.8,
        leading=9.0,
        textColor=colors.HexColor("#111317"),
    )
    dim_id_style = ParagraphStyle(
        "ABBDimID",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor(ABB_RED_HEX),
    )
    tol_id_style = ParagraphStyle(
        "ABBTolID",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor(ABB_CHARCOAL_HEX),
    )
    header_cell_style = ParagraphStyle(
        "ABBHeaderCell",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8.0,
        leading=9.2,
        textColor=colors.white,
    )

    elements = []

    if ABB_LOGO_PNG.exists():
        # Preserve official ABB SVG/PNG aspect ratio 88.2 : 35
        logo_h = 8.5 * mm
        logo_w = logo_h * (88.2 / 35.0)
        logo_cell = Image(str(ABB_LOGO_PNG), width=logo_w, height=logo_h)
    else:
        logo_cell = Paragraph("<font color='#FF000F'><b>ABB</b></font>", title_style)

    banner_data = [
        [
            logo_cell,
            [
                Paragraph("Dimension &amp; Tolerance Inspection Report", title_style),
                Paragraph(
                    f"Quality Assurance Engineering Record &nbsp;|&nbsp; Source: {html.escape(source_filename)}",
                    subtitle_style,
                ),
            ],
            Paragraph(
                f"<b>Generated:</b> {datetime.now().strftime('%Y-%m-%d %H:%M')}<br/>"
                f"<b>Standard:</b> ABB QA 8-Column Format",
                meta_right_style,
            ),
        ]
    ]
    banner = Table(banner_data, colWidths=[26 * mm, 177 * mm, 70 * mm])
    banner.setStyle(
        TableStyle(
            [
                ("LINEBELOW", (0, 0), (-1, 0), 2.2, colors.HexColor(ABB_RED_HEX)),
                ("VALIGN", (0, 0), (-1, 0), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, 0), 0),
                ("RIGHTPADDING", (0, 0), (-1, 0), 0),
                ("TOPPADDING", (0, 0), (-1, 0), 0),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 5),
            ]
        )
    )
    elements.append(banner)
    elements.append(Spacer(1, 2.0 * mm))

    meta = metadata or {}
    part_name = html.escape(meta.get("part_name", "Not specified"))
    drawing_no = html.escape(meta.get("drawing_number", "Not specified"))
    revision = html.escape(meta.get("revision", "Not specified"))
    sheet_no = html.escape(meta.get("sheet_number", "Not specified"))
    dim_count = sum(1 for r in rows if r.type == "Dim")
    tol_count = sum(1 for r in rows if r.type == "Tol")

    meta_grid_data = [
        [
            [Paragraph("PART NAME", kv_label_style), Paragraph(part_name, kv_val_style)],
            [Paragraph("DRAWING NUMBER", kv_label_style), Paragraph(drawing_no, kv_val_style)],
            [Paragraph("REVISION", kv_label_style), Paragraph(revision, kv_val_style)],
            [Paragraph("SHEET NO.", kv_label_style), Paragraph(sheet_no, kv_val_style)],
            [Paragraph("DIMENSIONS", kv_label_style), Paragraph(f"<font color='#FF000F'><b>{dim_count}</b></font>", kv_val_style)],
            [Paragraph("TOLERANCES / GD&amp;T", kv_label_style), Paragraph(f"<b>{tol_count}</b>", kv_val_style)],
        ]
    ]
    meta_grid = Table(meta_grid_data, colWidths=[85 * mm, 52 * mm, 28 * mm, 28 * mm, 38 * mm, 42 * mm])
    meta_grid.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F6F7F8")),
                ("BOX", (0, 0), (-1, -1), 0.6, colors.HexColor("#D6D9DF")),
                ("INNERGRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#E2E4E8")),
                ("LINEABOVE", (0, 0), (-1, 0), 1.5, colors.HexColor(ABB_CHARCOAL_HEX)),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(meta_grid)
    elements.append(Spacer(1, 2.5 * mm))

    # Exact 8 columns required (NO Characteristic Description)
    headers = [
        "Balloon No.",
        "Type",
        "Zone",
        "Nominal",
        "Tolerance",
        "Min Limit",
        "Max Limit",
        "Classification",
    ]
    table_data = [[Paragraph(h, header_cell_style) for h in headers]]

    for r in rows:
        id_style = tol_id_style if r.type == "Tol" else dim_id_style
        table_data.append(
            [
                Paragraph(html.escape(r.balloon_no), id_style),
                Paragraph(html.escape(r.type), cell_style),
                Paragraph(html.escape(r.zone), cell_style),
                Paragraph(html.escape(r.nominal), cell_style),
                Paragraph(html.escape(r.tolerance), cell_style),
                Paragraph(html.escape(r.min_limit), cell_style),
                Paragraph(html.escape(r.max_limit), cell_style),
                Paragraph(html.escape(r.classification), cell_style),
            ]
        )

    if len(table_data) == 1:
        table_data.append([Paragraph("—", cell_style) for _ in headers])

    col_widths = [21 * mm, 15 * mm, 17 * mm, 48 * mm, 52 * mm, 35 * mm, 35 * mm, 50 * mm]
    tbl = Table(table_data, colWidths=col_widths, repeatRows=1, splitByRow=1)
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(ABB_CHARCOAL_HEX)),
                ("LINEBELOW", (0, 0), (-1, 0), 1.6, colors.HexColor(ABB_RED_HEX)),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#D6D9DF")),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8F9FA")]),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    elements.append(tbl)
    doc.build(elements)
