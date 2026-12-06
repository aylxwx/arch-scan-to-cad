#!/usr/bin/env python3
"""
model_core.py — 四路线共用的上部结构三维建模预检诊断与几何拓扑归一化内核

核心职责：
1. 建模前预检与人机对齐诊断（`--diagnose`）：
   - 自动扫描竖向层高/首层柱底嵌固标高缺口、历史非标材料（如 200# -> C20）近似项、
     跨层断柱/托柱转换、层间梁（如半层梯梁）、无梁自由边、预制板单向导荷、墙洞缺高度、
     原图待补缺页与建结冲突，生成带 `(推荐)` 选项的分关口对齐清单，严禁黑盒盲建。
2. 确定性上部结构归一化（`build_normalized_model`）：
   - 严格过滤基础层（`floor_type == "foundation"`），仅建基础以上上部结构；
   - 首期暂缓复杂建筑房间功能与隔墙线荷载自动推导（仅保留工程默认占位恒/活载）；
   - 支持 `ADR-016` `story_table` 联动、同标高多分区自动拼合、标准层归并；
   - 基于 `shapely` 执行轴线/梁/墙/自由边虚梁全交点拓扑打断（`20mm` 容差归并）与闭合楼板寻环；
   - 严格按 `01.ydb / 03.ydb` 实测法向规则换算柱 `EccX/EccY` 与梁/墙 `Ecc`，同时保留真实 2D 物理多边形供 `0mm` 反演门禁核验。
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

from shapely.geometry import LineString, MultiLineString, Point, Polygon, box as sbox
from shapely.ops import linemerge, polygonize, snap, unary_union


# 标准混凝土强度档位（MPa）与历史旧标号近似映射表（按用户确认：取近似标准值并强制醒目告知）
STANDARD_CONCRETE_GRADES = [15, 20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80]

OLD_CONCRETE_APPROX_MAP: dict[str, tuple[int, str]] = {
    "100#": (15, "原图旧标号 100#（约等效 C8~C10），建模软件最低结构混凝土档位通常为 C15，暂按 C15 近似入模"),
    "150#": (15, "原图旧标号 150#（约等效 C13），按最近标准档 C15 近似入模"),
    "200#": (20, "原图 89 规范前旧标号 200#（鉴定规范等效约 C18），按近似标准档 C20 入模（复核承载力时请注意偏高约 10%，可在软件中手动改回自定义 C18 或偏安全取 C15）"),
    "250#": (25, "原图旧标号 250#（约等效 C23），按近似标准档 C25 入模"),
    "300#": (30, "原图旧标号 300#（约等效 C28），按近似标准档 C30 入模"),
    "350#": (35, "原图旧标号 350#（约等效 C33），按近似标准档 C35 入模"),
    "400#": (40, "原图旧标号 400#（约等效 C38），按近似标准档 C40 入模"),
    "500#": (50, "原图旧标号 500#（约等效 C48），按近似标准档 C50 入模"),
}

# YJK 附录 4.1.1 钢筋类别枚举值
YJK_REBAR_CODE_MAP: dict[str, int] = {
    "HPB300": 1,
    "HRB335": 2,
    "HRB400": 3,
    "HRB500": 4,
    "CRB550": 5,
    "CRB_OLD": 6,
    "HPB235": 6,
}


def resolve_pt(
    gp: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float = 0.0,
    oy: float = 0.0,
) -> tuple[float, float]:
    """与 render_dxf.py 保持 100% 一致的轴网点坐标解析。"""
    if "x_mm" in gp and "y_mm" in gp:
        return ox + float(gp["x_mm"]), oy + float(gp["y_mm"])
    x_lbl = str(gp.get("x", gp.get("x_axis", "")))
    y_lbl = str(gp.get("y", gp.get("y_axis", "")))
    dx = float(gp.get("dx_mm", 0.0))
    dy = float(gp.get("dy_mm", 0.0))
    return ox + x_map[x_lbl] + dx, oy + y_map[y_lbl] + dy


def make_strip_polygon(
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    offset: float = 0.0,
) -> Polygon | None:
    """生成指定起点、终点、宽度和法向偏移的精确矩形条带多边形。"""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    L = math.hypot(dx, dy)
    if L < 1e-3 or width <= 0:
        return None
    ux, uy = dx / L, dy / L
    nx, ny = -uy, ux
    hw = 0.5 * width
    q0 = (p0[0] + (offset - hw) * nx, p0[1] + (offset - hw) * ny)
    q1 = (p1[0] + (offset - hw) * nx, p1[1] + (offset - hw) * ny)
    q2 = (p1[0] + (offset + hw) * nx, p1[1] + (offset + hw) * ny)
    q3 = (p0[0] + (offset + hw) * nx, p0[1] + (offset + hw) * ny)
    return Polygon([q0, q1, q2, q3])


def parse_concrete_grade(
    raw_str: str | None,
    override_mpa: int | None = None,
) -> tuple[int, str | None]:
    """
    解析混凝土标号字符串为标准整数等级（如 20 代表 C20 -> YJK tblStdFlrPara 存 200）。
    返回 (grade_mpa, approximation_notice_or_None)。
    """
    if override_mpa is not None:
        return int(override_mpa), f"用户显式指定混凝土等级覆盖为 C{int(override_mpa)}"
    if not raw_str:
        return 30, "未检出明确混凝土标号，暂按默认 C30 占位（建模前请核实总说明）"

    s = str(raw_str).strip().upper()
    # 检查 100# ~ 500# 或 100号 ~ 500号 历史标号
    m_old = re.search(r"(\d{3})\s*[#号]", s)
    if m_old:
        key = f"{m_old.group(1)}#"
        if key in OLD_CONCRETE_APPROX_MAP:
            approx_c, note = OLD_CONCRETE_APPROX_MAP[key]
            return approx_c, note
        val = int(m_old.group(1)) // 10
        nearest = min(STANDARD_CONCRETE_GRADES, key=lambda g: abs(g - val))
        return nearest, f"原图旧标号 {key} 按最近标准档 C{nearest} 近似入模"

    # 检查 Cxx（含 C100 及 ~C18 等非标等效值）
    m_c = re.search(r"C\s*(\d{1,3})\b", s)
    if m_c:
        val = int(m_c.group(1))
        if val in STANDARD_CONCRETE_GRADES:
            return val, None
        # 非标如 C18 -> 取近似标准档（18 距离 20 为 2，距离 15 为 3 -> C20）
        nearest = min(STANDARD_CONCRETE_GRADES, key=lambda g: (abs(g - val), -g))
        return (
            nearest,
            f"原混凝土标号 '{raw_str}' 属非标准 5MPa 档位，按近似标准档 C{nearest} 入模（可在参数或软件各层信息中手动调整）",
        )

    return 30, f"无法解析混凝土标号 '{raw_str}'，暂按 C30 占位，请人工复核"


def parse_rebar_grade_code(rebar_list: list[dict[str, Any]]) -> tuple[int, int, str]:
    """
    从 IR materials.rebar 推断主筋级别枚举与箍筋级别枚举（YJK 附录 4.1.1）。
    返回 (main_rebar_code, stirrup_rebar_code, summary_text)。
    """
    grades_present: list[str] = []
    for item in rebar_list or []:
        g = str(item.get("original_grade", "")).strip().upper()
        if g:
            grades_present.append(g)

    # 主筋优先取最高强度热轧带肋钢筋，若仅有 HPB235 则取 HPB235
    main_code = 3  # 默认 HRB400
    for cand in ("HRB500", "HRB400", "HRB335", "HPB300", "HPB235"):
        if any(cand in g for g in grades_present):
            main_code = YJK_REBAR_CODE_MAP[cand]
            break

    # 箍筋优先取一级钢 HPB235 / HPB300
    stirrup_code = main_code
    for cand in ("HPB235", "HPB300", "HRB335", "HRB400"):
        if any(cand in g for g in grades_present):
            stirrup_code = YJK_REBAR_CODE_MAP[cand]
            break

    code_names = {1: "HPB300", 2: "HRB335", 3: "HRB400", 4: "HRB500", 5: "CRB550", 6: "HPB235"}
    summary = f"主筋={code_names.get(main_code, str(main_code))}(编码{main_code}), 箍筋={code_names.get(stirrup_code, str(stirrup_code))}(编码{stirrup_code})"
    return main_code, stirrup_code, summary


def _infer_floor_elevation_m(fl: dict[str, Any]) -> tuple[float | None, str]:
    """推断楼层结构顶标高（m）：优先读显式数值，其次从楼层标题正则提取（严防 10.000/20.000 子串误匹配为 0.000）。"""
    for k in ("struct_elev_m", "elevation_m", "base_elevation_m"):
        if fl.get(k) is not None:
            return float(fl[k]), f"explicit:{k}"
    name = str(fl.get("name", "")) + " " + str(fl.get("sheet_title", ""))
    m = re.search(r"([+-]?\d+\.\d{2,3})\s*(?:m|标高)", name)
    if m:
        return float(m.group(1)), f"parsed_from_name:{m.group(1)}"
    if re.search(r"(?:±|(?<![\d.])(?:[+-]?)0\.000(?![\d]))", name):
        return 0.0, "parsed_from_name:0.000"
    return None, "missing"


def _is_non_story_plan(fl: dict[str, Any]) -> bool:
    """判定该平面图是否属于不应作为独立三维自然层建入的图纸（如基础图、纯柱归并图 COL_W/COL_E、大样图）。"""
    ftype = str(fl.get("floor_type", "")).lower()
    if ftype in {"foundation", "column_plan", "detail"}:
        return True
    smodes = [str(m).lower() for m in (fl.get("sheet_modes") or [])]
    if smodes and set(smodes) <= {"column", "foundation", "detail"}:
        return True
    # 纯柱表/柱归并图（无梁、无墙、无板）不应作为独立 3D 自然层
    if not fl.get("beams") and not fl.get("walls") and not fl.get("slabs"):
        return True
    return False


def _is_midstory_stair_beam(bm: dict[str, Any]) -> bool:
    """仅识别真正的半层梯梁/休息平台梁，绝不把大跨错层框架主梁（如 WKL/KL）误删！"""
    kind = str(bm.get("kind", "")).lower()
    if kind in ("stair_beam", "landing_beam", "midstory_stair_beam"):
        return True
    bid = str(bm.get("id", "")).strip().upper()
    if re.match(r"^(TL|PTL|LTB|TB)([-0-9A-Z]|$)", bid):
        return True
    meta_txt = str(bm.get("note", "")) + str(bm.get("name", ""))
    if any(k in meta_txt for k in ("梯梁", "休息平台", "楼梯平台")):
        return True
    return False


def _extract_foundation_elev_clues(ir: dict[str, Any]) -> list[str]:
    """从基础层说明文字中检索基础底标高、地梁顶标高等线索，辅助用户拍板首层柱底标高。"""
    clues: list[str] = []
    for fl in ir.get("floors", []):
        if fl.get("floor_type") != "foundation":
            continue
        for note in fl.get("foundation_sheet_notes", []) or []:
            if any(k in str(note) for k in ("标高", "梁顶", "基顶", "承台顶", "JZL", "JL", "-0.", "-1.", "-2.", "-3.")):
                clues.append(str(note))
    return clues


def _resolve_vertical_stories(
    ir: dict[str, Any],
    config: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    将平面图列表 `ir["floors"]`（过滤掉基础层）组装为从下到上的三维自然层序列。
    同时收集所有竖向标高缺口或需用户确认项。
    """
    issues: list[dict[str, Any]] = []
    modeling_cfg = dict(ir.get("modeling") or {})
    modeling_cfg.update(config or {})

    upper_floors = [fl for fl in ir.get("floors", []) if not _is_non_story_plan(fl)]
    if not upper_floors:
        issues.append({
            "severity": "ERROR",
            "code": "NO_UPPER_FLOORS",
            "message": "IR 中未找到任何非基础层的上部结构平面图（所有楼层均为 foundation 或为空）。",
        })
        return [], issues

    # 按标高分组（支持像 simple05 F06_W + F06_E 这样的同标高东西分区自动合并！）
    elev_groups: list[dict[str, Any]] = []
    parsed_title_elevs: list[str] = []
    for idx, fl in enumerate(upper_floors):
        elev_m, src = _infer_floor_elevation_m(fl)
        if src.startswith("parsed_from_name"):
            parsed_title_elevs.append(f"{fl.get('floor_id')}({elev_m:+.3f}m)")
        elif elev_m is None:
            elev_m = float((idx + 1) * 3.6)
            issues.append({
                "severity": "DECISION_REQUIRED",
                "code": "MISSING_FLOOR_ELEVATION",
                "message": f"楼层 '{fl.get('floor_id')}' 缺少标高信息，临时按 {elev_m:.3f}m 占位，建模前必须向用户确认真实层高！",
            })

        # 查找是否已有相近标高（<= 100mm 视作同一自然层多分区或微错层）
        matched_grp = None
        for grp in elev_groups:
            if abs(grp["top_elev_m"] - elev_m) <= 0.10:
                matched_grp = grp
                break
        if matched_grp is not None:
            matched_grp["source_floors"].append(fl)
        else:
            elev_groups.append({
                "top_elev_m": elev_m,
                "source_floors": [fl],
            })

    if parsed_title_elevs:
        sample_txt = "、".join(parsed_title_elevs[:6]) + (" 等" if len(parsed_title_elevs) > 6 else "")
        issues.append({
            "severity": "APPROXIMATION_NOTICE",
            "code": "ELEV_PARSED_FROM_TITLE",
            "message": f"共 {len(parsed_title_elevs)} 张平面图未填显式数值标高字段，已从图名/层高表提取顶标高（{sample_txt}）。",
        })

    elev_groups.sort(key=lambda g: g["top_elev_m"])

    # 检查 ADR-016 story_table 是否存在精确层高与首层底标高
    story_table = (ir.get("story_table") or {}).get("stories") or []
    st_by_top: list[dict[str, Any]] = []
    for st in story_table:
        try:
            se = float(st["struct_elev_m"])
            sh = float(st["story_height_m"]) if str(st.get("story_height_m", "-")) not in ("-", "", "None") else None
            if sh is not None and sh > 0:
                st_by_top.append({
                    "story_label": str(st.get("story", "")),
                    "bot_m": se,
                    "top_m": round(se + sh, 4),
                    "height_m": sh,
                    "wall_conc": st.get("wall_concrete"),
                    "col_conc": st.get("column_concrete"),
                    "beam_conc": st.get("beam_slab_concrete"),
                })
        except (KeyError, TypeError, ValueError):
            continue

    base_elev_m = modeling_cfg.get("base_elevation_m")
    if base_elev_m is None:
        if st_by_top:
            base_elev_m = st_by_top[0]["bot_m"]
        else:
            fnd_clues = _extract_foundation_elev_clues(ir)
            clue_txt = f"（基础图线索：{'；'.join(fnd_clues[:2])}）" if fnd_clues else ""
            issues.append({
                "severity": "DECISION_REQUIRED",
                "code": "CONFIRM_BASE_ELEVATION",
                "message": f"IR 未显式指定首层柱底（嵌固端/基础顶）标高，当前默认按 ±0.000m 起算首层层高{clue_txt}。建模前请向用户确认首层嵌固端标高（例如 ±0.000m 地梁顶 vs 基础顶面标高）！",
                "options": [
                    f"(推荐) 按 ±0.000m（室内地面/刚性拉梁顶）作为首层底标高，首层层高 = {elev_groups[0]['top_elev_m']:.3f}m",
                    "按基础顶面或地梁顶标高（请指定具体负标高，如 -0.700m / -1.200m）延伸首层柱长",
                ],
            })
            base_elev_m = 0.0
    else:
        base_elev_m = float(base_elev_m)

    stories: list[dict[str, Any]] = []
    prev_top_m = base_elev_m
    for idx, grp in enumerate(elev_groups, start=1):
        top_m = grp["top_elev_m"]
        # 优先匹配 story_table 中顶标高吻合（<= 100mm）的自然层记录
        matched_st = next((s for s in st_by_top if abs(s["top_m"] - top_m) <= 0.10), None)
        if matched_st is not None:
            bot_m = matched_st["bot_m"]
            h_m = matched_st["height_m"]
            top_m = matched_st["top_m"]
        else:
            bot_m = prev_top_m
            h_m = round(top_m - bot_m, 4)

        if h_m <= 0.3:
            issues.append({
                "severity": "ERROR",
                "code": "INVALID_STORY_HEIGHT",
                "message": f"第 {idx} 自然层计算层高异常（bot={bot_m}m, top={top_m}m, height={h_m}m <= 0.3m）！请检查首层底标高或各层标高顺序。",
            })

        src_ids = [str(f.get("floor_id")) for f in grp["source_floors"]]
        stories.append({
            "story_no": idx,
            "story_name": f"{idx}F({'+'.join(src_ids)})",
            "source_floor_ids": src_ids,
            "source_floors": grp["source_floors"],
            "level_b_mm": round(bot_m * 1000.0, 1),
            "top_elev_mm": round(top_m * 1000.0, 1),
            "height_mm": int(round(h_m * 1000.0)),
            "story_table_meta": matched_st,
        })
        prev_top_m = top_m

    return stories, issues


