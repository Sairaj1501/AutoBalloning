import React from "react";
import { CheckCircle2, Loader2, Circle, AlertTriangle, ArrowRight } from "lucide-react";
import { JobRecord } from "../types";

interface ProcessingPageProps {
  job: JobRecord;
  onGoReview: () => void;
}

export const ProcessingPage: React.FC<ProcessingPageProps> = ({ job, onGoReview }) => {
  const isDone = job.current_stage === "completed";
  const isFailed = job.current_stage === "failed";

  return (
    <div className="card" style={{ maxWidth: 860, margin: "0 auto" }}>
      <div className="card-header">
        <div>
          <h2 className="card-title">Processing: {job.filename}</h2>
          <div className="card-subtitle">
            Job ID: {job.job_id} &nbsp;|&nbsp; Pages: {job.page_count || "Analyzing..."}
          </div>
        </div>
        {isDone && (
          <button className="btn btn-primary" onClick={onGoReview}>
            Proceed to Detection Review <ArrowRight size={15} />
          </button>
        )}
      </div>

      {isFailed && (
        <div className="alert-error">
          <strong>Processing Failed:</strong> {job.error_message || "Unknown error"}
        </div>
      )}

      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 13, fontWeight: 600 }}>
        <span>Overall Progress</span>
        <span>{job.progress_percent}%</span>
      </div>
      <div className="progress-bar-bg">
        <div className="progress-bar-fill" style={{ width: `${job.progress_percent}%` }} />
      </div>

      <div className="stage-list">
        {job.stages.map((st) => (
          <div key={st.stage} className={`stage-row ${st.status}`}>
            <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
              {st.status === "completed" && <CheckCircle2 size={18} color="var(--status-green)" />}
              {st.status === "running" && <Loader2 size={18} color="var(--abb-red)" />}
              {st.status === "pending" && <Circle size={18} color="var(--border-strong)" />}
              {st.status === "skipped" && <Circle size={18} color="var(--text-muted)" />}
              {st.status === "error" && <AlertTriangle size={18} color="var(--status-red)" />}
              <div>
                <div style={{ fontWeight: 600, fontSize: 14 }}>{st.label}</div>
                {st.detail && <div style={{ fontSize: 12, color: "var(--text-muted)" }}>{st.detail}</div>}
              </div>
            </div>
            <span
              className={`badge ${
                st.status === "completed"
                  ? "badge-green"
                  : st.status === "running"
                  ? "badge-red"
                  : st.status === "skipped"
                  ? "badge-neutral"
                  : "badge-gray"
              }`}
            >
              {st.status}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
};
