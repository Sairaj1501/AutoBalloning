import React, { useEffect, useState } from "react";
import { CheckCircle2, Download, Edit3, FileCheck2, FileSpreadsheet, Save } from "lucide-react";
import { JobRecord, ReportMetadata, ReportRow } from "../types";
import { PdfViewer } from "../components/PdfViewer";
import {
  OrientationOption,
  applyIso2768Standard,
  approveJob,
  getExportPdfUrl,
  updateReportMetadata,
  updateReportRows,
} from "../api";

interface FinalPreviewPageProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
}

const EMPTY_META: ReportMetadata = {
  supplier_name: "",
  po_no: "",
  po_date: "",
  drg_no: "",
  rev_no: "",
  inv_no: "",
  inv_date: "",
  description: "",
  inspection_plan: "",
  remarks: "",
  visual_status: "",
  raw_material_tc: "",
  mech_elec_func_test: "",
  other_supporting_docs: "",
  next_process: "",
  conclusion: "",
  vendor_representative: "",
  abb_representative: "",
  qty_offered: "",
  qty_checked: "",
  qty_accepted: "",
  qty_rejected: "",
  qty_rej: "",
};

const ISO2768_OPTIONS = [
  "DIN ISO 2768-fH",
  "DIN ISO 2768-mK",
  "DIN ISO 2768-cK",
  "DIN ISO 2768-vL",
  "DIN ISO 2768-mH",
  "DIN ISO 2768-mL",
];

function computeLiveMinMax(spec: string, tol: string): { min: string; max: string } {
  const s = (spec || "").trim();
  const t = (tol || "").trim();
  if (!s || !t) return { min: "", max: "" };
  const cleanedSpec = s.replace(/^\s*\d+\s*[x×]\s*/i, "");
  const mNom = cleanedSpec.match(/(\d+(?:[.,]\d+)?)/);
  if (!mNom) return { min: "", max: "" };
  const nom = Number(mNom[1].replace(",", "."));
  if (!Number.isFinite(nom)) return { min: "", max: "" };

  const unit = s.includes("°") || t.includes("°") ? "°" : " mm";
  const tClean = t
    .replace(/\(?\b(?:DIN\s*)?ISO\s*2768[^)]*\)?/gi, "")
    .replace(/\bmm\b/gi, "")
    .replace(/[°º]/g, "")
    .trim();

  const fmt = (n: number) => {
    const r = Math.round(n * 10000) / 10000;
    return `${Number.isInteger(r) ? r.toString() : r.toString()}${unit}`;
  };

  if (tClean.startsWith("±") || tClean.startsWith("+/-") || tClean.startsWith("-/+")) {
    const v = Math.abs(Number(tClean.replace(/^(?:±|\+\/-|-\/\+)/, "").trim().replace(",", ".")));
    if (Number.isFinite(v)) return { min: fmt(nom - v), max: fmt(nom + v) };
  }
  const mAsym = tClean.match(/^([+-]?\s*\d+(?:[.,]\d+)?)\s*\/\s*([+-]?\s*\d+(?:[.,]\d+)?)$/);
  if (mAsym) {
    const d1 = Number(mAsym[1].replace(/\s+/g, "").replace(",", "."));
    const d2 = Number(mAsym[2].replace(/\s+/g, "").replace(",", "."));
    if (Number.isFinite(d1) && Number.isFinite(d2)) {
      return { min: fmt(nom + Math.min(d1, d2)), max: fmt(nom + Math.max(d1, d2)) };
    }
  }
  const mSingle = tClean.match(/^([+-]\s*\d+(?:[.,]\d+)?)$/);
  if (mSingle) {
    const d = Number(mSingle[1].replace(/\s+/g, "").replace(",", "."));
    if (Number.isFinite(d)) {
      return { min: fmt(nom + Math.min(0, d)), max: fmt(nom + Math.max(0, d)) };
    }
  }
  return { min: "", max: "" };
}

