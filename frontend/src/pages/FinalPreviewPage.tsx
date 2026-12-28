import React, { useEffect, useState } from "react";
import { CheckCircle2, Download, Edit3, FileCheck2, FileSpreadsheet, Save } from "lucide-react";
import { JobRecord, ReportMetadata, ReportRow } from "../types";
import { PdfViewer } from "../components/PdfViewer";
import {
  OrientationOption,
  applyIso2768Standard,
  approveJob,
  getExportPdfUrl,
  updateBalloonSize,
  updateReportMetadata,
  updateReportRows,
} from "../api";

const ANGLE_CHECKING_OPTIONS = ["Angle Protractor", "CMM", "Profile Projector"];

function isAngleReportRow(r: ReportRow): boolean {
  const u = (r.unit || "").toLowerCase();
  const p = (r.parameter || "").toLowerCase();
  const s = r.specification || "";
  return u === "degree" || u === "deg" || p.includes("angular") || s.includes("°");
}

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

function computeLiveMinMax(spec: string, tol: string, parameter?: string): { min: string; max: string } {
  const s = (spec || "").trim();
  const t = (tol || "").trim();
  if (!s || !t) return { min: "", max: "" };
  const pLow = (parameter || "").toLowerCase();
  if (
    pLow.includes("material") ||
    pLow.includes("surface") ||
    pLow.includes("roughness") ||
    pLow.includes("special") ||
    pLow.includes("gd&t") ||
    pLow.includes("thread") ||
    pLow.includes("reference")
  ) {
    return { min: "", max: "" };
  }

  const tClean = t
    .replace(/\(?\b(?:DIN\s*)?ISO\s*2768[^)]*\)?/gi, "")
    .replace(/\bmm\b/gi, "")
    .replace(/[°º]/g, "")
    .trim();

  const applyTol = (nom: number): { min: string; max: string } => {
    const fmt = (n: number) => {
      const r = Math.round(n * 10000) / 10000;
      return Number.isInteger(r) ? r.toString() : r.toString();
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
  };

  if (pLow.includes("slot") || /^slot\b/i.test(s)) {
    const mSlot = s.match(/(\d+(?:[.,]\d+)?)\s*[x×]\s*(\d+(?:[.,]\d+)?)/i);
    if (mSlot) {
      const a = Number(mSlot[1].replace(",", "."));
      const b = Number(mSlot[2].replace(",", "."));
      if (Number.isFinite(a) && Number.isFinite(b)) {
        const r1 = applyTol(a);
        const r2 = applyTol(b);
        if (r1.min && r2.min) {
          return { min: `${r1.min} x ${r2.min}`, max: `${r1.max} x ${r2.max}` };
        }
      }
    }
  }

  const cleanedSpec = s.replace(/^\s*\d+\s*[x×]\s*/i, "");
  const mNom = cleanedSpec.match(/(\d+(?:[.,]\d+)?)/);
  if (!mNom) return { min: "", max: "" };
  const nom = Number(mNom[1].replace(",", "."));
  if (!Number.isFinite(nom)) return { min: "", max: "" };
  return applyTol(nom);
}

