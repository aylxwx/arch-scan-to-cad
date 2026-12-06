#!/usr/bin/env python3
"""
yjk_api_driver.py — 路线 2（YJK 9.0 MCP / direct_pipe）与路线 4（YJK Agent / bridge）同源双模驱动器

架构原理（源自盈建科官方 yjk_api-0.3.1 实证拆包）：
- `yjk_api.get_client()` 会自动检测当前运行宿主：
  * 当在外部 CPython 3.12 进程运行（且未打开 YJK Agent 面板以免抢占单实例命名管道）时，自动走 `direct_pipe` 直连 YJK 9.0（路线 2）；
  * 当在 YJK Agent（Y-Agent 1.0）内部 `execute_python` 宿主执行时，自动走内置 `bridge` 通道零冲突建模（路线 4）。
- 本脚本支持两种交付形态：
  1. `--export-script <out.py>`：在任意 Python 环境下，将共用内核 `model_core` 计算好的归一化三维模型打包为**零第三方依赖**的单文件 `yjk_api` 批量建模脚本（可直接拖入 YJK Agent 执行，或交给外部 Python 3.12 执行）；
  2. `--live`：在已安装 `yjk_api` 的 CPython 3.12 环境中直接连接当前打开的 YJK 9.0 实例完成建模。
  3. `--fix-yjk-api-config`：自动检测并修补官方 `yjk_api 0.3.1` 包内 `config.json` 缺失 `"yjk-structure"` 管道别名的已知问题。
"""

from __future__ import annotations

import argparse
import ast
import base64
import json
import sys
import zlib
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from model_core import build_normalized_model, serialize_normalized_model


