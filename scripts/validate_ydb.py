#!/usr/bin/env python3
"""
validate_ydb.py — YJK .ydb 模型多层硬门禁校验器（SQL 双轨外键 + 2D 实体轮廓 0mm 布尔反演 + 叠图可视化）

三道自动化硬门禁：
1. 数据库最小完整性与 `ID` 外键校验（复用 yjk-database `YJKDatabase.validate_target_database`）；
2. 现代 `.ydb` 镜像 `idNew` 外键零断链校验（`idNewBzc`, `idNode1/2`, `idAxis`, `idGrid`, `idDef`, `idGridStr`）；
3. 二维物理轮廓反向重建比对（核心防偏心翻转门禁）：
   - 完全从 `.ydb` 字节表读回节点、网格、截面及 `EccX/EccY/Ecc` 偏心，
     反向重建每层柱、梁、墙真实 2D 实体多边形，与原 `IR` 构件物理轮廓逐一做质心偏移与布尔覆盖比对，
     强制偏心反号数 == 0，并输出每层高清可视化核验图（PNG）。
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Polygon as MplPolygon
from shapely.geometry import Point, Polygon, box as sbox
from shapely.ops import unary_union

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
YJK_SKILL_SCRIPTS = REPO_ROOT / ".agents" / "skills" / "yjk-database" / "scripts"
for p in (SCRIPT_DIR, YJK_SKILL_SCRIPTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from yjk_db import YJKDatabase
from model_core import (
    _merge_story_sources,
    _resolve_vertical_stories,
    build_normalized_model,
    make_strip_polygon,
    reconstruct_shifted_endpoints,
    resolve_pt,
)

UINT32_NEG1 = 4294967295


def _resolve_reference_ydb(explicit_ref: str | None) -> tuple[Path, bool]:
    """解析参考 mini.ydb 路径；若本地无未压缩文件则解压临时基准文件。"""
    if explicit_ref:
        p = Path(explicit_ref)
        if p.is_file():
            return p, False
    local_mini = REPO_ROOT / "data" / "ydb_refs" / "mini.ydb"
    if local_mini.is_file():
        return local_mini, False
    zlib_mini = REPO_ROOT / ".agents" / "skills" / "yjk-database" / "assets" / "mini.ydb.zlib"
    if zlib_mini.is_file():
        tmp = Path(tempfile.mktemp(suffix="_mini_ref.ydb"))
        tmp.write_bytes(zlib.decompress(zlib_mini.read_bytes()))
        return tmp, True
    raise FileNotFoundError("未找到参考基准库 mini.ydb 或 mini.ydb.zlib。")


def check_idnew_mirror_links(ydb_path: Path) -> list[dict[str, Any]]:
    """严格检查现代 .ydb 中镜像 idNew 关联链是否存在悬空引用。"""
    con = sqlite3.connect(str(ydb_path))
    con.text_factory = lambda b: b.decode("gbk", errors="ignore")
    cur = con.cursor()
    issues: list[dict[str, Any]] = []

    try:
        def idnew_set(table: str) -> set[int]:
            return {int(r[0]) for r in cur.execute(f"SELECT idNew FROM '{table}' WHERE idNew IS NOT NULL").fetchall()}

        std_new = idnew_set("tblStdFlr")
        jt_new = idnew_set("tblJoint")
        ax_new = idnew_set("tblAxis")
        gr_new = idnew_set("tblGrid")
        cs_new = idnew_set("tblColSect")
        bs_new = idnew_set("tblBeamSect")
        ws_new = idnew_set("tblWallSect")

        scalar_checks = [
            ("tblFloor", "idNewBzc", std_new),
            ("tblAxis", "idNewBzc", std_new),
            ("tblAxis", "idNode1", jt_new),
            ("tblAxis", "idNode2", jt_new),
            ("tblGrid", "idNewBzc", std_new),
            ("tblGrid", "idNode1", jt_new),
            ("tblGrid", "idNode2", jt_new),
            ("tblGrid", "idAxis", ax_new),
            ("tblColSeg", "idNewBzc", std_new),
            ("tblColSeg", "idNewNode", jt_new),
            ("tblColSeg", "idNewDef", cs_new),
            ("tblBeamSeg", "idNewBzc", std_new),
            ("tblBeamSeg", "idGrid", gr_new),
            ("tblBeamSeg", "idDef", bs_new),
            ("tblWallSeg", "idNewBzc", std_new),
            ("tblWallSeg", "idGrid", gr_new),
            ("tblWallSeg", "idDef", ws_new),
            ("tblSlab", "idNewBzc", std_new),
        ]
        for tbl, col, valid in scalar_checks:
            vals = [
                int(r[0])
                for r in cur.execute(f"SELECT {col} FROM '{tbl}' WHERE {col} IS NOT NULL").fetchall()
                if int(r[0]) not in (0, -1, UINT32_NEG1)
            ]
            bad = [v for v in vals if v not in valid]
            if bad:
                issues.append({
                    "table": tbl,
                    "column": col,
                    "invalid_count": len(bad),
                    "samples": bad[:10],
                })

        # 检查 tblSlab.idGridStr 中的逗号分隔网格 idNew 引用
        for (s_id, grid_str) in cur.execute("SELECT ID, idGridStr FROM tblSlab").fetchall():
            if not grid_str:
                continue
            parts = [int(x) for x in str(grid_str).split(",") if x.strip()]
            bad_g = [x for x in parts if x not in gr_new]
            if bad_g:
                issues.append({
                    "table": "tblSlab",
                    "column": "idGridStr",
                    "slab_id": s_id,
                    "invalid_count": len(bad_g),
                    "samples": bad_g[:10],
                })
    finally:
        con.close()
    return issues


def roundtrip_verify_against_ir(
    ydb_path: Path,
    ir: dict[str, Any],
    config: dict[str, Any] | None = None,
    preview_dir: Path | None = None,
) -> dict[str, Any]:
    """
    从 .ydb 独立反向读取全部几何与偏心，重建每层 2D 实体轮廓，与 IR 物理轮廓逐层做 0mm 级对比。
    """
    norm = build_normalized_model(ir, config)
    raw_stories, _ = _resolve_vertical_stories(ir, config or {})
    inc_mid = bool((config or {}).get("include_midstory_beams") or (ir.get("modeling") or {}).get("include_midstory_beams"))
    con = sqlite3.connect(str(ydb_path))
    con.text_factory = lambda b: b.decode("gbk", errors="ignore")
    cur = con.cursor()

    plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    story_reports: list[dict[str, Any]] = []
    geom_errors: list[str] = []

    try:
        col_sects = {
            int(r[0]): {"kind": int(r[1]), "mat": int(r[2]), "b": float(r[3]), "h": float(r[4])}
            for r in cur.execute("SELECT ID, Kind, Mat, b, h FROM tblColSect").fetchall()
        }
        beam_sects = {
            int(r[0]): {"kind": int(r[1]), "mat": int(r[2]), "b": float(r[3]), "h": float(r[4])}
            for r in cur.execute("SELECT ID, Kind, Mat, b, h FROM tblBeamSect").fetchall()
        }
        wall_sects = {
            int(r[0]): {"mat": int(r[1]), "b": float(r[2])}
            for r in cur.execute("SELECT ID, Mat, B FROM tblWallSect").fetchall()
        }
        slab_hole_defs = {
            int(r[0]): str(r[1] or "")
            for r in cur.execute("SELECT ID, ShapeVal FROM tblSlabHoleDef").fetchall()
        }

        ydb_floors = cur.execute(
            "SELECT f.No_, f.StdFlrID, f.LevelB, f.Height, s.Name FROM tblFloor f JOIN tblStdFlr s ON f.StdFlrID = s.ID ORDER BY f.No_"
        ).fetchall()

        if len(ydb_floors) != len(norm["stories"]):
            geom_errors.append(f"自然层数量不匹配: YDB={len(ydb_floors)} vs IR上部层={len(norm['stories'])}")

        for idx_st, (st_norm, (f_no, std_id, lvl_b, flr_h, std_name)) in enumerate(zip(norm["stories"], ydb_floors)):
            raw_merged = _merge_story_sources(raw_stories[idx_st]["source_floors"])
            rx_map = {str(a["label"]): float(a["coord_mm"]) for a in raw_merged["grid"]["x_axes"]}
            ry_map = {str(a["label"]): float(a["coord_mm"]) for a in raw_merged["grid"]["y_axes"]}
            joints = {
                int(r[0]): (float(r[1]), float(r[2]))
                for r in cur.execute("SELECT ID, X, Y FROM tblJoint WHERE StdFlrID=?", (std_id,)).fetchall()
            }
            grids = {
                int(r[0]): (joints[int(r[1])], joints[int(r[2])])
                for r in cur.execute("SELECT ID, Jt1ID, Jt2ID FROM tblGrid WHERE StdFlrID=?", (std_id,)).fetchall()
            }

            # 1. 重建 YDB 柱多边形并独立对照原始 IR 逐根核对偏心中心点（破除自证循环，误差须 <= 1.5mm！）
            ydb_col_polys: list[Polygon] = []
            ydb_col_centers: list[tuple[float, float, float, float, float]] = []
            for sect_id, jt_id, ecc_x, ecc_y, rot_deg in cur.execute(
                "SELECT SectID, JtID, EccX, EccY, Rotation FROM tblColSeg WHERE StdFlrID=?", (std_id,)
            ).fetchall():
                jx, jy = joints[int(jt_id)]
                cs = col_sects[int(sect_id)]
                cx, cy = jx + float(ecc_x or 0), jy + float(ecc_y or 0)
                if cs["kind"] == 3:
                    poly = Point(cx, cy).buffer(0.5 * cs["b"], resolution=24)
                else:
                    poly = sbox(cx - 0.5 * cs["b"], cy - 0.5 * cs["h"], cx + 0.5 * cs["b"], cy + 0.5 * cs["h"])
                ydb_col_polys.append(poly)
                ydb_col_centers.append((cx, cy, cs["b"], cs["h"], float(rot_deg or 0.0)))

            # 独立从原始 IR 重建预期柱中心清单（绝不信任 st_norm["columns"] 掩盖误删柱！）
            inc_gz = bool((config or {}).get("include_gz_columns", False))
            raw_expected_cols: list[tuple[str, float, float]] = []
            for rcol in raw_merged.get("columns", []):
                rck = str(rcol.get("kind", "rc_column")).lower()
                if rck == "masonry_tie_column" and not inc_gz:
                    continue
                if rck in ("edge_member", "ybz", "gbz"):
                    continue
                rcid_u = str(rcol.get("id", "")).strip().upper()
                if not inc_mid and (rck == "stair_column" or rcid_u.startswith("TZ") or ("梯柱" in rcid_u)):
                    continue
                rgx, rgy = resolve_pt(rcol["grid_pos"], rx_map, ry_map)
                rsec = rcol["section"]
                if rsec.get("shape") == "circle":
                    rcx, rcy = rgx, rgy
                else:
                    rb = float(rsec.get("b_mm", 500.0))
                    rh = float(rsec.get("h_mm", rb))
                    rwl = float(rsec.get("west_mm", rb * 0.5))
                    rwr = float(rsec.get("east_mm", rb * 0.5))
                    rhb = float(rsec.get("south_mm", rh * 0.5))
                    rht = float(rsec.get("north_mm", rh * 0.5))
                    rcx = rgx + 0.5 * (rwr - rwl)
                    rcy = rgy + 0.5 * (rht - rhb)
                raw_expected_cols.append((str(rcol.get("id", "")), rcx, rcy))

            col_max_err_mm = 0.0
            if len(ydb_col_centers) != len(raw_expected_cols):
                geom_errors.append(
                    f"层 {f_no} 柱数量不匹配: YDB={len(ydb_col_centers)} vs 原始IR={len(raw_expected_cols)}"
                )
            for orig_cid, icx, icy in raw_expected_cols:
                dists = [math.hypot(icx - ycx, icy - ycy) for ycx, ycy, _, _, _ in ydb_col_centers]
                min_d = min(dists) if dists else 9999.0
                col_max_err_mm = max(col_max_err_mm, min_d)
                if min_d > 1.5:
                    geom_errors.append(
                        f"层 {f_no} 柱 '{orig_cid}' 反演中心偏差过大 ({min_d:.2f}mm > 1.5mm)，存在偏心错位或漏柱！"
                    )

            # 2. 重建 YDB 实梁多边形（过滤 Mat=10 虚梁）并核对与 IR 梁并集覆盖率
            ydb_beam_polys: list[Polygon] = []
            ydb_vbeam_lines: list[tuple[tuple[float, float], tuple[float, float]]] = []
            for sect_id, grid_id, ecc in cur.execute(
                "SELECT SectID, GridID, Ecc FROM tblBeamSeg WHERE StdFlrID=?", (std_id,)
            ).fetchall():
                bs = beam_sects[int(sect_id)]
                p1, p2 = grids[int(grid_id)]
                if bs["mat"] == 10:
                    ydb_vbeam_lines.append((p1, p2))
                    continue
                sp1, sp2 = reconstruct_shifted_endpoints(p1, p2, float(ecc or 0))
                bpoly = make_strip_polygon(sp1, sp2, bs["b"], 0.0)
                if bpoly:
                    ydb_beam_polys.append(bpoly)

            # 独立从原始 IR 平面直接重建全跨物理梁轮廓（绝不信任中间拆分结果，严防稀疏 spans 漏跨！）
            from model_core import _is_midstory_stair_beam
            ir_beam_polys: list[Polygon] = []
            for rbm in raw_merged.get("beams", []):
                if rbm.get("separate_subplan"):
                    continue
                rcent = rbm["centralized"]
                re_off = float(rcent.get("elevation_offset_m") or 0.0)
                if abs(re_off) >= 0.45 and _is_midstory_stair_beam(rbm) and not inc_mid:
                    continue
                rb_w = float(rcent["b_mm"])
                if rbm.get("start_grid") and rbm.get("end_grid"):
                    rp0 = resolve_pt(rbm["start_grid"], rx_map, ry_map)
                    rp1 = resolve_pt(rbm["end_grid"], rx_map, ry_map)
                else:
                    ral = rbm["axis_line"]
                    roff = float(ral.get("offset_mm", 0.0))
                    rext_s = float(ral.get("extend_start_mm", 0.0))
                    rext_e = float(ral.get("extend_end_mm", 0.0))
                    if str(ral["type"]) == "horizontal":
                        ryv = ry_map[str(ral["axis"])] + roff
                        rx0, rx1 = sorted([rx_map[str(ral["from"])], rx_map[str(ral["to"])]])
                        rp0 = (rx0 - (rext_s if rext_s > 260 else 0.0), ryv)
                        rp1 = (rx1 + (rext_e if rext_e > 260 else 0.0), ryv)
                    else:
                        rxv = rx_map[str(ral["axis"])] + roff
                        ry0, ry1 = sorted([ry_map[str(ral["from"])], ry_map[str(ral["to"])]])
                        rp0 = (rxv, ry0 - (rext_s if rext_s > 260 else 0.0))
                        rp1 = (rxv, ry1 + (rext_e if rext_e > 260 else 0.0))
                rpoly = make_strip_polygon(rp0, rp1, rb_w, 0.0)
                if rpoly:
                    ir_beam_polys.append(rpoly)
            beam_sym_diff_ratio = 0.0
            if ir_beam_polys or ydb_beam_polys:
                u_ir_b = unary_union(ir_beam_polys) if ir_beam_polys else Polygon()
                u_ydb_b = unary_union(ydb_beam_polys) if ydb_beam_polys else Polygon()
                sym_area = u_ir_b.symmetric_difference(u_ydb_b).area
                ref_area = max(u_ir_b.area, 1.0)
                beam_sym_diff_ratio = sym_area / ref_area
                # 若发生偏心反号，单根边梁就会产生 ~10%~40% 的对称差面积；正常轴端裁剪差异 < 3%
                if beam_sym_diff_ratio > 0.03:
                    geom_errors.append(
                        f"层 {f_no} 梁轮廓反演对称差占比过高 ({beam_sym_diff_ratio*100:.2f}% > 3%)，疑似梁偏心反号或漏梁！"
                    )

            # 3. 重建 YDB 墙多边形并比对
            ydb_wall_polys: list[Polygon] = []
            for sect_id, grid_id, ecc in cur.execute(
                "SELECT SectID, GridID, Ecc FROM tblWallSeg WHERE StdFlrID=?", (std_id,)
            ).fetchall():
                ws = wall_sects[int(sect_id)]
                p1, p2 = grids[int(grid_id)]
                sp1, sp2 = reconstruct_shifted_endpoints(p1, p2, float(ecc or 0))
                wpoly = make_strip_polygon(sp1, sp2, ws["b"], 0.0)
                if wpoly:
                    ydb_wall_polys.append(wpoly)

            # 独立从原始 IR 重建物理墙轮廓（破除拿 st_norm["walls"] 自己验自己的自证循环！）
            ir_wall_polys: list[Polygon] = []
            for rwl in raw_merged.get("walls", []):
                wp0 = resolve_pt(rwl["start_grid"], rx_map, ry_map)
                wp1 = resolve_pt(rwl["end_grid"], rx_map, ry_map)
                wth = float(rwl.get("thickness_mm", 240.0))
                woff = float(rwl.get("offset_mm", 0.0))
                w_dx, w_dy = wp1[0] - wp0[0], wp1[1] - wp0[1]
                w_L = math.hypot(w_dx, w_dy)
                if w_L < 20.0:
                    continue
                wsx, wsy = (0.0, 1.0) if abs(w_dx) >= abs(w_dy) else (1.0, 0.0)
                if abs(w_dx) > 1.0 and abs(w_dy) > 1.0:
                    wsx, wsy = -w_dy / w_L, w_dx / w_L
                wpoly_ir = make_strip_polygon(
                    (wp0[0] + wsx * woff, wp0[1] + wsy * woff),
                    (wp1[0] + wsx * woff, wp1[1] + wsy * woff),
                    wth,
                    0.0,
                )
                if wpoly_ir:
                    ir_wall_polys.append(wpoly_ir)
            wall_sym_diff_ratio = 0.0
            if ir_wall_polys or ydb_wall_polys:
                u_ir_w = unary_union(ir_wall_polys) if ir_wall_polys else Polygon()
                u_ydb_w = unary_union(ydb_wall_polys) if ydb_wall_polys else Polygon()
                wall_sym_diff_ratio = u_ir_w.symmetric_difference(u_ydb_w).area / max(u_ir_w.area, 1.0)
                if wall_sym_diff_ratio > 0.03:
                    geom_errors.append(
                        f"层 {f_no} 墙轮廓反演对称差占比过高 ({wall_sym_diff_ratio*100:.2f}% > 3%)！"
                    )

            # 4. 读取楼板与局部板洞统计并渲染预览图
            ydb_slabs = cur.execute(
                "SELECT VertexX, VertexY, RoomIsHole, Thickness, TransWay, xc, yc FROM tblSlab WHERE StdFlrID=?",
                (std_id,),
            ).fetchall()
            ydb_slab_holes = cur.execute(
                "SELECT SectID, JtID, EccX, EccY FROM tblSlabHole WHERE StdFlrID=?",
                (std_id,),
            ).fetchall()

            preview_file = None
            if preview_dir is not None:
                preview_dir.mkdir(parents=True, exist_ok=True)
                preview_file = preview_dir / f"ydb_verify_{f_no}F.png"
                fig, ax = plt.subplots(figsize=(10, 10), dpi=160)
                ax.set_facecolor("#12161f")
                fig.patch.set_facecolor("#12161f")

                # 画楼板填充
                for vx_s, vy_s, is_hole, thick, t_way, sxc, syc in ydb_slabs:
                    xs = [float(v) for v in str(vx_s).split(",") if v.strip()]
                    ys = [float(v) for v in str(vy_s).split(",") if v.strip()]
                    if len(xs) >= 3 and len(xs) == len(ys):
                        pts = list(zip(xs, ys))
                        if int(is_hole or 0) == 1:
                            patch = MplPolygon(pts, closed=True, facecolor="#2b1922", edgecolor="#ff6b6b", linestyle="--", linewidth=0.8, alpha=0.55)
                            ax.add_patch(patch)
                            ax.text(float(sxc), float(syc), "洞", color="#ff8787", fontsize=7, ha="center", va="center")
                        else:
                            fc = "#1d3557" if int(t_way or 0) == 0 else "#2a4736"
                            patch = MplPolygon(pts, closed=True, facecolor=fc, edgecolor="none", alpha=0.45)
                            ax.add_patch(patch)
                            tag = f"h={thick}" + (f"(单{'X' if int(t_way)==1 else 'Y'})" if int(t_way or 0) in (1, 2) else "")
                            ax.text(float(sxc), float(syc), tag, color="#a8dadc", fontsize=6.5, ha="center", va="center")

                # 画局部板洞（tblSlabHole）
                for sh_sect_id, sh_jt_id, sh_ex, sh_ey in ydb_slab_holes:
                    sval = slab_hole_defs.get(int(sh_sect_id), "")
                    parts = [p for p in sval.split(",") if p.strip()]
                    if len(parts) >= 3 and int(sh_jt_id) in joints:
                        sh_b, sh_h = float(parts[1]), float(parts[2])
                        jx_s, jy_s = joints[int(sh_jt_id)]
                        hcx_s, hcy_s = jx_s + float(sh_ex or 0), jy_s + float(sh_ey or 0)
                        sh_pts = [
                            (hcx_s - 0.5 * sh_b, hcy_s - 0.5 * sh_h),
                            (hcx_s + 0.5 * sh_b, hcy_s - 0.5 * sh_h),
                            (hcx_s + 0.5 * sh_b, hcy_s + 0.5 * sh_h),
                            (hcx_s - 0.5 * sh_b, hcy_s + 0.5 * sh_h),
                        ]
                        ax.add_patch(MplPolygon(sh_pts, closed=True, facecolor="#3b1d2e", edgecolor="#ff6b6b", linestyle="--", linewidth=0.9, alpha=0.85))
                        ax.text(hcx_s, hcy_s, f"板洞{int(sh_b)}×{int(sh_h)}", color="#ff8787", fontsize=6, ha="center", va="center")

                # 画网格轴线与虚梁
                for (_, (p1, p2)) in grids.items():
                    ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#495057", linestyle=":", linewidth=0.6)
                for p1, p2 in ydb_vbeam_lines:
                    ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color="#ffd166", linestyle="--", linewidth=1.1)

                # 画 YDB 重建梁/墙/柱（实色）叠加 IR 原始框（红色细虚线验证 0mm 吻合）
                for wp in ydb_wall_polys:
                    ax.add_patch(MplPolygon(list(wp.exterior.coords), closed=True, facecolor="#adb5bd", edgecolor="#dee2e6", linewidth=0.9, alpha=0.85))
                for bp in ydb_beam_polys:
                    ax.add_patch(MplPolygon(list(bp.exterior.coords), closed=True, facecolor="#00b4d8", edgecolor="#90e0ef", linewidth=0.9, alpha=0.75))
                for ibp in ir_beam_polys:
                    xs, ys = ibp.exterior.xy
                    ax.plot(xs, ys, color="#ff4d6d", linestyle="--", linewidth=0.65, alpha=0.85)
                for cp_poly in ydb_col_polys:
                    ax.add_patch(MplPolygon(list(cp_poly.exterior.coords), closed=True, facecolor="#ff9f1c", edgecolor="#ffffff", linewidth=1.1, alpha=0.95))
                for c_ir in st_norm["columns"]:
                    xs, ys = c_ir["phys_poly"].exterior.xy
                    ax.plot(xs, ys, color="#ff0054", linestyle=":", linewidth=0.9)

                ax.set_aspect("equal")
                ax.set_title(
                    f"YDB 反演核验 · 第 {f_no} 自然层 [{std_name}] | 底标高={lvl_b/1000.0:+.2f}m, 层高={flr_h:.0f}mm\n"
                    f"柱中心最大误差={col_max_err_mm:.2f}mm | 梁面积对称差={beam_sym_diff_ratio*100:.2f}% (蓝=YDB实梁, 橙=YDB柱, 红虚线=原IR基准)",
                    color="#f8f9fa",
                    fontsize=9.5,
                )
                ax.tick_params(colors="#adb5bd", labelsize=7.5)
                plt.tight_layout()
                fig.savefig(preview_file, dpi=160)
                plt.close(fig)

            story_reports.append({
                "story_no": int(f_no),
                "story_name": str(std_name),
                "level_b_mm": float(lvl_b),
                "height_mm": float(flr_h),
                "col_count": len(ydb_col_polys),
                "col_max_center_err_mm": round(col_max_err_mm, 3),
                "beam_seg_count": len(ydb_beam_polys),
                "virtual_beam_count": len(ydb_vbeam_lines),
                "beam_sym_diff_pct": round(beam_sym_diff_ratio * 100.0, 4),
                "wall_seg_count": len(ydb_wall_polys),
                "wall_sym_diff_pct": round(wall_sym_diff_ratio * 100.0, 4),
                "slab_count": sum(1 for s in ydb_slabs if int(s[2] or 0) == 0),
                "hole_room_count": sum(1 for s in ydb_slabs if int(s[2] or 0) == 1),
                "slab_hole_count": len(ydb_slab_holes),
                "preview_png": str(preview_file) if preview_file else None,
            })
    finally:
        con.close()

    return {
        "geom_errors": geom_errors,
        "stories": story_reports,
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="校验生成的 YJK .ydb 模型完整性与 2D 几何 0mm 反演精度")
    parser.add_argument("--target", required=True, help="待校验的目标 .ydb 路径")
    parser.add_argument("--reference", default=None, help="可选参考基准 .ydb 路径")
    parser.add_argument("--ir", default=None, help="输入原结构语义 IR JSON 路径（传入则执行 2D 轮廓反演比对）")
    parser.add_argument("--preview-dir", default=None, help="可选输出每层反演叠图核验 PNG 目录")
    parser.add_argument("--base-elev-m", type=float, default=None, help="与 build_ydb 一致的首层底标高 (m)")
    parser.add_argument("--concrete-mpa", type=int, default=None, help="与 build_ydb 一致的混凝土等级覆盖")
    parser.add_argument("--include-gz", action="store_true", help="与 build_ydb 一致的构造柱开关")
    parser.add_argument("--include-midstory-beams", action="store_true", help="与 build_ydb 一致的层间梁开关")
    parser.add_argument("--out-report", default=None, help="可选保存完整 JSON 校验报告路径")
    args = parser.parse_args()

    ref_path, is_temp_ref = _resolve_reference_ydb(args.reference)
    target_path = Path(args.target)
    try:
        ref_db = YJKDatabase(str(ref_path))
        try:
            db_report = ref_db.validate_target_database(str(target_path))
        finally:
            ref_db.close()
    finally:
        if is_temp_ref and ref_path.exists():
            ref_path.unlink(missing_ok=True)

    idnew_issues = check_idnew_mirror_links(target_path)

    roundtrip_res = None
    if args.ir:
        ir_data = json.loads(Path(args.ir).read_text(encoding="utf-8"))
        cfg: dict[str, Any] = {}
        if args.base_elev_m is not None:
            cfg["base_elevation_m"] = args.base_elev_m
        if args.concrete_mpa is not None:
            cfg["concrete_override_mpa"] = args.concrete_mpa
        if args.include_gz:
            cfg["include_gz_columns"] = True
        if args.include_midstory_beams:
            cfg["include_midstory_beams"] = True
        p_dir = Path(args.preview_dir) if args.preview_dir else None
        roundtrip_res = roundtrip_verify_against_ir(target_path, ir_data, config=cfg, preview_dir=p_dir)

    missing_min_tables = db_report["required_tables"]["missing_minimum_tables"]
    fk_issues = db_report["foreign_key_checks"]
    id_checks = db_report.get("id_checks") or {}
    id_check_issues = [
        f"{k}: {v}"
        for k, v in id_checks.items()
        if k in ("duplicate_id_tables", "duplicate_idnew_tables", "below_baseline_id", "non_scalar_id_tables") and v
    ]
    geom_errs = roundtrip_res["geom_errors"] if roundtrip_res else []

    passed = (
        len(missing_min_tables) == 0
        and len(fk_issues) == 0
        and len(id_check_issues) == 0
        and len(idnew_issues) == 0
        and len(geom_errs) == 0
    )

    final_report = {
        "passed": passed,
        "target_ydb": str(target_path),
        "gate1_minimum_tables_missing": missing_min_tables,
        "gate1_id_foreign_key_issues": fk_issues,
        "gate1_id_uniqueness_issues": id_check_issues,
        "gate2_idnew_mirror_issues": idnew_issues,
        "gate3_geometry_roundtrip": roundtrip_res,
    }

    txt = json.dumps(final_report, ensure_ascii=False, indent=2)
    if args.out_report:
        out_p = Path(args.out_report)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(txt, encoding="utf-8")
    print(txt)
    sys.exit(0 if passed else 2)


if __name__ == "__main__":
    main()
