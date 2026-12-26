from __future__ import annotations

import os
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict, List, Optional, Tuple
import cv2
import fitz  # PyMuPDF
import numpy as np

from ..models import BBox, ExcludedRegionInfo
from .sheet_templates import identify_sheet_template
from .text_extractor import TextSpan

_OCR_ENGINE = None
_PATCH_OCR_ENGINE = None
_OCR_BACKEND = "none"


_OCR_INIT_ERROR = ""


def _init_ocr():
    global _OCR_ENGINE, _PATCH_OCR_ENGINE, _OCR_BACKEND, _OCR_INIT_ERROR
    if _OCR_ENGINE is not None or _OCR_BACKEND != "none":
        return _OCR_ENGINE, _OCR_BACKEND

    try:
        from paddleocr import PaddleOCR  # type: ignore

        _OCR_ENGINE = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
        _PATCH_OCR_ENGINE = _OCR_ENGINE
        _OCR_BACKEND = "paddleocr"
        return _OCR_ENGINE, _OCR_BACKEND
    except Exception:
        pass

    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore

        try:
            _OCR_ENGINE = RapidOCR(
                det_limit_side_len=1600,
                det_limit_type="min",
                box_thresh=0.29,
                text_score=0.35,
                unclip_ratio=1.6,
                use_cls=False,
                intra_op_num_threads=4,
                inter_op_num_threads=1,
            )
            _PATCH_OCR_ENGINE = RapidOCR(
                det_limit_side_len=736,
                det_limit_type="max",
                box_thresh=0.29,
                text_score=0.35,
                unclip_ratio=1.6,
                use_cls=False,
                intra_op_num_threads=4,
                inter_op_num_threads=1,
            )
        except Exception as kw_exc:
            print(f"[OCR] Tuned RapidOCR kwargs unsupported ({kw_exc}); falling back to default RapidOCR().")
            _OCR_ENGINE = RapidOCR()
            _PATCH_OCR_ENGINE = _OCR_ENGINE

        _OCR_BACKEND = "rapidocr"
        return _OCR_ENGINE, _OCR_BACKEND
    except Exception as exc:
        import traceback
        _OCR_INIT_ERROR = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        _OCR_BACKEND = "unavailable"
        return None, "unavailable"


def get_ocr_backend_name() -> str:
    _, backend = _init_ocr()
    return backend


RE_MALFORMED_PREFIX = re.compile(r"^[.。]|^0\d+$|^\d+\.$")
RE_ENG_TOKEN = re.compile(
    r"^(?:Slot\s+\d|(?:\d+\s*[xX×]\s*)?(?:[Ø∅øΦφ①RrMm]\s*)?\d+(?:[.,]\d+)?(?:\s*(?:[°º]|DEG))?(?:\s*[±+-].*)?|\(\d+(?:[.,]\d+)?\))$",
    re.IGNORECASE,
)


def _span_quality_score(sp: TextSpan) -> Tuple[int, int, int, int, int, float, int]:
    """Rank overlapping OCR readings, preferring complete clean dim tokens & symbols over clipped/upside-down fragments."""
    t = sp.text.strip()
    has_cjk_or_noise = any(ord(ch) > 127 and ch not in "°ºØ∅øΦφ①±×′’²³" for ch in t)
    is_malformed = bool(RE_MALFORMED_PREFIX.match(t)) or has_cjk_or_noise
    clean_eng = 0 if is_malformed else 1
    is_dim_shape = 1 if (clean_eng and RE_ENG_TOKEN.match(t)) else 0
    confident_dim = 1 if (is_dim_shape and sp.confidence >= 0.78) else 0
    has_eng_sym = (
        1
        if (
            clean_eng
            and (is_dim_shape or any(ch in t for ch in "⊥∥⌖⌓⌒"))
            and any(ch in t for ch in ("°", "º", "Ø", "∅", "ø", "Φ", "φ", "①", "±", "×"))
        )
        else 0
    )
    # Prefer orthographic orientations unless a diagonal pass recovered a clearly longer full token (e.g. 118° vs 18°)
    ortho_bonus = 0.08 if sp.angle in (0.0, 270.0) else (0.02 if sp.angle in (90.0, 180.0) else 0.0)
    return (
        clean_eng,
        confident_dim,
        is_dim_shape,
        has_eng_sym,
        len(t) if confident_dim else 0,
        round(sp.confidence + ortho_bonus, 3),
        len(t),
    )


