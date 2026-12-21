from __future__ import annotations

import time
from pathlib import Path
import fitz  # PyMuPDF
import pdfplumber
from fastapi.testclient import TestClient

from app.core.dimension_detector import deduplicate_detections, detect_dimensions_on_page
from app.core.geometry_analyzer import analyze_page_geometry
from app.core.text_extractor import TextSpan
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
    page.insert_text(fitz.Point(500, 820), "NOTE: Take fillet radius as r2", fontsize=9, rotate=90)
    page.insert_text(fitz.Point(100, 900), "ISO 2768 'f,l'", fontsize=9, rotate=90)

    doc.save(str(path))
    doc.close()


def create_blank_abb_official_sheet_pdf(path: Path) -> None:
    """Create a blank ABB A2 official sheet matching blank-draw-official-sheet.pdf (borders, grids, tables, title block)."""
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    shape = page.new_shape()

    # Outer and inner drawing frames
    shape.draw_rect(fitz.Rect(32.6, 6.6, 579.5, 772.1))
    shape.draw_rect(fitz.Rect(39.1, 13.1, 572.9, 765.6))
    # Bending coordinates table (top-left)
    shape.draw_rect(fitz.Rect(39.2, 13.2, 95.5, 118.1))
    # Revisions + Title block (top-right)
    shape.draw_rect(fitz.Rect(472.4, 13.2, 572.9, 355.0))
    # Legal / ISO 2768 strip (bottom-right)
    shape.draw_rect(fitz.Rect(547.2, 143.2, 572.9, 765.6))
    shape.finish(color=(0, 0, 0), width=0.8)
    shape.commit()

    # Border grid labels (1..12 and A..H) between outer and inner frames
    for idx, y in enumerate(range(30, 740, 62), start=1):
        page.insert_text(fitz.Point(38.0, y), str(idx), fontsize=6.5, rotate=90)
        page.insert_text(fitz.Point(578.5, y), str(idx), fontsize=6.5, rotate=90)
    for idx, x in enumerate(range(70, 560, 66)):
        ch = chr(ord("A") + idx)
        page.insert_text(fitz.Point(x, 11), ch, fontsize=7)
        page.insert_text(fitz.Point(x, 770), ch, fontsize=7)

    # Bending coordinates table text
    page.insert_text(fitz.Point(45, 90), "Bending coordinates", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(58, 80), "0", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(70, 80), "-107.6", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(82, 80), "38.2", fontsize=6, rotate=90)
    page.insert_text(fitz.Point(90, 90), "Total length: 388.4", fontsize=6, rotate=90)

    # Title block & revisions
    page.insert_text(fitz.Point(480, 150), "REVISIONS", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(500, 120), "1.04 g", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(515, 120), "26430.91 mm²", fontsize=7, rotate=90)
    page.insert_text(fitz.Point(530, 140), "CONNECTION L2", fontsize=8, rotate=90)
    page.insert_text(fitz.Point(560, 160), "2RAA010505P0001", fontsize=8, rotate=90)

    # Legal / ISO 2768 strip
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
    """Mandatory regression test: both vector & rasterized blank ABB official sheets produce ZERO detections."""
    blank_pdf = tmp_path / "blank-draw-official-sheet.pdf"
    create_blank_abb_official_sheet_pdf(blank_pdf)

    client = TestClient(app)
    job = _run_upload_job(client, blank_pdf)
    assert job["current_stage"] == "completed", job.get("error_message")
    assert job["validation"]["total_detected_dimensions"] == 0, job["detections"]
    assert job["validation"]["total_numbered_dimensions"] == 0
    assert job["validation"]["total_detected_tolerances"] == 0
    assert job["validation"]["total_numbered_tolerances"] == 0
    assert len(job["report_rows"]) == 0

    # Also test a pure rasterized (image-only OCR) version of the blank sheet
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
    assert job_ras["validation"]["total_numbered_dimensions"] == 0, job_ras["detections"]
    assert job_ras["validation"]["total_numbered_tolerances"] == 0, job_ras["detections"]
    assert len(job_ras["detections"]) == 0, job_ras["detections"]


