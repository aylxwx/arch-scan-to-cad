#!/usr/bin/env python3
"""
check_capacity_gap.py — 既有建筑改造加固「原图实配 vs 现行计算」配筋缺口对比与热力图引擎

核心工程价值：
1. 从结构语义 IR 自动导出精确的既有实配钢筋承载力清单（`*_rebar_manifest.json`），
   使用 `core.material_parser.parse_rebar_area_mm2` 严格按原图历史牌号强度（如 HPB235=210MPa、
   HRB335=300MPa、HRB400=360MPa）计算既有抗拉承载力 `cap_orig_kn = fy_orig * As_orig / 1000`。
2. 读入现行规范计算软件（YJK/PKPM 等）导出的构件计算配筋需求（CSV 或 JSON），
   自动计算强度折算后的安全比：
       eta = (fy_orig * As_orig) / (fy_calc * As_calc)
   彻底杜绝「把老图 HRB335/HPB235 面积直接拿去和现行 HRB400 计算面积对比」的致命漏判！
3. 一键输出：
   - 红/黄/绿三色改造加固缺口热力图 DXF（`GAP_CRITICAL` 红 <0.85、`GAP_MARGINAL` 黄 0.85~1.00、
     `GAP_SAFE` 绿 >=1.00、`GAP_UNKNOWN` 洋红 缺实配/未知牌号 + 图例框与百分比标注）
   - 按最不利安全比排序的 Markdown 与 CSV 加固优先级清单（含折算 HRB400 需补强配筋面积 mm²）。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf.enums import TextEntityAlignment

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core.geom_engine import make_strip_polygon, resolve_circle_diameter, resolve_pt
from core.layer_standard import COMPANY_LINETYPES
from core.material_parser import parse_rebar_area_mm2

DEFAULT_FY_CALC_MPA = 360.0  # 现行 HRB400 抗拉强度设计值


def _beam_endpoints_mm(bm: dict[str, Any], x_map: dict[str, float], y_map: dict[str, float]) -> tuple[tuple[float, float], tuple[float, float], float] | None:
    if bm.get("start_grid") and bm.get("end_grid"):
        return resolve_pt(bm["start_grid"], x_map, y_map), resolve_pt(bm["end_grid"], x_map, y_map), 0.0
    al = bm.get("axis_line")
    if not al:
        return None
    off = float(al.get("offset_mm", 0.0))
    ext_s = float(al.get("extend_start_mm", 0.0))
    ext_e = float(al.get("extend_end_mm", 0.0))
    if str(al.get("type")) == "horizontal":
        yv = y_map[str(al["axis"])]
        xs, xe = x_map[str(al["from"])], x_map[str(al["to"])]
        if xs > xe:
            xs, xe = xe, xs
            ext_s, ext_e = ext_e, ext_s
        return (xs - ext_s, yv), (xe + ext_e, yv), off
    xv = x_map[str(al["axis"])]
    ys, ye = y_map[str(al["from"])], y_map[str(al["to"])]
    if ys > ye:
        ys, ye = ye, ys
        ext_s, ext_e = ext_e, ext_s
    return (xv, ys - ext_s), (xv, ye + ext_e), off


def _combine_parsed_specs(specs: list[str], width_mm: float = 1000.0) -> dict[str, Any]:
    total_area = 0.0
    total_cap = 0.0
    has_unknown = False
    valid_specs: list[str] = []
    for sp in specs:
        s = str(sp or "").strip()
        if not s:
            continue
        valid_specs.append(s)
        res = parse_rebar_area_mm2(s, width_mm=width_mm)
        total_area += res["area_mm2"]
        if res["fy_mpa"] is None and res["area_mm2"] > 0:
            has_unknown = True
        elif res["capacity_kn"] is not None:
            total_cap += res["capacity_kn"]
    if total_area <= 0:
        return {"spec": " + ".join(valid_specs), "as_mm2": 0.0, "fy_mpa": None, "cap_kn": None}
    if has_unknown:
        return {"spec": " + ".join(valid_specs), "as_mm2": round(total_area, 2), "fy_mpa": None, "cap_kn": None}
    eff_fy = (total_cap * 1000.0) / total_area if total_area > 0 else None
    return {
        "spec": " + ".join(valid_specs),
        "as_mm2": round(total_area, 2),
        "fy_mpa": round(eff_fy, 1) if eff_fy is not None else None,
        "cap_kn": round(total_cap, 2),
    }


def extract_rebar_manifest(ir_data: dict[str, Any]) -> dict[str, Any]:
    """Extract per-floor original rebar area & tensile capacity (fy * As) manifest from IR JSON."""
    meta = ir_data.get("project_meta") or {}
    floors_out: list[dict[str, Any]] = []

    for fl in ir_data.get("floors") or []:
        fid = str(fl.get("floor_id", ""))
        grid = fl.get("grid") or {}
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("x_axes", [])}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("y_axes", [])}

        beams_out: list[dict[str, Any]] = []
        for bm in fl.get("beams") or []:
            bid = str(bm.get("id", ""))
            cent = bm.get("centralized") or {}
            b_mm = float(cent.get("b_mm") or bm.get("b_mm") or 250.0)
            h_mm = float(cent.get("h_mm") or bm.get("h_mm") or 500.0)
            top_cont = str(cent.get("top_continuous") or "").strip()
            bot_cont = str(cent.get("bottom_continuous") or "").strip()
            if ";" in top_cont and not bot_cont:
                parts = [p.strip() for p in top_cont.split(";", 1)]
                top_cont, bot_cont = parts[0], parts[1]

            sections: dict[str, dict[str, Any]] = {}
            if top_cont:
                sections["top_continuous"] = _combine_parsed_specs([top_cont])
            if bot_cont:
                sections["bottom_continuous"] = _combine_parsed_specs([bot_cont])

            spans = bm.get("spans") or bm.get("in_situ_spans") or []
            if spans:
                for sp_idx, sp in enumerate(spans, 1):
                    prefix = f"span{sp_idx}_" if len(spans) > 1 else ""
                    for loc_key, norm_loc, fallback_spec in (
                        ("left_support_top", "left_top", top_cont),
                        ("left_top", "left_top", top_cont),
                        ("mid_top", "mid_top", top_cont),
                        ("right_support_top", "right_top", top_cont),
                        ("right_top", "right_top", top_cont),
                        ("mid_bottom", "mid_bottom", bot_cont),
                        ("bottom", "mid_bottom", bot_cont),
                    ):
                        raw_sp = str(sp.get(loc_key) or "").strip()
                        if not raw_sp and f"{prefix}{norm_loc}" in sections:
                            continue
                        eff_sp = raw_sp or fallback_spec
                        if eff_sp:
                            sections[f"{prefix}{norm_loc}"] = _combine_parsed_specs([eff_sp])
                            if len(spans) == 1:
                                sections.setdefault(norm_loc, sections[f"{prefix}{norm_loc}"])
            else:
                if top_cont:
                    for k in ("left_top", "right_top"):
                        sections.setdefault(k, sections["top_continuous"])
                if bot_cont:
                    sections.setdefault("mid_bottom", sections["bottom_continuous"])

            ep = _beam_endpoints_mm(bm, x_map, y_map)
            geom = None
            if ep:
                p0, p1, off = ep
                geom = {"p0": [round(p0[0], 1), round(p0[1], 1)], "p1": [round(p1[0], 1), round(p1[1], 1)], "offset_mm": off}

            beams_out.append({
                "id": bid,
                "kind": str(bm.get("kind", "rc_frame_beam")),
                "b_mm": b_mm,
                "h_mm": h_mm,
                "geom": geom,
                "sections": sections,
            })

        cols_out: list[dict[str, Any]] = []
        for col in fl.get("columns") or []:
            cid = str(col.get("id", ""))
            gref = col.get("grid_pos") or col.get("grid")
            if not gref:
                continue
            gx, gy = resolve_pt(gref, x_map, y_map)
            cx = gx + float(col.get("offset_x_mm", 0.0))
            cy = gy + float(col.get("offset_y_mm", 0.0))
            sec = col.get("section") if isinstance(col.get("section"), dict) else col
            rebar_info = col.get("rebar") if isinstance(col.get("rebar"), dict) else {}
            specs: list[str] = []
            for k in ("rebar_all", "all_longitudinal", "longitudinal", "main_bars"):
                v = col.get(k) or rebar_info.get(k)
                if v:
                    specs.append(str(v))
            if not specs:
                for k in ("corner_bars", "b_side_bars", "h_side_bars"):
                    v = col.get(k) or rebar_info.get(k)
                    if v:
                        specs.append(str(v))
            total_sec = _combine_parsed_specs(specs)
            shape = str(sec.get("shape", col.get("shape", "rect"))).lower()
            cols_out.append({
                "id": cid,
                "kind": str(col.get("kind", "frame_column")),
                "shape": shape,
                "b_mm": resolve_circle_diameter(sec) if shape in ("circle", "round", "circular") else float(sec.get("b_mm", col.get("b_mm", 400.0))),
                "h_mm": resolve_circle_diameter(sec) if shape in ("circle", "round", "circular") else float(sec.get("h_mm", col.get("h_mm", 400.0))),
                "center": [round(cx, 1), round(cy, 1)],
                "sections": {"total": total_sec},
            })

        slabs_out: list[dict[str, Any]] = []
        for s_idx, sl in enumerate(fl.get("slabs") or [], 1):
            if str(sl.get("kind", "cast_in_place")).lower() != "cast_in_place":
                continue
            sid = str(sl.get("id") or sl.get("tag_name") or f"SLAB_{s_idx}")
            br = sl.get("bottom_rebar") or {}
            bx = str(sl.get("bottom_x") or br.get("x") or "").strip()
            by = str(sl.get("bottom_y") or br.get("y") or "").strip()
            secs: dict[str, dict[str, Any]] = {}
            if bx:
                secs["bottom_x"] = _combine_parsed_specs([bx], width_mm=1000.0)
            if by:
                secs["bottom_y"] = _combine_parsed_specs([by], width_mm=1000.0)
            for nb_i, nb in enumerate(sl.get("negative_bars") or [], 1):
                sp = str(nb.get("spec") or "").strip()
                if sp:
                    nb_key = f"neg_{nb.get('orig_tag') or nb_i}"
                    secs[nb_key] = _combine_parsed_specs([sp], width_mm=1000.0)
            slabs_out.append({
                "id": sid,
                "thickness_mm": float(sl.get("thickness_mm") or 120.0),
                "sections": secs,
            })

        floors_out.append({
            "floor_id": fid,
            "name": str(fl.get("name", fid)),
            "elevation_m": fl.get("elevation_m"),
            "beams": beams_out,
            "columns": cols_out,
            "slabs": slabs_out,
        })

    return {
        "schema_version": "1.0",
        "project_name": str(meta.get("project_name", "未命名工程")),
        "floors": floors_out,
    }


def export_rebar_manifest(ir_data: dict[str, Any], out_path: str | Path) -> dict[str, Any]:
    manifest = extract_rebar_manifest(ir_data)
    p = Path(out_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def load_calc_demands(path: str | Path, default_fy_calc: float = DEFAULT_FY_CALC_MPA) -> list[dict[str, Any]]:
    """Load calculated demand records from CSV or JSON."""
    p = Path(path)
    rows: list[dict[str, Any]] = []
    if p.suffix.lower() == ".json":
        raw = json.loads(p.read_text(encoding="utf-8"))
        items = raw.get("demands", raw) if isinstance(raw, dict) else raw
        for it in items:
            rows.append(dict(it))
    else:
        with p.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for r in reader:
                rows.append(dict(r))

    norm: list[dict[str, Any]] = []
    for r in rows:
        fid = str(r.get("floor_id") or r.get("floor") or "").strip()
        eid = str(r.get("element_id") or r.get("id") or r.get("member_id") or "").strip()
        etype = str(r.get("element_type") or r.get("type") or "").strip().lower()
        loc = str(r.get("location") or r.get("section") or "").strip().lower()
        as_raw = r.get("as_calc_mm2") or r.get("As_calc_mm2") or r.get("As_calc") or r.get("as_calc") or r.get("area_mm2")
        if not eid or as_raw in (None, ""):
            continue
        fy_raw = r.get("fy_calc_mpa") or r.get("fy_calc") or default_fy_calc
        as_calc = float(as_raw)
        fy_calc = float(fy_raw)
        if not etype:
            eu = eid.upper()
            if eu.startswith(("KZ", "Z", "GZ", "YBZ", "GBZ", "TZ")):
                etype = "column"
            elif eu.startswith(("LB", "XB", "B", "SLAB")):
                etype = "slab"
            else:
                etype = "beam"
        norm.append({
            "floor_id": fid,
            "element_type": etype,
            "element_id": eid,
            "location": loc,
            "as_calc_mm2": as_calc,
            "fy_calc_mpa": fy_calc,
            "cap_calc_kn": round(fy_calc * as_calc / 1000.0, 2),
        })
    return norm


def _classify_eta(eta: float | None) -> tuple[str, str, str]:
    if eta is None:
        return ("UNKNOWN_ORIG", "GAP_UNKNOWN", "原图配筋缺失/牌号未知，须现场核实")
    if eta < 0.85:
        return ("CRITICAL", "GAP_CRITICAL", "严重不足（建议粘钢/包钢/加大截面加固）")
    if eta < 1.00:
        return ("MARGINAL", "GAP_MARGINAL", "轻度不足/临界（建议碳纤维/局部补强复核）")
    return ("SAFE", "GAP_SAFE", "满足现行计算需求")


def evaluate_capacity_gaps(
    manifest: dict[str, Any],
    demands: list[dict[str, Any]],
    floor_filter: str | None = None,
) -> list[dict[str, Any]]:
    """Compare original capacity (fy_orig * As_orig) against calculated demand (fy_calc * As_calc)."""
    # Build lookup: (floor_id, etype, eid) -> item
    index: dict[tuple[str, str, str], dict[str, Any]] = {}
    fallback_by_id: dict[tuple[str, str], tuple[str, dict[str, Any]]] = {}
    for fl in manifest.get("floors") or []:
        fid = str(fl.get("floor_id", ""))
        for etype, key in (("beam", "beams"), ("column", "columns"), ("slab", "slabs")):
            for item in fl.get(key) or []:
                eid = str(item.get("id", ""))
                index[(fid, etype, eid)] = item
                fallback_by_id.setdefault((etype, eid), (fid, item))

    results: list[dict[str, Any]] = []
    for d in demands:
        fid = d["floor_id"]
        if floor_filter and fid and fid != floor_filter:
            continue
        etype = d["element_type"]
        eid = d["element_id"]
        loc = d["location"]

        item = index.get((fid, etype, eid))
        if item is None and not fid:
            hit = fallback_by_id.get((etype, eid))
            if hit:
                fid, item = hit
        if floor_filter and fid != floor_filter:
            continue

        sec_info: dict[str, Any] | None = None
        matched_loc = loc or "default"
        if item is not None:
            secs = item.get("sections") or {}
            if loc and loc in secs:
                sec_info = secs[loc]
                matched_loc = loc
            elif loc == "bottom" and "mid_bottom" in secs:
                sec_info = secs["mid_bottom"]
                matched_loc = "mid_bottom"
            elif loc in ("top", "support") and "left_top" in secs:
                sec_info = secs["left_top"]
                matched_loc = "left_top"
            elif "total" in secs:
                sec_info = secs["total"]
                matched_loc = "total"
            elif secs:
                # Pick matching prefix or minimum capacity section conservatively
                matching = [(k, v) for k, v in secs.items() if loc and loc in k]
                cands = matching if matching else list(secs.items())
                matched_loc, sec_info = min(
                    cands,
                    key=lambda kv: (kv[1].get("cap_kn") if kv[1].get("cap_kn") is not None else -1.0),
                )

        cap_orig = sec_info.get("cap_kn") if sec_info else None
        as_orig = sec_info.get("as_mm2") if sec_info else None
        fy_orig = sec_info.get("fy_mpa") if sec_info else None
        orig_spec = sec_info.get("spec", "") if sec_info else ""

        cap_calc = d["cap_calc_kn"]
        eta = round(cap_orig / cap_calc, 3) if (cap_orig is not None and cap_calc > 0) else None
        status, layer, advice = _classify_eta(eta)
        deficit_kn = round(max(0.0, cap_calc - cap_orig), 2) if cap_orig is not None else None
        extra_hrb400_mm2 = round((deficit_kn * 1000.0) / DEFAULT_FY_CALC_MPA, 1) if deficit_kn is not None else None

        results.append({
            "floor_id": fid or "UNKNOWN",
            "element_type": etype,
            "element_id": eid,
            "location": matched_loc,
            "orig_spec": orig_spec,
            "as_orig_mm2": as_orig,
            "fy_orig_mpa": fy_orig,
            "cap_orig_kn": cap_orig,
            "as_calc_mm2": d["as_calc_mm2"],
            "fy_calc_mpa": d["fy_calc_mpa"],
            "cap_calc_kn": cap_calc,
            "eta": eta,
            "status": status,
            "layer": layer,
            "deficit_kn": deficit_kn,
            "extra_hrb400_mm2": extra_hrb400_mm2,
            "advice": advice,
        })

    # Sort: UNKNOWN_ORIG & CRITICAL first (lowest eta first)
    results.sort(key=lambda r: (0 if r["eta"] is None else 1, r["eta"] if r["eta"] is not None else -1.0, r["floor_id"], r["element_id"]))
    return results


def render_gap_heatmap_dxf(
    ir_data: dict[str, Any],
    gap_results: list[dict[str, Any]],
    out_dxf: str | Path,
    floor_filter: str | None = None,
) -> dict[str, Any]:
    """Generate Red/Yellow/Green retrofit capacity-gap heatmap DXF on the structural grid."""
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    doc.header["$LTSCALE"] = 1000.0
    doc.header["$CELTSCALE"] = 1.0
    doc.header["$PSLTSCALE"] = 0

    for lt_name, lt_desc, lt_pat in COMPANY_LINETYPES:
        if lt_name not in doc.linetypes:
            doc.linetypes.add(lt_name, pattern=lt_pat, description=lt_desc)

    doc.styles.add("TSSD_HZ", font="tssdeng.shx", dxfattribs={"bigfont": "hztxt.shx", "width": 0.7})

    heatmap_layers = [
        ("AXIS", 9, "DOTE", 13),
        ("AXIS_TEXT", 7, "Continuous", 18),
        ("BASE_STRUCT", 8, "Continuous", 15),
        ("GAP_CRITICAL", 1, "Continuous", 50),   # Red (<0.85)
        ("GAP_MARGINAL", 2, "Continuous", 40),   # Yellow (0.85~1.00)
        ("GAP_SAFE", 3, "Continuous", 25),       # Green (>=1.00)
        ("GAP_UNKNOWN", 6, "Continuous", 35),    # Magenta (missing orig)
        ("GAP_TEXT", 7, "Continuous", 20),
        ("TITL", 7, "Continuous", 35),
    ]
    for name, color, lt, lw in heatmap_layers:
        if name not in doc.layers:
            doc.layers.add(name, color=color, linetype=lt, lineweight=lw)

    msp = doc.modelspace()

    # Map worst result per (floor_id, element_type, element_id)
    worst_map: dict[tuple[str, str, str], dict[str, Any]] = {}
    for r in gap_results:
        k = (r["floor_id"], r["element_type"], r["element_id"])
        cur = worst_map.get(k)
        if cur is None:
            worst_map[k] = r
        else:
            r_val = -1.0 if r["eta"] is None else r["eta"]
            c_val = -1.0 if cur["eta"] is None else cur["eta"]
            if r_val < c_val:
                worst_map[k] = r

    floors = [f for f in (ir_data.get("floors") or []) if not floor_filter or str(f.get("floor_id")) == floor_filter]
    x_offset = 0.0
    rendered_floors = 0

    for fl in floors:
        fid = str(fl.get("floor_id", ""))
        grid = fl.get("grid") or {}
        x_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("x_axes", [])}
        y_map = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("y_axes", [])}
        if not x_map or not y_map:
            continue
        rendered_floors += 1
        xmin, xmax = min(x_map.values()), max(x_map.values())
        ymin, ymax = min(y_map.values()), max(y_map.values())
        span_x = max(6000.0, xmax - xmin)
        ox = x_offset - xmin
        oy = -ymin

        # Grid axes
        for lbl, xv in x_map.items():
            msp.add_line((ox + xv, oy + ymin - 1200), (ox + xv, oy + ymax + 1200), dxfattribs={"layer": "AXIS"})
            msp.add_text(lbl, dxfattribs={"layer": "AXIS_TEXT", "style": "TSSD_HZ", "height": 350, "width": 0.7}).set_placement(
                (ox + xv, oy + ymin - 1700), align=TextEntityAlignment.MIDDLE_CENTER
            )
        for lbl, yv in y_map.items():
            msp.add_line((ox + xmin - 1200, oy + yv), (ox + xmax + 1200, oy + yv), dxfattribs={"layer": "AXIS"})
            msp.add_text(lbl, dxfattribs={"layer": "AXIS_TEXT", "style": "TSSD_HZ", "height": 350, "width": 0.7}).set_placement(
                (ox + xmin - 1700, oy + yv), align=TextEntityAlignment.MIDDLE_CENTER
            )

        # Beams
        for bm in fl.get("beams") or []:
            ep = _beam_endpoints_mm(bm, x_map, y_map)
            if not ep:
                continue
            p0, p1, off = ep
            b_mm = float((bm.get("centralized") or {}).get("b_mm") or bm.get("b_mm") or 250.0)
            poly = make_strip_polygon((ox + p0[0], oy + p0[1]), (ox + p1[0], oy + p1[1]), b_mm, off)
            res = worst_map.get((fid, "beam", str(bm.get("id", ""))))
            layer = res["layer"] if res else "BASE_STRUCT"
            pts = list(poly.exterior.coords)[:-1]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer, "const_width": 40.0 if res else 0.0})
            if res:
                h = msp.add_hatch(dxfattribs={"layer": layer})
                h.set_solid_fill(color=256)
                h.paths.add_polyline_path(pts, is_closed=True)
                mx = 0.5 * (p0[0] + p1[0]) + ox
                my = 0.5 * (p0[1] + p1[1]) + oy
                eta_s = f"n={res['eta']:.2f}" if res["eta"] is not None else "n=?"
                ang = math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0]))
                if ang > 90 or ang <= -90:
                    ang += 180.0
                msp.add_text(
                    f"{res['element_id']} {eta_s}",
                    dxfattribs={"layer": "GAP_TEXT", "style": "TSSD_HZ", "height": 260, "width": 0.7, "rotation": ang},
                ).set_placement((mx, my), align=TextEntityAlignment.MIDDLE_CENTER)

        # Columns
        for col in fl.get("columns") or []:
            gref = col.get("grid_pos") or col.get("grid")
            if not gref:
                continue
            gx, gy = resolve_pt(gref, x_map, y_map)
            cx = ox + gx + float(col.get("offset_x_mm", 0.0))
            cy = oy + gy + float(col.get("offset_y_mm", 0.0))
            sec = col.get("section") if isinstance(col.get("section"), dict) else col
            shape = str(sec.get("shape", col.get("shape", "rect"))).lower()
            if shape in ("circle", "round", "circular"):
                d_val = resolve_circle_diameter(sec)
                bw = hh = d_val
            else:
                bw = float(sec.get("b_mm", col.get("b_mm", 400.0)))
                hh = float(sec.get("h_mm", col.get("h_mm", 400.0)))
            res = worst_map.get((fid, "column", str(col.get("id", ""))))
            layer = res["layer"] if res else "BASE_STRUCT"
            pts = [(cx - bw / 2, cy - hh / 2), (cx + bw / 2, cy - hh / 2), (cx + bw / 2, cy + hh / 2), (cx - bw / 2, cy + hh / 2)]
            msp.add_lwpolyline(pts, close=True, dxfattribs={"layer": layer})
            if res:
                h = msp.add_hatch(dxfattribs={"layer": layer})
                h.set_solid_fill(color=256)
                h.paths.add_polyline_path(pts, is_closed=True)
                eta_s = f"n={res['eta']:.2f}" if res["eta"] is not None else "n=?"
                msp.add_text(
                    f"{res['element_id']} {eta_s}",
                    dxfattribs={"layer": "GAP_TEXT", "style": "TSSD_HZ", "height": 240, "width": 0.7},
                ).set_placement((cx, cy + hh / 2 + 280), align=TextEntityAlignment.BOTTOM_CENTER)

        # Title & Legend
        msp.add_text(
            f"{fl.get('name', fid)} — 改造加固配筋缺口热力图 (fy_orig*As_orig / fy_calc*As_calc)",
            dxfattribs={"layer": "TITL", "style": "TSSD_HZ", "height": 500, "width": 0.7},
        ).set_placement((ox + 0.5 * (xmin + xmax), oy + ymin - 3000), align=TextEntityAlignment.MIDDLE_CENTER)

        leg_x = ox + xmax + 2600
        leg_y = oy + ymax
        legend_rows = [
            ("GAP_CRITICAL", "红: 严重不足 (eta < 0.85)"),
            ("GAP_MARGINAL", "黄: 临界不足 (0.85 <= eta < 1.00)"),
            ("GAP_SAFE", "绿: 满足需求 (eta >= 1.00)"),
            ("GAP_UNKNOWN", "洋红: 原图实配未知/待核"),
        ]
        for idx_l, (l_layer, l_txt) in enumerate(legend_rows):
            ly = leg_y - idx_l * 650
            box_pts = [(leg_x, ly - 180), (leg_x + 500, ly - 180), (leg_x + 500, ly + 180), (leg_x, ly + 180)]
            msp.add_lwpolyline(box_pts, close=True, dxfattribs={"layer": l_layer})
            hh_l = msp.add_hatch(dxfattribs={"layer": l_layer})
            hh_l.set_solid_fill(color=256)
            hh_l.paths.add_polyline_path(box_pts, is_closed=True)
            msp.add_text(l_txt, dxfattribs={"layer": "GAP_TEXT", "style": "TSSD_HZ", "height": 260, "width": 0.7}).set_placement(
                (leg_x + 680, ly), align=TextEntityAlignment.MIDDLE_LEFT
            )

        x_offset += span_x + 12000.0

    out_p = Path(out_dxf)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(str(out_p))
    return {"out_dxf": str(out_p), "rendered_floors": rendered_floors}


def render_gap_markdown(project_name: str, gap_results: list[dict[str, Any]]) -> str:
    n_crit = sum(1 for r in gap_results if r["status"] == "CRITICAL")
    n_marg = sum(1 for r in gap_results if r["status"] == "MARGINAL")
    n_safe = sum(1 for r in gap_results if r["status"] == "SAFE")
    n_unk = sum(1 for r in gap_results if r["status"] == "UNKNOWN_ORIG")

    lines = [
        f"# {project_name} — 既有建筑原图实配 vs 现行计算配筋缺口诊断报告",
        "",
        "> **核心判定公式**：$\\eta = \\frac{f_{y,\\text{orig}} \\cdot A_{s,\\text{orig}}}{f_{y,\\text{calc}} \\cdot A_{s,\\text{calc}}}$（严格按原图历史钢筋牌号 $f_y$ 折算，杜绝误将旧牌号面积按现行 HRB400 等效）",
        "",
        f"- **统计总览**：共核查 `{len(gap_results)}` 项控制截面 — 严重不足（红 `<0.85`）：**`{n_crit}`** 项 | 临界不足（黄 `0.85~1.00`）：**`{n_marg}`** 项 | 满足（绿 `>=1.00`）：**`{n_safe}`** 项 | 待核未知（洋红）：**`{n_unk}`** 项",
        "",
        "| 优先级 | 楼层 | 构件 | 控制截面 | 原图实配规格 | 原图 $A_s$ ($\\text{mm}^2$) | 原图 $f_y$ | 计算 $A_s$ ($\\text{mm}^2$) | 计算 $f_y$ | 安全比 $\\eta$ | 等级 | 缺口需补 HRB400 ($\\text{mm}^2$) | 加固建议 |",
        "| :---: | :---: | :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
    ]
    for i, r in enumerate(gap_results, 1):
        eta_s = f"**{r['eta']:.3f}**" if r["eta"] is not None else "**UNKNOWN**"
        as_o = f"{r['as_orig_mm2']:.1f}" if r["as_orig_mm2"] is not None else "-"
        fy_o = f"{r['fy_orig_mpa']:.0f}" if r["fy_orig_mpa"] is not None else "-"
        ex_s = f"{r['extra_hrb400_mm2']:.1f}" if r["extra_hrb400_mm2"] is not None else "-"
        lines.append(
            f"| {i} | `{r['floor_id']}` | `{r['element_id']}` | `{r['location']}` | `{r['orig_spec'] or '-'}` | {as_o} | {fy_o} | {r['as_calc_mm2']:.1f} | {r['fy_calc_mpa']:.0f} | {eta_s} | `{r['status']}` | {ex_s} | {r['advice']} |"
        )
    return "\n".join(lines) + "\n"


def write_gap_csv(gap_results: list[dict[str, Any]], out_csv: str | Path) -> None:
    p = Path(out_csv)
    p.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "floor_id", "element_type", "element_id", "location", "orig_spec",
        "as_orig_mm2", "fy_orig_mpa", "cap_orig_kn", "as_calc_mm2", "fy_calc_mpa",
        "cap_calc_kn", "eta", "status", "deficit_kn", "extra_hrb400_mm2", "advice",
    ]
    with p.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for r in gap_results:
            w.writerow({k: r.get(k) for k in fields})


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="改造加固原图实配 vs 现行计算配筋缺口诊断与红/黄/绿热力图生成")
    parser.add_argument("--ir", required=True, help="结构语义 IR JSON 路径")
    parser.add_argument("--export-manifest", default=None, help="仅导出或同步导出既有实配钢筋承载力清单 JSON")
    parser.add_argument("--calc", default=None, help="现行计算配筋需求文件（CSV 或 JSON）")
    parser.add_argument("--fy-calc", type=float, default=DEFAULT_FY_CALC_MPA, help="计算配筋默认钢筋抗拉设计值 MPa（默认 360.0 HRB400）")
    parser.add_argument("--floor", default=None, help="可选：仅诊断指定 floor_id")
    parser.add_argument("--out-dxf", default=None, help="输出红/黄/绿配筋缺口热力图 DXF 路径")
    parser.add_argument("--out-md", default=None, help="输出 Markdown 加固优先级清单路径")
    parser.add_argument("--out-csv", default=None, help="输出 CSV 加固优先级清单路径")
    args = parser.parse_args()

    ir_data = json.loads(Path(args.ir).read_text(encoding="utf-8"))
    manifest = extract_rebar_manifest(ir_data)
    if args.export_manifest:
        export_rebar_manifest(ir_data, args.export_manifest)

    summary: dict[str, Any] = {
        "project_name": manifest["project_name"],
        "floors_in_manifest": len(manifest["floors"]),
    }
    if args.export_manifest:
        summary["manifest_path"] = args.export_manifest

    if args.calc:
        demands = load_calc_demands(args.calc, default_fy_calc=args.fy_calc)
        gaps = evaluate_capacity_gaps(manifest, demands, floor_filter=args.floor)
        summary["checked_count"] = len(gaps)
        summary["critical"] = sum(1 for r in gaps if r["status"] == "CRITICAL")
        summary["marginal"] = sum(1 for r in gaps if r["status"] == "MARGINAL")
        summary["safe"] = sum(1 for r in gaps if r["status"] == "SAFE")
        summary["unknown_orig"] = sum(1 for r in gaps if r["status"] == "UNKNOWN_ORIG")

        if args.out_dxf:
            dxf_info = render_gap_heatmap_dxf(ir_data, gaps, args.out_dxf, floor_filter=args.floor)
            summary.update(dxf_info)
        if args.out_md:
            md_p = Path(args.out_md)
            md_p.parent.mkdir(parents=True, exist_ok=True)
            md_p.write_text(render_gap_markdown(manifest["project_name"], gaps), encoding="utf-8")
            summary["out_md"] = str(md_p)
        if args.out_csv:
            write_gap_csv(gaps, args.out_csv)
            summary["out_csv"] = args.out_csv

    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