def _merge_story_sources(source_floors: list[dict[str, Any]]) -> dict[str, Any]:
    """将同一自然层的 1 个或多个平面分区（如西区 + 东区）合并至统一平面字典。"""
    if len(source_floors) == 1:
        return source_floors[0]

    x_by_lbl: dict[str, float] = {}
    y_by_lbl: dict[str, float] = {}
    cols, walls, beams, slabs = [], [], [], []
    default_thick = 120
    for fl in source_floors:
        if fl.get("default_thickness_mm"):
            default_thick = int(fl["default_thickness_mm"])
        g = fl.get("grid") or {}
        for xa in g.get("x_axes", []):
            x_by_lbl[str(xa["label"])] = float(xa["coord_mm"])
        for ya in g.get("y_axes", []):
            y_by_lbl[str(ya["label"])] = float(ya["coord_mm"])
        cols.extend(fl.get("columns", []))
        walls.extend(fl.get("walls", []))
        beams.extend(fl.get("beams", []))
        slabs.extend(fl.get("slabs", []))

    return {
        "floor_id": "+".join(str(f.get("floor_id")) for f in source_floors),
        "name": " + ".join(str(f.get("name", "")) for f in source_floors),
        "default_thickness_mm": default_thick,
        "grid": {
            "x_axes": [{"label": k, "coord_mm": v} for k, v in sorted(x_by_lbl.items(), key=lambda kv: kv[1])],
            "y_axes": [{"label": k, "coord_mm": v} for k, v in sorted(y_by_lbl.items(), key=lambda kv: kv[1])],
        },
        "columns": cols,
        "walls": walls,
        "beams": beams,
        "slabs": slabs,
    }


