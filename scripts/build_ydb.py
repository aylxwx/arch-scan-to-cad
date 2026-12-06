#!/usr/bin/env python3
"""
build_ydb.py — 路线 1：从结构语义 IR（经共用内核 model_core）离线生成标准盈建科 .ydb 模型

工程铁律：
1. 严格以官方空白模型 `mini.ydb`（支持 `data/ydb_refs/mini.ydb` 或内置 `mini.ydb.zlib` 跨机零依赖解压）为底板；
2. 同步写入 `ID` 外键体系与镜像 `idNew` 外键体系（空引用写 `4294967295`）；
3. `tblStdFlrPara` 混凝土强度严格按实测 `×10`（如 C20 -> 200，C30 -> 300）并与 `tblStdFlr.Para` 同步；
4. `tblProjectPara` 仅更新已实测核实的明文标量计算参数（抗震烈度/分组/场地/抗震等级、基本风压/粗糙度、结构体系、最大 ID），绝不触碰随层数变长的 C++ 二进制 BLOB；
5. 自动同步输出《三维建模交付与近似参数告知单》（`*_manifest.md`），清晰告知历史材料近似取值及修改位置。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import sys
import zlib
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from model_core import build_normalized_model


UINT32_NEG1 = 4294967295


def prepare_template_ydb(out_path: Path, explicit_template: str | None = None) -> Path:
    """准备干净的 mini.ydb 空白底板（跨设备兼容：优先本地文件，缺失时自动从仓库内置 30KB .zlib 解压）。"""
    out_path.parent.mkdir(parents=True, exist_ok=True)
    if explicit_template:
        tpl = Path(explicit_template)
        if not tpl.is_file():
            raise FileNotFoundError(f"指定的模板库不存在: {tpl}")
        shutil.copy2(tpl, out_path)
        return out_path

    local_mini = REPO_ROOT / "data" / "ydb_refs" / "mini.ydb"
    if local_mini.is_file():
        shutil.copy2(local_mini, out_path)
        return out_path

    zlib_mini = REPO_ROOT / ".agents" / "skills" / "yjk-database" / "assets" / "mini.ydb.zlib"
    if zlib_mini.is_file():
        raw = zlib.decompress(zlib_mini.read_bytes())
        out_path.write_bytes(raw)
        return out_path

    raise FileNotFoundError("未找到 mini.ydb 或 mini.ydb.zlib 空白模板，请检查 .agents/skills/yjk-database/assets/。")


class DualIdAllocator:
    """统一管理 YJK .ydb 全局递增的 ID 与 idNew。"""

    def __init__(self, start_id: int = 1100, start_idnew: int = 50) -> None:
        self._cur_id = start_id
        self._cur_idnew = start_idnew

    def next_pair(self) -> tuple[int, int]:
        i, n = self._cur_id, self._cur_idnew
        self._cur_id += 1
        self._cur_idnew += 1
        return i, n

    @property
    def max_id(self) -> int:
        return self._cur_id - 1


def _build_stdflr_para_rows_and_str(st: dict[str, Any]) -> tuple[list[tuple[int, Any]], str]:
    """
    构造单个标准层的 26 条 tblStdFlrPara 记录（Kind 0..25）及对应的 tblStdFlr.Para 35 段逗号串。
    实测单位：混凝土等级 ×10（C30=300），砂浆 M×10，砌块 MU×10，钢筋枚举 1=HPB300/2=HRB335/3=HRB400/6=HPB235。
    """
    beam_c = int(st["beam_conc_mpa"]) * 10
    col_c = int(st["col_conc_mpa"]) * 10
    wall_c = int(st["wall_conc_mpa"]) * 10
    main_rb = int(st["main_rebar_code"])
    stir_rb = int(st["stirrup_rebar_code"])
    slab_t = int(st["default_slab_thick_mm"])
    mortar = int(st["mortar_m10"])
    brick = int(st["brick_mu10"])

    para_map: dict[int, Any] = {
        0: 9999,       # 梁保护层厚度（9999=跟随总信息）
        1: slab_t,     # 默认现浇板厚 (mm)
        2: beam_c,     # 板混凝土等级 ×10
        3: 15,         # 板保护层厚度 (mm)
        4: col_c,      # 柱混凝土等级 ×10
        5: beam_c,     # 梁混凝土等级 ×10
        6: wall_c,     # 墙混凝土等级 ×10
        7: main_rb,    # 梁主筋级别
        8: main_rb,    # 柱主筋级别
        9: mortar,     # 砌体砂浆强度 M×10
        10: brick,     # 砌体块体强度 MU×10
        11: 200,       # 灌浆砼 Cb×10
        12: main_rb,   # 墙主筋级别
        13: 0,         # 混合砂浆(0) / 水泥砂浆(1)
        14: 9999,      # 柱保护层厚度
        15: col_c,     # 支撑砼等级 ×10
        16: stir_rb,   # 柱箍筋级别
        17: stir_rb,   # 梁箍筋级别
        18: stir_rb,   # 边缘构件箍筋级别
        19: stir_rb,   # 墙水平分布筋级别
        20: stir_rb,   # 墙竖向分布筋级别
        21: 235,       # 钢构件钢材 Q235
        22: 15,        # 墙保护层
        23: main_rb,   # 板钢筋级别
        24: 5,         # 默认楼面恒载占位 (kN/m2) — 经 mini/01/02/03.ydb 实证 Kind 24 = Dead
        25: 2,         # 默认楼面活载占位 (kN/m2) — 经 mini/01/02/03.ydb 实证 Kind 25 = Live
    }
    rows = [(k, para_map[k]) for k in range(26)]
    head_24 = [str(para_map[k]) for k in range(24)]
    tail_11 = ["235", "235", "235", "235", "60614", "60614", "60614", "60614", "60614", "235", "0"]
    para_str = ",".join(head_24 + tail_11) + ","
    return rows, para_str


def _map_project_para_updates(model: dict[str, Any], max_id: int) -> dict[int, str]:
    """将总体抗震、风荷载与结构体系参数映射为已实测验证的 tblProjectPara 明文键值（兼容中文与罗马数字）。"""
    from core.material_parser import normalize_seismic_text
    cp = model["calc_params"]
    rough_map = {"A": "20101", "B": "20102", "C": "20103", "D": "20104"}
    site_map = {
        "I0": "30301", "I": "30302", "I1": "30302", "一类": "30302",
        "II": "30303", "二类": "30303", "2类": "30303",
        "III": "30304", "三类": "30304", "3类": "30304",
        "IV": "30305", "四类": "30305", "4类": "30305",
    }
    grade_map = {
        "特一": "70100", "特一级": "70100",
        "1": "70101", "一": "70101", "一级": "70101", "1级": "70101", "一级抗震": "70101",
        "2": "70102", "二": "70102", "二级": "70102", "2级": "70102", "二级抗震": "70102",
        "3": "70103", "三": "70103", "三级": "70103", "3级": "70103", "三级抗震": "70103",
        "4": "70104", "四": "70104", "四级": "70104", "4级": "70104", "四级抗震": "70104",
        "5": "70105", "非抗震": "70105",
    }
    group_map = {
        "1": "1", "一": "1", "一组": "1", "第一组": "1",
        "2": "2", "二": "2", "二组": "2", "第二组": "2",
        "3": "3", "三": "3", "三组": "3", "第三组": "3",
    }

    inten = int(cp["seismic_intensity"])
    pga = float(cp["pga_g"])
    if inten <= 6:
        inten_code = "30201"
    elif inten == 7:
        inten_code = "30203" if pga >= 0.14 else "30202"
    elif inten == 8:
        inten_code = "30205" if pga >= 0.28 else "30204"
    else:
        inten_code = "30206"

    site_key = normalize_seismic_text(cp.get("site_class")).upper().replace("类", "类")
    grp_key = normalize_seismic_text(cp.get("seismic_group"))
    fg_key = normalize_seismic_text(cp.get("frame_seismic_grade"))
    wg_key = normalize_seismic_text(cp.get("wall_seismic_grade"))

    return {
        2: str(model["project_name"])[:60],
        4: str(max_id),
        101: str(model["yjk_system_code"]),
        201: rough_map.get(str(cp["wind_roughness"]).upper(), "20102"),
        202: f"{float(cp['wind_w0_kn_m2']):.4f}",
        301: group_map.get(grp_key, "1"),
        302: inten_code,
        303: site_map.get(site_key, site_map.get(site_key.replace("类", ""), "30303")),
        305: f"{float(cp['damping_ratio']):.4f}",
        306: f"{float(cp['damping_ratio']):.4f}",
        403: str(len(model["stories"])),
        701: grade_map.get(fg_key, "70103"),
        702: grade_map.get(wg_key, "70103"),
    }


def write_normalized_model_to_ydb(
    model: dict[str, Any],
    out_ydb_path: Path,
    template_path: str | None = None,
    skip_slabs: bool = False,
) -> dict[str, Any]:
    """将归一化三维模型写入 SQLite .ydb 文件（原子落盘 + 官方 GBK 编码），返回写入统计摘要。"""
    import os
    out_ydb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_ydb_path = out_ydb_path.with_suffix(".ydb.tmp")
    prepare_template_ydb(tmp_ydb_path, template_path)

    alloc = DualIdAllocator(start_id=1100, start_idnew=50)
    conn = sqlite3.connect(str(tmp_ydb_path))
    conn.text_factory = lambda b: b.decode("gbk", errors="ignore")
    cur = conn.cursor()

    def gbk_text_bytes(v: Any) -> bytes:
        # 经 01.ydb 字节实证：YJK 在 SQLite TEXT 列中存 GBK 原始字节；配合 CAST(? AS TEXT) 保持 TEXT 类型且零乱码
        return str(v).encode("gbk", errors="replace")

    try:
        # 清空空白模板默认自带的 1 层空壳记录（保留 tblProjectPara 及 ENCURSNSTR）
        for tbl_clear in (
            "tblStdFlr", "tblStdFlrPara", "tblFloor", "tblJoint", "tblAxis", "tblGrid",
            "tblColSect", "tblColSeg", "tblBeamSect", "tblBeamSeg",
            "tblWallSect", "tblWallSeg", "tblWallHoleDef", "tblWallHole",
            "tblSlab", "tblSlabHoleDef", "tblSlabHole",
        ):
            cur.execute(f'DELETE FROM "{tbl_clear}"')
        cur.execute("DELETE FROM tblProperty WHERE Name != 'ENCURSNSTR'")

        # 1. 写入全局截面定义表
        col_sec_ids: dict[int, tuple[int, int]] = {}
        for no_idx, cs in enumerate(model["col_sections"], start=1):
            cid, cid_new = alloc.next_pair()
            col_sec_ids[cs["idx"]] = (cid, cid_new)
            if cs["kind"] == 3:
                shape_val = f"3,{cs['b_mm']},{cs['mat']},{cid},"
            else:
                shape_val = f"1,{cs['b_mm']},{cs['h_mm']},{cs['mat']},{cid},"
            cur.execute(
                """INSERT INTO tblColSect
                   (ID, No_, Name, Mat, Kind, ShapeVal, ShapeVal1, idNew, StateFlag, ShapeFVal, b, h, u, t, d, f, l, p)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (cid, no_idx, "", cs["mat"], cs["kind"], shape_val, "", cid_new, 0, "",
                 float(cs["b_mm"]), float(cs["h_mm"]), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            )

        beam_sec_ids: dict[int, tuple[int, int]] = {}
        for no_idx, bs in enumerate(model["beam_sections"], start=1):
            bid, bid_new = alloc.next_pair()
            beam_sec_ids[bs["idx"]] = (bid, bid_new)
            shape_val = f"1,{bs['b_mm']},{bs['h_mm']},{bs['mat']},{bid},"
            cur.execute(
                """INSERT INTO tblBeamSect
                   (ID, No_, Name, Mat, Kind, ShapeVal, ShapeVal1, idNew, StateFlag, ShapeFVal, b, h, u, t, d, f, l, p)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (bid, no_idx, "", bs["mat"], bs["kind"], shape_val, shape_val, bid_new, 0, "",
                 float(bs["b_mm"]), float(bs["h_mm"]), 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
            )

        wall_sec_ids: dict[int, tuple[int, int]] = {}
        for no_idx, ws in enumerate(model["wall_sections"], start=1):
            wid, wid_new = alloc.next_pair()
            wall_sec_ids[ws["idx"]] = (wid, wid_new)
            cur.execute(
                """INSERT INTO tblWallSect
                   (ID, No_, Mat, Kind, B, H, T2, Dis, colsect1, colShapeVal1, colsect2, colShapeVal2, Name, idNew, StateFlag, Dis1)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (wid, no_idx, ws["mat"], 1, ws["thick_mm"], 10, 10, 500.0, "", "", "", "", "", wid_new, 0, None),
            )

        wh_def_ids: dict[int, tuple[int, int]] = {}
        for no_idx, wh in enumerate(model["wall_hole_defs"], start=1):
            hid, hid_new = alloc.next_pair()
            wh_def_ids[wh["idx"]] = (hid, hid_new)
            cur.execute(
                """INSERT INTO tblWallHoleDef
                   (ID, No_, B, H, K, Name, idNew, OutLT, OutLB, BWT, BWB, HW, StateFlag,
                    LZW, LYW, LZSW, LYSW, HSW, BSW, T1SW, T2SW, HXW, BXW, T1XW, T2XW, Special)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (hid, no_idx, wh["b_mm"], wh["h_mm"], 1, "", hid_new,
                 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, ""),
            )

        sh_def_ids: dict[int, tuple[int, int]] = {}
        for no_idx, sh in enumerate(model["slab_hole_defs"], start=1):
            sid, sid_new = alloc.next_pair()
            sh_def_ids[sh["idx"]] = (sid, sid_new)
            sval = f"1,{sh['b_mm']},{sh['h_mm']},"
            cur.execute(
                "INSERT INTO tblSlabHoleDef (ID, No_, Kind, ShapeVal, Name, idNew, StateFlag) VALUES (?,?,?,?,?,?,?)",
                (sid, no_idx, 1, sval, "", sid_new, 0),
            )

        # 2. 逐层写入标准层、自然层及层内拓扑构件
        counts = {"std_floors": 0, "floors": 0, "joints": 0, "axes": 0, "grids": 0,
                  "columns": 0, "beams": 0, "walls": 0, "wall_holes": 0, "slabs": 0, "slab_holes": 0}

        for st in model["stories"]:
            std_id, std_idnew = alloc.next_pair()
            flr_id, flr_idnew = alloc.next_pair()
            s_no = int(st["story_no"])
            para_rows, para_str = _build_stdflr_para_rows_and_str(st)

            cur.execute(
                """INSERT INTO tblStdFlr
                   (ID, No_, Height, Dead, Live, DPara, Para, Name, idNew, StateFlag)
                   VALUES (?,?,?,?,?,?,?,CAST(? AS TEXT),?,?)""",
                (std_id, s_no, st["height_mm"], 5.0, 2.0, "0,1,0", para_str, gbk_text_bytes(st["story_name"]), std_idnew, 0),
            )
            counts["std_floors"] += 1

            for p_kind, p_val in para_rows:
                cur.execute(
                    "INSERT INTO tblStdFlrPara (StdFlrID, Kind, ParaVal) VALUES (?,?,?)",
                    (std_id, p_kind, p_val),
                )

            cur.execute(
                """INSERT INTO tblFloor
                   (ID, No_, Name, StdFlrID, LevelB, Height, idNew, idNewBzc, StateFlag)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (flr_id, s_no, f"F{s_no}", std_id, float(st["level_b_mm"]), float(st["height_mm"]), flr_idnew, std_idnew, None),
            )
            counts["floors"] += 1

            # 预分配本层节点、轴线、网格 ID，以便一次性回填 tblJoint.ListGJidNew
            jt_ids: dict[int, tuple[int, int]] = {}
            jt_adj_idnews: dict[int, list[int]] = {}
            for j in st["joints"]:
                jt_ids[j["idx"]] = alloc.next_pair()
                jt_adj_idnews[j["idx"]] = []

            ax_ids: dict[int, tuple[int, int]] = {}
            for ax in st["axes"]:
                ax_ids[ax["idx"]] = alloc.next_pair()

            gr_ids: dict[int, tuple[int, int]] = {}
            for gr in st["grids"]:
                gid, gid_new = alloc.next_pair()
                gr_ids[gr["idx"]] = (gid, gid_new)
                jt_adj_idnews[gr["jt1_idx"]].append(gid_new)
                jt_adj_idnews[gr["jt2_idx"]].append(gid_new)

            # 柱预分配 ID 并挂入节点邻接表
            col_allocs: list[tuple[int, int]] = []
            for col in st["columns"]:
                cid, cid_new = alloc.next_pair()
                col_allocs.append((cid, cid_new))
                jt_adj_idnews[col["jt_idx"]].append(cid_new)

            # 写 tblJoint
            for no_j, j in enumerate(st["joints"], start=1):
                jid, jid_new = jt_ids[j["idx"]]
                adj_list = jt_adj_idnews[j["idx"]]
                adj_str = (",".join(str(x) for x in adj_list) + ",") if adj_list else ""
                cur.execute(
                    """INSERT INTO tblJoint
                       (ID, No_, StdFlrID, X, Y, HDiff, idNew, ListGJidNew, ListLoadidNew, StateFlag)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (jid, no_j, std_id, float(j["x_mm"]), float(j["y_mm"]), int(j["hdiff_mm"]), jid_new, adj_str, "", 0),
                )
                counts["joints"] += 1

            # 写 tblAxis
            for no_a, ax in enumerate(st["axes"], start=1):
                aid, aid_new = ax_ids[ax["idx"]]
                j1_id, j1_new = jt_ids[ax["jt1_idx"]]
                j2_id, j2_new = jt_ids[ax["jt2_idx"]]
                cur.execute(
                    """INSERT INTO tblAxis
                       (ID, No_, StdFlrID, Jt1ID, Jt2ID, Name, idNew, idNewBzc, idNode1, idNode2, StateFlag)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (aid, no_a, std_id, j1_id, j2_id, str(ax.get("label", "")), aid_new, std_idnew, j1_new, j2_new, 0),
                )
                counts["axes"] += 1

            # 写 tblGrid
            for no_g, gr in enumerate(st["grids"], start=1):
                gid, gid_new = gr_ids[gr["idx"]]
                j1_id, j1_new = jt_ids[gr["jt1_idx"]]
                j2_id, j2_new = jt_ids[gr["jt2_idx"]]
                aid, aid_new = ax_ids[gr["axis_idx"]]
                cur.execute(
                    """INSERT INTO tblGrid
                       (ID, No_, StdFlrID, Jt1ID, Jt2ID, AxisID, idNew, idNewBzc, idNode1, idNode2, idAxis, idCen, StateFlag)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (gid, no_g, std_id, j1_id, j2_id, aid, gid_new, std_idnew, j1_new, j2_new, aid_new, UINT32_NEG1, 0),
                )
                counts["grids"] += 1

            # 写 tblColSeg（及单柱异标号覆盖 tblProperty）
            for no_c, (col, (cid, cid_new)) in enumerate(zip(st["columns"], col_allocs), start=1):
                jid, jid_new = jt_ids[col["jt_idx"]]
                sid, sid_new = col_sec_ids[col["sect_idx"]]
                cur.execute(
                    """INSERT INTO tblColSeg
                       (ID, No_, StdFlrID, SectID, JtID, EccX, EccY, Rotation, HDiffB, ColcapId,
                        Cut_Col, Cut_Cap, Cut_Slab, FootDefID, idNew, idNewBzc, idNewNode, idNewDef,
                        idNewCap, idNewFoot, idNewYZGJ, idNewJG, StateFlag, ExtLength)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (cid, no_c, std_id, sid, jid, int(col["ecc_x_mm"]), int(col["ecc_y_mm"]),
                     float(col["rotation_deg"]), int(col["hdiff_b_mm"]), 0,
                     "", "", "", 0, cid_new, std_idnew, jid_new, sid_new,
                     UINT32_NEG1, UINT32_NEG1, UINT32_NEG1, UINT32_NEG1, 0, 0),
                )
                if col.get("concrete_mpa"):
                    cur.execute(
                        "INSERT INTO tblProperty (ID, Name, Type, ShapeVal, Inherit, idNew) VALUES (?,?,?,?,?,?)",
                        (cid, "HNTDJ", 5, f"-{float(col['concrete_mpa']):.6f}", 0, cid_new),
                    )
                counts["columns"] += 1

            # 写 tblBeamSeg
            for no_b, bm in enumerate(st["beams"], start=1):
                bid, bid_new = alloc.next_pair()
                gid, gid_new = gr_ids[bm["grid_idx"]]
                sid, sid_new = beam_sec_ids[bm["sect_idx"]]
                ecc = int(bm["ecc_mm"])
                cur.execute(
                    """INSERT INTO tblBeamSeg
                       (ID, No_, StdFlrID, SectID, GridID, Ecc, HDiff1, HDiff2, Rotation, JYDef,
                        idNew, idNewBzc, idGrid, idDef, defYidNew, StateFlag, Ecc2, NoSlab)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (bid, no_b, std_id, sid, gid, ecc, int(bm["hdiff1_mm"]), int(bm["hdiff2_mm"]), 0.0, "0,0,0,0,",
                     bid_new, std_idnew, gid_new, sid_new,
                     f"{UINT32_NEG1},{UINT32_NEG1},{UINT32_NEG1},{UINT32_NEG1},", 0, ecc, 0),
                )
                counts["beams"] += 1

            # 写 tblWallSeg 与 tblWallHole
            for no_w, wl in enumerate(st["walls"], start=1):
                wid, wid_new = alloc.next_pair()
                gid, gid_new = gr_ids[wl["grid_idx"]]
                sid, sid_new = wall_sec_ids[wl["sect_idx"]]
                cur.execute(
                    """INSERT INTO tblWallSeg
                       (ID, No_, StdFlrID, SectID, GridID, Ecc, HDiff1, HDiff2, HDiffB, sloping,
                        EccDown, offset1, offset2, idNew, idNewBzc, idGrid, idDef, HDiffB2, WallJY, StateFlag, NoSlab)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (wid, no_w, std_id, sid, gid, int(wl["ecc_mm"]), int(wl["hdiff1_mm"]), int(wl["hdiff2_mm"]), 0, 0,
                     0, 0, 0, wid_new, std_idnew, gid_new, sid_new, 0, "0", 0, 0),
                )
                if wl.get("concrete_mpa"):
                    cur.execute(
                        "INSERT INTO tblProperty (ID, Name, Type, ShapeVal, Inherit, idNew) VALUES (?,?,?,?,?,?)",
                        (wid, "HNTDJ", 5, f"-{float(wl['concrete_mpa']):.6f}", 0, wid_new),
                    )
                counts["walls"] += 1

            for no_wh, wh in enumerate(st["wall_holes"], start=1):
                hid, hid_new = alloc.next_pair()
                gid, gid_new = gr_ids[wh["grid_idx"]]
                did, did_new = wh_def_ids[wh["sect_idx"]]
                cur.execute(
                    """INSERT INTO tblWallHole
                       (ID, No_, StdFlrID, SectID, GridID, Ecc, HDiff, FillWallId,
                        idNew, idNewBzc, idGrid, idDef, idFillWall, DR, StateFlag)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (hid, no_wh, std_id, did, gid, float(wh["ecc_mm"]), float(wh["hdiff_mm"]), 0,
                     hid_new, std_idnew, gid_new, did_new, UINT32_NEG1, 0, 0),
                )
                counts["wall_holes"] += 1

            # 写 tblSlab 与 tblSlabHole
            if not skip_slabs:
                slab_db_ids: dict[int, tuple[int, int]] = {}
                for no_s, sl in enumerate(st["slabs"], start=1):
                    sl_id, sl_idnew = alloc.next_pair()
                    slab_db_ids[sl["idx"]] = (sl_id, sl_idnew)
                    grids_id_str = ",".join(str(gr_ids[gi][0]) for gi in sl["grid_indices"]) + ","
                    id_grid_str = ",".join(str(gr_ids[gi][1]) for gi in sl["grid_indices"]) + ","
                    vx_str = ",".join(f"{pt[0]:.3f}" for pt in sl["vertices_xy"]) + ","
                    vy_str = ",".join(f"{pt[1]:.3f}" for pt in sl["vertices_xy"]) + ","
                    vz_str = ",".join("0.000" for _ in sl["vertices_xy"]) + ","
                    cur.execute(
                        """INSERT INTO tblSlab (
                           ID, No_, StdFlrID, GridsID, VertexX, VertexY, VertexZ, RoomIsHole, Thickness, cc,
                           dead, live, TransWay, Ang1, Ang2, nEdge, EdgeSupport, Shape, xc, yc,
                           HollowSlabID, PrecastSlabID, PrecastSlabRebarPara, SingleSeamB, SingleSeamBMax,
                           PairSeamB, PairSeamBMax, TwoWaySlab, PrecastSlabLastL, PrecastSlabRotate,
                           PrecastSlabStyle_PK, PrecastSlabOffsetX, PrecastSlabOffsetY, PrecastSlabX, PrecastSlabY,
                           PrecastSlabIndex, PrecastSlabCount, PrecastSlabArrangeNo, PrecastSlabArrangeWidth,
                           precastSlabSpace, PrecastSlabParaArr, ProfilSlabDefId, ProfilSlabAng,
                           ProfilSlabConcertW, ProfilSlabWorkLoad, ProfilSlabbhou,
                           HollowBoxPtNum, HollowBoxPtX, HollowBoxPtY, HollowBoxPtZ,
                           idNew, idNewBzc, idGridStr, idDefHollowSlab, idPrecastSlabStr, idDefProfilSlab,
                           HollowPtOrig, HollowVX, HollowVY, HollowOhterData, PcSlabStPt, PcSlabEdPt,
                           idPreStressHollowSlab, idDefPreStressHollowSlabStr, idPreStressHollowSlabAngle,
                           StateFlag, SlabMaterial
                        ) VALUES (
                           ?,?,?,?,?,?,?,?,?,?,
                           ?,?,?,?,?,?,?,?,?,?,
                           ?,?,?,?,?,
                           ?,?,?,?,?,
                           ?,?,?,?,?,
                           ?,?,?,?,
                           ?,?,?,?,
                           ?,?,?,
                           ?,?,?,?,
                           ?,?,?,?,?,?,
                           ?,?,?,?,?,?,
                           ?,?,?,
                           ?,?
                        )""",
                        (
                            sl_id, no_s, std_id, grids_id_str, vx_str, vy_str, vz_str,
                            int(sl["room_is_hole"]), int(sl["thickness_mm"]), int(sl["cc_mm"]),
                            float(sl["dead_kn_m2"]), float(sl["live_kn_m2"]), int(sl["trans_way"]),
                            0.0, 0.0, 0, "", int(sl["is_rect"]), float(sl["xc_mm"]), float(sl["yc_mm"]),
                            0, "0,0,0,", "", 0, 100,
                            300, 500, 0, 0.0, 0,
                            0, 0, 0, "", "",
                            0, 0, "", "",
                            "", "", 0, 0.0,
                            25.0, 1.5, 100.0,
                            None, None, None, None,
                            sl_idnew, std_idnew, id_grid_str, UINT32_NEG1,
                            f"{UINT32_NEG1},{UINT32_NEG1},{UINT32_NEG1},", UINT32_NEG1,
                            "0.00, 0.00, 0.00", "0.00, 0.00, 0.00", "0.00, 0.00, 0.00",
                            "0,0,0,0,0,0,-2,-2,0,0,4,", "0.00, 0.00, 0.00", "0.00, 0.00, 0.00",
                            0, UINT32_NEG1, 0,
                            0, 6,
                        ),
                    )
                    counts["slabs"] += 1
                    # 按官方 01.ydb / 03.ydb 规范：每个 RoomIsHole=1 全房间板洞配一条 companion tblSlabHole 记录
                    if int(sl["room_is_hole"]) == 1:
                        fsh_id, fsh_idnew = alloc.next_pair()
                        cur.execute(
                            """INSERT INTO tblSlabHole
                               (ID, No_, StdFlrID, SectID, JtID, SlabID, EccX, EccY, Rotation,
                                idNew, idNewBzc, idNode, idSlab, idDef, StateFlag)
                               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (fsh_id, counts["slab_holes"] + 1, std_id, None, None, sl_id, 0, 0, 0.0,
                             fsh_idnew, std_idnew, UINT32_NEG1, sl_idnew, UINT32_NEG1, 0),
                        )
                        counts["slab_holes"] += 1

                for sh in st["slab_holes"]:
                    sh_id, sh_idnew = alloc.next_pair()
                    host_sl_id, host_sl_new = slab_db_ids[sh["slab_idx"]]
                    jid, jid_new = jt_ids[sh["jt_idx"]]
                    did, did_new = sh_def_ids[sh["sect_idx"]]
                    cur.execute(
                        """INSERT INTO tblSlabHole
                           (ID, No_, StdFlrID, SectID, JtID, SlabID, EccX, EccY, Rotation,
                            idNew, idNewBzc, idNode, idSlab, idDef, StateFlag)
                           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (sh_id, counts["slab_holes"] + 1, std_id, did, jid, host_sl_id, int(sh["ecc_x_mm"]), int(sh["ecc_y_mm"]), 0.0,
                         sh_idnew, std_idnew, jid_new, host_sl_new, did_new, 0),
                    )
                    counts["slab_holes"] += 1

        # 3. 更新 LeaveLayerNo 与明文标量 tblProjectPara
        prop_id, prop_idnew = alloc.next_pair()
        cur.execute(
            "INSERT INTO tblProperty (ID, Name, Type, ShapeVal, Inherit, idNew) VALUES (?,?,?,?,?,?)",
            (999, "LeaveLayerNo", 3, str(len(model["stories"])), 1, prop_idnew),
        )

        para_updates = _map_project_para_updates(model, max_id=alloc.max_id)
        for pid, pval in para_updates.items():
            cur.execute("UPDATE tblProjectPara SET ParaVal=CAST(? AS TEXT) WHERE ID=?", (gbk_text_bytes(pval), pid))
            if cur.rowcount == 0:
                cur.execute("INSERT INTO tblProjectPara (ID, ParaVal) VALUES (?,CAST(? AS TEXT))", (pid, gbk_text_bytes(pval)))

        conn.commit()
    except Exception:
        conn.rollback()
        conn.close()
        if tmp_ydb_path.exists():
            tmp_ydb_path.unlink(missing_ok=True)
        raise
    else:
        conn.close()
        os.replace(str(tmp_ydb_path), str(out_ydb_path))

    return {
        "out_ydb": str(out_ydb_path),
        "counts": counts,
        "max_id": alloc.max_id,
    }


def render_modeling_manifest_md(model: dict[str, Any], build_stats: dict[str, Any]) -> str:
    """生成随模型交付的《上部结构建模核对与近似项告知单》。"""
    diag = model["diagnostics"]
    cp = model["calc_params"]
    cnt = build_stats["counts"]
    lines = [
        f"# 上部结构三维模型交付与参数核对单 — {model['project_name']}",
        "",
        f"- **输出模型文件**：`{Path(build_stats['out_ydb']).name}`（路线 1：标准 YJK `.ydb` 数据库，可直接导入 YJK 各版本或通过 PKPM『文件 → 导入 → YJK 文件(ydb)』读入）",
        f"- **建模范围说明**：严格仅建基础以上 **{cnt['floors']} 个上部自然层**（基础构件未建；建筑房间做法与隔墙线荷载留待二期输入，当前楼面为软件默认占位恒/活载）。",
        f"- **写入构件统计**：节点 `{cnt['joints']}` | 轴线 `{cnt['axes']}` | 网格 `{cnt['grids']}` | 柱 `{cnt['columns']}` | 梁 `{cnt['beams']}` | 墙 `{cnt['walls']}`（墙洞 `{cnt['wall_holes']}`）| 楼板房间 `{cnt['slabs']}`",
        "",
        "## 一、各层标高、层高与混凝土标号总表",
        "| 自然层号 | 对应施工图 | 层底标高 (m) | 层顶标高 (m) | 层高 (mm) | 柱砼标号 | 梁板砼标号 | 柱数 | 梁段数 | 房间板数 |",
        "| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for st in model["stories"]:
        lines.append(
            f"| {st['story_no']} | `{st['story_name']}` | {st['level_b_mm']/1000.0:+.3f} | {st['top_elev_mm']/1000.0:+.3f} | "
            f"{st['height_mm']} | C{st['col_conc_mpa']} | C{st['beam_conc_mpa']} | "
            f"{len(st['columns'])} | {len(st['beams'])} | {len(st['slabs'])} |"
        )

    lines.extend([
        "",
        "## 二、已写入模型的总体计算参数（抗震 / 风荷载）",
        f"- **结构体系编码**：`{model['yjk_system_code']}`（{model['structural_system_cn'] or '自动匹配'}）",
        f"- **抗震参数**：设防烈度 `{cp['seismic_intensity']}度`（`{cp['pga_g']}g`）| 地震分组 `{cp['seismic_group']}` | 场地类别 `{cp['site_class']}` | 框架抗震等级 `{cp['frame_seismic_grade']}` | 阻尼比 `{cp['damping_ratio']}`",
        f"- **风荷载参数**：基本风压 `w0 = {cp['wind_w0_kn_m2']} kN/m²` | 地面粗糙度 `{cp['wind_roughness']}类`",
    ])

    if diag.get("approximations"):
        lines.extend([
            "",
            "## 三、【重要】历史材料近似取值与简化项告知（方便在软件中修改）",
        ])
        for i, ap in enumerate(diag["approximations"], 1):
            lines.append(f"{i}. **{ap['item']}**：原图 `{ap['original']}` → 当前入模值 **`{ap['applied']}`**")
            lines.append(f"   - 说明：{ap['notice']}")
            lines.append(f"   - 修改方式：{ap['how_to_modify']}")

    lines.extend([
        "",
        "## 四、导入软件后的检查与后续衔接建议",
        "1. 在 YJK 中新建空工程 → 点击『工程修复 / 导入 YDB』选择本 `.ydb` 文件；在 PKPM 中点击『文件 → 导入 → YJK 文件(ydb)』。",
        "2. 进入『楼层组装 / 前处理总信息』核对首层柱底嵌固标高、风压与抗震等级；若原图为 `200#` 等老标号，可按鉴定规范需求调整混凝土弹性模量或强度。",
        "3. 前处理建模库仅写入钢筋牌号级别（如 `HPB235` / `HRB335` / `HRB400`）；如需录入既有结构实配钢筋根数，可在完成前处理计算数据生成后，进入『鉴定加固 / 施工图模块』直接导入本仓库生成的标准 `22G101 DXF` 平法配筋图。",
    ])
    return "\n".join(lines) + "\n"


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="从结构语义 IR 生成盈建科上部结构 .ydb 模型")
    parser.add_argument("ir_json", help="输入结构语义 IR JSON 文件路径")
    parser.add_argument("--out", required=True, help="输出目标 .ydb 文件路径")
    parser.add_argument("--template", default=None, help="可选自定义空白参考 .ydb 路径")
    parser.add_argument("--manifest", default=None, help="可选输出核对告知单 Markdown 路径（默认同名 _manifest.md）")
    parser.add_argument("--base-elev-m", type=float, default=None, help="显式指定首层柱底（嵌固端）标高 (m)")
    parser.add_argument("--concrete-mpa", type=int, default=None, help="显式指定混凝土标准等级覆盖值 (如 15/20/25/30)")
    parser.add_argument("--wind-w0", type=float, default=None, help="显式指定基本风压 w0 (kN/m2)")
    parser.add_argument("--wind-roughness", type=str, default=None, help="显式指定地面粗糙度类别 (A/B/C/D)")
    parser.add_argument("--include-gz", action="store_true", help="包含砌体构造柱 GZ")
    parser.add_argument("--include-midstory-beams", action="store_true", help="将半层梯梁等层间梁并入标准层")
    parser.add_argument("--skip-slabs", action="store_true", help="不写 tblSlab（留给软件内点击自动生成楼板）")
    args = parser.parse_args()

    ir = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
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

    model = build_normalized_model(ir, cfg)
    out_ydb = Path(args.out)
    stats = write_normalized_model_to_ydb(model, out_ydb, template_path=args.template, skip_slabs=args.skip_slabs)

    manifest_path = Path(args.manifest) if args.manifest else out_ydb.with_name(f"{out_ydb.stem}_manifest.md")
    manifest_md = render_modeling_manifest_md(model, stats)
    manifest_path.write_text(manifest_md, encoding="utf-8")

    rebar_manifest_path = out_ydb.with_name(f"{out_ydb.stem}_rebar_manifest.json")
    try:
        from check_capacity_gap import export_rebar_manifest
        export_rebar_manifest(ir, rebar_manifest_path)
        print(f"[OK] 同步导出原图实配钢筋承载力清单: {rebar_manifest_path}")
    except Exception as exc:
        print(f"[WARN] 导出原图实配钢筋清单跳过: {exc}", file=sys.stderr)

    print(f"[OK] 成功生成上部结构 .ydb 模型: {out_ydb}")
    print(f"[OK] 同步生成建模核对与近似参数告知单: {manifest_path}")
    print(f"     统计: {stats['counts']}")
    for ap in model["diagnostics"].get("approximations", []):
        print(f"[NOTICE - 近似取值告知] {ap['item']}: {ap['original']} -> {ap['applied']} ({ap['notice']})")


if __name__ == "__main__":
    main()