def test_angular_dimensions_and_units(tmp_path: Path) -> None:
    """Verify angular dimensions (45°, 90°, 30.5°, ±0.5°, 45° ±0.5°, 2x45°) classify as deg, never mm."""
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
    tols = [d for d in items if d.type == DetectionType.TOLERANCE]

    assert all(d.unit == "deg" for d in dims), [(d.nominal, d.unit) for d in dims]
    assert all("mm" not in d.nominal for d in dims)
    noms = [d.nominal for d in dims]
    assert "45°" in noms and "90°" in noms and "30.5°" in noms and "2 x 45°" in noms
    # 45° ±0.5° must derive degree min/max limits and emit linked Tol
    ang_tol_dim = next(d for d in dims if d.raw_text == "45° ±0.5°")
    assert ang_tol_dim.min_limit == "44.5°"
    assert ang_tol_dim.max_limit == "45.5°"
    assert len(tols) == 2  # standalone ±0.5° and linked ±0.5°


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


def test_full_pipeline_and_page_geometry_preservation(tmp_path: Path) -> None:
    sample_pdf = tmp_path / "sample_abb.pdf"
    create_sample_abb_drawing_pdf(sample_pdf)

    client = TestClient(app)
    job = _run_upload_job(client, sample_pdf)
    job_id = job["job_id"]
    assert job["current_stage"] == "completed", f"Job failed: {job.get('error_message')}"

    dims = [d for d in job["detections"] if d["type"] == "Dim" and d["balloon_no"]]
    tols = [d for d in job["detections"] if d["type"] == "Tol" and d["balloon_no"]]
    nominals = [d["nominal"] for d in dims]

    assert nominals.count("17 mm") == 2, f"Expected two separate 17 mm detections, got {nominals}"
    assert not any("2022" in n or "0.03" in n or "2RAA" in n for n in nominals)
    assert len(tols) >= 2
    assert all(t["balloon_no"].startswith("T") for t in tols)

    tol_dim = next(d for d in dims if "15" in d["raw_text"])
    assert tol_dim["min_limit"] == "14.9 mm"
    assert tol_dim["max_limit"] == "15.1 mm"

    # Manual edit + add + renumber
    r_edit = client.patch(
        f"/api/jobs/{job_id}/detections/{dims[0]['id']}",
        json={"nominal": "17.5 mm", "status": "confirmed"},
    )
    assert r_edit.status_code == 200

    r_add = client.post(
        f"/api/jobs/{job_id}/detections",
        json={
            "page_number": 1,
            "type": "Dim",
            "subtype": "angular",
            "raw_text": "45°",
            "nominal": "45°",
            "bbox": {"x0": 300, "y0": 300, "x1": 330, "y1": 318},
        },
    )
    assert r_add.status_code == 200
    assert client.post(f"/api/jobs/{job_id}/renumber").status_code == 200

    # Verify page dimensions, MediaBox, CropBox, rotation, and aspect ratio preserved identically
    in_doc = fitz.open(str(sample_pdf))
    in_pg = in_doc[0]

    for kind in ("combined", "ballooned_drawing", "inspection_report", "debug_pdf"):
        exp = client.get(f"/api/jobs/{job_id}/export/{kind}")
        assert exp.status_code == 200
        assert exp.headers["content-type"] == "application/pdf"
        out_file = tmp_path / f"{kind}.pdf"
        out_file.write_bytes(exp.content)
        out_doc = fitz.open(str(out_file))
        assert len(out_doc) >= 1
        if kind in ("combined", "ballooned_drawing", "debug_pdf"):
            opg = out_doc[0]
            assert opg.rect == in_pg.rect
            assert opg.mediabox == in_pg.mediabox
            assert opg.cropbox == in_pg.cropbox
            assert opg.rotation == in_pg.rotation
        out_doc.close()

    dbg_resp = client.get(f"/api/jobs/{job_id}/debug-candidates")
    assert dbg_resp.status_code == 200
    assert len(dbg_resp.json()) >= len(dims) + len(tols)

    in_doc.close()

    with pdfplumber.open(str(tmp_path / "inspection_report.pdf")) as pdf:
        text = "\n".join(p.extract_text() or "" for p in pdf.pages)
        for col in ("Balloon No.", "Type", "Zone", "Nominal", "Tolerance", "Min Limit", "Max Limit", "Classification"):
            assert col in text, f"Missing column {col} in report"
        assert "Characteristic Description" not in text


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
    for kind in ("combined", "ballooned_drawing", "debug_pdf"):
        exp = client.get(f"/api/jobs/{job['job_id']}/export/{kind}")
        assert exp.status_code == 200
        out_file = tmp_path / f"rot_{kind}.pdf"
        out_file.write_bytes(exp.content)
        out_doc = fitz.open(str(out_file))
        opg = out_doc[0]
        assert opg.rotation == 90
        assert opg.mediabox == in_pg.mediabox
        assert opg.cropbox == in_pg.cropbox
        assert opg.rect == in_pg.rect
        out_doc.close()
    in_doc.close()
