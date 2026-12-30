from __future__ import annotations

import time
from pathlib import Path
import fitz  # PyMuPDF
import openpyxl
import pdfplumber
from fastapi.testclient import TestClient

from app.core.dimension_detector import deduplicate_detections, detect_dimensions_on_page
from app.core.engineering_notes_detector import detect_engineering_notes_and_specs
from app.core.gdt_detector import detect_tolerances_on_page
from app.core.geometry_analyzer import analyze_page_geometry
from app.core.iso2768 import (
    extract_iso2768_standard,
    lookup_iso2768_t2_tolerance,
    lookup_iso2768_tolerance,
)
from app.core.text_extractor import TextSpan, extract_native_text_spans
from app.main import app
from app.models import BBox, DetectionItem, DetectionStatus, DetectionType


def create_sample_abb_drawing_pdf(path: Path) -> None:
    """Create a realistic vector engineering drawing PDF modeled after ABB 2RAA018496P0001."""
    doc = fitz.open()
    page = doc.new_page(width=842, height=1191)
    shape = page.new_shape()

    shape.draw_rect(fitz.Rect(28, 28, 814, 1163))
    shape.draw_rect(fitz.Rect(580, 40, 800, 380))
    shape.draw_line(fitz.Point(200, 400), fitz.Point(420, 400))
    shape.draw_line(fitz.Point(200, 620), fitz.Point(420, 620))
    shape.draw_line(fitz.Point(200, 400), fitz.Point(200, 620))
    shape.draw_circle(fitz.Point(520, 500), 20)
    shape.finish(color=(0, 0, 0), width=1.0)
    shape.commit()

    page.insert_text(fitz.Point(620, 200), "Drawing No. 2RAA018496P0001", fontsize=9, rotate=90)
    page.insert_text(fitz.Point(650, 200), "ABB Switzerland Ltd", fontsize=9, rotate=90)
    page.insert_text(fitz.Point(665, 200), "STEEL SHEET EN 10149-2 S355MC", fontsize=8, rotate=90)
    page.insert_text(fitz.Point(680, 200), "2022-04-25", fontsize=8, rotate=90)
    page.insert_text(fitz.Point(710, 200), "Weight 0.03 kg", fontsize=8, rotate=90)

    page.insert_text(fitz.Point(12, 500), "4", fontsize=8)
    page.insert_text(fitz.Point(400, 14), "D", fontsize=8)

    dims = [
        (fitz.Point(185, 420), "17"),
        (fitz.Point(185, 580), "17"),
        (fitz.Point(280, 420), "49"),
        (fitz.Point(340, 520), "20.8"),
        (fitz.Point(430, 600), "38.4"),
        (fitz.Point(510, 470), "Ø4.5"),
        (fitz.Point(550, 560), "R2"),
        (fitz.Point(460, 720), "Slot 6.2x24.2"),
        (fitz.Point(360, 740), "15 ±0.1"),
    ]
    for pt, txt in dims:
        page.insert_text(pt, txt, fontsize=10, rotate=90)

    page.insert_text(fitz.Point(160, 700), "⊥ 0.2 A", fontsize=10, rotate=90)
    page.insert_text(fitz.Point(240, 780), "Ra 6.3", fontsize=9, rotate=90)
    page.insert_text(fitz.Point(290, 820), "No sharp edge", fontsize=9, rotate=90)
    page.insert_text(fitz.Point(100, 900), "DIN ISO 2768-mk", fontsize=9, rotate=90)

    doc.save(str(path))
    doc.close()


def create_blank_abb_official_sheet_pdf(path: Path) -> None:
    """Create a blank ABB A2 official sheet matching blank-draw-official-sheet.pdf."""
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    shape = page.new_shape()

    shape.draw_rect(fitz.Rect(32.6, 6.6, 579.5, 772.1))
    shape.draw_rect(fitz.Rect(39.1, 13.1, 572.9, 765.6))
    shape.draw_rect(fitz.Rect(39.2, 13.2, 95.5, 118.1))
    shape.draw_rect(fitz.Rect(472.4, 13.2, 572.9, 355.0))
    shape.draw_rect(fitz.Rect(547.2, 143.2, 572.9, 765.6))
    shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()

    for idx, y in enumerate(range(30, 740, 62), start=1):
        page.insert_text(fitz.Point(38.0, y), str(idx), fontsize=6.5, rotate=90)
        page.insert_text(fitz.Point(578.5, y), str(idx), fontsize=6.5, rotate=90)
    for idx, x in enumerate(range(70, 560, 66)):
        ch = chr(ord("A") + idx)
        page.insert_text(fitz.Point(x, 11), ch, fontsize=7)
        page.insert_text(fitz.Point(x, 770), ch, fontsize=7)

    page.insert_text(fitz.Point(45, 90), "Bending coordinates", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(58, 80), "0", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(70, 80), "-107.6", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(82, 80), "38.2", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(90, 90), "Total length: 388.4", fontsize=6, rotate=90)

    page.insert_text(fitz.Point(480, 150), "REVISIONS", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(500, 120), "1.04 g", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(515, 120), "26430.91 mm²", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(530, 140), "CONNECTION L2", fontsize=8, rotate=90)
    page.insert_text(fitz.Point(560, 160), "2RAA010505P0001", fontsize=8, rotate=90)

    page.insert_text(fitz.Point(554, 750), "Standard Tolerances for Machining and Forming", fontsize=5, rotate=90)
    page.insert_text(fitz.Point(562, 750), "ISO 2768 T.1 Lengths and Angle", fontsize=5, rotate=90)

    doc.save(str(path))
    doc.close()