export const FinalPreviewPage: React.FC<FinalPreviewPageProps> = ({ job, onJobUpdated }) => {
  const [pageNumber, setPageNumber] = useState(1);
  const [pageCount, setPageCount] = useState(1);
  const [scale, setScale] = useState(0.95);
  const [approving, setApproving] = useState(false);
  const [savingMeta, setSavingMeta] = useState(false);
  const [savingRows, setSavingRows] = useState(false);
  const [applyingIso, setApplyingIso] = useState(false);
  const [showMetaEditor, setShowMetaEditor] = useState(false);
  const [editReportMode, setEditReportMode] = useState(true);
  const [drawingOrientation, setDrawingOrientation] = useState<OrientationOption>("landscape");
  const [reportOrientation, setReportOrientation] = useState<OrientationOption>("portrait");
  const [reportViewMode, setReportViewMode] = useState<"table" | "pdf">("table");
  const [reportPageNumber, setReportPageNumber] = useState(1);
  const [reportPageCount, setReportPageCount] = useState(1);
  const [isoChoice, setIsoChoice] = useState<string>(
    job.general_tolerance_standard || "DIN ISO 2768-mK"
  );
  const [metaDraft, setMetaDraft] = useState<ReportMetadata>({
    ...EMPTY_META,
    ...(job.report_metadata || {}),
  });
  const [rowDrafts, setRowDrafts] = useState<ReportRow[]>(job.report_rows || []);
  const [rowsDirty, setRowsDirty] = useState(false);

  useEffect(() => {
    setMetaDraft({ ...EMPTY_META, ...(job.report_metadata || {}) });
    setRowDrafts(job.report_rows || []);
    setRowsDirty(false);
    if (job.general_tolerance_standard) {
      setIsoChoice(job.general_tolerance_standard);
    }
  }, [job.job_id, job.updated_at, job.report_rows, job.general_tolerance_standard]);

  const handleApprove = async () => {
    setApproving(true);
    try {
      const updated = await approveJob(job.job_id);
      onJobUpdated(updated);
    } finally {
      setApproving(false);
    }
  };

  const handleSaveMeta = async (e: React.FormEvent) => {
    e.preventDefault();
    setSavingMeta(true);
    try {
      const updated = await updateReportMetadata(job.job_id, metaDraft);
      onJobUpdated(updated);
      setShowMetaEditor(false);
    } finally {
      setSavingMeta(false);
    }
  };

  const handleCellChange = (
    idx: number,
    field: keyof ReportRow,
    val: string
  ) => {
    setRowDrafts((prev) =>
      prev.map((row, i) => {
        if (i !== idx) return row;
        const nextRow = { ...row, [field]: val };
        if (field === "tolerance" || field === "specification") {
          const { min, max } = computeLiveMinMax(nextRow.specification, nextRow.tolerance);
          nextRow.min_limit = min;
          nextRow.max_limit = max;
        }
        return nextRow;
      })
    );
    setRowsDirty(true);
  };

  const handleSaveRows = async () => {
    setSavingRows(true);
    try {
      const updated = await updateReportRows(job.job_id, rowDrafts);
      setRowsDirty(false);
      onJobUpdated(updated);
    } finally {
      setSavingRows(false);
    }
  };

  const handleApplyIso = async () => {
    setApplyingIso(true);
    try {
      const updated = await applyIso2768Standard(job.job_id, isoChoice);
      onJobUpdated(updated);
    } finally {
      setApplyingIso(false);
    }
  };

  return (
    <div>
      {/* Validation Summary Bar */}
      <div className="stats-grid">
        <div className="stat-card accent">
          <div className="stat-label">Total Characteristics (1..N)</div>
          <div className="stat-value">
            {job.validation.total_characteristics || job.report_rows.length}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">ISO 2768 Standard</div>
          <div className="stat-value" style={{ fontSize: 16 }}>
            {job.general_tolerance_standard || "Not specified"}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">T-Prefixed IDs / Dupes</div>
          <div className="stat-value">
            {job.validation.t_prefixed_ids ?? 0} / {job.validation.duplicate_ids.length}
          </div>
        </div>
        <div className="stat-card accent">
          <div className="stat-label">Overlapping Balloons</div>
          <div className="stat-value">{job.validation.overlapping_balloons}</div>
        </div>
      </div>

      {job.validation.warnings.length > 0 && (
        <div className="alert-warn">
          <strong>Validation Warnings:</strong> {job.validation.warnings.join(" | ")}
        </div>
      )}

      {/* Export Controls & ISO 2768 Apply */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ marginBottom: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <FileCheck2 size={20} color="var(--abb-red)" />
            <div>
              <h2 className="card-title">Export, Editable Report &amp; ISO 2768</h2>
              <div className="card-subtitle">
                1 = Material, 2 = Surface Code, 3 = Surface Treatment, 4..N = Dimensions &amp; Specs
              </div>
            </div>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
            <select
              className="input-inline"
              style={{ width: 150 }}
              value={isoChoice}
              onChange={(e) => setIsoChoice(e.target.value)}
            >
              {ISO2768_OPTIONS.map((opt) => (
                <option key={opt} value={opt}>
                  {opt}
                </option>
              ))}
            </select>
            <button
              className="btn btn-sm"
              disabled={applyingIso}
              onClick={handleApplyIso}
              title="Populate Tolerance column using selected DIN ISO 2768 class"
            >
              Apply ISO 2768
            </button>
            <button
              className="btn"
              onClick={() => setShowMetaEditor((v) => !v)}
            >
              {showMetaEditor ? "Hide Header/Footer" : "Edit Header / Footer"}
            </button>
            <button
              className={`btn ${job.approved ? "btn-dark" : ""}`}
              disabled={approving || job.approved}
              onClick={handleApprove}
            >
              <CheckCircle2 size={15} /> {job.approved ? "Approved for Export" : "Approve Output"}
            </button>
            <div style={{ display: "flex", alignItems: "center", gap: 4, border: "1px solid var(--border)", borderRadius: 4, padding: "2px 6px", background: "var(--bg-subtle)" }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: "var(--text-muted)", marginRight: 2 }}>Drawing:</span>
              <button
                type="button"
                className={`btn btn-sm ${drawingOrientation === "landscape" ? "btn-dark" : ""}`}
                onClick={() => setDrawingOrientation("landscape")}
              >
                Landscape
              </button>
              <button
                type="button"
                className={`btn btn-sm ${drawingOrientation === "portrait" ? "btn-dark" : ""}`}
                onClick={() => setDrawingOrientation("portrait")}
              >
                Portrait
              </button>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: 4, border: "1px solid var(--border)", borderRadius: 4, padding: "2px 6px", background: "var(--bg-subtle)" }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: "var(--text-muted)", marginRight: 2 }}>Report:</span>
              <button
                type="button"
                className={`btn btn-sm ${reportOrientation === "portrait" ? "btn-dark" : ""}`}
                onClick={() => setReportOrientation("portrait")}
              >
                Portrait
              </button>
              <button
                type="button"
                className={`btn btn-sm ${reportOrientation === "landscape" ? "btn-dark" : ""}`}
                onClick={() => setReportOrientation("landscape")}
              >
                Landscape
              </button>
            </div>
            <a
              className="btn btn-primary"
              href={getExportPdfUrl(job.job_id, "combined", job.updated_at, {
                drawingOrientation,
                reportOrientation,
              })}
              download
            >
              <Download size={15} /> Combined PDF
            </a>
            <a
              className="btn"
              href={getExportPdfUrl(job.job_id, "ballooned_drawing", job.updated_at, {
                drawingOrientation,
              })}
              download
            >
              <Download size={15} /> Ballooned Drawing ({drawingOrientation === "landscape" ? "Landscape" : "Portrait"})
            </a>
            <a
              className="btn"
              href={getExportPdfUrl(job.job_id, "inspection_report", job.updated_at, {
                reportOrientation,
              })}
              download
            >
              <Download size={15} /> Report PDF ({reportOrientation === "portrait" ? "Portrait" : "Landscape"})
            </a>
            {job.outputs?.inspection_report_xlsx && (
              <a
                className="btn btn-dark"
                href={getExportPdfUrl(job.job_id, "inspection_report_xlsx", job.updated_at)}
                download
              >
                <FileSpreadsheet size={15} /> Excel (.xlsx)
              </a>
            )}
          </div>
        </div>

        {showMetaEditor && (
          <form
            onSubmit={handleSaveMeta}
            style={{
              marginTop: 14,
              paddingTop: 14,
              borderTop: "1px solid var(--border)",
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(210px, 1fr))",
              gap: 10,
            }}
          >
            {(
              [
                ["supplier_name", "Supplier Name"],
                ["po_no", "P.O. No."],
                ["po_date", "P.O. Date"],
                ["drg_no", "Drg. No."],
                ["rev_no", "REV. NO."],
                ["inv_no", "Inv. No."],
                ["inv_date", "Inv. Date"],
                ["description", "Description"],
                ["inspection_plan", "Inspection Plan"],
                ["remarks", "Remarks"],
                ["next_process", "Next Process"],
                ["conclusion", "Conclusion"],
                ["qty_offered", "Qty. Offered (Lot Size)"],
                ["qty_checked", "Qty Checked"],
                ["qty_accepted", "Qty. Accepted"],
                ["qty_rejected", "Qty. Rejected"],
                ["vendor_representative", "Vendor Representative"],
                ["abb_representative", "ABB Representative"],
              ] as [keyof ReportMetadata, string][]
            ).map(([k, label]) => (
              <label key={k} style={{ display: "flex", flexDirection: "column", fontSize: 11, fontWeight: 600 }}>
                {label}
                <input
                  className="input-inline"
                  value={metaDraft[k] || ""}
                  placeholder="Blank unless applicable"
                  onChange={(e) => setMetaDraft({ ...metaDraft, [k]: e.target.value })}
                />
              </label>
            ))}
            <div style={{ gridColumn: "1 / -1", display: "flex", justifyContent: "flex-end", gap: 8 }}>
              <button type="submit" className="btn btn-primary btn-sm" disabled={savingMeta}>
                <Save size={13} /> Save Header / Footer &amp; Regenerate
              </button>
            </div>
          </form>
        )}
      </div>

      {/* Side-by-Side Ballooned Drawing + Editable 12-Column ABB Inspection Report */}
      <div className="split-layout">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Ballooned Production Drawing</h2>
            <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
              <button
                type="button"
                className={`btn btn-sm ${drawingOrientation === "landscape" ? "btn-dark" : ""}`}
                onClick={() => setDrawingOrientation("landscape")}
              >
                Landscape
              </button>
              <button
                type="button"
                className={`btn btn-sm ${drawingOrientation === "portrait" ? "btn-dark" : ""}`}
                onClick={() => setDrawingOrientation("portrait")}
              >
                Portrait
              </button>
              {pageCount > 1 && (
                <>
                  <button className="btn btn-sm" disabled={pageNumber <= 1} onClick={() => setPageNumber((p) => p - 1)}>
                    Prev
                  </button>
                  <span style={{ fontSize: 12 }}>
                    {pageNumber}/{pageCount}
                  </span>
                  <button className="btn btn-sm" disabled={pageNumber >= pageCount} onClick={() => setPageNumber((p) => p + 1)}>
                    Next
                  </button>
                </>
              )}
              <button className="btn btn-sm" onClick={() => setScale((s) => Math.max(0.5, +(s - 0.15).toFixed(2)))}>
                -
              </button>
              <button className="btn btn-sm" onClick={() => setScale((s) => Math.min(2.0, +(s + 0.15).toFixed(2)))}>
                +
              </button>
            </div>
          </div>

          <PdfViewer
            src={getExportPdfUrl(job.job_id, "ballooned_drawing", job.updated_at, {
              drawingOrientation,
            })}
            pageNumber={pageNumber}
            onPageCount={setPageCount}
            scale={scale}
            showBalloons={false}
          />
        </div>

        <div className="card">
          <div className="report-qa-header">
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", width: "100%", flexWrap: "wrap", gap: 8 }}>
              <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
                <img src="/abb-logo.svg" alt="ABB" className="abb-logo" style={{ height: 22 }} />
                <div>
                  <h2 className="card-title">INSPECTION REPORT</h2>
                  <div className="card-subtitle">
                    Fill measurements &amp; remarks directly below and save to PDF / Excel
                  </div>
                </div>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: 6, flexWrap: "wrap" }}>
                <button
                  type="button"
                  className={`btn btn-sm ${reportOrientation === "portrait" ? "btn-dark" : ""}`}
                  onClick={() => {
                    setReportOrientation("portrait");
                    setReportPageNumber(1);
                  }}
                >
                  Portrait
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${reportOrientation === "landscape" ? "btn-dark" : ""}`}
                  onClick={() => {
                    setReportOrientation("landscape");
                    setReportPageNumber(1);
                  }}
                >
                  Landscape
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${reportViewMode === "pdf" ? "btn-dark" : ""}`}
                  onClick={() => setReportViewMode((m) => (m === "table" ? "pdf" : "table"))}
                >
                  {reportViewMode === "pdf" ? "Edit Table" : "Preview PDF"}
                </button>
                {reportViewMode === "pdf" && reportPageCount > 1 && (
                  <>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={reportPageNumber <= 1}
                      onClick={() => setReportPageNumber((p) => p - 1)}
                    >
                      Prev
                    </button>
                    <span style={{ fontSize: 12 }}>
                      {reportPageNumber}/{reportPageCount}
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm"
                      disabled={reportPageNumber >= reportPageCount}
                      onClick={() => setReportPageNumber((p) => p + 1)}
                    >
                      Next
                    </button>
                  </>
                )}
                {reportViewMode === "table" && (
                  <>
                    <button
                      className={`btn btn-sm ${editReportMode ? "btn-dark" : ""}`}
                      onClick={() => setEditReportMode((v) => !v)}
                    >
                      <Edit3 size={13} /> {editReportMode ? "Inline Edit On" : "View Only"}
                    </button>
                    <button
                      className="btn btn-sm btn-primary"
                      disabled={savingRows || !rowsDirty}
                      onClick={handleSaveRows}
                    >
                      <Save size={13} /> {savingRows ? "Saving..." : rowsDirty ? "Save Report Changes*" : "Report Saved"}
                    </button>
                  </>
                )}
              </div>
            </div>
          </div>

          <div className="report-meta-grid">
            <div>
              <div className="report-meta-label">Supplier Name</div>
              <div className="report-meta-val">{metaDraft.supplier_name || "—"}</div>
            </div>
            <div>
              <div className="report-meta-label">P.O. No. / Dt</div>
              <div className="report-meta-val">{metaDraft.po_no || "—"}</div>
            </div>
            <div>
              <div className="report-meta-label">Drg. No. / REV. NO.</div>
              <div className="report-meta-val">
                {metaDraft.drg_no || "—"} {metaDraft.rev_no ? `(${metaDraft.rev_no})` : ""}
              </div>
            </div>
            <div>
              <div className="report-meta-label">Inv. No. / Dt</div>
              <div className="report-meta-val">{metaDraft.inv_no || "—"}</div>
            </div>
            <div style={{ gridColumn: "span 2" }}>
              <div className="report-meta-label">Description</div>
              <div className="report-meta-val">{metaDraft.description || "—"}</div>
            </div>
          </div>

          {reportViewMode === "pdf" ? (
            <PdfViewer
              src={getExportPdfUrl(job.job_id, "inspection_report", job.updated_at, {
                reportOrientation,
              })}
              pageNumber={reportPageNumber}
              onPageCount={setReportPageCount}
              scale={scale}
              showBalloons={false}
            />
          ) : (
          <div className="table-wrap" style={{ maxHeight: "64vh", overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th rowSpan={2}>SR. NO.</th>
                  <th rowSpan={2}>Parameter</th>
                  <th rowSpan={2}>Specification</th>
                  <th colSpan={3} style={{ textAlign: "center" }}>Tolerance</th>
                  <th rowSpan={2}>Checking Method</th>
                  <th colSpan={5} style={{ textAlign: "center" }}>Actual Dimension</th>
                  <th rowSpan={2}>Supplier Remark</th>
                  <th rowSpan={2}>ABB Remark</th>
                </tr>
                <tr>
                  <th style={{ textAlign: "center" }}>Tol</th>
                  <th style={{ textAlign: "center" }}>Min</th>
                  <th style={{ textAlign: "center" }}>Max</th>
                  <th style={{ textAlign: "center" }}>1</th>
                  <th style={{ textAlign: "center" }}>2</th>
                  <th style={{ textAlign: "center" }}>3</th>
                  <th style={{ textAlign: "center" }}>4</th>
                  <th style={{ textAlign: "center" }}>5</th>
                </tr>
              </thead>
              <tbody>
                {rowDrafts.map((r, idx) => (
                  <tr
                    key={`${r.sr_no}-${idx}`}
                    style={r.is_critical ? { background: "#fff5f5" } : undefined}
                  >
                    <td style={{ textAlign: "center" }}>
                      <strong style={{ color: r.is_critical ? "var(--abb-red)" : "var(--balloon-orange)" }}>
                        {r.is_critical ? `◆ ${r.sr_no}` : r.sr_no}
                      </strong>
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 115 }}
                          value={r.parameter}
                          onChange={(e) => handleCellChange(idx, "parameter", e.target.value)}
                        />
                      ) : (
                        r.parameter
                      )}
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 130, fontWeight: 600 }}
                          value={r.specification}
                          onChange={(e) => handleCellChange(idx, "specification", e.target.value)}
                        />
                      ) : (
                        <strong>{r.specification}</strong>
                      )}
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 100 }}
                          value={r.tolerance}
                          onChange={(e) => handleCellChange(idx, "tolerance", e.target.value)}
                        />
                      ) : (
                        r.tolerance
                      )}
                    </td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                      {r.min_limit || "—"}
                    </td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 12 }}>
                      {r.max_limit || "—"}
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 125 }}
                          value={r.checking_method}
                          onChange={(e) => handleCellChange(idx, "checking_method", e.target.value)}
                        />
                      ) : (
                        r.checking_method
                      )}
                    </td>
                    {(["actual_dim_1", "actual_dim_2", "actual_dim_3", "actual_dim_4", "actual_dim_5"] as (keyof ReportRow)[]).map(
                      (col) => (
                        <td key={col}>
                          {editReportMode ? (
                            <input
                              className="input-inline"
                              style={{ width: 58, textAlign: "center" }}
                              value={String(r[col] || "")}
                              onChange={(e) => handleCellChange(idx, col, e.target.value)}
                            />
                          ) : (
                            r[col]
                          )}
                        </td>
                      )
                    )}
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 95 }}
                          value={r.supplier_remark}
                          onChange={(e) => handleCellChange(idx, "supplier_remark", e.target.value)}
                        />
                      ) : (
                        r.supplier_remark
                      )}
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 95 }}
                          value={r.abb_remark}
                          onChange={(e) => handleCellChange(idx, "abb_remark", e.target.value)}
                        />
                      ) : (
                        r.abb_remark
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          )}
        </div>
      </div>
    </div>
  );
};
