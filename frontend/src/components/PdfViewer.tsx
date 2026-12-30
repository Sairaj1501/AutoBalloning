import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import pdfWorkerCode from "pdfjs-dist/build/pdf.worker.min.mjs?raw";
import { BBox, DetectionItem } from "../types";

const pdfWorkerBlobUrl = URL.createObjectURL(
  new Blob([pdfWorkerCode], { type: "text/javascript" })
);
pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerBlobUrl;

interface PdfViewerProps {
  src: string | File;
  pageNumber?: number;
  onPageCount?: (count: number) => void;
  detections?: DetectionItem[];
  selectedId?: string | null;
  onSelectDetection?: (id: string) => void;
  addMode?: boolean;
  onAddBox?: (bbox: BBox, pageNumber: number) => void;
  dragEnabled?: boolean;
  onMoveBalloon?: (detId: string, newPos: [number, number]) => void;
  scale?: number;
  balloonScale?: number;
  showBalloons?: boolean;
}

function nearestPointOnBox(px: number, py: number, b: BBox): { dist: number; nx: number; ny: number } {
  const nx = Math.min(Math.max(px, b.x0), b.x1);
  const ny = Math.min(Math.max(py, b.y0), b.y1);
  return { dist: Math.hypot(px - nx, py - ny), nx, ny };
}

function hasBalloonCollision(
  detId: string,
  cx: number,
  cy: number,
  pageDets: DetectionItem[],
  balloonScale: number = 1.0
): string | null {
  const r = 7.5 * balloonScale;
  for (const other of pageDets) {
    if (other.id !== detId && other.balloon_pos && other.balloon_pos.length === 2) {
      const d = Math.hypot(other.balloon_pos[0] - cx, other.balloon_pos[1] - cy);
      if (d < r * 2.05) {
        return `Overlaps balloon #${other.balloon_no}`;
      }
    }
    const { nx, ny } = nearestPointOnBox(cx, cy, other.bbox);
    if (Math.hypot(cx - nx, cy - ny) < r - 0.5) {
      return `Overlaps text "${other.specification || other.nominal}"`;
    }
  }
  return null;
}