def _run_upload_job(client: TestClient, pdf_path: Path) -> dict:
    with pdf_path.open("rb") as f:
        resp = client.post("/api/upload", files={"file": (pdf_path.name, f, "application/pdf")})
    assert resp.status_code == 200, resp.text
    job_id = resp.json()["job_id"]
    for _ in range(600):
        r = client.get(f"/api/jobs/{job_id}")
        assert r.status_code == 200
        job = r.json()
        if job["current_stage"] in ("completed", "failed"):
            return job
        time.sleep(0.25)
    raise AssertionError("Job timed out")


def test_blank_abb_sheet_produces_zero_detections(tmp_path: Path) -> None:
    """Mandatory regression test: blank ABB official sheets produce ZERO detections."""
    blank_pdf = tmp_path / "blank-draw-official-sheet.pdf"
    create_blank_abb_official_sheet_pdf(blank_pdf)

    client = TestClient(app)
    job = _run_upload_job(client, blank_pdf)
    assert job["current_stage"] == "completed", job.get("error_message")
    assert job["validation"]["total_characteristics"] == 0, job["detections"]
    assert len(job["detections"]) == 0, job["detections"]
    assert len(job["report_rows"]) == 0

    raster_pdf = tmp_path / "blank-draw-official-sheet-raster.pdf"
    d_src = fitz.open(str(blank_pdf))
    pix = d_src[0].get_pixmap(dpi=250, alpha=False)
    d_src.close()
    d_ras = fitz.open()
    pg = d_ras.new_page(width=612, height=792)
    pg.insert_image(pg.rect, pixmap=pix)
    d_ras.save(str(raster_pdf))
    d_ras.close()

    job_ras = _run_upload_job(client, raster_pdf)
    assert job_ras["current_stage"] == "completed", job_ras.get("error_message")
    assert len(job_ras["detections"]) == 0, job_ras["detections"]


def test_angular_dimensions_and_units(tmp_path: Path) -> None:
    """Verify angular dimensions classify as deg (never mm) and explicit tol stays attached (no T-balloon)."""
    p = tmp_path / "angles.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=842, height=595)
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(20, 20, 822, 575))
    sh.draw_rect(fitz.Rect(35, 35, 807, 560))
    sh.draw_line(fitz.Point(100, 100), fitz.Point(400, 100))
    sh.finish(color=(0, 0, 0))
    sh.commit()
    doc.save(str(p))
    doc.close()

    ctx = analyze_page_geometry(str(p), 1, [])
    sample_texts = ["45°", "90°", "30.5°", "±0.5°", "45° ±0.5°", "2x45°"]
    spans = [
        TextSpan(
            page_number=1,
            text=t,
            bbox=BBox(x0=120 + i * 90, y0=120, x1=165 + i * 90, y1=136),
            angle=0.0,
            font_size=10.0,
            font_name="helv",
            source="native_pdf",
            confidence=0.98,
        )
        for i, t in enumerate(sample_texts)
    ]
    items = detect_dimensions_on_page(spans, ctx)
    dims = [d for d in items if d.type == DetectionType.DIMENSION]
    tols = [d for d in items if d.type == DetectionType.GDT]

    assert all(d.unit == "deg" for d in dims), [(d.nominal, d.unit) for d in dims]
    assert all("mm" not in d.nominal for d in dims)
    assert all(d.type != DetectionType.TOLERANCE for d in items)
    noms = [d.nominal for d in dims]
    assert "45°" in noms and "90°" in noms and "30.5°" in noms and "2 x 45°" in noms

    ang_tol_dim = next(d for d in dims if d.raw_text == "45° ±0.5°")
    assert ang_tol_dim.min_limit == "44.5°"
    assert ang_tol_dim.max_limit == "45.5°"
    assert ang_tol_dim.tolerance == "±0.5°"
    assert len(tols) == 1  # standalone ±0.5° only (no duplicate linked Tol)


def test_spatial_deduplication_vs_repeated_dimensions() -> None:
    """Duplicate detections of the same physical annotation merge; repeated dims at distinct locations stay separate."""
    dup1 = DetectionItem(
        id="a1",
        type=DetectionType.DIMENSION,
        subtype="linear",
        page_number=1,
        raw_text="17",
        nominal="17 mm",
        bbox=BBox(x0=100, y0=100, x1=120, y1=114),
        confidence=0.90,
        status=DetectionStatus.AUTO_DETECTED,
        source="ocr_0",
    )
    dup2 = DetectionItem(
        id="a2",
        type=DetectionType.DIMENSION,
        subtype="linear",
        page_number=1,
        raw_text="17",
        nominal="17 mm",
        bbox=BBox(x0=101, y0=101, x1=121, y1=115),
        confidence=0.95,
        status=DetectionStatus.AUTO_DETECTED,
        source="ocr_270",
    )
    distinct = DetectionItem(
        id="b1",
        type=DetectionType.DIMENSION,
        subtype="linear",
        page_number=1,
        raw_text="17",
        nominal="17 mm",
        bbox=BBox(x0=300, y0=400, x1=320, y1=414),
        confidence=0.93,
        status=DetectionStatus.AUTO_DETECTED,
        source="ocr_270",
    )
    merged = deduplicate_detections([dup1, dup2, distinct])
    assert len(merged) == 2


