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
import os
import sys
from pathlib import Path
from typing import Iterable

import cv2
import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from PIL import Image, ImageDraw, ImageOps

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


def enhance_image(pil_img: Image.Image, mode: str) -> Image.Image:
    """
    Lightweight non-destructive OpenCV enhancement tailored for engineering scans:
    - blueprint: extract R channel (blue ink darkest, yellow/brown paper brightest) + illumination norm + gentle CLAHE
    - shadow: large-kernel illumination division to strip phone-photo shadows while keeping thin lines
    - gray_gamma: gentle denoise + illumination division + gamma darkening for faded monochrome scans
    """
    if mode == "none":
        return pil_img

    rgb = np.array(pil_img)

    if mode == "blueprint":
        # Red channel maximizes contrast between blue diazo ink and yellowed paper
        red = rgb[:, :, 0]
        k = max(51, (min(red.shape[:2]) // 40) | 1)
        k = min(k, 151)
        bg = cv2.GaussianBlur(red, (k, k), 0)
        norm = np.clip(red.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0) * 245.0, 0, 255).astype(np.uint8)
        clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        out = clahe.apply(norm)
        return Image.fromarray(out).convert("RGB")

    if mode == "shadow":
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        k = max(61, (min(l_ch.shape[:2]) // 35) | 1)
        k = min(k, 161)
        bg = cv2.GaussianBlur(l_ch, (k, k), 0)
        l_norm = np.clip(l_ch.astype(np.float32) / np.maximum(bg.astype(np.float32), 1.0) * 238.0, 0, 255).astype(np.uint8)
        merged = cv2.merge([l_norm, a_ch, b_ch])
        out = cv2.cvtColor(merged, cv2.COLOR_LAB2RGB)
        return Image.fromarray(out)

    if mode == "gray_gamma":
        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        k = max(51, (min(gray.shape[:2]) // 40) | 1)
        k = min(k, 151)
        bg = cv2.GaussianBlur(gray, (k, k), 0)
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
        # Long axis bands can be split in half horizontally if very wide (>4500px) so digits stay large
        if name in {"axis_top", "axis_bottom"} and sub.width > 4500:
            mid = sub.width // 2
            ov = int(sub.width * 0.08)
            p_l = out_dir / f"{name}_left.jpg"
            p_r = out_dir / f"{name}_right.jpg"
            save_image(sub.crop((0, 0, mid + ov, sub.height)), p_l, max_dim=args.max_dim)
            save_image(sub.crop((mid - ov, 0, sub.width, sub.height)), p_r, max_dim=args.max_dim)
            print(f"[axis] {name} split -> {p_l}, {p_r}")
        else:
            p = out_dir / f"{name}.jpg"
            save_image(sub, p, max_dim=args.max_dim)
            print(f"[axis] {name} -> {p}")


def cmd_tiles(args: argparse.Namespace) -> None:
    """Slice a region of interest into overlapping high-res tiles + draw a labeled tile map."""
    img = _open_image_rgb(args.image)
    w, h = img.size
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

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
    map_scale = min(1.0, 2200.0 / max(w, h))
    ov_map = img.resize((int(w * map_scale), int(h * map_scale)), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(ov_map)

    tiles_meta = []
    for r in range(rows):
        for c in range(cols):
            tx0 = max(0, int(x_start + c * step_x) - pad_x)
            ty0 = max(0, int(y_start + r * step_y) - pad_y)
            tx1 = min(w, int(x_start + (c + 1) * step_x) + pad_x)
            ty1 = min(h, int(y_start + (r + 1) * step_y) + pad_y)
            tid = f"T_r{r+1}c{c+1}"

            sub = img.crop((tx0, ty0, tx1, ty1))
            if args.enhance != "none":
                sub = enhance_image(sub, args.enhance)
            tpath = out_dir / f"{tid}.jpg"
            sz = save_image(sub, tpath, max_dim=args.max_dim)

            # Draw box on overview map
            box_m = [int(tx0 * map_scale), int(ty0 * map_scale), int(tx1 * map_scale), int(ty1 * map_scale)]
            draw.rectangle(box_m, outline=(220, 30, 30), width=3)
            draw.rectangle([box_m[0], box_m[1], box_m[0] + 75, box_m[1] + 24], fill=(220, 30, 30))
            draw.text((box_m[0] + 6, box_m[1] + 5), tid, fill=(255, 255, 255))

            tiles_meta.append({
                "tile_id": tid,
                "px_box": [tx0, ty0, tx1, ty1],
                "norm_box": [round(tx0 / w, 4), round(ty0 / h, 4), round(tx1 / w, 4), round(ty1 / h, 4)],
                "saved_px": list(sz),
                "path": str(tpath),
            })
            print(f"[tile] {tid}: {sz} -> {tpath}")

    map_path = out_dir / "tile_map.jpg"
    ov_map.save(map_path, quality=88)
    (out_dir / "tiles_manifest.json").write_text(json.dumps(tiles_meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[tile-map] -> {map_path}")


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
    p_tl.add_argument("--max-dim", type=int, default=2400)
    p_tl.add_argument("--enhance", choices=["none", "blueprint", "shadow", "gray_gamma"], default="none")
    p_tl.set_defaults(func=cmd_tiles)

    return p


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
