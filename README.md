# ABB Automated Engineering Drawing Ballooning & Dimension Inspection Report System

An enterprise-grade, **100% local / on-premise** web application for automating mechanical engineering drawing ballooning and generating ABB **Dimension & Tolerance Inspection Reports** in both **Excel (`.xlsx`)** and **PDF** formats.

All PDF processing, OCR, computer vision, and report generation run locally without sending engineering drawings to external services, while preserving original PDF page dimensions, `MediaBox`, `CropBox`, aspect ratio, rotation, and vector geometry.

---

## Key Features

- **Hybrid PDF & Multi-Orientation OCR Engine**
  - Extracts native PDF text and vector geometry via `PyMuPDF` and `pdfplumber`.
  - Runs multi-tile (360 DPI), diagonal (`±45°`), high-DPI patch refinement, and targeted title-block cell OCR (`RapidOCR` / `PaddleOCR`) for CAD vector-outlined and scanned drawings (supports `rapidocr-onnxruntime` 1.3.x and 1.4+).
- **Template-Based ROI & Noise Exclusion**
  - Detects inner/outer ABB sheet frames (`A2` portrait, `A3` portrait, `A1` landscape), excludes perimeter grid coordinates, revision blocks, and **permissible deviation / general tolerance range matrices** without dropping genuine part dimensions.
- **Unified Characteristic Detection & Priority Numbering (`1..N`)**
  - Sequential circular red (`#FF000F`) balloons with `90°`-aligned centered labels matching ABB drawing orientation:
    - **SR. NO. 1:** Material Specification (e.g. `STEEL SHEET EN 10149-2 S355MCD`, `CU ROD E-CU 57 F25`)
    - **SR. NO. 2:** Surface Code (extracted from title block, or automatic `"Natural surface code"` fallback)
    - **SR. NO. 3:** Surface Treatment (extracted coating note, or automatic `"Surface condition: Natural surface (no specified surface treatment)."` fallback)
    - **SR. NO. 4..N:** Linear, Diameter (`Ø`), Radius (`R`), Angular (`°`), Slot, Chamfer, Thread (`M`), Depth, Surface Roughness (`Ra`/`Rz`/`Rt` and V-checkmark glyphs), Special Engineering Notes (`No sharp edge`, `Deburr all edges`, etc.), and GD&T characteristics in reading order.
  - Physical-annotation spatial deduplication (merges duplicate OCR passes while keeping genuinely repeated values separately numbered).
- **DIN ISO 2768-T1 & T2 Support**
  - Detects explicit callouts (`DIN ISO 2768-mk`) and visual `[f|m|c|v]` / `[H|K|L]` checkbox grids in ABB title/legal strips.
  - Populates **T1** (Linear, External Radius/Chamfer, Angular) and **T2** (Straightness/Flatness, Perpendicularity, Symmetry, Run-out) tolerances into the `Tolerance` column while prioritizing explicit tolerances.
- **Collision-Aware Placement & Interactive Draggable Balloons**
  - 5-ring × 16-direction placement scoring avoiding text, part geometry, other balloons, and leader-line crossings.
  - Interactive **Review Drawing** workspace powered by PDF.js supporting balloon dragging, dynamic SVG leader lines, collision warnings, **Undo**, **Redo**, **Reset Auto**, **Auto Rearrange**, manual add/edit/delete, and auto-renumbering.
- **Exact ABB 12-Column Inspection Report (Editable UI → Synced `.xlsx` & `.pdf`)**
  - Matches ABB's `Inspection Report.xls` structure (`SR. NO.`, `Parameter`, `Specification`, `Tolerance`, `Checking Method`, grouped `Actual Dimension 1..5`, `Supplier Remark`, `ABB Remark`, ABB logo, repeating headers, and full QA footer).
  - Fully inline-editable in **Final Preview** (including measurements, remarks, Header/Footer metadata, and ISO 2768 class selector) with 12-point central synchronization validation before export.
- **Export Options**
  - **Combined PDF:** `Combined_Ballooned_Drawing_and_Report.pdf`
  - **Separate Files:** `Ballooned_Production_Drawing.pdf`, `Dimension_Tolerance_Inspection_Report.pdf`, `Inspection_Report.xlsx`, and `Detection_Debug.pdf`

---

## Technology Stack

- **Backend & Processing:** Python (3.10–3.12), FastAPI, Pydantic v2, PyMuPDF (`fitz`), pdfplumber, RapidOCR (`rapidocr-onnxruntime` / `onnxruntime`) / PaddleOCR, OpenCV (`opencv-python-headless`), NumPy, ReportLab, `openpyxl`
- **Frontend UI:** React 18, TypeScript, Vite, PDF.js (`pdfjs-dist`), Lucide React
- **Pre-Built Node-Free Runtime:** Compiled static assets in `frontend/dist/` are served directly by FastAPI (`StaticFiles`) — **no Node.js is needed on target laptops to run the application**.

