from __future__ import annotations

import re
import uuid
from typing import List, Set, Tuple

from ..models import BBox, DetectionItem, DetectionStatus, DetectionType
from .geometry_analyzer import PageGeometryContext
from .text_extractor import TextSpan

# GD&T symbols (Unicode & common CAD font glyphs)
GDT_SYMBOLS = set("⌖∥⊥⌒▱○◎↗⌰∠⌭")
RE_GDT_TEXT = re.compile(
    r"(?:flatness|perpendicularity|parallelism|position|profile|concentricity|runout|circularity|cylindricity|symmetry)",
    re.IGNORECASE,
)
RE_SMALL_TOL_NUM = re.compile(r"^[Ø∅ø]?\s*(0[.,]\d+|1[.,]\d+|2[.,]0+)$")
RE_GDT_INLINE = re.compile(r"^(?:[⌖∥⊥⌒▱○◎↗⌰∠⌭·•]\s*)?[Ø∅ø]?\s*(0[.,]\d+|1[.,]\d+|2[.,]0+)(?:\s+[A-HJ-NP-Z]){1,3}$")
RE_DATUM_LETTER = re.compile(r"^[A-HJ-NP-Z]$")
RE_SURFACE_FINISH = re.compile(r"^(?:Ra|Rz|Rt)\s*\d+(?:[.,]\d+)?$|^N(?:[1-9]|1[0-2])$", re.IGNORECASE)
RE_ROUGHNESS_VAL = re.compile(r"^(?:0[.,]025|0[.,]05|0[.,]1|0[.,]2|0[.,]4|0[.,]8|1[.,]6|3[.,]2|6[.,]3|12[.,]5|25|50)$")
RE_ROUGHNESS_SYM = re.compile(r"^(?:Ra|Rz|Rt|[√▽⌳])$", re.IGNORECASE)


def span_key(sp: TextSpan) -> Tuple[int, float, float, str]:
    return (sp.page_number, round(sp.bbox.x0, 2), round(sp.bbox.y0, 2), sp.text.strip())


def _merge_boxes(boxes: List[BBox]) -> BBox:
    return BBox(
        x0=min(b.x0 for b in boxes),
        y0=min(b.y0 for b in boxes),
        x1=max(b.x1 for b in boxes),
        y1=max(b.y1 for b in boxes),
    )


def _point_near_box(cx: float, cy: float, b: BBox, pad: float = 5.0) -> bool:
    return (b.x0 - pad) <= cx <= (b.x1 + pad) and (b.y0 - pad) <= cy <= (b.y1 + pad)


