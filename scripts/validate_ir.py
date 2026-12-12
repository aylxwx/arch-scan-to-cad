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
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core.geom_engine import (
    OPENING_SLAB_KINDS,
    build_wings_map,
    resolve_oblique_pt,
    resolve_pt,
    resolve_slab_polygon,
)
from core.ir_normalizer import normalize_ir, scan_lazy_placeholders
from core.material_parser import DEPRECATED_REBAR_GRADES, RAW_UNICODE_REBAR_RE, VALID_REBAR_GRADES

ERROR_FIX_HINTS: dict[str, str] = {
    "META_NO_NAME": "在 project_meta.project_name 中填入工程名称字符串。",
    "META_BAD_TEXT_MODE": "将 project_meta.text_size_mode 改为 'adaptive' 或 'fixed'，fixed_text_height_mm 设为 1.0~6.0。",
    "MAT_NO_REBAR": "在 materials.rebar 中补充原图钢筋牌号（如 HPB235/HRB335/HRB400）；若确无总说明，改设 project_meta.input_mode='partial'。",
    "MAT_UNKNOWN_REBAR": "仅允许 HPB235/HRB335/HPB300/HRB400/HRB400E/HRB500/CRB_OLD/UNKNOWN。",
    "FLOOR_MISSING_META": "每个楼层对象必须包含非空字符串 floor_id 与 name。",
    "GRID_TOO_SMALL": "在 floor.grid.x_axes 与 y_axes 中至少提供 2 条轴线。",
    "GRID_DUPLICATE_LABEL": "floor.grid.x_axes / y_axes 中存在重复轴号，请去重或改用分数轴号如 '1/2'。",
    "GRID_BAD_LABEL_REF": "north_x_labels/south_x_labels/west_y_labels/east_y_labels 中引用了未定义的轴号。",
    "GRID_NON_MONOTONIC": "检查 x_axes/y_axes 的 coord_mm，确保严格从小到大递增。",
    "GRID_CLOSURE_FAIL": "核对原图各跨分轴距之和与总尺寸，修正 coord_mm 或 closure_check 使差值为 0mm。",
    "COL_BAD_GRID": "将 column.grid_pos 的 x/y 轴号修正为 floor.grid 中已定义的轴号。",
    "COL_BAD_SECTION": "检查柱截面必填字段：矩形柱需 b_mm/h_mm，圆柱需 diameter_mm (或 d_mm/b_mm)。",
    "WALL_BAD_GRID": "将 wall.start_grid/end_grid 的 x/y 轴号修正为 floor.grid 中已定义的轴号。",
    "BEAM_BAD_GRID": "将 beam.axis_line (type 必须为 horizontal/vertical) 或 start_grid/end_grid 的轴号修正为已定义轴号。",
    "BEAM_BAD_SECTION": "每根梁必须包含 centralized.b_mm (>0)；若含 stirrup，必须包含直径 d (>0)。",
    "BEAM_BAD_REBAR": "检查 beam.centralized.stirrup.grade，使用规范牌号（如 HPB235/HPB300/HRB400）。",
    "REBAR_RAW_UNICODE": "严禁在配筋字符串中直接写 Unicode 符号 'Φ'/'Ø'！必须写明牌号格式如 'HPB235-8@150'、'HRB335-20'、'HRB400-25'。",
    "SLAB_BAD_GRID": "将 slab.boundary_grids.x / y（各须恰好 2 个已定义轴号）及 cross_slab_bars 轴号修正为 floor.grid 中已定义的轴号。",
    "SLAB_BAD_NEG_BAR": "板 negative_bars[] 每项须含合法 edge (left/right/top/bottom) 及 spec。",
    "SLAB_FLOATING_NEG_BAR": "该负筋支座落在无墙无梁空区：核对 edge（left/right/top/bottom）、pos_mm/pos_frac 或补绘漏掉的次梁。",
    "GZ_WALL_ENVELOPE_MISMATCH": "调整构造柱 section 的 west_mm/east_mm/south_mm/north_mm，使其与相交砖墙外皮 0mm 严格齐平。",
    "BEAM_OUTSIDE_COLUMN": "调整框架梁 axis_line.offset_mm（或检查框架柱偏心），使梁宽完全落在框架柱侧面以内。",
    "FND_STRIP_BAD_GRID": "检查 strip_footings[].start_grid / end_grid 轴号与必填 width_mm。",
    "FND_ISO_BAD_GRID": "检查 isolated_footings[].grid_pos 轴号与必填 id/bx_mm/by_mm。",
    "FND_CAP_BAD_GRID": "检查 pile_caps[].grid_pos 轴号与必填 id/bx_mm/by_mm。",
    "FND_PILE_BAD_GRID": "检查 piles[].grid_pos 轴号。",
    "FND_RAFT_BAD_GRID": "检查 raft_zones[].boundary_grids 轴号与必填 thickness_mm。",
    "STORY_HEIGHT_MISMATCH": "检查 story_table.stories 中相邻层 struct_elev_m 之差是否等于 story_height_m（允许 ±5mm 舍入误差）。",
    "DETAIL_BAD_SCALE": "在 details[] 中设置合法比例数字 scale（1~100，如 20 表示 1:20）。",
    "DETAIL_EMPTY_GEOM": "每个大样必须至少包含 section_polygons / lines / rebar_lines 之一。",
    "DETAIL_BAD_ITEM": "检查 details[] 内 lines/dims/rebar_callouts/rebar_dots/axis_bubbles/elevations/texts 的必填坐标与文本键。",
    "LAZY_PLACEHOLDER_DETECTED": "严禁使用 '...'、'同理'、'省略'、'其余同'、'TBD' 等偷懒省略写法！请逐一完整录入所有真实构件与配筋。",
    "SLAB_COVERAGE_LOW": "本层楼板（含现浇板/预制板/开洞/楼梯/扶梯）几何覆盖率偏低，疑似漏画部分跨格；请对照报错列出的缺失轴网跨格逐格补全。",
    "ORPHAN_COLUMN_NO_BEAM": "检出多根框架柱无任何相连梁或承重墙，疑似漏画梁网格；请对照报错柱号补全相连主次梁。",
    "BEAM_MISSING_REBAR": "存在未标缺页（missing_detail_ref）但完全缺少箍筋与纵筋的梁；请补齐原图实配钢筋，看不清处记为 UNKNOWN 并向用户确认。",
    "SLAB_MISSING_REBAR": "存在既无 bottom_x/bottom_y 又无全层 default_bottom_rebar 的现浇板；请补齐原图板底配筋。",
    "FLOOR_EMPTY_ELEMENTS": "sheet_modes 声明了出图类型（column/beam/slab），但对应构件列表为空；请补全该类构件或调整 sheet_modes。",
    "SLAB_EDGE_UNSUPPORTED": "存在未落在梁或承重墙上的现浇板支承边或预制板支承端（结构布置未交圈）；请补齐缺失梁/墙，若为真实悬挑边请显式声明 free_edges。",
    "SLAB_SLICED_BY_BEAM_OR_WALL": "检出内部梁或墙体直接贯穿楼板内部（疑似偷懒跨梁墙合并大板块）；请按内部梁/墙边界拆分为独立子板块。",
    "SLAB_FULL_MISSING_NEG_BAR": "完整板图（slab_mode=full）模式下存在缺少上部支座负筋的支承边；请按相邻相同受力跨传抄对称负筋，或在次梁/墙支座补齐构造负筋（如 HPB235-8@200）。",
    "SLAB_OVERLAP_COLLISION": "两块非开洞楼板在平面空间严重重叠（如斜翼板侵入正交主楼）；请核对斜翼原点/边界或去除重复板块。",
}


