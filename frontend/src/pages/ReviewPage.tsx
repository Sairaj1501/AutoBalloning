import React, { useState } from "react";
import {
  Check,
  Plus,
  Trash2,
  RefreshCw,
  ArrowRight,
  ZoomIn,
  ZoomOut,
  Undo2,
  Redo2,
  RotateCcw,
  Sparkles,
  Move,
} from "lucide-react";
import { BBox, DetectionItem, DetectionType, JobRecord } from "../types";
import { PdfViewer } from "../components/PdfViewer";
import {
  addDetection,
  autoRearrangeBalloons,
  deleteDetection,
  getSourcePdfUrl,
  renumberJob,
  resetBalloons,
  updateBalloonSize,
  updateDetection,
} from "../api";
import { ANGLE_CHECKING_OPTIONS, checkingMethodFromDetection } from "../utils/checkingMethod";

function isAngleDet(det: DetectionItem): boolean {
  const sub = (det.subtype || "").toLowerCase();
  const unit = (det.unit || "").toLowerCase();
  const param = (det.parameter || "").toLowerCase();
  const spec = det.specification || det.nominal || "";
  return (
    sub === "angular" ||
    sub === "compound" ||
    unit === "deg" ||
    unit === "degree" ||
    param.includes("angular") ||
    spec.includes("°")
  );
}

interface ReviewPageProps {
  job: JobRecord;
  onJobUpdated: (job: JobRecord) => void;
  onGoPreview: () => void;
}

interface MoveEntry {
  detId: string;
  prevPos: number[] | null | undefined;
  nextPos: number[];
}