function parseScalarValue(raw: string): number | null {
  const s = (raw || "").trim();
  if (!s) return null;
  const mDm = s.match(/^(-?)(\d+)\s*[°º]\s*(\d+)\s*['′]$/);
  if (mDm) {
    const sign = mDm[1] === "-" ? -1 : 1;
    return sign * (Number(mDm[2]) + Number(mDm[3]) / 60);
  }
  const mNum = s.match(/(-?\d+(?:[.,]\d+)?)/);
  if (!mNum) return null;
  const v = Number(mNum[1].replace(",", "."));
  return Number.isFinite(v) ? v : null;
}

function evaluateLiveSupplierRemark(row: ReportRow): string | null {
  if (row.not_measurable) return "";
  const minS = (row.min_limit || "").trim();
  const maxS = (row.max_limit || "").trim();
  if (!minS || !maxS) return null;

  const actuals = [
    row.actual_dim_1,
    row.actual_dim_2,
    row.actual_dim_3,
    row.actual_dim_4,
    row.actual_dim_5,
  ]
    .map((v) => String(v || "").trim())
    .filter(Boolean);

  if (actuals.length === 0) return "";

  const mSlotMin = minS.match(/(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)/i);
  const mSlotMax = maxS.match(/(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)/i);
  if (mSlotMin && mSlotMax) {
    const lo1 = Number(mSlotMin[1].replace(",", "."));
    const lo2 = Number(mSlotMin[2].replace(",", "."));
    const hi1 = Number(mSlotMax[1].replace(",", "."));
    const hi2 = Number(mSlotMax[2].replace(",", "."));
    let checked = 0;
    for (const raw of actuals) {
      const mVal = raw.match(/(-?\d+(?:[.,]\d+)?)\s*[x×]\s*(-?\d+(?:[.,]\d+)?)/i);
      if (mVal) {
        checked += 1;
        const v1 = Number(mVal[1].replace(",", "."));
        const v2 = Number(mVal[2].replace(",", "."));
        if (v1 < lo1 - 1e-9 || v1 > hi1 + 1e-9 || v2 < lo2 - 1e-9 || v2 > hi2 + 1e-9) {
          return "Not Okay";
        }
      } else {
        const single = parseScalarValue(raw);
        if (single !== null) {
          checked += 1;
          if (single < lo1 - 1e-9 || single > hi1 + 1e-9) return "Not Okay";
        }
      }
    }
    return checked > 0 ? "Okay" : null;
  }

  let lo = parseScalarValue(minS);
  let hi = parseScalarValue(maxS);
  if (lo === null || hi === null) return null;
  if (lo > hi) [lo, hi] = [hi, lo];

  let checked = 0;
  for (const raw of actuals) {
    const val = parseScalarValue(raw);
    if (val === null) continue;
    checked += 1;
    if (val < lo - 1e-9 || val > hi + 1e-9) {
      return "Not Okay";
    }
  }
  return checked > 0 ? "Okay" : null;
}

function getRemarkStyle(remark: string): React.CSSProperties {
  const low = (remark || "").trim().toLowerCase();
  if (low === "okay" || low === "ok") {
    return {
      color: "#15803d",
      background: "#dcfce7",
      borderColor: "#86efac",
      fontWeight: 700,
    };
  }
  if (low === "not okay" || low === "not ok") {
    return {
      color: "#dc2626",
      background: "#fee2e2",
      borderColor: "#fca5a5",
      fontWeight: 700,
    };
  }
  return {};
}

const ACTUAL_DIM_FIELDS: (keyof ReportRow)[] = [
  "actual_dim_1",
  "actual_dim_2",
  "actual_dim_3",
  "actual_dim_4",
  "actual_dim_5",
];

function parseBoundScalar(raw: string): number | null {
  const s = (raw || "").trim().replace(/(\d),(\d)/g, "$1.$2").replace(/[\u2212\u2013−–]/g, "-");
  if (!s) return null;
  const dm = s.match(/^([+-]?\d+)\s*[°º]\s*(\d+)\s*['′]$/);
  if (dm) {
    const d = parseInt(dm[1], 10);
    const m = parseInt(dm[2], 10);
    return d < 0 ? d - m / 60.0 : d + m / 60.0;
  }
  const nm = s.match(/([+-]?\d+(?:\.\d+)?)/);
  return nm ? Number(nm[1]) : null;
}

function evaluateReadingAgainstRow(row: ReportRow, latestRaw: string): "OK" | "NOT OK" | null {
  const valStr = (latestRaw || "").trim();
  if (!valStr) return null;
  const minStr = (row.min_limit || "").trim();
  const maxStr = (row.max_limit || "").trim();
  if (!minStr || !maxStr) return null;

  if (minStr.toLowerCase().includes("x") && maxStr.toLowerCase().includes("x")) {
    const loParts = minStr.split(/\s*[x×]\s*/i).map(parseBoundScalar);
    const hiParts = maxStr.split(/\s*[x×]\s*/i).map(parseBoundScalar);
    const vParts = valStr.split(/\s*[x×]\s*/i).map(parseBoundScalar);
    if (
      loParts.length >= 2 &&
      hiParts.length >= 2 &&
      loParts[0] !== null &&
      loParts[1] !== null &&
      hiParts[0] !== null &&
      hiParts[1] !== null
    ) {
      if (vParts.length >= 2 && vParts[0] !== null && vParts[1] !== null) {
        const ok =
          vParts[0] >= loParts[0] - 1e-9 &&
          vParts[0] <= hiParts[0] + 1e-9 &&
          vParts[1] >= loParts[1] - 1e-9 &&
          vParts[1] <= hiParts[1] + 1e-9;
        return ok ? "OK" : "NOT OK";
      }
      if (vParts.length === 1 && vParts[0] !== null) {
        return vParts[0] >= loParts[0] - 1e-9 && vParts[0] <= hiParts[0] + 1e-9 ? "OK" : "NOT OK";
      }
    }
    return null;
  }

  const lo = parseBoundScalar(minStr);
  const hi = parseBoundScalar(maxStr);
  const v = parseBoundScalar(valStr);
  if (lo === null || hi === null || v === null) return null;
  const loB = Math.min(lo, hi);
  const hiB = Math.max(lo, hi);
  return v >= loB - 1e-9 && v <= hiB + 1e-9 ? "OK" : "NOT OK";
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
  const [metaDirty, setMetaDirty] = useState(false);
  const [rowDrafts, setRowDrafts] = useState<ReportRow[]>(job.report_rows || []);
  const [rowsDirty, setRowsDirty] = useState(false);
  const [saveNotice, setSaveNotice] = useState<{ kind: "ok" | "err"; text: string } | null>(null);

  const normalizeMeta = (raw?: Partial<ReportMetadata> | null): ReportMetadata => {
    const merged = { ...EMPTY_META, ...(raw || {}) };
    return {
      ...merged,
      po_no: merged.po_no || "NA",
      po_date: merged.po_date || "NA",
      drg_no: merged.drg_no || "NA",
      rev_no: merged.rev_no || "NA",
      inv_no: merged.inv_no || "NA",
      inv_date: merged.inv_date || "NA",
      description: merged.description || "NA",
      inspection_plan: merged.inspection_plan || "NA",
    };
  };

  useEffect(() => {
    setMetaDraft(normalizeMeta(job.report_metadata));
    setMetaDirty(false);
    const hydrated = (job.report_rows || []).map((row) => {
      const next = { ...row };
      if ((!next.min_limit || !next.max_limit) && next.specification && next.tolerance) {
        const { min, max } = computeLiveMinMax(next.specification, next.tolerance, next.parameter);
        if (min && max) {
          next.min_limit = next.min_limit || min;
          next.max_limit = next.max_limit || max;
        }
      }
      const autoRem = evaluateLiveSupplierRemark(next);
      if (autoRem !== null) {
        next.supplier_remark = autoRem;
      }
      return next;
    });
    setRowDrafts(hydrated);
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

  const handleMetaFieldChange = (field: keyof ReportMetadata, val: string) => {
    setMetaDraft((prev) => ({ ...prev, [field]: val }));
    setMetaDirty(true);
  };

  const handleSaveMeta = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    setSavingMeta(true);
    setSaveNotice(null);
    try {
      const updated = await updateReportMetadata(job.job_id, metaDraft);
      setMetaDirty(false);
      onJobUpdated(updated);
      setShowMetaEditor(false);
      setSaveNotice({ kind: "ok", text: "Header / Footer metadata saved to PDF & Excel." });
    } catch (err) {
      setSaveNotice({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to save header metadata.",
      });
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
        const nextRow: ReportRow = { ...row, [field]: val };
        if (field === "tolerance" || field === "specification" || !nextRow.min_limit || !nextRow.max_limit) {
          const { min, max } = computeLiveMinMax(nextRow.specification, nextRow.tolerance, nextRow.parameter);
          if (field === "tolerance" || field === "specification" || (min && max)) {
            nextRow.min_limit = min;
            nextRow.max_limit = max;
          }
        }
        if (
          !nextRow.not_measurable &&
          (ACTUAL_DIM_FIELDS.includes(field) ||
            field === "tolerance" ||
            field === "specification" ||
            field === "min_limit" ||
            field === "max_limit")
        ) {
          const autoRem = evaluateLiveSupplierRemark(nextRow);
          if (autoRem !== null) {
            nextRow.supplier_remark = autoRem;
          }
        }
        return nextRow;
      })
    );
    setRowsDirty(true);
  };

  const handleToggleNotMeasurable = (idx: number) => {
    setRowDrafts((prev) =>
      prev.map((row, i) => {
        if (i !== idx) return row;
        const nextNm = !row.not_measurable;
        const curRem = (row.supplier_remark || "").trim().toUpperCase();
        return {
          ...row,
          not_measurable: nextNm,
          actual_dim_1: nextNm ? "" : row.actual_dim_1,
          actual_dim_2: nextNm ? "" : row.actual_dim_2,
          actual_dim_3: nextNm ? "" : row.actual_dim_3,
          actual_dim_4: nextNm ? "" : row.actual_dim_4,
          actual_dim_5: nextNm ? "" : row.actual_dim_5,
          supplier_remark:
            nextNm && (curRem === "OK" || curRem === "NOT OK") ? "" : row.supplier_remark,
        };
      })
    );
    setRowsDirty(true);
  };

  const handleSaveRows = async () => {
    setSavingRows(true);
    setSaveNotice(null);
    try {
      let latest = job;
      if (metaDirty) {
        latest = await updateReportMetadata(job.job_id, metaDraft);
        setMetaDirty(false);
      }
      latest = await updateReportRows(job.job_id, rowDrafts);
      setRowsDirty(false);
      onJobUpdated(latest);
      setSaveNotice({ kind: "ok", text: "Report saved & PDF / Excel regenerated." });
    } catch (err) {
      setSaveNotice({
        kind: "err",
        text: err instanceof Error ? err.message : "Failed to save report changes.",
      });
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
              <div style={{ display: "inline-flex", alignItems: "center", gap: 4, border: "1px solid var(--border)", borderRadius: 4, padding: "2px 6px", background: "var(--bg-subtle)" }}>
                <span style={{ fontSize: 11, fontWeight: 600, color: "var(--text-muted)" }}>Balloon:</span>
                <button
                  type="button"
                  className="btn btn-sm"
                  title="Decrease balloon size"
                  disabled={(job.balloon_scale ?? 1.0) <= 0.6}
                  onClick={async () => {
                    const next = Math.max(0.5, +((job.balloon_scale ?? 1.0) - 0.1).toFixed(2));
                    const updated = await updateBalloonSize(job.job_id, next);
                    onJobUpdated(updated);
                  }}
                >
                  -
                </button>
                <span style={{ fontSize: 11, minWidth: 34, textAlign: "center" }}>
                  {Math.round((job.balloon_scale ?? 1.0) * 100)}%
                </span>
                <button
                  type="button"
                  className="btn btn-sm"
                  title="Increase balloon size"
                  disabled={(job.balloon_scale ?? 1.0) >= 2.0}
                  onClick={async () => {
                    const next = Math.min(2.0, +((job.balloon_scale ?? 1.0) + 0.1).toFixed(2));
                    const updated = await updateBalloonSize(job.job_id, next);
                    onJobUpdated(updated);
                  }}
                >
                  +
                </button>
              </div>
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
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={savingRows || savingMeta}
                      onClick={handleSaveRows}
                      title="Save table & header edits and regenerate PDF / Excel"
                    >
                      <Save size={13} />{" "}
                      {savingRows || savingMeta
                        ? "Saving..."
                        : rowsDirty || metaDirty
                        ? "Save Report Changes*"
                        : "Save Report"}
                    </button>
                  </>
                )}
              </div>
            </div>
            {saveNotice && (
              <div
                style={{
                  marginTop: 8,
                  padding: "6px 10px",
                  borderRadius: 4,
                  fontSize: 12,
                  fontWeight: 600,
                  background: saveNotice.kind === "ok" ? "#dcfce7" : "#fee2e2",
                  color: saveNotice.kind === "ok" ? "#15803d" : "#dc2626",
                  border: `1px solid ${saveNotice.kind === "ok" ? "#86efac" : "#fca5a5"}`,
                }}
              >
                {saveNotice.text}
              </div>
            )}
          </div>

          <div className="report-meta-grid">
            <div>
              <div className="report-meta-label">Supplier Name</div>
              {editReportMode ? (
                <input
                  className="input-inline"
                  style={{ width: "100%", marginTop: 2 }}
                  placeholder="Enter supplier name..."
                  value={metaDraft.supplier_name}
                  onChange={(e) => handleMetaFieldChange("supplier_name", e.target.value)}
                />
              ) : (
                <div className="report-meta-val">{metaDraft.supplier_name || "NA"}</div>
              )}
            </div>
            <div>
              <div className="report-meta-label">P.O. No. / Dt</div>
              {editReportMode ? (
                <div style={{ display: "flex", gap: 4, marginTop: 2 }}>
                  <input
                    className="input-inline"
                    style={{ width: "60%" }}
                    placeholder="NA"
                    value={metaDraft.po_no}
                    onChange={(e) => handleMetaFieldChange("po_no", e.target.value)}
                  />
                  <input
                    className="input-inline"
                    style={{ width: "40%" }}
                    placeholder="NA"
                    value={metaDraft.po_date}
                    onChange={(e) => handleMetaFieldChange("po_date", e.target.value)}
                  />
                </div>
              ) : (
                <div className="report-meta-val">
                  {metaDraft.po_no || "NA"}{metaDraft.po_date && metaDraft.po_date !== "NA" ? ` (${metaDraft.po_date})` : ""}
                </div>
              )}
            </div>
            <div>
              <div className="report-meta-label">Drg. No. / REV. NO.</div>
              {editReportMode ? (
                <div style={{ display: "flex", gap: 4, marginTop: 2 }}>
                  <input
                    className="input-inline"
                    style={{ width: "68%" }}
                    placeholder="NA"
                    value={metaDraft.drg_no}
                    onChange={(e) => handleMetaFieldChange("drg_no", e.target.value)}
                  />
                  <input
                    className="input-inline"
                    style={{ width: "32%" }}
                    placeholder="NA"
                    value={metaDraft.rev_no}
                    onChange={(e) => handleMetaFieldChange("rev_no", e.target.value)}
                  />
                </div>
              ) : (
                <div className="report-meta-val">
                  {metaDraft.drg_no || "NA"} ({metaDraft.rev_no || "NA"})
                </div>
              )}
            </div>
            <div>
              <div className="report-meta-label">Inv. No. / Dt</div>
              {editReportMode ? (
                <div style={{ display: "flex", gap: 4, marginTop: 2 }}>
                  <input
                    className="input-inline"
                    style={{ width: "60%" }}
                    placeholder="NA"
                    value={metaDraft.inv_no}
                    onChange={(e) => handleMetaFieldChange("inv_no", e.target.value)}
                  />
                  <input
                    className="input-inline"
                    style={{ width: "40%" }}
                    placeholder="NA"
                    value={metaDraft.inv_date}
                    onChange={(e) => handleMetaFieldChange("inv_date", e.target.value)}
                  />
                </div>
              ) : (
                <div className="report-meta-val">
                  {metaDraft.inv_no || "NA"}{metaDraft.inv_date && metaDraft.inv_date !== "NA" ? ` (${metaDraft.inv_date})` : ""}
                </div>
              )}
            </div>
            <div>
              <div className="report-meta-label">Description</div>
              {editReportMode ? (
                <input
                  className="input-inline"
                  style={{ width: "100%", marginTop: 2 }}
                  placeholder="NA"
                  value={metaDraft.description}
                  onChange={(e) => handleMetaFieldChange("description", e.target.value)}
                />
              ) : (
                <div className="report-meta-val">{metaDraft.description || "NA"}</div>
              )}
            </div>
            <div style={{ display: "flex", alignItems: "flex-end", justifyContent: "space-between", gap: 6 }}>
              <div style={{ flex: 1 }}>
                <div className="report-meta-label">Inspection Plan</div>
                {editReportMode ? (
                  <input
                    className="input-inline"
                    style={{ width: "100%", marginTop: 2 }}
                    placeholder="NA"
                    value={metaDraft.inspection_plan}
                    onChange={(e) => handleMetaFieldChange("inspection_plan", e.target.value)}
                  />
                ) : (
                  <div className="report-meta-val">{metaDraft.inspection_plan || "NA"}</div>
                )}
              </div>
              {metaDirty && (
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={savingMeta}
                  onClick={() => handleSaveMeta()}
                >
                  <Save size={12} /> {savingMeta ? "Saving..." : "Save Info*"}
                </button>
              )}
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
            <table className="report-table">
              <thead>
                <tr>
                  <th rowSpan={2}>SR. NO.</th>
                  <th rowSpan={2}>Parameter</th>
                  <th rowSpan={2}>Specification</th>
                  <th colSpan={3} style={{ textAlign: "center" }}>Tolerance</th>
                  <th rowSpan={2}>Unit</th>
                  <th rowSpan={2}>Checking Method</th>
                  <th colSpan={5} style={{ textAlign: "center" }}>Actual Dimension</th>
                  {editReportMode && <th rowSpan={2} style={{ textAlign: "center" }}>Merge (1–5)</th>}
                  <th rowSpan={2} style={{ textAlign: "center", width: 88 }}>Supplier Remark</th>
                  <th rowSpan={2}>ABB Remark</th>
                </tr>
                <tr>
                  <th style={{ textAlign: "center" }}>Tol</th>
                  <th style={{ textAlign: "center", width: 62 }}>Min</th>
                  <th style={{ textAlign: "center", width: 62 }}>Max</th>
                  <th style={{ textAlign: "center", minWidth: 82 }}>1</th>
                  <th style={{ textAlign: "center", minWidth: 82 }}>2</th>
                  <th style={{ textAlign: "center", minWidth: 82 }}>3</th>
                  <th style={{ textAlign: "center", minWidth: 82 }}>4</th>
                  <th style={{ textAlign: "center", minWidth: 82 }}>5</th>
                </tr>
              </thead>
              <tbody>
                {rowDrafts.map((r, idx) => (
                  <tr
                    key={`${r.sr_no}-${idx}`}
                    style={r.is_critical ? { background: "#fff5f5" } : undefined}
                  >
                    <td style={{ textAlign: "center" }}>
                      <strong style={{ color: r.is_critical ? "var(--abb-red)" : "var(--balloon-indigo)" }}>
                        {r.is_critical ? `◆ ${r.sr_no}` : r.sr_no}
                      </strong>
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ minWidth: 105 }}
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
                          style={{ minWidth: 115, fontWeight: 600 }}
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
                          style={{ width: 82 }}
                          value={r.tolerance}
                          onChange={(e) => handleCellChange(idx, "tolerance", e.target.value)}
                        />
                      ) : (
                        r.tolerance
                      )}
                    </td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 11.5, textAlign: "center", width: 62 }}>
                      {r.min_limit || "—"}
                    </td>
                    <td style={{ whiteSpace: "nowrap", fontSize: 11.5, textAlign: "center", width: 62 }}>
                      {r.max_limit || "—"}
                    </td>
                    <td style={{ textAlign: "center", whiteSpace: "nowrap", fontSize: 12 }}>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ width: 66, textAlign: "center" }}
                          value={r.unit || ""}
                          placeholder="—"
                          onChange={(e) => handleCellChange(idx, "unit", e.target.value)}
                        />
                      ) : (
                        r.unit || "—"
                      )}
                    </td>
                    <td>
                      {editReportMode ? (
                        isAngleReportRow(r) ? (
                          <select
                            className="input-inline"
                            style={{ minWidth: 135 }}
                            value={
                              ANGLE_CHECKING_OPTIONS.includes(r.checking_method)
                                ? r.checking_method
                                : "Angle Protractor"
                            }
                            onChange={(e) => handleCellChange(idx, "checking_method", e.target.value)}
                          >
                            {ANGLE_CHECKING_OPTIONS.map((opt) => (
                              <option key={opt} value={opt}>
                                {opt}
                              </option>
                            ))}
                          </select>
                        ) : (
                          <input
                            className="input-inline"
                            style={{ minWidth: 125 }}
                            value={r.checking_method}
                            onChange={(e) => handleCellChange(idx, "checking_method", e.target.value)}
                          />
                        )
                      ) : (
                        r.checking_method
                      )}
                    </td>
                    {r.not_measurable ? (
                      <td colSpan={5} className="nm-merged-cell">
                        Not Measurable
                      </td>
                    ) : (
                      ACTUAL_DIM_FIELDS.map((col) => (
                        <td key={col}>
                          {editReportMode ? (
                            <input
                              className="input-inline"
                              style={{ width: 78, textAlign: "center" }}
                              value={String(r[col] || "")}
                              onChange={(e) => handleCellChange(idx, col, e.target.value)}
                            />
                          ) : (
                            r[col]
                          )}
                        </td>
                      ))
                    )}
                    {editReportMode && (
                      <td style={{ textAlign: "center", whiteSpace: "nowrap" }}>
                        <button
                          type="button"
                          className={`btn btn-sm ${r.not_measurable ? "btn-dark" : ""}`}
                          style={{ padding: "2px 7px", fontSize: 11 }}
                          title={
                            r.not_measurable
                              ? "Unmerge back to Actual Dimension 1..5"
                              : "Merge Actual Dimension 1..5 as Not Measurable"
                          }
                          onClick={() => handleToggleNotMeasurable(idx)}
                        >
                          {r.not_measurable ? "Unmerge" : "Not Measurable"}
                        </button>
                      </td>
                    )}
                    <td style={{ textAlign: "center", width: 88 }}>
                      {r.not_measurable ? (
                        <span style={{ color: "var(--text-muted)", fontSize: 11.5 }}>—</span>
                      ) : r.min_limit && r.max_limit ? (
                        <span
                          style={{
                            display: "inline-block",
                            minWidth: 68,
                            padding: "3px 6px",
                            borderRadius: 4,
                            fontSize: 11.5,
                            whiteSpace: "nowrap",
                            border: "1px solid transparent",
                            ...(r.supplier_remark
                              ? getRemarkStyle(r.supplier_remark)
                              : { color: "var(--text-muted)", background: "var(--bg-subtle)", borderColor: "var(--border)" }),
                          }}
                          title="Automatically evaluated from Actual Dimension 1..5 vs Min/Max"
                        >
                          {r.supplier_remark || "Auto"}
                        </span>
                      ) : editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ width: 80, ...getRemarkStyle(r.supplier_remark) }}
                          placeholder="Manual"
                          title="This row has no numeric Min/Max tolerance limits; enter remark manually or add a tolerance."
                          value={r.supplier_remark}
                          onChange={(e) => handleCellChange(idx, "supplier_remark", e.target.value)}
                        />
                      ) : (
                        <span
                          style={{
                            display: "inline-block",
                            padding: r.supplier_remark ? "2px 6px" : undefined,
                            borderRadius: 4,
                            ...getRemarkStyle(r.supplier_remark),
                          }}
                        >
                          {r.supplier_remark}
                        </span>
                      )}
                    </td>
                    <td>
                      {editReportMode ? (
                        <input
                          className="input-inline"
                          style={{ width: 88 }}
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
