from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List
import fitz  # PyMuPDF

from ..models import BBox


@dataclass
class TextSpan:
    page_number: int
    text: str
    bbox: BBox
    angle: float  # degrees: 0, 90, 180, 270, etc.
    font_size: float
    font_name: str
    source: str = "native_pdf"
    confidence: float = 0.98
    uncertain_inversion: bool = False


def _dir_to_angle(direction: tuple[float, float]) -> float:
    dx, dy = direction
    angle = math.degrees(math.atan2(dy, dx))
    angle = (angle + 360.0) % 360.0
    for cardinal in (0.0, 90.0, 180.0, 270.0):
        if abs(angle - cardinal) < 3.0 or abs(angle - 360.0 - cardinal) < 3.0:
            return cardinal % 360.0
    return round(angle, 1)


def _merge_line_spans(raw_spans: List[TextSpan]) -> List[TextSpan]:
    """Merge collinear native spans on the same line (e.g. '15' + '±0.1', 'Bending' + 'coordinates')."""
    if len(raw_spans) <= 1:
        return raw_spans

    ang = raw_spans[0].angle
    if abs(ang - 270.0) < 15.0:
        # Bottom-to-top reading order: y decreases as text advances
        ordered = sorted(raw_spans, key=lambda s: -s.bbox.y1)
        gap_fn = lambda prev, curr: prev.bbox.y0 - curr.bbox.y1
    elif abs(ang - 90.0) < 15.0:
        ordered = sorted(raw_spans, key=lambda s: s.bbox.y0)
        gap_fn = lambda prev, curr: curr.bbox.y0 - prev.bbox.y1
    elif abs(ang - 180.0) < 15.0:
        ordered = sorted(raw_spans, key=lambda s: -s.bbox.x1)
        gap_fn = lambda prev, curr: prev.bbox.x0 - curr.bbox.x1
    else:
        ordered = sorted(raw_spans, key=lambda s: s.bbox.x0)
        gap_fn = lambda prev, curr: curr.bbox.x0 - prev.bbox.x1

    merged: List[TextSpan] = [ordered[0]]
    for sp in ordered[1:]:
        prev = merged[-1]
        max_gap = max(6.0, max(prev.font_size, sp.font_size) * 0.95)
        gap = gap_fn(prev, sp)
        if -3.0 <= gap <= max_gap and abs(prev.font_size - sp.font_size) <= 4.0:
            sep = "" if (prev.text.endswith(("Ø", "∅", "R", "M", "-")) or sp.text.startswith(("°", "º"))) else " "
            merged[-1] = TextSpan(
                page_number=prev.page_number,
                text=(prev.text + sep + sp.text).strip(),
                bbox=BBox(
                    x0=min(prev.bbox.x0, sp.bbox.x0),
                    y0=min(prev.bbox.y0, sp.bbox.y0),
                    x1=max(prev.bbox.x1, sp.bbox.x1),
                    y1=max(prev.bbox.y1, sp.bbox.y1),
                ),
                angle=prev.angle,
                font_size=max(prev.font_size, sp.font_size),
                font_name=prev.font_name,
                source=prev.source,
                confidence=min(prev.confidence, sp.confidence),
            )
        else:
            merged.append(sp)
    return merged


def extract_native_text_spans(pdf_path: str, page_numbers: List[int] | None = None) -> List[TextSpan]:
    """Extract native PDF text spans, merging split collinear fragments along each line."""
    doc = fitz.open(pdf_path)
    spans_out: List[TextSpan] = []

    try:
        for idx, page in enumerate(doc):
            pnum = idx + 1
            if page_numbers is not None and pnum not in page_numbers:
                continue

            raw_dict = page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT)
            for block in raw_dict.get("blocks", []):
                if block.get("type", 0) != 0:
                    continue
                for line in block.get("lines", []):
                    line_dir = line.get("dir", (1.0, 0.0))
                    angle = _dir_to_angle(line_dir)
                    line_spans: List[TextSpan] = []
                    for sp in line.get("spans", []):
                        txt = (sp.get("text") or "").strip()
                        if not txt:
                            continue
                        x0, y0, x1, y1 = sp.get("bbox", (0.0, 0.0, 0.0, 0.0))
                        if x1 <= x0 or y1 <= y0:
                            continue
                        line_spans.append(
                            TextSpan(
                                page_number=pnum,
                                text=txt,
                                bbox=BBox(x0=float(x0), y0=float(y0), x1=float(x1), y1=float(y1)),
                                angle=angle,
                                font_size=float(sp.get("size", 10.0)),
                                font_name=str(sp.get("font", "")),
                                source="native_pdf",
                                confidence=0.98,
                            )
                        )
                    spans_out.extend(_merge_line_spans(line_spans))
    finally:
        doc.close()

    return spans_out