RUNNER_TEMPLATE = '''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动生成的 YJK 9.0 双模一键上部结构建模脚本（兼容 路线 2 外部直连 & 路线 4 YJK Agent 内部执行）
工程名称：{project_name}
生成说明：
- 路线 4（YJK Agent 内执行）：在 YJK 9.0 打开空白工程 -> 在 YJK Agent 中执行本脚本（自动走 bridge 通道，无管道冲突）；
- 路线 2（外部 Python 3.12 直连）：关闭 YJK Agent 面板 -> 在 YJK 9.0 打开空白工程 -> 用装有 yjk_api 的 Python 3.12 运行本脚本。
"""

import base64
import json
import zlib

MODEL_PAYLOAD = json.loads(zlib.decompress(base64.b64decode("{payload_b64}")).decode("utf-8"))


def patch_yjk_api_pipe_alias() -> None:
    """自动修补 yjk_api 0.3.1 config.json 中缺失 'yjk-structure' 键的官方已知缺陷。"""
    try:
        import pathlib
        import yjk_api
        cfg_path = pathlib.Path(yjk_api.__file__).parent / "config.json"
        if not cfg_path.is_file():
            return
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        changed = False
        if isinstance(cfg.get("pipes"), dict):
            pipes = cfg["pipes"]
            if "yjk-structure" not in pipes:
                src_val = pipes.get("yjk_structure_yjks") or pipes.get("structure")
                if src_val:
                    pipes["yjk-structure"] = src_val
                    changed = True
        elif "yjk-structure" not in cfg:
            cfg["yjk-structure"] = "agent.structure"
            changed = True
        if changed:
            cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def build_in_yjk9(payload: dict) -> dict:
    patch_yjk_api_pipe_alias()
    import yjk_api as yk
    from yjk_api.model import ProjectModel

    client = yk.get_client()
    pm = ProjectModel(client)

    # 1. 注册全局柱、梁、墙、洞口截面
    col_sec_map = {{}}
    for cs in payload["col_sections"]:
        if cs["kind"] == 3:
            res = pm.def_col_sect(kind=3, mat=cs["mat"], b=cs["b_mm"])
        else:
            res = pm.def_col_sect(kind=1, mat=cs["mat"], b=cs["b_mm"], h=cs["h_mm"])
        col_sec_map[cs["idx"]] = res["id"] if isinstance(res, dict) and "id" in res else res

    beam_sec_map = {{}}
    for bs in payload["beam_sections"]:
        res = pm.def_beam_sect(kind=1, mat=bs["mat"], b=bs["b_mm"], h=bs["h_mm"])
        beam_sec_map[bs["idx"]] = res["id"] if isinstance(res, dict) and "id" in res else res

    wall_sec_map = {{}}
    for ws in payload["wall_sections"]:
        res = pm.def_wall_sect(kind=1, mat=ws["mat"], b=ws["thick_mm"])
        wall_sec_map[ws["idx"]] = res["id"] if isinstance(res, dict) and "id" in res else res

    wh_def_map = {{}}
    for wh in payload["wall_hole_defs"]:
        res = pm.def_wallhole(b=wh["b_mm"], h=wh["h_mm"])
        wh_def_map[wh["idx"]] = res["id"] if isinstance(res, dict) and "id" in res else res

    # 2. 逐标准层批量创建节点、轴线、网格与构件，并组装自然层
    zrc_specs = []
    for st in payload["stories"]:
        sf = pm.new_stdflr(height=st["height_mm"], dead=5.0, live=2.0, name=st["story_name"])
        sf_id = sf["id"] if isinstance(sf, dict) and "id" in sf else sf

        node_reqs = [{{"x": j["x_mm"], "y": j["y_mm"], "hdiff": j["hdiff_mm"]}} for j in st["joints"]]
        created_nodes = pm.create_nodes(sf_id, node_reqs)
        node_ids = [n["id"] if isinstance(n, dict) else n for n in created_nodes]

        axis_reqs = [
            {{"node1_id": node_ids[ax["jt1_idx"]], "node2_id": node_ids[ax["jt2_idx"]], "name": ax.get("label", "")}}
            for ax in st["axes"]
        ]
        created_axes = pm.create_axes(sf_id, axis_reqs) if axis_reqs else []
        axis_ids = [a["id"] if isinstance(a, dict) else a for a in created_axes]

        grid_reqs = [
            {{
                "node1_id": node_ids[gr["jt1_idx"]],
                "node2_id": node_ids[gr["jt2_idx"]],
                "axis_id": axis_ids[gr["axis_idx"]] if gr["axis_idx"] < len(axis_ids) else 0,
            }}
            for gr in st["grids"]
        ]
        created_grids = pm.create_grids(sf_id, grid_reqs) if grid_reqs else []
        grid_ids = [g["id"] if isinstance(g, dict) else g for g in created_grids]

        if st["columns"]:
            col_reqs = [
                {{
                    "node_id": node_ids[c["jt_idx"]],
                    "sect_id": col_sec_map[c["sect_idx"]],
                    "ecc_x": c["ecc_x_mm"],
                    "ecc_y": c["ecc_y_mm"],
                    "ang": c["rotation_deg"],
                }}
                for c in st["columns"]
            ]
            pm.create_columns(sf_id, col_reqs)

        if st["beams"]:
            beam_reqs = [
                {{
                    "grid_id": grid_ids[b["grid_idx"]],
                    "sect_id": beam_sec_map[b["sect_idx"]],
                    "ecc": b["ecc_mm"],
                    "hdiff1": b["hdiff1_mm"],
                    "hdiff2": b["hdiff2_mm"],
                }}
                for b in st["beams"]
            ]
            pm.create_beams(sf_id, beam_reqs)

        if st["walls"]:
            wall_reqs = [
                {{
                    "grid_id": grid_ids[w["grid_idx"]],
                    "sect_id": wall_sec_map[w["sect_idx"]],
                    "ecc": w["ecc_mm"],
                }}
                for w in st["walls"]
            ]
            pm.create_walls(sf_id, wall_reqs)

        if st["wall_holes"]:
            wh_reqs = [
                {{
                    "grid_id": grid_ids[wh["grid_idx"]],
                    "sect_id": wh_def_map[wh["sect_idx"]],
                    "ecc": wh["ecc_mm"],
                    "hdiff": wh["hdiff_mm"],
                }}
                for wh in st["wall_holes"]
            ]
            pm.create_wall_holes(sf_id, wh_reqs)

        # 自动搜板并同步开洞（0板厚）、降板高差与局部板洞
        if hasattr(pm, "generate_slab"):
            pm.generate_slab(sf_id)
        for sl in st.get("slabs", []):
            if sl.get("room_is_hole") and hasattr(pm, "set_slab_hole"):
                pm.set_slab_hole(sf_id, sl["xc_mm"], sl["yc_mm"])
            elif sl.get("room_is_hole") and hasattr(pm, "set_slab_thick"):
                pm.set_slab_thick(sf_id, sl["xc_mm"], sl["yc_mm"], 0)
            elif hasattr(pm, "set_slab_thick"):
                pm.set_slab_thick(sf_id, sl["xc_mm"], sl["yc_mm"], int(sl.get("thickness_mm", 120)))
            if sl.get("cc_mm") and hasattr(pm, "set_slab_cc"):
                pm.set_slab_cc(sf_id, sl["xc_mm"], sl["yc_mm"], int(sl["cc_mm"]))

        zrc_specs.append({{
            "no": st["story_no"],
            "stdflr_id": sf_id,
            "level_b": st["level_b_mm"],
            "height": st["height_mm"],
            "col_conc": st["col_conc_mpa"],
            "beam_conc": st["beam_conc_mpa"],
            "wall_conc": st["wall_conc_mpa"],
        }})

    # 3. 组装上部结构自然层与总体抗震/风压参数
    pm.create_zrc(zrc_specs)
    cp = payload["calc_params"]
    if hasattr(pm, "set_project_para"):
        pm.set_project_para({{
            "wind_pressure": cp["wind_w0_kn_m2"],
            "wind_roughness": cp["wind_roughness"],
            "seismic_intensity": cp["seismic_intensity"],
            "seismic_group": cp["seismic_group"],
            "site_class": cp["site_class"],
            "frame_seismic_grade": cp["frame_seismic_grade"],
        }})
    pm.refresh()
    return {{"status": "ok", "stories_built": len(zrc_specs)}}


if __name__ == "__main__":
    result = build_in_yjk9(MODEL_PAYLOAD)
    print("[OK] YJK 9.0 建模完成:", result)
'''


