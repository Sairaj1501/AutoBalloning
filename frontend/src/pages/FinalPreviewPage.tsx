import React, { useState } from "react";
import { CheckCircle2, Download, FileCheck2 } from "lucide-react";
import { JobRecord } from "../types";
import { PdfViewer } from "../components/PdfViewer";
import { approveJob, getExportPdfUrl } from "../api";

interface FinalPreviewPageProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
}

export const FinalPreviewPage: React.FC<FinalPreviewPageProps> = ({ job, onJobUpdated }) => {
  const [pageNumber, setPageNumber] = useState(1);
  const [pageCount, setPageCount] = useState(1);
  const [scale, setScale] = useState(0.95);
  const [approving, setApproving] = useState(false);

  const meta = job.drawing_metadata || {};
  const dimCount = job.report_rows.filter((r) => r.type === "Dim").length;
  const tolCount = job.report_rows.filter((r) => r.type === "Tol").length;

  const handleApprove = async () => {
    setApproving(true);
    try {
      const updated = await approveJob(job.job_id);
      onJobUpdated(updated);
    } finally {
      setApproving(false);
    }
  };

  return (
    <div>
      {/* Validation Summary Bar */}
      <div className="stats-grid">
        <div className="stat-card accent">
          <div className="stat-label">Numbered Dimensions</div>
          <div className="stat-value">
            {job.validation.total_numbered_dimensions} / {job.validation.total_detected_dimensions}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">Numbered Tolerances</div>
          <div className="stat-value">
            {job.validation.total_numbered_tolerances} / {job.validation.total_detected_tolerances}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">Low Confidence / Duplicate IDs</div>
          <div className="stat-value">
            {job.validation.low_confidence_detections} / {job.validation.duplicate_ids.length}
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

      {/* Export Controls */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-header" style={{ marginBottom: 0 }}>
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <FileCheck2 size={20} color="var(--abb-red)" />
            <div>
              <h2 className="card-title">Export &amp; Approval</h2>
              <div className="card-subtitle">
                Option A: Combined PDF &nbsp;|&nbsp; Option B: Separate Ballooned Drawing &amp; Inspection Report PDFs
              </div>
            </div>
          </div>

          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 8 }}>
            <button
              className={`btn ${job.approved ? "btn-dark" : ""}`}
              disabled={approving || job.approved}
              onClick={handleApprove}
            >
              <CheckCircle2 size={15} /> {job.approved ? "Approved for Export" : "Approve Output"}
            </button>
            <a
              className="btn btn-primary"
              href={getExportPdfUrl(job.job_id, "combined", job.updated_at)}
              download
            >
              <Download size={15} /> Option A: Combined PDF
            </a>
            <a
              className="btn"
              href={getExportPdfUrl(job.job_id, "ballooned_drawing", job.updated_at)}
              download
            >
              <Download size={15} /> Option B1: Ballooned Drawing
            </a>
            <a
              className="btn"
              href={getExportPdfUrl(job.job_id, "inspection_report", job.updated_at)}
              download
            >
              <Download size={15} /> Option B2: Inspection Report
            </a>
            {job.outputs?.debug_pdf && (
              <a
                className="btn"
                href={getExportPdfUrl(job.job_id, "debug_pdf", job.updated_at)}
                download
              >
                <Download size={15} /> Debug Overlay PDF
              </a>
            )}
          </div>
        </div>
      </div>

      {/* Side-by-Side Ballooned Drawing + ABB-Branded 8-Column Inspection Report */}
      <div className="split-layout">
        <div className="card">
          <div className="card-header">
            <h2 className="card-title">Ballooned Production Drawing</h2>
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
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
            src={getExportPdfUrl(job.job_id, "ballooned_drawing", job.updated_at)}
            pageNumber={pageNumber}
            onPageCount={setPageCount}
            scale={scale}
            showBalloons={false}
          />
        </div>

        <div className="card">
          <div className="report-qa-header">
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <img src="/abb-logo.svg" alt="ABB" className="abb-logo" style={{ height: 20 }} />
              <div>
                <h2 className="card-title">Dimension &amp; Tolerance Inspection Report</h2>
                <div className="card-subtitle">
                  ABB Quality Assurance 8-Column Record &nbsp;|&nbsp; {job.filename}
                </div>
              </div>
            </div>
          </div>

          <div className="report-meta-grid">
            <div>
              <div className="report-meta-label">Part Name</div>
              <div className="report-meta-val">{meta.part_name || "Not specified"}</div>
            </div>
            <div>
              <div className="report-meta-label">Drawing No.</div>
              <div className="report-meta-val">{meta.drawing_number || "Not specified"}</div>
            </div>
            <div>
              <div className="report-meta-label">Revision</div>
              <div className="report-meta-val">{meta.revision || "Not specified"}</div>
            </div>
            <div>
              <div className="report-meta-label">Sheet No.</div>
              <div className="report-meta-val">{meta.sheet_number || `1/${job.page_count || 1}`}</div>
            </div>
            <div>
              <div className="report-meta-label">Dimensions</div>
              <div className="report-meta-val" style={{ color: "var(--abb-red)" }}>{dimCount}</div>
            </div>
            <div>
              <div className="report-meta-label">Tolerances</div>
              <div className="report-meta-val">{tolCount}</div>
            </div>
          </div>

          <div className="table-wrap" style={{ maxHeight: "66vh", overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Balloon No.</th>
                  <th>Type</th>
                  <th>Zone</th>
                  <th>Nominal</th>
                  <th>Tolerance</th>
                  <th>Min Limit</th>
                  <th>Max Limit</th>
                  <th>Classification</th>
                </tr>
              </thead>
              <tbody>
                {job.report_rows.map((r, idx) => (
                  <tr key={`${r.balloon_no}-${idx}`}>
                    <td>
                      <strong style={{ color: r.type === "Tol" ? "var(--abb-charcoal)" : "var(--abb-red)" }}>
                        {r.balloon_no}
                      </strong>
                    </td>
                    <td>
                      <span className={`badge ${r.type === "Tol" ? "badge-neutral" : "badge-red"}`}>
                        {r.type}
                      </span>
                    </td>
                    <td>{r.zone}</td>
                    <td>{r.nominal}</td>
                    <td>{r.tolerance}</td>
                    <td>{r.min_limit}</td>
                    <td>{r.max_limit}</td>
                    <td>{r.classification}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>
  );
};
