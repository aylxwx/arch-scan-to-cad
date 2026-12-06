#!/usr/bin/env python3
"""
import_legacy_dxf.py — 历史 CAD DXF 逆向骨架提取器（生成结构语义 IR 草案）

适用场景：
- 当甲方交付的是非标准老版 CAD（如早期 PKPM/TSSD/天正转出的脏图层 DXF）而非扫描图，
  或需要把已有 DXF 平面快速转入本仓库的 `validate_ir -> render_dxf / build_ydb / export_bom`
  标准化管线时使用。
- 自动识别轴网线与轴号文字、框架柱闭合矩形/圆、梁双边平行线对（或单中心线）及邻近梁标注文字，
  输出通过 `ir_schema.json` 校验的预填 IR 草案（`input_mode="partial"`），大幅节省大模型重复读几何的成本！
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

import ezdxf


def _cluster_coords(vals: list[float], tol: float = 35.0) -> list[float]:
    if not vals:
        return []
    sv = sorted(vals)
    groups: list[list[float]] = [[sv[0]]]
    for v in sv[1:]:
        if abs(v - groups[-1][-1]) <= tol:
            groups[-1].append(v)
        else:
            groups.append([v])
    return [round(sum(g) / len(g), 1) for g in groups]


def _nearest_axis(val: float, axes: list[dict[str, Any]]) -> tuple[str, float]:
    best = min(axes, key=lambda a: abs(float(a["coord_mm"]) - val))
    return str(best["label"]), round(val - float(best["coord_mm"]), 1)


def _layer_matches(layer: str, keywords: tuple[str, ...], explicit: str | None) -> bool:
    u = layer.upper()
    if explicit:
        return u in {x.strip().upper() for x in explicit.split(",") if x.strip()}
    return any(k in u for k in keywords)


def _extract_segments_from_entity(e) -> list[tuple[tuple[float, float], tuple[float, float]]]:
    dxftype = e.dxftype()
    if dxftype == "LINE":
        p0 = (float(e.dxf.start.x), float(e.dxf.start.y))
        p1 = (float(e.dxf.end.x), float(e.dxf.end.y))
        return [(p0, p1)]
    if dxftype == "LWPOLYLINE":
        pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
        if len(pts) < 2:
            return []
        segs = [(pts[i], pts[i + 1]) for i in range(len(pts) - 1)]
        if e.closed and len(pts) >= 3:
            segs.append((pts[-1], pts[0]))
        return segs
    return []


def extract_draft_ir_from_dxf(
    dxf_path: str | Path,
    project_name: str | None = None,
    floor_id: str = "F01",
    floor_name: str = "逆向导入结构平面",
    elevation_m: float = 3.6,
    axis_layer: str | None = None,
    col_layer: str | None = None,
    beam_layer: str | None = None,
    wall_layer: str | None = None,
) -> dict[str, Any]:
    """Parse legacy DXF modelspace into a schema-valid draft structural semantic IR."""
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()

    axis_v_xs: list[float] = []
    axis_h_ys: list[float] = []
    axis_texts: list[tuple[float, float, str]] = []
    beam_texts: list[tuple[float, float, str]] = []
    col_shapes: list[dict[str, Any]] = []
    beam_segs: list[tuple[tuple[float, float], tuple[float, float], str]] = []
    wall_segs: list[tuple[tuple[float, float], tuple[float, float]]] = []

    for e in msp:
        layer = str(e.dxf.get("layer", "0"))
        dt = e.dxftype()

        # Text collection for axis labels & beam labels
        if dt in ("TEXT", "MTEXT"):
            txt = (e.dxf.text if dt == "TEXT" else e.plain_text()).strip()
            if not txt:
                continue
            ins = e.dxf.insert
            tx, ty = float(ins.x), float(ins.y)
            if _layer_matches(layer, ("AXIS", "DOTE"), axis_layer) and len(txt) <= 6:
                axis_texts.append((tx, ty, txt))
            elif _layer_matches(layer, ("BEAM",), beam_layer) or re.search(r"(?:KL|L|WKL|JZL|LL)\d+", txt):
                beam_texts.append((tx, ty, txt))
            continue

        # Grid axis lines
        if _layer_matches(layer, ("AXIS", "DOTE"), axis_layer):
            for p0, p1 in _extract_segments_from_entity(e):
                dx, dy = abs(p1[0] - p0[0]), abs(p1[1] - p0[1])
                if dy >= 1200.0 and dx <= 20.0:
                    axis_v_xs.append(0.5 * (p0[0] + p1[0]))
                elif dx >= 1200.0 and dy <= 20.0:
                    axis_h_ys.append(0.5 * (p0[1] + p1[1]))
            continue

        # Columns (closed LWPOLYLINE or CIRCLE)
        if _layer_matches(layer, ("COLU", "COL", "柱"), col_layer) and "HATCH" not in layer.upper() and "TEXT" not in layer.upper() and "DIM" not in layer.upper():
            if dt == "CIRCLE":
                cx, cy = float(e.dxf.center.x), float(e.dxf.center.y)
                d_mm = round(2.0 * float(e.dxf.radius), 0)
                if 200.0 <= d_mm <= 3000.0:
                    col_shapes.append({"shape": "circle", "cx": cx, "cy": cy, "diameter_mm": d_mm, "layer": layer})
            elif dt == "LWPOLYLINE" and e.closed:
                pts = [(float(p[0]), float(p[1])) for p in e.get_points("xy")]
                if len(pts) >= 4:
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    bw = round(max(xs) - min(xs), 0)
                    hh = round(max(ys) - min(ys), 0)
                    if 180.0 <= bw <= 3000.0 and 180.0 <= hh <= 3000.0:
                        col_shapes.append({
                            "shape": "rect",
                            "cx": 0.5 * (min(xs) + max(xs)),
                            "cy": 0.5 * (min(ys) + max(ys)),
                            "b_mm": bw,
                            "h_mm": hh,
                            "layer": layer,
                        })
            continue

        # Beams
        if _layer_matches(layer, ("BEAM", "梁"), beam_layer) and "TEXT" not in layer.upper() and "DIM" not in layer.upper() and "ADD" not in layer.upper():
            for p0, p1 in _extract_segments_from_entity(e):
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 400.0:
                    beam_segs.append((p0, p1, layer))
            continue

        # Walls
        if _layer_matches(layer, ("WALL", "墙"), wall_layer) and "HATCH" not in layer.upper() and "TEXT" not in layer.upper() and "DIM" not in layer.upper() and "HOLE" not in layer.upper():
            for p0, p1 in _extract_segments_from_entity(e):
                if math.hypot(p1[0] - p0[0], p1[1] - p0[1]) >= 400.0:
                    wall_segs.append((p0, p1))

    # Build normalized grid axes
    xs_raw = _cluster_coords(axis_v_xs, tol=40.0)
    ys_raw = _cluster_coords(axis_h_ys, tol=40.0)
    # Fallback to column centers if no explicit AXIS layer exists
    if not xs_raw and col_shapes:
        xs_raw = _cluster_coords([c["cx"] for c in col_shapes], tol=150.0)
    if not ys_raw and col_shapes:
        ys_raw = _cluster_coords([c["cy"] for c in col_shapes], tol=150.0)

    origin_x = xs_raw[0] if xs_raw else 0.0
    origin_y = ys_raw[0] if ys_raw else 0.0

    # Match axis labels to clustered coordinates
    used_x_lbls: set[str] = set()
    x_axes: list[dict[str, Any]] = []
    for i, xv in enumerate(xs_raw, 1):
        cands = [(abs(tx - xv), txt) for tx, ty, txt in axis_texts if abs(tx - xv) <= 350.0 and txt not in used_x_lbls]
        lbl = min(cands, key=lambda c: c[0])[1] if cands else str(i)
        used_x_lbls.add(lbl)
        x_axes.append({"label": lbl, "coord_mm": round(xv - origin_x, 1)})

    used_y_lbls: set[str] = set()
    y_axes: list[dict[str, Any]] = []
    for i, yv in enumerate(ys_raw, 1):
        cands = [(abs(ty - yv), txt) for tx, ty, txt in axis_texts if abs(ty - yv) <= 350.0 and txt not in used_y_lbls]
        default_lbl = chr(ord("A") + (i - 1) % 26)
        lbl = min(cands, key=lambda c: c[0])[1] if cands else default_lbl
        used_y_lbls.add(lbl)
        y_axes.append({"label": lbl, "coord_mm": round(yv - origin_y, 1)})

    # Build columns snapped to nearest grid
    columns: list[dict[str, Any]] = []
    seen_col_pts: list[tuple[float, float]] = []
    for c_idx, cs in enumerate(col_shapes, 1):
        if not x_axes or not y_axes:
            break
        rx, ry = cs["cx"] - origin_x, cs["cy"] - origin_y
        if any(math.hypot(rx - px, ry - py) < 120.0 for px, py in seen_col_pts):
            continue
        seen_col_pts.append((rx, ry))
        xl, dx = _nearest_axis(rx, x_axes)
        yl, dy = _nearest_axis(ry, y_axes)
        kind = "construction_column" if "GZ" in cs["layer"].upper() else "frame_column"
        sec_obj: dict[str, Any] = (
            {"shape": "circle", "diameter_mm": cs["diameter_mm"]}
            if cs["shape"] == "circle"
            else {"b_mm": cs["b_mm"], "h_mm": cs["h_mm"]}
        )
        col_obj: dict[str, Any] = {
            "id": f"{'GZ' if kind == 'construction_column' else 'KZ'}{c_idx}",
            "kind": kind,
            "grid_pos": {"x": xl, "y": yl, "dx_mm": dx, "dy_mm": dy},
            "section": sec_obj,
        }
        columns.append(col_obj)

    # Pair parallel beam edge lines (150~900mm apart) into beam centerlines
    h_segs = []
    v_segs = []
    for p0, p1, lyr in beam_segs:
        x0, y0 = p0[0] - origin_x, p0[1] - origin_y
        x1, y1 = p1[0] - origin_x, p1[1] - origin_y
        if abs(y1 - y0) <= 15.0 and abs(x1 - x0) >= 400.0:
            h_segs.append((min(x0, x1), max(x0, x1), 0.5 * (y0 + y1), lyr))
        elif abs(x1 - x0) <= 15.0 and abs(y1 - y0) >= 400.0:
            v_segs.append((min(y0, y1), max(y0, y1), 0.5 * (x0 + x1), lyr))

    def _pair_parallel(segs: list[tuple[float, float, float, str]], orient: str) -> list[dict[str, Any]]:
        used = [False] * len(segs)
        out: list[dict[str, Any]] = []
        segs_sorted = sorted(segs, key=lambda s: (s[2], s[0]))
        for i, (a0, a1, c1, lyr1) in enumerate(segs_sorted):
            if used[i]:
                continue
            best_j = None
            best_w = 1e9
            for j in range(i + 1, len(segs_sorted)):
                if used[j]:
                    continue
                b0, b1, c2, _ = segs_sorted[j]
                w = abs(c2 - c1)
                if w > 950.0:
                    break
                if w < 150.0:
                    continue
                ov = min(a1, b1) - max(a0, b0)
                if ov >= 0.55 * min(a1 - a0, b1 - b0) and w < best_w:
                    best_w = w
                    best_j = j
            if best_j is not None:
                used[i] = used[best_j] = True
                b0, b1, c2, _ = segs_sorted[best_j]
                out.append({
                    "orient": orient,
                    "start": min(a0, b0),
                    "end": max(a1, b1),
                    "center": 0.5 * (c1 + c2),
                    "b_mm": round(best_w / 10.0) * 10.0,
                    "is_sec": "SE" in lyr1.upper(),
                })
        return out

    raw_beams = _pair_parallel(h_segs, "horizontal") + _pair_parallel(v_segs, "vertical")
    beams: list[dict[str, Any]] = []
    if x_axes and y_axes:
        for b_idx, rb in enumerate(raw_beams, 1):
            if rb["orient"] == "horizontal":
                ax_lbl, off = _nearest_axis(rb["center"], y_axes)
                from_lbl, dx_s = _nearest_axis(rb["start"], x_axes)
                to_lbl, dx_e = _nearest_axis(rb["end"], x_axes)
                mx, my = 0.5 * (rb["start"] + rb["end"]), rb["center"]
            else:
                ax_lbl, off = _nearest_axis(rb["center"], x_axes)
                from_lbl, dx_s = _nearest_axis(rb["start"], y_axes)
                to_lbl, dx_e = _nearest_axis(rb["end"], y_axes)
                mx, my = rb["center"], 0.5 * (rb["start"] + rb["end"])
            if from_lbl == to_lbl:
                continue

            # Try to pick up nearby beam label & h_mm
            bid = f"{'L' if rb['is_sec'] else 'KL'}{b_idx}"
            h_mm = 500.0
            near_txt = [
                (math.hypot((tx - origin_x) - mx, (ty - origin_y) - my), txt)
                for tx, ty, txt in beam_texts
                if math.hypot((tx - origin_x) - mx, (ty - origin_y) - my) <= 1800.0
            ]
            if near_txt:
                _, t_str = min(near_txt, key=lambda x: x[0])
                m_id = re.search(r"((?:W?KL|JZL|LL|L)\d+[A-Za-z]?)", t_str)
                if m_id:
                    bid = m_id.group(1)
                m_sec = re.search(r"(\d{3})\s*[xX×*]\s*(\d{3,4})", t_str)
                if m_sec:
                    rb["b_mm"] = float(m_sec.group(1))
                    h_mm = float(m_sec.group(2))

            beams.append({
                "id": bid,
                "kind": "rc_secondary_beam" if rb["is_sec"] else "rc_frame_beam",
                "axis_line": {
                    "type": rb["orient"],
                    "axis": ax_lbl,
                    "from": from_lbl,
                    "to": to_lbl,
                    "offset_mm": off,
                },
                "centralized": {
                    "b_mm": rb["b_mm"],
                    "h_mm": h_mm,
                    "stirrup": {"grade": "UNKNOWN", "d": 8, "s1": 100, "s2": 200, "legs": 2},
                    "top_continuous": "2UNKNOWN-16",
                    "bottom_continuous": "2UNKNOWN-16",
                },
            })

    stem = Path(dxf_path).stem
    return {
        "project_meta": {
            "project_name": project_name or f"{stem}（DXF 逆向草案）",
            "input_mode": "partial",
            "has_arch_drawings": False,
            "design_code_era": "待核实（DXF 逆向导入）",
            "structural_system_cn": "钢筋混凝土框架结构（待核实）",
            "proposed_retrofit_class": "C",
        },
        "materials": {
            "missing_general_notes": True,
            "concrete": [{"scope": "全楼（待核实）", "original_grade": "UNKNOWN", "equiv_current": "待核实"}],
            "rebar": [{"symbol_in_orig": "?", "tssd_code": "?[待核]", "original_grade": "UNKNOWN", "deprecated": False}],
        },
        "floors": [
            {
                "floor_id": floor_id,
                "name": floor_name,
                "floor_type": "standard",
                "elevation_m": elevation_m,
                "sheet_modes": ["beam"],
                "grid": {
                    "x_axes": x_axes,
                    "y_axes": y_axes,
                },
                "columns": columns,
                "walls": [],
                "beams": beams,
                "slabs": [],
            }
        ],
        "review_items": [
            {
                "code": "REV-DXF-IMPORT",
                "location_grid": "全局",
                "issue": f"本 IR 由历史 DXF ({Path(dxf_path).name}) 自动逆向提取骨架（轴网 {len(x_axes)}x{len(y_axes)}、柱 {len(columns)}、梁 {len(beams)}），请补全混凝土标号、真实钢筋牌号、梁高与板配筋后再正式出图/建模。",
                "resolved_value": "",
            }
        ],
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="从历史老旧 CAD DXF 逆向提取轴网/柱/梁骨架生成结构语义 IR 草案")
    parser.add_argument("dxf_file", help="输入历史 DXF 文件路径")
    parser.add_argument("--out", required=True, help="输出 IR 草案 JSON 路径")
    parser.add_argument("--project-name", default=None)
    parser.add_argument("--floor-id", default="F01")
    parser.add_argument("--floor-name", default="逆向导入结构平面")
    parser.add_argument("--elevation-m", type=float, default=3.6)
    parser.add_argument("--axis-layer", default=None, help="可选覆盖轴线图层名（逗号分隔）")
    parser.add_argument("--col-layer", default=None, help="可选覆盖柱图层名（逗号分隔）")
    parser.add_argument("--beam-layer", default=None, help="可选覆盖梁图层名（逗号分隔）")
    parser.add_argument("--wall-layer", default=None, help="可选覆盖墙图层名（逗号分隔）")
    args = parser.parse_args()

    ir = extract_draft_ir_from_dxf(
        dxf_path=args.dxf_file,
        project_name=args.project_name,
        floor_id=args.floor_id,
        floor_name=args.floor_name,
        elevation_m=args.elevation_m,
        axis_layer=args.axis_layer,
        col_layer=args.col_layer,
        beam_layer=args.beam_layer,
        wall_layer=args.wall_layer,
    )
    out_p = Path(args.out)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(ir, ensure_ascii=False, indent=2), encoding="utf-8")
    fl = ir["floors"][0]
    print(json.dumps({
        "out_ir": str(out_p),
        "x_axes": len(fl["grid"]["x_axes"]),
        "y_axes": len(fl["grid"]["y_axes"]),
        "columns": len(fl["columns"]),
        "beams": len(fl["beams"]),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
