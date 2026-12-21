from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from ..models import BBox, ExcludedRegionInfo
from .text_extractor import TextSpan


@dataclass
class NormalizedTemplateZone:
    label: str
    rx0: float
    ry0: float
    rx1: float
    ry1: float
    always_active: bool = False
    trigger_keywords: Tuple[str, ...] = ()

    def to_bbox(self, frame: BBox) -> BBox:
        return BBox(
            x0=frame.x0 + self.rx0 * frame.width,
            y0=frame.y0 + self.ry0 * frame.height,
            x1=frame.x0 + self.rx1 * frame.width,
            y1=frame.y0 + self.ry1 * frame.height,
        )


@dataclass
class SheetTemplate:
    name: str
    orientation: str  # "portrait_rot90" or "landscape"
    grid_cols: Tuple[str, ...]
    grid_rows: Tuple[str, ...]
    zones: List[NormalizedTemplateZone] = field(default_factory=list)


# Derived from blank-draw-official-sheet.pdf and 2RAA010505P0001 (A2 rotated portrait presentation)
ABB_A2_PORTRAIT_TEMPLATE = SheetTemplate(
    name="ABB_A2_ROTATED_PORTRAIT",
    orientation="portrait_rot90",
    grid_cols=("A", "B", "C", "D", "E", "F", "G", "H"),
    grid_rows=("1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11", "12"),
    zones=[
        NormalizedTemplateZone(
            label="Coordinate Table (Bending Coordinates)",
            rx0=0.0,
            ry0=0.0,
            rx1=0.135,
            ry1=0.175,
            always_active=False,
            trigger_keywords=("bending", "coordinates", "total length", "points", "origin"),
        ),
        NormalizedTemplateZone(
            label="Title Block & Revisions (A2)",
            rx0=0.775,
            ry0=0.0,
            rx1=1.0,
            ry1=0.465,
            always_active=False,
            trigger_keywords=("revisions", "2raa", "abb", "connection", "weight", "surface", "scale", "document"),
        ),
        NormalizedTemplateZone(
            label="Legal & General Tolerance Strip (Right Edge)",
            rx0=0.94,
            ry0=0.16,
            rx1=1.0,
            ry1=1.0,
            always_active=True,
            trigger_keywords=("proprietary", "copyright", "iso 2768", "thread quality", "standard tolerances"),
        ),
    ],
)

# Derived from 2RAA045115P0001 and 2RAA018496P0001 (A3 rotated portrait presentation)
ABB_A3_PORTRAIT_TEMPLATE = SheetTemplate(
    name="ABB_A3_ROTATED_PORTRAIT",
    orientation="portrait_rot90",
    grid_cols=("A", "B", "C", "D", "E", "F"),
    grid_rows=("1", "2", "3", "4", "5", "6", "7", "8"),
    zones=[
        NormalizedTemplateZone(
            label="General Tolerance Table (ISO 2768)",
            rx0=0.0,
            ry0=0.67,
            rx1=0.098,
            ry1=1.0,
            always_active=False,
            trigger_keywords=("permissible", "basic range", "fine", "mean", "coarse", "0-3", "3-6", "30-120", "1000-2000"),
        ),
        NormalizedTemplateZone(
            label="Title Block & Revisions (A3)",
            rx0=0.73,
            ry0=0.0,
            rx1=1.0,
            ry1=0.51,
            always_active=False,
            trigger_keywords=("revisions", "2raa", "abb", "ec no", "s355mc", "weight", "drawn", "checked", "approved"),
        ),
        NormalizedTemplateZone(
            label="Legal & Standard Tolerances Strip (Bottom)",
            rx0=0.31,
            ry0=0.935,
            rx1=1.0,
            ry1=1.0,
            always_active=True,
            trigger_keywords=("proprietary", "copyright", "iso 2768", "ip class", "standard tolerances"),
        ),
    ],
)

# Standard Landscape ABB Sheet (e.g., A3/A4 landscape unrotated)
ABB_LANDSCAPE_TEMPLATE = SheetTemplate(
    name="ABB_LANDSCAPE",
    orientation="landscape",
    grid_cols=("1", "2", "3", "4", "5", "6", "7", "8"),
    grid_rows=("F", "E", "D", "C", "B", "A"),
    zones=[
        NormalizedTemplateZone(
            label="Title Block & Revisions (Landscape Bottom-Right)",
            rx0=0.56,
            ry0=0.72,
            rx1=1.0,
            ry1=1.0,
            always_active=False,
            trigger_keywords=("drawing no", "abb", "revisions", "title", "material", "2raa", "scale"),
        ),
        NormalizedTemplateZone(
            label="General Tolerance Table (Landscape Bottom-Left)",
            rx0=0.0,
            ry0=0.84,
            rx1=0.38,
            ry1=1.0,
            always_active=False,
            trigger_keywords=("permissible", "basic range", "iso 2768", "proprietary", "copyright"),
        ),
    ],
)


