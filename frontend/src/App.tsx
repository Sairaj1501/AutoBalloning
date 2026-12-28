import React, { useEffect, useState } from "react";
import { LayoutDashboard, Upload, Cpu, Eye, FileCheck } from "lucide-react";
import { JobRecord } from "./types";
import { fetchJob, fetchJobs, deleteJob, uploadDrawingPdf } from "./api";
import { DashboardPage } from "./pages/DashboardPage";
import { UploadPage } from "./pages/UploadPage";
import { ProcessingPage } from "./pages/ProcessingPage";
import { ReviewPage } from "./pages/ReviewPage";
import { FinalPreviewPage } from "./pages/FinalPreviewPage";

type TabId = "dashboard" | "upload" | "processing" | "review" | "preview";

export const App: React.FC = () => {
  const [tab, setTab] = useState<TabId>("dashboard");
  const [jobs, setJobs] = useState<JobRecord[]>([]);
  const [activeJob, setActiveJob] = useState<JobRecord | null>(null);

  const loadJobs = async () => {
    try {
      const list = await fetchJobs();
      setJobs(list);
    } catch {
      // ignore initial connection errors until backend is ready
    }
  };

  useEffect(() => {
    loadJobs();
  }, []);

  // Poll active job while processing
  useEffect(() => {
    if (!activeJob) return;
    if (activeJob.current_stage === "completed" || activeJob.current_stage === "failed") {
      return;
    }

    const timer = setInterval(async () => {
      try {
        const updated = await fetchJob(activeJob.job_id);
        setActiveJob(updated);
        if (updated.current_stage === "completed" || updated.current_stage === "failed") {
          loadJobs();
        }
      } catch {
        // ignore transient poll error
      }
    }, 900);

    return () => clearInterval(timer);
  }, [activeJob?.job_id, activeJob?.current_stage]);

  const handleStartProcessing = async (file: File) => {
    const job = await uploadDrawingPdf(file);
    setActiveJob(job);
    setTab("processing");
    loadJobs();
  };

  const handleJobUpdated = (updated: JobRecord) => {
    setActiveJob(updated);
    setJobs((prev) => prev.map((j) => (j.job_id === updated.job_id ? updated : j)));
  };

  const handleDeleteJob = async (jobId: string) => {
    await deleteJob(jobId);
    setJobs((prev) => prev.filter((j) => j.job_id !== jobId));
    if (activeJob?.job_id === jobId) {
      setActiveJob(null);
    }
  };

  const isCompleted = activeJob?.current_stage === "completed";

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand">
          <div className="abb-logo-wrap">
            <img src="/abb-logo.svg" alt="ABB" className="abb-logo" />
          </div>
          <span className="brand-divider" aria-hidden="true" />
          <div>
            <div className="brand-title">
              Automated Engineering Drawing Ballooning &amp; Inspection Report System
            </div>
            <div className="brand-subtitle">Local Quality Assurance Workspace</div>
          </div>
        </div>

        <nav className="nav-tabs">
          <button
            className={`nav-tab ${tab === "dashboard" ? "active" : ""}`}
            onClick={() => setTab("dashboard")}
          >
            <LayoutDashboard size={15} /> Dashboard
          </button>
          <button
            className={`nav-tab ${tab === "upload" ? "active" : ""}`}
            onClick={() => setTab("upload")}
          >
            <Upload size={15} /> Upload PDF
          </button>
          <button
            className={`nav-tab ${tab === "processing" ? "active" : ""}`}
            disabled={!activeJob}
            onClick={() => setTab("processing")}
          >
            <Cpu size={15} /> Processing
          </button>
          <button
            className={`nav-tab ${tab === "review" ? "active" : ""}`}
            disabled={!isCompleted}
            onClick={() => setTab("review")}
          >
            <Eye size={15} /> Review Drawing
          </button>
          <button
            className={`nav-tab ${tab === "preview" ? "active" : ""}`}
            disabled={!isCompleted}
            onClick={() => setTab("preview")}
          >
            <FileCheck size={15} /> Final Preview
          </button>
        </nav>
      </header>

      <main className="main-content">
        {tab === "dashboard" && (
          <DashboardPage
            jobs={jobs}
            onRefresh={loadJobs}
            onGoUpload={() => setTab("upload")}
            onOpenJob={(job, target) => {
              setActiveJob(job);
              setTab(target);
            }}
            onDeleteJob={handleDeleteJob}
          />
        )}
        {tab === "upload" && <UploadPage onStartProcessing={handleStartProcessing} />}
        {tab === "processing" && activeJob && (
          <ProcessingPage job={activeJob} onGoReview={() => setTab("review")} />
        )}
        {tab === "review" && activeJob && (
          <ReviewPage
            job={activeJob}
            onJobUpdated={handleJobUpdated}
            onGoPreview={() => setTab("preview")}
          />
        )}
        {tab === "preview" && activeJob && (
          <FinalPreviewPage job={activeJob} onJobUpdated={handleJobUpdated} />
        )}
      </main>
    </div>
  );
};
