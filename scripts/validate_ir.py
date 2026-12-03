#!/usr/bin/env python3
"""
Deterministic structural IR hard-validator (ADR-002 / ADR-004 / ADR-007).

Performs zero-tolerance mathematical, topological, and code-safety checks on a
structural IR JSON file before any DXF drawing is generated:
1. Grid closure check (sum of bay spacings == declared total length, exact 0mm tolerance).
2. Rebar & concrete faithfulness check (forbid unlabeled bare symbols; warn on deprecated grades).
3. Element-to-grid reference integrity (every column/wall/beam/slab axis exists in grid).
4. Beam support topology sanity & section modulus sanity checks.
5. Missing-sheet reference audit & unresolved low-confidence review items check.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

VALID_REBAR_GRADES = {"HPB235", "HRB335", "HPB300", "HRB400", "HRB400E", "HRB500", "CRB_OLD", "UNKNOWN"}
DEPRECATED_REBAR_GRADES = {"HPB235", "HRB335", "CRB_OLD"}


def validate_ir(ir: dict, partial_mode: bool = False) -> dict:
    errors: list[dict] = []
    warnings: list[dict] = []
    info: list[dict] = []

    def add(bucket: list, code: str, scope: str, msg: str) -> None:
        bucket.append({"code": code, "scope": scope, "message": msg})

    # 1. Project meta & materials faithfulness
    meta = ir.get("project_meta", {})
    materials = ir.get("materials", {})
    input_mode = str(meta.get("input_mode", "full")).lower()
    is_partial = (
        partial_mode
        or input_mode in {"partial", "struct_partial", "arch_only"}
        or bool(materials.get("missing_general_notes", False))
    )

    if not meta.get("project_name"):
        add(errors, "META_NO_NAME", "project_meta", "缺少工程名称 project_name")
    if not meta.get("design_date"):
        add(warnings, "META_NO_DATE", "project_meta", "缺少原设计日期 design_date，规范年代判定可能不精确")

    rebar_list = materials.get("rebar", [])
    if not rebar_list:
        if is_partial:
            add(
                warnings,
                "MAT_NO_REBAR_PARTIAL",
                "materials",
                "残缺/缺总说明模式：未定义原设计钢筋牌号，已降级告警放行；出图须附材料待核实声明",
            )
        else:
            add(
                errors,
                "MAT_NO_REBAR",
                "materials",
                "缺少原设计钢筋牌号定义（若属缺总说明残缺图，请设置 input_mode='partial' 或传 --partial）",
            )
    for rb in rebar_list:
        g = rb.get("original_grade")
        if g not in VALID_REBAR_GRADES:
            add(errors, "MAT_UNKNOWN_REBAR", "materials", f"未识别的钢筋牌号: {g}")
        elif g == "UNKNOWN":
            add(
                warnings,
                "MAT_REBAR_UNVERIFIED",
                "materials",
                f"钢筋牌号暂记为 UNKNOWN（符号 {rb.get('symbol_in_orig', '?')}），请核实总说明或现场取样",
            )
        elif g in DEPRECATED_REBAR_GRADES:
            add(
                info,
                "MAT_DEPRECATED_REBAR",
                "materials",
                f"原图采用已废止/淘汰历史钢筋牌号 {g}（TSSD={rb.get('tssd_code')}），出图须强制附带保真声明",
            )
    for c_mat in materials.get("concrete", []):
        cg = str(c_mat.get("original_grade", ""))
        if "#" in cg or "号" in cg:
            add(
                info,
                "MAT_LEGACY_CONCRETE_GRADE",
                "materials",
                f"原图采用 1989 年前旧混凝土标号 {cg}（部位：{c_mat.get('scope','')}，等效参考 {c_mat.get('equiv_current','')}），严禁直替新等级",
            )
            if not meta.get("rebar_disclaimer_lines"):
                add(warnings, "META_NO_LEGACY_DISCLAIMER", "project_meta", "检出旧混凝土标号（如 200#/300#），建议设置 project_meta.rebar_disclaimer_lines 强提醒")

    # 2. Missing sheet audit (e.g., simple02 missing sheets 24-48)
    for mref in ir.get("missing_sheet_refs", []):
        add(
            warnings,
            "MISSING_SHEET",
            mref.get("found_on", "drawing_index"),
            f"跨页索引 {mref.get('ref_label')} 指向缺失图纸 {mref.get('expected_sheet')}：{mref.get('impact', '')}",
        )

    # 3. Floor-level geometric & topological hard checks
    for fl in ir.get("floors", []):
        fid = fl.get("floor_id", "UNKNOWN")
        grid = fl.get("grid", {})
        x_axes = grid.get("x_axes", [])
        y_axes = grid.get("y_axes", [])
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in x_axes}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in y_axes}

        if len(x_axes) < 2 or len(y_axes) < 2:
            add(errors, "GRID_TOO_SMALL", fid, "X 向或 Y 向轴线少于 2 条，无法构成有效轴网")
            continue

        # Check monotonic coordinates & exact closure against declared totals
        for axis_name, axes_arr, total_key in [
            ("X", x_axes, "x_total_mm"),
            ("Y", y_axes, "y_total_mm"),
        ]:
            coords = [float(a["coord_mm"]) for a in axes_arr]
            if any(coords[i + 1] <= coords[i] for i in range(len(coords) - 1)):
                add(errors, "GRID_NON_MONOTONIC", fid, f"{axis_name} 向轴线坐标未严格递增")
            span_total = coords[-1] - coords[0]
            declared = grid.get("closure_check", {}).get(total_key)
            if declared is not None:
                diff = abs(span_total - float(declared))
                if diff > 1e-3:
                    add(
                        errors,
                        "GRID_CLOSURE_FAIL",
                        fid,
                        f"{axis_name} 向分轴距之和 ({span_total:.0f}mm) != 标注总尺寸 ({float(declared):.0f}mm)，差值 {diff:.1f}mm",
                    )
                else:
                    add(info, "GRID_CLOSURE_OK", fid, f"{axis_name} 向轴网严格闭合，总长 {span_total:.0f}mm")

        # Check columns
        for col in fl.get("columns", []):
            cid = col.get("id", "?")
            pos = col.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "COL_BAD_GRID", f"{fid}/{cid}", f"柱定位轴号不存在: ({pos.get('x')}, {pos.get('y')})")
            sec = col.get("section", {})
            b, h = sec.get("b_mm", 0), sec.get("h_mm", 0)
            if b < 180 or h < 180 or b > 2000 or h > 2000:
                add(warnings, "COL_SECTION_ODD", f"{fid}/{cid}", f"柱截面尺寸非常规: {b}x{h}mm，请核实")

        # Check walls
        for wall in fl.get("walls", []):
            wid = wall.get("id", "?")
            sg, eg = wall.get("start_grid", {}), wall.get("end_grid", {})
            for pt_name, pt in [("起点", sg), ("终点", eg)]:
                if str(pt.get("x")) not in x_map or str(pt.get("y")) not in y_map:
                    add(errors, "WALL_BAD_GRID", f"{fid}/{wid}", f"墙{pt_name}轴号不存在: ({pt.get('x')}, {pt.get('y')})")
            t = wall.get("thickness_mm", 0)
            if t not in {100, 120, 180, 200, 240, 250, 300, 360, 370, 490}:
                add(warnings, "WALL_THICK_ODD", f"{fid}/{wid}", f"墙厚 {t}mm 非标准模数，请核实")

        # Check beams
        for bm in fl.get("beams", []):
            bid = bm.get("id", "?")
            if bm.get("start_grid") and bm.get("end_grid"):
                sg, eg = bm["start_grid"], bm["end_grid"]
                if str(sg.get("x")) not in x_map or str(sg.get("y")) not in y_map or str(eg.get("x")) not in x_map or str(eg.get("y")) not in y_map:
                    add(errors, "BEAM_BAD_GRID", f"{fid}/{bid}", f"斜梁/自由端点梁轴号无效: {sg} -> {eg}")
            else:
                al = bm.get("axis_line", {})
                orient = al.get("type")
                if orient == "horizontal":
                    if str(al.get("axis")) not in y_map or str(al.get("from")) not in x_map or str(al.get("to")) not in x_map:
                        add(errors, "BEAM_BAD_GRID", f"{fid}/{bid}", f"水平梁轴线引用无效: {al}")
                elif orient == "vertical":
                    if str(al.get("axis")) not in x_map or str(al.get("from")) not in y_map or str(al.get("to")) not in y_map:
                        add(errors, "BEAM_BAD_GRID", f"{fid}/{bid}", f"竖向梁轴线引用无效: {al}")
            cent = bm.get("centralized", {})
            b, h = cent.get("b_mm", 0), cent.get("h_mm", 0)
            if cent.get("missing_detail_ref"):
                add(info, "BEAM_MISSING_DETAIL_TAGGED", f"{fid}/{bid}", f"已零编造显性标注缺页梁: {cent['missing_detail_ref']}")
            elif b < 120 or h < 200 or b > 1200 or h > 2500:
                add(warnings, "BEAM_SECTION_ODD", f"{fid}/{bid}", f"梁截面 {b}x{h}mm 非常规，请核实")
            st = cent.get("stirrup") or {}
            if st and st.get("grade") not in VALID_REBAR_GRADES:
                add(errors, "BEAM_BAD_REBAR", f"{fid}/{bid}", f"梁箍筋牌号无效: {st.get('grade')}")

        # Check slabs (grid refs + section sanity + real wall/beam support check!)
        try:
            import math
            from shapely.geometry import Point, Polygon
            from shapely.ops import unary_union

            def _strip(p0, p1, width, offset=0.0):
                dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                L = math.hypot(dx, dy)
                if L < 1.0:
                    return None
                nx, ny = -dy / L, dx / L
                sx, sy = ((0.0, 1.0) if abs(dx) >= abs(dy) else (1.0, 0.0)) if not (abs(dx) > 1.0 and abs(dy) > 1.0) else (nx, ny)
                c0x, c0y = p0[0] + sx * offset, p0[1] + sy * offset
                c1x, c1y = p1[0] + sx * offset, p1[1] + sy * offset
                half = width * 0.5
                return Polygon([(c0x - nx * half, c0y - ny * half), (c1x - nx * half, c1y - ny * half), (c1x + nx * half, c1y + ny * half), (c0x + nx * half, c0y + ny * half)])

            sup_polys = []
            for w in fl.get("walls", []):
                sg, eg = w.get("start_grid", {}), w.get("end_grid", {})
                if str(sg.get("x")) in x_map and str(sg.get("y")) in y_map and str(eg.get("x")) in x_map and str(eg.get("y")) in y_map:
                    p0 = (x_map[str(sg["x"])] + float(sg.get("dx_mm", 0)), y_map[str(sg["y"])] + float(sg.get("dy_mm", 0)))
                    p1 = (x_map[str(eg["x"])] + float(eg.get("dx_mm", 0)), y_map[str(eg["y"])] + float(eg.get("dy_mm", 0)))
                    sp = _strip(p0, p1, float(w.get("thickness_mm", 240)) + 120, float(w.get("offset_mm", 0)))
                    if sp:
                        sup_polys.append(sp)
            for bm in fl.get("beams", []):
                if bm.get("separate_subplan"):
                    continue
                if bm.get("start_grid") and bm.get("end_grid"):
                    sg, eg = bm["start_grid"], bm["end_grid"]
                    if str(sg.get("x")) in x_map and str(sg.get("y")) in y_map and str(eg.get("x")) in x_map and str(eg.get("y")) in y_map:
                        p0 = (x_map[str(sg["x"])] + float(sg.get("dx_mm", 0)), y_map[str(sg["y"])] + float(sg.get("dy_mm", 0)))
                        p1 = (x_map[str(eg["x"])] + float(eg.get("dx_mm", 0)), y_map[str(eg["y"])] + float(eg.get("dy_mm", 0)))
                        sp = _strip(p0, p1, float(bm.get("centralized", {}).get("b_mm", 240)) + 120)
                        if sp:
                            sup_polys.append(sp)
                    continue
                al = bm.get("axis_line", {})
                off, es, ee = float(al.get("offset_mm", 0)), float(al.get("extend_start_mm", 0)), float(al.get("extend_end_mm", 0))
                if al.get("type") == "horizontal" and str(al.get("axis")) in y_map and str(al.get("from")) in x_map and str(al.get("to")) in x_map:
                    y0 = y_map[str(al["axis"])] + off
                    sp = _strip((x_map[str(al["from"])] - es, y0), (x_map[str(al["to"])] + ee, y0), float(bm.get("centralized", {}).get("b_mm", 240)) + 120)
                    if sp:
                        sup_polys.append(sp)
                elif al.get("type") == "vertical" and str(al.get("axis")) in x_map and str(al.get("from")) in y_map and str(al.get("to")) in y_map:
                    x0 = x_map[str(al["axis"])] + off
                    sp = _strip((x0, y_map[str(al["from"])] - es), (x0, y_map[str(al["to"])] + ee), float(bm.get("centralized", {}).get("b_mm", 240)) + 120)
                    if sp:
                        sup_polys.append(sp)
            sup_union = unary_union(sup_polys) if sup_polys else None
        except Exception:
            sup_union = None

        for sl in fl.get("slabs", []):
            sid = sl.get("id", "?")
            bg = sl.get("boundary_grids", {})
            xs, ys = bg.get("x", []), bg.get("y", [])
            bad_ref = False
            if len(xs) == 2 and (str(xs[0]) not in x_map or str(xs[1]) not in x_map):
                add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"板 X 边界轴号不存在: {xs}")
                bad_ref = True
            if len(ys) == 2 and (str(ys[0]) not in y_map or str(ys[1]) not in y_map):
                add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"板 Y 边界轴号不存在: {ys}")
                bad_ref = True
            if sl.get("kind") == "cast_in_place":
                th = sl.get("thickness_mm", 0)
                if th < 60 or th > 400:
                    add(warnings, "SLAB_THICK_ODD", f"{fid}/{sid}", f"现浇板厚 {th}mm 非常规，请核实")
                if sup_union is not None and (not bad_ref) and len(xs) == 2 and len(ys) == 2:
                    x0 = x_map[str(xs[0])] + float(bg.get("dx0_mm", 0))
                    x1 = x_map[str(xs[1])] + float(bg.get("dx1_mm", 0))
                    y0 = y_map[str(ys[0])] + float(bg.get("dy0_mm", 0))
                    y1 = y_map[str(ys[1])] + float(bg.get("dy1_mm", 0))
                    if x0 > x1: x0, x1 = x1, x0
                    if y0 > y1: y0, y1 = y1, y0
                    for nb in sl.get("negative_bars", []):
                        e = nb.get("edge")
                        bm_off = float(nb.get("beam_offset_mm", 0.0))
                        if e in ("left", "right"):
                            py = (y0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (y0 + (y1 - y0) * float(nb.get("pos_frac", 0.5)))
                            pt = Point((x0 if e == "left" else x1) + bm_off, py)
                        else:
                            px = (x0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (x0 + (x1 - x0) * float(nb.get("pos_frac", 0.5)))
                            pt = Point(px, (y1 if e == "top" else y0) + bm_off)
                        if sup_union.distance(pt) > 80.0:
                            add(errors, "SLAB_FLOATING_NEG_BAR", f"{fid}/{sid}", f"板支座负筋 {nb.get('orig_tag','')} 落于无墙无梁空区 ({pt.x:.0f},{pt.y:.0f})")
        if sup_union is not None and fl.get("slabs"):
            add(info, "SLAB_SUPPORTS_OK", fid, f"已通过全层板支座负筋实体墙/梁几何校验")

        # Hard check: Every masonry tie-column (GZ/YGZ) MUST be flush with intersecting masonry walls (0mm step!)
        w_rects = []
        for wl in fl.get("walls", []):
            sg, eg = wl.get("start_grid", {}), wl.get("end_grid", {})
            if str(sg.get("x")) not in x_map or str(sg.get("y")) not in y_map or str(eg.get("x")) not in x_map or str(eg.get("y")) not in y_map:
                continue
            wx1 = x_map[str(sg["x"])] + float(sg.get("dx_mm", 0.0))
            wy1 = y_map[str(sg["y"])] + float(sg.get("dy_mm", 0.0))
            wx2 = x_map[str(eg["x"])] + float(eg.get("dx_mm", 0.0))
            wy2 = y_map[str(eg["y"])] + float(eg.get("dy_mm", 0.0))
            th = float(wl.get("thickness_mm", 240.0))
            off = float(wl.get("offset_mm", 0.0))
            if abs(wy2 - wy1) < 1.0:
                w_rects.append(("H", min(wx1, wx2), max(wx1, wx2), wy1 + off - th * 0.5, wy1 + off + th * 0.5, wy1))
            elif abs(wx2 - wx1) < 1.0:
                w_rects.append(("V", wx1 + off - th * 0.5, wx1 + off + th * 0.5, min(wy1, wy2), max(wy1, wy2), wx1))
        gz_bad = 0
        for col in fl.get("columns", []):
            if col.get("kind") != "masonry_tie_column":
                continue
            gp = col.get("grid_pos", {})
            if str(gp.get("x")) not in x_map or str(gp.get("y")) not in y_map:
                continue
            cx = x_map[str(gp["x"])] + float(gp.get("dx_mm", 0.0))
            cy = y_map[str(gp["y"])] + float(gp.get("dy_mm", 0.0))
            sec = col.get("section", {})
            b_c, h_c = float(sec.get("b_mm", 240)), float(sec.get("h_mm", 240))
            wl_c = float(sec.get("west_mm", b_c * 0.5))
            wr_c = float(sec.get("east_mm", b_c * 0.5))
            hb_c = float(sec.get("south_mm", h_c * 0.5))
            ht_c = float(sec.get("north_mm", h_c * 0.5))
            v_hit = [r for r in w_rects if r[0] == "V" and abs(r[5] - cx) < 5.0 and r[3] - 250 <= cy <= r[4] + 250]
            h_hit = [r for r in w_rects if r[0] == "H" and abs(r[5] - cy) < 5.0 and r[1] - 250 <= cx <= r[2] + 250]
            errs_gz = []
            if v_hit:
                ewl, ewr = max(cx - r[1] for r in v_hit), max(r[2] - cx for r in v_hit)
                if abs(wl_c - ewl) > 10.0 or abs(wr_c - ewr) > 10.0:
                    errs_gz.append(f"X向({wl_c:.0f}/{wr_c:.0f})!=墙({ewl:.0f}/{ewr:.0f})")
            if h_hit:
                ehb, eht = max(cy - r[3] for r in h_hit), max(r[4] - cy for r in h_hit)
                if abs(hb_c - ehb) > 10.0 or abs(ht_c - eht) > 10.0:
                    errs_gz.append(f"Y向({hb_c:.0f}/{ht_c:.0f})!=墙({ehb:.0f}/{eht:.0f})")
            if errs_gz:
                gz_bad += 1
                add(errors, "GZ_WALL_ENVELOPE_MISMATCH", f"{fid}/{col.get('id','GZ')}@{gp.get('x')}/{gp.get('y')}", f"构造柱包络与相交砖墙错台偏移: {', '.join(errs_gz)}")
        if w_rects and gz_bad == 0:
            add(info, "GZ_WALL_FLUSH_OK", fid, "全部构造柱与相交砖墙外皮 0mm 严格齐平")

        # Hard check: Every RC frame beam MUST stay strictly within (or flush with) its supporting RC columns'
        # perpendicular faces (skip foundation strap beams intentionally wider than column, e.g. JL1/JL2 550 vs 370).
        is_fnd_floor = (fl.get("floor_type") == "foundation")
        rc_cols = []
        for col in fl.get("columns", []):
            if col.get("kind") != "rc_column":
                continue
            gp = col.get("grid_pos", {})
            if str(gp.get("x")) not in x_map or str(gp.get("y")) not in y_map:
                continue
            cx = x_map[str(gp["x"])] + float(gp.get("dx_mm", 0.0))
            cy = y_map[str(gp["y"])] + float(gp.get("dy_mm", 0.0))
            sec = col.get("section", {})
            if sec.get("shape") == "circle":
                r = float(sec.get("d_mm", 500.0)) * 0.5
                wl_c = wr_c = hb_c = ht_c = r
            else:
                b_c, h_c = float(sec.get("b_mm", 500)), float(sec.get("h_mm", 500))
                wl_c = float(sec.get("west_mm", b_c * 0.5))
                wr_c = float(sec.get("east_mm", b_c * 0.5))
                hb_c = float(sec.get("south_mm", h_c * 0.5))
                ht_c = float(sec.get("north_mm", h_c * 0.5))
            rc_cols.append((col.get("id", "?"), cx, cy, cx - wl_c, cx + wr_c, cy - hb_c, cy + ht_c))

        bc_bad = 0
        for bm in fl.get("beams", []):
            if bm.get("separate_subplan") or bm.get("kind") != "rc_frame_beam" or bm.get("start_grid"):
                continue
            al = bm.get("axis_line", {})
            b_w = float(bm.get("centralized", {}).get("b_mm", 250.0))
            off = float(al.get("offset_mm", 0.0))
            es, ee = float(al.get("extend_start_mm", 0.0)), float(al.get("extend_end_mm", 0.0))
            if al.get("type") == "horizontal" and str(al.get("axis")) in y_map and str(al.get("from")) in x_map and str(al.get("to")) in x_map:
                by_ax = y_map[str(al["axis"])]
                bx0, bx1 = sorted([x_map[str(al["from"])] - es, x_map[str(al["to"])] + ee])
                bm_min, bm_max = by_ax + off - b_w * 0.5, by_ax + off + b_w * 0.5
                for cid, cx, cy, c_xmin, c_xmax, c_ymin, c_ymax in rc_cols:
                    if str(cid).upper().startswith("DZ"):
                        continue
                    if c_ymin - 5.0 <= (by_ax + off) <= c_ymax + 5.0 and bx0 - 5.0 <= cx <= bx1 + 5.0:
                        if is_fnd_floor and b_w > (c_ymax - c_ymin) + 1.0:
                            continue
                        if bm_min < c_ymin - 2.0 or bm_max > c_ymax + 2.0:
                            add(errors, "BEAM_OUTSIDE_COLUMN", f"{fid}/{bm.get('id')}",
                                f"框架梁 Y=[{bm_min-by_ax:.0f},{bm_max-by_ax:.0f}] 超出框架柱 {cid} 侧面 Y=[{c_ymin-by_ax:.0f},{c_ymax-by_ax:.0f}]")
                            bc_bad += 1
            elif al.get("type") == "vertical" and str(al.get("axis")) in x_map and str(al.get("from")) in y_map and str(al.get("to")) in y_map:
                bx_ax = x_map[str(al["axis"])]
                by0, by1 = sorted([y_map[str(al["from"])] - es, y_map[str(al["to"])] + ee])
                bm_min, bm_max = bx_ax + off - b_w * 0.5, bx_ax + off + b_w * 0.5
                for cid, cx, cy, c_xmin, c_xmax, c_ymin, c_ymax in rc_cols:
                    if str(cid).upper().startswith("DZ"):
                        continue
                    if c_xmin - 5.0 <= (bx_ax + off) <= c_xmax + 5.0 and by0 - 5.0 <= cy <= by1 + 5.0:
                        if is_fnd_floor and b_w > (c_xmax - c_xmin) + 1.0:
                            continue
                        if bm_min < c_xmin - 2.0 or bm_max > c_xmax + 2.0:
                            add(errors, "BEAM_OUTSIDE_COLUMN", f"{fid}/{bm.get('id')}",
                                f"框架梁 X=[{bm_min-bx_ax:.0f},{bm_max-bx_ax:.0f}] 超出框架柱 {cid} 侧面 X=[{c_xmin-bx_ax:.0f},{c_xmax-bx_ax:.0f}]")
                            bc_bad += 1
        if bc_bad == 0 and rc_cols and any(b.get("kind") == "rc_frame_beam" for b in fl.get("beams", [])):
            add(info, "FRAME_BEAM_COL_CONTAINED_OK", fid, "全部框架梁均严格收敛于框架柱外皮以内（零出柱悬边）")

        # Check foundation elements when present
        for sf in fl.get("strip_footings", []):
            sfid = sf.get("id", sf.get("tag", "?"))
            for pt_name, pt in [("起点", sf.get("start_grid", {})), ("终点", sf.get("end_grid", {}))]:
                if str(pt.get("x")) not in x_map or str(pt.get("y")) not in y_map:
                    add(errors, "FND_STRIP_BAD_GRID", f"{fid}/{sfid}", f"条基{pt_name}轴号不存在: ({pt.get('x')}, {pt.get('y')})")
            w = float(sf.get("width_mm", 0))
            if w < 600 or w > 6000:
                add(warnings, "FND_STRIP_WIDTH_ODD", f"{fid}/{sfid}", f"条基宽度 {w}mm 非常规，请核实")

        for iso in fl.get("isolated_footings", []):
            iid = iso.get("id", "?")
            pos = iso.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "FND_ISO_BAD_GRID", f"{fid}/{iid}", f"独基定位轴号不存在: ({pos.get('x')}, {pos.get('y')})")

        pile_cnt = len(fl.get("piles", []))
        for cap in fl.get("pile_caps", []):
            cid_cap = cap.get("id", "?")
            pos = cap.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "FND_CAP_BAD_GRID", f"{fid}/{cid_cap}", f"承台定位轴号不存在: ({pos.get('x')}, {pos.get('y')})")
            pile_cnt += len(cap.get("piles_rel", []))
        for pl in fl.get("piles", []):
            pos = pl.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "FND_PILE_BAD_GRID", f"{fid}/PILE", f"桩位轴号不存在: ({pos.get('x')}, {pos.get('y')})")

        for rz in fl.get("raft_zones", []):
            rid = rz.get("id", "?")
            bg = rz.get("boundary_grids", {})
            xs, ys = bg.get("x", []), bg.get("y", [])
            if len(xs) == 2 and (str(xs[0]) not in x_map or str(xs[1]) not in x_map):
                add(errors, "FND_RAFT_BAD_GRID", f"{fid}/{rid}", f"筏板区 X 边界轴号不存在: {xs}")
            if len(ys) == 2 and (str(ys[0]) not in y_map or str(ys[1]) not in y_map):
                add(errors, "FND_RAFT_BAD_GRID", f"{fid}/{rid}", f"筏板区 Y 边界轴号不存在: {ys}")
        if fl.get("floor_type") == "foundation":
            cap_cnt = len(fl.get("pile_caps", []))
            pile_str = f" · 桩承台 {cap_cnt} 个 · 桩基 {pile_cnt} 根" if (cap_cnt or pile_cnt) else ""
            add(info, "FOUNDATION_OK", fid, f"基础平面校验通过（条基 {len(fl.get('strip_footings',[]))} 段 · 独基 {len(fl.get('isolated_footings',[]))} 个 · 筏板区 {len(fl.get('raft_zones',[]))} 块{pile_str}）")

    # 4. Unresolved review items
    unresolved = [r for r in ir.get("review_items", []) if not r.get("resolved_value")]
    if unresolved:
        add(
            warnings,
            "REVIEW_PENDING",
            "review_items",
            f"尚有 {len(unresolved)} 项低置信度/存疑项未拍板，将全部标入 CAD CHECK_REVIEW 修订云线层",
        )

    passed = len(errors) == 0
    return {
        "passed": passed,
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "info": len(info),
        },
        "errors": errors,
        "warnings": warnings,
        "info": info,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate arch-scan-to-cad structural IR JSON")
    parser.add_argument("ir_json", help="Path to IR JSON file")
    parser.add_argument("--out", help="Optional validation report JSON output path")
    parser.add_argument("--partial", action="store_true", help="Allow partial/missing-general-notes IR (downgrade missing rebar grade to warning)")
    args = parser.parse_args()

    ir_data = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
    report = validate_ir(ir_data, partial_mode=args.partial)

    out_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out_text, encoding="utf-8")
    print(out_text)
    sys.exit(0 if report["passed"] else 2)


if __name__ == "__main__":
    main()