export const ReviewPage: React.FC<ReviewPageProps> = ({ job, onJobUpdated, onGoPreview }) => {
  const [pageNumber, setPageNumber] = useState<number>(
    job.pages.find((p) => p.page_type === "production_drawing")?.page_number || 1
  );
  const [scale, setScale] = useState<number>(1.1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filterType, setFilterType] = useState<
    "ALL" | "Dim" | "Roughness" | "Specs" | "GD&T"
  >("ALL");
  const [addMode, setAddMode] = useState(false);
  const [manualDragMode, setManualDragMode] = useState(true);
  const [pendingBox, setPendingBox] = useState<{ bbox: BBox; page: number } | null>(null);
  const [newForm, setNewForm] = useState({
    type: "Dim" as DetectionType,
    subtype: "linear",
    raw_text: "",
    tolerance: "",
    zone: "",
    is_critical: false,
  });
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<Partial<DetectionItem>>({});
  const [busy, setBusy] = useState(false);

  // Undo/Redo stacks for manual balloon movements
  const [undoStack, setUndoStack] = useState<MoveEntry[]>([]);
  const [redoStack, setRedoStack] = useState<MoveEntry[]>([]);

  const filtered = job.detections.filter((d) => {
    if (filterType === "ALL") return true;
    if (filterType === "Dim") return d.type === "Dim";
    if (filterType === "Roughness") return d.type === "Roughness";
    if (filterType === "Specs")
      return (
        d.type === "Note" ||
        d.type === "Material" ||
        d.type === "SurfaceCode" ||
        d.type === "Surface"
      );
    if (filterType === "GD&T") return d.type === "GD&T" || d.type === "Tol";
    return true;
  });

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

  const handleMoveBalloon = async (detId: string, newPos: [number, number]) => {
    const target = job.detections.find((d) => d.id === detId);
    if (!target) return;
    const prevPos = target.balloon_pos ? [...target.balloon_pos] : null;
    setBusy(true);
    try {
      const updated = await updateDetection(job.job_id, detId, {
        balloon_pos: newPos,
        manual_modified: true,
      });
      setUndoStack((prev) => [...prev, { detId, prevPos, nextPos: newPos }]);
      setRedoStack([]);
      setSelectedId(detId);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleUndo = async () => {
    if (undoStack.length === 0 || busy) return;
    const last = undoStack[undoStack.length - 1];
    setBusy(true);
    try {
      const updated = await updateDetection(job.job_id, last.detId, {
        balloon_pos: last.prevPos ?? undefined,
      });
      setUndoStack((s) => s.slice(0, -1));
      setRedoStack((s) => [...s, last]);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleRedo = async () => {
    if (redoStack.length === 0 || busy) return;
    const next = redoStack[redoStack.length - 1];
    setBusy(true);
    try {
      const updated = await updateDetection(job.job_id, next.detId, {
        balloon_pos: next.nextPos,
        manual_modified: true,
      });
      setRedoStack((s) => s.slice(0, -1));
      setUndoStack((s) => [...s, next]);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleRenumber = async () => {
    setBusy(true);
    try {
      const updated = await renumberJob(job.job_id);
      setUndoStack([]);
      setRedoStack([]);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleResetAuto = async () => {
    setBusy(true);
    try {
      const updated = await resetBalloons(job.job_id);
      setUndoStack([]);
      setRedoStack([]);
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  const handleAutoRearrange = async () => {
    setBusy(true);
    try {
      const updated = await autoRearrangeBalloons(job.job_id);
      setUndoStack([]);
      setRedoStack([]);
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
      const raw = newForm.raw_text.trim();
      const updated = await addDetection(job.job_id, {
        page_number: pendingBox.page,
        type: newForm.type,
        subtype: newForm.subtype,
        raw_text: raw,
        nominal:
          newForm.type === "Dim" && !raw.toLowerCase().includes("mm") && !raw.includes("°")
            ? `${raw} mm`
            : raw,
        specification:
          newForm.type === "Dim" && !raw.toLowerCase().includes("mm") && !raw.includes("°")
            ? `${raw} mm`
            : raw,
        tolerance: newForm.tolerance || "",
        zone: newForm.zone || "",
        bbox: pendingBox.bbox,
        is_critical: newForm.is_critical,
      });
      setPendingBox(null);
      setAddMode(false);
      setNewForm({ type: "Dim", subtype: "linear", raw_text: "", tolerance: "", zone: "", is_critical: false });
      onJobUpdated(updated);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {job.validation.warnings.length > 0 && (
        <div className="alert-warn">
          <strong>Verification &amp; Collision Notices:</strong> {job.validation.warnings.join(" | ")}
        </div>
      )}

      <div className="split-layout">
        {/* Left: Interactive Drawing Canvas with Draggable Balloons */}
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
                  Prev
                </button>
                <span style={{ fontSize: 12 }}>
                  {pageNumber}/{job.page_count}
                </span>
                <button
                  className="btn btn-sm"
                  disabled={pageNumber >= job.page_count}
                  onClick={() => setPageNumber((p) => p + 1)}
                >
                  Next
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

            <div style={{ display: "inline-flex", alignItems: "center", gap: 4, border: "1px solid var(--border)", borderRadius: 4, padding: "2px 6px", background: "var(--bg-subtle)" }}>
              <span style={{ fontSize: 11, fontWeight: 600, color: "var(--text-muted)" }}>Balloon Size:</span>
              <button
                type="button"
                className="btn btn-sm"
                title="Decrease balloon size"
                disabled={busy || (job.balloon_scale ?? 1.0) <= 0.6}
                onClick={async () => {
                  const next = Math.max(0.5, +((job.balloon_scale ?? 1.0) - 0.1).toFixed(2));
                  setBusy(true);
                  try {
                    const updated = await updateBalloonSize(job.job_id, next);
                    onJobUpdated(updated);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                -
              </button>
              <span style={{ fontSize: 12, minWidth: 36, textAlign: "center" }}>
                {Math.round((job.balloon_scale ?? 1.0) * 100)}%
              </span>
              <button
                type="button"
                className="btn btn-sm"
                title="Increase balloon size"
                disabled={busy || (job.balloon_scale ?? 1.0) >= 2.0}
                onClick={async () => {
                  const next = Math.min(2.0, +((job.balloon_scale ?? 1.0) + 0.1).toFixed(2));
                  setBusy(true);
                  try {
                    const updated = await updateBalloonSize(job.job_id, next);
                    onJobUpdated(updated);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                +
              </button>
            </div>

            <button
              className={`btn btn-sm ${manualDragMode && !addMode ? "btn-dark" : ""}`}
              title="Toggle manual balloon dragging"
              onClick={() => {
                setManualDragMode((v) => !v);
                setAddMode(false);
              }}
            >
              <Move size={13} /> Drag Balloons
            </button>

            <button
              className="btn btn-sm"
              title="Undo last balloon move"
              disabled={busy || undoStack.length === 0}
              onClick={handleUndo}
            >
              <Undo2 size={13} /> Undo
            </button>
            <button
              className="btn btn-sm"
              title="Redo balloon move"
              disabled={busy || redoStack.length === 0}
              onClick={handleRedo}
            >
              <Redo2 size={13} /> Redo
            </button>
            <button
              className="btn btn-sm"
              title="Reset all balloons to automatic placement"
              disabled={busy}
              onClick={handleResetAuto}
            >
              <RotateCcw size={13} /> Reset Auto
            </button>
            <button
              className="btn btn-sm"
              title="Auto rearrange balloons to reduce overlap"
              disabled={busy}
              onClick={handleAutoRearrange}
            >
              <Sparkles size={13} /> Auto Rearrange
            </button>

            <button
              className={`btn btn-sm ${addMode ? "btn-primary" : ""}`}
              onClick={() => {
                setAddMode((v) => !v);
                setPendingBox(null);
              }}
            >
              <Plus size={14} /> {addMode ? "Cancel Add" : "Add Missed"}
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
                style={{ width: 130 }}
                value={newForm.type}
                onChange={(e) => {
                  const t = e.target.value as DetectionType;
                  setNewForm({
                    ...newForm,
                    type: t,
                    subtype:
                      t === "Roughness"
                        ? "roughness"
                        : t === "Note"
                        ? "note"
                        : t === "Material"
                        ? "material"
                        : t === "SurfaceCode"
                        ? "surface_code"
                        : t === "Surface"
                        ? "surface_treatment"
                        : t === "GD&T"
                        ? "gdt"
                        : "linear",
                  });
                }}
              >
                <option value="Dim">Dimension</option>
                <option value="Roughness">Surface Roughness</option>
                <option value="Note">Special Note</option>
                <option value="Material">Material</option>
                <option value="SurfaceCode">Surface Code</option>
                <option value="Surface">Surface Treatment</option>
                <option value="GD&T">GD&amp;T</option>
              </select>
              <input
                className="input-inline"
                style={{ width: 180 }}
                placeholder="Value (e.g. 17, Ra 6.3, No sharp edge)"
                value={newForm.raw_text}
                onChange={(e) => setNewForm({ ...newForm, raw_text: e.target.value })}
                required
              />
              <input
                className="input-inline"
                style={{ width: 130 }}
                placeholder="Tolerance (blank if none)"
                value={newForm.tolerance}
                onChange={(e) => setNewForm({ ...newForm, tolerance: e.target.value })}
              />
              <label style={{ display: "inline-flex", alignItems: "center", gap: 4, fontSize: 12, fontWeight: 600, color: "var(--abb-red)" }}>
                <input
                  type="checkbox"
                  checked={newForm.is_critical}
                  onChange={(e) => setNewForm({ ...newForm, is_critical: e.target.checked })}
                />
                Critical (Rhombus)
              </label>
              <button type="submit" className="btn btn-sm btn-primary" disabled={busy}>
                Save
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
            dragEnabled={manualDragMode}
            onMoveBalloon={handleMoveBalloon}
            scale={scale}
            balloonScale={job.balloon_scale ?? 1.0}
            showBalloons={true}
          />
        </div>

        {/* Right: Unified Characteristics Editor */}
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                Characteristics ({job.detections.length})
              </h2>
              <div className="card-subtitle">
                Unified integer IDs (1..N) — drag circular balloons directly on drawing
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
              Dims ({job.detections.filter((d) => d.type === "Dim").length})
            </button>
            <button
              className={`btn btn-sm ${filterType === "Roughness" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("Roughness")}
            >
              Roughness ({job.detections.filter((d) => d.type === "Roughness").length})
            </button>
            <button
              className={`btn btn-sm ${filterType === "Specs" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("Specs")}
            >
              Notes/Mat/Surf (
              {
                job.detections.filter((d) =>
                  ["Note", "Material", "SurfaceCode", "Surface"].includes(d.type)
                ).length
              }
              )
            </button>
            <button
              className={`btn btn-sm ${filterType === "GD&T" ? "btn-dark" : ""}`}
              onClick={() => setFilterType("GD&T")}
            >
              GD&amp;T ({job.detections.filter((d) => d.type === "GD&T" || d.type === "Tol").length})
            </button>
          </div>

          <div className="table-wrap" style={{ maxHeight: "65vh", overflowY: "auto" }}>
            <table>
              <thead>
                <tr>
                  <th>SR. NO.</th>
                  <th>Parameter</th>
                  <th>Specification</th>
                  <th>Tolerance</th>
                  <th>Checking Method</th>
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
                            style={{ width: 48 }}
                            value={editDraft.balloon_no ?? det.balloon_no}
                            onChange={(e) => setEditDraft({ ...editDraft, balloon_no: e.target.value })}
                          />
                        ) : (
                          <strong style={{ color: "var(--balloon-indigo)" }}>
                            {det.is_critical ? `◆ ${det.balloon_no || "?"}` : det.balloon_no || "?"}
                          </strong>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            value={editDraft.parameter ?? det.parameter}
                            onChange={(e) => setEditDraft({ ...editDraft, parameter: e.target.value })}
                          />
                        ) : (
                          <span className="badge badge-neutral">{det.parameter || det.type}</span>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            value={editDraft.specification ?? (det.specification || det.nominal)}
                            onChange={(e) =>
                              setEditDraft({
                                ...editDraft,
                                specification: e.target.value,
                                nominal: e.target.value,
                              })
                            }
                          />
                        ) : (
                          det.specification || det.nominal
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <input
                            className="input-inline"
                            value={editDraft.tolerance ?? det.tolerance}
                            onChange={(e) => {
                              const newTol = e.target.value;
                              const autoChk = checkingMethodFromDetection(
                                { ...det, ...editDraft } as DetectionItem,
                                newTol
                              );
                              setEditDraft({
                                ...editDraft,
                                tolerance: newTol,
                                ...(autoChk !== null ? { checking_method: autoChk } : {}),
                              });
                            }}
                          />
                        ) : (
                          <div style={{ fontSize: 12 }}>
                            <div>{det.tolerance || "—"}</div>
                            {(det.min_limit || det.max_limit) && (
                              <div style={{ fontSize: 11, color: "var(--text-muted)" }}>
                                Min: {det.min_limit || "—"} | Max: {det.max_limit || "—"}
                              </div>
                            )}
                          </div>
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          isAngleDet(det) ? (
                            <select
                              className="input-inline"
                              value={
                                ANGLE_CHECKING_OPTIONS.includes(
                                  editDraft.checking_method ?? det.checking_method
                                )
                                  ? (editDraft.checking_method ?? det.checking_method)
                                  : "Angle Protractor"
                              }
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, checking_method: e.target.value })
                              }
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
                              value={editDraft.checking_method ?? det.checking_method}
                              onChange={(e) =>
                                setEditDraft({ ...editDraft, checking_method: e.target.value })
                              }
                            />
                          )
                        ) : (
                          <span style={{ fontSize: 12 }}>{det.checking_method}</span>
                        )}
                      </td>
                      <td>
                        <div style={{ display: "flex", alignItems: "center", gap: 4, flexWrap: "wrap" }}>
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
                          <button
                            type="button"
                            className="btn btn-sm"
                            style={{
                              padding: "1px 6px",
                              fontSize: 11,
                              borderColor: "var(--balloon-indigo)",
                              color: "var(--balloon-indigo)",
                              background: "#eef2ff",
                            }}
                            title="Toggle Critical (Dark Indigo Rhombus) vs Normal (Dark Indigo Circle)"
                            disabled={busy}
                            onClick={async (e) => {
                              e.stopPropagation();
                              setBusy(true);
                              try {
                                const updated = await updateDetection(job.job_id, det.id, {
                                  is_critical: !det.is_critical,
                                });
                                onJobUpdated(updated);
                              } finally {
                                setBusy(false);
                              }
                            }}
                          >
                            {det.is_critical ? "◆ Critical" : "● Normal"}
                          </button>
                        </div>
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
                                    parameter: det.parameter,
                                    specification: det.specification || det.nominal,
                                    nominal: det.nominal,
                                    tolerance: det.tolerance,
                                    checking_method: det.checking_method,
                                  });
                                }}
                              >
                                Edit
                              </button>
                              <button
                                className="btn btn-sm"
                                title="Confirm"
                                disabled={busy}
                                onClick={() => handleConfirm(det)}
                              >
                                <Check size={13} color="var(--status-green)" />
                              </button>
                              <button
                                className="btn btn-sm"
                                title="Delete"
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
