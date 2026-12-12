#!/usr/bin/env python3
"""
Thin deterministic PDF & image preprocessing CLI for arch-scan-to-cad.

Key design invariants (ADR-002 / ADR-007):
- Never hardcode machine-specific paths; all paths come from CLI args.
- Always inspect embedded native image pixels to avoid A4-box downsampling traps.
- Non-destructive visual enhancement: preserve raw images alongside enhanced outputs.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path
from typing import Any, Iterable

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageDraw, ImageOps

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core.geom_engine import (
    OPENING_SLAB_KINDS,
    build_wings_map,
    make_rotated_rect_polygon,
    make_strip_polygon,
    resolve_circle_diameter,
    resolve_oblique_pt,
    resolve_pt,
    resolve_slab_polygon,
)

# Avoid PIL DecompressionBombWarning on legitimate A0 300-DPI blueprints (>100MP)
Image.MAX_IMAGE_PIXELS = None


def parse_pages(spec: str, total_pages: int) -> list[int]:
    """Parse 1-based page spec like '1,3-5,10' or 'all'."""
    if spec.strip().lower() == "all":
        return list(range(1, total_pages + 1))
    result: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            a, b = part.split("-", 1)
            result.extend(range(int(a), int(b) + 1))
        else:
            result.append(int(part))
    return [p for p in result if 1 <= p <= total_pages]


def _open_image_rgb(path: str | Path) -> Image.Image:
    """Open an image and honor EXIF orientation tags (crucial for smartphone photos!)."""
    with Image.open(path) as im:
        return ImageOps.exif_transpose(im).convert("RGB")


def get_embedded_image_sizes(page) -> list[tuple[int, int]]:
    """Query native pixel dimensions of embedded raster images (including inside Form XObjects)."""
    sizes: list[tuple[int, int]] = []

    def _scan_form(form_obj, depth: int = 0) -> None:
        if depth > 4 or len(sizes) >= 64:
            return
        n_sub = pdfium_c.FPDFFormObj_CountObjects(form_obj)
        for k in range(min(n_sub, 1000)):
            sub = pdfium_c.FPDFFormObj_GetObject(form_obj, k)
            tp = pdfium_c.FPDFPageObj_GetType(sub)
            if tp == pdfium_c.FPDF_PAGEOBJ_IMAGE:
                wx, hx = pdfium_c.c_uint(0), pdfium_c.c_uint(0)
                if pdfium_c.FPDFImageObj_GetImagePixelSize(sub, wx, hx):
                    sizes.append((int(wx.value), int(hx.value)))
            elif tp == pdfium_c.FPDF_PAGEOBJ_FORM:
                _scan_form(sub, depth + 1)

    n_obj = pdfium_c.FPDFPage_CountObjects(page.raw)
    for j in range(min(n_obj, 5000)):
        obj = pdfium_c.FPDFPage_GetObject(page.raw, j)
        tp = pdfium_c.FPDFPageObj_GetType(obj)
        if tp == pdfium_c.FPDF_PAGEOBJ_IMAGE:
            wx, hx = pdfium_c.c_uint(0), pdfium_c.c_uint(0)
            if pdfium_c.FPDFImageObj_GetImagePixelSize(obj, wx, hx):
                sizes.append((int(wx.value), int(hx.value)))
        elif tp == pdfium_c.FPDF_PAGEOBJ_FORM:
            _scan_form(obj, 1)
    return sizes


def render_page_native(
    doc: pdfium.PdfDocument,
    page_1idx: int,
    max_side: int = 10000,
    extra_rotate: int = 0,
) -> tuple[Image.Image, dict]:
    """Render a PDF page near its embedded image native resolution."""
    page = doc[page_1idx - 1]
    w_pt, h_pt = page.get_size()
    rot = page.get_rotation()
    img_sizes = get_embedded_image_sizes(page)
    native_max = max((max(w, h) for w, h in img_sizes), default=0)

    if native_max > 0:
        target = min(native_max, max_side)
    else:
        # Pure vector fallback (~250 DPI)
        target = min(int(max(w_pt, h_pt) * 250.0 / 72.0), max_side)

    scale = target / max(w_pt, h_pt)
    bmp = page.render(scale=scale)
    pil_img = bmp.to_pil().convert("RGB")
    bmp.close()
    page.close()

    if extra_rotate % 360 != 0:
        # PIL rotate is CCW; clockwise rotation = -extra_rotate
        pil_img = pil_img.rotate(-(extra_rotate % 360), expand=True)

    meta = {
        "page": page_1idx,
        "w_mm": round(w_pt * 25.4 / 72.0, 1),
        "h_mm": round(h_pt * 25.4 / 72.0, 1),
        "pdf_rot": rot,
        "extra_rot": extra_rotate % 360,
        "embedded_img_px": img_sizes,
        "rendered_px": [pil_img.width, pil_img.height],
    }
    return pil_img, meta


def _estimate_illumination_bg(ch: np.ndarray, scale: float = 0.25) -> np.ndarray:
    """Fast 4x downsampled Gaussian background estimation for shadow/illumination normalization."""
    h, w = ch.shape[:2]
    if min(h, w) >= 240:
        sw, sh = max(32, int(round(w * scale))), max(32, int(round(h * scale)))
        small = cv2.resize(ch, (sw, sh), interpolation=cv2.INTER_AREA)
        k = max(21, (min(sh, sw) // 16) | 1)
        k = min(k, 101)
        bg_small = cv2.GaussianBlur(small, (k, k), 0)
        return cv2.resize(bg_small, (w, h), interpolation=cv2.INTER_LINEAR)
    k = max(21, (min(h, w) // 8) | 1)
    return cv2.GaussianBlur(ch, (k, k), 0)


def enhance_image(pil_img: Image.Image, mode: str) -> Image.Image:
    """
    Lightweight non-destructive OpenCV enhancement tailored for engineering scans:
    - blueprint: extract R channel (blue ink darkest, yellow/brown paper brightest) + auto-detect inverted
      cyanotype (white lines on dark blue background) + fast 4x illumination norm + gentle CLAHE
    - shadow: fast 4x downsampled large-kernel illumination division + gentle CLAHE to strip phone shadows
    - gray_gamma: fast illumination division + gamma darkening for faded monochrome scans
    """
    if mode == "none":
        return pil_img

    rgb = np.array(pil_img)

    if mode == "blueprint":
        red = rgb[:, :, 0]
        blue = rgb[:, :, 2]
        # Auto-detect traditional white-lines-on-dark-blue cyanotype blueprint
        if float(np.median(red)) < 105.0 and float(np.mean(blue)) > float(np.mean(red)) + 18.0:
            work = 255 - red
        else:
            work = red
        bg = _estimate_illumination_bg(work)
        norm = np.clip(work.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0) * 245.0, 0, 255).astype(np.uint8)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        out = clahe.apply(norm)
        return Image.fromarray(out).convert("RGB")

    if mode == "shadow":
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        bg = _estimate_illumination_bg(l_ch)
        l_norm = np.clip(l_ch.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0) * 238.0, 0, 255).astype(np.uint8)
        clahe = cv2.createCLAHE(clipLimit=1.8, tileGridSize=(8, 8))
        l_enh = clahe.apply(l_norm)
        merged = cv2.merge([l_enh, a_ch, b_ch])
        out = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
        return Image.fromarray(out)

    if mode == "gray_gamma":
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        bg = _estimate_illumination_bg(gray)
        norm = np.clip(gray.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0) * 245.0, 0, 255).astype(np.uint8)
        # Gamma > 1 darkens faint pencil/ink lines without hard binarization
        lut = np.array([min(255, int(((i / 255.0) ** 1.45) * 255.0)) for i in range(256)], dtype=np.uint8)
        out = cv2.LUT(norm, lut)
        return Image.fromarray(out).convert("RGB")

    raise ValueError(f"Unsupported enhance mode: {mode}")


def save_image(img: Image.Image, path: Path, max_dim: int | None = None, quality: int = 92) -> tuple[int, int]:
    """Save image (optionally downscaling only if > max_dim)."""
    out_img = img
    if max_dim and max(img.width, img.height) > max_dim:
        ratio = max_dim / max(img.width, img.height)
        out_img = img.resize((max(1, int(img.width * ratio)), max(1, int(img.height * ratio))), Image.Resampling.LANCZOS)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() in {".jpg", ".jpeg"}:
        out_img.save(path, quality=quality)
    else:
        out_img.save(path)
    return out_img.size


def cmd_inspect(args: argparse.Namespace) -> None:
    pdf_path = Path(args.pdf)
    doc = pdfium.PdfDocument(str(pdf_path))
    pages = []
    for i in range(len(doc)):
        page = doc[i]
        w_pt, h_pt = page.get_size()
        img_sizes = get_embedded_image_sizes(page)
        n_obj = pdfium_c.FPDFPage_CountObjects(page.raw)
        tp = page.get_textpage()
        txt_len = len(tp.get_text_range().strip())
        tp.close()
        rot = page.get_rotation()
        page.close()
        pages.append({
            "page": i + 1,
            "w_mm": round(w_pt * 25.4 / 72.0, 1),
            "h_mm": round(h_pt * 25.4 / 72.0, 1),
            "rot": rot,
            "n_obj": n_obj,
            "embedded_img_px": img_sizes,
            "text_len": txt_len,
        })
    doc.close()
    result = {
        "file": str(pdf_path.name),
        "size_mb": round(pdf_path.stat().st_size / (1024 * 1024), 2),
        "n_pages": len(pages),
        "pages": pages,
    }
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


def cmd_render(args: argparse.Namespace) -> None:
    pdf_path = Path(args.pdf)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    doc = pdfium.PdfDocument(str(pdf_path))
    page_list = parse_pages(args.pages, len(doc))
    manifest = []

    for pno in page_list:
        raw_img, meta = render_page_native(doc, pno, max_side=args.max_side, extra_rotate=args.rotate)
        prefix = args.prefix or pdf_path.stem

        sub_images: list[tuple[str, Image.Image]] = []
        if args.split_y is not None:
            y_px = int(raw_img.height * args.split_y)
            overlap_px = int(raw_img.height * 0.02)
            sub_images.append((f"{prefix}_p{pno:02d}_top", raw_img.crop((0, 0, raw_img.width, min(raw_img.height, y_px + overlap_px)))))
            sub_images.append((f"{prefix}_p{pno:02d}_bot", raw_img.crop((0, max(0, y_px - overlap_px), raw_img.width, raw_img.height))))
        else:
            sub_images.append((f"{prefix}_p{pno:02d}", raw_img))

        for name, sub_im in sub_images:
            raw_path = out_dir / f"{name}_raw.{args.fmt}"
            sz = save_image(sub_im, raw_path)
            entry = {**meta, "name": name, "raw_path": str(raw_path), "saved_px": list(sz)}

            if args.overview:
                ov_path = out_dir / f"{name}_overview.jpg"
                save_image(sub_im, ov_path, max_dim=2000, quality=88)
                entry["overview_path"] = str(ov_path)

            if args.enhance != "none":
                enh_im = enhance_image(sub_im, args.enhance)
                enh_path = out_dir / f"{name}_{args.enhance}.{args.fmt}"
                save_image(enh_im, enh_path)
                entry["enhanced_path"] = str(enh_path)
            manifest.append(entry)
            print(f"[render] {name}: {sz} -> {raw_path}", flush=True)

    doc.close()
    (out_dir / "render_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def cmd_crop(args: argparse.Namespace) -> None:
    img = _open_image_rgb(args.image)
    w, h = img.size
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    for item in args.boxes.split(";"):
        item = item.strip()
        if not item:
            continue
        name, coords = item.split(":", 1)
        x0, y0, x1, y1 = [float(v) for v in coords.split(",")]
        box = (
            max(0, int(round(x0 * w))),
            max(0, int(round(y0 * h))),
            min(w, int(round(x1 * w))),
            min(h, int(round(y1 * h))),
        )
        sub = img.crop(box)
        raw_out = out_dir / f"{name}.jpg"
        sz = save_image(sub, raw_out, max_dim=args.max_dim)
        print(f"[crop] {name}: box={box} saved={sz} -> {raw_out}")

        if args.enhance != "none":
            enh = enhance_image(sub, args.enhance)
            enh_out = out_dir / f"{name}_{args.enhance}.jpg"
            save_image(enh, enh_out, max_dim=args.max_dim)
            print(f"[crop-enh] {name}: -> {enh_out}")


def cmd_axis_bands(args: argparse.Namespace) -> None:
    """Extract top/bottom/left/right axis & dimension strips for 100% grid closure checks."""
    img = _open_image_rgb(args.image)
    w, h = img.size
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    m = args.margin

    bands = {
        "axis_top": (0.0, 0.0, 1.0, m),
        "axis_bottom": (0.0, 1.0 - m, 1.0, 1.0),
        "axis_left": (0.0, 0.0, m, 1.0),
        "axis_right": (1.0 - m, 0.0, 1.0, 1.0),
    }
    for name, (x0, y0, x1, y1) in bands.items():
        sub = img.crop((int(x0 * w), int(y0 * h), int(x1 * w), int(y1 * h)))
        if args.enhance != "none":
            sub = enhance_image(sub, args.enhance)
        # Long axis bands can be split in half so digits stay large & legible
        if name in {"axis_top", "axis_bottom"} and sub.width > 4500:
            mid = sub.width // 2
            ov = int(sub.width * 0.08)
            p_l = out_dir / f"{name}_left.jpg"
            p_r = out_dir / f"{name}_right.jpg"
            save_image(sub.crop((0, 0, mid + ov, sub.height)), p_l, max_dim=args.max_dim)
            save_image(sub.crop((mid - ov, 0, sub.width, sub.height)), p_r, max_dim=args.max_dim)
            print(f"[axis] {name} split -> {p_l}, {p_r}")
        elif name in {"axis_left", "axis_right"} and sub.height > 4500:
            mid = sub.height // 2
            ov = int(sub.height * 0.08)
            p_t = out_dir / f"{name}_top.jpg"
            p_b = out_dir / f"{name}_bottom.jpg"
            save_image(sub.crop((0, 0, sub.width, mid + ov)), p_t, max_dim=args.max_dim)
            save_image(sub.crop((0, mid - ov, sub.width, sub.height)), p_b, max_dim=args.max_dim)
            print(f"[axis] {name} split -> {p_t}, {p_b}")
        else:
            p = out_dir / f"{name}.jpg"
            save_image(sub, p, max_dim=args.max_dim)
            print(f"[axis] {name} -> {p}")


BUDGET_PRESETS: dict[str, dict[str, int]] = {
    "eco": {"overview_dim": 1200, "tile_dim": 1400, "quality": 82},
    "standard": {"overview_dim": 2000, "tile_dim": 2400, "quality": 92},
    "hd": {"overview_dim": 2600, "tile_dim": 3600, "quality": 95},
}

_OCR_ENGINE_CACHE: Any = None
_OCR_CHECKED = False


def _tile_content_metrics(pil_tile: Image.Image) -> tuple[float, float]:
    """Return (ink_ratio, edge_ratio) for fast blank/empty-margin tile pruning."""
    gray = cv2.cvtColor(np.array(pil_tile), cv2.COLOR_RGB2GRAY)
    h, w = gray.shape[:2]
    if max(h, w) > 512:
        sc = 512.0 / max(h, w)
        gray = cv2.resize(gray, (max(16, int(w * sc)), max(16, int(h * sc))), interpolation=cv2.INTER_AREA)
    med = float(np.median(gray))
    ink_ratio = float(np.mean(np.abs(gray.astype(np.float32) - med) > 25.0))
    edges = cv2.Canny(gray, 50, 150)
    edge_ratio = float(np.mean(edges > 0))
    return round(ink_ratio, 5), round(edge_ratio, 5)


def _stamp_tile_ruler(pil_tile: Image.Image, tile_id: str, norm_box: list[float]) -> Image.Image:
    """Add crisp white margin border with tile ID and global normalized coordinate ticks for weak VLMs."""
    pad_t, pad_l, pad_r, pad_b = 34, 48, 16, 28
    w, h = pil_tile.size
    canvas = Image.new("RGB", (w + pad_l + pad_r, h + pad_t + pad_b), (255, 255, 255))
    canvas.paste(pil_tile, (pad_l, pad_t))
    dr = ImageDraw.Draw(canvas)
    nx0, ny0, nx1, ny1 = norm_box

    # Header banner & border box
    dr.rectangle([pad_l, pad_t, pad_l + w - 1, pad_t + h - 1], outline=(200, 30, 30), width=2)
    hdr = f"{tile_id} | norm x:[{nx0:.3f}..{nx1:.3f}] y:[{ny0:.3f}..{ny1:.3f}]"
    dr.rectangle([pad_l, 2, min(pad_l + w, pad_l + 360), 22], fill=(200, 30, 30))
    dr.text((pad_l + 6, 6), hdr, fill=(255, 255, 255))

    # 5 normalized tick marks along X (bottom) and Y (left)
    for k in range(5):
        frac = k / 4.0
        px = int(pad_l + frac * (w - 1))
        xv = nx0 + frac * (nx1 - nx0)
        dr.line([(px, pad_t + h), (px, pad_t + h + 6)], fill=(180, 30, 30), width=2)
        dr.text((max(pad_l, min(pad_l + w - 34, px - 14)), pad_t + h + 8), f"{xv:.2f}", fill=(160, 20, 20))

        py = int(pad_t + frac * (h - 1))
        yv = ny0 + frac * (ny1 - ny0)
        dr.line([(pad_l - 6, py), (pad_l, py)], fill=(180, 30, 30), width=2)
        dr.text((4, max(pad_t, min(pad_t + h - 12, py - 6))), f"{yv:.2f}", fill=(160, 20, 20))
    return canvas


def _try_optional_ocr_hint(pil_img: Image.Image) -> list[dict[str, Any]] | None:
    """Optional zero-mandatory-dependency RapidOCR cross-check hook (auto-skipped if not installed)."""
    global _OCR_ENGINE_CACHE, _OCR_CHECKED
    if not _OCR_CHECKED:
        _OCR_CHECKED = True
        try:
            from rapidocr_onnxruntime import RapidOCR  # type: ignore
            _OCR_ENGINE_CACHE = RapidOCR()
        except Exception:
            _OCR_ENGINE_CACHE = None
    if _OCR_ENGINE_CACHE is None:
        return None
    w, h = pil_img.size
    res, _ = _OCR_ENGINE_CACHE(np.array(pil_img))
    hints: list[dict[str, Any]] = []
    for item in res or []:
        box, txt, score = item[0], str(item[1]).strip(), float(item[2])
        if not txt or score < 0.45:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        hints.append({
            "text": txt,
            "score": round(score, 3),
            "norm_box": [round(min(xs) / w, 4), round(min(ys) / h, 4), round(max(xs) / w, 4), round(max(ys) / h, 4)],
        })
    return hints


def extract_vector_pdf_text(pdf_path: str | Path, pages_spec: str = "all") -> dict[str, Any]:
    """Extract embedded text & coordinates from vector PDF pages with ZERO vision tokens."""
    doc = pdfium.PdfDocument(str(pdf_path))
    page_list = parse_pages(pages_spec, len(doc))
    pages_out: list[dict[str, Any]] = []
    total_items = 0
    for pno in page_list:
        page = doc[pno - 1]
        w_pt, h_pt = page.get_size()
        tp = page.get_textpage()
        full_txt = tp.get_text_range() or ""
        n_rects = tp.count_rects()
        items: list[dict[str, Any]] = []
        for idx in range(min(n_rects, 15000)):
            left, bottom, right, top = tp.get_rect(idx)
            seg = (tp.get_text_bounded(left=left, bottom=bottom, right=right, top=top) or "").strip()
            if not seg:
                continue
            # Convert PDF bottom-left pt -> image top-left normalized [0..1] + mm
            nx0 = max(0.0, min(1.0, left / max(w_pt, 1.0)))
            nx1 = max(0.0, min(1.0, right / max(w_pt, 1.0)))
            ny0 = max(0.0, min(1.0, 1.0 - top / max(h_pt, 1.0)))
            ny1 = max(0.0, min(1.0, 1.0 - bottom / max(h_pt, 1.0)))
            items.append({
                "text": seg,
                "norm_box": [round(nx0, 4), round(ny0, 4), round(nx1, 4), round(ny1, 4)],
                "mm_xy": [round(left * 25.4 / 72.0, 1), round(bottom * 25.4 / 72.0, 1)],
            })
        tp.close()
        page.close()
        total_items += len(items)
        pages_out.append({
            "page": pno,
            "w_mm": round(w_pt * 25.4 / 72.0, 1),
            "h_mm": round(h_pt * 25.4 / 72.0, 1),
            "char_count": len(full_txt.strip()),
            "item_count": len(items),
            "is_vector_text_rich": len(full_txt.strip()) >= 30,
            "items": items,
        })
    doc.close()
    return {
        "file": Path(pdf_path).name,
        "pages_scanned": len(pages_out),
        "total_text_items": total_items,
        "pages": pages_out,
    }


def cmd_extract_text(args: argparse.Namespace) -> None:
    res = extract_vector_pdf_text(args.pdf, pages_spec=args.pages)
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {
        "file": res["file"],
        "pages_scanned": res["pages_scanned"],
        "total_text_items": res["total_text_items"],
        "pages_summary": [
            {"page": p["page"], "char_count": p["char_count"], "item_count": p["item_count"], "is_vector_text_rich": p["is_vector_text_rich"]}
            for p in res["pages"]
        ],
        "out": args.out,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def cmd_tiles(args: argparse.Namespace) -> None:
    """Slice a region of interest into overlapping tiles (supports eco budget, blank-tile pruning, rulers & optional OCR hints)."""
    img = _open_image_rgb(args.image)
    w, h = img.size
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    preset = BUDGET_PRESETS[args.budget]
    eff_max_dim = args.max_dim if args.max_dim is not None else preset["tile_dim"]
    eff_quality = preset["quality"]

    rx0, ry0, rx1, ry1 = [float(v) for v in args.roi.split(",")]
    x_start, y_start = int(rx0 * w), int(ry0 * h)
    x_end, y_end = int(rx1 * w), int(ry1 * h)
    roi_w, roi_h = x_end - x_start, y_end - y_start

    cols, rows, ov = args.cols, args.rows, args.overlap
    step_x = roi_w / cols
    step_y = roi_h / rows
    pad_x = int(step_x * ov)
    pad_y = int(step_y * ov)

    # Create overview map
    map_scale = min(1.0, float(preset["overview_dim"]) / max(w, h))
    ov_map = img.resize((max(1, int(w * map_scale)), max(1, int(h * map_scale))), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(ov_map)

    tiles_meta = []
    pruned_count = 0
    ocr_warned = False

    for r in range(rows):
        for c in range(cols):
            tx0 = max(0, int(x_start + c * step_x) - pad_x)
            ty0 = max(0, int(y_start + r * step_y) - pad_y)
            tx1 = min(w, int(x_start + (c + 1) * step_x) + pad_x)
            ty1 = min(h, int(y_start + (r + 1) * step_y) + pad_y)
            tid = f"T_r{r+1}c{c+1}"
            norm_box = [round(tx0 / w, 4), round(ty0 / h, 4), round(tx1 / w, 4), round(ty1 / h, 4)]

            sub = img.crop((tx0, ty0, tx1, ty1))
            ink_ratio, edge_ratio = _tile_content_metrics(sub)
            is_blank = bool(args.prune_blank and edge_ratio < 0.0025 and ink_ratio < 0.008)

            box_m = [int(tx0 * map_scale), int(ty0 * map_scale), int(tx1 * map_scale), int(ty1 * map_scale)]
            if is_blank:
                pruned_count += 1
                draw.rectangle(box_m, outline=(150, 150, 150), width=2)
                draw.text((box_m[0] + 6, box_m[1] + 5), f"{tid}[BLANK]", fill=(120, 120, 120))
                tiles_meta.append({
                    "tile_id": tid,
                    "status": "pruned_blank",
                    "ink_ratio": ink_ratio,
                    "edge_ratio": edge_ratio,
                    "px_box": [tx0, ty0, tx1, ty1],
                    "norm_box": norm_box,
                    "saved_px": None,
                    "path": None,
                })
                print(f"[tile-pruned-blank] {tid}: ink={ink_ratio} edge={edge_ratio}")
                continue

            if args.enhance != "none":
                sub = enhance_image(sub, args.enhance)

            ocr_hint_path = None
            if args.ocr_hint:
                hints = _try_optional_ocr_hint(sub)
                if hints is not None:
                    ocr_hint_path = str(out_dir / f"{tid}_ocr_hint.json")
                    Path(ocr_hint_path).write_text(json.dumps(hints, ensure_ascii=False, indent=2), encoding="utf-8")
                elif not ocr_warned:
                    ocr_warned = True
                    print("[ocr-hint] rapidocr_onnxruntime 未安装，已跳过可选本地 OCR 辅助提示。", file=sys.stderr)

            out_tile = _stamp_tile_ruler(sub, tid, norm_box) if args.with_ruler else sub
            tpath = out_dir / f"{tid}.jpg"
            sz = save_image(out_tile, tpath, max_dim=eff_max_dim, quality=eff_quality)

            draw.rectangle(box_m, outline=(220, 30, 30), width=3)
            draw.rectangle([box_m[0], box_m[1], box_m[0] + 75, box_m[1] + 24], fill=(220, 30, 30))
            draw.text((box_m[0] + 6, box_m[1] + 5), tid, fill=(255, 255, 255))

            entry: dict[str, Any] = {
                "tile_id": tid,
                "status": "active",
                "ink_ratio": ink_ratio,
                "edge_ratio": edge_ratio,
                "px_box": [tx0, ty0, tx1, ty1],
                "norm_box": norm_box,
                "saved_px": list(sz),
                "path": str(tpath),
            }
            if ocr_hint_path:
                entry["ocr_hint_path"] = ocr_hint_path
            tiles_meta.append(entry)
            print(f"[tile] {tid}: {sz} (ink={ink_ratio}) -> {tpath}")

    map_path = out_dir / "tile_map.jpg"
    ov_map.save(map_path, quality=eff_quality)
    (out_dir / "tiles_manifest.json").write_text(json.dumps(tiles_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    active_n = len(tiles_meta) - pruned_count
    print(f"[tile-map] active={active_n} pruned_blank={pruned_count} budget={args.budget} -> {map_path}")


def _fit_mm_to_px_matrix(src_mm: np.ndarray, dst_px: np.ndarray) -> tuple[np.ndarray, str, float]:
    """
    Compute 3x3 projective matrix mapping IR (x_mm, y_mm) -> scan image (u_px, v_px).
    - >= 4 anchors: homography (handles smartphone perspective warp!)
    - == 3 anchors: affine transform
    - == 2 anchors: similarity transform (uniform scale + rotation + translation)
    Returns (H_3x3, method_name, rms_px_error).
    """
    n = len(src_mm)
    if n < 2:
        raise ValueError("Overlay requires at least 2 anchor points.")

    if n >= 4:
        H, _ = cv2.findHomography(src_mm, dst_px, method=0)
        if H is None:
            raise ValueError("cv2.findHomography failed (anchors may be collinear).")
        method = "homography"
    elif n == 3:
        M = cv2.getAffineTransform(src_mm.astype(np.float32), dst_px.astype(np.float32))
        H = np.vstack([M, [0.0, 0.0, 1.0]])
        method = "affine"
    else:
        # 2-point similarity (handles standard scanned plans with Y-axis flip!)
        p0, p1 = src_mm[0], src_mm[1]
        q0, q1 = dst_px[0], dst_px[1]
        vx, vy = float(p1[0] - p0[0]), float(p1[1] - p0[1])
        ux, uy = float(q1[0] - q0[0]), float(q1[1] - q0[1])
        denom = vx * vx + vy * vy
        if denom < 1e-6:
            raise ValueError("Anchor points are identical in IR coordinates.")
        # Since IR has Y-up and image has Y-down, fit reflected similarity: [u; v] = [[a, b], [b, -a]] [x; y] + [tx; ty]
        #Wait: let's support general orientation by testing both direct and Y-flipped similarity?
        # With 2 points, Y-flipped similarity is uniquely determined because CAD is Y-up and image is Y-down!
        # Let x' = x, y' = -y so both frames are right-handed image-like:
        p0_f = np.array([p0[0], -p0[1]], dtype=np.float64)
        p1_f = np.array([p1[0], -p1[1]], dtype=np.float64)
        dx_f, dy_f = p1_f[0] - p0_f[0], p1_f[1] - p0_f[1]
        a = (dx_f * ux + dy_f * uy) / (dx_f * dx_f + dy_f * dy_f)
        b = (dx_f * uy - dy_f * ux) / (dx_f * dx_f + dy_f * dy_f)
        tx = q0[0] - (a * p0_f[0] - b * p0_f[1])
        ty = q0[1] - (b * p0_f[0] + a * p0_f[1])
        # Back to (x, y) where y' = -y:
        H = np.array([[a, b, tx], [b, -a, ty], [0.0, 0.0, 1.0]], dtype=np.float64)
        method = "similarity_yflip"

    # Compute RMS reprojection error in pixels
    pts_h = np.hstack([src_mm, np.ones((n, 1), dtype=np.float64)])
    proj = (H @ pts_h.T).T
    proj_xy = proj[:, :2] / proj[:, 2:3]
    err = np.linalg.norm(proj_xy - dst_px, axis=1)
    rms = float(np.sqrt(np.mean(err ** 2)))
    return H, method, rms


def _project_pts(H: np.ndarray, pts_mm: list[tuple[float, float]]) -> np.ndarray:
    arr = np.asarray(pts_mm, dtype=np.float64).reshape(-1, 2)
    pts_h = np.hstack([arr, np.ones((len(arr), 1), dtype=np.float64)])
    proj = (H @ pts_h.T).T
    w = np.where(np.abs(proj[:, 2:3]) < 1e-9, 1e-9, proj[:, 2:3])
    return np.round(proj[:, :2] / w).astype(np.int32)


def render_ir_overlay(
    image_path: str | Path,
    ir_data: dict[str, Any],
    floor_id: str | None,
    anchors: list[dict[str, Any]],
    out_path: str | Path,
    alpha: float = 0.50,
    grid_crops_dir: str | Path | None = None,
    max_dim: int | None = None,
) -> dict[str, Any]:
    """Project IR structural members (axes/columns/walls/beams/openings) onto original scan for instant visual QA."""
    floors = ir_data.get("floors") or []
    if not floors:
        raise ValueError("IR has no floors.")
    floor = next((f for f in floors if str(f.get("floor_id")) == str(floor_id)), None) if floor_id else floors[0]
    if floor is None:
        raise ValueError(f"Floor '{floor_id}' not found in IR (available: {[f.get('floor_id') for f in floors]}).")

    grid = floor.get("grid") or {}
    x_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("x_axes", [])}
    y_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("y_axes", [])}
    wings_map = build_wings_map(grid, x_map, y_map)

    src_mm_list: list[list[float]] = []
    dst_px_list: list[list[float]] = []
    for anc in anchors:
        if "mm" in anc:
            mx, my = float(anc["mm"][0]), float(anc["mm"][1])
        elif "grid" in anc:
            g = anc["grid"]
            if isinstance(g, (list, tuple)) and len(g) == 2:
                mx, my = x_map[str(g[0])], y_map[str(g[1])]
            elif isinstance(g, dict):
                mx, my = resolve_pt(g, x_map, y_map, wings_map=wings_map)
            else:
                raise ValueError(f"Unsupported anchor grid format: {g}")
        else:
            raise ValueError(f"Anchor missing 'grid' or 'mm': {anc}")
        px, py = float(anc["px"][0]), float(anc["px"][1])
        src_mm_list.append([mx, my])
        dst_px_list.append([px, py])

    H, method, rms_px = _fit_mm_to_px_matrix(
        np.asarray(src_mm_list, dtype=np.float64),
        np.asarray(dst_px_list, dtype=np.float64),
    )

    pil_base = _open_image_rgb(image_path)
    base_bgr = cv2.cvtColor(np.array(pil_base), cv2.COLOR_RGB2BGR)
    overlay = base_bgr.copy()
    h_img, w_img = base_bgr.shape[:2]
    lw = max(2, int(round(max(w_img, h_img) / 1400.0)))

    counts = {"axes": 0, "columns": 0, "walls": 0, "beams": 0, "openings": 0}

    # 1. Grid axes (Cyan: BGR (255, 220, 0))
    if x_map and y_map:
        xs = list(x_map.values())
        ys = list(y_map.values())
        xmin, xmax = min(xs) - 1000.0, max(xs) + 1000.0
        ymin, ymax = min(ys) - 1000.0, max(ys) + 1000.0
        for lbl, xv in x_map.items():
            pts = _project_pts(H, [(xv, ymin), (xv, ymax)])
            cv2.line(overlay, tuple(pts[0]), tuple(pts[1]), (255, 220, 0), max(1, lw // 2), cv2.LINE_AA)
            cv2.putText(overlay, str(lbl), tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, max(0.6, lw * 0.3), (255, 220, 0), lw, cv2.LINE_AA)
            counts["axes"] += 1
        for lbl, yv in y_map.items():
            pts = _project_pts(H, [(xmin, yv), (xmax, yv)])
            cv2.line(overlay, tuple(pts[0]), tuple(pts[1]), (255, 220, 0), max(1, lw // 2), cv2.LINE_AA)
            cv2.putText(overlay, str(lbl), tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, max(0.6, lw * 0.3), (255, 220, 0), lw, cv2.LINE_AA)
            counts["axes"] += 1
    for wm in wings_map.values():
        u_vals = list(wm["u_map"].values())
        v_vals = list(wm["v_map"].values())
        if not u_vals or not v_vals:
            continue
        umin, umax = min(u_vals) - 1000.0, max(u_vals) + 1000.0
        vmin, vmax = min(v_vals) - 1000.0, max(v_vals) + 1000.0
        for ul, uv in wm["u_map"].items():
            pts = _project_pts(H, [resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], uv, vmin), resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], uv, vmax)])
            cv2.line(overlay, tuple(pts[0]), tuple(pts[1]), (255, 220, 0), max(1, lw // 2), cv2.LINE_AA)
            counts["axes"] += 1
        for vl, vv in wm["v_map"].items():
            pts = _project_pts(H, [resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], umin, vv), resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], umax, vv)])
            cv2.line(overlay, tuple(pts[0]), tuple(pts[1]), (255, 220, 0), max(1, lw // 2), cv2.LINE_AA)
            counts["axes"] += 1

    # 2. Beams (Lime green: BGR (60, 230, 60))
    for bm in floor.get("beams", []):
        cent = bm.get("centralized") or {}
        b_mm = float(cent.get("b_mm") or bm.get("b_mm") or 250.0)
        p0 = p1 = None
        off = 0.0
        if bm.get("start_grid") and bm.get("end_grid"):
            p0 = resolve_pt(bm["start_grid"], x_map, y_map, wings_map=wings_map)
            p1 = resolve_pt(bm["end_grid"], x_map, y_map, wings_map=wings_map)
        elif bm.get("axis_line"):
            al = bm["axis_line"]
            off = float(al.get("offset_mm", 0.0))
            ext_s = float(al.get("extend_start_mm", 0.0))
            ext_e = float(al.get("extend_end_mm", 0.0))
            if str(al["type"]) == "horizontal":
                yv = y_map[str(al["axis"])]
                xs_a, xe_a = x_map[str(al["from"])], x_map[str(al["to"])]
                if xs_a > xe_a:
                    xs_a, xe_a = xe_a, xs_a
                    ext_s, ext_e = ext_e, ext_s
                p0, p1 = (xs_a - ext_s, yv), (xe_a + ext_e, yv)
            else:
                xv = x_map[str(al["axis"])]
                ys_a, ye_a = y_map[str(al["from"])], y_map[str(al["to"])]
                if ys_a > ye_a:
                    ys_a, ye_a = ye_a, ys_a
                    ext_s, ext_e = ext_e, ext_s
                p0, p1 = (xv, ys_a - ext_s), (xv, ye_a + ext_e)
        if p0 and p1 and math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 10.0:
            poly = make_strip_polygon(p0, p1, b_mm, off)
            pts = _project_pts(H, list(poly.exterior.coords)[:-1])
            cv2.fillPoly(overlay, [pts], (60, 230, 60))
            cv2.polylines(base_bgr, [pts], True, (20, 180, 20), lw, cv2.LINE_AA)
            counts["beams"] += 1

    # 3. Walls (Orange: BGR (0, 140, 255))
    for wl in floor.get("walls", []):
        p0 = resolve_pt(wl["start_grid"], x_map, y_map, wings_map=wings_map)
        p1 = resolve_pt(wl["end_grid"], x_map, y_map, wings_map=wings_map)
        if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) < 10.0:
            continue
        thick = float(wl.get("thickness_mm", 240.0))
        off = float(wl.get("offset_mm", 0.0))
        poly = make_strip_polygon(p0, p1, thick, off)
        pts = _project_pts(H, list(poly.exterior.coords)[:-1])
        cv2.fillPoly(overlay, [pts], (0, 140, 255))
        cv2.polylines(base_bgr, [pts], True, (0, 110, 230), lw, cv2.LINE_AA)
        counts["walls"] += 1

    # 4. Columns (Magenta: BGR (230, 50, 230))
    for col in floor.get("columns", []):
        gref = col.get("grid_pos") or col.get("grid")
        if not gref:
            continue
        gx, gy = resolve_pt(gref, x_map, y_map, wings_map=wings_map)
        cx = gx + float(col.get("offset_x_mm", 0.0))
        cy = gy + float(col.get("offset_y_mm", 0.0))
        sec = col.get("section") if isinstance(col.get("section"), dict) else col
        shape = str(sec.get("shape", col.get("shape", "rect"))).lower()
        if shape in ("circle", "round", "circular"):
            r = 0.5 * resolve_circle_diameter(sec)
            ring = [(cx + r * math.cos(2 * math.pi * k / 20), cy + r * math.sin(2 * math.pi * k / 20)) for k in range(20)]
        else:
            bw = float(sec.get("b_mm", col.get("b_mm", 400.0)))
            hh = float(sec.get("h_mm", col.get("h_mm", 400.0)))
            def_ang = float(wings_map[str(gref["wing"])]["angle_deg"]) if (isinstance(gref, dict) and gref.get("wing") in wings_map) else 0.0
            rot_c = float(col.get("rotation_deg", sec.get("rotation_deg", def_ang)))
            cpoly = make_rotated_rect_polygon(cx, cy, bw / 2, bw / 2, hh / 2, hh / 2, rot_c)
            ring = list(cpoly.exterior.coords)[:-1]
        pts = _project_pts(H, ring)
        cv2.fillPoly(overlay, [pts], (230, 50, 230))
        cv2.polylines(base_bgr, [pts], True, (180, 0, 180), lw, cv2.LINE_AA)
        counts["columns"] += 1

    # 5. Slab openings / stairs / escalators (Bright Red: BGR (30, 30, 240))
    for sl in floor.get("slabs", []):
        sk = str(sl.get("kind", "cast_in_place")).lower()
        if sk not in OPENING_SLAB_KINDS:
            continue
        spoly = resolve_slab_polygon(sl, x_map, y_map, wings_map=wings_map)
        if spoly is None or spoly.is_empty:
            continue
        ring = list(spoly.exterior.coords)[:-1]
        pts = _project_pts(H, ring)
        cv2.polylines(overlay, [pts], True, (30, 30, 240), lw + 1, cv2.LINE_AA)
        if len(pts) >= 4:
            h = len(pts) // 2
            cv2.line(overlay, tuple(pts[0]), tuple(pts[h]), (30, 30, 240), lw, cv2.LINE_AA)
            cv2.line(overlay, tuple(pts[1]), tuple(pts[(1 + h) % len(pts)]), (30, 30, 240), lw, cv2.LINE_AA)
        counts["openings"] += 1

    # Blend overlay & draw anchor registration crosses
    blended = cv2.addWeighted(overlay, float(alpha), base_bgr, 1.0 - float(alpha), 0)
    for pt_px in dst_px_list:
        u, v = int(round(pt_px[0])), int(round(pt_px[1]))
        cv2.drawMarker(blended, (u, v), (0, 255, 255), cv2.MARKER_TILTED_CROSS, max(16, lw * 8), lw + 1)

    out_rgb = cv2.cvtColor(blended, cv2.COLOR_BGR2RGB)
    out_pil = Image.fromarray(out_rgb)
    out_p = Path(out_path)
    saved_sz = save_image(out_pil, out_p, max_dim=max_dim)

    crop_paths: list[str] = []
    if grid_crops_dir:
        cdir = Path(grid_crops_dir)
        cdir.mkdir(parents=True, exist_ok=True)
        cw, ch = out_pil.size
        ov_x, ov_y = int(cw * 0.06), int(ch * 0.06)
        quads = [
            ("overlay_r1c1", (0, 0, cw // 2 + ov_x, ch // 2 + ov_y)),
            ("overlay_r1c2", (cw // 2 - ov_x, 0, cw, ch // 2 + ov_y)),
            ("overlay_r2c1", (0, ch // 2 - ov_y, cw // 2 + ov_x, ch)),
            ("overlay_r2c2", (cw // 2 - ov_x, ch // 2 - ov_y, cw, ch)),
        ]
        for qname, qbox in quads:
            qp = cdir / f"{qname}.jpg"
            save_image(out_pil.crop(qbox), qp, max_dim=2200)
            crop_paths.append(str(qp))

    return {
        "floor_id": floor.get("floor_id"),
        "method": method,
        "anchor_count": len(anchors),
        "rms_px": round(rms_px, 2),
        "counts": counts,
        "saved_px": list(saved_sz),
        "out_path": str(out_p),
        "grid_crops": crop_paths,
    }


def cmd_overlay(args: argparse.Namespace) -> None:
    ir_data = json.loads(Path(args.ir).read_text(encoding="utf-8"))
    anc_arg = args.anchors.strip()
    if Path(anc_arg).is_file():
        anchors = json.loads(Path(anc_arg).read_text(encoding="utf-8"))
    else:
        anchors = json.loads(anc_arg)
    if isinstance(anchors, dict) and "anchors" in anchors:
        anchors = anchors["anchors"]
    res = render_ir_overlay(
        image_path=args.image,
        ir_data=ir_data,
        floor_id=args.floor,
        anchors=anchors,
        out_path=args.out,
        alpha=args.alpha,
        grid_crops_dir=args.grid_crops,
        max_dim=args.max_dim,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="arch-scan-to-cad PDF/Image preprocessing tool")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="Inspect PDF page boxes and embedded image native pixels")
    p_ins.add_argument("pdf")
    p_ins.add_argument("--out", help="Optional JSON output path")
    p_ins.set_defaults(func=cmd_inspect)

    p_ren = sub.add_parser("render", help="Render PDF pages at native embedded image resolution")
    p_ren.add_argument("pdf")
    p_ren.add_argument("--pages", default="all", help="1-based page list e.g. '1,3-4' or 'all'")
    p_ren.add_argument("--out", required=True)
    p_ren.add_argument("--prefix", default="")
    p_ren.add_argument("--max-side", type=int, default=10000)
    p_ren.add_argument("--rotate", type=int, default=0, help="Extra clockwise rotation (0/90/180/270)")
    p_ren.add_argument("--split-y", type=float, default=None, help="Split dual-floor sheet at normalized y (e.g. 0.50)")
    p_ren.add_argument("--enhance", choices=["none", "blueprint", "shadow", "gray_gamma"], default="none")
    p_ren.add_argument("--fmt", choices=["png", "jpg"], default="png")
    p_ren.add_argument("--overview", action="store_true", help="Also export a ~2000px overview jpg")
    p_ren.set_defaults(func=cmd_render)

    p_crp = sub.add_parser("crop", help="Extract named normalized-coordinate crops from an image")
    p_crp.add_argument("image")
    p_crp.add_argument("--boxes", required=True, help="Semicolon-separated 'name:x0,y0,x1,y1'")
    p_crp.add_argument("--out", required=True)
    p_crp.add_argument("--max-dim", type=int, default=2600)
    p_crp.add_argument("--enhance", choices=["none", "blueprint", "shadow", "gray_gamma"], default="none")
    p_crp.set_defaults(func=cmd_crop)

    p_ax = sub.add_parser("axis-bands", help="Extract top/bottom/left/right axis strips")
    p_ax.add_argument("image")
    p_ax.add_argument("--out", required=True)
    p_ax.add_argument("--margin", type=float, default=0.18)
    p_ax.add_argument("--max-dim", type=int, default=2600)
    p_ax.add_argument("--enhance", choices=["none", "blueprint", "shadow", "gray_gamma"], default="none")
    p_ax.set_defaults(func=cmd_axis_bands)

    p_tl = sub.add_parser("tiles", help="Generate overlapping high-res tiles + overview tile_map.jpg")
    p_tl.add_argument("image")
    p_tl.add_argument("--out", required=True)
    p_tl.add_argument("--cols", type=int, default=4)
    p_tl.add_argument("--rows", type=int, default=2)
    p_tl.add_argument("--overlap", type=float, default=0.22)
    p_tl.add_argument("--roi", default="0.0,0.0,1.0,1.0", help="Normalized ROI x0,y0,x1,y1")
    p_tl.add_argument("--budget", choices=["eco", "standard", "hd"], default="standard", help="Vision token budget preset: eco (1400px, Chinese VLMs) / standard (2400px) / hd (3600px)")
    p_tl.add_argument("--max-dim", type=int, default=None, help="Explicit max dimension override (defaults to --budget preset)")
    p_tl.add_argument("--prune-blank", dest="prune_blank", action="store_true", default=True, help="Auto-prune empty/blank margin tiles (default ON)")
    p_tl.add_argument("--no-prune-blank", dest="prune_blank", action="store_false", help="Disable blank-tile pruning")
    p_tl.add_argument("--with-ruler", action="store_true", help="Stamp tile ID and global normalized coordinate ticks on tile borders")
    p_tl.add_argument("--ocr-hint", action="store_true", help="Optional rapidocr_onnxruntime cross-check hint JSON (auto-skipped if not installed)")
    p_tl.add_argument("--enhance", choices=["none", "blueprint", "shadow", "gray_gamma"], default="none")
    p_tl.set_defaults(func=cmd_tiles)

    p_et = sub.add_parser("extract-text", help="Extract embedded text + coordinates from vector PDF (0 vision tokens)")
    p_et.add_argument("pdf")
    p_et.add_argument("--pages", default="all", help="1-based page list e.g. '1,3-4' or 'all'")
    p_et.add_argument("--out", default=None, help="Optional JSON output path")
    p_et.set_defaults(func=cmd_extract_text)

    p_ov = sub.add_parser("overlay", help="Project IR geometry onto original scan via 2/3/4-pt transform for QA")
    p_ov.add_argument("--image", required=True, help="Original scanned/photographed blueprint image")
    p_ov.add_argument("--ir", required=True, help="Structural semantic IR JSON file")
    p_ov.add_argument("--floor", default=None, help="Target floor_id (defaults to first floor)")
    p_ov.add_argument("--anchors", required=True, help="JSON file or inline JSON list of {grid:[x,y], px:[u,v]} anchors")
    p_ov.add_argument("--out", required=True, help="Output overlay PNG/JPG path")
    p_ov.add_argument("--alpha", type=float, default=0.50, help="Overlay opacity (0.0-1.0)")
    p_ov.add_argument("--grid-crops", default=None, help="Optional directory to save 2x2 high-res quadrant crops")
    p_ov.add_argument("--max-dim", type=int, default=3200, help="Optional max dimension for saved overlay image")
    p_ov.set_defaults(func=cmd_overlay)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