def validate_ir(
    ir: dict,
    partial_mode: bool = False,
    strict_completeness: bool = False,
    auto_normalize: bool = False,
) -> dict:
    norm_log: list[str] = []
    if auto_normalize:
        ir, norm_log = normalize_ir(ir)
    errors: list[dict] = []
    warnings: list[dict] = []
    info: list[dict] = []
    completeness_metrics: list[dict] = []

    def add(bucket: list, code: str, scope: str, msg: str) -> None:
        item = {"code": code, "scope": scope, "message": msg}
        if code in ERROR_FIX_HINTS:
            item["fix_hint"] = ERROR_FIX_HINTS[code]
        bucket.append(item)

    def _check_rebar_str(val: str | None, scope_str: str) -> None:
        if not val:
            return
        s = str(val)
        if RAW_UNICODE_REBAR_RE.search(s):
            add(errors, "REBAR_RAW_UNICODE", scope_str, f"配筋字符串含裸 Unicode 符号（AutoCAD SHX 将乱码为 '?'）: {s}")

    # 0. Formal JSON Schema structural validation (activates jsonschema>=4.20 SSOT)
    schema_path = SCRIPT_DIR / "core" / "ir_schema.json"
    if schema_path.is_file():
        try:
            import jsonschema
            schema_obj = json.loads(schema_path.read_text(encoding="utf-8"))
            validator = jsonschema.Draft202012Validator(schema_obj)
            for verr in sorted(validator.iter_errors(ir), key=lambda e: list(e.path))[:25]:
                jpath = ".".join(str(p) for p in verr.path) or "root"
                add(errors, "SCHEMA_VIOLATION", jpath, f"IR 结构不符合正式 JSON Schema: {verr.message}")
        except ImportError:
            pass

    # 0b. Anti-laziness placeholder scan (ALWAYS hard error — zero ellipsis/omission tolerance!)
    for p_path, p_kind, p_snip in scan_lazy_placeholders(ir):
        add(errors, "LAZY_PLACEHOLDER_DETECTED", p_path, f"检测到疑似偷懒省略占位符 ({p_kind}): {p_snip}")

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
    ts_mode = meta.get("text_size_mode")
    if ts_mode is not None and str(ts_mode).lower() not in {"adaptive", "fixed"}:
        add(errors, "META_BAD_TEXT_MODE", "project_meta", f"不支持的 text_size_mode: {ts_mode}")
    f_th = meta.get("fixed_text_height_mm")
    if f_th is not None:
        try:
            f_th_v = float(f_th)
            if not (1.0 <= f_th_v <= 6.0):
                add(errors, "META_BAD_TEXT_MODE", "project_meta", f"fixed_text_height_mm={f_th_v} 超出合理纸面字高范围 [1.0, 6.0]mm")
        except (TypeError, ValueError):
            add(errors, "META_BAD_TEXT_MODE", "project_meta", f"fixed_text_height_mm 非法数值: {f_th}")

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
        fid = fl.get("floor_id") or "UNKNOWN"
        if not fl.get("floor_id") or not fl.get("name"):
            add(errors, "FLOOR_MISSING_META", str(fid), "楼层缺少必填字段 floor_id 或 name")
        _check_rebar_str(fl.get("default_bottom_rebar"), f"{fid}/default_bottom_rebar")
        grid = fl.get("grid", {})
        x_axes = grid.get("x_axes", [])
        y_axes = grid.get("y_axes", [])
        x_lbls_raw = [str(a["label"]) for a in x_axes if "label" in a]
        y_lbls_raw = [str(a["label"]) for a in y_axes if "label" in a]
        if len(x_lbls_raw) != len(set(x_lbls_raw)):
            add(errors, "GRID_DUPLICATE_LABEL", fid, f"X 向存在重复轴号: {x_lbls_raw}")
        if len(y_lbls_raw) != len(set(y_lbls_raw)):
            add(errors, "GRID_DUPLICATE_LABEL", fid, f"Y 向存在重复轴号: {y_lbls_raw}")
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in x_axes if "label" in a and "coord_mm" in a}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in y_axes if "label" in a and "coord_mm" in a}
        for key_lbl, cmap in (("north_x_labels", x_map), ("south_x_labels", x_map), ("west_y_labels", y_map), ("east_y_labels", y_map)):
            for rl in (grid.get(key_lbl) or []):
                if str(rl) not in cmap:
                    add(errors, "GRID_BAD_LABEL_REF", fid, f"grid.{key_lbl} 引用不存在的轴号: {rl}")

        if len(x_axes) < 2 or len(y_axes) < 2:
            add(errors, "GRID_TOO_SMALL", fid, "X 向或 Y 向轴线少于 2 条，无法构成有效轴网")
            continue

        # Build oblique wings map & validate wing closure / monotonicity
        wings_map = build_wings_map(grid, x_map, y_map)
        for wing in grid.get("oblique_wings") or []:
            wid_w = str(wing.get("id", "?"))
            u_ax = wing.get("u_axes") or []
            v_ax = wing.get("v_axes") or []
            if len(u_ax) < 2 or len(v_ax) < 2:
                add(errors, "GRID_TOO_SMALL", f"{fid}/{wid_w}", f"斜翼 {wid_w} U/V 向轴线少于 2 条")
                continue
            u_lbls = [str(a["label"]) for a in u_ax if "label" in a]
            v_lbls = [str(a["label"]) for a in v_ax if "label" in a]
            if len(u_lbls) != len(set(u_lbls)) or len(v_lbls) != len(set(v_lbls)):
                add(errors, "GRID_DUPLICATE_LABEL", f"{fid}/{wid_w}", f"斜翼 {wid_w} 存在重复轴号")
            for w_ax_name, w_arr, w_tot_k in [("U", u_ax, "u_total_mm"), ("V", v_ax, "v_total_mm")]:
                w_coords = [float(a["coord_mm"]) for a in w_arr]
                if any(w_coords[i + 1] <= w_coords[i] for i in range(len(w_coords) - 1)):
                    add(errors, "GRID_NON_MONOTONIC", f"{fid}/{wid_w}", f"斜翼 {wid_w} {w_ax_name} 向轴线未严格递增")
                w_span = w_coords[-1] - w_coords[0]
                w_decl = (wing.get("closure_check") or {}).get(w_tot_k)
                if w_decl is not None:
                    w_diff = abs(w_span - float(w_decl))
                    if w_diff > 1e-3:
                        add(errors, "GRID_CLOSURE_FAIL", f"{fid}/{wid_w}", f"斜翼 {wid_w} {w_ax_name} 向分轴距之和 ({w_span:.0f}mm) != 标注总尺寸 ({float(w_decl):.0f}mm)")
                    else:
                        add(info, "GRID_CLOSURE_OK", f"{fid}/{wid_w}", f"斜翼 {wid_w} {w_ax_name} 向轴网严格闭合，总长 {w_span:.0f}mm")

        def _pt_valid(pt_obj: dict | None) -> bool:
            if not isinstance(pt_obj, dict):
                return False
            if "wing" in pt_obj and pt_obj.get("wing") is not None:
                wm = wings_map.get(str(pt_obj["wing"]))
                return wm is not None and str(pt_obj.get("u")) in wm["u_map"] and str(pt_obj.get("v")) in wm["v_map"]
            return str(pt_obj.get("x")) in x_map and str(pt_obj.get("y")) in y_map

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
            if not _pt_valid(pos):
                add(errors, "COL_BAD_GRID", f"{fid}/{cid}", f"柱定位轴号不存在: {pos}")
            sec = col.get("section", {})
            if sec.get("shape") == "circle":
                diam = float(sec.get("diameter_mm", sec.get("d_mm", sec.get("b_mm", 0))))
                if diam <= 0:
                    add(errors, "COL_BAD_SECTION", f"{fid}/{cid}", "圆柱缺少有效直径 diameter_mm (或 d_mm/b_mm)")
                elif diam < 180 or diam > 2500:
                    add(warnings, "COL_SECTION_ODD", f"{fid}/{cid}", f"圆柱直径非常规: D={diam}mm，请核实")
            elif not sec.get("polygon_rel"):
                if sec.get("b_mm") is None or sec.get("h_mm") is None:
                    add(errors, "COL_BAD_SECTION", f"{fid}/{cid}", "矩形柱缺少必填截面字段 b_mm 或 h_mm")
                else:
                    b, h = float(sec.get("b_mm", 0)), float(sec.get("h_mm", 0))
                    if b < 180 or h < 180 or b > 2000 or h > 2000:
                        add(warnings, "COL_SECTION_ODD", f"{fid}/{cid}", f"柱截面尺寸非常规: {b}x{h}mm，请核实")
            _check_rebar_str(col.get("rebar_all"), f"{fid}/{cid}/rebar_all")
            cst = col.get("stirrup")
            if isinstance(cst, dict):
                if cst.get("grade") and cst.get("grade") not in VALID_REBAR_GRADES:
                    add(errors, "BEAM_BAD_REBAR", f"{fid}/{cid}/stirrup", f"柱箍筋牌号无效: {cst.get('grade')}")
            elif isinstance(cst, str):
                _check_rebar_str(cst, f"{fid}/{cid}/stirrup")

        # Check walls
        for wall in fl.get("walls", []):
            wid = wall.get("id", "?")
            sg, eg = wall.get("start_grid", {}), wall.get("end_grid", {})
            for pt_name, pt in [("起点", sg), ("终点", eg)]:
                if not _pt_valid(pt):
                    add(errors, "WALL_BAD_GRID", f"{fid}/{wid}", f"墙{pt_name}轴号不存在: {pt}")
            t = wall.get("thickness_mm", 0)
            if t not in {100, 120, 180, 200, 240, 250, 300, 360, 370, 490}:
                add(warnings, "WALL_THICK_ODD", f"{fid}/{wid}", f"墙厚 {t}mm 非标准模数，请核实")

        # Check beams
        for bm in fl.get("beams", []):
            bid = bm.get("id", "?")
            if bm.get("start_grid") and bm.get("end_grid"):
                sg, eg = bm["start_grid"], bm["end_grid"]
                if not _pt_valid(sg) or not _pt_valid(eg):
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
                elif not bm.get("separate_subplan"):
                    add(errors, "BEAM_BAD_GRID", f"{fid}/{bid}", f"梁 axis_line.type 非法或缺失: {orient}")
            cent = bm.get("centralized")
            if not isinstance(cent, dict) or cent.get("b_mm") is None:
                add(errors, "BEAM_BAD_SECTION", f"{fid}/{bid}", "梁缺少 centralized 或 centralized.b_mm")
                cent = cent if isinstance(cent, dict) else {}
            b, h = float(cent.get("b_mm", 0) or 0), float(cent.get("h_mm", 0) or 0)
            if cent.get("missing_detail_ref"):
                add(info, "BEAM_MISSING_DETAIL_TAGGED", f"{fid}/{bid}", f"已零编造显性标注缺页梁: {cent['missing_detail_ref']}")
            elif b < 120 or h < 200 or b > 1200 or h > 2500:
                add(warnings, "BEAM_SECTION_ODD", f"{fid}/{bid}", f"梁截面 {b}x{h}mm 非常规，请核实")
            st = cent.get("stirrup")
            if isinstance(st, dict) and st:
                if st.get("grade") not in VALID_REBAR_GRADES:
                    add(errors, "BEAM_BAD_REBAR", f"{fid}/{bid}", f"梁箍筋牌号无效: {st.get('grade')}")
                if st.get("d") is None and st.get("dia") is None:
                    add(errors, "BEAM_BAD_SECTION", f"{fid}/{bid}/stirrup", "梁箍筋对象缺少直径字段 d")
            elif isinstance(st, str) and st:
                _check_rebar_str(st, f"{fid}/{bid}/stirrup")
            for rkey in ("top_continuous", "bottom_continuous", "side_rebar"):
                _check_rebar_str(cent.get(rkey), f"{fid}/{bid}/{rkey}")
            for sp in (bm.get("spans") or bm.get("in_situ_spans") or []):
                for skey in ("left_support_top", "right_support_top", "mid_bottom", "cantilever_top", "mid_top", "stirrup_override", "side_rebar_override"):
                    _check_rebar_str(sp.get(skey), f"{fid}/{bid}/span/{skey}")
            for hg in bm.get("hangers", []):
                _check_rebar_str(hg.get("spec"), f"{fid}/{bid}/hanger")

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
                if _pt_valid(sg) and _pt_valid(eg):
                    p0 = resolve_pt(sg, x_map, y_map, wings_map=wings_map)
                    p1 = resolve_pt(eg, x_map, y_map, wings_map=wings_map)
                    sp = _strip(p0, p1, float(w.get("thickness_mm", 240)) + 120, float(w.get("offset_mm", 0)))
                    if sp:
                        sup_polys.append(sp)
            for bm in fl.get("beams", []):
                if bm.get("separate_subplan"):
                    continue
                if bm.get("start_grid") and bm.get("end_grid"):
                    sg, eg = bm["start_grid"], bm["end_grid"]
                    if _pt_valid(sg) and _pt_valid(eg):
                        p0 = resolve_pt(sg, x_map, y_map, wings_map=wings_map)
                        p1 = resolve_pt(eg, x_map, y_map, wings_map=wings_map)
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

        neg_bad = 0
        for sl in fl.get("slabs", []):
            sid = sl.get("id", "?")
            bg = sl.get("boundary_grids") or {}
            wb = sl.get("wing_boundary") or {}
            ppts = sl.get("polygon_pts")
            xs, ys = bg.get("x", []), bg.get("y", [])
            bad_ref = False
            is_wing_slab = False
            is_poly_slab = False
            if ppts:
                is_poly_slab = True
                if not isinstance(ppts, list) or len(ppts) < 3:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"多边形板 polygon_pts 至少需 3 个顶点: {ppts}")
                    bad_ref = True
                else:
                    for pv in ppts:
                        if isinstance(pv, dict) and not _pt_valid(pv):
                            add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"多边形板顶点轴号不存在: {pv}")
                            bad_ref = True
            elif wb:
                is_wing_slab = True
                wm = wings_map.get(str(wb.get("wing", "")))
                us, vs = wb.get("u", []), wb.get("v", [])
                if wm is None or len(us) != 2 or str(us[0]) not in wm["u_map"] or str(us[1]) not in wm["u_map"]:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"斜翼板 U 边界轴号缺失或不存在: {wb}")
                    bad_ref = True
                if wm is None or len(vs) != 2 or str(vs[0]) not in wm["v_map"] or str(vs[1]) not in wm["v_map"]:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"斜翼板 V 边界轴号缺失或不存在: {wb}")
                    bad_ref = True
            else:
                if len(xs) != 2 or str(xs[0]) not in x_map or str(xs[1]) not in x_map:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"板 X 边界轴号缺失或不存在: {xs}")
                    bad_ref = True
                if len(ys) != 2 or str(ys[0]) not in y_map or str(ys[1]) not in y_map:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/{sid}", f"板 Y 边界轴号缺失或不存在: {ys}")
                    bad_ref = True
            sl_kind = str(sl.get("kind") or "cast_in_place")
            if sl_kind == "cast_in_place":
                th = sl.get("thickness_mm", 0)
                if th < 60 or th > 400:
                    add(warnings, "SLAB_THICK_ODD", f"{fid}/{sid}", f"现浇板厚 {th}mm 非常规，请核实")
                br_obj = sl.get("bottom_rebar") or {}
                _check_rebar_str(sl.get("bottom_x") or (br_obj.get("x") if isinstance(br_obj, dict) else None), f"{fid}/{sid}/bottom_x")
                _check_rebar_str(sl.get("bottom_y") or (br_obj.get("y") if isinstance(br_obj, dict) else None), f"{fid}/{sid}/bottom_y")
                _check_rebar_str(sl.get("top_x"), f"{fid}/{sid}/top_x")
                _check_rebar_str(sl.get("top_y"), f"{fid}/{sid}/top_y")
                for nb in sl.get("negative_bars", []):
                    has_e = (nb.get("edge") in ("left", "right", "top", "bottom")) or (nb.get("edge_idx") is not None)
                    if (not has_e) or not nb.get("spec"):
                        add(errors, "SLAB_BAD_NEG_BAR", f"{fid}/{sid}/neg_bar", f"负筋缺少合法 edge 或 spec: {nb}")
                        neg_bad += 1
                    _check_rebar_str(nb.get("spec"), f"{fid}/{sid}/neg_bar")
                if sup_union is not None and (not bad_ref) and not is_poly_slab:
                    if is_wing_slab:
                        wm = wings_map[str(wb["wing"])]
                        u0 = wm["u_map"][str(wb["u"][0])] + float(wb.get("du0_mm", 0))
                        u1 = wm["u_map"][str(wb["u"][1])] + float(wb.get("du1_mm", 0))
                        v0 = wm["v_map"][str(wb["v"][0])] + float(wb.get("dv0_mm", 0))
                        v1 = wm["v_map"][str(wb["v"][1])] + float(wb.get("dv1_mm", 0))
                        if u0 > u1: u0, u1 = u1, u0
                        if v0 > v1: v0, v1 = v1, v0
                        for nb in sl.get("negative_bars", []):
                            e = nb.get("edge")
                            if e not in ("left", "right", "top", "bottom"):
                                continue
                            bm_off = float(nb.get("beam_offset_mm", 0.0))
                            if e in ("left", "right"):
                                pv = (v0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (v0 + (v1 - v0) * float(nb.get("pos_frac", 0.5)))
                                pu = (u0 if e == "left" else u1) + bm_off
                            else:
                                pu = (u0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (u0 + (u1 - u0) * float(nb.get("pos_frac", 0.5)))
                                pv = (v1 if e == "top" else v0) + bm_off
                            wx, wy = resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], pu, pv)
                            pt = Point(wx, wy)
                            if sup_union.distance(pt) > 80.0:
                                neg_bad += 1
                                add(errors, "SLAB_FLOATING_NEG_BAR", f"{fid}/{sid}", f"斜翼板支座负筋 {nb.get('orig_tag','')} 落于无墙无梁空区 ({pt.x:.0f},{pt.y:.0f})")
                    elif len(xs) == 2 and len(ys) == 2:
                        x0 = x_map[str(xs[0])] + float(bg.get("dx0_mm", 0))
                        x1 = x_map[str(xs[1])] + float(bg.get("dx1_mm", 0))
                        y0 = y_map[str(ys[0])] + float(bg.get("dy0_mm", 0))
                        y1 = y_map[str(ys[1])] + float(bg.get("dy1_mm", 0))
                        if x0 > x1: x0, x1 = x1, x0
                        if y0 > y1: y0, y1 = y1, y0
                        for nb in sl.get("negative_bars", []):
                            e = nb.get("edge")
                            if e not in ("left", "right", "top", "bottom"):
                                continue
                            bm_off = float(nb.get("beam_offset_mm", 0.0))
                            if e in ("left", "right"):
                                py = (y0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (y0 + (y1 - y0) * float(nb.get("pos_frac", 0.5)))
                                pt = Point((x0 if e == "left" else x1) + bm_off, py)
                            else:
                                px = (x0 + float(nb["pos_mm"])) if ("pos_mm" in nb) else (x0 + (x1 - x0) * float(nb.get("pos_frac", 0.5)))
                                pt = Point(px, (y1 if e == "top" else y0) + bm_off)
                            if sup_union.distance(pt) > 80.0:
                                neg_bad += 1
                                add(errors, "SLAB_FLOATING_NEG_BAR", f"{fid}/{sid}", f"板支座负筋 {nb.get('orig_tag','')} 落于无墙无梁空区 ({pt.x:.0f},{pt.y:.0f})")
        for cb in fl.get("cross_slab_bars", []):
            _check_rebar_str(cb.get("spec"), f"{fid}/cross_slab_bar")
            ori_c = cb.get("orientation", "horizontal")
            if ori_c == "horizontal":
                if str(cb.get("from_x")) not in x_map or str(cb.get("to_x")) not in x_map or str(cb.get("y_axis")) not in y_map:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/cross_slab_bar", f"水平跨板筋轴号不存在: {cb}")
            else:
                if str(cb.get("from_y")) not in y_map or str(cb.get("to_y")) not in y_map or str(cb.get("x_axis")) not in x_map:
                    add(errors, "SLAB_BAD_GRID", f"{fid}/cross_slab_bar", f"竖向跨板筋轴号不存在: {cb}")
        if sup_union is not None and fl.get("slabs") and neg_bad == 0:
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
        if w_rects and gz_bad == 0 and any(c.get("kind") == "masonry_tie_column" for c in fl.get("columns", [])):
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
                r = float(sec.get("diameter_mm", sec.get("d_mm", sec.get("b_mm", 500.0)))) * 0.5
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
        fnd_bad = 0
        for sf in fl.get("strip_footings", []):
            sfid = sf.get("id", sf.get("tag", "?"))
            for pt_name, pt in [("起点", sf.get("start_grid", {})), ("终点", sf.get("end_grid", {}))]:
                if not _pt_valid(pt):
                    add(errors, "FND_STRIP_BAD_GRID", f"{fid}/{sfid}", f"条基{pt_name}轴号不存在: {pt}")
                    fnd_bad += 1
            if sf.get("width_mm") is None:
                add(errors, "FND_STRIP_BAD_GRID", f"{fid}/{sfid}", "条基缺少必填字段 width_mm")
                fnd_bad += 1
            else:
                w = float(sf.get("width_mm", 0))
                if w < 600 or w > 6000:
                    add(warnings, "FND_STRIP_WIDTH_ODD", f"{fid}/{sfid}", f"条基宽度 {w}mm 非常规，请核实")
            for pln in (sf.get("pingfa_lines") or []):
                _check_rebar_str(pln, f"{fid}/{sfid}/pingfa")

        for iso in fl.get("isolated_footings", []):
            iid = iso.get("id", "?")
            pos = iso.get("grid_pos", {})
            if not _pt_valid(pos):
                add(errors, "FND_ISO_BAD_GRID", f"{fid}/{iid}", f"独基定位轴号不存在: {pos}")
                fnd_bad += 1
            if not iso.get("id") or iso.get("bx_mm") is None or iso.get("by_mm") is None:
                add(errors, "FND_ISO_BAD_GRID", f"{fid}/{iid}", "独基缺少必填字段 id / bx_mm / by_mm")
                fnd_bad += 1
            for pln in (iso.get("pingfa_lines") or []):
                _check_rebar_str(pln, f"{fid}/{iid}/pingfa")

        pile_cnt = len(fl.get("piles", []))
        for cap in fl.get("pile_caps", []):
            cid_cap = cap.get("id", "?")
            pos = cap.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "FND_CAP_BAD_GRID", f"{fid}/{cid_cap}", f"承台定位轴号不存在: ({pos.get('x')}, {pos.get('y')})")
                fnd_bad += 1
            if not cap.get("id") or (not cap.get("polygon_rel") and (cap.get("bx_mm") is None or cap.get("by_mm") is None)):
                add(errors, "FND_CAP_BAD_GRID", f"{fid}/{cid_cap}", "承台缺少必填字段 id 或 bx_mm/by_mm")
                fnd_bad += 1
            pile_cnt += len(cap.get("piles_rel", []))
        for pl in fl.get("piles", []):
            pos = pl.get("grid_pos", {})
            if str(pos.get("x")) not in x_map or str(pos.get("y")) not in y_map:
                add(errors, "FND_PILE_BAD_GRID", f"{fid}/PILE", f"桩位轴号不存在: ({pos.get('x')}, {pos.get('y')})")
                fnd_bad += 1

        for rz in fl.get("raft_zones", []):
            rid = rz.get("id", "?")
            bg = rz.get("boundary_grids", {})
            xs, ys = bg.get("x", []), bg.get("y", [])
            if len(xs) != 2 or str(xs[0]) not in x_map or str(xs[1]) not in x_map:
                add(errors, "FND_RAFT_BAD_GRID", f"{fid}/{rid}", f"筏板区 X 边界轴号缺失或不存在: {xs}")
                fnd_bad += 1
            if len(ys) != 2 or str(ys[0]) not in y_map or str(ys[1]) not in y_map:
                add(errors, "FND_RAFT_BAD_GRID", f"{fid}/{rid}", f"筏板区 Y 边界轴号缺失或不存在: {ys}")
                fnd_bad += 1
            _check_rebar_str(rz.get("rebar_note"), f"{fid}/{rid}/rebar_note")
        if fl.get("floor_type") == "foundation" and fnd_bad == 0:
            cap_cnt = len(fl.get("pile_caps", []))
            pile_str = f" · 桩承台 {cap_cnt} 个 · 桩基 {pile_cnt} 根" if (cap_cnt or pile_cnt) else ""
            add(info, "FOUNDATION_OK", fid, f"基础平面校验通过（条基 {len(fl.get('strip_footings',[]))} 段 · 独基 {len(fl.get('isolated_footings',[]))} 个 · 筏板区 {len(fl.get('raft_zones',[]))} 块{pile_str}）")

    # 4. Story Height & Concrete Grade Table mathematical closure check (when present)
    story_tbl = ir.get("story_table")
    if story_tbl and story_tbl.get("stories"):
        st_rows = list(story_tbl["stories"])
        if all(s.get("struct_elev_m") is not None for s in st_rows):
            st_rows = sorted(st_rows, key=lambda s: float(s["struct_elev_m"]))
        st_bad = 0
        for idx in range(len(st_rows) - 1):
            cur_s, nxt_s = st_rows[idx], st_rows[idx + 1]
            e0, e1 = cur_s.get("struct_elev_m"), nxt_s.get("struct_elev_m")
            sh = cur_s.get("story_height_m")
            if e0 is not None and e1 is not None and sh not in (None, "", "-"):
                try:
                    diff = float(e1) - float(e0)
                    sh_f = float(sh)
                    if abs(diff - sh_f) > 0.005:
                        add(
                            errors,
                            "STORY_HEIGHT_MISMATCH",
                            f"story_table/{cur_s.get('story', idx)}",
                            f"层号 {cur_s.get('story')} 结构标高差 ({e1:.3f} - {e0:.3f} = {diff:.3f}m) 与标注层高 {sh_f:.3f}m 不闭合！",
                        )
                        st_bad += 1
                except (TypeError, ValueError):
                    pass
        if st_bad == 0:
            e_min = st_rows[0].get("struct_elev_m")
            e_max = st_rows[-1].get("struct_elev_m")
            add(
                info,
                "STORY_TABLE_OK",
                "story_table",
                f"结构层高及混凝土强度等级表数学闭合校验通过（共 {len(st_rows)} 层，结构标高 {e_min}m ~ {e_max}m）",
            )

    # 4b. Structural Node Details validation (details[])
    details_list = ir.get("details") or []
    if details_list:
        det_bad = 0
        for idx_d, det in enumerate(details_list):
            did = str(det.get("detail_id") or det.get("title") or f"D{idx_d + 1}")
            try:
                sc_d = float(det.get("scale", 20.0))
                if not (1.0 <= sc_d <= 100.0):
                    add(errors, "DETAIL_BAD_SCALE", f"details/{did}", f"大样比例 1:{sc_d} 超出合理范围 [1, 100]")
                    det_bad += 1
            except (TypeError, ValueError):
                add(errors, "DETAIL_BAD_SCALE", f"details/{did}", f"大样比例非法: {det.get('scale')}")
                det_bad += 1
            if not (det.get("section_polygons") or det.get("lines") or det.get("rebar_lines")):
                add(errors, "DETAIL_EMPTY_GEOM", f"details/{did}", "大样缺少几何图元（section_polygons / lines / rebar_lines 均为空）")
                det_bad += 1
            err_before = len(errors)
            _check_rebar_str(det.get("title"), f"details/{did}/title")
            _check_rebar_str(det.get("subtitle"), f"details/{did}/subtitle")
            for ln in det.get("lines", []) + det.get("break_lines", []):
                if "p0" not in ln or "p1" not in ln:
                    add(errors, "DETAIL_BAD_ITEM", f"details/{did}/lines", f"大样线段缺少 p0/p1: {ln}")
            for dm in det.get("dims", []):
                if "p1" not in dm or "p2" not in dm:
                    add(errors, "DETAIL_BAD_ITEM", f"details/{did}/dims", f"大样尺寸缺少 p1/p2: {dm}")
            for rd in det.get("rebar_dots", []):
                if "x" not in rd or "y" not in rd:
                    add(errors, "DETAIL_BAD_ITEM", f"details/{did}/rebar_dots", f"大样纵筋点缺少 x/y: {rd}")
            for rc in det.get("rebar_callouts", []):
                if "elbow" not in rc or ("target" not in rc and not rc.get("targets")) or "text" not in rc:
                    add(errors, "DETAIL_BAD_ITEM", f"details/{did}/callout", f"大样钢筋引出标注缺少 elbow/target(s)/text: {rc}")
                _check_rebar_str(rc.get("text"), f"details/{did}/callout")
            for tx in det.get("texts", []):
                if "pt" not in tx or "text" not in tx:
                    add(errors, "DETAIL_BAD_ITEM", f"details/{did}/text", f"大样文字缺少 pt/text: {tx}")
                _check_rebar_str(tx.get("text"), f"details/{did}/text")
            if len(errors) > err_before:
                det_bad += 1
        if det_bad == 0:
            add(info, "DETAILS_OK", "details", f"结构节点大样校验通过（共 {len(details_list)} 个详图）")

    # 5. Unresolved review items
    unresolved = [r for r in ir.get("review_items", []) if not r.get("resolved_value")]
    if unresolved:
        add(
            warnings,
            "REVIEW_PENDING",
            "review_items",
            f"尚有 {len(unresolved)} 项低置信度/存疑项未拍板，将全部标入 CAD CHECK_REVIEW 修订云线层",
        )

    # 5b. Anti-Laziness Global Completeness Gates (warnings by default; hard errors under --strict-completeness)
    comp_bucket = errors if strict_completeness else warnings
    try:
        from shapely.geometry import LineString as _LS, MultiPoint as _MP, Point as _Pt, Polygon as _Poly, box as _sbox
        from shapely.ops import polygonize as _polyz, unary_union as _uu

        for fl in ir.get("floors", []):
            fid = str(fl.get("floor_id") or "UNKNOWN")
            ftype = str(fl.get("floor_type", "standard")).lower()
            if ftype == "foundation":
                continue
            grid = fl.get("grid") or {}
            x_axes = grid.get("x_axes") or []
            y_axes = grid.get("y_axes") or []
            if len(x_axes) < 2 or len(y_axes) < 2:
                continue
            x_map = {str(a["label"]): float(a["coord_mm"]) for a in x_axes if "label" in a and "coord_mm" in a}
            y_map = {str(a["label"]): float(a["coord_mm"]) for a in y_axes if "label" in a and "coord_mm" in a}
            w_map = build_wings_map(grid, x_map, y_map)
            modes = [str(m).lower() for m in (fl.get("sheet_modes") or [])]
            cols = fl.get("columns") or []
            walls = fl.get("walls") or []
            beams = fl.get("beams") or []
            slabs = fl.get("slabs") or []

            # Empty element list vs declared sheet_modes
            if "beam" in modes and not beams and not walls:
                add(comp_bucket, "FLOOR_EMPTY_ELEMENTS", fid, "sheet_modes 包含 'beam'，但本层 beams 为空")
            if "slab" in modes and not slabs:
                add(comp_bucket, "FLOOR_EMPTY_ELEMENTS", fid, "sheet_modes 包含 'slab'，但本层 slabs 为空")
            if "column" in modes and not cols and not walls:
                add(comp_bucket, "FLOOR_EMPTY_ELEMENTS", fid, "sheet_modes 包含 'column'，但本层 columns 为空")

            # Beam rebar completeness
            if not is_partial:
                no_rb_beams = []
                for bm in beams:
                    bk = str(bm.get("kind", "")).lower()
                    if bk in ("virtual_beam", "lintel"):
                        continue
                    cent = bm.get("centralized") or {}
                    if cent.get("missing_detail_ref"):
                        continue
                    has_st = bool(cent.get("stirrup"))
                    has_long = bool(cent.get("top_continuous") or cent.get("bottom_continuous"))
                    has_sp = any(
                        sp.get("left_support_top") or sp.get("right_support_top") or sp.get("mid_bottom") or sp.get("cantilever_top")
                        for sp in (bm.get("spans") or bm.get("in_situ_spans") or [])
                    )
                    if not (has_st or has_long or has_sp):
                        no_rb_beams.append(str(bm.get("id", "?")))
                if no_rb_beams:
                    add(comp_bucket, "BEAM_MISSING_REBAR", fid, f"有 {len(no_rb_beams)} 根梁既无箍筋又无纵筋且未标缺页: {', '.join(no_rb_beams[:12])}")

                # Slab rebar completeness
                has_fl_def_rb = bool(fl.get("default_bottom_rebar"))
                no_rb_slabs = []
                for idx_s, sl in enumerate(slabs):
                    sk = str(sl.get("kind", "cast_in_place")).lower()
                    if sk != "cast_in_place":
                        continue
                    br = sl.get("bottom_rebar") or {}
                    has_b = bool(sl.get("bottom_x") or sl.get("bottom_y") or br.get("x") or br.get("y") or has_fl_def_rb)
                    if not has_b:
                        no_rb_slabs.append(str(sl.get("id") or sl.get("tag_name") or f"SLAB_{idx_s + 1}"))
                if no_rb_slabs:
                    add(comp_bucket, "SLAB_MISSING_REBAR", fid, f"有 {len(no_rb_slabs)} 块现浇板缺少板底配筋且无全层默认底筋: {', '.join(no_rb_slabs[:12])}")

            # Collect beam + wall skeleton lines + strips for orphan column, slab coverage, closure & slicer checks
            skel_lines = []
            skel_named = []
            skel_pts = []
            comp_sup_polys = []
            for bm in beams:
                if bm.get("separate_subplan"):
                    continue
                bw = float((bm.get("centralized") or {}).get("b_mm", 240.0) or 240.0)
                if bm.get("start_grid") and bm.get("end_grid"):
                    try:
                        p0 = resolve_pt(bm["start_grid"], x_map, y_map, wings_map=w_map)
                        p1 = resolve_pt(bm["end_grid"], x_map, y_map, wings_map=w_map)
                        ls = _LS([p0, p1])
                        if ls.length >= 10.0:
                            skel_lines.append(ls)
                            skel_named.append((str(bm.get("id", "?")), ls))
                            skel_pts.extend([p0, p1])
                            comp_sup_polys.append(ls.buffer(bw * 0.5 + 80.0, cap_style=2))
                    except Exception:
                        pass
                elif bm.get("axis_line"):
                    al = bm["axis_line"]
                    try:
                        off = float(al.get("offset_mm", 0.0))
                        es = float(al.get("extend_start_mm", 0.0))
                        ee = float(al.get("extend_end_mm", 0.0))
                        if str(al.get("type")) == "horizontal":
                            yv = y_map[str(al["axis"])] + off
                            x_a, x_b = x_map[str(al["from"])], x_map[str(al["to"])]
                            if x_a <= x_b:
                                p0, p1 = (x_a - es, yv), (x_b + ee, yv)
                            else:
                                p0, p1 = (x_a + es, yv), (x_b - ee, yv)
                        else:
                            xv = x_map[str(al["axis"])] + off
                            y_a, y_b = y_map[str(al["from"])], y_map[str(al["to"])]
                            if y_a <= y_b:
                                p0, p1 = (xv, y_a - es), (xv, y_b + ee)
                            else:
                                p0, p1 = (xv, y_a + es), (xv, y_b - ee)
                        ls = _LS([p0, p1])
                        if ls.length >= 10.0:
                            skel_lines.append(ls)
                            skel_named.append((str(bm.get("id", "?")), ls))
                            skel_pts.extend([p0, p1])
                            comp_sup_polys.append(ls.buffer(bw * 0.5 + 80.0, cap_style=2))
                    except Exception:
                        pass
            for wl in walls:
                try:
                    p0 = resolve_pt(wl["start_grid"], x_map, y_map, wings_map=w_map)
                    p1 = resolve_pt(wl["end_grid"], x_map, y_map, wings_map=w_map)
                    wth = float(wl.get("thickness_mm", 240.0) or 240.0)
                    woff = float(wl.get("offset_mm", 0.0) or 0.0)
                    ls_raw = _LS([p0, p1])
                    if ls_raw.length >= 10.0:
                        if abs(woff) > 1e-3:
                            dxw, dyw = p1[0] - p0[0], p1[1] - p0[1]
                            Lw = (dxw * dxw + dyw * dyw) ** 0.5
                            nxw, nyw = -dyw / Lw, dxw / Lw
                            sxw, syw = ((0.0, 1.0) if abs(dxw) >= abs(dyw) else (1.0, 0.0)) if not (abs(dxw) > 1.0 and abs(dyw) > 1.0) else (nxw, nyw)
                            ls = _LS([(p0[0] + sxw * woff, p0[1] + syw * woff), (p1[0] + sxw * woff, p1[1] + syw * woff)])
                        else:
                            ls = ls_raw
                        skel_lines.append(ls)
                        skel_named.append((str(wl.get("id", "?")), ls))
                        skel_pts.extend(list(ls.coords))
                        comp_sup_polys.append(ls.buffer(wth * 0.5 + 80.0, cap_style=2))
                except Exception:
                    pass
            sup_union_comp = _uu(comp_sup_polys) if comp_sup_polys else None

            # Orphan frame columns without any connected beam/wall
            orphan_cols: list[str] = []
            frame_cols = [
                c for c in cols
                if str(c.get("kind", "rc_column")).lower() in ("rc_column", "frame_column", "column")
            ]
            for c in cols:
                try:
                    skel_pts.append(resolve_pt(c["grid_pos"], x_map, y_map, wings_map=w_map))
                except Exception:
                    pass
            if ("beam" in modes or beams) and frame_cols and skel_lines:
                skel_u = _uu(skel_lines)
                missing_detail_polys = []
                for sl in slabs:
                    if str(sl.get("opening_style", "")).lower() == "missing_detail":
                        try:
                            mp = resolve_slab_polygon(sl, x_map, y_map, wings_map=w_map)
                            if mp is not None and not mp.is_empty:
                                missing_detail_polys.append(mp.buffer(200.0))
                        except Exception:
                            pass
                missing_detail_u = _uu(missing_detail_polys) if missing_detail_polys else None
                for c in frame_cols:
                    try:
                        cx, cy = resolve_pt(c["grid_pos"], x_map, y_map, wings_map=w_map)
                        cpt = _Pt(cx, cy)
                        if missing_detail_u is not None and missing_detail_u.contains(cpt):
                            continue
                        sec = c.get("section") or {}
                        reach = max(float(sec.get("b_mm") or sec.get("diameter_mm") or 500.0), float(sec.get("h_mm") or sec.get("diameter_mm") or 500.0)) * 0.75 + 300.0
                        if skel_u.distance(cpt) > reach:
                            orphan_cols.append(f"{c.get('id', '?')}@{c['grid_pos'].get('x') or c['grid_pos'].get('u')}/{c['grid_pos'].get('y') or c['grid_pos'].get('v')}")
                    except Exception:
                        pass
                if len(orphan_cols) >= 2 and (len(orphan_cols) / max(1, len(frame_cols))) > 0.10:
                    add(
                        comp_bucket,
                        "ORPHAN_COLUMN_NO_BEAM",
                        fid,
                        f"有 {len(orphan_cols)}/{len(frame_cols)} 根框架柱周围无相连梁/墙（疑似漏画梁网）: {', '.join(orphan_cols[:10])}",
                    )

            # Slab geometric coverage ratio + exact missing grid bays
            slab_cov_pct: float | None = None
            missing_bays: list[str] = []
            if ("slab" in modes or not modes) and slabs and not is_partial:
                slab_boxes = []
                for sl in slabs:
                    try:
                        spoly = resolve_slab_polygon(sl, x_map, y_map, wings_map=w_map)
                        if spoly is not None and not spoly.is_empty:
                            slab_boxes.append(spoly)
                    except Exception:
                        pass
                if slab_boxes:
                    slabs_u = _uu(slab_boxes)
                    # Prefer true closed beam/wall structural footprint (handles L-wings & roof penthouses cleanly!)
                    closed_rooms = [p for p in _polyz(_uu(skel_lines)) if p.area > 4e5] if skel_lines else []
                    if closed_rooms:
                        hull = _uu(closed_rooms)
                    elif len(skel_pts) >= 3:
                        hull = _MP(skel_pts).convex_hull
                    else:
                        xs_all, ys_all = list(x_map.values()), list(y_map.values())
                        hull = _sbox(min(xs_all), min(ys_all), max(xs_all), max(ys_all))
                    if hull.area > 1e5:
                        cov_ratio = min(1.0, slabs_u.intersection(hull).area / hull.area)
                        slab_cov_pct = round(cov_ratio * 100.0, 1)
                        if cov_ratio < 0.85:
                            xs_ord = sorted(((float(a["coord_mm"]), str(a["label"])) for a in x_axes))
                            ys_ord = sorted(((float(a["coord_mm"]), str(a["label"])) for a in y_axes))
                            for ix in range(len(xs_ord) - 1):
                                for iy in range(len(ys_ord) - 1):
                                    bx0, xl0 = xs_ord[ix]
                                    bx1, xl1 = xs_ord[ix + 1]
                                    by0, yl0 = ys_ord[iy]
                                    by1, yl1 = ys_ord[iy + 1]
                                    if (bx1 - bx0) < 400 or (by1 - by0) < 400:
                                        continue
                                    cell = _sbox(bx0, by0, bx1, by1)
                                    if hull.contains(cell.centroid) and (slabs_u.intersection(cell).area / cell.area) < 0.15:
                                        missing_bays.append(f"{xl0}~{xl1}/{yl0}~{yl1}")
                            bay_hint = f"；疑似漏录跨格: {', '.join(missing_bays[:12])}" if missing_bays else ""
                            add(
                                comp_bucket,
                                "SLAB_COVERAGE_LOW",
                                fid,
                                f"本层楼板（含开洞/扶梯/预制板）覆盖率为 {slab_cov_pct}% (<85%){bay_hint}",
                            )

            # Structural closure (unsupported edges), sliced mega-slabs, overlap collisions, and full neg bars
            unsup_edges: list[str] = []
            sliced_slabs: list[str] = []
            missing_neg_edges: list[str] = []
            overlap_collisions: list[str] = []

            if ("slab" in modes or not modes) and slabs:
                non_open_polys: list[tuple[str, _Poly]] = []
                slab_edges_by_id: dict[str, list[tuple[str, _LS]]] = {}
                all_top_bars: list[tuple[_LS, float, float, bool, str]] = []

                def _slab_edge_list(sl_obj: dict) -> list[tuple[str, _LS, bool]]:
                    """Return [(edge_name, LineString, is_free)] for rect, oblique wing, or polygon slab."""
                    sk_l = str(sl_obj.get("kind", "cast_in_place")).lower()
                    free_names = {str(e).lower() for e in (sl_obj.get("free_edges") or [])}
                    free_idxs = {int(i) for i in (sl_obj.get("free_edge_indices") or [])}
                    if sl_obj.get("polygon_pts"):
                        sp = resolve_slab_polygon(sl_obj, x_map, y_map, wings_map=w_map)
                        if sp is None or sp.is_empty:
                            return []
                        coords = list(sp.exterior.coords)[:-1]
                        out_edges: list[tuple[str, _LS, bool]] = []
                        n_c = len(coords)
                        for idx_e in range(n_c):
                            pa, pb = coords[idx_e], coords[(idx_e + 1) % n_c]
                            seg_e = _LS([pa, pb])
                            if seg_e.length >= 400.0:
                                out_edges.append((f"e{idx_e}", seg_e, idx_e in free_idxs))
                        return out_edges
                    wb = sl_obj.get("wing_boundary")
                    if wb and str(wb.get("wing")) in w_map:
                        wm = w_map[str(wb["wing"])]
                        u0 = wm["u_map"][str(wb["u"][0])] + float(wb.get("du0_mm", 0.0))
                        u1 = wm["u_map"][str(wb["u"][1])] + float(wb.get("du1_mm", 0.0))
                        v0 = wm["v_map"][str(wb["v"][0])] + float(wb.get("dv0_mm", 0.0))
                        v1 = wm["v_map"][str(wb["v"][1])] + float(wb.get("dv1_mm", 0.0))
                        if u0 > u1: u0, u1 = u1, u0
                        if v0 > v1: v0, v1 = v1, v0
                        p00 = resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], u0, v0)
                        p10 = resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], u1, v0)
                        p11 = resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], u1, v1)
                        p01 = resolve_oblique_pt(wm["origin_xy"], wm["angle_deg"], u0, v1)
                    else:
                        bg = sl_obj.get("boundary_grids") or {}
                        xs_b, ys_b = bg.get("x") or [], bg.get("y") or []
                        if len(xs_b) != 2 or len(ys_b) != 2 or str(xs_b[0]) not in x_map or str(xs_b[1]) not in x_map or str(ys_b[0]) not in y_map or str(ys_b[1]) not in y_map:
                            return []
                        sx0 = x_map[str(xs_b[0])] + float(bg.get("dx0_mm", 0.0))
                        sx1 = x_map[str(xs_b[1])] + float(bg.get("dx1_mm", 0.0))
                        sy0 = y_map[str(ys_b[0])] + float(bg.get("dy0_mm", 0.0))
                        sy1 = y_map[str(ys_b[1])] + float(bg.get("dy1_mm", 0.0))
                        if sx0 > sx1: sx0, sx1 = sx1, sx0
                        if sy0 > sy1: sy0, sy1 = sy1, sy0
                        p00, p10, p11, p01 = (sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)
                    raw_edges = [
                        ("left", _LS([p00, p01])),
                        ("right", _LS([p10, p11])),
                        ("bottom", _LS([p00, p10])),
                        ("top", _LS([p01, p11])),
                    ]
                    if sk_l == "precast_ykb":
                        sdir = str(sl_obj.get("span_dir", "x")).lower()
                        keep = {"left", "right"} if sdir == "x" else {"bottom", "top"}
                        return [(en, sg, False) for en, sg in raw_edges if en in keep]
                    return [(en, sg, en in free_names) for en, sg in raw_edges]

                for idx_s, sl in enumerate(slabs):
                    sid = str(sl.get("id") or f"SLAB_{idx_s + 1}")
                    sk = str(sl.get("kind", "cast_in_place")).lower()
                    spoly = None
                    try:
                        spoly = resolve_slab_polygon(sl, x_map, y_map, wings_map=w_map)
                    except Exception:
                        spoly = None
                    if sk in ("cast_in_place", "precast_ykb") and spoly is not None and not spoly.is_empty:
                        non_open_polys.append((sid, spoly))
                        if not is_partial and skel_named:
                            inner = spoly.buffer(-250.0)
                            if not inner.is_empty and inner.area > 1e4:
                                for b_id, c_ln in skel_named:
                                    if c_ln.intersection(inner).length > 500.0:
                                        sliced_slabs.append(f"{sid}<-{b_id}")

                    elist = _slab_edge_list(sl)
                    if not is_partial and sup_union_comp is not None and sk in ("cast_in_place", "precast_ykb"):
                        if not (sk == "cast_in_place" and sl.get("is_cantilever")):
                            ok_edges: list[tuple[str, _LS]] = []
                            for en, sg, is_free in elist:
                                if is_free or sg.length < 400.0:
                                    continue
                                misses = sum(1 for frac in (0.25, 0.50, 0.75) if sup_union_comp.distance(sg.interpolate(frac, normalized=True)) > 150.0)
                                if misses >= 2:
                                    tag_ykb = "(YKB)" if sk == "precast_ykb" else ""
                                    unsup_edges.append(f"{sid}:{en}{tag_ykb}")
                                else:
                                    ok_edges.append((en, sg))
                            if sk == "cast_in_place":
                                slab_edges_by_id[sid] = ok_edges

                    if sk == "cast_in_place" and spoly is not None and not spoly.is_empty:
                        rp_in = spoly.representative_point()
                        edge_map = {en: sg for en, sg, _ in elist}
                        for nb in (sl.get("negative_bars") or []):
                            nb_e = str(nb.get("edge", "")).lower()
                            eidx = nb.get("edge_idx")
                            sel_sg = None
                            if eidx is not None and f"e{int(eidx)}" in edge_map:
                                sel_sg = edge_map[f"e{int(eidx)}"]
                            elif nb_e in edge_map:
                                sel_sg = edge_map[nb_e]
                            elif sl.get("polygon_pts") and elist:
                                # Pick polygon edge closest to bbox side
                                bx0, by0, bx1, by1 = spoly.bounds
                                if nb_e == "left":
                                    sel_sg = min((sg for _, sg, _ in elist), key=lambda s: s.centroid.x - bx0)
                                elif nb_e == "right":
                                    sel_sg = min((sg for _, sg, _ in elist), key=lambda s: bx1 - s.centroid.x)
                                elif nb_e == "bottom":
                                    sel_sg = min((sg for _, sg, _ in elist), key=lambda s: s.centroid.y - by0)
                                elif nb_e == "top":
                                    sel_sg = min((sg for _, sg, _ in elist), key=lambda s: by1 - s.centroid.y)
                            if sel_sg is None or sel_sg.length < 10.0:
                                continue
                            c0, c1 = list(sel_sg.coords)[0], list(sel_sg.coords)[-1]
                            edx, edy = c1[0] - c0[0], c1[1] - c0[1]
                            eL = (edx * edx + edy * edy) ** 0.5
                            if eL < 1e-3:
                                continue
                            tx, ty = edx / eL, edy / eL
                            inx, iny = -ty, tx
                            anc = sel_sg.interpolate(float(nb.get("pos_frac", 0.5)), normalized=True)
                            if (rp_in.x - anc.x) * inx + (rp_in.y - anc.y) * iny < 0.0:
                                inx, iny = -inx, -iny
                            bm_off = float(nb.get("beam_offset_mm", 0.0))
                            ax, ay = anc.x - inx * bm_off, anc.y - iny * bm_off
                            is_int = str(nb.get("support_type", "interior")).lower() != "exterior"
                            l_span = max(350.0, float(nb.get("left_mm") or nb.get("len_mm") or 700.0))
                            r_span = max(350.0, float(nb.get("right_mm") or nb.get("len_mm") or 700.0))
                            p_a = (ax - inx * (l_span if is_int else 0.0), ay - iny * (l_span if is_int else 0.0))
                            p_b = (ax + inx * (r_span if is_int else l_span), ay + iny * (r_span if is_int else l_span))
                            all_top_bars.append((_LS([p_a, p_b]), inx, iny, is_int, sid))

                for cb in (fl.get("cross_slab_bars") or []):
                    ori_c = str(cb.get("orientation", "horizontal")).lower()
                    try:
                        if ori_c == "horizontal":
                            p_a = (x_map[str(cb["from_x"])] + float(cb.get("dx1_mm", 0.0)), y_map[str(cb["y_axis"])] + float(cb.get("dy_mm", 0.0)))
                            p_b = (x_map[str(cb["to_x"])] + float(cb.get("dx2_mm", 0.0)), y_map[str(cb["y_axis"])] + float(cb.get("dy_mm", 0.0)))
                            all_top_bars.append((_LS([p_a, p_b]), 1.0, 0.0, True, "__CROSS__"))
                        else:
                            p_a = (x_map[str(cb["x_axis"])] + float(cb.get("dx_mm", 0.0)), y_map[str(cb["from_y"])] + float(cb.get("dy1_mm", 0.0)))
                            p_b = (x_map[str(cb["x_axis"])] + float(cb.get("dx_mm", 0.0)), y_map[str(cb["to_y"])] + float(cb.get("dy2_mm", 0.0)))
                            all_top_bars.append((_LS([p_a, p_b]), 0.0, 1.0, True, "__CROSS__"))
                    except Exception:
                        pass

                for i_p in range(len(non_open_polys)):
                    sid_a, poly_a = non_open_polys[i_p]
                    for j_p in range(i_p + 1, len(non_open_polys)):
                        sid_b, poly_b = non_open_polys[j_p]
                        inter_a = poly_a.intersection(poly_b).area
                        if inter_a > 5e5:
                            overlap_collisions.append(f"{sid_a}<->{sid_b}({inter_a/1e6:.2f}m2)")

                is_full_slab_mode = str(meta.get("slab_mode", "")).lower() == "full"
                if is_full_slab_mode and not is_partial:
                    for sl in slabs:
                        if str(sl.get("kind", "cast_in_place")).lower() != "cast_in_place" or sl.get("is_cantilever"):
                            continue
                        sid = str(sl.get("id") or "?")
                        has_top_x = bool(sl.get("top_x") or sl.get("double_layer"))
                        has_top_y = bool(sl.get("top_y") or sl.get("double_layer"))
                        for en, sg in slab_edges_by_id.get(sid, []):
                            if en in ("left", "right") and has_top_x:
                                continue
                            if en in ("top", "bottom") and has_top_y:
                                continue
                            if sg.length < 400.0:
                                continue
                            c0, c1 = list(sg.coords)[0], list(sg.coords)[-1]
                            eL = sg.length
                            tx, ty = (c1[0] - c0[0]) / eL, (c1[1] - c0[1]) / eL
                            covered = False
                            for b_seg, bux, buy, b_int, b_own in all_top_bars:
                                if b_own != sid and not b_int:
                                    continue
                                if abs(tx * bux + ty * buy) < 0.35 and b_seg.distance(sg) <= 180.0:
                                    covered = True
                                    break
                            if not covered:
                                missing_neg_edges.append(f"{sid}:{en}")

                if overlap_collisions:
                    add(errors, "SLAB_OVERLAP_COLLISION", fid, f"检出 {len(overlap_collisions)} 处非开洞楼板严重重叠: {', '.join(overlap_collisions[:10])}")
                if not is_partial and sliced_slabs:
                    add(comp_bucket, "SLAB_SLICED_BY_BEAM_OR_WALL", fid, f"检出 {len(sliced_slabs)} 处内部梁/墙直接贯穿楼板（疑似跨梁墙合并大板块）: {', '.join(sliced_slabs[:12])}")
                if not is_partial and unsup_edges:
                    add(comp_bucket, "SLAB_EDGE_UNSUPPORTED", fid, f"检出 {len(unsup_edges)} 条板边未落在梁或承重墙上（结构布置未交圈）: {', '.join(unsup_edges[:12])}")
                if not is_partial and missing_neg_edges:
                    add(comp_bucket, "SLAB_FULL_MISSING_NEG_BAR", fid, f"完整板图下检出 {len(missing_neg_edges)} 条现浇板支承边缺少上部负筋: {', '.join(missing_neg_edges[:12])}")

            completeness_metrics.append({
                "floor_id": fid,
                "columns": len(cols),
                "walls": len(walls),
                "beams": len(beams),
                "slabs": len(slabs),
                "orphan_columns": len(orphan_cols),
                "slab_coverage_pct": slab_cov_pct,
                "unsup_edges": len(unsup_edges),
                "sliced_slabs": len(sliced_slabs),
                "missing_neg_edges": len(missing_neg_edges),
                "overlap_collisions": len(overlap_collisions),
                "missing_bays": missing_bays[:20],
            })
    except Exception:
        pass

    passed = len(errors) == 0
    out_rep = {
        "passed": passed,
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "info": len(info),
        },
        "errors": errors,
        "warnings": warnings,
        "info": info,
        "completeness": completeness_metrics,
    }
    if norm_log:
        out_rep["normalization_log"] = norm_log
    return out_rep


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate arch-scan-to-cad structural IR JSON")
    parser.add_argument("ir_json", help="Path to IR JSON file")
    parser.add_argument("--out", help="Optional validation report JSON output path")
    parser.add_argument("--partial", action="store_true", help="Allow partial/missing-general-notes IR (downgrade missing rebar grade to warning)")
    parser.add_argument("--strict-completeness", action="store_true", help="Promote anti-laziness completeness checks (slab coverage, orphan cols, missing rebar) to hard errors")
    parser.add_argument("--normalize", action="store_true", help="Auto-normalize harmless syntactic key aliases before validating")
    parser.add_argument("--check-modeling", action="store_true", help="Run P2 3D superstructure modeling readiness and alignment checks")
    args = parser.parse_args()

    ir_data = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
    report = validate_ir(
        ir_data,
        partial_mode=args.partial,
        strict_completeness=args.strict_completeness,
        auto_normalize=args.normalize,
    )

    if args.check_modeling:
        from model_core import diagnose_ir_for_modeling
        m_diag = diagnose_ir_for_modeling(ir_data)
        report["modeling_diagnostics"] = m_diag
        for fd in m_diag.get("findings", []):
            sev = fd.get("severity", "INFO")
            item = {"code": fd.get("code", "MODELING_CHECK"), "location": "modeling", "message": fd.get("message", "")}
            if sev == "ERROR":
                report["errors"].append(item)
            elif sev in ("DECISION_REQUIRED", "DRAWING_ISSUE", "APPROXIMATION_NOTICE"):
                report["warnings"].append(item)
            else:
                report["info"].append(item)
        report["summary"]["errors"] = len(report["errors"])
        report["summary"]["warnings"] = len(report["warnings"])
        report["summary"]["info"] = len(report["info"])
        report["passed"] = len(report["errors"]) == 0

    out_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(out_text, encoding="utf-8")
    print(out_text)
    sys.exit(0 if report["passed"] else 2)


if __name__ == "__main__":
    main()