def fix_local_yjk_api_config() -> bool:
    """检查并修补当前解释器下已安装的 yjk_api/config.json 管道别名。"""
    try:
        import yjk_api  # type: ignore
    except ImportError:
        print("[WARN] 当前 Python 环境未安装 yjk_api（需 CPython 3.12 环境安装 yjk_api-0.3.1）。")
        return False

    cfg_path = Path(yjk_api.__file__).parent / "config.json"
    if not cfg_path.is_file():
        print(f"[WARN] 未找到配置文件: {cfg_path}")
        return False

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    changed = False
    if isinstance(cfg.get("pipes"), dict):
        pipes = cfg["pipes"]
        if "yjk-structure" not in pipes:
            src_val = pipes.get("yjk_structure_yjks") or pipes.get("structure")
            if src_val:
                pipes["yjk-structure"] = src_val
                changed = True
    elif "yjk-structure" not in cfg:
        cfg["yjk-structure"] = "agent.structure"
        changed = True

    if changed:
        cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已修补 {cfg_path}，补充 'yjk-structure' 管道别名。")
    else:
        print(f"[OK] {cfg_path} 已包含 'yjk-structure' 管道映射，无需修改。")
    return True


def _run_live_in_yjk9(payload: dict[str, Any]) -> dict[str, Any]:
    """安全直连执行路线 2：严禁 exec()，直接调用已安装 yjk_api 完成建模。"""
    fix_local_yjk_api_config()
    import yjk_api as yk  # type: ignore
    from yjk_api.model import ProjectModel  # type: ignore

    client = yk.get_client()
    pm = ProjectModel(client)
    col_sec_map = {
        cs["idx"]: (pm.def_col_sect(kind=3, mat=cs["mat"], b=cs["b_mm"]) if cs["kind"] == 3 else pm.def_col_sect(kind=1, mat=cs["mat"], b=cs["b_mm"], h=cs["h_mm"]))
        for cs in payload["col_sections"]
    }
    col_sec_map = {k: (v["id"] if isinstance(v, dict) and "id" in v else v) for k, v in col_sec_map.items()}
    beam_sec_map = {bs["idx"]: pm.def_beam_sect(kind=1, mat=bs["mat"], b=bs["b_mm"], h=bs["h_mm"]) for bs in payload["beam_sections"]}
    beam_sec_map = {k: (v["id"] if isinstance(v, dict) and "id" in v else v) for k, v in beam_sec_map.items()}
    wall_sec_map = {ws["idx"]: pm.def_wall_sect(kind=1, mat=ws["mat"], b=ws["thick_mm"]) for ws in payload["wall_sections"]}
    wall_sec_map = {k: (v["id"] if isinstance(v, dict) and "id" in v else v) for k, v in wall_sec_map.items()}
    wh_def_map = {wh["idx"]: pm.def_wallhole(b=wh["b_mm"], h=wh["h_mm"]) for wh in payload["wall_hole_defs"]}
    wh_def_map = {k: (v["id"] if isinstance(v, dict) and "id" in v else v) for k, v in wh_def_map.items()}

    zrc_specs = []
    for st in payload["stories"]:
        sf = pm.new_stdflr(height=st["height_mm"], dead=5.0, live=2.0, name=st["story_name"])
        sf_id = sf["id"] if isinstance(sf, dict) and "id" in sf else sf
        created_nodes = pm.create_nodes(sf_id, [{"x": j["x_mm"], "y": j["y_mm"], "hdiff": j["hdiff_mm"]} for j in st["joints"]])
        node_ids = [n["id"] if isinstance(n, dict) else n for n in created_nodes]
        axis_reqs = [{"node1_id": node_ids[ax["jt1_idx"]], "node2_id": node_ids[ax["jt2_idx"]], "name": ax.get("label", "")} for ax in st["axes"]]
        created_axes = pm.create_axes(sf_id, axis_reqs) if axis_reqs else []
        axis_ids = [a["id"] if isinstance(a, dict) else a for a in created_axes]
        grid_reqs = [
            {"node1_id": node_ids[gr["jt1_idx"]], "node2_id": node_ids[gr["jt2_idx"]], "axis_id": axis_ids[gr["axis_idx"]] if gr["axis_idx"] < len(axis_ids) else 0}
            for gr in st["grids"]
        ]
        created_grids = pm.create_grids(sf_id, grid_reqs) if grid_reqs else []
        grid_ids = [g["id"] if isinstance(g, dict) else g for g in created_grids]
        if st["columns"]:
            pm.create_columns(sf_id, [{"node_id": node_ids[c["jt_idx"]], "sect_id": col_sec_map[c["sect_idx"]], "ecc_x": c["ecc_x_mm"], "ecc_y": c["ecc_y_mm"], "ang": c["rotation_deg"]} for c in st["columns"]])
        if st["beams"]:
            pm.create_beams(sf_id, [{"grid_id": grid_ids[b["grid_idx"]], "sect_id": beam_sec_map[b["sect_idx"]], "ecc": b["ecc_mm"], "hdiff1": b["hdiff1_mm"], "hdiff2": b["hdiff2_mm"]} for b in st["beams"]])
        if st["walls"]:
            pm.create_walls(sf_id, [{"grid_id": grid_ids[w["grid_idx"]], "sect_id": wall_sec_map[w["sect_idx"]], "ecc": w["ecc_mm"]} for w in st["walls"]])
        if st["wall_holes"]:
            pm.create_wall_holes(sf_id, [{"grid_id": grid_ids[wh["grid_idx"]], "sect_id": wh_def_map[wh["sect_idx"]], "ecc": wh["ecc_mm"], "hdiff": wh["hdiff_mm"]} for wh in st["wall_holes"]])
        if hasattr(pm, "generate_slab"):
            pm.generate_slab(sf_id)
        for sl in st.get("slabs", []):
            if sl.get("room_is_hole") and hasattr(pm, "set_slab_hole"):
                pm.set_slab_hole(sf_id, sl["xc_mm"], sl["yc_mm"])
            elif sl.get("room_is_hole") and hasattr(pm, "set_slab_thick"):
                pm.set_slab_thick(sf_id, sl["xc_mm"], sl["yc_mm"], 0)
            elif hasattr(pm, "set_slab_thick"):
                pm.set_slab_thick(sf_id, sl["xc_mm"], sl["yc_mm"], int(sl.get("thickness_mm", 120)))
            if sl.get("cc_mm") and hasattr(pm, "set_slab_cc"):
                pm.set_slab_cc(sf_id, sl["xc_mm"], sl["yc_mm"], int(sl["cc_mm"]))
        zrc_specs.append({"no": st["story_no"], "stdflr_id": sf_id, "level_b": st["level_b_mm"], "height": st["height_mm"], "col_conc": st["col_conc_mpa"], "beam_conc": st["beam_conc_mpa"], "wall_conc": st["wall_conc_mpa"]})
    pm.create_zrc(zrc_specs)
    cp = payload["calc_params"]
    if hasattr(pm, "set_project_para"):
        pm.set_project_para({"wind_pressure": cp["wind_w0_kn_m2"], "wind_roughness": cp["wind_roughness"], "seismic_intensity": cp["seismic_intensity"], "seismic_group": cp["seismic_group"], "site_class": cp["site_class"], "frame_seismic_grade": cp["frame_seismic_grade"]})
    pm.refresh()
    return {"status": "ok", "stories_built": len(zrc_specs)}