def diagnose_ir_for_modeling(
    ir: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    执行建模前全维度预检诊断，输出图纸疑点、模型简化假定、近似材料告知与用户对齐关口。
    """
    cfg = dict(ir.get("modeling") or {})
    if config:
        cfg.update(config)

    meta = ir.get("project_meta") or {}
    mats = ir.get("materials") or {}
    stories, vert_issues = _resolve_vertical_stories(ir, cfg)

    findings: list[dict[str, Any]] = list(vert_issues)
    approximations: list[dict[str, Any]] = []

    # 1. 材料标号检查与近似告知
    conc_list = mats.get("concrete") or []
    primary_conc_raw = None
    for c_item in conc_list:
        scope = str(c_item.get("scope", ""))
        if "垫层" in scope:
            continue
        primary_conc_raw = str(c_item.get("original_grade") or c_item.get("equiv_current") or "")
        break
    if not primary_conc_raw and conc_list:
        primary_conc_raw = str(conc_list[0].get("original_grade") or "")

    conc_mpa, conc_notice = parse_concrete_grade(primary_conc_raw, cfg.get("concrete_override_mpa"))
    if conc_notice:
        approximations.append({
            "item": "混凝土强度等级",
            "original": primary_conc_raw or "未注明",
            "applied": f"C{conc_mpa}",
            "notice": conc_notice,
            "how_to_modify": "建模命令加 `--concrete-mpa <15|20|25|...>`，或在 YJK『楼层组装 -> 各层信息』/ PKPM『楼层定义』中批量修改。",
        })
        findings.append({
            "severity": "APPROXIMATION_NOTICE",
            "code": "CONCRETE_APPROXIMATED",
            "message": f"{conc_notice}（当前拟取 C{conc_mpa}）",
            "options": [
                f"(推荐) 按最近标准档 C{conc_mpa} 建入模型架子，并在建模清单中醒目标注原标号 {primary_conc_raw}",
                f"改按偏安全低一档标准值 C{max(15, conc_mpa - 5)} 建入模型",
            ],
        })

    main_rb, stir_rb, rb_summary = parse_rebar_grade_code(mats.get("rebar") or [])

    # 2. 逐层扫描构件特殊拓扑与原图疑点
    total_wall_openings_no_h = 0
    total_gz_cols = 0
    total_ykb_slabs = 0
    total_stair_slabs = 0
    midstory_beams: list[str] = []
    missing_detail_beams: list[str] = []
    free_edge_slabs: list[str] = []
    transfer_or_mismatch_cols: list[str] = []

    prev_col_pts: list[tuple[str, float, float]] = []
    for st in stories:
        merged = _merge_story_sources(st["source_floors"])
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in merged["grid"]["x_axes"]}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in merged["grid"]["y_axes"]}

        cur_col_pts: list[tuple[str, float, float]] = []
        for col in merged.get("columns", []):
            cx, cy = resolve_pt(col["grid_pos"], x_map, y_map)
            if col.get("kind") == "masonry_tie_column":
                total_gz_cols += 1
            else:
                cur_col_pts.append((str(col.get("id")), cx, cy))

        # 跨层上下柱对齐检查（局部地下室扩出、梁上托柱或漏柱发现）
        if prev_col_pts and cur_col_pts:
            for cid, cx, cy in cur_col_pts:
                has_below = any(math.hypot(cx - px, cy - py) <= 600.0 for _, px, py in prev_col_pts)
                if not has_below:
                    transfer_or_mismatch_cols.append(f"{st['story_name']}:{cid}({cx:.0f},{cy:.0f})")
        prev_col_pts = cur_col_pts

        for w in merged.get("walls", []):
            for op in w.get("openings", []):
                if not (op.get("height_mm") or op.get("h_mm")):
                    total_wall_openings_no_h += 1

        for bm in merged.get("beams", []):
            cent = bm.get("centralized") or {}
            if cent.get("missing_detail_ref"):
                missing_detail_beams.append(f"{st['story_name']}:{bm.get('id')}({cent['missing_detail_ref']})")
            e_off = float(cent.get("elevation_offset_m") or 0.0)
            if abs(e_off) >= 0.45:
                midstory_beams.append(f"{st['story_name']}:{bm.get('id')}(标高偏移 {e_off:+.2f}m)")

        for sl in merged.get("slabs", []):
            sk = sl.get("kind", "cast_in_place")
            if sk == "precast_ykb":
                total_ykb_slabs += 1
            elif sk == "stair_flight":
                total_stair_slabs += 1
            if sl.get("free_edges"):
                free_edge_slabs.append(f"{st['story_name']}:{sl.get('id', 'slab')}")

    if total_wall_openings_no_h > 0:
        findings.append({
            "severity": "DECISION_REQUIRED",
            "code": "WALL_OPENINGS_MISSING_HEIGHT",
            "message": f"共检出 {total_wall_openings_no_h} 处墙体门窗洞口在平面 IR 中仅有洞宽、缺少洞高与窗台标高。默认按『门底高 0/高 2100mm、窗底高 900/高 1500mm（自动截断防超层高）』建入三维墙洞。",
            "options": [
                "(推荐) 采用标准安全默认门窗高度（门 2100mm / 窗 900+1500mm，自动避让梁高）入模",
                "补充建筑门窗表真实高度后再入模",
            ],
        })

    if transfer_or_mismatch_cols:
        sample_cols = "、".join(transfer_or_mismatch_cols[:6]) + (" 等" if len(transfer_or_mismatch_cols) > 6 else "")
        findings.append({
            "severity": "DRAWING_ISSUE",
            "code": "UPPER_COLUMN_TRANSFER_OR_MISMATCH",
            "message": f"共检出 {len(transfer_or_mismatch_cols)} 根上层柱在下一层对应 600mm 范围内无直通下层柱（如 {sample_cols}；常见于局部地下室顶板外扩区首层落基柱、梁上托柱 LZ 或原图漏柱，请核对支承条件）。",
        })

    if midstory_beams:
        findings.append({
            "severity": "DECISION_REQUIRED",
            "code": "MIDSTORY_BEAMS_DETECTED",
            "message": f"检出 {len(midstory_beams)} 根大标高偏移/半层梁（如 {', '.join(midstory_beams[:5])}）。在标准层平面网格中若直接与本层主梁求交会切割本层楼板；跳过半层梯梁时同步剔除仅承托该半层梯梁的独立梯柱（如 TZ），防止产生悬臂孤立柱。",
            "options": [
                "(推荐) 楼梯间按全房间洞口处理、同步跳过半层梯梁及独立短梯柱（保持主楼层刚性隔板与标准层网格干净）",
                "开启 `--include-midstory-beams` 按节点降标高与相对 HDiff 并入当前标准层",
            ],
        })

    if total_ykb_slabs > 0:
        findings.append({
            "severity": "APPROXIMATION_NOTICE",
            "code": "PRECAST_YKB_SLABS",
            "message": f"共检出 {total_ykb_slabs} 块预制空心板（YKB）。三维模型中默认按等效 120mm 板厚 + 单向导荷（沿原图跨向 TransWay）建入架子。",
            "options": [
                "(推荐) 按等效板厚 + 原图跨向单向导荷楼板建入模型架子",
                "预制板区域暂按开洞（0mm 板厚）处理，后续人工定义装配板",
            ],
        })

    if total_gz_cols > 0:
        findings.append({
            "severity": "DECISION_REQUIRED",
            "code": "MASONRY_TIE_COLUMNS",
            "message": f"共检出 {total_gz_cols} 根砌体构造柱（GZ）。若在有限元计算模型中直接作为普通 RC 框架柱建入，会人为夸大抗侧刚度分担弯矩。",
            "options": [
                "(推荐) 砖混/砌体墙上的构造柱默认不建为普通框架柱（仅建承重砖墙与真正 RC 框架柱），或通过 `--include-gz` 显式开启",
                "将全部构造柱按原截面建入节点柱（适用于鉴定模块识别构造柱位置）",
            ],
        })

    if free_edge_slabs:
        approximations.append({
            "item": "无梁楼板自由边封边虚梁",
            "original": f"{len(free_edge_slabs)} 处无梁挑板/平台自由边",
            "applied": "100×100 虚梁（Mat=10）",
            "notice": f"为保证 YJK/PKPM 封闭成板，已在 {', '.join(free_edge_slabs[:5])} 的无梁自由边自动补设 100×100 刚性/虚梁网格。",
            "how_to_modify": "可在建模后软件内查看 100×100 虚梁段，或调整悬挑板布置方式。",
        })

    if missing_detail_beams:
        findings.append({
            "severity": "DRAWING_ISSUE",
            "code": "MISSING_SHEET_ELEMENTS",
            "message": f"原图存在 {len(missing_detail_beams)} 处缺失详图页构件（{', '.join(missing_detail_beams[:5])}），请确认截面尺寸是否完整可入模！",
        })

    # 3. 联动原图已识别的建结差异与待核查项
    for diff in (ir.get("arch_struct_diffs") or [])[:6]:
        sev = str(diff.get("severity", diff.get("risk_level", ""))).upper()
        title = diff.get("title") or diff.get("id") or "图纸差异"
        desc = diff.get("summary") or diff.get("description") or ""
        findings.append({
            "severity": "DRAWING_ISSUE",
            "code": f"ORIG_AUDIT_{diff.get('id', 'DIFF')}",
            "message": f"【原图审图发现 · {sev or '提示'}】{title}：{str(desc)[:120]}",
        })

    # 4. 抗震与风荷载计算总参数检查
    seis = meta.get("seismic") or {}
    wind = meta.get("wind") or cfg.get("wind") or {}
    if not seis.get("intensity"):
        findings.append({
            "severity": "DECISION_REQUIRED",
            "code": "MISSING_SEISMIC_PARAMS",
            "message": "IR 未记录抗震设防烈度与场地类别，默认暂置 7 度(0.10g) / II 类场地 / 一组，建模前必须与用户核对！",
        })
    if wind.get("w0_kn_m2") is None and cfg.get("wind_w0_kn_m2") is None:
        findings.append({
            "severity": "DECISION_REQUIRED",
            "code": "MISSING_WIND_PARAMS",
            "message": "原图 IR 未记录基本风压 w0 与地面粗糙度（老图总说明常省略风压），当前暂按 w0=0.40 kN/m²、B 类粗糙度占位，请与用户确认项目所在地风压参数！",
            "options": [
                "(推荐) 按项目所在城市现行荷载规范确认基本风压（如 0.35 / 0.40 / 0.45 / 0.55 kN/m²）与粗糙度类别（B 或 C 类）",
                "先保留默认 w0=0.40 kN/m²、B 类粗糙度搭起模型架子，进软件后在总信息微调",
            ],
        })

    return {
        "project_name": meta.get("project_name", "未命名工程"),
        "design_date": meta.get("design_date", ""),
        "structural_system_cn": meta.get("structural_system_cn", ""),
        "upper_story_count": len(stories),
        "stories_preview": [
            {
                "story_no": s["story_no"],
                "story_name": s["story_name"],
                "level_b_m": round(s["level_b_mm"] / 1000.0, 3),
                "top_elev_m": round(s["top_elev_mm"] / 1000.0, 3),
                "height_mm": s["height_mm"],
            }
            for s in stories
        ],
        "materials_preview": {
            "original_concrete": primary_conc_raw,
            "applied_concrete": f"C{conc_mpa}",
            "rebar_mapping": rb_summary,
            "rebar_note": "前处理建模阶段仅写入钢筋牌号级别与保护层厚度；具体实配钢筋根数需在计算后或鉴定加固模块通过导入 22G101 DXF 挂接。",
        },
        "seismic_and_wind_preview": {
            "intensity": seis.get("intensity", 7),
            "pga_g": seis.get("pga_g", 0.10),
            "seismic_group": seis.get("seismic_group", 1),
            "site_class": seis.get("site_class", "II"),
            "frame_seismic_grade": seis.get("frame_seismic_grade", 3),
            "wind_w0_kn_m2": cfg.get("wind_w0_kn_m2", wind.get("w0_kn_m2", 0.40)),
            "wind_roughness": cfg.get("wind_roughness", wind.get("roughness_class", "B")),
        },
        "route_choices": [
            "1. (推荐先测) 离线数据库路线：通过 yjk-database 生成标准 .ydb 文件（毫秒级离线生成 + 0mm 偏心反演校验，YJK 直开 / PKPM 可导入 YDB）",
            "2. 外部 MCP/SDK 直连路线：不打开厂商智能体窗口，通过 YJK 9.0 MCP (direct_pipe) 或 PKPM APIPyInterface 直接驱动软件建模",
            "3. 接入 PKPM Agent 路线：导出模型数据包与 PKPM Agent 专属一键建模插件/脚本（需 PKPM 2027R1.0-64+）",
            "4. 接入 YJK Agent 路线：生成 YJK Agent (Y-Agent 1.0) 内部 bridge 双模一键建模脚本（零管道抢占冲突）",
        ],
        "approximations": approximations,
        "findings": findings,
    }


def _canonical_pt_order(
    p0: tuple[float, float],
    p1: tuple[float, float],
) -> tuple[tuple[float, float], tuple[float, float]]:
    """
    严格遵循 01.ydb / 03.ydb 实测网格节点朝向规范：
    - 当 |x2 - x1| >= 50mm 时，强制左 -> 右（x1 < x2）；
    - 当 |x2 - x1| < 50mm 时，强制下 -> 上（y1 < y2）。
    在此规范下，局部法向 n = (-dy/L, +dx/L)，梁/墙偏心 Ecc = round(shift_x * n_x + shift_y * n_y)。
    """
    if abs(p1[0] - p0[0]) >= 50.0:
        return (p0, p1) if p0[0] <= p1[0] else (p1, p0)
    return (p0, p1) if p0[1] <= p1[1] else (p1, p0)


def compute_yjk_ecc(
    j1_xy: tuple[float, float],
    j2_xy: tuple[float, float],
    shift_xy: tuple[float, float],
) -> int:
    """给定网格起止点 Jt1->Jt2 与构件中心相对网格线的全局偏移向量 (sx, sy)，计算 YJK 整型 Ecc。"""
    dx = j2_xy[0] - j1_xy[0]
    dy = j2_xy[1] - j1_xy[1]
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return 0
    nx, ny = -dy / L, dx / L
    return int(round(shift_xy[0] * nx + shift_xy[1] * ny))


def reconstruct_shifted_endpoints(
    j1_xy: tuple[float, float],
    j2_xy: tuple[float, float],
    ecc_mm: float,
) -> tuple[tuple[float, float], tuple[float, float]]:
    """反向验算函数：由网格起止点 Jt1->Jt2 与 YJK Ecc 还原构件真实物理中心线端点。"""
    dx = j2_xy[0] - j1_xy[0]
    dy = j2_xy[1] - j1_xy[1]
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return j1_xy, j2_xy
    nx, ny = -dy / L, dx / L
    return (
        (j1_xy[0] + ecc_mm * nx, j1_xy[1] + ecc_mm * ny),
        (j2_xy[0] + ecc_mm * nx, j2_xy[1] + ecc_mm * ny),
    )


def build_normalized_model(
    ir: dict[str, Any],
    config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    构建与具体软件解耦的标准化上部三维结构模型字典 `NormalizedBuildingModel`，
    可直接喂给路线 1（build_ydb.py）、路线 2/4（yjk_api_driver.py）与路线 3（pkpm_agent_pack.py）。
    """
    cfg = dict(ir.get("modeling") or {})
    if config:
        cfg.update(config)

    diag = diagnose_ir_for_modeling(ir, cfg)
    stories, vert_issues = _resolve_vertical_stories(ir, cfg)
    if not stories:
        raise ValueError("未能解析出有效的上部结构自然层，请先运行 --diagnose 检查 IR。")
    fatal_vert = [vi for vi in vert_issues if vi.get("severity") == "ERROR"]
    if fatal_vert:
        raise ValueError("竖向自然层存在阻断性错误（严禁继续生成奇异模型）: " + "；".join(vi["message"] for vi in fatal_vert))

    meta = ir.get("project_meta") or {}
    mats = ir.get("materials") or {}

    # 全局材料基准
    conc_list = [c for c in (mats.get("concrete") or []) if "垫层" not in str(c.get("scope", ""))]
    raw_conc = str(conc_list[0].get("original_grade") or conc_list[0].get("equiv_current") or "C30") if conc_list else "C30"
    default_conc_mpa, _ = parse_concrete_grade(raw_conc, cfg.get("concrete_override_mpa"))
    main_rebar_code, stirrup_rebar_code, _ = parse_rebar_grade_code(mats.get("rebar") or [])

    # 砌体材料基准（支持 MU/M 与 75号砖 / 50号混合砂浆 / 75# / 50#）
    from core.material_parser import parse_masonry_grades
    masonry_list = mats.get("masonry") or []
    if masonry_list:
        brick_mu10, mortar_m10 = parse_masonry_grades(
            masonry_list[0].get("brick"),
            masonry_list[0].get("mortar"),
        )
    else:
        brick_mu10, mortar_m10 = 100, 50

    include_gz = bool(cfg.get("include_gz_columns", False))
    include_midstory_beams = bool(cfg.get("include_midstory_beams", False))
    snap_tol = float(cfg.get("node_merge_tol_mm", 25.0))

    # 全局截面去重注册池
    col_sections: list[dict[str, Any]] = []
    col_sec_index: dict[tuple[Any, ...], int] = {}

    beam_sections: list[dict[str, Any]] = []
    beam_sec_index: dict[tuple[Any, ...], int] = {}

    wall_sections: list[dict[str, Any]] = []
    wall_sec_index: dict[tuple[Any, ...], int] = {}

    wall_hole_defs: list[dict[str, Any]] = []
    wall_hole_index: dict[tuple[int, int], int] = {}

    slab_hole_defs: list[dict[str, Any]] = []
    slab_hole_index: dict[tuple[int, int], int] = {}

    def get_col_sec(kind: int, mat: int, b: float, h: float, name: str = "") -> int:
        bi, hi = int(round(b)), int(round(h))
        key = (kind, mat, bi, hi)
        if key not in col_sec_index:
            idx = len(col_sections)
            col_sec_index[key] = idx
            col_sections.append({"idx": idx, "kind": kind, "mat": mat, "b_mm": bi, "h_mm": hi, "name": name})
        return col_sec_index[key]

    def get_beam_sec(kind: int, mat: int, b: float, h: float, name: str = "") -> int:
        bi, hi = int(round(b)), int(round(h))
        key = (kind, mat, bi, hi)
        if key not in beam_sec_index:
            idx = len(beam_sections)
            beam_sec_index[key] = idx
            beam_sections.append({"idx": idx, "kind": kind, "mat": mat, "b_mm": bi, "h_mm": hi, "name": name})
        return beam_sec_index[key]

    def get_wall_sec(mat: int, thick: float, name: str = "") -> int:
        ti = int(round(thick))
        key = (mat, ti)
        if key not in wall_sec_index:
            idx = len(wall_sections)
            wall_sec_index[key] = idx
            wall_sections.append({"idx": idx, "mat": mat, "thick_mm": ti, "name": name})
        return wall_sec_index[key]

    def get_wall_hole_def(b: float, h: float) -> int:
        bi, hi = int(round(b)), int(round(h))
        key = (bi, hi)
        if key not in wall_hole_index:
            idx = len(wall_hole_defs)
            wall_hole_index[key] = idx
            wall_hole_defs.append({"idx": idx, "b_mm": bi, "h_mm": hi})
        return wall_hole_index[key]

    def get_slab_hole_def(b: float, h: float) -> int:
        bi, hi = int(round(b)), int(round(h))
        key = (bi, hi)
        if key not in slab_hole_index:
            idx = len(slab_hole_defs)
            slab_hole_index[key] = idx
            slab_hole_defs.append({"idx": idx, "kind": 1, "b_mm": bi, "h_mm": hi})
        return slab_hole_index[key]

    # 检测结构整体墙体材料默认类别（砌体结构 vs 混凝土结构）
    sys_cn = str(meta.get("structural_system_cn", "")) + " " + str(meta.get("structural_system", ""))
    default_wall_mat = 1 if any(k in sys_cn for k in ("砖混", "砌体", "masonry")) else 6

    normalized_stories: list[dict[str, Any]] = []

    for st in stories:
        merged = _merge_story_sources(st["source_floors"])
        story_h = st["height_mm"]
        default_slab_thick = int(merged.get("default_thickness_mm") or 120)

        # 楼层专属混凝土标号（优先读 story_table）
        st_meta = st.get("story_table_meta") or {}
        col_conc_mpa, _ = parse_concrete_grade(
            st_meta.get("col_conc") if st_meta.get("col_conc") not in (None, "-", "") else raw_conc,
            cfg.get("concrete_override_mpa"),
        )
        beam_conc_mpa, _ = parse_concrete_grade(
            st_meta.get("beam_conc") if st_meta.get("beam_conc") not in (None, "-", "") else raw_conc,
            cfg.get("concrete_override_mpa"),
        )
        wall_conc_mpa, _ = parse_concrete_grade(
            st_meta.get("wall_conc") if st_meta.get("wall_conc") not in (None, "-", "") else raw_conc,
            cfg.get("concrete_override_mpa"),
        )

        x_axes = merged["grid"]["x_axes"]
        y_axes = merged["grid"]["y_axes"]
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in x_axes}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in y_axes}

        x_min_grid = min(x_map.values()) if x_map else 0.0
        x_max_grid = max(x_map.values()) if x_map else 0.0
        y_min_grid = min(y_map.values()) if y_map else 0.0
        y_max_grid = max(y_map.values()) if y_map else 0.0

        # ------------------------------------------------------------------
        # Step A: 解析所有柱（记录理想锚点坐标与精确物理边界框）
        # ------------------------------------------------------------------
        raw_cols: list[dict[str, Any]] = []
        col_boxes: list[Polygon] = []
        for col in merged.get("columns", []):
            ckind = str(col.get("kind", "rc_column")).lower()
            if ckind == "masonry_tie_column" and not include_gz:
                continue
            # 剪力墙边缘暗柱/端柱已内嵌于剪力墙体，不得叠加为独立框架柱双计刚度
            if ckind in ("edge_member", "ybz", "gbz"):
                continue
            gx, gy = resolve_pt(col["grid_pos"], x_map, y_map)
            sec = col["section"]
            if sec.get("shape") == "circle":
                d = float(sec.get("diameter_mm", sec.get("d_mm", sec.get("b_mm", 500.0))))
                b = h = d
                s_idx = get_col_sec(3, 6, d, 0.0, str(col.get("id", "")))
                phys_cx, phys_cy = gx, gy
                poly = Point(gx, gy).buffer(0.5 * d, quad_segs=24)
            else:
                b = float(sec.get("b_mm", 500.0))
                h = float(sec.get("h_mm", b))
                wl = float(sec.get("west_mm", b * 0.5))
                wr = float(sec.get("east_mm", b * 0.5))
                hb = float(sec.get("south_mm", h * 0.5))
                ht = float(sec.get("north_mm", h * 0.5))
                s_idx = get_col_sec(1, 6, b, h, str(col.get("id", "")))
                phys_cx = gx + 0.5 * (wr - wl)
                phys_cy = gy + 0.5 * (ht - hb)
                poly = sbox(gx - wl, gy - hb, gx + wr, gy + ht)
            col_boxes.append(poly)
            raw_cols.append({
                "orig_id": str(col.get("id", "")),
                "kind": ckind,
                "anchor_xy": (gx, gy),
                "phys_center_xy": (phys_cx, phys_cy),
                "sect_idx": s_idx,
                "b_mm": b,
                "h_mm": h,
                "rotation": float(sec.get("rotation_deg", 0.0)),
                "hdiff_b_mm": int(round(float(col.get("hdiff_b_mm", 0)))),
                "phys_poly": poly,
            })

        # ------------------------------------------------------------------
        # Step B: 解析所有梁与承重墙的拓扑中心线（区分小偏心挂轴线 vs 大偏移独立次梁线）
        # ------------------------------------------------------------------
        topo_beam_reqs: list[dict[str, Any]] = []
        skipped_midstory_lines: list[LineString] = []
        for bm in merged.get("beams", []):
            if bm.get("separate_subplan"):
                continue
            cent = bm["centralized"]
            e_off_m = float(cent.get("elevation_offset_m") or 0.0)
            if abs(e_off_m) >= 0.45 and _is_midstory_stair_beam(bm) and not include_midstory_beams:
                # 记录被跳过的半层梯梁线段，以便在 Step E 同步清理仅承托该半层梁的悬空孤立短梯柱（如 TZ）
                if bm.get("start_grid") and bm.get("end_grid"):
                    sp0 = resolve_pt(bm["start_grid"], x_map, y_map)
                    sp1 = resolve_pt(bm["end_grid"], x_map, y_map)
                else:
                    al_s = bm["axis_line"]
                    off_s = float(al_s.get("offset_mm", 0.0))
                    if str(al_s["type"]) == "horizontal":
                        yv_s = y_map[str(al_s["axis"])] + off_s
                        sp0, sp1 = (x_map[str(al_s["from"])], yv_s), (x_map[str(al_s["to"])], yv_s)
                    else:
                        xv_s = x_map[str(al_s["axis"])] + off_s
                        sp0, sp1 = (xv_s, y_map[str(al_s["from"])]), (xv_s, y_map[str(al_s["to"])])
                if math.hypot(sp1[0] - sp0[0], sp1[1] - sp0[1]) >= 10.0:
                    skipped_midstory_lines.append(LineString([sp0, sp1]))
                continue

            b_mm = float(cent["b_mm"])
            h_mm = float(cent.get("h_mm", 400.0))
            hdiff_mm = int(round(e_off_m * 1000.0))
            ecc_thresh = max(0.6 * b_mm + 150.0, 400.0)

            if bm.get("start_grid") and bm.get("end_grid"):
                x0, y0 = resolve_pt(bm["start_grid"], x_map, y_map)
                x1, y1 = resolve_pt(bm["end_grid"], x_map, y_map)
                if math.hypot(x1 - x0, y1 - y0) < 10.0:
                    continue
                topo_p0, topo_p1 = (x0, y0), (x1, y1)
                shift_xy = (0.0, 0.0)
                phys_poly = make_strip_polygon((x0, y0), (x1, y1), b_mm, 0.0)
                topo_beam_reqs.append({
                    "orig_id": str(bm.get("id", "")),
                    "kind": str(bm.get("kind", "rc_frame_beam")),
                    "topo_p0": topo_p0,
                    "topo_p1": topo_p1,
                    "shift_xy": shift_xy,
                    "b_mm": b_mm,
                    "h_mm": h_mm,
                    "mat": 6,
                    "hdiff1": hdiff_mm,
                    "hdiff2": hdiff_mm,
                    "is_virtual": False,
                    "rebar": cent,
                    "phys_poly": phys_poly,
                })
            else:
                al = bm["axis_line"]
                orient = str(al["type"])
                off = float(al.get("offset_mm", 0.0))
                ext_s = float(al.get("extend_start_mm", 0.0))
                ext_e = float(al.get("extend_end_mm", 0.0))

                # 注意：<= 250mm 的端头外延通常是 render_dxf 用于齐平正交柱/边梁外皮的绘图延伸，
                # 仅当外延超出端柱/正交轴无轴线承接（如挑梁或 simple04 1/F+120 平台边）才保留拓扑节点延伸
                if orient == "horizontal":
                    y_axis_val = y_map[str(al["axis"])]
                    x_s_axis = x_map[str(al["from"])]
                    x_e_axis = x_map[str(al["to"])]
                    if x_s_axis > x_e_axis:
                        x_s_axis, x_e_axis = x_e_axis, x_s_axis
                        ext_s, ext_e = ext_e, ext_s
                    # 真实物理起止点（供布尔面积核验参考）
                    px0, py0 = x_s_axis - ext_s, y_axis_val + off
                    px1, py1 = x_e_axis + ext_e, y_axis_val + off
                    # 拓扑线起止 X：若 ext_s > 260mm（真悬挑）或起点无柱则保留外延，否则锚定在轴线交点！
                    tx0 = x_s_axis - ext_s if (ext_s > 260.0 or not any(math.hypot(c["anchor_xy"][0] - x_s_axis, c["anchor_xy"][1] - y_axis_val) <= 50.0 for c in raw_cols)) else x_s_axis
                    tx1 = x_e_axis + ext_e if (ext_e > 260.0 or not any(math.hypot(c["anchor_xy"][0] - x_e_axis, c["anchor_xy"][1] - y_axis_val) <= 50.0 for c in raw_cols)) else x_e_axis
                    if abs(off) <= ecc_thresh:
                        topo_y = y_axis_val
                        shift_xy = (0.0, off)
                    else:
                        phys_y = y_axis_val + off
                        # 若偏移梁实际紧贴某排不在主轴上的柱锚线（如 G+4900 柱配 G+5000/G+5100 外齐边梁），
                        # 吸附到该柱锚线并把残差写入 YJK Ecc，避免边梁脱开柱节点 100~200mm！
                        near_col_ys = [
                            c["anchor_xy"][1]
                            for c in raw_cols
                            if (min(tx0, tx1) - 80.0 <= c["anchor_xy"][0] <= max(tx0, tx1) + 80.0)
                            and abs(c["anchor_xy"][1] - phys_y) <= min(ecc_thresh, 300.0)
                        ]
                        if near_col_ys:
                            snapped_y = min(near_col_ys, key=lambda cy: abs(cy - phys_y))
                            topo_y = snapped_y
                            shift_xy = (0.0, phys_y - snapped_y)
                        else:
                            topo_y = phys_y
                            shift_xy = (0.0, 0.0)
                    topo_p0, topo_p1 = (tx0, topo_y), (tx1, topo_y)
                else:
                    x_axis_val = x_map[str(al["axis"])]
                    y_s_axis = y_map[str(al["from"])]
                    y_e_axis = y_map[str(al["to"])]
                    if y_s_axis > y_e_axis:
                        y_s_axis, y_e_axis = y_e_axis, y_s_axis
                        ext_s, ext_e = ext_e, ext_s
                    px0, py0 = x_axis_val + off, y_s_axis - ext_s
                    px1, py1 = x_axis_val + off, y_e_axis + ext_e
                    ty0 = y_s_axis - ext_s if (ext_s > 260.0 or not any(math.hypot(c["anchor_xy"][0] - x_axis_val, c["anchor_xy"][1] - y_s_axis) <= 50.0 for c in raw_cols)) else y_s_axis
                    ty1 = y_e_axis + ext_e if (ext_e > 260.0 or not any(math.hypot(c["anchor_xy"][0] - x_axis_val, c["anchor_xy"][1] - y_e_axis) <= 50.0 for c in raw_cols)) else y_e_axis
                    if abs(off) <= ecc_thresh:
                        topo_x = x_axis_val
                        shift_xy = (off, 0.0)
                    else:
                        phys_x = x_axis_val + off
                        near_col_xs = [
                            c["anchor_xy"][0]
                            for c in raw_cols
                            if (min(ty0, ty1) - 80.0 <= c["anchor_xy"][1] <= max(ty0, ty1) + 80.0)
                            and abs(c["anchor_xy"][0] - phys_x) <= min(ecc_thresh, 300.0)
                        ]
                        if near_col_xs:
                            snapped_x = min(near_col_xs, key=lambda cx: abs(cx - phys_x))
                            topo_x = snapped_x
                            shift_xy = (phys_x - snapped_x, 0.0)
                        else:
                            topo_x = phys_x
                            shift_xy = (0.0, 0.0)
                    topo_p0, topo_p1 = (topo_x, ty0), (topo_x, ty1)

                # 检查跨内变截面：注意 IR 中 spans[] 可能是稀疏原位标注列表（仅列出有特殊配筋/变截面的跨，其余跨继承集中标注 b_mm×h_mm）！
                # 因此必须以整根连续梁 [full_a, full_b] 为全集，抠出显式变截面子区间后，其余未覆盖子区间一律按集中标注 b_mm×h_mm 补齐，绝不漏跨！
                spans = bm.get("spans") or bm.get("in_situ_spans") or []
                override_intervals: list[tuple[float, float, float, float]] = []
                if spans and orient in ("horizontal", "vertical"):
                    for sp in spans:
                        sb, sh = b_mm, h_mm
                        sec_ov = str(sp.get("section_override") or "").strip()
                        m_ov = re.match(r"(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)", sec_ov)
                        if m_ov:
                            sb, sh = float(m_ov.group(1)), float(m_ov.group(2))
                        elif sp.get("b_mm") or sp.get("h_mm") or sp.get("section"):
                            sb = float(sp.get("b_mm") or (sp.get("section") or {}).get("b_mm") or b_mm)
                            sh = float(sp.get("h_mm") or (sp.get("section") or {}).get("h_mm") or h_mm)
                        else:
                            continue
                        if abs(sb - b_mm) < 0.5 and abs(sh - h_mm) < 0.5:
                            continue
                        if sp.get("from_axis") is not None and sp.get("to_axis") is not None:
                            if orient == "horizontal":
                                sx0 = x_map[str(sp["from_axis"])] + float(sp.get("from_offset_mm", 0.0))
                                sx1 = x_map[str(sp["to_axis"])] + float(sp.get("to_offset_mm", 0.0))
                                xa, xb = min(sx0, sx1), max(sx0, sx1)
                                if abs(xa - x_s_axis) < 1.0:
                                    xa = topo_p0[0]
                                if abs(xb - x_e_axis) < 1.0:
                                    xb = topo_p1[0]
                                if xb - xa >= 50.0:
                                    override_intervals.append((xa, xb, sb, sh))
                            else:
                                sy0 = y_map[str(sp["from_axis"])] + float(sp.get("from_offset_mm", 0.0))
                                sy1 = y_map[str(sp["to_axis"])] + float(sp.get("to_offset_mm", 0.0))
                                ya, yb = min(sy0, sy1), max(sy0, sy1)
                                if abs(ya - y_s_axis) < 1.0:
                                    ya = topo_p0[1]
                                if abs(yb - y_e_axis) < 1.0:
                                    yb = topo_p1[1]
                                if yb - ya >= 50.0:
                                    override_intervals.append((ya, yb, sb, sh))

                if override_intervals:
                    full_a = min(topo_p0[0], topo_p1[0]) if orient == "horizontal" else min(topo_p0[1], topo_p1[1])
                    full_b = max(topo_p0[0], topo_p1[0]) if orient == "horizontal" else max(topo_p0[1], topo_p1[1])
                    override_intervals.sort(key=lambda iv: iv[0])
                    final_pieces: list[tuple[float, float, float, float]] = []
                    cursor_pos = full_a
                    for oa, ob, sb, sh in override_intervals:
                        oa_c = max(full_a, oa)
                        ob_c = min(full_b, ob)
                        if ob_c - oa_c < 50.0:
                            continue
                        if oa_c - cursor_pos >= 50.0:
                            final_pieces.append((cursor_pos, oa_c, b_mm, h_mm))
                        final_pieces.append((oa_c, ob_c, sb, sh))
                        cursor_pos = max(cursor_pos, ob_c)
                    if full_b - cursor_pos >= 50.0:
                        final_pieces.append((cursor_pos, full_b, b_mm, h_mm))

                    for pa, pb, sb, sh in final_pieces:
                        sp0 = (pa, topo_p0[1]) if orient == "horizontal" else (topo_p0[0], pa)
                        sp1 = (pb, topo_p1[1]) if orient == "horizontal" else (topo_p1[0], pb)
                        topo_beam_reqs.append({
                            "orig_id": str(bm.get("id", "")),
                            "kind": str(bm.get("kind", "rc_frame_beam")),
                            "topo_p0": sp0,
                            "topo_p1": sp1,
                            "shift_xy": shift_xy,
                            "b_mm": sb,
                            "h_mm": sh,
                            "mat": 6,
                            "hdiff1": hdiff_mm,
                            "hdiff2": hdiff_mm,
                            "is_virtual": False,
                            "rebar": cent,
                            "phys_poly": make_strip_polygon(
                                (sp0[0] + shift_xy[0], sp0[1] + shift_xy[1]),
                                (sp1[0] + shift_xy[0], sp1[1] + shift_xy[1]),
                                sb,
                                0.0,
                            ),
                        })
                    continue

                if math.hypot(topo_p1[0] - topo_p0[0], topo_p1[1] - topo_p0[1]) < 10.0:
                    continue
                topo_beam_reqs.append({
                    "orig_id": str(bm.get("id", "")),
                    "kind": str(bm.get("kind", "rc_frame_beam")),
                    "topo_p0": topo_p0,
                    "topo_p1": topo_p1,
                    "shift_xy": shift_xy,
                    "b_mm": b_mm,
                    "h_mm": h_mm,
                    "mat": 6,
                    "hdiff1": hdiff_mm,
                    "hdiff2": hdiff_mm,
                    "is_virtual": False,
                    "rebar": cent,
                    "phys_poly": make_strip_polygon(
                        (topo_p0[0] + shift_xy[0], topo_p0[1] + shift_xy[1]),
                        (topo_p1[0] + shift_xy[0], topo_p1[1] + shift_xy[1]),
                        b_mm,
                        0.0,
                    ),
                })

        # 承重墙拓扑线与门窗洞口
        topo_wall_reqs: list[dict[str, Any]] = []
        for wall in merged.get("walls", []):
            p0 = resolve_pt(wall["start_grid"], x_map, y_map)
            p1 = resolve_pt(wall["end_grid"], x_map, y_map)
            L_w = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
            if L_w < 20.0:
                continue
            thick = float(wall.get("thickness_mm", 240.0))
            off = float(wall.get("offset_mm", 0.0))
            w_kind = str(wall.get("kind", "")).lower()
            if w_kind in ("shear_wall", "rc_wall", "retaining_wall") or w_kind.startswith("rc"):
                w_mat = 6
            elif w_kind in ("bearing_brick_wall", "masonry_wall", "brick_wall"):
                w_mat = 1
            else:
                w_mat = default_wall_mat
            dx_w, dy_w = p1[0] - p0[0], p1[1] - p0[1]
            sx_w, sy_w = (0.0, 1.0) if abs(dx_w) >= abs(dy_w) else (1.0, 0.0)
            if abs(dx_w) > 1.0 and abs(dy_w) > 1.0:
                sx_w, sy_w = -dy_w / L_w, dx_w / L_w

            ecc_thresh_w = max(0.6 * thick + 150.0, 400.0)
            if abs(off) <= ecc_thresh_w:
                tp0, tp1 = p0, p1
                shift_w = (sx_w * off, sy_w * off)
            else:
                tp0 = (p0[0] + sx_w * off, p0[1] + sy_w * off)
                tp1 = (p1[0] + sx_w * off, p1[1] + sy_w * off)
                shift_w = (0.0, 0.0)

            holes: list[dict[str, Any]] = []
            for op in wall.get("openings", []):
                ow = float(op["width_mm"])
                od = float(op["offset_mm"])
                center_dist = od if op.get("from_center", True) else (od + 0.5 * ow)
                ux_w, uy_w = dx_w / L_w, dy_w / L_w
                hole_cx = tp0[0] + ux_w * center_dist
                hole_cy = tp0[1] + uy_w * center_dist
                op_kind = str(op.get("kind", "window"))
                if op.get("height_mm") or op.get("h_mm"):
                    oh = float(op.get("height_mm") or op.get("h_mm"))
                    sill = float(op.get("sill_height_mm") or op.get("hdiff_mm") or (0.0 if op_kind == "door" else 900.0))
                else:
                    if op_kind == "door":
                        sill = 0.0
                        oh = min(2100.0, max(1000.0, story_h - 450.0))
                    else:
                        sill = min(900.0, max(0.0, story_h - 1600.0))
                        oh = min(1500.0, max(600.0, story_h - sill - 400.0))
                holes.append({
                    "center_xy": (hole_cx, hole_cy),
                    "width_mm": ow,
                    "height_mm": oh,
                    "hdiff_mm": int(round(sill)),
                })

            topo_wall_reqs.append({
                "orig_id": str(wall.get("id", "")),
                "topo_p0": tp0,
                "topo_p1": tp1,
                "shift_xy": shift_w,
                "thick_mm": thick,
                "mat": w_mat,
                "holes": holes,
                "phys_poly": make_strip_polygon(
                    (tp0[0] + shift_w[0], tp0[1] + shift_w[1]),
                    (tp1[0] + shift_w[0], tp1[1] + shift_w[1]),
                    thick,
                    0.0,
                ),
            })

        # ------------------------------------------------------------------
        # Step C: 解析 IR 楼板区域，并为无梁自由边自动补设 100×100 虚梁封边
        # ------------------------------------------------------------------
        resolved_slabs: list[dict[str, Any]] = []
        existing_struct_lines = [LineString([b["topo_p0"], b["topo_p1"]]) for b in topo_beam_reqs] + [
            LineString([w["topo_p0"], w["topo_p1"]]) for w in topo_wall_reqs
        ]
        existing_union = unary_union(existing_struct_lines) if existing_struct_lines else LineString()

        for sl in merged.get("slabs", []):
            bg = sl["boundary_grids"]
            sx0 = x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
            sx1 = x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
            sy0 = y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
            sy1 = y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
            if sx0 > sx1:
                sx0, sx1 = sx1, sx0
            if sy0 > sy1:
                sy0, sy1 = sy1, sy0
            if sx1 - sx0 < 50.0 or sy1 - sy0 < 50.0:
                continue

            sk = str(sl.get("kind", "cast_in_place"))
            spoly = sbox(sx0, sy0, sx1, sy1)
            resolved_slabs.append({
                "raw": sl,
                "kind": sk,
                "x0": sx0,
                "x1": sx1,
                "y0": sy0,
                "y1": sy1,
                "poly": spoly,
            })

            # 若现浇板显式声明了 free_edges，在该无梁边界补一根 100×100 虚梁（Mat=10）保证闭合房间
            if sk == "cast_in_place" and sl.get("free_edges"):
                # 对齐周边 200mm 内真实主次梁拓扑轴线坐标，使虚梁与两侧挑梁端点严丝合缝！
                vx0 = min((x_v for x_v in x_map.values() if abs(x_v - sx0) <= 200.0), key=lambda v: abs(v - sx0), default=sx0)
                vx1 = min((x_v for x_v in x_map.values() if abs(x_v - sx1) <= 200.0), key=lambda v: abs(v - sx1), default=sx1)
                vy0 = min((y_v for y_v in y_map.values() if abs(y_v - sy0) <= 200.0), key=lambda v: abs(v - sy0), default=sy0)
                vy1 = min((y_v for y_v in y_map.values() if abs(y_v - sy1) <= 200.0), key=lambda v: abs(v - sy1), default=sy1)
                edge_map = {
                    "top": ((vx0, sy1), (vx1, sy1)),
                    "bottom": ((vx0, sy0), (vx1, sy0)),
                    "left": ((sx0, vy0), (sx0, vy1)),
                    "right": ((sx1, vy0), (sx1, vy1)),
                }
                for fe in sl["free_edges"]:
                    if fe not in edge_map:
                        continue
                    ep0, ep1 = edge_map[fe]
                    cand = LineString([ep0, ep1])
                    if existing_union.is_empty or cand.difference(existing_union.buffer(80.0)).length > 0.4 * cand.length:
                        topo_beam_reqs.append({
                            "orig_id": f"VBEAM_{sl.get('id', 'SLAB')}_{fe}",
                            "kind": "virtual_beam",
                            "topo_p0": ep0,
                            "topo_p1": ep1,
                            "shift_xy": (0.0, 0.0),
                            "b_mm": 100.0,
                            "h_mm": 100.0,
                            "mat": 10,
                            "hdiff1": 0,
                            "hdiff2": 0,
                            "is_virtual": True,
                            "rebar": {},
                            "phys_poly": None,
                        })

        # ------------------------------------------------------------------
        # Step D: 平面直线图求交打断（Planar Graph Node & Grid Construction）
        # ------------------------------------------------------------------
        # 1. 构建全层参考轴线（tblAxis）：覆盖主轴线 + 承载梁/墙所在的直线
        axis_defs: list[dict[str, Any]] = []
        if x_max_grid > x_min_grid:
            for ya in y_axes:
                yv = float(ya["coord_mm"])
                axis_defs.append({"p0": (x_min_grid, yv), "p1": (x_max_grid, yv), "label": str(ya["label"])})
        if y_max_grid > y_min_grid:
            for xa in x_axes:
                xv = float(xa["coord_mm"])
                axis_defs.append({"p0": (xv, y_min_grid), "p1": (xv, y_max_grid), "label": str(xa["label"])})

        # 收集需要参与拓扑网格切分的全部构件线段（梁 + 墙）
        member_lines: list[LineString] = []
        for req in topo_beam_reqs:
            member_lines.append(LineString([req["topo_p0"], req["topo_p1"]]))
        for req in topo_wall_reqs:
            member_lines.append(LineString([req["topo_p0"], req["topo_p1"]]))

        # 使用 shapely unary_union 自动在所有交点精确打断线段
        noded_geom = unary_union(member_lines) if member_lines else MultiLineString()
        raw_segs: list[LineString] = []
        if isinstance(noded_geom, LineString):
            if noded_geom.length >= 5.0:
                raw_segs.append(noded_geom)
        elif hasattr(noded_geom, "geoms"):
            for g in noded_geom.geoms:
                if isinstance(g, LineString) and g.length >= 5.0:
                    raw_segs.append(g)

        # 节点池（带 2D 空间网格哈希，O(1) 归并容差查询！）
        joints: list[dict[str, Any]] = []
        jt_cell = max(snap_tol * 2.0, 50.0)
        jt_buckets: dict[tuple[int, int], list[int]] = {}

        def find_or_add_joint(x: float, y: float, hdiff: int = 0) -> int:
            cx_k, cy_k = int(math.floor(x / jt_cell)), int(math.floor(y / jt_cell))
            for dx_k in (-1, 0, 1):
                for dy_k in (-1, 0, 1):
                    for j_idx in jt_buckets.get((cx_k + dx_k, cy_k + dy_k), ()):
                        j = joints[j_idx]
                        if math.hypot(j["x_mm"] - x, j["y_mm"] - y) <= snap_tol:
                            return j_idx
            idx = len(joints)
            rx, ry = round(float(x), 3), round(float(y), 3)
            joints.append({
                "idx": idx,
                "x_mm": rx,
                "y_mm": ry,
                "hdiff_mm": int(hdiff),
            })
            jt_buckets.setdefault((cx_k, cy_k), []).append(idx)
            return idx

        # 先把所有柱的轴网锚点注册为精确节点，保证柱位坐标 0.000mm 不漂移
        for c in raw_cols:
            c["jt_idx"] = find_or_add_joint(c["anchor_xy"][0], c["anchor_xy"][1], 0)

        # 注册主轴线（tblAxis）+ 建坐标索引（O(1) 匹配水平/竖向轴线！）
        axes: list[dict[str, Any]] = []
        h_axes_by_y: dict[int, list[int]] = {}
        v_axes_by_x: dict[int, list[int]] = {}
        diag_axes: list[int] = []

        def _index_axis(ax_rec: dict[str, Any]) -> None:
            p1, p2 = ax_rec["p1"], ax_rec["p2"]
            if abs(p2[1] - p1[1]) <= 1.0:
                yk = int(round(0.5 * (p1[1] + p2[1]) / jt_cell))
                h_axes_by_y.setdefault(yk, []).append(ax_rec["idx"])
            elif abs(p2[0] - p1[0]) <= 1.0:
                xk = int(round(0.5 * (p1[0] + p2[0]) / jt_cell))
                v_axes_by_x.setdefault(xk, []).append(ax_rec["idx"])
            else:
                diag_axes.append(ax_rec["idx"])

        for ad in axis_defs:
            p0_c, p1_c = _canonical_pt_order(ad["p0"], ad["p1"])
            j1 = find_or_add_joint(p0_c[0], p0_c[1], 0)
            j2 = find_or_add_joint(p1_c[0], p1_c[1], 0)
            if j1 != j2:
                ap1 = (joints[j1]["x_mm"], joints[j1]["y_mm"])
                ap2 = (joints[j2]["x_mm"], joints[j2]["y_mm"])
                ax_rec = {
                    "idx": len(axes),
                    "jt1_idx": j1,
                    "jt2_idx": j2,
                    "label": ad["label"],
                    "p1": ap1,
                    "p2": ap2,
                    "line": LineString([ap1, ap2]),
                }
                axes.append(ax_rec)
                _index_axis(ax_rec)

        # 注册打断后的全部网格段（tblGrid），若不属于已有主轴线则补建一条辅助轴线以满足 tblGrid.AxisID 外键
        grids: list[dict[str, Any]] = []
        grid_by_pair: dict[tuple[int, int], int] = {}

        def _pt_seg_dist(px: float, py: float, a: tuple[float, float], b: tuple[float, float]) -> float:
            dx_s, dy_s = b[0] - a[0], b[1] - a[1]
            l2 = dx_s * dx_s + dy_s * dy_s
            if l2 < 1e-6:
                return math.hypot(px - a[0], py - a[1])
            t = max(0.0, min(1.0, ((px - a[0]) * dx_s + (py - a[1]) * dy_s) / l2))
            return math.hypot(px - (a[0] + t * dx_s), py - (a[1] + t * dy_s))

        def find_matching_axis(j1: int, j2: int) -> int:
            p1_xy = (joints[j1]["x_mm"], joints[j1]["y_mm"])
            p2_xy = (joints[j2]["x_mm"], joints[j2]["y_mm"])
            cand_idxs: list[int] = []
            if abs(p2_xy[1] - p1_xy[1]) <= 1.0:
                yk = int(round(0.5 * (p1_xy[1] + p2_xy[1]) / jt_cell))
                for dk in (-1, 0, 1):
                    cand_idxs.extend(h_axes_by_y.get(yk + dk, ()))
            elif abs(p2_xy[0] - p1_xy[0]) <= 1.0:
                xk = int(round(0.5 * (p1_xy[0] + p2_xy[0]) / jt_cell))
                for dk in (-1, 0, 1):
                    cand_idxs.extend(v_axes_by_x.get(xk + dk, ()))
            cand_idxs.extend(diag_axes)
            for ax_i in cand_idxs:
                ax = axes[ax_i]
                if (_pt_seg_dist(p1_xy[0], p1_xy[1], ax["p1"], ax["p2"]) <= snap_tol
                        and _pt_seg_dist(p2_xy[0], p2_xy[1], ax["p1"], ax["p2"]) <= snap_tol):
                    return ax_i
            new_ax_idx = len(axes)
            ax_rec = {
                "idx": new_ax_idx,
                "jt1_idx": j1,
                "jt2_idx": j2,
                "label": "",
                "p1": p1_xy,
                "p2": p2_xy,
                "line": LineString([p1_xy, p2_xy]),
            }
            axes.append(ax_rec)
            _index_axis(ax_rec)
            return new_ax_idx

        # 中间支承柱切分（带快速 bbox 过滤）
        split_segs: list[LineString] = []
        for seg in raw_segs:
            sxmin, symin, sxmax, symax = seg.bounds
            seg_len = seg.length
            cuts: list[tuple[float, tuple[float, float]]] = []
            for c in raw_cols:
                cx_a, cy_a = c["anchor_xy"]
                if not (sxmin - snap_tol <= cx_a <= sxmax + snap_tol and symin - snap_tol <= cy_a <= symax + snap_tol):
                    continue
                cpt = Point(cx_a, cy_a)
                if seg.distance(cpt) <= snap_tol:
                    proj_d = seg.project(cpt)
                    if snap_tol < proj_d < seg_len - snap_tol:
                        cuts.append((proj_d, (cx_a, cy_a)))
            if not cuts:
                split_segs.append(seg)
            else:
                cuts.sort(key=lambda item: item[0])
                pts_chain = [seg.coords[0]] + [pt for _, pt in cuts] + [seg.coords[-1]]
                for idx_p in range(len(pts_chain) - 1):
                    pa, pb = pts_chain[idx_p], pts_chain[idx_p + 1]
                    if math.hypot(pb[0] - pa[0], pb[1] - pa[1]) >= 5.0:
                        split_segs.append(LineString([pa, pb]))
        raw_segs = split_segs

        for seg in raw_segs:
            coords = list(seg.coords)
            p_start, p_end = _canonical_pt_order(coords[0], coords[-1])
            j1 = find_or_add_joint(p_start[0], p_start[1], 0)
            j2 = find_or_add_joint(p_end[0], p_end[1], 0)
            if j1 == j2:
                continue
            # 再次按最终节点坐标做标准朝向排序
            pt1 = (joints[j1]["x_mm"], joints[j1]["y_mm"])
            pt2 = (joints[j2]["x_mm"], joints[j2]["y_mm"])
            c1, c2 = _canonical_pt_order(pt1, pt2)
            if c1 != pt1:
                j1, j2 = j2, j1
                pt1, pt2 = c1, c2
            pair_key = (j1, j2)
            if pair_key in grid_by_pair:
                continue
            ax_idx = find_matching_axis(j1, j2)
            g_idx = len(grids)
            grid_by_pair[pair_key] = g_idx
            grids.append({
                "idx": g_idx,
                "jt1_idx": j1,
                "jt2_idx": j2,
                "axis_idx": ax_idx,
                "p1_xy": pt1,
                "p2_xy": pt2,
                "mid_pt": Point(0.5 * (pt1[0] + pt2[0]), 0.5 * (pt1[1] + pt2[1])),
                "length_mm": math.hypot(pt2[0] - pt1[0], pt2[1] - pt1[1]),
                "line": LineString([pt1, pt2]),
            })

        # ------------------------------------------------------------------
        # Step E: 将柱、梁、墙、墙洞绑定到切分后的节点与网格段
        # ------------------------------------------------------------------
        story_cols: list[dict[str, Any]] = []
        for c in raw_cols:
            j = joints[c["jt_idx"]]
            ecc_x = int(round(c["phys_center_xy"][0] - j["x_mm"]))
            ecc_y = int(round(c["phys_center_xy"][1] - j["y_mm"]))
            story_cols.append({
                "idx": len(story_cols),
                "orig_id": c["orig_id"],
                "kind": c["kind"],
                "jt_idx": c["jt_idx"],
                "sect_idx": c["sect_idx"],
                "ecc_x_mm": ecc_x,
                "ecc_y_mm": ecc_y,
                "rotation_deg": c["rotation"],
                "hdiff_b_mm": int(c.get("hdiff_b_mm", 0)),
                "concrete_mpa": col_conc_mpa if col_conc_mpa != beam_conc_mpa else None,
                "phys_poly": c["phys_poly"],
            })

        def match_grids_along_line(p0: tuple[float, float], p1: tuple[float, float]) -> list[dict[str, Any]]:
            dx_r, dy_r = p1[0] - p0[0], p1[1] - p0[1]
            L_r = math.hypot(dx_r, dy_r)
            if L_r < 1e-3:
                return []
            ux_r, uy_r = dx_r / L_r, dy_r / L_r
            tol = snap_tol + 5.0
            rx0, rx1 = min(p0[0], p1[0]) - tol, max(p0[0], p1[0]) + tol
            ry0, ry1 = min(p0[1], p1[1]) - tol, max(p0[1], p1[1]) + tol
            matched = []
            for g in grids:
                gp1, gp2 = g["p1_xy"], g["p2_xy"]
                mx = 0.5 * (gp1[0] + gp2[0])
                my = 0.5 * (gp1[1] + gp2[1])
                if not (rx0 <= mx <= rx1 and ry0 <= my <= ry1):
                    continue
                if _pt_seg_dist(mx, my, p0, p1) > tol:
                    continue
                # Verify grid midpoint lies inside [0, L_r] projection (prevents neighbor-span overshoot)
                proj_m = (mx - p0[0]) * ux_r + (my - p0[1]) * uy_r
                if proj_m < -tol or proj_m > L_r + tol:
                    continue
                gx = (gp2[0] - gp1[0]) / max(g["length_mm"], 1e-3)
                gy = (gp2[1] - gp1[1]) / max(g["length_mm"], 1e-3)
                if abs(ux_r * gx + uy_r * gy) >= 0.985:
                    matched.append(g)
            return matched

        story_walls: list[dict[str, Any]] = []
        story_wall_holes: list[dict[str, Any]] = []
        wall_occupied_grids: set[int] = set()

        for wreq in topo_wall_reqs:
            w_sec_idx = get_wall_sec(wreq["mat"], wreq["thick_mm"], wreq["orig_id"])
            sub_grids = match_grids_along_line(wreq["topo_p0"], wreq["topo_p1"])
            for g in sub_grids:
                if g["idx"] in wall_occupied_grids:
                    continue
                wall_occupied_grids.add(g["idx"])
                ecc_w = compute_yjk_ecc(g["p1_xy"], g["p2_xy"], wreq["shift_xy"])
                story_walls.append({
                    "idx": len(story_walls),
                    "orig_id": wreq["orig_id"],
                    "grid_idx": g["idx"],
                    "sect_idx": w_sec_idx,
                    "ecc_mm": ecc_w,
                    "hdiff1_mm": 0,
                    "hdiff2_mm": 0,
                    "concrete_mpa": wall_conc_mpa if (wreq["mat"] == 6 and wall_conc_mpa != beam_conc_mpa) else None,
                    "phys_poly": make_strip_polygon(
                        *reconstruct_shifted_endpoints(g["p1_xy"], g["p2_xy"], ecc_w),
                        wreq["thick_mm"],
                        0.0,
                    ),
                })

            # 映射墙洞到所属子网格段（YJK 规范：Ecc=0 居中，Ecc=1 靠左，>1 为左距；严格防洞宽越界）
            for h_op in wreq["holes"]:
                h_pt = Point(h_op["center_xy"])
                best_g = min(sub_grids, key=lambda gg: gg["line"].distance(h_pt), default=None)
                if best_g is not None and best_g["line"].distance(h_pt) <= snap_tol + 30.0:
                    g_len = float(best_g["length_mm"])
                    ow_eff = min(float(h_op["width_mm"]), max(200.0, g_len - 20.0))
                    dist_along = math.hypot(
                        h_op["center_xy"][0] - best_g["p1_xy"][0],
                        h_op["center_xy"][1] - best_g["p1_xy"][1],
                    )
                    raw_left = max(0.0, min(g_len - ow_eff, dist_along - 0.5 * ow_eff))
                    left_dist = int(round(raw_left))
                    # 靠左须写 1（严禁写 0，因 YJK 中 Ecc=0 表示居中，会把靠左门窗洞瞬移到墙中点！）
                    ecc_val = 1 if left_dist <= 10 else left_dist
                    wh_def = get_wall_hole_def(ow_eff, h_op["height_mm"])
                    story_wall_holes.append({
                        "idx": len(story_wall_holes),
                        "grid_idx": best_g["idx"],
                        "sect_idx": wh_def,
                        "ecc_mm": ecc_val,
                        "hdiff_mm": h_op["hdiff_mm"],
                    })

        story_beams: list[dict[str, Any]] = []
        beam_occupied_grids: set[int] = set()
        # 优先布置实梁（主梁优先于次梁优先于虚梁），同一网格段不重复叠梁
        priority_order = {"rc_frame_beam": 0, "cantilever_beam": 1, "rc_secondary_beam": 2, "virtual_beam": 9}
        for breq in sorted(topo_beam_reqs, key=lambda r: priority_order.get(r["kind"], 5)):
            b_sec_idx = get_beam_sec(1, breq["mat"], breq["b_mm"], breq["h_mm"], breq["orig_id"])
            sub_grids = match_grids_along_line(breq["topo_p0"], breq["topo_p1"])
            for g in sub_grids:
                # 若该网格已有实墙且当前梁仅为同宽圈梁/虚梁，避免墙梁同网格重叠报错
                if g["idx"] in beam_occupied_grids:
                    continue
                if g["idx"] in wall_occupied_grids and breq["is_virtual"]:
                    continue
                beam_occupied_grids.add(g["idx"])
                ecc_b = compute_yjk_ecc(g["p1_xy"], g["p2_xy"], breq["shift_xy"])
                story_beams.append({
                    "idx": len(story_beams),
                    "orig_id": breq["orig_id"],
                    "kind": breq["kind"],
                    "is_virtual": breq["is_virtual"],
                    "grid_idx": g["idx"],
                    "sect_idx": b_sec_idx,
                    "ecc_mm": ecc_b,
                    "hdiff1_mm": breq["hdiff1"],
                    "hdiff2_mm": breq["hdiff2"],
                    "rebar": breq["rebar"],
                    "phys_poly": None if breq["is_virtual"] else make_strip_polygon(
                        *reconstruct_shifted_endpoints(g["p1_xy"], g["p2_xy"], ecc_b),
                        breq["b_mm"],
                        0.0,
                    ),
                })

        # 针对半层梯梁与独立梯柱（TZ）做三维节点标高协同修正：
        # 1) 若未开启 include_midstory_beams：若某柱所在节点无任何本层梁/墙相连，且恰好位于已跳过的半层梯梁上，
        #    则同步剔除该半层短梯柱，避免在有限元模型中残留无拉结的悬臂孤立柱；
        # 2) 若开启了 include_midstory_beams：按 01.ydb 实测规范，若某节点无墙且所连梁端均为同一负标高偏移 target_z，
        #    则将节点 tblJoint.HDiff 设为 target_z（自动压低短梯柱顶标高），并将相连梁端相对偏移归零（target_z - joint.hdiff）。
        jt_wall_count: dict[int, int] = {j["idx"]: 0 for j in joints}
        for wl in story_walls:
            gg = grids[wl["grid_idx"]]
            jt_wall_count[gg["jt1_idx"]] += 1
            jt_wall_count[gg["jt2_idx"]] += 1

        jt_beam_targets: dict[int, list[int]] = {j["idx"]: [] for j in joints}
        for bm in story_beams:
            gg = grids[bm["grid_idx"]]
            jt_beam_targets[gg["jt1_idx"]].append(int(bm["hdiff1_mm"]))
            jt_beam_targets[gg["jt2_idx"]].append(int(bm["hdiff2_mm"]))

        if not include_midstory_beams and skipped_midstory_lines:
            filtered_cols: list[dict[str, Any]] = []
            removed_tz_names: list[str] = []
            for sc in story_cols:
                j_id = sc["jt_idx"]
                cid_u = str(sc.get("orig_id", "")).strip().upper()
                is_stair_col = (sc.get("kind") == "stair_column") or cid_u.startswith("TZ") or ("梯柱" in cid_u)
                if is_stair_col and jt_wall_count[j_id] == 0 and len(jt_beam_targets[j_id]) == 0:
                    j_pt = Point(joints[j_id]["x_mm"], joints[j_id]["y_mm"])
                    if any(sl_ln.distance(j_pt) <= snap_tol + 60.0 for sl_ln in skipped_midstory_lines):
                        removed_tz_names.append(f"{st['story_name']}:{sc['orig_id']}")
                        continue
                sc["idx"] = len(filtered_cols)
                filtered_cols.append(sc)
            story_cols = filtered_cols
            if removed_tz_names:
                diag["approximations"].append({
                    "item": "半层梯梁附属孤立短梯柱剔除",
                    "original": ", ".join(removed_tz_names),
                    "applied": "随半层梯梁同步跳过（防悬臂孤立柱）",
                    "notice": f"由于默认跳过半层休息平台梯梁，已同步跳过仅承托半层梁的室外/休息平台短梯柱（{', '.join(removed_tz_names)}），防止模型出现顶面自由无拉结的悬臂孤立柱。",
                    "how_to_modify": "如需连同半层梯梁与降标高短梯柱一并建入，可在建模命令添加 `--include-midstory-beams`。",
                })
        elif include_midstory_beams:
            for j in joints:
                jid = j["idx"]
                t_list = jt_beam_targets[jid]
                if jt_wall_count[jid] == 0 and t_list and all(t == t_list[0] and t != 0 for t in t_list):
                    j["hdiff_mm"] = t_list[0]
            for bm in story_beams:
                gg = grids[bm["grid_idx"]]
                bm["hdiff1_mm"] = int(bm["hdiff1_mm"]) - int(joints[gg["jt1_idx"]]["hdiff_mm"])
                bm["hdiff2_mm"] = int(bm["hdiff2_mm"]) - int(joints[gg["jt2_idx"]]["hdiff_mm"])

        # ------------------------------------------------------------------
        # Step F: 闭合网格多边形自动搜板（shapely.ops.polygonize）与属性映射
        # ------------------------------------------------------------------
        active_grid_Ids = wall_occupied_grids | beam_occupied_grids
        active_lines = [grids[g_idx]["line"] for g_idx in sorted(active_grid_Ids)]
        room_polys = list(polygonize(active_lines)) if active_lines else []

        story_slabs: list[dict[str, Any]] = []
        story_slab_holes: list[dict[str, Any]] = []

        for rpoly in room_polys:
            if rpoly.area < 2.0e5:  # 过滤 < 0.2 m² 极小畸形缝隙格
                continue
            rep_pt = rpoly.representative_point()

            # 匹配外环对应的有序网格序列
            ext_coords = list(rpoly.exterior.coords)
            ring_grid_indices: list[int] = []
            ring_vertices: list[tuple[float, float]] = []
            valid_ring = True
            for k_edge in range(len(ext_coords) - 1):
                ea, eb = ext_coords[k_edge], ext_coords[k_edge + 1]
                j_a = find_or_add_joint(ea[0], ea[1])
                j_b = find_or_add_joint(eb[0], eb[1])
                pair = (j_a, j_b) if (j_a, j_b) in grid_by_pair else (j_b, j_a)
                if pair not in grid_by_pair:
                    valid_ring = False
                    break
                ring_grid_indices.append(grid_by_pair[pair])
                ring_vertices.append((joints[j_a]["x_mm"], joints[j_a]["y_mm"]))
            if not valid_ring or len(ring_grid_indices) < 3:
                continue

            # 在 IR slabs[] 中高速数值匹配覆盖此房间代表点的板定义（按最小面积优先 + 开洞优先，彻底根治 98s O(N²) buffer 瓶颈！）
            rx_p, ry_p = float(rep_pt.x), float(rep_pt.y)
            cand_hits: list[tuple[int, float, dict[str, Any]]] = []
            for sl_cand in resolved_slabs:
                if (sl_cand["x0"] - 40.0 <= rx_p <= sl_cand["x1"] + 40.0) and (sl_cand["y0"] - 40.0 <= ry_p <= sl_cand["y1"] + 40.0):
                    is_open_prio = 0 if sl_cand["kind"] in ("opening", "stair_flight", "escalator") else 1
                    area_c = max(1.0, (sl_cand["x1"] - sl_cand["x0"]) * (sl_cand["y1"] - sl_cand["y0"]))
                    cand_hits.append((is_open_prio, area_c, sl_cand))
            matched_sl = min(cand_hits, key=lambda t: (t[1], t[0]))[2] if cand_hits else None

            cx_r, cy_r = float(rpoly.centroid.x), float(rpoly.centroid.y)
            if matched_sl is None:
                # 室外采光井、凹口或未布板中庭 -> 全房间洞口
                room_is_hole = 1
                thick_mm = 0
                cc_mm = 0
                trans_way = 0
                is_ykb = False
            else:
                sk = matched_sl["kind"]
                raw_sl = matched_sl["raw"]
                if sk in ("opening", "stair_flight", "escalator"):
                    room_is_hole = 1
                    thick_mm = 0
                    cc_mm = 0
                    trans_way = 0
                    is_ykb = False
                elif sk == "precast_ykb":
                    room_is_hole = 0
                    thick_mm = int(raw_sl.get("thickness_mm") or default_slab_thick)
                    cc_mm = int(round(float(raw_sl.get("elevation_offset_m") or 0.0) * 1000.0))
                    sdir = str(raw_sl.get("span_dir", "y")).lower()
                    # YJK TransWay: 0=双向导荷, 1=单向沿X导荷, 2=单向沿Y导荷
                    trans_way = 1 if sdir == "x" else 2
                    is_ykb = True
                else:
                    room_is_hole = 0
                    thick_mm = int(raw_sl.get("thickness_mm") or default_slab_thick)
                    cc_mm = int(round(float(raw_sl.get("elevation_offset_m") or 0.0) * 1000.0))
                    trans_way = 0
                    is_ykb = False

            slab_idx = len(story_slabs)
            story_slabs.append({
                "idx": slab_idx,
                "grid_indices": ring_grid_indices,
                "vertices_xy": ring_vertices,
                "xc_mm": round(cx_r, 3),
                "yc_mm": round(cy_r, 3),
                "room_is_hole": room_is_hole,
                "thickness_mm": thick_mm,
                "cc_mm": cc_mm,
                "dead_kn_m2": 9999.0,  # 9999 表示跟随标准层默认占位荷载（荷载精细推导留待二期）
                "live_kn_m2": 9999.0,
                "trans_way": trans_way,
                "is_precast_ykb": is_ykb,
                "is_rect": 1 if len(ring_grid_indices) == 4 else 0,
            })

            # 检查是否有严格落在本实心大板内部的局部小开洞（无梁围合板洞 -> tblSlabHole）
            if room_is_hole == 0:
                for sl_cand in resolved_slabs:
                    if sl_cand["kind"] in ("opening", "escalator", "stair_flight") and rpoly.buffer(-50.0).contains(sl_cand["poly"].centroid):
                        if sl_cand["poly"].area < 0.85 * rpoly.area:
                            bw = sl_cand["x1"] - sl_cand["x0"]
                            bh = sl_cand["y1"] - sl_cand["y0"]
                            hcx = 0.5 * (sl_cand["x0"] + sl_cand["x1"])
                            hcy = 0.5 * (sl_cand["y0"] + sl_cand["y1"])
                            sh_def = get_slab_hole_def(bw, bh)
                            near_j = min(joints, key=lambda jj: math.hypot(jj["x_mm"] - hcx, jj["y_mm"] - hcy))
                            story_slab_holes.append({
                                "idx": len(story_slab_holes),
                                "slab_idx": slab_idx,
                                "sect_idx": sh_def,
                                "jt_idx": near_j["idx"],
                                "ecc_x_mm": int(round(hcx - near_j["x_mm"])),
                                "ecc_y_mm": int(round(hcy - near_j["y_mm"])),
                            })

        normalized_stories.append({
            "story_no": st["story_no"],
            "story_name": st["story_name"],
            "source_floor_ids": st["source_floor_ids"],
            "level_b_mm": st["level_b_mm"],
            "top_elev_mm": st["top_elev_mm"],
            "height_mm": story_h,
            "default_slab_thick_mm": default_slab_thick,
            "col_conc_mpa": col_conc_mpa,
            "beam_conc_mpa": beam_conc_mpa,
            "wall_conc_mpa": wall_conc_mpa,
            "main_rebar_code": main_rebar_code,
            "stirrup_rebar_code": stirrup_rebar_code,
            "mortar_m10": mortar_m10,
            "brick_mu10": brick_mu10,
            "joints": joints,
            "axes": [{k: v for k, v in ax.items() if k != "line"} for ax in axes],
            "grids": [{k: v for k, v in gr.items() if k not in ("line", "mid_pt")} for gr in grids],
            "columns": story_cols,
            "beams": story_beams,
            "walls": story_walls,
            "wall_holes": story_wall_holes,
            "slabs": story_slabs,
            "slab_holes": story_slab_holes,
        })

    # 总体计算参数标准化（结构体系、抗震、风压）
    seis = meta.get("seismic") or {}
    wind = meta.get("wind") or cfg.get("wind") or {}
    has_walls = any(len(s["walls"]) > 0 for s in normalized_stories)
    has_cols = any(len(s["columns"]) > 0 for s in normalized_stories)
    if default_wall_mat == 1 and has_walls:
        yjk_sys_code = "10105"  # 砌体结构（若 YJK 版本差异也可在软件总信息切换）
    elif has_walls and has_cols:
        yjk_sys_code = "10102"  # 框架-剪力墙结构
    elif has_walls:
        yjk_sys_code = "10103"  # 剪力墙结构
    else:
        yjk_sys_code = "10101"  # 框架结构

    return {
        "project_name": str(meta.get("project_name", "老图转三维结构模型")),
        "design_date": str(meta.get("design_date", "")),
        "structural_system_cn": str(meta.get("structural_system_cn", "")),
        "yjk_system_code": yjk_sys_code,
        "calc_params": {
            "seismic_intensity": int(seis.get("intensity") or 7),
            "pga_g": float(seis.get("pga_g") or 0.10),
            "seismic_group": str(seis.get("seismic_group") or "1"),
            "site_class": str(seis.get("site_class") or "II"),
            "frame_seismic_grade": str(seis.get("frame_seismic_grade") or "3"),
            "wall_seismic_grade": str(seis.get("wall_seismic_grade") or seis.get("frame_seismic_grade") or "3"),
            "damping_ratio": 0.05,
            "wind_w0_kn_m2": float(cfg.get("wind_w0_kn_m2", wind.get("w0_kn_m2", 0.40))),
            "wind_roughness": str(cfg.get("wind_roughness", wind.get("roughness_class", "B"))).upper(),
        },
        "col_sections": col_sections,
        "beam_sections": beam_sections,
        "wall_sections": wall_sections,
        "wall_hole_defs": wall_hole_defs,
        "slab_hole_defs": slab_hole_defs,
        "stories": normalized_stories,
        "diagnostics": diag,
    }


