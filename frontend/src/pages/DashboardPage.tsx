import React, { useState } from "react";
import { Upload, Eye, FileCheck, Download, RefreshCw, Search, Trash2, X } from "lucide-react";
import { JobRecord } from "../types";
import { getExportPdfUrl } from "../api";

interface DashboardPageProps {
  jobs: JobRecord[];
  onRefresh: () => void;
  onGoUpload: () => void;
  onOpenJob: (job: JobRecord, target: "processing" | "review" | "preview") => void;
  onDeleteJob: (jobId: string) => Promise<void>;
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  jobs,
  onRefresh,
  onGoUpload,
  onOpenJob,
  onDeleteJob,
}) => {
  const [searchQuery, setSearchQuery] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);

  const q = searchQuery.trim().toLowerCase();
  const filteredJobs = jobs.filter((j) => {
    if (!q) return true;
    const drg = (j.drawing_metadata?.drawing_number || "").toLowerCase();
    const part = (j.drawing_metadata?.part_name || "").toLowerCase();
    return (
      j.filename.toLowerCase().includes(q) ||
      j.job_id.toLowerCase().includes(q) ||
      j.current_stage.toLowerCase().includes(q) ||
      drg.includes(q) ||
      part.includes(q)
    );
  });

  const handleDeleteClick = async (j: JobRecord) => {
    if (!window.confirm(`Delete "${j.filename}" (ID: ${j.job_id})?`)) {
      return;
    }
    setDeletingId(j.job_id);
    try {
      await onDeleteJob(j.job_id);
    } finally {
      setDeletingId(null);
    }
  };

  return (
    <div>
      <div className="card">
        <div className="card-header" style={{ flexWrap: "wrap", gap: 12 }}>
          <div>
            <h2 className="card-title">Previously Processed Drawings &amp; Outputs</h2>
            <div className="card-subtitle">
              All processing runs locally within the ABB environment. Original PDFs are never overwritten.
            </div>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: 8, flexWrap: "wrap" }}>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                setSearchQuery(searchQuery.trim());
              }}
              style={{ display: "flex", alignItems: "center", gap: 6 }}
            >
              <div style={{ position: "relative", display: "flex", alignItems: "center" }}>
                <Search
                  size={14}
                  style={{ position: "absolute", left: 9, color: "var(--text-muted)", pointerEvents: "none" }}
                />
                <input
                  type="text"
                  className="input-inline"
                  style={{ width: 240, paddingLeft: 28, paddingRight: searchQuery ? 26 : 8 }}
                  placeholder="Search file, ID, or status..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                />
                {searchQuery && (
                  <button
                    type="button"
                    title="Clear search"
                    onClick={() => setSearchQuery("")}
                    style={{
                      position: "absolute",
                      right: 6,
                      border: "none",
                      background: "transparent",
                      cursor: "pointer",
                      color: "var(--text-muted)",
                      display: "flex",
                      padding: 2,
                    }}
                  >
                    <X size={13} />
                  </button>
                )}
              </div>
              <button type="submit" className="btn">
                <Search size={14} /> Search
              </button>
            </form>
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
        ) : filteredJobs.length === 0 ? (
          <div style={{ padding: "36px 16px", textAlign: "center", color: "var(--text-muted)" }}>
            No drawings match "{searchQuery}".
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
                {filteredJobs.map((j) => {
                  const isDone = j.current_stage === "completed";
                  const isFail = j.current_stage === "failed";
                  const isDeleting = deletingId === j.job_id;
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
                          <button
                            type="button"
                            className="btn btn-sm"
                            style={{ color: "var(--status-red)", borderColor: "#fca5a5" }}
                            disabled={isDeleting}
                            title="Delete job and generated files"
                            onClick={() => handleDeleteClick(j)}
                          >
                            <Trash2 size={13} /> {isDeleting ? "Deleting..." : "Delete"}
                          </button>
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