def _bbox_iou(a: BBox, b: BBox) -> float:
    ix0 = max(a.x0, b.x0)
    iy0 = max(a.y0, b.y0)
    ix1 = min(a.x1, b.x1)
    iy1 = min(a.y1, b.y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max(1e-6, a.width * a.height)
    area_b = max(1e-6, b.width * b.height)
    return inter / max(1e-6, min(area_a, area_b))


RE_REFINABLE_SPAN = re.compile(r"^[.。]\d+$|^0\d+$|^\d+\.$")
RE_CLEAN_ANGLE_NUM = {"30", "45", "60", "90", "120", "135", "150"}


def _extract_ocr_items(
    engine,
    backend: str,
    pass_img: np.ndarray,
    keep_box_fn: Optional[Callable[[np.ndarray], bool]] = None,
    use_cls: bool = False,
) -> List[Tuple[List[List[float]], str, float]]:
    items: List[Tuple[List[List[float]], str, float]] = []
    if backend == "paddleocr":
        res = engine.ocr(pass_img, cls=True) or []
        lines = res[0] if res and isinstance(res[0], list) else []
        for item in lines:
            pts, (txt, conf) = item[0], item[1]
            txt = (txt or "").strip()
            if txt:
                items.append((pts, txt, float(conf)))
    elif backend == "rapidocr":
        has_priv_api = all(
            hasattr(engine, attr)
            for attr in ("load_img", "preprocess", "maybe_add_letterbox", "auto_text_det", "_get_origin_points", "get_crop_img_list", "text_rec", "filter_result")
        )
        if (keep_box_fn is None and not use_cls) or not has_priv_api:
            try:
                res, _ = engine(pass_img, use_cls=use_cls)
            except TypeError:
                res, _ = engine(pass_img)
            if res:
                for item in res:
                    pts, txt, conf = item[0], (item[1] or "").strip(), float(item[2])
                    if not txt:
                        continue
                    if keep_box_fn is not None and not keep_box_fn(np.asarray(pts, dtype=np.float64)):
                        continue
                    items.append((pts, txt, conf))
        else:
            img = engine.load_img(pass_img)
            raw_h, raw_w = img.shape[:2]
            op_record: Dict[str, Dict[str, float]] = {}
            img, ratio_h, ratio_w = engine.preprocess(img)
            op_record["preprocess"] = {"ratio_h": ratio_h, "ratio_w": ratio_w}
            img, op_record = engine.maybe_add_letterbox(img, op_record)
            dt_boxes, _ = engine.auto_text_det(img)
            if not dt_boxes:
                return items
            origin_boxes = engine._get_origin_points(dt_boxes, op_record, raw_h, raw_w)
            if keep_box_fn is not None:
                kept_dt = []
                kept_orig = []
                for dt_b, orig_b in zip(dt_boxes, origin_boxes):
                    if keep_box_fn(orig_b):
                        kept_dt.append(dt_b)
                        kept_orig.append(orig_b)
            else:
                kept_dt = list(dt_boxes)
                kept_orig = list(origin_boxes)
            if not kept_dt:
                return items
            crop_list = engine.get_crop_img_list(img, kept_dt)
            if use_cls and getattr(engine, "text_cls", None) is not None:
                crop_list, _, _ = engine.text_cls(crop_list)
            rec_res, _ = engine.text_rec(crop_list, False)
            if not rec_res:
                return items
            dt_filtered, rec_filtered = engine.filter_result(kept_orig, rec_res)
            for b, r in zip(dt_filtered or [], rec_filtered or []):
                txt = (r[0] or "").strip()
                if txt:
                    pts = b.tolist() if hasattr(b, "tolist") else b
                    items.append((pts, txt, float(r[1])))
    return items


def _compute_preliminary_exclusions(
    page: fitz.Page, full_img: np.ndarray, ortho_spans: List[TextSpan]
) -> Tuple[Optional[BBox], List[ExcludedRegionInfo]]:
    """Estimate sheet frame and non-active template zones from 0°/270° spans to prune redundant secondary OCR crops."""
    rect = page.rect
    pw, ph = float(rect.width), float(rect.height)
    big_frame_rects: List[BBox] = []
    structural_rects: List[BBox] = []

    for d in page.get_drawings() or []:
        d_rect = d.get("rect")
        if not d_rect:
            continue
        rw, rh = float(d_rect.width), float(d_rect.height)
        bb = BBox(x0=float(d_rect.x0), y0=float(d_rect.y0), x1=float(d_rect.x1), y1=float(d_rect.y1))
        if rw > pw * 0.68 and rh > ph * 0.68:
            big_frame_rects.append(bb)
        elif (
            (rw < pw * 0.14 and rh > ph * 0.12 and rw > 12.0)
            or (rh < ph * 0.14 and rw > pw * 0.12 and rh > 12.0)
            or (
                ((rw > pw * 0.08 and rh > 14.0) or (rh > ph * 0.08 and rw > 14.0))
                and rw < pw * 0.45
                and rh < ph * 0.45
                and (rw * rh) < (pw * ph * 0.16)
            )
        ):
            structural_rects.append(bb)

    if not big_frame_rects:
        ds_scale = 100.0 / 72.0
        ds_w = max(64, int(round(pw * ds_scale)))
        ds_h = max(64, int(round(ph * ds_scale)))
        small = cv2.resize(full_img, (ds_w, ds_h), interpolation=cv2.INTER_AREA)
        gray = cv2.cvtColor(small, cv2.COLOR_RGB2GRAY) if small.ndim == 3 else small
        _, bw = cv2.threshold(gray, 200, 255, cv2.THRESH_BINARY_INV)
        contours, _ = cv2.findContours(bw, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        for c in contours:
            x, y, w, h = cv2.boundingRect(c)
            pw_c, ph_c = w / ds_scale, h / ds_scale
            if pw_c > pw * 0.68 and ph_c > ph * 0.68:
                big_frame_rects.append(
                    BBox(x0=x / ds_scale, y0=y / ds_scale, x1=(x + w) / ds_scale, y1=(y + h) / ds_scale)
                )

    inner_frame: Optional[BBox] = None
    if big_frame_rects:
        big_frame_rects.sort(key=lambda b: b.width * b.height, reverse=True)
        unique_big: List[BBox] = []
        for b in big_frame_rects:
            if not any(
                abs(u.x0 - b.x0) < 3.0 and abs(u.y0 - b.y0) < 3.0 and abs(u.x1 - b.x1) < 3.0 and abs(u.y1 - b.y1) < 3.0
                for u in unique_big
            ):
                unique_big.append(b)
        inner_frame = unique_big[1] if len(unique_big) >= 2 else unique_big[0]

    _, excluded = identify_sheet_template(pw, ph, inner_frame, ortho_spans, structural_rects)
    return inner_frame, excluded


def _is_secondary_box_needed(
    cand_box: BBox,
    inner_frame: Optional[BBox],
    prelim_excluded: List[ExcludedRegionInfo],
) -> bool:
    """Return False when a secondary-pass text box lies strictly inside confirmed border/template exclusions."""
    if inner_frame is not None:
        if (
            cand_box.cx < inner_frame.x0 - 1.5
            or cand_box.cx > inner_frame.x1 + 1.5
            or cand_box.cy < inner_frame.y0 - 1.5
            or cand_box.cy > inner_frame.y1 + 1.5
        ):
            return False

    for er in prelim_excluded:
        if "Border Grid Band" in er.label:
            continue
        zb = er.bbox
        if (zb.x0 + 6.0) <= cand_box.cx <= (zb.x1 - 6.0) and (zb.y0 + 6.0) <= cand_box.cy <= (zb.y1 - 6.0):
            return False

    return True


def _is_verified_patch_match(best_sp: TextSpan, matched_phrase: bool, is_single_digit: bool, orig_text: str) -> bool:
    if matched_phrase:
        return True
    bt = best_sp.text.strip()
    if best_sp.confidence < 0.90 or RE_MALFORMED_PREFIX.match(bt):
        return False
    if orig_text in RE_CLEAN_ANGLE_NUM:
        return any(ch in bt for ch in ("°", "º")) and RE_ENG_TOKEN.match(bt) is not None
    if is_single_digit or RE_REFINABLE_SPAN.match(orig_text):
        return (
            len(bt) >= 2
            and RE_ENG_TOKEN.match(bt) is not None
            and ("." in bt or any(ch in bt for ch in ("°", "º", "Ø", "∅", "ø", "Φ", "φ", "±", "×")))
        )
    return False


def _eval_patch_rotation(
    patch: np.ndarray,
    pix_w: int,
    pix_h: int,
    cx0: float,
    cy0: float,
    sp: TextSpan,
    pnum: int,
    ref_scale: float,
    bpx: int,
    is_single_digit: bool,
    rot_deg: float,
    engine,
    backend: str,
) -> Tuple[Optional[TextSpan], bool]:
    ih, iw = patch.shape[:2]
    center = (iw / 2.0, ih / 2.0)
    M = cv2.getRotationMatrix2D(center, rot_deg, 1.0)
    cos = abs(M[0, 0])
    sin = abs(M[0, 1])
    nw = int(ih * sin + iw * cos)
    nh = int(ih * cos + iw * sin)
    M[0, 2] += (nw / 2.0) - center[0]
    M[1, 2] += (nh / 2.0) - center[1]
    rot_img = cv2.warpAffine(patch, M, (nw, nh), borderValue=(255, 255, 255))
    M_inv = cv2.invertAffineTransform(M)

    best_cand: Optional[TextSpan] = None
    matched_phrase = False
    for pts, txt, conf in _extract_ocr_items(engine, backend, rot_img):
        arr = np.asarray(pts, dtype=np.float64)
        orig = (M_inv[:, :2] @ arr.T + M_inv[:, 2:3]).T
        bx0 = max(0.0, min(float(pix_w), float(orig[:, 0].min() - bpx)))
        by0 = max(0.0, min(float(pix_h), float(orig[:, 1].min() - bpx)))
        bx1 = max(0.0, min(float(pix_w), float(orig[:, 0].max() - bpx)))
        by1 = max(0.0, min(float(pix_h), float(orig[:, 1].max() - bpx)))
        cand_box = BBox(
            x0=cx0 + bx0 / ref_scale,
            y0=cy0 + by0 / ref_scale,
            x1=cx0 + bx1 / ref_scale,
            y1=cy0 + by1 / ref_scale,
        )
        if _bbox_iou(cand_box, sp.bbox) < 0.25:
            continue
        if abs(cand_box.cx - sp.bbox.cx) > 22.0 or abs(cand_box.cy - sp.bbox.cy) > 22.0:
            continue
        if not any(ch.isalnum() for ch in txt):
            continue
        norm_ang = float(rot_deg % 360.0)
        cand_sp = TextSpan(
            page_number=pnum,
            text=txt,
            bbox=cand_box,
            angle=norm_ang,
            font_size=max(6.0, min(cand_box.width, cand_box.height) * 0.8),
            font_name="OCR",
            source=f"ocr_patch_{int(rot_deg)}",
            confidence=conf,
        )
        if is_single_digit and any(k in txt.lower() for k in ("point", "scale", "detail")):
            return cand_sp, True
        if best_cand is None or _span_quality_score(cand_sp) > _span_quality_score(best_cand):
            best_cand = cand_sp
    return best_cand, matched_phrase


def _refine_suspicious_spans(
    page: fitz.Page,
    pnum: int,
    spans: List[TextSpan],
    engine,
    backend: str,
) -> List[TextSpan]:
    """Re-run high-DPI padded rotated crops on clipped, upside-down, or un-suffixed angular spans."""
    pw, ph = float(page.rect.width), float(page.rect.height)
    ref_dpi = 432
    ref_scale = ref_dpi / 72.0
    bpx = 36
    pad_pt = 16.0
    patch_engine = _PATCH_OCR_ENGINE if (_PATCH_OCR_ENGINE is not None and backend == "rapidocr") else engine

    refined_count = 0
    out: List[TextSpan] = []
    patch_jobs: List[Tuple[int, np.ndarray, int, int, float, float, TextSpan, bool]] = []

    # Render all suspicious crops on the main thread because fitz.Page is not thread-safe
    for sp in spans:
        t = sp.text.strip()
        in_inner = (0.12 * pw <= sp.bbox.cx <= 0.88 * pw) and (0.08 * ph <= sp.bbox.cy <= 0.92 * ph)
        is_single_digit = len(t) == 1 and t.isdigit()
        is_diag_single = abs((sp.angle % 90.0) - 45.0) < 10.0 and is_single_digit
        is_upside_down_single = sp.angle == 180.0 and is_single_digit
        needs_refine = in_inner and refined_count < 160 and (
            bool(RE_REFINABLE_SPAN.match(t))
            or t in RE_CLEAN_ANGLE_NUM
            or sp.uncertain_inversion
            or is_single_digit
        )
        if not needs_refine:
            out.append(sp)
            continue

        refined_count += 1
        cur_pad = 24.0 if (is_diag_single or is_upside_down_single) else (20.0 if is_single_digit else pad_pt)
        cx0 = max(0.0, sp.bbox.x0 - cur_pad)
        cy0 = max(0.0, sp.bbox.y0 - cur_pad)
        cx1 = min(pw, sp.bbox.x1 + cur_pad)
        cy1 = min(ph, sp.bbox.y1 + cur_pad)
        pix_c = page.get_pixmap(dpi=ref_dpi, clip=fitz.Rect(cx0, cy0, cx1, cy1), alpha=False)
        patch = np.frombuffer(pix_c.samples, dtype=np.uint8).reshape(pix_c.height, pix_c.width, pix_c.n).copy()
        patch = cv2.copyMakeBorder(patch, bpx, bpx, bpx, bpx, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        slot = len(out)
        out.append(sp)
        patch_jobs.append((slot, patch, pix_c.width, pix_c.height, cx0, cy0, sp, is_single_digit))

    if not patch_jobs:
        return out

    best_by_slot: Dict[int, TextSpan] = {slot: sp_item for slot, _, _, _, _, _, sp_item, _ in patch_jobs}
    matched_slots = set()
    workers = min(4, os.cpu_count() or 4) if backend == "rapidocr" else 1

    def _run_batch(jobs_subset, angles):
        tasks = [(job, rot_deg) for job in jobs_subset for rot_deg in angles]
        if workers > 1 and len(tasks) > 1:
            with ThreadPoolExecutor(max_workers=min(workers, len(tasks))) as ex:
                batch_res = list(
                    ex.map(
                        lambda pair: (
                            pair[0][0],
                            pair[0][6],
                            pair[0][7],
                            _eval_patch_rotation(
                                pair[0][1],
                                pair[0][2],
                                pair[0][3],
                                pair[0][4],
                                pair[0][5],
                                pair[0][6],
                                pnum,
                                ref_scale,
                                bpx,
                                pair[0][7],
                                pair[1],
                                patch_engine,
                                backend,
                            ),
                        ),
                        tasks,
                    )
                )
        else:
            batch_res = [
                (
                    job[0],
                    job[6],
                    job[7],
                    _eval_patch_rotation(
                        job[1],
                        job[2],
                        job[3],
                        job[4],
                        job[5],
                        job[6],
                        pnum,
                        ref_scale,
                        bpx,
                        job[7],
                        rot_deg,
                        patch_engine,
                        backend,
                    ),
                )
                for job, rot_deg in tasks
            ]
        for slot, orig_sp, is_sd, (cand_sp, is_phrase) in batch_res:
            if cand_sp is None:
                continue
            if is_phrase:
                best_by_slot[slot] = cand_sp
                matched_slots.add(slot)
            elif slot not in matched_slots and _span_quality_score(cand_sp) > _span_quality_score(best_by_slot[slot]):
                best_by_slot[slot] = cand_sp

    # Stage 1: Orthographic angles in parallel across all patches
    _run_batch(patch_jobs, (0.0, -90.0, 90.0, 180.0))

    # Stage 2: Diagonal angles only for patches that are not yet high-confidence verified
    remaining_jobs = [
        job
        for job in patch_jobs
        if not _is_verified_patch_match(best_by_slot[job[0]], job[0] in matched_slots, job[7], job[6].text.strip())
    ]
    if remaining_jobs:
        _run_batch(remaining_jobs, (45.0, -45.0, 135.0, -135.0))

    drop_slots = set()
    for slot, _, _, _, _, _, _, _ in patch_jobs:
        best_sp = best_by_slot[slot]
        bt = best_sp.text.strip()
        if abs((best_sp.angle % 90.0) - 45.0) < 10.0 and len(bt) == 1 and bt.isdigit():
            drop_slots.add(slot)
        else:
            out[slot] = best_sp

    return [sp for idx, sp in enumerate(out) if idx not in drop_slots]


def _run_tile_pass(
    tile_img: np.ndarray,
    tx0: int,
    ty0: int,
    tw: int,
    th: int,
    pass_angle: float,
    pnum: int,
    scale: float,
    engine,
    backend: str,
    keep_box_fn: Optional[Callable[[np.ndarray], bool]] = None,
) -> List[TextSpan]:
    if pass_angle == 0.0:
        pass_img = tile_img
    elif pass_angle == 270.0:
        pass_img = np.ascontiguousarray(np.rot90(tile_img, k=3))
    elif pass_angle == 90.0:
        pass_img = np.ascontiguousarray(np.rot90(tile_img, k=1))
    elif pass_angle == 180.0:
        pass_img = np.ascontiguousarray(np.rot90(tile_img, k=2))
    else:
        pass_img = tile_img

    out: List[TextSpan] = []
    for pts, txt, conf in _extract_ocr_items(engine, backend, pass_img, keep_box_fn=keep_box_fn):
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        rx0, ry0, rx1, ry1 = min(xs), min(ys), max(xs), max(ys)
        ux0, uy0, ux1, uy1 = _unrotate_box(rx0, ry0, rx1, ry1, pass_angle, tw, th)
        bx0, by0 = tx0 + ux0, ty0 + uy0
        bx1, by1 = tx0 + ux1, ty0 + uy1
        out.append(
            TextSpan(
                page_number=pnum,
                text=txt,
                bbox=BBox(x0=bx0 / scale, y0=by0 / scale, x1=bx1 / scale, y1=by1 / scale),
                angle=pass_angle,
                font_size=max(6.0, min(bx1 - bx0, by1 - by0) / scale * 0.8),
                font_name="OCR",
                source=f"ocr_{int(pass_angle)}",
                confidence=conf,
            )
        )
    return out


def _run_diag_pass(
    act_img: np.ndarray,
    ax0: int,
    ay0: int,
    aw: int,
    ah: int,
    diag_deg: float,
    pnum: int,
    scale: float,
    engine,
    backend: str,
    inner_frame: Optional[BBox],
    prelim_excluded: List[ExcludedRegionInfo],
) -> List[TextSpan]:
    acenter = (aw / 2.0, ah / 2.0)
    M = cv2.getRotationMatrix2D(acenter, diag_deg, 1.0)
    cos = abs(M[0, 0])
    sin = abs(M[0, 1])
    nw = int(ah * sin + aw * cos)
    nh = int(ah * cos + aw * sin)
    M[0, 2] += (nw / 2.0) - acenter[0]
    M[1, 2] += (nh / 2.0) - acenter[1]
    rot_act = cv2.warpAffine(act_img, M, (nw, nh), borderValue=(255, 255, 255))
    M_inv = cv2.invertAffineTransform(M)

    def _keep_diag_box(orig_b: np.ndarray) -> bool:
        arr = np.asarray(orig_b, dtype=np.float64)
        orig = (M_inv[:, :2] @ arr.T + M_inv[:, 2:3]).T
        bx0 = ax0 + max(0.0, float(orig[:, 0].min()))
        by0 = ay0 + max(0.0, float(orig[:, 1].min()))
        bx1 = ax0 + min(float(aw), float(orig[:, 0].max()))
        by1 = ay0 + min(float(ah), float(orig[:, 1].max()))
        cand_box = BBox(x0=bx0 / scale, y0=by0 / scale, x1=bx1 / scale, y1=by1 / scale)
        return _is_secondary_box_needed(cand_box, inner_frame, prelim_excluded)

    out: List[TextSpan] = []
    for pts, txt, conf in _extract_ocr_items(engine, backend, rot_act, keep_box_fn=_keep_diag_box, use_cls=True):
        arr = np.asarray(pts, dtype=np.float64)
        orig = (M_inv[:, :2] @ arr.T + M_inv[:, 2:3]).T
        bx0 = ax0 + max(0.0, float(orig[:, 0].min()))
        by0 = ay0 + max(0.0, float(orig[:, 1].min()))
        bx1 = ax0 + min(float(aw), float(orig[:, 0].max()))
        by1 = ay0 + min(float(ah), float(orig[:, 1].max()))
        out.append(
            TextSpan(
                page_number=pnum,
                text=txt,
                bbox=BBox(x0=bx0 / scale, y0=by0 / scale, x1=bx1 / scale, y1=by1 / scale),
                angle=float(diag_deg % 360.0),
                font_size=max(6.0, min(bx1 - bx0, by1 - by0) / scale * 0.65),
                font_name="OCR",
                source=f"ocr_{int(diag_deg)}",
                confidence=conf,
            )
        )
    return out


def run_ocr_on_pages(pdf_path: str, page_numbers: List[int], dpi: int = 360) -> Tuple[List[TextSpan], List[str]]:
    """Run local 2x2 tiled OCR + targeted rotated-crop refinement across scanned/vector PDF pages."""
    warnings: List[str] = []
    spans_out: List[TextSpan] = []

    if not page_numbers:
        return spans_out, warnings

    engine, backend = _init_ocr()
    if engine is None:
        err_note = f" ({_OCR_INIT_ERROR})" if _OCR_INIT_ERROR else ""
        warnings.append(
            f"Scanned/image content detected on page(s) {page_numbers}, but local OCR engine (PaddleOCR/RapidOCR) "
            f"could not start in this Python environment{err_note}. Please check terminal logs."
        )
        return spans_out, warnings

    doc = fitz.open(pdf_path)
    scale = dpi / 72.0
    max_workers = min(4, os.cpu_count() or 4) if backend == "rapidocr" else 1

    try:
        deduped_all: List[TextSpan] = []
        for pnum in page_numbers:
            if pnum < 1 or pnum > len(doc):
                continue
            page = doc[pnum - 1]
            pix = page.get_pixmap(dpi=dpi, alpha=False)
            full_img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n).copy()
            fw, fh = pix.width, pix.height

            # 2x2 overlapping tiles preserve stroke detail below RapidOCR's det_limit_side_len cap
            xm, ym = fw // 2, fh // 2
            pad_px = int(28 * scale)
            tile_specs = [
                (0, 0, min(fw, xm + pad_px), min(fh, ym + pad_px)),
                (max(0, xm - pad_px), 0, fw, min(fh, ym + pad_px)),
                (0, max(0, ym - pad_px), min(fw, xm + pad_px), fh),
                (max(0, xm - pad_px), max(0, ym - pad_px), fw, fh),
            ]
            tile_arrays = [(tx0, ty0, full_img[ty0:ty1, tx0:tx1]) for tx0, ty0, tx1, ty1 in tile_specs]

            # Phase A: Primary orthographic passes (0° & 270°, unfiltered) in parallel
            primary_tasks = [
                (tile_img, tx0, ty0, tile_img.shape[1], tile_img.shape[0], pass_ang)
                for tx0, ty0, tile_img in tile_arrays
                for pass_ang in (0.0, 270.0)
            ]
            page_raw: List[TextSpan] = []
            if max_workers > 1:
                with ThreadPoolExecutor(max_workers=max_workers) as ex:
                    for chunk in ex.map(
                        lambda args: _run_tile_pass(*args, pnum, scale, engine, backend, None),
                        primary_tasks,
                    ):
                        page_raw.extend(chunk)
            else:
                for args in primary_tasks:
                    page_raw.extend(_run_tile_pass(*args, pnum, scale, engine, backend, None))

            # Build sheet exclusions so secondary passes skip redundant text_rec in borders/title/tables
            inner_frame, prelim_excluded = _compute_preliminary_exclusions(page, full_img, page_raw)

            # Phase B: Secondary orthographic (90° & 180°) + active-interior ±45° diagonal passes in parallel
            def _make_tile_keep_fn(tx0: int, ty0: int, tw: int, th: int, pass_ang: float):
                def _keep(orig_b: np.ndarray) -> bool:
                    xs = orig_b[:, 0]
                    ys = orig_b[:, 1]
                    rx0, ry0, rx1, ry1 = float(xs.min()), float(ys.min()), float(xs.max()), float(ys.max())
                    ux0, uy0, ux1, uy1 = _unrotate_box(rx0, ry0, rx1, ry1, pass_ang, tw, th)
                    cand_box = BBox(
                        x0=(tx0 + ux0) / scale,
                        y0=(ty0 + uy0) / scale,
                        x1=(tx0 + ux1) / scale,
                        y1=(ty0 + uy1) / scale,
                    )
                    return _is_secondary_box_needed(cand_box, inner_frame, prelim_excluded)
                return _keep

            secondary_tile_tasks = [
                (
                    tile_img,
                    tx0,
                    ty0,
                    tile_img.shape[1],
                    tile_img.shape[0],
                    pass_ang,
                    _make_tile_keep_fn(tx0, ty0, tile_img.shape[1], tile_img.shape[0], pass_ang),
                )
                for tx0, ty0, tile_img in tile_arrays
                for pass_ang in (90.0, 180.0)
            ]

            ax0, ay0_top = int(0.10 * fw), int(0.08 * fh)
            ax1, ay1_bot = int(0.88 * fw), int(0.90 * fh)
            ay_mid_hi = int(0.54 * fh)
            ay_mid_lo = int(0.46 * fh)
            diag_tasks = []
            for ay0, ay1 in ((ay0_top, ay_mid_hi), (ay_mid_lo, ay1_bot)):
                if ax1 <= ax0 + 40 or ay1 <= ay0 + 40:
                    continue
                act_img = full_img[ay0:ay1, ax0:ax1]
                ah, aw = act_img.shape[:2]
                for diag_deg in (45.0, -45.0):
                    diag_tasks.append((act_img, ax0, ay0, aw, ah, diag_deg))

            if max_workers > 1:
                with ThreadPoolExecutor(max_workers=max_workers) as ex:
                    fut_tiles = [
                        ex.submit(_run_tile_pass, ti, tx0, ty0, tw, th, ang, pnum, scale, engine, backend, kfn)
                        for ti, tx0, ty0, tw, th, ang, kfn in secondary_tile_tasks
                    ]
                    fut_diags = [
                        ex.submit(
                            _run_diag_pass,
                            act_img,
                            dx0,
                            dy0,
                            dw,
                            dh,
                            ddeg,
                            pnum,
                            scale,
                            engine,
                            backend,
                            inner_frame,
                            prelim_excluded,
                        )
                        for act_img, dx0, dy0, dw, dh, ddeg in diag_tasks
                    ]
                    for fut in fut_tiles:
                        page_raw.extend(fut.result())
                    for fut in fut_diags:
                        page_raw.extend(fut.result())
            else:
                for ti, tx0, ty0, tw, th, ang, kfn in secondary_tile_tasks:
                    page_raw.extend(_run_tile_pass(ti, tx0, ty0, tw, th, ang, pnum, scale, engine, backend, kfn))
                for act_img, dx0, dy0, dw, dh, ddeg in diag_tasks:
                    page_raw.extend(
                        _run_diag_pass(
                            act_img,
                            dx0,
                            dy0,
                            dw,
                            dh,
                            ddeg,
                            pnum,
                            scale,
                            engine,
                            backend,
                            inner_frame,
                            prelim_excluded,
                        )
                    )

            count_270 = sum(1 for s in page_raw if s.angle == 270.0 and len(s.text) >= 3)
            count_90 = sum(1 for s in page_raw if s.angle == 90.0 and len(s.text) >= 3)

            page_deduped: List[TextSpan] = []
            for sp in sorted(page_raw, key=_span_quality_score, reverse=True):
                sp_digits = any(ch.isdigit() for ch in sp.text)
                if any(
                    (
                        (abs(d.bbox.cx - sp.bbox.cx) < 10.0 and abs(d.bbox.cy - sp.bbox.cy) < 10.0)
                        or _bbox_iou(d.bbox, sp.bbox) >= 0.45
                        or (
                            sp_digits
                            and len(sp.text.strip()) < len(d.text.strip())
                            and _bbox_iou(d.bbox, sp.bbox) >= 0.65
                        )
                    )
                    for d in page_deduped
                ):
                    continue
                if sp.angle == 90.0 and sp.text.strip() in ("6", "9") and count_270 >= count_90:
                    sp.uncertain_inversion = True
                page_deduped.append(sp)

            page_refined = _refine_suspicious_spans(page, pnum, page_deduped, engine, backend)

            # Final sub-box cleanup in case refinement expanded a clipped span across an existing neighbor
            final_page_spans: List[TextSpan] = []
            for sp in sorted(page_refined, key=_span_quality_score, reverse=True):
                if any(
                    (abs(d.bbox.cx - sp.bbox.cx) < 10.0 and abs(d.bbox.cy - sp.bbox.cy) < 10.0)
                    or _bbox_iou(d.bbox, sp.bbox) >= 0.50
                    for d in final_page_spans
                ):
                    continue
                final_page_spans.append(sp)

            deduped_all.extend(final_page_spans)

        spans_out = deduped_all
    finally:
        doc.close()

    return spans_out, warnings


def _unrotate_box(
    x0: float, y0: float, x1: float, y1: float, pass_angle: float, orig_w: int, orig_h: int
) -> Tuple[float, float, float, float]:
    if pass_angle == 0.0:
        return x0, y0, x1, y1
    if pass_angle == 270.0:
        nx0, nx1 = y0, y1
        ny0, ny1 = orig_h - x1, orig_h - x0
        return min(nx0, nx1), min(ny0, ny1), max(nx0, nx1), max(ny0, ny1)
    if pass_angle == 90.0:
        nx0, nx1 = orig_w - y1, orig_w - y0
        ny0, ny1 = x0, x1
        return min(nx0, nx1), min(ny0, ny1), max(nx0, nx1), max(ny0, ny1)
    if pass_angle == 180.0:
        nx0, nx1 = orig_w - x1, orig_w - x0
        ny0, ny1 = orig_h - y1, orig_h - y0
        return min(nx0, nx1), min(ny0, ny1), max(nx0, nx1), max(ny0, ny1)
    return x0, y0, x1, y1
