#!/usr/bin/env python3
"""
export_bom.py — 结构语义 IR 自动工程量估算与材料清册生成器（BOM）

功能：
1. 分层与全楼汇总计算：
   - 混凝土体积 (m³)：按原图历史标号（如 C30、C40、200#）与构件类别（柱 / 剪力墙 / 梁 / 现浇板 / 基础）分别统计；
   - 砌体承重墙体积 (m³)：自动扣除门窗洞口面积；
   - 现浇楼板净面积 (m²)：自动剔除全房间开洞、楼梯间、扶梯及预制空心板；
   - 钢筋估算重量 (kg)：按原图钢筋牌号（HPB235 / HRB335 / HRB400 / UNKNOWN）与直径 (mm) 汇总，
     采用国标线密度 `0.00617 * d^2 kg/m` 并附常规锚固/搭接估算系数（1.12~1.15，并在报表中明示为估算值）。
2. 同时输出 Markdown、Excel 兼容 CSV（UTF-8-SIG）及可直接嵌入 `render_dxf.py` 的 `custom_tables` JSON。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core.geom_engine import (
    OPENING_SLAB_KINDS,
    is_masonry_wall_kind,
    is_rc_wall_kind,
    resolve_circle_diameter,
    resolve_pt,
)
from core.material_parser import parse_rebar_area_mm2

STEEL_DENSITY_KG_PER_M_PER_MM2 = 0.00785  # 7850 kg/m^3 -> 0.00785 kg / (m * mm^2)


def _infer_story_heights_m(ir_data: dict[str, Any]) -> dict[str, float]:
    """Infer story height (m) per floor_id from story_table or floor elevation deltas."""
    heights: dict[str, float] = {}
    st_tbl = ir_data.get("story_table") or {}
    st_by_elev: list[tuple[float, float]] = []
    for row in st_tbl.get("stories") or []:
        try:
            ev = float(row.get("struct_elev_m", row.get("elev_m")))
            sh = float(row.get("story_height_m"))
            if sh > 0.5:
                st_by_elev.append((ev, sh))
        except (TypeError, ValueError):
            pass

    floors = ir_data.get("floors") or []
    valid_elevs = sorted({
        float(fl["elevation_m"])
        for fl in floors
        if fl.get("elevation_m") is not None and str(fl.get("floor_type", "standard")) != "foundation"
    })

    for fl in floors:
        fid = str(fl.get("floor_id", ""))
        if fl.get("story_height_m"):
            try:
                heights[fid] = float(fl["story_height_m"])
                continue
            except (TypeError, ValueError):
                pass
        ev = fl.get("elevation_m")
        if ev is not None:
            try:
                fev = float(ev)
                hit = next((sh for e, sh in st_by_elev if abs(e - fev) <= 0.25), None)
                if hit is not None:
                    heights[fid] = hit
                    continue
                if fev in valid_elevs:
                    idx = valid_elevs.index(fev)
                    if idx > 0 and 1.5 <= (fev - valid_elevs[idx - 1]) <= 12.0:
                        heights[fid] = fev - valid_elevs[idx - 1]
                        continue
            except (TypeError, ValueError):
                pass
        heights[fid] = 3.6  # fallback nominal story height
    return heights


def _default_concrete_grade(ir_data: dict[str, Any], fl: dict[str, Any], elem: str) -> str:
    """Resolve original concrete grade label for a floor/element without silently upgrading."""
    # Check story_table match first
    st_tbl = ir_data.get("story_table") or {}
    ev = fl.get("elevation_m")
    if ev is not None and st_tbl.get("stories"):
        try:
            fev = float(ev)
            for row in st_tbl["stories"]:
                re_v = row.get("struct_elev_m", row.get("elev_m"))
                if re_v is not None and abs(float(re_v) - fev) <= 0.25:
                    key = {"column": "column_concrete", "wall": "wall_concrete"}.get(elem, "beam_slab_concrete")
                    val = str(row.get(key) or "").strip()
                    if val and val != "-":
                        return val
        except (TypeError, ValueError):
            pass

    concs = (ir_data.get("materials") or {}).get("concrete") or []
    if concs:
        for c in concs:
            sc = str(c.get("scope", ""))
            if elem == "column" and "柱" in sc:
                return str(c.get("original_grade", "未注明"))
            if elem == "beam" and "梁" in sc:
                return str(c.get("original_grade", "未注明"))
            if elem == "slab" and "板" in sc:
                return str(c.get("original_grade", "未注明"))
            if elem == "foundation" and ("基" in sc or "承台" in sc):
                return str(c.get("original_grade", "未注明"))
        return str(concs[0].get("original_grade", "未注明"))
    return "未注明"


def _add_steel_from_spec(
    steel_kg: dict[tuple[str, int], float],
    spec: str,
    length_m: float,
    width_mm: float = 1000.0,
    factor: float = 1.0,
) -> None:
    if not spec or length_m <= 0:
        return
    parsed = parse_rebar_area_mm2(spec, width_mm=width_mm)
    for b in parsed.get("bars") or []:
        grade = str(b.get("grade") or "UNKNOWN")
        dia = int(b.get("diameter_mm") or 0)
        area_mm2 = float(b.get("area_mm2") or 0.0)
        if dia <= 0 or area_mm2 <= 0:
            continue
        kg = area_mm2 * STEEL_DENSITY_KG_PER_M_PER_MM2 * length_m * factor
        steel_kg[(grade, dia)] += kg


def _add_stirrup_steel(
    steel_kg: dict[tuple[str, int], float],
    stirrup_spec: str | dict[str, Any] | None,
    b_mm: float,
    h_mm: float,
    span_m: float,
) -> None:
    if not stirrup_spec or span_m <= 0:
        return
    if isinstance(stirrup_spec, dict):
        grade = str(stirrup_spec.get("grade") or "UNKNOWN")
        dia = int(stirrup_spec.get("d") or stirrup_spec.get("dia") or stirrup_spec.get("diameter_mm") or 8)
        s1 = int(stirrup_spec.get("s1") or stirrup_spec.get("spacing_dense") or stirrup_spec.get("spacing") or 100)
        s2 = int(stirrup_spec.get("s2") or stirrup_spec.get("spacing_normal") or s1)
        legs = int(stirrup_spec.get("legs") or 2)
    else:
        m = re.search(r"(HPB235|HRB335|HPB300|HRB400E?|HRB500|CRB_OLD|UNKNOWN)-(\d+)@(\d+)(?:/(\d+))?(?:\((\d+)\))?", str(stirrup_spec))
        if not m:
            return
        grade = m.group(1)
        dia = int(m.group(2))
        s1 = int(m.group(3))
        s2 = int(m.group(4)) if m.group(4) else s1
        legs = int(m.group(5)) if m.group(5) else 2
    avg_spacing_m = max(0.05, (0.3 * s1 + 0.7 * s2) / 1000.0)
    n_stirrups = span_m / avg_spacing_m
    # Perimeter + extra legs + 2 hooks (~20d)
    perim_m = (2.0 * max(100.0, b_mm - 50.0) + legs * max(100.0, h_mm - 50.0) + 20.0 * dia) / 1000.0
    area_mm2 = math.pi * (dia ** 2) / 4.0
    steel_kg[(grade, dia)] += area_mm2 * STEEL_DENSITY_KG_PER_M_PER_MM2 * perim_m * n_stirrups


def compute_bom(ir_data: dict[str, Any]) -> dict[str, Any]:
    """Compute per-floor and building-wide BOM quantities from structural semantic IR."""
    meta = ir_data.get("project_meta") or {}
    heights = _infer_story_heights_m(ir_data)

    total_conc_by_grade: dict[str, float] = defaultdict(float)
    total_conc_by_elem: dict[str, float] = defaultdict(float)
    total_masonry_m3 = 0.0
    total_slab_area_m2 = 0.0
    total_steel_kg: dict[tuple[str, int], float] = defaultdict(float)

    floor_summaries: list[dict[str, Any]] = []
    # Deduplicate column-only auxiliary plans from double-counting columns when standard floors also list them
    seen_elev_cols: set[float] = set()

    for fl in ir_data.get("floors") or []:
        fid = str(fl.get("floor_id", ""))
        ftype = str(fl.get("floor_type", "standard")).lower()
        grid = fl.get("grid") or {}
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("x_axes", [])}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("y_axes", [])}
        story_h_m = heights.get(fid, 3.6)

        f_conc_col = 0.0
        f_conc_wall = 0.0
        f_conc_beam = 0.0
        f_conc_slab = 0.0
        f_conc_fnd = 0.0
        f_masonry = 0.0
        f_slab_area = 0.0
        f_steel: dict[tuple[str, int], float] = defaultdict(float)

        # 1. Columns
        col_grade = _default_concrete_grade(ir_data, fl, "column")
        for col in fl.get("columns") or []:
            sec = col.get("section") if isinstance(col.get("section"), dict) else col
            shape = str(sec.get("shape", col.get("shape", "rect"))).lower()
            if shape in ("circle", "round", "circular"):
                d_mm = resolve_circle_diameter(sec)
                d_m = d_mm / 1000.0
                area_m2 = math.pi * (d_m ** 2) / 4.0
                bw_c = hh_c = d_mm
            else:
                bw_c = float(sec.get("b_mm", col.get("b_mm", 400.0)))
                hh_c = float(sec.get("h_mm", col.get("h_mm", 400.0)))
                area_m2 = (bw_c / 1000.0) * (hh_c / 1000.0)
            vol = area_m2 * story_h_m
            f_conc_col += vol
            total_conc_by_grade[col_grade] += vol
            total_conc_by_elem["column"] += vol

            rebar_info = col.get("rebar") if isinstance(col.get("rebar"), dict) else {}
            for k in ("rebar_all", "all_longitudinal", "longitudinal", "main_bars", "corner_bars", "b_side_bars", "h_side_bars"):
                sp = col.get(k) or rebar_info.get(k)
                if sp:
                    _add_steel_from_spec(f_steel, str(sp), story_h_m, factor=1.12)
            st_sp = col.get("stirrup") or rebar_info.get("stirrup")
            if st_sp:
                _add_stirrup_steel(f_steel, st_sp, bw_c, hh_c, story_h_m)

        # 2. Walls (RC shear walls vs Masonry walls)
        wall_grade = _default_concrete_grade(ir_data, fl, "wall")
        for wl in fl.get("walls") or []:
            p0 = resolve_pt(wl["start_grid"], x_map, y_map)
            p1 = resolve_pt(wl["end_grid"], x_map, y_map)
            L_m = math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / 1000.0
            t_m = float(wl.get("thickness_mm", 240.0)) / 1000.0
            open_area = 0.0
            for op in wl.get("openings") or []:
                ow_m = float(op.get("width_mm", 0.0)) / 1000.0
                oh_m = float(op.get("height_mm") or op.get("h_mm") or (2.1 if op.get("kind") == "door" else 1.5))
                if oh_m > 20.0:
                    oh_m /= 1000.0
                open_area += ow_m * oh_m
            net_area = max(0.0, L_m * story_h_m - open_area)
            vol = net_area * t_m
            wk = str(wl.get("kind", ""))
            if is_rc_wall_kind(wk):
                f_conc_wall += vol
                total_conc_by_grade[wall_grade] += vol
                total_conc_by_elem["rc_wall"] += vol
            else:
                f_masonry += vol
                total_masonry_m3 += vol

        # 3. Beams
        beam_grade = _default_concrete_grade(ir_data, fl, "beam")
        for bm in fl.get("beams") or []:
            cent = bm.get("centralized") or {}
            b_mm = float(cent.get("b_mm") or bm.get("b_mm") or 250.0)
            h_mm = float(cent.get("h_mm") or bm.get("h_mm") or 500.0)
            L_mm = 0.0
            if bm.get("start_grid") and bm.get("end_grid"):
                p0 = resolve_pt(bm["start_grid"], x_map, y_map)
                p1 = resolve_pt(bm["end_grid"], x_map, y_map)
                L_mm = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            elif bm.get("axis_line"):
                al = bm["axis_line"]
                ext = float(al.get("extend_start_mm", 0.0)) + float(al.get("extend_end_mm", 0.0))
                if str(al["type"]) == "horizontal":
                    L_mm = abs(x_map[str(al["to"])] - x_map[str(al["from"])]) + ext
                else:
                    L_mm = abs(y_map[str(al["to"])] - y_map[str(al["from"])]) + ext
            L_m = L_mm / 1000.0
            if L_m <= 0.05:
                continue
            vol = (b_mm / 1000.0) * (h_mm / 1000.0) * L_m
            f_conc_beam += vol
            total_conc_by_grade[beam_grade] += vol
            total_conc_by_elem["beam"] += vol

            top_c = str(cent.get("top_continuous") or "")
            bot_c = str(cent.get("bottom_continuous") or "")
            if ";" in top_c and not bot_c:
                top_c, bot_c = [p.strip() for p in top_c.split(";", 1)]
            _add_steel_from_spec(f_steel, top_c, L_m, factor=1.15)
            _add_steel_from_spec(f_steel, bot_c, L_m, factor=1.15)
            _add_steel_from_spec(f_steel, str(cent.get("side_bars") or ""), L_m, factor=1.10)
            _add_stirrup_steel(f_steel, cent.get("stirrup"), b_mm, h_mm, L_m)

            # In-situ extra support negative bars (approx 1/3 span each side)
            spans = bm.get("spans") or bm.get("in_situ_spans") or []
            if spans:
                span_est_m = L_m / max(1, len(spans))
                for sp in spans:
                    for lk in ("left_top", "right_top"):
                        if sp.get(lk) and sp.get(lk) != top_c:
                            _add_steel_from_spec(f_steel, str(sp[lk]), span_est_m * 0.30, factor=1.10)
                    if not bot_c and (sp.get("bottom") or sp.get("mid_bottom")):
                        _add_steel_from_spec(f_steel, str(sp.get("bottom") or sp.get("mid_bottom")), span_est_m, factor=1.12)

        # 4. Slabs
        slab_grade = _default_concrete_grade(ir_data, fl, "slab")
        for sl in fl.get("slabs") or []:
            sk = str(sl.get("kind", "cast_in_place")).lower()
            if sk in OPENING_SLAB_KINDS or sk == "precast_hollow":
                continue
            bg = sl.get("boundary_grids") or {}
            if "x" not in bg or "y" not in bg:
                continue
            lx_m = abs(
                (x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0)))
                - (x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0)))
            ) / 1000.0
            ly_m = abs(
                (y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0)))
                - (y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0)))
            ) / 1000.0
            area = lx_m * ly_m
            t_m = float(sl.get("thickness_mm") or 120.0) / 1000.0
            vol = area * t_m
            f_slab_area += area
            f_conc_slab += vol
            total_slab_area_m2 += area
            total_conc_by_grade[slab_grade] += vol
            total_conc_by_elem["slab"] += vol

            br = sl.get("bottom_rebar") or {}
            bx = str(sl.get("bottom_x") or br.get("x") or "")
            by = str(sl.get("bottom_y") or br.get("y") or "")
            # Bottom X bars run along X (length lx_m) distributed over ly_m
            _add_steel_from_spec(f_steel, bx, lx_m, width_mm=ly_m * 1000.0, factor=1.10)
            _add_steel_from_spec(f_steel, by, ly_m, width_mm=lx_m * 1000.0, factor=1.10)
            for nb in sl.get("negative_bars") or []:
                sp = str(nb.get("spec") or "")
                l_mm = float(nb.get("left_mm") or nb.get("len_mm") or 0.0)
                r_mm = float(nb.get("right_mm") or nb.get("len_mm") or 0.0)
                bar_len_m = (l_mm + r_mm + 300.0) / 1000.0
                orient = str(nb.get("direction", "x")).lower()
                dist_mm = (ly_m if orient == "x" else lx_m) * 1000.0
                _add_steel_from_spec(f_steel, sp, bar_len_m, width_mm=dist_mm, factor=1.05)

        # 5. Foundations (caps / isolated / strip / raft)
        fnd = fl.get("foundation") or {}
        if fnd:
            fnd_grade = _default_concrete_grade(ir_data, fl, "foundation")
            for cap in fnd.get("pile_caps") or []:
                vol = (float(cap.get("b_mm", 1200.0)) / 1000.0) * (float(cap.get("h_mm", 1200.0)) / 1000.0) * (float(cap.get("thickness_mm") or cap.get("depth_mm") or 800.0) / 1000.0)
                f_conc_fnd += vol
                total_conc_by_grade[fnd_grade] += vol
                total_conc_by_elem["foundation"] += vol
            for iso in fnd.get("isolated_footings") or []:
                vol = (float(iso.get("b_mm", 1500.0)) / 1000.0) * (float(iso.get("h_mm", 1500.0)) / 1000.0) * (float(iso.get("depth_mm") or 600.0) / 1000.0)
                f_conc_fnd += vol
                total_conc_by_grade[fnd_grade] += vol
                total_conc_by_elem["foundation"] += vol
            for sf in fnd.get("strip_footings") or []:
                p0 = resolve_pt(sf["start_grid"], x_map, y_map)
                p1 = resolve_pt(sf["end_grid"], x_map, y_map)
                L_m = math.hypot(p1[0] - p0[0], p1[1] - p0[1]) / 1000.0
                vol = L_m * (float(sf.get("width_mm", 1200.0)) / 1000.0) * (float(sf.get("depth_mm", 400.0)) / 1000.0)
                f_conc_fnd += vol
                total_conc_by_grade[fnd_grade] += vol
                total_conc_by_elem["foundation"] += vol

        for k, v in f_steel.items():
            total_steel_kg[k] += v

        floor_summaries.append({
            "floor_id": fid,
            "name": str(fl.get("name", fid)),
            "floor_type": ftype,
            "story_height_m": round(story_h_m, 3),
            "conc_col_m3": round(f_conc_col, 2),
            "conc_wall_m3": round(f_conc_wall, 2),
            "conc_beam_m3": round(f_conc_beam, 2),
            "conc_slab_m3": round(f_conc_slab, 2),
            "conc_fnd_m3": round(f_conc_fnd, 2),
            "conc_total_m3": round(f_conc_col + f_conc_wall + f_conc_beam + f_conc_slab + f_conc_fnd, 2),
            "masonry_m3": round(f_masonry, 2),
            "slab_net_area_m2": round(f_slab_area, 2),
            "steel_total_kg": round(sum(f_steel.values()), 1),
        })

    steel_rows = [
        {"grade": g, "diameter_mm": d, "weight_kg": round(w, 1), "weight_t": round(w / 1000.0, 3)}
        for (g, d), w in sorted(total_steel_kg.items(), key=lambda kv: (kv[0][0], kv[0][1]))
    ]
    conc_grade_rows = [
        {"grade": g, "volume_m3": round(v, 2)}
        for g, v in sorted(total_conc_by_grade.items())
    ]

    return {
        "project_name": str(meta.get("project_name", "未命名工程")),
        "floors": floor_summaries,
        "concrete_by_grade": conc_grade_rows,
        "concrete_by_element": {k: round(v, 2) for k, v in total_conc_by_elem.items()},
        "total_concrete_m3": round(sum(total_conc_by_grade.values()), 2),
        "total_masonry_m3": round(total_masonry_m3, 2),
        "total_slab_area_m2": round(total_slab_area_m2, 2),
        "steel_by_grade_dia": steel_rows,
        "total_steel_kg": round(sum(total_steel_kg.values()), 1),
        "total_steel_t": round(sum(total_steel_kg.values()) / 1000.0, 3),
    }


def render_bom_markdown(bom: dict[str, Any]) -> str:
    lines = [
        f"# {bom['project_name']} — 结构材料工程量估算清册（BOM）",
        "",
        "> **说明**：本清册直接基于结构语义 IR 几何尺寸与原图历史牌号统计，钢筋重量含常规锚固/搭接估算系数（1.05~1.15），供既有建筑改造加固预算与材料复核参考，不替代施工翻样下料单。",
        "",
        "## 一、全楼汇总指标",
        f"- **混凝土总量**：`{bom['total_concrete_m3']:.2f} m³`",
        f"- **砌体承重墙总量（扣洞口）**：`{bom['total_masonry_m3']:.2f} m³`",
        f"- **现浇楼板净面积**：`{bom['total_slab_area_m2']:.2f} m²`",
        f"- **钢筋估算总重**：`{bom['total_steel_kg']:.1f} kg`（**`{bom['total_steel_t']:.3f} t`**）",
        "",
        "## 二、分层工程量明细",
        "| 图层ID | 图名 | 层高(m) | 柱砼(m³) | 剪力墙砼(m³) | 梁砼(m³) | 板砼(m³) | 基础砼(m³) | 砼小计(m³) | 砌体(m³) | 现浇板面积(m²) | 钢筋估算(kg) |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for fl in bom["floors"]:
        lines.append(
            f"| `{fl['floor_id']}` | {fl['name']} | {fl['story_height_m']:.2f} | {fl['conc_col_m3']:.2f} | {fl['conc_wall_m3']:.2f} | "
            f"{fl['conc_beam_m3']:.2f} | {fl['conc_slab_m3']:.2f} | {fl['conc_fnd_m3']:.2f} | **{fl['conc_total_m3']:.2f}** | "
            f"{fl['masonry_m3']:.2f} | {fl['slab_net_area_m2']:.2f} | {fl['steel_total_kg']:.1f} |"
        )

    lines += [
        "",
        "## 三、按原图混凝土标号汇总",
        "| 原图混凝土标号 | 体积 (m³) |",
        "| :--- | :---: |",
    ]
    for r in bom["concrete_by_grade"]:
        lines.append(f"| `{r['grade']}` | {r['volume_m3']:.2f} |")

    lines += [
        "",
        "## 四、按原图钢筋牌号及直径汇总（估算）",
        "| 原图钢筋牌号 | 直径 (mm) | 估算重量 (kg) | 估算重量 (t) |",
        "| :--- | :---: | :---: | :---: |",
    ]
    for r in bom["steel_by_grade_dia"]:
        lines.append(f"| `{r['grade']}` | {r['diameter_mm']} | {r['weight_kg']:.1f} | {r['weight_t']:.3f} |")
    if not bom["steel_by_grade_dia"]:
        lines.append("| - | - | 0.0 | 0.000 |")
    return "\n".join(lines) + "\n"


def write_bom_csv(bom: dict[str, Any], out_csv: str | Path) -> None:
    p = Path(out_csv)
    p.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "floor_id", "name", "floor_type", "story_height_m",
        "conc_col_m3", "conc_wall_m3", "conc_beam_m3", "conc_slab_m3", "conc_fnd_m3",
        "conc_total_m3", "masonry_m3", "slab_net_area_m2", "steel_total_kg",
    ]
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for fl in bom["floors"]:
            w.writerow(fl)


def build_dxf_custom_table(bom: dict[str, Any]) -> dict[str, Any]:
    """Export a render_dxf.py `custom_tables` compatible table object."""
    rows = []
    for fl in bom["floors"]:
        rows.append([
            fl["floor_id"],
            f"{fl['conc_total_m3']:.1f}",
            f"{fl['masonry_m3']:.1f}",
            f"{fl['slab_net_area_m2']:.1f}",
            f"{fl['steel_total_kg']:.0f}",
        ])
    rows.append([
        "合计",
        f"{bom['total_concrete_m3']:.1f}",
        f"{bom['total_masonry_m3']:.1f}",
        f"{bom['total_slab_area_m2']:.1f}",
        f"{bom['total_steel_kg']:.0f}",
    ])
    return {
        "title": "结构工程量估算汇总表 (BOM)",
        "headers": ["楼层", "砼(m3)", "砌体(m3)", "板面积(m2)", "钢筋估算(kg)"],
        "rows": rows,
        "footnotes": ["注：混凝土按原图历史标号统计；钢筋重量含常规锚固搭接系数，仅供参考。"],
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="从结构语义 IR 导出混凝土/砌体/楼板/钢筋工程量清册（BOM）")
    parser.add_argument("ir_json", help="输入结构语义 IR JSON 路径")
    parser.add_argument("--out-md", default=None, help="输出 Markdown 工程量清册路径")
    parser.add_argument("--out-csv", default=None, help="输出 CSV 分层明细路径")
    parser.add_argument("--out-table-json", default=None, help="输出 render_dxf custom_tables 兼容 JSON 路径")
    args = parser.parse_args()

    ir_data = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
    bom = compute_bom(ir_data)

    if args.out_md:
        p = Path(args.out_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(render_bom_markdown(bom), encoding="utf-8")
    if args.out_csv:
        write_bom_csv(bom, args.out_csv)
    if args.out_table_json:
        p = Path(args.out_table_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(build_dxf_custom_table(bom), ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({
        "project_name": bom["project_name"],
        "floors": len(bom["floors"]),
        "total_concrete_m3": bom["total_concrete_m3"],
        "total_masonry_m3": bom["total_masonry_m3"],
        "total_slab_area_m2": bom["total_slab_area_m2"],
        "total_steel_kg": bom["total_steel_kg"],
        "out_md": args.out_md,
        "out_csv": args.out_csv,
        "out_table_json": args.out_table_json,
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