---

## Quick Start (Python Only — No Node.js Required)

### Prerequisites
- **Git** *(or copied project folder)*
- **Python 3.10 – 3.12**

### Windows (Command Prompt / PowerShell)

```powershell
# 1. Clone the repository
git clone https://github.com/Sairaj1501/AutoBalloning.git
cd AutoBalloning\backend

# 2. Create virtual environment & install dependencies (first time only)
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install --upgrade pip
pip install -r requirements.txt

# 3. Start the application (serves both UI and API)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **`http://127.0.0.1:8000`** in Chrome or Edge.

### macOS / Linux

```bash
git clone https://github.com/Sairaj1501/AutoBalloning.git
cd AutoBalloning/backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

---

## Running Automated Tests

From `backend/` (with `.venv` activated):

```powershell
pip install pytest httpx
pytest -v tests/test_e2e.py
```

---

## Optional: Frontend Development (Only If Modifying React UI Code)

If you edit files inside `frontend/src/` and need to rebuild `frontend/dist/` (requires Node.js 18+):

```powershell
cd AutoBalloning\frontend
npm install
npm run dev      # Dev server on http://127.0.0.1:5173 (proxies /api -> 127.0.0.1:8000)
npm run build    # Rebuilds frontend/dist/ served by FastAPI
```

---

## Project Structure

```text
AutoBalloning/
├── backend/
│   ├── requirements.txt
│   ├── tests/
│   │   └── test_e2e.py
│   └── app/
│       ├── main.py                         # FastAPI routes + static UI serving
│       ├── models.py                       # Unified characteristic & report schemas
│       ├── storage.py                      # Local job/upload/output storage
│       ├── assets/                         # ABB logo, DIN ISO 2768 PDF, Inspection Report templates
│       └── core/
│           ├── pdf_analyzer.py             # Page classification, MediaBox/CropBox analysis
│           ├── text_extractor.py           # Native PyMuPDF span extraction
│           ├── ocr_engine.py               # Multi-tile & rotated RapidOCR/PaddleOCR engine
│           ├── sheet_templates.py          # ABB A2/A3/Landscape template exclusion maps
│           ├── geometry_analyzer.py        # Frames, arrowheads, arcs, roughness glyphs, ROI
│           ├── iso2768.py                  # DIN ISO 2768 T1/T2 tables, checkbox & matrix detection
│           ├── gdt_detector.py             # GD&T frames & surface roughness classifier
│           ├── engineering_notes_detector.py # Material, Surface Code, Surface Treatment, Special Notes
│           ├── dimension_detector.py       # Unit-aware dimension extraction & spatial dedup
│           ├── numbering.py                # Unified 1..N ordering (Material -> Surface Code -> Treatment -> Dims)
│           ├── balloon_placer.py           # Collision-aware placement & vector PDF overlay
│           ├── report_extractor.py         # Existing inspection report table parser
│           ├── report_generator.py         # ABB 12-col Excel (.xlsx) & ReportLab PDF builder
│           ├── exporter.py                 # Combined & separate PDF/XLSX export orchestrator
│           ├── validator.py                # 12-point central synchronization validation
│           ├── debug_visualizer.py         # Pre-ballooning Detection_Debug.pdf overlay
│           └── pipeline.py                 # 8-stage pipeline & post-edit rebuild workflow
├── frontend/
│   ├── dist/                               # Pre-built production UI bundle (served by FastAPI)
│   ├── src/
│   │   ├── api.ts
│   │   ├── types.ts
│   │   ├── index.css
│   │   ├── components/PdfViewer.tsx        # PDF.js canvas + draggable balloons & SVG leaders
│   │   └── pages/                          # Dashboard, Upload, Processing, Review, FinalPreview
│   ├── package.json
│   └── vite.config.ts
└── storage/                                # Auto-created runtime directory (uploads, jobs, outputs)
```

---

## Troubleshooting

- **RapidOCR initialization error or DLL failure on Windows:**
  - Verify inside activated `.venv`:
    ```powershell
    python -c "from app.core.ocr_engine import _init_ocr; print(_init_ocr())"
    ```
  - If `import onnxruntime` reports a DLL error, install Microsoft Visual C++ Redistributable (`vc_redist.x64.exe`) and use Python 3.10–3.12.
- **Port `8000` already in use:** Run on another port such as `--port 8080` and open `http://127.0.0.1:8080`.