def test_surface_roughness_special_notes_material_and_iso2768(tmp_path: Path) -> None:
    """Verify bare '6.3' next to vector checkmark -> Surface Roughness, 'No sharp edge', Material, Natural surface, ISO 2768 table exclusion."""
    p = tmp_path / "rough_notes_iso.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=800, height=600)
    sh = pg.new_shape()
    # Outer + Inner frame
    sh.draw_rect(fitz.Rect(20, 20, 780, 580))
    sh.draw_rect(fitz.Rect(30, 30, 770, 570))
    # Dimension line near 25
    sh.draw_line(fitz.Point(200, 200), fitz.Point(320, 200))
    sh.draw_line(fitz.Point(200, 180), fitz.Point(200, 220))
    # Vector checkmark roughness symbol right next to "6.3" at (415, 250)
    sh.draw_line(fitz.Point(406, 252), fitz.Point(410, 258))
    sh.draw_line(fitz.Point(410, 258), fitz.Point(418, 244))
    sh.draw_line(fitz.Point(418, 244), fitz.Point(426, 244))
    sh.finish(color=(0, 0, 0), width=1.0)
    sh.commit()

    pg.insert_text(fitz.Point(255, 195), "25", fontsize=10)
    pg.insert_text(fitz.Point(420, 254), "6.3", fontsize=9)
    pg.insert_text(fitz.Point(180, 340), "Deburr all edges", fontsize=9)
    pg.insert_text(fitz.Point(520, 480), "STEEL SHEET EN 10149-2 S355MC", fontsize=8)
    pg.insert_text(fitz.Point(520, 510), "DIN ISO 2768-mk", fontsize=8)
    # General tolerance range matrix that MUST be excluded
    pg.insert_text(fitz.Point(50, 460), "Permissible deviations", fontsize=7)
    pg.insert_text(fitz.Point(50, 475), "0.5-3", fontsize=7)
    pg.insert_text(fitz.Point(95, 475), "3-6", fontsize=7)
    pg.insert_text(fitz.Point(135, 475), "6-30", fontsize=7)
    pg.insert_text(fitz.Point(50, 490), "±0.1", fontsize=7)
    pg.insert_text(fitz.Point(95, 490), "±0.1", fontsize=7)
    pg.insert_text(fitz.Point(135, 490), "±0.2", fontsize=7)
    doc.save(str(p))
    doc.close()

    spans = extract_native_text_spans(str(p), [1])
    ctx = analyze_page_geometry(str(p), 1, spans)
    assert ctx.general_tol_table_count >= 1
    iso_std = extract_iso2768_standard(spans)
    assert iso_std["dim_class"] == "m" and iso_std["geom_class"] == "K"

    tols, consumed = detect_tolerances_on_page(spans, ctx)
    rough = [d for d in tols if d.type == DetectionType.SURFACE_ROUGHNESS]
    assert len(rough) == 1, f"Expected bare 6.3 next to checkmark detected as roughness, got {tols}"
    assert "6.3" in rough[0].specification
    assert "mm" not in rough[0].specification.lower()

    notes, note_cons, _, _ = detect_engineering_notes_and_specs(spans, ctx, existing_detections_count=1, is_blank_sheet=False)
    consumed.update(note_cons)
    dims = detect_dimensions_on_page(spans, ctx, consumed, iso2768_dim_class=iso_std["dim_class"])

    assert any(d.nominal == "25 mm" and d.tolerance == "±0.2 mm" for d in dims), [(d.nominal, d.tolerance) for d in dims]
    assert not any("6.3 mm" in d.nominal for d in dims)
    assert not any("0.5" in d.nominal for d in dims)
    assert any(n.type == DetectionType.SPECIAL_NOTE and "Deburr" in n.specification for n in notes)
    assert any(n.type == DetectionType.MATERIAL and "S355MC" in n.specification for n in notes)
    assert any(n.type == DetectionType.SURFACE_CODE and "Natural surface code" in n.specification for n in notes)
    assert any(n.type == DetectionType.SURFACE_TREATMENT and "Natural surface" in n.specification for n in notes)
    assert lookup_iso2768_tolerance(65.5, "linear", "m") == "±0.3 mm"
    assert lookup_iso2768_t2_tolerance("Flatness", "K", 50.0) == "0.2 mm (ISO 2768-K)"
    assert lookup_iso2768_t2_tolerance("Perpendicularity", "K", 150.0) == "0.6 mm (ISO 2768-K)"
    assert lookup_iso2768_t2_tolerance("Symmetry", "L", 200.0) == "1 mm (ISO 2768-L)"
    assert lookup_iso2768_t2_tolerance("Run-out", "K", None) == "0.2 mm (ISO 2768-K)"


