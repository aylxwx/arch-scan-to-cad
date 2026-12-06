#!/usr/bin/env python3
"""
Universal Layer-2 Deterministic DXF Quality Auditor (Company 图层线形.dxf + TSSD / 22G101).

Designed so ANY Agent or LLM can verify generated structural DXF drawings with a single command:
    python scripts/audit_dxf.py <target.dxf> [--scale 100] [--ir <ir.json>] [--out <audit.json>]

Enforces 11 hard engineering gates with actionable Chinese fix hints:
 1. Global linetype scale ($LTSCALE == 10 * scale) & company linetypes (DOTE, DASHED, DASH)
 2. Zero SHX '?' mojibake characters across 100% of TEXT/MTEXT entities
 3. Uniform width_factor == 0.7 on 100% of TEXT entities
 4. Strict Column & Wall outline vs hatch layer separation (0 HATCH on COLU/COLU_TH/COLU_GZ/WALL)
 5. Beam geometry purity (LINE-only on BEAM/BEAM_CON/BEAM_SE/BEAM_SE_CON) & formwork linetype check
 6. Semantic text layer compliance (zero deprecated monolithic layers BEAM_TEXT/SLAB_TEXT/PUB_TEXT/PUB_DIM)
 7. Additional stirrups & hangers (BEAM_ADD): 100% thickened LWPOLYLINE (const_width >= 15mm) +
    optional IR-backed zero beam-width protrusion check
 8. Slab rebar boldness (SLAB_REIN_BOT/TOP const_width >= 45mm) & slab text 2D AABB overlap check
 9. Multi-sheet PUB_TBOX outer frame zero-overlap check
10. Slab openings (FLOOR_HOLE) closed boundary polyline check
11. Structural node details (DETL/REIN) boldness & layer integrity check (when present)
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections import Counter
from pathlib import Path

import ezdxf

BAD_SHX_RE = re.compile(r"[Φφ①②③④⑤⑥⑦⑧⑨⑩→←↔≈≤≥·γ]")
BAD_MULTIROW_RE = re.compile(r"(?:^|[\s;(+])\d+/\d+(?:/\d+)?%%13[0-3]\d+")
DEPRECATED_LAYERS = {"BEAM_TEXT", "SLAB_TEXT", "PUB_TEXT", "PUB_DIM", "WALL_OPEN", "SLAB_EDGE", "SLAB_HATCH", "FND_STRIP", "FND_ISO", "FND_PILE", "FND_BEAM", "FND_TEXT"}
OUTLINE_ONLY_LAYERS = {"COLU", "COLU_TH", "COLU_GZ", "WALL"}
BYLAYER_HATCH_LAYERS = {"COLU_HATCH", "COLU_TH_HATCH", "WALL_HATCH", "FLOOR_HATCH", "FLOOR_HOLE_HATCH", "DETL_HATCH", "REIN"}
BEAM_GEOM_LAYERS = {"BEAM", "BEAM_CON", "BEAM_SE", "BEAM_SE_CON"}
SLAB_TEXT_LAYERS = {"SLAB_BOT_TEXT", "SLAB_TOP_TEXT", "SLAB_TOP_LEN", "SLAB_TAG", "FLOOR_TEXT"}


def _visual_units(text: str) -> float:
    cleaned = re.sub(r"%%13[0-9]", "Φ", str(text))
    u = sum(1.0 if ord(c) > 127 else 0.65 for c in cleaned)
    return u * 0.74


def _text_box(ent) -> tuple[float, float, float, float]:
    ins = ent.dxf.insert
    h = float(ent.dxf.height)
    wf = float(ent.dxf.get("width", 0.7))
    rot = float(ent.dxf.get("rotation", 0.0)) % 360.0
    tw = _visual_units(ent.dxf.text) * h * (wf / 0.7)
    x, y = float(ins.x), float(ins.y)
    if abs(rot - 90.0) < 5.0:
        return (x - h, y, x, y + tw)
    return (x, y, x + tw, y + h)


def _check_text_overlaps(boxes: list[tuple[float, float, float, float, str, str]]) -> list[dict]:
    """Spatial-hashed O(N) 2D AABB text overlap detector."""
    cell = 2000.0
    grid: dict[tuple[int, int], list[int]] = {}
    for idx, (x0, y0, x1, y1, _, _) in enumerate(boxes):
        for ix in range(int(math.floor(x0 / cell)), int(math.floor(x1 / cell)) + 1):
            for iy in range(int(math.floor(y0 / cell)), int(math.floor(y1 / cell)) + 1):
                grid.setdefault((ix, iy), []).append(idx)
    seen: set[tuple[int, int]] = set()
    overlaps: list[dict] = []
    for ids in grid.values():
        n = len(ids)
        for i in range(n):
            a = ids[i]
            ax0, ay0, ax1, ay1, atxt, alyr = boxes[a]
            for j in range(i + 1, n):
                b = ids[j]
                pair = (a, b) if a < b else (b, a)
                if pair in seen:
                    continue
                seen.add(pair)
                bx0, by0, bx1, by1, btxt, blyr = boxes[b]
                ox = min(ax1, bx1) - max(ax0, bx0)
                oy = min(ay1, by1) - max(ay0, by0)
                if ox > 12.0 and oy > 12.0:
                    overlaps.append({
                        "a": f"{alyr}:{atxt}",
                        "b": f"{blyr}:{btxt}",
                        "overlap_mm2": round(ox * oy, 1),
                    })
    return overlaps


def audit_dxf(dxf_path: Path, scale: float = 100.0, allow_fixed_overlap: bool = False, ir_path: Path | None = None) -> dict:
    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()

    failures: list[dict] = []
    warnings: list[dict] = []
    metrics: dict = {}

    def fail(code: str, msg: str, fix: str) -> None:
        failures.append({"code": code, "message": msg, "fix_hint": fix})

    def warn(code: str, msg: str) -> None:
        warnings.append({"code": code, "message": msg})

    # 1. LTSCALE & Company Linetypes
    ltscale = float(doc.header.get("$LTSCALE", 0.0))
    exp_lt = 10.0 * scale
    metrics["ltscale"] = ltscale
    if abs(ltscale - exp_lt) > 1e-2:
        fail("BAD_LTSCALE", f"$LTSCALE={ltscale} != 预期 {exp_lt} (10*scale)", "在 create_base_doc 中设置 $LTSCALE = 10.0 * scale，并加载公司标准 DOTE/DASHED/DASH 线型。")
    for lt_req in ("DOTE", "DASHED", "DASH"):
        if lt_req not in doc.linetypes:
            fail("MISSING_LINETYPE", f"缺少公司标准线型 {lt_req}", "在 create_base_doc 中注册 COMPANY_LINETYPES (DOTE/DASHED/DASH)。")

    # 2. Scan all entities
    layer_counts: Counter = Counter()
    bad_shx: list[str] = []
    bad_multirow: list[str] = []
    bad_align = 0
    bad_width = 0
    total_texts = 0
    outline_hatches: list[str] = []
    non_bylayer_hatches: list[str] = []
    beam_non_lines = 0
    beam_add_thin = 0
    beam_add_total = 0
    slab_rebar_thin = 0
    slab_rebar_total = 0
    rein_thin = 0
    rein_total = 0
    unclosed_openings = 0
    opening_closed_cnt = 0
    slab_text_boxes: list[tuple[float, float, float, float, str, str]] = []
    outer_frames: list[tuple[float, float, float, float]] = []

    for ent in msp:
        etype = ent.dxftype()
        lyr = ent.dxf.layer
        layer_counts[lyr] += 1

        if etype == "TEXT":
            total_texts += 1
            txt = str(ent.dxf.text)
            if BAD_SHX_RE.search(txt):
                if len(bad_shx) < 10:
                    bad_shx.append(f"{lyr}:{txt[:40]}")
            if BAD_MULTIROW_RE.search(txt):
                if len(bad_multirow) < 10:
                    bad_multirow.append(f"{lyr}:{txt[:40]}")
            if int(ent.dxf.get("halign", 0)) != 0 or int(ent.dxf.get("valign", 0)) != 0:
                bad_align += 1
            wf = float(ent.dxf.get("width", 1.0))
            if abs(wf - 0.7) > 0.02:
                bad_width += 1
            if lyr in SLAB_TEXT_LAYERS:
                slab_text_boxes.append((*_text_box(ent), txt, lyr))
        elif etype == "MTEXT":
            total_texts += 1
            txt = str(ent.text)
            if BAD_SHX_RE.search(txt):
                if len(bad_shx) < 10:
                    bad_shx.append(f"{lyr}:{txt[:40]}")

        if etype == "HATCH":
            if lyr in OUTLINE_ONLY_LAYERS:
                outline_hatches.append(lyr)
            if lyr in BYLAYER_HATCH_LAYERS and int(ent.dxf.get("color", 256)) != 256:
                non_bylayer_hatches.append(f"{lyr}:ACI{ent.dxf.get('color')}")

        if lyr in BEAM_GEOM_LAYERS and etype != "LINE":
            beam_non_lines += 1

        if lyr == "BEAM_ADD":
            beam_add_total += 1
            if etype != "LWPOLYLINE" or float(ent.dxf.get("const_width", 0.0)) < 15.0:
                beam_add_thin += 1

        if lyr in ("SLAB_REIN_BOT", "SLAB_REIN_TOP"):
            slab_rebar_total += 1
            if etype != "LWPOLYLINE" or float(ent.dxf.get("const_width", 0.0)) < 45.0:
                slab_rebar_thin += 1

        if lyr == "REIN" and etype == "LWPOLYLINE":
            rein_total += 1
            if float(ent.dxf.get("const_width", 0.0)) < 15.0:
                rein_thin += 1

        if lyr == "FLOOR_HOLE" and etype == "LWPOLYLINE":
            pts = list(ent.get_points("xy"))
            if len(pts) >= 4:
                if ent.closed:
                    opening_closed_cnt += 1
                else:
                    unclosed_openings += 1

        if lyr == "PUB_TBOX" and etype == "LWPOLYLINE" and ent.closed:
            pts = list(ent.get_points("xy"))
            if len(pts) == 4:
                xs = [p[0] for p in pts]
                ys = [p[1] for p in pts]
                bw, bh = max(xs) - min(xs), max(ys) - min(ys)
                if bw > 35000.0 and bh > 35000.0:
                    outer_frames.append((min(xs), min(ys), max(xs), max(ys)))

    metrics["total_texts"] = total_texts
    metrics["active_layers"] = len(layer_counts)
    metrics["beam_add_total"] = beam_add_total
    metrics["slab_rebar_total"] = slab_rebar_total
    metrics["opening_closed_cnt"] = opening_closed_cnt

    # Gate 2: SHX mojibake
    if bad_shx:
        fail("SHX_MOJIBAKE", f"检出含 AutoCAD SHX '?' 风险字符的文字: {bad_shx}", "检查文字并改用 %%130/%%131/%%132 或经 sanitize_shx_text() 清洗。")

    # Gate 3: Width factor 0.7
    if bad_width > 0:
        fail("BAD_TEXT_WIDTH", f"共有 {bad_width}/{total_texts} 处 TEXT 的宽度因子 != 0.7", "统一通过 add_text() 写入 width=0.7。")

    # Gate 4: Column/Wall outline vs hatch separation
    if outline_hatches:
        fail("HATCH_ON_OUTLINE_LAYER", f"柱/墙轮廓层混入 {len(outline_hatches)} 个 HATCH ({Counter(outline_hatches)})", "使用 hatch_layer='COLU_HATCH'/'COLU_TH_HATCH'/'WALL_HATCH' 彻底分离填充图层。")

    # Gate 5: Beam geometry purity & layer linetypes
    if beam_non_lines > 0:
        fail("BEAM_NON_LINE", f"梁模板层存在 {beam_non_lines} 个非 LINE 实体", "梁模板边线必须经布尔求并后输出纯净原生 LINE 实体。")
    for lyr_dash in ("BEAM", "BEAM_SE"):
        if lyr_dash in doc.layers and doc.layers.get(lyr_dash).dxf.linetype.upper() != "DASHED":
            fail("BEAM_LAYER_NOT_DASHED", f"一般位置梁层 {lyr_dash} 线型不是 DASHED", "将 BEAM / BEAM_SE 图层线型设为 DASHED。")
    for lyr_sol in ("BEAM_CON", "BEAM_SE_CON"):
        if lyr_sol in doc.layers and doc.layers.get(lyr_sol).dxf.linetype.upper() != "CONTINUOUS":
            fail("BEAM_EDGE_NOT_SOLID", f"边梁/洞口边梁层 {lyr_sol} 线型不是 Continuous", "将 BEAM_CON / BEAM_SE_CON 图层线型设为 Continuous。")

    # Gate 6: Deprecated monolithic layers
    used_deprecated = sorted(DEPRECATED_LAYERS & set(layer_counts.keys()))
    if used_deprecated:
        fail("DEPRECATED_MONOLITHIC_LAYER", f"使用了已淘汰的合并旧图层: {used_deprecated}", "全面迁移至公司标准与语义分离图层（BEAM_CONC_TEXT/BEAM_INSITU_TEXT/SLAB_BOT_TEXT/SLAB_TOP_TEXT/SLAB_TOP_LEN/FLOOR_TEXT/TEXT/TITL/CGB 等）。")

    # Gate 7: Thickened BEAM_ADD
    if beam_add_thin > 0:
        fail("BEAM_ADD_NOT_BOLD", f"BEAM_ADD 层有 {beam_add_thin}/{beam_add_total} 个未加粗或非 PL 实体", "附加箍筋与吊筋必须以加粗 LWPOLYLINE (const_width=30~35mm) 绘制在梁宽以内。")

    # Gate 8: Slab rebar boldness + slab text overlap
    if slab_rebar_thin > 0:
        fail("SLAB_REBAR_NOT_BOLD", f"楼板钢筋层有 {slab_rebar_thin}/{slab_rebar_total} 个非 50mm 加粗 PL", "SLAB_REIN_BOT / SLAB_REIN_TOP 必须采用 const_width=50mm 的 LWPOLYLINE。")
    ov_list = _check_text_overlaps(slab_text_boxes)
    metrics["slab_text_overlaps"] = len(ov_list)
    if ov_list:
        if allow_fixed_overlap:
            warn("SLAB_TEXT_OVERLAP_FIXED_MODE", f"固定字号模式下检出 {len(ov_list)} 处板筋文字轻度重叠（示例: {ov_list[:3]}）")
        else:
            fail("SLAB_TEXT_OVERLAP", f"楼板配筋文字存在 {len(ov_list)} 处重叠（示例: {ov_list[:3]}）", "启用 PlacementManager 避让或切换自适应文字大小模式。")

    # Gate 9: Outer sheet frame zero-overlap (ignore inner 800mm margin border by deduplicating concentric frames)
    dedup_frames: list[tuple[float, float, float, float]] = []
    for fr in sorted(outer_frames, key=lambda b: (b[2] - b[0]) * (b[3] - b[1]), reverse=True):
        is_inner = any(
            abs(fr[0] - of[0] - 800.0) < 50.0 and abs(fr[1] - of[1] - 800.0) < 50.0
            for of in dedup_frames
        )
        if not is_inner:
            dedup_frames.append(fr)
    frame_ov = 0
    for i in range(len(dedup_frames)):
        a = dedup_frames[i]
        for j in range(i + 1, len(dedup_frames)):
            b = dedup_frames[j]
            if min(a[2], b[2]) - max(a[0], b[0]) > 10.0 and min(a[3], b[3]) - max(a[1], b[1]) > 10.0:
                frame_ov += 1
    metrics["sheet_frames"] = len(dedup_frames)
    metrics["sheet_frame_overlaps"] = frame_ov
    if frame_ov > 0:
        fail("SHEET_FRAME_OVERLAP", f"总图存在 {frame_ov} 对图框相互重叠！", "确保 render_dxf.py 按行动态累计最大图高并保留 >=15000mm 图间距。")

    # Gate 10: Slab openings closed boundary
    if unclosed_openings > 0:
        fail("OPENING_NOT_CLOSED", f"FLOOR_HOLE 层存在 {unclosed_openings} 处未闭合洞口轮廓多段线", "全房间开洞/井道/扶梯洞口外框必须为 close=True 的闭合 LWPOLYLINE。")

    # Gate 11: Detail sheet REIN boldness
    if rein_thin > 0:
        fail("DETAIL_REIN_NOT_BOLD", f"大样 REIN 层有 {rein_thin}/{rein_total} 条钢筋线未加粗", "大样钢筋线须设置 const_width >= 0.35*scale。")

    # Gate 12: Pure (halign=0, valign=0) AutoCAD SHX baseline placement safety
    if bad_align > 0:
        fail("BAD_TEXT_ALIGN", f"共有 {bad_align}/{total_texts} 处 TEXT 未采用纯 (halign=0, valign=0) 左下基线定位", "全部文字必须经 add_text() 换算为纯 LEFT (0,0) 基线，防止 AutoCAD SHX 排版移位。")

    # Gate 13: Zero malformed multi-row beam rebar (e.g. 6/6/4%%13225 instead of 16%%13225 6/6/4)
    if bad_multirow:
        fail("BAD_MULTIROW_REBAR", f"检出梁多排钢筋斜杠前置错误写法: {bad_multirow}", "按 22G101-1 §4.2.4 规范改写为 '总根数+钢筋符+直径 排1/排2(/排3)' 如 '16%%13225 6/6/4'。")

    # Gate 14: 100% BYLAYER (color=256) on all hatch layers (prevents ezdxf white default color=7!)
    if non_bylayer_hatches:
        fail("HATCH_NOT_BYLAYER", f"共有 {len(non_bylayer_hatches)} 个 HATCH 未设 color=256 (BYLAYER): {non_bylayer_hatches[:5]}", "调用 set_solid_fill(color=256) 与 set_pattern_fill(..., color=256) 遵循图层色。")

    # Gate 15: Optional IR-backed BEAM_ADD zero beam-width protrusion check (on single-sheet DXFs)
    if ir_path is not None and ir_path.exists() and beam_add_total > 0 and len(dedup_frames) == 1:
        ir_data = json.loads(ir_path.read_text(encoding="utf-8"))
        beams_all = []
        for fl in ir_data.get("floors", []):
            grid = fl.get("grid", {})
            xm = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("x_axes", [])}
            ym = {str(a["label"]): float(a["coord_mm"]) for a in grid.get("y_axes", [])}
            for bm in fl.get("beams", []):
                if bm.get("separate_subplan") or not bm.get("axis_line"):
                    continue
                al = bm["axis_line"]
                b_mm = float((bm.get("centralized") or {}).get("b_mm", 300.0))
                off = float(al.get("offset_mm", 0.0))
                es, ee = float(al.get("extend_start_mm", 0.0)), float(al.get("extend_end_mm", 0.0))
                if al.get("type") == "horizontal" and str(al.get("axis")) in ym and str(al.get("from")) in xm and str(al.get("to")) in xm:
                    y0 = ym[str(al["axis"])] + off
                    x0, x1 = sorted([xm[str(al["from"])] - es, xm[str(al["to"])] + ee])
                    beams_all.append(("H", x0, x1, y0, b_mm))
                elif al.get("type") == "vertical" and str(al.get("axis")) in xm and str(al.get("from")) in ym and str(al.get("to")) in ym:
                    x0 = xm[str(al["axis"])] + off
                    y0, y1 = sorted([ym[str(al["from"])] - es, ym[str(al["to"])] + ee])
                    beams_all.append(("V", y0, y1, x0, b_mm))
        prot_cnt = 0
        for ent in msp.query("LWPOLYLINE"):
            if ent.dxf.layer != "BEAM_ADD":
                continue
            pts = list(ent.get_points("xy"))
            if not pts:
                continue
            cw = float(ent.dxf.get("const_width", 0.0))
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            mx, my = 0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys))
            ok = False
            for ori, a0, a1, c0, b_mm in beams_all:
                half = b_mm * 0.5 + 1.0
                if ori == "H" and a0 - 400 <= mx <= a1 + 400 and abs(my - c0) <= half:
                    if (min(ys) - cw * 0.5) >= (c0 - half) and (max(ys) + cw * 0.5) <= (c0 + half):
                        ok = True
                        break
                elif ori == "V" and a0 - 400 <= my <= a1 + 400 and abs(mx - c0) <= half:
                    if (min(xs) - cw * 0.5) >= (c0 - half) and (max(xs) + cw * 0.5) <= (c0 + half):
                        ok = True
                        break
            if not ok:
                prot_cnt += 1
        metrics["beam_add_protrusions"] = prot_cnt
        if prot_cnt > 0:
            fail("BEAM_ADD_PROTRUDES", f"检出 {prot_cnt}/{beam_add_total} 处附加箍筋或吊筋超出梁宽！", "收紧 tick_half <= 0.5*b_mm - 35 与吊筋 hh <= 0.5*b_mm - 40。")

    metrics["layer_summary"] = dict(sorted(layer_counts.items()))
    passed = len(failures) == 0
    return {
        "file": str(dxf_path),
        "passed": passed,
        "summary": {
            "failures": len(failures),
            "warnings": len(warnings),
            "sheets": len(dedup_frames),
            "total_texts": total_texts,
            "slab_text_overlaps": len(ov_list),
        },
        "failures": failures,
        "warnings": warnings,
        "metrics": metrics,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Universal Layer-2 DXF Quality Auditor (Company/TSSD/22G101)")
    parser.add_argument("dxf_file", help="Target DXF file to audit")
    parser.add_argument("--scale", type=float, default=100.0, help="Drawing scale factor (default 100)")
    parser.add_argument("--allow-fixed-overlap", action="store_true", help="Downgrade slab text overlap to warning when user chose large fixed font size")
    parser.add_argument("--ir", help="Optional IR JSON path to enable single-sheet BEAM_ADD beam-width protrusion verification")
    parser.add_argument("--out", help="Optional JSON audit report output path")
    args = parser.parse_args()

    result = audit_dxf(
        Path(args.dxf_file),
        scale=args.scale,
        allow_fixed_overlap=args.allow_fixed_overlap,
        ir_path=Path(args.ir) if args.ir else None,
    )
    txt = json.dumps(result, ensure_ascii=False, indent=2)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(txt, encoding="utf-8")
    print(txt)
    sys.exit(0 if result["passed"] else 2)


if __name__ == "__main__":
    main()