def serialize_normalized_model(model: dict[str, Any]) -> dict[str, Any]:
    """剥离不可 JSON 序列化的 shapely Polygon 对象，供保存 JSON 或跨进程传递给 PKPM/YJK Agent。"""
    out = dict(model)
    clean_stories = []
    for st in model["stories"]:
        st_copy = dict(st)
        st_copy["columns"] = [{k: v for k, v in c.items() if k != "phys_poly"} for c in st["columns"]]
        st_copy["beams"] = [{k: v for k, v in b.items() if k != "phys_poly"} for b in st["beams"]]
        st_copy["walls"] = [{k: v for k, v in w.items() if k != "phys_poly"} for w in st["walls"]]
        clean_stories.append(st_copy)
    out["stories"] = clean_stories
    return out


def format_diagnostics_markdown(diag: dict[str, Any]) -> str:
    """将建模预检诊断格式化为面向工程师交互对齐的清晰中文报告。"""
    lines = [
        f"# 三维结构建模预检与交互对齐清单 — {diag['project_name']}",
        "",
        f"- **原图年代 / 结构体系**：{diag['design_date'] or '未注明'} | {diag['structural_system_cn'] or '未注明'}",
        f"- **识别上部自然层数**：{diag['upper_story_count']} 层（已按规范跳过基础层；复杂房间与隔墙荷载首期暂不推导）",
        "",
        "## 一、上部结构竖向组装预览",
        "| 自然层号 | 对应原平面图 | 层底标高 (m) | 层顶标高 (m) | 结构层高 (mm) |",
        "| :---: | :--- | :---: | :---: | :---: |",
    ]
    for s in diag["stories_preview"]:
        lines.append(
            f"| {s['story_no']} | `{s['story_name']}` | {s['level_b_m']:+.3f} | {s['top_elev_m']:+.3f} | {s['height_mm']} |"
        )

    mp = diag["materials_preview"]
    sp = diag["seismic_and_wind_preview"]
    lines.extend([
        "",
        "## 二、材料与计算总参数预览",
        f"- **混凝土标号**：原图 `{mp['original_concrete'] or '未注明'}` → 拟入模标准档 **`{mp['applied_concrete']}`**",
        f"- **钢筋级别**：{mp['rebar_mapping']}",
        f"- **钢筋说明**：{mp['rebar_note']}",
        f"- **抗震参数**：设防烈度 `{sp['intensity']}度` (`{sp['pga_g']}g`) | 设计地震分组 `{sp['seismic_group']}` | 场地类别 `{sp['site_class']}` | 框架抗震等级 `{sp['frame_seismic_grade']}`",
        f"- **风荷载参数**：基本风压 `w0 = {sp['wind_w0_kn_m2']} kN/m²` | 地面粗糙度 `{sp['wind_roughness']}类`",
    ])

    if diag["approximations"]:
        lines.extend(["", "## 三、近似取值与简化项强制告知（方便后续在软件内修改）"])
        for idx, ap in enumerate(diag["approximations"], 1):
            lines.append(f"{idx}. **{ap['item']}**：原图 `{ap['original']}` → 建模采用 **`{ap['applied']}`**")
            lines.append(f"   - *原因说明*：{ap['notice']}")
            lines.append(f"   - *如何修改*：{ap['how_to_modify']}")

    if diag["findings"]:
        lines.extend(["", "## 四、需沟通确认的图纸问题与建模口径（请逐项确认后再执行建模）"])
        for idx, fd in enumerate(diag["findings"], 1):
            lines.append(f"{idx}. **[{fd['severity']}] `{fd['code']}`**：{fd['message']}")
            for opt in fd.get("options") or []:
                lines.append(f"   - {opt}")

    lines.extend(["", "## 五、可选建模技术路线（四选一）"])
    for rc in diag["route_choices"]:
        lines.append(f"- {rc}")

    return "\n".join(lines) + "\n"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="上部结构三维建模预检诊断与几何拓扑归一化内核")
    parser.add_argument("ir_json", help="输入结构语义 IR JSON 路径")
    parser.add_argument("--diagnose", action="store_true", help="运行建模前预检诊断并输出工程师对齐清单")
    parser.add_argument("--base-elev-m", type=float, default=None, help="显式指定首层柱底（嵌固端）标高（m）")
    parser.add_argument("--concrete-mpa", type=int, default=None, help="显式覆盖混凝土标准强度等级（如 15/20/25/30）")
    parser.add_argument("--wind-w0", type=float, default=None, help="显式指定基本风压 w0 (kN/m2)")
    parser.add_argument("--wind-roughness", type=str, default=None, help="显式指定地面粗糙度类别 (A/B/C/D)")
    parser.add_argument("--include-gz", action="store_true", help="将砌体构造柱 GZ 一并作为节点柱建入模型")
    parser.add_argument("--include-midstory-beams", action="store_true", help="将半层休息平台梯梁等大偏移层间梁并入标准层")
    parser.add_argument("--out-json", type=str, default=None, help="导出诊断 JSON 或归一化三维模型 JSON 路径")
    args = parser.parse_args()

    ir_path = Path(args.ir_json)
    with ir_path.open("r", encoding="utf-8") as f:
        ir = json.load(f)

    cfg: dict[str, Any] = {}
    if args.base_elev_m is not None:
        cfg["base_elevation_m"] = args.base_elev_m
    if args.concrete_mpa is not None:
        cfg["concrete_override_mpa"] = args.concrete_mpa
    if args.wind_w0 is not None:
        cfg["wind_w0_kn_m2"] = args.wind_w0
    if args.wind_roughness is not None:
        cfg["wind_roughness"] = args.wind_roughness
    if args.include_gz:
        cfg["include_gz_columns"] = True
    if args.include_midstory_beams:
        cfg["include_midstory_beams"] = True

    if args.diagnose:
        diag = diagnose_ir_for_modeling(ir, cfg)
        print(format_diagnostics_markdown(diag))
        if args.out_json:
            out_p = Path(args.out_json)
            out_p.parent.mkdir(parents=True, exist_ok=True)
            out_p.write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    norm = build_normalized_model(ir, cfg)
    clean_norm = serialize_normalized_model(norm)
    if args.out_json:
        out_p = Path(args.out_json)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(clean_norm, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已导出归一化上部结构三维模型 JSON -> {out_p}（共 {len(clean_norm['stories'])} 个上部自然层）")
    else:
        for s in clean_norm["stories"]:
            print(
                f"Story {s['story_no']} ({s['story_name']}): H={s['height_mm']}mm, "
                f"joints={len(s['joints'])}, grids={len(s['grids'])}, "
                f"cols={len(s['columns'])}, beams={len(s['beams'])}, walls={len(s['walls'])}, slabs={len(s['slabs'])}"
            )


if __name__ == "__main__":
    main()
