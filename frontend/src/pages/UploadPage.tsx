import React, { useRef, useState } from "react";
import { UploadCloud, FileText, Play } from "lucide-react";
import { PdfViewer } from "../components/PdfViewer";

interface UploadPageProps {
  onStartProcessing: (file: File) => Promise<void>;
}

export const UploadPage: React.FC<UploadPageProps> = ({ onStartProcessing }) => {
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [pageCount, setPageCount] = useState<number>(0);
  const [previewPage, setPreviewPage] = useState<number>(1);
  const [dragOver, setDragOver] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);

  const handleFile = (file: File | undefined) => {
    setError(null);
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".pdf")) {
      setError("Invalid file type. Please select a valid .pdf engineering drawing.");
      setSelectedFile(null);
      return;
    }
    if (file.size === 0) {
      setError("The selected PDF file is empty.");
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
    setPreviewPage(1);
    setPageCount(0);
  };

  const handleSubmit = async () => {
    if (!selectedFile) return;
    setUploading(true);
    setError(null);
    try {
      await onStartProcessing(selectedFile);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  };

  return (
    <div className="split-layout">
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">Upload Engineering Drawing PDF</h2>
        </div>

        {error && <div className="alert-error">{error}</div>}

        <div
          className={`dropzone ${dragOver ? "drag-over" : ""}`}
          onDragOver={(e) => {
            e.preventDefault();
            setDragOver(true);
          }}
          onDragLeave={() => setDragOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDragOver(false);
            handleFile(e.dataTransfer.files?.[0]);
          }}
          onClick={() => inputRef.current?.click()}
        >
          <input
            ref={inputRef}
            type="file"
            accept=".pdf,application/pdf"
            style={{ display: "none" }}
            onChange={(e) => handleFile(e.target.files?.[0])}
          />
          <UploadCloud size={40} color="var(--abb-red)" style={{ marginBottom: 10 }} />
          <div style={{ fontSize: 15, fontWeight: 600, marginBottom: 4 }}>
            Drag &amp; drop ABB engineering PDF here, or click to browse
          </div>
          <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
            Supports single-page, multi-page, vector, scanned, and existing inspection report PDFs
          </div>
        </div>

        {selectedFile && (
          <div style={{ marginTop: 18 }}>
            <div className="stat-card accent" style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
                <FileText size={20} color="var(--abb-red)" />
                <div>
                  <div style={{ fontWeight: 600, fontSize: 14 }}>{selectedFile.name}</div>
                  <div style={{ fontSize: 12, color: "var(--text-muted)" }}>
                    Size: {(selectedFile.size / 1024).toFixed(1)} KB &nbsp;|&nbsp; Pages:{" "}
                    {pageCount || "Reading..."} &nbsp;|&nbsp; Validated PDF
                  </div>
                </div>
              </div>
              <button
                className="btn btn-primary"
                disabled={uploading}
                onClick={handleSubmit}
              >
                <Play size={15} /> {uploading ? "Uploading..." : "Start Processing"}
              </button>
            </div>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h2 className="card-title">PDF Preview</h2>
          {pageCount > 1 && (
            <div style={{ display: "flex", alignItems: "center", gap: 6 }}>
              <button
                className="btn btn-sm"
                disabled={previewPage <= 1}
                onClick={() => setPreviewPage((p) => p - 1)}
              >
                Prev
              </button>
              <span style={{ fontSize: 12 }}>
                Page {previewPage} / {pageCount}
              </span>
              <button
                className="btn btn-sm"
                disabled={previewPage >= pageCount}
                onClick={() => setPreviewPage((p) => p + 1)}
              >
                Next
              </button>
            </div>
          )}
        </div>

        {selectedFile ? (
          <PdfViewer
            src={selectedFile}
            pageNumber={previewPage}
            onPageCount={setPageCount}
            scale={0.9}
          />
        ) : (
          <div style={{ padding: "48px 16px", textAlign: "center", color: "var(--text-muted)" }}>
            Select a PDF file to preview its pages before processing.
          </div>
        )}
      </div>
    </div>
  );
};
