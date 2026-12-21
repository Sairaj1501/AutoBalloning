import React, { useState } from "react";
import { Check, Plus, Trash2, RefreshCw, ArrowRight, ZoomIn, ZoomOut } from "lucide-react";
import { BBox, DetectionItem, DetectionType, JobRecord } from "../types";
import { PdfViewer } from "../components/PdfViewer";
import {
  addDetection,
  deleteDetection,
  getSourcePdfUrl,
  renumberJob,
  updateDetection,
} from "../api";

interface ReviewPageProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onGoPreview: () => void;
}

export const ReviewPage: React.FC<ReviewPageProps> = ({ job, onJobUpdated, onGoPreview }) => {
  const [pageNumber, setPageNumber] = useState<number>(
    job.pages.find((p) => p.page_type === "production_drawing")?.page_number || 1
  );
  const [scale, setScale] = useState<number>(1.1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filterType, setFilterType] = useState<"ALL" | "Dim" | "Tol">("ALL");
  const [addMode, setAddMode] = useState(false);
  const [pendingBox, setPendingBox] = useState<{ bbox: BBox; page: number } | null>(null);
  const [newForm, setNewForm] = useState({
    type: "Dim" as DetectionType,
    subtype: "linear",
    raw_text: "",
    tolerance: "Not specified",
    zone: "Not specified",
  });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<Partial<DetectionItem>>({});
  const [busy, setBusy] = useState(false);

  const filtered = job.detections.filter((d) =>
    filterType === "ALL" ? true : d.type === filterType
  );

  const handleConfirm = async (det: DetectionItem) => {
    setBusy(true);
    try {
      const updated = await updateDetection(job.job_id, det.id, { status: "confirmed" });
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleDelete = async (detId: string) => {
    setBusy(true);
    try {
      const updated = await deleteDetection(job.job_id, detId);
      if (selectedId === detId) setSelectedId(null);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEdit = async (detId: string) => {
    setBusy(true);
    try {
      const updated = await updateDetection(job.job_id, detId, editDraft);
      setEditingId(null);
      setEditDraft({});
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleRenumber = async () => {
    setBusy(true);
    try {
      const updated = await renumberJob(job.job_id);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleSubmitNew = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!pendingBox || !newForm.raw_text.trim()) return;
    setBusy(true);
    try {
      const updated = await addDetection(job.job_id, {
        page_number: pendingBox.page,
        type: newForm.type,
        subtype: newForm.subtype,
        raw_text: newForm.raw_text.trim(),
        nominal:
          newForm.type === "Dim" && !newForm.raw_text.toLowerCase().includes("mm")
            ? `${newForm.raw_text.trim()} mm`
            : newForm.raw_text.trim(),
        tolerance: newForm.tolerance || "Not specified",
        zone: newForm.zone || "Not specified",
        bbox: pendingBox.bbox,
      });
      setPendingBox(null);
      setAddMode(false);
      setNewForm({ type: "Dim", subtype: "linear", raw_text: "", tolerance: "Not specified", zone: "Not specified" });
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {job.validation.warnings.length > 0 && (
        <div className="alert-warn">
          <strong>Verification Notices:</strong> {job.validation.warnings.join(" | ")}
        </div>
      )}

      <div className="split-layout">
        {/* Left: Interactive Drawing Canvas */}
        <div className="card">
          <div className="toolbar">
            <strong style={{ fontSize: 14, marginRight: "auto" }}>
              Drawing Preview ({job.filename})
            </strong>
            {job.page_count > 1 && (
              <>
                <button
                  className="btn btn-sm"
                  disabled={pageNumber <= 1}
                  onClick={() => setPageNumber((p) => p - 1)}
                >
                  Prev Page
                </button>
                <span style={{ fontSize: 12 }}>
                  Page {pageNumber}/{job.page_count}
                </span>
                <button
                  className="btn btn-sm"
                  disabled={pageNumber >= job.page_count}
                  onClick={() => setPageNumber((p) => p + 1)}
                >
                  Next Page
                </button>
              </>
            )}
            <button className="btn btn-sm" onClick={() => setScale((s) => Math.max(0.5, +(s - 0.15).toFixed(2)))}>
              <ZoomOut size={14} />
            </button>
            <span style={{ fontSize: 12 }}>{Math.round(scale * 100)}%</span>
            <button className="btn btn-sm" onClick={() => setScale((s) => Math.min(2.5, +(s + 0.15).toFixed(2)))}>
              <ZoomIn size={14} />
            </button>
            <button
              className={`btn btn-sm ${addMode ? "btn-primary" : ""}`}
              onClick={() => {
                setAddMode((v) => !v);
                setPendingBox(null);
              }}
            >
              <Plus size={14} /> {addMode ? "Cancel Add (Click/Drag on Drawing)" : "Add Missed Dimension"}
            </button>
          </div>

          {pendingBox && (
            <form
              onSubmit={handleSubmitNew}
              style={{
                background: "var(--bg-subtle)",
                border: "1px solid var(--border-strong)",
                borderRadius: 4,
                padding: 10,
                marginBottom: 10,
                display: "flex",
                flexWrap: "wrap",
                gap: 8,
                alignItems: "center",
              }}
            >
              <select
                className="input-inline"
                style={{ width: 100 }}
                value={newForm.type}
                onChange={(e) => setNewForm({ ...newForm, type: e.target.value as DetectionType })}
              >
                <option value="Dim">Dim</option>
                <option value="Tol">Tol</option>
              </select>
              <input
                className="input-inline"
                style={{ width: 160 }}
                placeholder="Value (e.g. 17 or Ø4.5)"
                value={newForm.raw_text}
                onChange={(e) => setNewForm({ ...newForm, raw_text: e.target.value })}
                required
              />
              <input
                className="input-inline"
                style={{ width: 130 }}
                placeholder="Tolerance (optional)"
                value={newForm.tolerance}
                onChange={(e) => setNewForm({ ...newForm, tolerance: e.target.value })}
              />
              <input
                className="input-inline"
                style={{ width: 90 }}
                placeholder="Zone (e.g. D6)"
                value={newForm.zone}
                onChange={(e) => setNewForm({ ...newForm, zone: e.target.value })}
              />
              <button type="submit" className="btn btn-sm btn-primary" disabled={busy}>
                Save Detection
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setPendingBox(null)}>
                Cancel
              </button>
            </form>
          )}

          <PdfViewer
            src={getSourcePdfUrl(job.job_id)}
            pageNumber={pageNumber}
            detections={job.detections}
            selectedId={selectedId}
            onSelectDetection={(id) => setSelectedId(id)}
            addMode={addMode}
            onAddBox={(bbox, p) => setPendingBox({ bbox, page: p })}
            scale={scale}
            showBalloons={true}
          />
        </div>

        {/* Right: Detected Dimensions & Tolerances Editor */}
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                Detections ({job.detections.length})
              </h2>
              <div className="card-subtitle">
                Click any row to highlight it on the drawing
              </div>
            </div>
            <div style={{ display: "flex", gap: 6 }}>
              <button className="btn btn-sm" disabled={busy} onClick={handleRenumber}>
                <RefreshCw size={13} /> Auto-Renumber
              </button>
              <button className="btn btn-sm btn-primary" onClick={onGoPreview}>
                Final Preview <ArrowRight size={13} />
              </button>
            </div>
          </div>

          <div className="toolbar">
            <button
              className={`btn btn-sm ${filterType === "ALL" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("ALL")}
            >
              All ({job.detections.length})
            </button>
            <button
              className={`btn btn-sm ${filterType === "Dim" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("Dim")}
            >
              Dimensions ({job.detections.filter((d) => d.type === "Dim").length})
            </button>
            <button
              className={`btn btn-sm ${filterType === "Tol" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("Tol")}
            >
              Tolerances ({job.detections.filter((d) => d.type === "Tol").length})
            </button>
          </div>

          <div className="table-wrap" style={{ maxHeight: "65vh", overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>Balloon</th>
                  <th>Type</th>
                  <th>Nominal</th>
                  <th>Tolerance</th>
                  <th>Conf.</th>
                  <th>Status</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((det) => {
                  const isEditing = editingId === det.id;
                  const isSelected = selectedId === det.id;
                  return (
                    <tr
                      key={det.id}
                      className={`clickable ${isSelected ? "selected-row" : ""}`}
                      onClick={() => {
                        setSelectedId(det.id);
                        setPageNumber(det.page_number);
                      }}
                    >
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            style={{ width: 52 }}
                            value={editDraft.balloon_no ?? det.balloon_no}
                            onChange={(e) => setEditDraft({ ...editDraft, balloon_no: e.target.value })}
                          />
                        ) : (
                          <strong>{det.balloon_no || "?"}</strong>
                        )}
                      </td>
                      <td>
                        <span className={`badge ${det.type === "Tol" ? "badge-neutral" : "badge-red"}`}>
                          {det.type}
                        </span>
                      </td>
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            value={editDraft.nominal ?? det.nominal}
                            onChange={(e) => setEditDraft({ ...editDraft, nominal: e.target.value })}
                          />
                        ) : (
                          det.nominal
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            value={editDraft.tolerance ?? det.tolerance}
                            onChange={(e) => setEditDraft({ ...editDraft, tolerance: e.target.value })}
                          />
                        ) : (
                          <span style={{ fontSize: 12 }}>{det.tolerance}</span>
                        )}
                      </td>
                      <td>{Math.round(det.confidence * 100)}%</td>
                      <td>
                        <span
                          className={`badge ${
                            det.status === "confirmed"
                              ? "badge-green"
                              : det.status === "needs_verification"
                              ? "badge-amber"
                              : "badge-gray"
                          }`}
                        >
                          {det.status}
                        </span>
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        <div style={{ display: "flex", gap: 4 }}>
                          {isEditing ? (
                            <>
                              <button
                                className="btn btn-sm btn-primary"
                                disabled={busy}
                                onClick={() => handleSaveEdit(det.id)}
                              >
                                Save
                              </button>
                              <button
                                className="btn btn-sm"
                                onClick={() => {
                                  setEditingId(null);
                                  setEditDraft({});
                                }}
                              >
                                Cancel
                              </button>
                            </>
                          ) : (
                            <>
                              <button
                                className="btn btn-sm"
                                onClick={() => {
                                  setEditingId(det.id);
                                  setEditDraft({
                                    balloon_no: det.balloon_no,
                                    nominal: det.nominal,
                                    tolerance: det.tolerance,
                                  });
                                }}
                              >
                                Edit
                              </button>
                              <button
                                className="btn btn-sm"
                                title="Confirm detection"
                                disabled={busy}
                                onClick={() => handleConfirm(det)}
                              >
                                <Check size={13} color="var(--status-green)" />
                              </button>
                              <button
                                className="btn btn-sm"
                                title="Delete false detection"
                                disabled={busy}
                                onClick={() => handleDelete(det.id)}
                              >
                                <Trash2 size={13} color="var(--status-red)" />
                              </button>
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
        </div>
      </div>
    </div>
  );
};