def identify_sheet_template(
    pw: float,
    ph: float,
    inner_frame: Optional[BBox],
    spans: List[TextSpan],
    structural_rects: List[BBox],
) -> Tuple[SheetTemplate, List[ExcludedRegionInfo]]:
    """Select the matching ABB sheet template and instantiate verified template exclusion regions."""
    frame = inner_frame or BBox(
        x0=pw * 0.05,
        y0=ph * 0.03,
        x1=pw * 0.95,
        y1=ph * 0.97,
    )

    if pw > ph:
        template = ABB_LANDSCAPE_TEMPLATE
    else:
        # Distinguish A2 (1..12, A..H, Bending coordinates, right legal strip) vs A3 (1..8, A..F, bottom-left tol table)
        a2_signals = 0
        a3_signals = 0
        for sp in spans:
            tl = sp.text.lower().replace(" ", "")
            if any(k in tl for k in ("bending", "totallength", "documentid", "connectionl2", "12", "11", "10", "g", "h")):
                if sp.bbox.cx < frame.x0 + 4 or sp.bbox.cx > frame.x1 - 4 or sp.bbox.cy < frame.y0 + 4 or sp.bbox.cy > frame.y1 - 4:
                    if sp.text.strip() in ("9", "10", "11", "12", "G", "H"):
                        a2_signals += 2
                if any(k in tl for k in ("bending", "totallength", "documentid", "connectionl2")):
                    a2_signals += 2
            if any(k in tl for k in ("permissible", "basicrange", "1000-2000", "2raa045", "2raa018")):
                a3_signals += 2
        # Check if narrow right-edge strip exists (A2 layout signature)
        for sr in structural_rects:
            if sr.width < pw * 0.07 and sr.height > ph * 0.50 and abs(sr.x1 - frame.x1) < 10:
                a2_signals += 3

        template = ABB_A2_PORTRAIT_TEMPLATE if a2_signals > a3_signals else ABB_A3_PORTRAIT_TEMPLATE

    excluded: List[ExcludedRegionInfo] = []

    # 1. Outer Border & Grid Reference Bands (4 perimeter strips outside inner_frame)
    if inner_frame is not None:
        if inner_frame.x0 > 0:
            excluded.append(ExcludedRegionInfo(label="Border Grid Band (Left)", bbox=BBox(x0=0.0, y0=0.0, x1=inner_frame.x0 + 2.5, y1=ph)))
        if inner_frame.x1 < pw:
            excluded.append(ExcludedRegionInfo(label="Border Grid Band (Right)", bbox=BBox(x0=inner_frame.x1 - 2.5, y0=0.0, x1=pw, y1=ph)))
        if inner_frame.y0 > 0:
            excluded.append(ExcludedRegionInfo(label="Border Grid Band (Top)", bbox=BBox(x0=0.0, y0=0.0, x1=pw, y1=inner_frame.y0 + 2.5)))
        if inner_frame.y1 < ph:
            excluded.append(ExcludedRegionInfo(label="Border Grid Band (Bottom)", bbox=BBox(x0=0.0, y0=inner_frame.y1 - 2.5, x1=pw, y1=ph)))

    # 2. Activate template zones when confirmed by template anchors or structural table boxes (or always_active legal strip)
    for tz in template.zones:
        zb = tz.to_bbox(frame)
        inside_spans = [
            sp for sp in spans
            if (zb.x0 - 6) <= sp.bbox.cx <= (zb.x1 + 6) and (zb.y0 - 6) <= sp.bbox.cy <= (zb.y1 + 6)
        ]
        kw_hits = sum(
            1
            for sp in inside_spans
            if any(k.replace(" ", "") in sp.text.lower().replace(" ", "") for k in tz.trigger_keywords)
        )
        # Also check if a compact structural table rectangle sits right inside this template zone
        rect_hits = sum(
            1
            for sr in structural_rects
            if (zb.x0 - 8) <= sr.cx <= (zb.x1 + 8) and (zb.y0 - 8) <= sr.cy <= (zb.y1 + 8)
            and sr.width * sr.height < pw * ph * 0.22
        )

        if tz.always_active or kw_hits >= 1 or (rect_hits >= 1 and len(inside_spans) >= 2):
            # Tighten zone tightly around intersecting structural rects if available so we never bleed past the table
            tight = zb
            for sr in structural_rects:
                if sr.width * sr.height > pw * ph * 0.22:
                    continue
                if (zb.x0 - 6) <= sr.cx <= (zb.x1 + 6) and (zb.y0 - 6) <= sr.cy <= (zb.y1 + 6):
                    tight = BBox(
                        x0=min(tight.x0, sr.x0) if kw_hits >= 1 else sr.x0,
                        y0=min(tight.y0, sr.y0) if kw_hits >= 1 else sr.y0,
                        x1=max(tight.x1, sr.x1) if kw_hits >= 1 else sr.x1,
                        y1=max(tight.y1, sr.y1) if kw_hits >= 1 else sr.y1,
                    )
            excluded.append(ExcludedRegionInfo(label=tz.label, bbox=tight))

    return template, excluded