def test_full_pipeline_unified_numbering_drag_and_excel_report(tmp_path: Path) -> None:
    sample_pdf = tmp_path / "sample_abb.pdf"
    create_sample_abb_drawing_pdf(sample_pdf)

    client = TestClient(app)
    job = _run_upload_job(client, sample_pdf)
    job_id = job["job_id"]
    assert job["current_stage"] == "completed", f"Job failed: {job.get('error_message')}"

    numbered = [d for d in job["detections"] if d["balloon_no"]]
    dims = [d for d in numbered if d["type"] == "Dim"]
    nominals = [d["nominal"] for d in dims]

    # Unified sequential integer numbering: ZERO T-prefixed balloons
    assert all(d["balloon_no"].isdigit() for d in numbered), [d["balloon_no"] for d in numbered]
    assert job["validation"]["t_prefixed_ids"] == 0
    assert nominals.count("17 mm") == 2, f"Expected two separate 17 mm detections, got {nominals}"
    assert not any("2022" in n or "0.03" in n or "2RAA" in n for n in nominals)
    assert job["validation"]["surface_roughness_count"] >= 1
    assert job["validation"]["special_notes_count"] >= 1
    assert job["validation"]["material_included"] is True
    assert job["validation"]["surface_treatment_included"] is True
    assert job["validation"]["natural_surface_used"] is True

    tol_dim = next(d for d in dims if "15" in d["raw_text"])
    assert tol_dim["min_limit"] == "14.9 mm"
    assert tol_dim["max_limit"] == "15.1 mm"

    # Manual drag position + save + metadata update persistence
    target_det = dims[0]
    dragged_pos = [315.5, 425.25]
    r_drag = client.patch(
        f"/api/jobs/{job_id}/detections/{target_det['id']}",
        json={"balloon_pos": dragged_pos, "status": "confirmed"},
    )
    assert r_drag.status_code == 200
    dragged_job = r_drag.json()
    updated_det = next(d for d in dragged_job["detections"] if d["id"] == target_det["id"])
    assert updated_det["balloon_pos"] == dragged_pos
    assert updated_det["manual_modified"] is True

    # Editable report metadata sets Supplier Name / P.O. No., keeps unmentioned header fields as NA,
    # and keeps ALL footer fields blank ("") by default (no NA)
    assert job["report_metadata"]["supplier_name"] == ""
    assert job["report_metadata"]["po_no"] == "NA"
    assert job["report_metadata"]["inv_no"] == "NA"
    assert job["report_metadata"]["inspection_plan"] == "NA"
    for f_key in (
        "remarks", "visual_status", "raw_material_tc", "mech_elec_func_test",
        "other_supporting_docs", "next_process", "conclusion",
        "vendor_representative", "abb_representative",
        "qty_offered", "qty_checked", "qty_accepted", "qty_rejected", "qty_rej",
    ):
        assert job["report_metadata"][f_key] == "", f"Expected blank footer field {f_key}"

    r_meta = client.patch(
        f"/api/jobs/{job_id}/report-metadata",
        json={
            **(dragged_job.get("report_metadata") or {}),
            "supplier_name": "ABB Test Supplier",
            "po_no": "PO-991",
            "remarks": "Clean finish",
            "qty_offered": "25",
        },
    )
    assert r_meta.status_code == 200
    assert r_meta.json()["report_metadata"]["inv_no"] == "NA"
    assert r_meta.json()["report_metadata"]["conclusion"] == ""
    assert r_meta.json()["report_metadata"]["remarks"] == "Clean finish"

    # Priority numbering verification: 1=Material, 2=Surface Code, 3=Surface Treatment, 4..N=Dimensions/Specs
    rows = job["report_rows"]
    assert rows[0]["sr_no"] == "1" and rows[0]["parameter"] == "Material Specification"
    assert rows[1]["sr_no"] == "2" and rows[1]["parameter"] == "Surface Code" and rows[1]["specification"] == "Natural surface code"
    assert rows[2]["sr_no"] == "3" and rows[2]["parameter"] == "Surface Treatment"

    # Inline edit report rows:
    # - ALL entered readings (1..5) must lie in [Min, Max] -> Supplier Remark OK (green) else NOT OK (red)
    # - Not Measurable merges Actual Dimension 1..5 in Excel & PDF with editable text
    dim17_indices = [i for i, r in enumerate(rows) if (r.get("specification") or "").strip() == "17"]
    assert len(dim17_indices) >= 2
    idx_17_a, idx_17_b = dim17_indices[0], dim17_indices[1]
    row_15_idx_list = next(i for i, r in enumerate(rows) if (r.get("specification") or "").strip() == "15")

    edited_rows = list(rows)
    edited_rows[3] = {
        **edited_rows[3],
        "actual_dim_1": "17.05",
        "actual_dim_2": "17.02",
        "supplier_remark": "OK",
        "abb_remark": "Verified",
    }
    edited_rows[idx_17_a] = {
        **edited_rows[idx_17_a],
        "actual_dim_1": "99.9",
        "actual_dim_2": "17.05",
        "supplier_remark": "",
        "abb_remark": "",
    }
    edited_rows[idx_17_b] = {
        **edited_rows[idx_17_b],
        "actual_dim_1": "17.02",
        "actual_dim_2": "17.05",
        "supplier_remark": "",
        "abb_remark": "",
    }
    edited_rows[row_15_idx_list] = {
        **edited_rows[row_15_idx_list],
        "not_measurable": True,
        "not_measurable_text": "Not Measurable - Blind Hole",
    }
    r_rows = client.patch(f"/api/jobs/{job_id}/report-rows", json=edited_rows)
    assert r_rows.status_code == 200
    patched_rows = r_rows.json()["report_rows"]
    assert patched_rows[idx_17_a]["supplier_remark"] == "NOT OK"
    assert patched_rows[idx_17_b]["supplier_remark"] == "OK"
    assert patched_rows[row_15_idx_list]["not_measurable"] is True

    # Test apply-iso2768 class switch cleanly
    r_iso = client.post(f"/api/jobs/{job_id}/apply-iso2768", json={"standard": "DIN ISO 2768-cK"})
    assert r_iso.status_code == 200
    assert r_iso.json()["general_tolerance_standard"] == "DIN ISO 2768-cK"

    # Verify drawing defaults to landscape while portrait remains available, and report defaults to portrait while landscape remains available
    in_doc = fitz.open(str(sample_pdf))
    in_pg = in_doc[0]

    for kind in ("combined", "ballooned_drawing", "ballooned_drawing_portrait", "inspection_report", "inspection_report_landscape", "debug_pdf"):
        exp = client.get(f"/api/jobs/{job_id}/export/{kind}")
        assert exp.status_code == 200
        assert exp.headers["content-type"] == "application/pdf"
        out_file = tmp_path / f"{kind}.pdf"
        out_file.write_bytes(exp.content)
        out_doc = fitz.open(str(out_file))
        assert len(out_doc) >= 1
        opg = out_doc[0]
        if kind in ("combined", "ballooned_drawing"):
            assert opg.rect.width > opg.rect.height
            assert opg.mediabox == in_pg.mediabox
            assert opg.cropbox == in_pg.cropbox
            if kind == "combined" and len(out_doc) > 1:
                rpg = out_doc[-1]
                assert rpg.rect.height > rpg.rect.width
        elif kind in ("ballooned_drawing_portrait", "debug_pdf"):
            assert opg.rect == in_pg.rect
            assert opg.mediabox == in_pg.mediabox
            assert opg.cropbox == in_pg.cropbox
            assert opg.rotation == in_pg.rotation
        elif kind == "inspection_report":
            assert opg.rect.height > opg.rect.width
        elif kind == "inspection_report_landscape":
            assert opg.rect.width > opg.rect.height
        out_doc.close()

    # Verify custom combined orientation (Portrait Drawing + Landscape Report)
    exp_custom = client.get(
        f"/api/jobs/{job_id}/export/combined?drawing_orientation=portrait&report_orientation=landscape"
    )
    assert exp_custom.status_code == 200
    custom_doc = fitz.open(stream=exp_custom.content, filetype="pdf")
    assert custom_doc[0].rect.height > custom_doc[0].rect.width
    assert custom_doc[-1].rect.width > custom_doc[-1].rect.height
    custom_doc.close()

    in_doc.close()

    # Check exact ABB Excel (.xlsx) report contains edited Actual Dimensions 1..2 + Remarks
    exp_xl = client.get(f"/api/jobs/{job_id}/export/inspection_report_xlsx")
    assert exp_xl.status_code == 200
    xlsx_file = tmp_path / "Inspection_Report.xlsx"
    xlsx_file.write_bytes(exp_xl.content)
    wb = openpyxl.load_workbook(str(xlsx_file))
    ws = wb.active
    assert ws["E1"].value == "INSPECTION REPORT"
    assert "ABB Test Supplier" in str(ws["A4"].value)
    assert "PO-991" in str(ws["I4"].value)
    assert str(ws["I5"].value).strip().endswith("NA")
    assert str(ws["I6"].value).strip().endswith("NA")
    assert ws["A7"].value == "SR. NO."
    assert ws["B7"].value == "Parameter"
    assert ws["C7"].value == "Specification"
    assert ws["D7"].value == "Tolerance"
    assert ws["D8"].value == "Tol" and ws["E8"].value == "Min" and ws["F8"].value == "Max"
    assert ws["G7"].value == "Unit"
    assert ws["H7"].value == "Checking Method"
    assert ws["I8"].value == 1 and ws["M8"].value == 5
    assert ws["B9"].value == "Material Specification"
    assert ws["B10"].value == "Surface Code"
    assert ws["B11"].value == "Surface Treatment"
    assert ws["I12"].value == "17.05"
    assert ws["N12"].value == "OK"
    assert ws["O12"].value == "Verified"

    # Verify Min/Max values & Unit column (and stripped unit text from Spec/Tol/Min/Max) in Excel
    row_15_idx = next(
        r for r in range(9, 30) if str(ws.cell(r, 3).value or "").strip() == "15" and "±0.1" in str(ws.cell(r, 4).value or "")
    )
    assert str(ws.cell(row_15_idx, 5).value) == "14.9"
    assert str(ws.cell(row_15_idx, 6).value) == "15.1"
    assert ws.cell(row_15_idx, 7).value == "mm"
    assert ws.cell(row_15_idx, 9).value == "Not Measurable - Blind Hole"
    assert f"I{row_15_idx}:M{row_15_idx}" in {str(rng) for rng in ws.merged_cells.ranges}

    xl_17_a = 9 + idx_17_a
    xl_17_b = 9 + idx_17_b
    assert ws.cell(xl_17_a, 14).value == "NOT OK"
    assert str(ws.cell(xl_17_a, 14).fill.fgColor.rgb or "").endswith("FEE2E2")
    assert ws.cell(xl_17_b, 14).value == "OK"
    assert str(ws.cell(xl_17_b, 14).fill.fgColor.rgb or "").endswith("DCFCE7")

    # Check ReportLab PDF contains Tol/Min/Max/Unit, Not Measurable merged row, NOT OK/OK, & no Characteristic Description
    with pdfplumber.open(str(tmp_path / "inspection_report.pdf")) as pdf:
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        for col in ("INSPECTION REPORT", "SR. NO.", "Parameter", "Specification", "Tolerance", "Tol", "Min", "Max", "Unit", "Checking Method", "Actual Dimension", "Supplier Remark", "ABB Remark"):
            assert col in text, f"Missing '{col}' in ABB report PDF"
        assert "Not Measurable - Blind Hole" in text
        assert "NOT OK" in text
        assert "Characteristic Description" not in text
        tables = pdf.pages[0].extract_tables()
        row_15_cells = next(
            row
            for tbl in tables
            for row in tbl
            if row and len(row) >= 7 and (row[2] or "").strip() == "15"
        )
        assert row_15_cells[3].strip() == "±0.1"
        assert row_15_cells[4].strip() == "14.9"
        assert row_15_cells[5].strip() == "15.1"
        assert row_15_cells[6].strip() == "mm"
        # Verify footer contains edited fields and NEVER contains auto-filled 'NA' labels
        assert "Remarks :- Clean finish" in text
        for bad_na in (
            "Acceptable. NA",
            "Next Process :- NA",
            "Conclusion:- NA",
            "Vendor Representative :- NA",
            "ABB Representative :- NA",
        ):
            assert bad_na not in text, f"Unexpected '{bad_na}' in footer PDF"

    # Verify editing Tolerance via PATCH /report-rows auto-fetches Checking Method
    cur_rows = client.get(f"/api/jobs/{job_id}").json()["report_rows"]
    cur_rows[idx_17_b] = {**cur_rows[idx_17_b], "tolerance": "±0.05"}
    r_chk_micro = client.patch(f"/api/jobs/{job_id}/report-rows", json=cur_rows)
    assert r_chk_micro.status_code == 200
    assert r_chk_micro.json()["report_rows"][idx_17_b]["checking_method"] == "Micrometer"

    cur_rows = r_chk_micro.json()["report_rows"]
    cur_rows[idx_17_b] = {**cur_rows[idx_17_b], "tolerance": "±1.5"}
    r_chk_tape = client.patch(f"/api/jobs/{job_id}/report-rows", json=cur_rows)
    assert r_chk_tape.status_code == 200
    assert r_chk_tape.json()["report_rows"][idx_17_b]["checking_method"] == "Measuring Tape"

    # Test reset & auto rearrange endpoints
    assert client.post(f"/api/jobs/{job_id}/balloons/rearrange").status_code == 200
    r_reset = client.post(f"/api/jobs/{job_id}/balloons/reset")
    assert r_reset.status_code == 200
    assert not any(d["manual_modified"] for d in r_reset.json()["detections"])