export const PdfViewer: React.FC<PdfViewerProps> = ({
  src,
  pageNumber = 1,
  onPageCount,
  detections = [],
  selectedId,
  onSelectDetection,
  addMode = false,
  onAddBox,
  dragEnabled = true,
  onMoveBalloon,
  scale = 1.25,
  balloonScale = 1.0,
  showBalloons = true,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [pdfDoc, setPdfDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [viewportSize, setViewportSize] = useState<{
    width: number;
    height: number;
    pdfWidth: number;
    pdfHeight: number;
  }>({ width: 800, height: 600, pdfWidth: 800, pdfHeight: 600 });
  const [error, setError] = useState<string | null>(null);

  // Drag-to-add rectangle state
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);
  const [dragCurr, setDragCurr] = useState<{ x: number; y: number } | null>(null);

  // Drag-to-move balloon state
  const [draggingBalloon, setDraggingBalloon] = useState<{
    id: string;
    startClientX: number;
    startClientY: number;
    origPdfX: number;
    origPdfY: number;
    currPdfX: number;
    currPdfY: number;
    moved: boolean;
  } | null>(null);

  useEffect(() => {
    let cancelled = false;
    setError(null);

    const load = async () => {
      try {
        let loadingTask: pdfjsLib.PDFDocumentLoadingTask;
        if (typeof src === "string") {
          loadingTask = pdfjsLib.getDocument(src);
        } else {
          const buf = await src.arrayBuffer();
          loadingTask = pdfjsLib.getDocument({ data: buf });
        }
        const doc = await loadingTask.promise;
        if (cancelled) return;
        setPdfDoc(doc);
        onPageCount?.(doc.numPages);
      } catch (e: unknown) {
        if (!cancelled) {
          setError(e instanceof Error ? e.message : "Failed to load PDF");
        }
      }
    };

    load();
    return () => {
      cancelled = true;
    };
  }, [src]);

  useEffect(() => {
    if (!pdfDoc) return;
    let cancelled = false;
    let renderTask: pdfjsLib.RenderTask | null = null;

    const renderPage = async () => {
      try {
        const safePage = Math.min(Math.max(1, pageNumber), pdfDoc.numPages);
        const page = await pdfDoc.getPage(safePage);
        if (cancelled) return;

        const baseVp = page.getViewport({ scale: 1 });
        const vp = page.getViewport({ scale });
        const canvas = canvasRef.current;
        if (!canvas) return;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;

        canvas.width = vp.width;
        canvas.height = vp.height;
        setViewportSize({
          width: vp.width,
          height: vp.height,
          pdfWidth: baseVp.width,
          pdfHeight: baseVp.height,
        });

        renderTask = page.render({ canvasContext: ctx, viewport: vp });
        await renderTask.promise;
      } catch (e: unknown) {
        if (
          !cancelled &&
          e &&
          typeof e === "object" &&
          "name" in e &&
          (e as { name: string }).name !== "RenderingCancelledException"
        ) {
          setError("Error rendering PDF page");
        }
      }
    };

    renderPage();
    return () => {
      cancelled = true;
      renderTask?.cancel();
    };
  }, [pdfDoc, pageNumber, scale]);

  // Global pointer move / up listeners for smooth dragging
  useEffect(() => {
    if (!draggingBalloon) return;

    const onMove = (ev: PointerEvent) => {
      const dxPx = ev.clientX - draggingBalloon.startClientX;
      const dyPx = ev.clientY - draggingBalloon.startClientY;
      const moved = draggingBalloon.moved || Math.hypot(dxPx, dyPx) > 2.5;
      const nx = Math.min(
        Math.max(8, draggingBalloon.origPdfX + dxPx / scale),
        viewportSize.pdfWidth - 8
      );
      const ny = Math.min(
        Math.max(8, draggingBalloon.origPdfY + dyPx / scale),
        viewportSize.pdfHeight - 8
      );
      setDraggingBalloon((prev) =>
        prev
          ? {
              ...prev,
              currPdfX: +nx.toFixed(2),
              currPdfY: +ny.toFixed(2),
              moved,
            }
          : null
      );
    };

    const onUp = () => {
      if (draggingBalloon.moved && onMoveBalloon) {
        onMoveBalloon(draggingBalloon.id, [draggingBalloon.currPdfX, draggingBalloon.currPdfY]);
      } else {
        onSelectDetection?.(draggingBalloon.id);
      }
      setDraggingBalloon(null);
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp, { once: true });
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
  }, [draggingBalloon, scale, viewportSize.pdfWidth, viewportSize.pdfHeight, onMoveBalloon, onSelectDetection]);

  const pageDetections = detections.filter((d) => d.page_number === pageNumber);

  const handleMouseDown = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!addMode) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const x = e.clientX - rect.left;
    const y = e.clientY - rect.top;
    setDragStart({ x, y });
    setDragCurr({ x, y });
  };

  const handleMouseMove = (e: React.MouseEvent<HTMLDivElement>) => {
    if (!addMode || !dragStart) return;
    const rect = e.currentTarget.getBoundingClientRect();
    setDragCurr({ x: e.clientX - rect.left, y: e.clientY - rect.top });
  };

  const handleMouseUp = () => {
    if (!addMode || !dragStart || !dragCurr) return;
    const sx = Math.min(dragStart.x, dragCurr.x);
    const sy = Math.min(dragStart.y, dragCurr.y);
    const ex = Math.max(dragStart.x, dragCurr.x);
    const ey = Math.max(dragStart.y, dragCurr.y);

    const w = ex - sx < 8 ? 36 : ex - sx;
    const h = ey - sy < 8 ? 18 : ey - sy;
    const finalX0 = (ex - sx < 8 ? sx - 18 : sx) / scale;
    const finalY0 = (ey - sy < 8 ? sy - 9 : sy) / scale;

    onAddBox?.(
      {
        x0: Math.max(0, finalX0),
        y0: Math.max(0, finalY0),
        x1: Math.min(viewportSize.pdfWidth, finalX0 + w / scale),
        y1: Math.min(viewportSize.pdfHeight, finalY0 + h / scale),
      },
      pageNumber
    );
    setDragStart(null);
    setDragCurr(null);
  };

  if (error) {
    return <div className="pdf-error">{error}</div>;
  }

  return (
    <div className="pdf-canvas-scroll">
      <div
        ref={stageRef}
        className={`pdf-stage ${addMode ? "add-mode" : ""}`}
        style={{ width: viewportSize.width, height: viewportSize.height, minWidth: viewportSize.width }}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
      >
        <canvas
          ref={canvasRef}
          className="pdf-canvas"
          style={{ width: viewportSize.width, height: viewportSize.height, maxWidth: "none" }}
        />

        {/* Dynamic SVG Leader Lines connecting offset balloons to their source annotations */}
        {showBalloons && (
          <svg
            className="balloon-leader-svg"
            width={viewportSize.width}
            height={viewportSize.height}
          >
            {pageDetections.map((det) => {
              if (!det.balloon_no) return null;
              const isDraggingThis = draggingBalloon?.id === det.id;
              const bPos = isDraggingThis
                ? [draggingBalloon.currPdfX, draggingBalloon.currPdfY]
                : det.balloon_pos;
              if (!bPos || bPos.length !== 2) return null;
              const [cx, cy] = bPos;
              const { dist, nx, ny } = nearestPointOnBox(cx, cy, det.bbox);
              const r = 7.2 * balloonScale;
              if (dist <= r + 9.0) return null;
              const dx = nx - cx;
              const dy = ny - cy;
              const mag = Math.max(1e-6, Math.hypot(dx, dy));
              const ux = dx / mag;
              const uy = dy / mag;
              return (
                <line
                  key={`ldr-${det.id}`}
                  x1={(cx + ux * r) * scale}
                  y1={(cy + uy * r) * scale}
                  x2={(nx - ux * 2.5) * scale}
                  y2={(ny - uy * 2.5) * scale}
                  stroke="#312E81"
                  strokeWidth={1.25}
                />
              );
            })}
          </svg>
        )}

        {/* Interactive detection boxes & draggable circular balloons */}
        {pageDetections.map((det) => {
          const isSelected = det.id === selectedId;
          const left = det.bbox.x0 * scale;
          const top = det.bbox.y0 * scale;
          const width = Math.max(12, (det.bbox.x1 - det.bbox.x0) * scale);
          const height = Math.max(12, (det.bbox.y1 - det.bbox.y0) * scale);

          const isDraggingThis = draggingBalloon?.id === det.id;
          const activePos = isDraggingThis
            ? [draggingBalloon.currPdfX, draggingBalloon.currPdfY]
            : det.balloon_pos;
          const collisionMsg =
            activePos && activePos.length === 2
              ? hasBalloonCollision(det.id, activePos[0], activePos[1], pageDetections, balloonScale)
              : null;
          const pinSize = Math.round(20 * balloonScale);
          const pinFontSize = Math.max(8, Math.round(10 * balloonScale));

          return (
            <React.Fragment key={det.id}>
              <div
                className={`det-overlay ${isSelected ? "selected" : ""} ${
                  det.is_critical ? "critical" : ""
                } ${
                  det.status === "needs_verification" ? "warn" : ""
                }`}
                style={{ left, top, width, height }}
                title={`${det.balloon_no || "?"}: ${det.specification || det.nominal} (${Math.round(det.confidence * 100)}%)`}
                onClick={(ev) => {
                  ev.stopPropagation();
                  onSelectDetection?.(det.id);
                }}
              />
              {showBalloons && activePos && activePos.length === 2 && (
                <div
                  className={`balloon-pin ${isSelected ? "selected" : ""} ${
                    det.is_critical ? "critical" : ""
                  } ${
                    collisionMsg ? "collision" : ""
                  } ${det.manual_modified ? "manual-moved" : ""}`}
                  style={{
                    left: activePos[0] * scale,
                    top: activePos[1] * scale,
                    width: pinSize,
                    height: pinSize,
                    fontSize: pinFontSize,
                  }}
                  title={
                    collisionMsg
                      ? `Collision Warning (#${det.balloon_no}): ${collisionMsg}`
                      : `Drag to reposition ${det.is_critical ? "critical rhombus " : ""}balloon #${det.balloon_no}`
                  }
                  onPointerDown={(ev) => {
                    if (addMode) return;
                    ev.stopPropagation();
                    ev.preventDefault();
                    if (!dragEnabled || !onMoveBalloon) {
                      onSelectDetection?.(det.id);
                      return;
                    }
                    setDraggingBalloon({
                      id: det.id,
                      startClientX: ev.clientX,
                      startClientY: ev.clientY,
                      origPdfX: activePos[0],
                      origPdfY: activePos[1],
                      currPdfX: activePos[0],
                      currPdfY: activePos[1],
                      moved: false,
                    });
                  }}
                >
                  <span>{det.balloon_no || "?"}</span>
                </div>
              )}
            </React.Fragment>
          );
        })}

        {/* Drag preview box */}
        {dragStart && dragCurr && (
          <div
            className="drag-box"
            style={{
              left: Math.min(dragStart.x, dragCurr.x),
              top: Math.min(dragStart.y, dragCurr.y),
              width: Math.max(4, Math.abs(dragCurr.x - dragStart.x)),
              height: Math.max(4, Math.abs(dragCurr.y - dragStart.y)),
            }}
          />
        )}
      </div>
    </div>
  );
};
