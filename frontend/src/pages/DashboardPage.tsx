import React from "react";
import { Upload, Eye, FileCheck, Download, RefreshCw } from "lucide-react";
import { JobRecord } from "../types";
import { getExportPdfUrl } from "../api";

interface DashboardPageProps {
  jobs: JobRecord[];
  onRefresh: () => void;
  onGoUpload: () => void;
  onOpenJob: (job: JobRecord, target: "processing" | "review" | "preview") => void;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  jobs,
  onRefresh,
  onGoUpload,
  onOpenJob,
}) => {
  const completed = jobs.filter((j) => j.current_stage === "completed").length;
  const totalChars = jobs.reduce(
    (acc, j) => acc + (j.validation?.total_characteristics || j.validation?.total_detected_dimensions || 0),
    0
  );
  const totalDims = jobs.reduce((acc, j) => acc + (j.validation?.total_detected_dimensions || 0), 0);

  return (
    <div>
      <div className="stats-grid">
        <div className="stat-card accent">
          <div className="stat-label">Processed Drawings</div>
          <div className="stat-value">{jobs.length}</div>
        </div>
        <div className="stat-card">
          <div className="stat-label">Completed Jobs</div>
          <div className="stat-value">{completed}</div>
        </div>
        <div className="stat-card accent">
          <div className="stat-label">Dimensions Detected</div>
          <div className="stat-value">{totalDims}</div>
        </div>
        <div className="stat-card">
          <div className="stat-label">Total Characteristics</div>
          <div className="stat-value">{totalChars}</div>
        </div>
      </div>

      <div className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Previously Processed Drawings &amp; Outputs</h2>
            <div className="card-subtitle">
              All processing runs locally within the ABB environment. Original PDFs are never overwritten.
            </div>
          </div>
          <div style={{ display: "flex", gap: 8 }}>
            <button className="btn" onClick={onRefresh}>
              <RefreshCw size={15} /> Refresh
            </button>
            <button className="btn btn-primary" onClick={onGoUpload}>
              <Upload size={15} /> Upload New Drawing
            </button>
          </div>
        </div>

        {jobs.length === 0 ? (
          <div style={{ padding: "36px 16px", textAlign: "center", color: "var(--text-muted)" }}>
            No drawings processed yet. Click <strong>Upload New Drawing</strong> to begin.
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Filename</th>
                  <th>Pages</th>
                  <th>Status</th>
                  <th>Dimensions</th>
                  <th>Characteristics</th>
                  <th>Created</th>
                  <th>Actions &amp; Outputs</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((j) => {
                  const isDone = j.current_stage === "completed";
                  const isFail = j.current_stage === "failed";
                  return (
                    <tr key={j.job_id}>
                      <td>
                        <strong>{j.filename}</strong>
                        <div style={{ fontSize: 11, color: "var(--text-muted)" }}>ID: {j.job_id}</div>
                      </td>
                      <td>{j.page_count || "—"}</td>
                      <td>
                        {isDone ? (
                          <span className="badge badge-green">Completed</span>
                        ) : isFail ? (
                          <span className="badge badge-red">Failed</span>
                        ) : (
                          <span className="badge badge-amber">{j.current_stage} ({j.progress_percent}%)</span>
                        )}
                      </td>
                      <td>{j.validation?.total_numbered_dimensions ?? 0}</td>
                      <td>{j.validation?.total_characteristics ?? (j.detections?.length || 0)}</td>
                      <td style={{ fontSize: 12, color: "var(--text-muted)" }}>{j.created_at}</td>
                      <td>
                        <div style={{ display: "flex", flexWrap: "wrap", gap: 6 }}>
                          {!isDone && !isFail && (
                            <button
                              className="btn btn-sm"
                              onClick={() => onOpenJob(j, "processing")}
                            >
                              Progress
                            </button>
                          )}
                          {isDone && (
                            <>
                              <button
                                className="btn btn-sm"
                                onClick={() => onOpenJob(j, "review")}
                              >
                                <Eye size={13} /> Review
                              </button>
                              <button
                                className="btn btn-sm btn-dark"
                                onClick={() => onOpenJob(j, "preview")}
                              >
                                <FileCheck size={13} /> Final Preview
                              </button>
                              <a
                                className="btn btn-sm btn-primary"
                                href={getExportPdfUrl(j.job_id, "combined", j.updated_at)}
                                download
                              >
                                <Download size={13} /> Combined PDF
                              </a>
                            </>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};