def test_rotated_page_geometry_and_cropbox_preservation(tmp_path: Path) -> None:
    """Verify PDF export preserves exact MediaBox, CropBox, Rotation (90 deg), and aspect ratio."""
    rot_pdf = tmp_path / "rotated_abb.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=792, height=612)
    pg.set_cropbox(fitz.Rect(10, 10, 782, 602))
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(24, 24, 768, 588))
    sh.draw_rect(fitz.Rect(38, 38, 754, 574))
    sh.draw_line(fitz.Point(180, 220), fitz.Point(340, 220))
    sh.draw_line(fitz.Point(180, 220), fitz.Point(180, 340))
    sh.finish(color=(0, 0, 0))
    sh.commit()
    pg.insert_text(fitz.Point(240, 210), "45°", fontsize=10)
    pg.insert_text(fitz.Point(250, 300), "17", fontsize=10)
    pg.set_rotation(90)
    doc.save(str(rot_pdf))
    doc.close()

    client = TestClient(app)
    job = _run_upload_job(client, rot_pdf)
    assert job["current_stage"] == "completed", job.get("error_message")

    in_doc = fitz.open(str(rot_pdf))
    in_pg = in_doc[0]
    for kind in ("combined", "ballooned_drawing", "ballooned_drawing_portrait", "debug_pdf"):
        exp = client.get(f"/api/jobs/{job['job_id']}/export/{kind}")
        assert exp.status_code == 200
        out_file = tmp_path / f"rot_{kind}.pdf"
        out_file.write_bytes(exp.content)
        out_doc = fitz.open(str(out_file))
        opg = out_doc[0]
        assert opg.mediabox == in_pg.mediabox
        assert opg.cropbox == in_pg.cropbox
        if kind in ("ballooned_drawing_portrait", "debug_pdf"):
            assert opg.rotation == 90
            assert opg.rect == in_pg.rect
        else:
            assert opg.rect.width > opg.rect.height
        out_doc.close()
    in_doc.close()