def detect_tolerances_on_page(
    spans: List[TextSpan],
    ctx: PageGeometryContext,
) -> Tuple[List[DetectionItem], Set[Tuple[int, float, float, str]]]:
    """Detect GD&T feature-control frames and surface finishes; return detections and consumed span keys."""
    detections: List[DetectionItem] = []
    consumed: Set[Tuple[int, float, float, str]] = set()
    page_spans = [
        s for s in spans
        if s.page_number == ctx.page_number and not ctx.is_in_excluded_zone(s.bbox)
    ]
    used_indices: Set[int] = set()

    # 1. Detect GD&T via feature-control frame rectangles from vector geometry
    for frame_box in ctx.gdt_frame_boxes:
        inside_indices = [
            i for i, sp in enumerate(page_spans)
            if i not in used_indices and _point_near_box(sp.bbox.cx, sp.bbox.cy, frame_box, pad=4.0)
        ]
        if not inside_indices:
            continue
        frame_spans = [page_spans[i] for i in inside_indices]
        texts = [s.text.strip() for s in frame_spans if s.text.strip()]
        # Must contain a small tolerance value (e.g. 0.2, 0.5) or GD&T symbol to qualify as a feature-control frame
        has_tol_val = any(RE_SMALL_TOL_NUM.match(t) or any(c in GDT_SYMBOLS for c in t) for t in texts)
        if not has_tol_val:
            continue

        for i in inside_indices:
            used_indices.add(i)
            consumed.add(span_key(page_spans[i]))

        # Normalize comma decimals in GD&T frame text (e.g. "0,2" -> "0.2")
        norm_parts = [t.replace(",", ".") if RE_SMALL_TOL_NUM.match(t) else t for t in texts]
        combined_text = " | ".join(norm_parts)
        merged_bbox = _merge_boxes([frame_box] + [s.bbox for s in frame_spans])
        detections.append(
            DetectionItem(
                id=str(uuid.uuid4())[:8],
                type=DetectionType.GDT,
                subtype="gdt",
                category="Tolerance/GD&T characteristic",
                parameter="GD&T Tolerance",
                specification=" ".join(texts),
                checking_method="CMM / Surface Plate & Dial Gauge",
                page_number=ctx.page_number,
                raw_text=" ".join(texts),
                nominal=" ".join(texts),
                tolerance=combined_text,
                min_limit="",
                max_limit="",
                classification="GD&T",
                zone=ctx.get_zone(merged_bbox),
                unit="",
                bbox=merged_bbox,
                angle=frame_spans[0].angle,
                confidence=0.92,
                status=DetectionStatus.AUTO_DETECTED,
                source=frame_spans[0].source,
                source_history=[frame_spans[0].source],
            )
        )

    # 2. Detect GD&T via Unicode symbols, keywords, or (small 0.x decimal + nearby datum letter) cluster
    for idx, sp in enumerate(page_spans):
        if idx in used_indices:
            continue
        txt = sp.text.strip()
        if not txt:
            continue

        is_gdt_sym = (
            any(ch in GDT_SYMBOLS for ch in txt)
            or bool(RE_GDT_TEXT.search(txt))
            or bool(RE_GDT_INLINE.match(txt))
        )
        is_small_tol_cluster = False
        if not is_gdt_sym and RE_SMALL_TOL_NUM.match(txt):
            # Look for an adjacent datum letter (A..Z) within 32 pt on the same horizontal/vertical line
            for j, other in enumerate(page_spans):
                if j == idx or j in used_indices:
                    continue
                ot = other.text.strip()
                if RE_DATUM_LETTER.match(ot):
                    dx = abs(other.bbox.cx - sp.bbox.cx)
                    dy = abs(other.bbox.cy - sp.bbox.cy)
                    if (dx < 16.0 and dy < 34.0) or (dy < 16.0 and dx < 34.0):
                        is_small_tol_cluster = True
                        break

        if is_gdt_sym or is_small_tol_cluster:
            frame_spans = [sp]
            used_indices.add(idx)
            consumed.add(span_key(sp))
            for j, other in enumerate(page_spans):
                if j in used_indices:
                    continue
                ot = other.text.strip()
                if len(ot) > 12:
                    continue
                dx = abs(other.bbox.cx - sp.bbox.cx)
                dy = abs(other.bbox.cy - sp.bbox.cy)
                if ((dx < 18.0 and dy < 42.0) or (dy < 18.0 and dx < 42.0)) and (
                    RE_DATUM_LETTER.match(ot) or RE_SMALL_TOL_NUM.match(ot) or any(c in GDT_SYMBOLS for c in ot)
                ):
                    frame_spans.append(other)
                    used_indices.add(j)
                    consumed.add(span_key(other))

            norm_parts = [
                s.text.strip().replace(",", ".") if RE_SMALL_TOL_NUM.match(s.text.strip()) else s.text.strip()
                for s in frame_spans
            ]
            combined_text = " | ".join(norm_parts)
            merged_bbox = _merge_boxes([s.bbox for s in frame_spans])
            detections.append(
                DetectionItem(
                    id=str(uuid.uuid4())[:8],
                    type=DetectionType.GDT,
                    subtype="gdt",
                    category="Tolerance/GD&T characteristic",
                    parameter="GD&T Tolerance",
                    specification=" ".join(s.text.strip() for s in frame_spans),
                    checking_method="CMM / Surface Plate & Dial Gauge",
                    page_number=ctx.page_number,
                    raw_text=" ".join(s.text.strip() for s in frame_spans),
                    nominal=" ".join(s.text.strip() for s in frame_spans),
                    tolerance=combined_text,
                    min_limit="",
                    max_limit="",
                    classification="GD&T",
                    zone=ctx.get_zone(merged_bbox),
                    unit="",
                    bbox=merged_bbox,
                    angle=sp.angle,
                    confidence=0.90,
                    status=DetectionStatus.AUTO_DETECTED,
                    source=sp.source,
                    source_history=[sp.source],
                )
            )
            continue

        # 3. Surface finish / roughness callout (e.g. Ra 6.3, Rz 25, or 6.3 beside a surface-texture symbol)
        has_adj_rough_prefix = False
        adj_prefix_idx = None
        if not RE_SURFACE_FINISH.match(txt) and RE_ROUGHNESS_VAL.match(txt):
            if hasattr(ctx, "has_nearby_roughness_symbol") and ctx.has_nearby_roughness_symbol(sp.bbox):
                has_adj_rough_prefix = True
            else:
                for j, other in enumerate(page_spans):
                    if j == idx or j in used_indices:
                        continue
                    ot = other.text.strip()
                    if RE_ROUGHNESS_SYM.match(ot):
                        dx = abs(other.bbox.cx - sp.bbox.cx)
                        dy = abs(other.bbox.cy - sp.bbox.cy)
                        if (dx < 26.0 and dy < 14.0) or (dy < 26.0 and dx < 14.0):
                            has_adj_rough_prefix = True
                            adj_prefix_idx = j
                            break

        if RE_SURFACE_FINISH.match(txt) or has_adj_rough_prefix:
            used_indices.add(idx)
            consumed.add(span_key(sp))
            raw_spec = txt
            merged_box = sp.bbox
            if adj_prefix_idx is not None:
                pref = page_spans[adj_prefix_idx]
                used_indices.add(adj_prefix_idx)
                consumed.add(span_key(pref))
                raw_spec = f"{pref.text.strip()} {txt.replace(',', '.')}".strip()
                merged_box = _merge_boxes([sp.bbox, pref.bbox])
            elif RE_ROUGHNESS_VAL.match(txt):
                raw_spec = f"Ra {txt.replace(',', '.')}"
            else:
                raw_spec = re.sub(r"\s+", " ", txt.replace(",", "."))

            detections.append(
                DetectionItem(
                    id=str(uuid.uuid4())[:8],
                    type=DetectionType.SURFACE_ROUGHNESS,
                    subtype="roughness",
                    category="Surface Roughness",
                    parameter="Surface Roughness",
                    specification=raw_spec,
                    checking_method="Surface Roughness Tester",
                    page_number=ctx.page_number,
                    raw_text=txt,
                    nominal=raw_spec,
                    tolerance="",
                    min_limit="",
                    max_limit="",
                    classification="Surface Roughness",
                    zone=ctx.get_zone(merged_box),
                    unit="",
                    bbox=merged_box,
                    angle=sp.angle,
                    confidence=0.90,
                    status=DetectionStatus.AUTO_DETECTED,
                    source=sp.source,
                    source_history=[sp.source],
                )
            )

    return detections, consumed