def export_standalone_yjk_script(model: dict[str, Any], out_script_path: Path) -> Path:
    clean_payload = serialize_normalized_model(model)
    slim_payload = {k: v for k, v in clean_payload.items() if k != "diagnostics"}
    payload_str = json.dumps(slim_payload, ensure_ascii=False)
    payload_b64 = base64.b64encode(zlib.compress(payload_str.encode("utf-8"), level=6)).decode("ascii")
    safe_proj = str(clean_payload["project_name"]).replace('"""', "'''").replace("\n", " ").replace("\r", " ")
    code = RUNNER_TEMPLATE.format(
        project_name=safe_proj,
        payload_b64=payload_b64,
    )
    ast.parse(code, filename=str(out_script_path))
    out_script_path.parent.mkdir(parents=True, exist_ok=True)
    out_script_path.write_text(code, encoding="utf-8")
    return out_script_path


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="路线 2 & 路线 4：YJK 9.0 MCP (direct_pipe) / YJK Agent (bridge) 双模建模驱动器")
    parser.add_argument("ir_json", nargs="?", help="输入结构语义 IR JSON 路径")
    parser.add_argument("--export-script", default=None, help="生成独立可移植的 YJK 9.0 / YJK Agent 一键建模 Python 脚本路径")
    parser.add_argument("--live", action="store_true", help="在当前 CPython 3.12 环境直接通过 yjk_api 驱动已打开的 YJK 9.0 建模")
    parser.add_argument("--fix-yjk-api-config", action="store_true", help="检测并修补当前环境 yjk_api/config.json 管道别名")
    parser.add_argument("--base-elev-m", type=float, default=None, help="显式指定首层柱底标高 (m)")
    parser.add_argument("--concrete-mpa", type=int, default=None, help="显式指定混凝土标准强度等级")
    parser.add_argument("--wind-w0", type=float, default=None, help="显式指定基本风压 w0 (kN/m2)")
    parser.add_argument("--wind-roughness", type=str, default=None, help="显式指定地面粗糙度类别 (A/B/C/D)")
    parser.add_argument("--include-gz", action="store_true", help="将砌体构造柱建入模型")
    parser.add_argument("--include-midstory-beams", action="store_true", help="将半层梯梁并入标准层")
    args = parser.parse_args()

    if args.fix_yjk_api_config:
        fix_local_yjk_api_config()
        if not args.ir_json:
            return

    if not args.ir_json:
        parser.error("请提供 ir_json 路径，或使用 --fix-yjk-api-config。")

    ir_path = Path(args.ir_json)
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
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
    out_script = Path(args.export_script) if args.export_script else ir_path.with_name(f"{ir_path.stem}_yjk9_agent_runner.py")
    export_standalone_yjk_script(model, out_script)
    print(f"[OK] 已生成 YJK 9.0 (路线 2 direct_pipe / 路线 4 YJK Agent bridge) 双模建模脚本: {out_script}")

    for ap in model["diagnostics"].get("approximations", []):
        print(f"[NOTICE - 近似取值告知] {ap['item']}: {ap['original']} -> {ap['applied']}")

    if args.live:
        clean_payload = serialize_normalized_model(model)
        slim_payload = {k: v for k, v in clean_payload.items() if k != "diagnostics"}
        res = _run_live_in_yjk9(slim_payload)
        print(f"[OK] 已实时写入 YJK 9.0 实例: {res}")


if __name__ == "__main__":
    main()