def test_tolerance_based_checking_method() -> None:
    """Verify tolerance-based Checking Method selection for dimensional characteristics."""
    from app.core.engineering_notes_detector import default_checking_method

    # <= 0.1 mm -> Micrometer (linear/diameter); Radius always defaults to Radius Gauge
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±0.05") == "Micrometer"
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±0.1") == "Micrometer"
    assert default_checking_method("diameter", DetectionType.DIMENSION, tolerance="+0.08 / -0.02 mm") == "Micrometer"
    assert default_checking_method("radius", DetectionType.DIMENSION, tolerance="±0,09") == "Radius Gauge"
    assert default_checking_method("radius", DetectionType.DIMENSION, tolerance="") == "Radius Gauge"

    # 0.1 < tol < 1.0 mm -> Vernier / Height Gauge
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±0.15") == "Vernier / Height Gauge"
    assert default_checking_method("diameter", DetectionType.DIMENSION, tolerance="±0.2 mm") == "Vernier / Height Gauge"
    assert default_checking_method("chamfer", DetectionType.DIMENSION, tolerance="±0.5") == "Vernier / Height Gauge"
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±0.9") == "Vernier / Height Gauge"
    assert default_checking_method("depth", DetectionType.DIMENSION, tolerance="+0.3 / -0.1") == "Vernier / Height Gauge"

    # >= 1.0 mm -> Measuring Tape
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±1.0") == "Measuring Tape"
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±1.2") == "Measuring Tape"
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="±2.0 mm") == "Measuring Tape"
    assert default_checking_method("diameter", DetectionType.DIMENSION, tolerance="+1.5 / -0.2") == "Measuring Tape"

    # Angles default to Angle Protractor; other non-linear types keep specialized methods
    assert default_checking_method("angular", DetectionType.DIMENSION, tolerance="±0.05°") == "Angle Protractor"
    assert default_checking_method("compound", DetectionType.DIMENSION, tolerance="±0.5°") == "Angle Protractor"
    assert default_checking_method("thread", DetectionType.DIMENSION, tolerance="±0.05") == "Thread Plug / Ring Gauge"
    assert default_checking_method("gdt", DetectionType.GDT, tolerance="0.05") == "CMM / Surface Plate & Dial Gauge"
    assert default_checking_method("material", DetectionType.MATERIAL, tolerance="±0.05") == "Material Certificate (EN 10204 3.1)"

    # Fit-only or blank tolerances fall back to subtype defaults
    assert default_checking_method("diameter", DetectionType.DIMENSION, tolerance="H7") == "Pin Gauge / Vernier Caliper"
    assert default_checking_method("linear", DetectionType.DIMENSION, tolerance="") == "Vernier Caliper / Micrometer"


