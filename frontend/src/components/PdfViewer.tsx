import React, { useEffect, useRef, useState } from "react";
import * as pdfjsLib from "pdfjs-dist";
import { BBox, DetectionItem } from "../types";

pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url
).toString();

interface PdfViewerProps {
  src: string | File;
  pageNumber?: number;
  onPageCount?: (count: number) => void;
  detections?: DetectionItem[];
  selectedId?: string | null;
  onSelectDetection?: (id: string) => void;
  addMode?: boolean;
  onAddBox?: (bbox: BBox, pageNumber: number) => void;
  scale?: number;
  showBalloons?: boolean;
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
  scale = 1.25,
  showBalloons = true,
}) => {
  const canvasRef = useRef<HTMLCanvasElement | null>(null);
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
        if (!cancelled && e && typeof e === "object" && "name" in e && (e as { name: string }).name !== "RenderingCancelledException") {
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

    // If user just clicked without dragging, create a default 36x18 box around click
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

        {/* Interactive detection overlays */}
        {pageDetections.map((det) => {
          const isSelected = det.id === selectedId;
          const isTol = det.type === "Tol";
          const left = det.bbox.x0 * scale;
          const top = det.bbox.y0 * scale;
          const width = Math.max(12, (det.bbox.x1 - det.bbox.x0) * scale);
          const height = Math.max(12, (det.bbox.y1 - det.bbox.y0) * scale);

          return (
            <React.Fragment key={det.id}>
              <div
                className={`det-overlay ${isTol ? "tol" : "dim"} ${isSelected ? "selected" : ""} ${
                  det.status === "needs_verification" ? "warn" : ""
                }`}
                style={{ left, top, width, height }}
                title={`${det.balloon_no || "?"}: ${det.nominal} (${Math.round(det.confidence * 100)}%)`}
                onClick={(ev) => {
                  ev.stopPropagation();
                  onSelectDetection?.(det.id);
                }}
              />
              {showBalloons && det.balloon_pos && det.balloon_pos.length === 2 && (
                <div
                  className={`balloon-pin ${isTol ? "tol" : "dim"} ${isSelected ? "selected" : ""}`}
                  style={{
                    left: det.balloon_pos[0] * scale,
                    top: det.balloon_pos[1] * scale,
                  }}
                  onClick={(ev) => {
                    ev.stopPropagation();
                    onSelectDetection?.(det.id);
                  }}
                >
                  {det.balloon_no || "?"}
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