def test_capsule_critical_rhombus_and_colors(tmp_path: Path) -> None:
    """Verify capsule-framed dimensions become critical Dark Indigo rhombus balloons while normal ones use Dark Indigo circles."""
    cap_pdf = tmp_path / "capsule_abb.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=842, height=1191)
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(28, 28, 814, 1163))
    sh.draw_rect(fitz.Rect(48, 48, 794, 1143))
    # Part geometry
    sh.draw_rect(fitz.Rect(200, 300, 500, 700))

    # 1. Vertical 90-deg ABB capsule around '25.4' with touching dimension lines
    sh.draw_rect(fitz.Rect(142, 460, 162, 515), radius=0.5)
    sh.draw_line(fitz.Point(152, 420), fitz.Point(152, 460))
    sh.draw_line(fitz.Point(152, 515), fitz.Point(152, 555))
    sh.finish(color=(0, 0, 0), width=1.0)
    sh.commit()
    pg.insert_text(fitz.Point(156, 498), "25.4", fontsize=10, rotate=90)

    # 2. Normal unframed dimension '30' with dimension line
    sh2 = pg.new_shape()
    sh2.draw_line(fitz.Point(340, 270), fitz.Point(340, 300))
    sh2.draw_line(fitz.Point(360, 270), fitz.Point(360, 300))
    sh2.draw_line(fitz.Point(330, 280), fitz.Point(370, 280))
    # 3. Sharp rectangle around '40' (NOT a capsule)
    sh2.draw_rect(fitz.Rect(240, 720, 260, 760))
    sh2.finish(color=(0, 0, 0), width=1.0)
    sh2.commit()
    pg.insert_text(fitz.Point(350, 276), "30", fontsize=10, rotate=90)
    pg.insert_text(fitz.Point(254, 746), "40", fontsize=10, rotate=90)

    doc.save(str(cap_pdf))
    doc.close()

    client = TestClient(app)
    job = _run_upload_job(client, cap_pdf)
    assert job["current_stage"] == "completed", job.get("error_message")

    dims = [d for d in job["detections"] if d["type"] == "Dim"]
    cap_dim = next((d for d in dims if "25.4" in d["raw_text"]), None)
    norm_dim = next((d for d in dims if d["raw_text"].strip() == "30"), None)
    rect_dim = next((d for d in dims if d["raw_text"].strip() == "40"), None)

    assert cap_dim is not None and cap_dim["is_critical"] is True
    assert norm_dim is not None and norm_dim["is_critical"] is False
    if rect_dim is not None:
        assert rect_dim["is_critical"] is False

    # Verify exported PDF contains Dark Indigo rhombus drawings for critical and Dark Indigo circles for normal
    exp = client.get(f"/api/jobs/{job['job_id']}/export/ballooned_drawing_portrait")
    assert exp.status_code == 200
    out_doc = fitz.open(stream=exp.content, filetype="pdf")
    drawings = out_doc[0].get_drawings() or []
    indigo_rhombuses = [
        d for d in drawings
        if d.get("color")
        and abs(d["color"][0] - 49.0 / 255.0) < 0.03
        and abs(d["color"][1] - 46.0 / 255.0) < 0.03
        and abs(d["color"][2] - 129.0 / 255.0) < 0.03
        and (
            any(it[0] == "qu" for it in d.get("items", []))
            or sum(1 for it in d.get("items", []) if it[0] == "l") == 4
        )
    ]
    indigo_circles = [
        d for d in drawings
        if d.get("color")
        and abs(d["color"][0] - 49.0 / 255.0) < 0.03
        and abs(d["color"][1] - 46.0 / 255.0) < 0.03
        and abs(d["color"][2] - 129.0 / 255.0) < 0.03
        and any(it[0] == "c" for it in d.get("items", []))
    ]
    assert len(indigo_rhombuses) >= 1
    assert len(indigo_circles) >= 1
    out_doc.close()

    # Verify PATCH /balloon-size scales balloons cleanly in exported PDF
    r_sz = client.patch(f"/api/jobs/{job['job_id']}/balloon-size", json={"balloon_scale": 1.5})
    assert r_sz.status_code == 200
    assert r_sz.json()["balloon_scale"] == 1.5
    exp_big = client.get(f"/api/jobs/{job['job_id']}/export/ballooned_drawing_portrait")
    assert exp_big.status_code == 200
    big_doc = fitz.open(stream=exp_big.content, filetype="pdf")
    big_circles = [
        d for d in (big_doc[0].get_drawings() or [])
        if d.get("color")
        and abs(d["color"][0] - 49.0 / 255.0) < 0.03
        and any(it[0] == "c" for it in d.get("items", []))
    ]
    assert big_circles and big_circles[0]["rect"].width >= 18.0
    big_doc.close()


def test_compute_min_max_limits_all_formats() -> None:
    """Verify exact Min/Max dimension limits from ±, asymmetric, single-signed, and ISO 2768 tolerances."""
    from app.core.dimension_detector import compute_min_max_limits

    assert compute_min_max_limits("17 mm", "±0.5 mm", "linear") == ("16.5 mm", "17.5 mm")
    assert compute_min_max_limits("15.1 mm", "±0.2 mm", "linear") == ("14.9 mm", "15.3 mm")
    assert compute_min_max_limits("4x Ø10 mm", "+0.05 / -0.02", "diameter") == ("9.98 mm", "10.05 mm")
    assert compute_min_max_limits("R5 mm", "+0.1 / 0", "radius") == ("5 mm", "5.1 mm")
    assert compute_min_max_limits("20 mm", "-0.05", "linear") == ("19.95 mm", "20 mm")
    assert compute_min_max_limits("Slot 6.2 x 24.2 mm", "±0.5 mm", "slot") == ("5.7 x 23.7 mm", "6.7 x 24.7 mm")
    assert compute_min_max_limits("45°", "±0°30'", "angular", "deg") == ("44°30'", "45°30'")


def test_obs_surface_code_resolution_and_detection(tmp_path: Path) -> None:
    """Verify ABB OBS 101..993 codes resolve to their official descriptions at SR. NO. 2 Surface Code without generating false dims."""
    from app.core.engineering_notes_detector import OBS_SURFACE_CODES, resolve_obs_surface_code

    assert len(OBS_SURFACE_CODES) >= 100
    assert resolve_obs_surface_code("OBS 101") == "OBS 101 - Sand blasting"
    assert resolve_obs_surface_code("OBS 401") == "OBS 401 - Primer RAL 7035 (light grey)"
    assert resolve_obs_surface_code("OBS 601") == "OBS 601 - High polish galvanising and passivation"
    assert resolve_obs_surface_code("OBS990") == "OBS 990 - Combined Process for steel"
    assert resolve_obs_surface_code("0BS-607") == "OBS 607 - High polish nikel plating"

    obs_pdf = tmp_path / "obs_surface_abb.pdf"
    doc = fitz.open()
    pg = doc.new_page(width=842, height=1191)
    sh = pg.new_shape()
    sh.draw_rect(fitz.Rect(28, 28, 814, 1163))
    sh.draw_rect(fitz.Rect(580, 40, 800, 380))
    sh.draw_line(fitz.Point(200, 420), fitz.Point(340, 420))
    sh.finish(color=(0, 0, 0), width=1.0)
    sh.commit()

    pg.insert_text(fitz.Point(260, 415), "25", fontsize=10, rotate=90)
    pg.insert_text(fitz.Point(665, 200), "STEEL SHEET EN 10149-2 S355MC", fontsize=8, rotate=90)
    pg.insert_text(fitz.Point(685, 220), "Surface code", fontsize=8, rotate=90)
    pg.insert_text(fitz.Point(698, 220), "OBS 601", fontsize=8, rotate=90)
    doc.save(str(obs_pdf))
    doc.close()

    client = TestClient(app)
    job = _run_upload_job(client, obs_pdf)
    assert job["current_stage"] == "completed", job.get("error_message")
    rows = job["report_rows"]
    assert rows[1]["sr_no"] == "2"
    assert rows[1]["parameter"] == "Surface Code"
    assert rows[1]["specification"] == "OBS 601 - High polish galvanising and passivation"
    assert not any("601" in (d.get("nominal") or "") for d in job["detections"] if d["type"] == "Dim")

    # Verify DELETE /api/jobs/{job_id} deletes persisted files & returns 404 thereafter
    r_del = client.delete(f"/api/jobs/{job['job_id']}")
    assert r_del.status_code == 200 and r_del.json()["deleted"] == job["job_id"]
    assert client.get(f"/api/jobs/{job['job_id']}").status_code == 404
