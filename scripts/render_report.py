#!/usr/bin/env python3
"""
P1.5 Self-contained HTML + Markdown Engineering Audit Report Generator.

Supports full Arch+Struct bundles, Struct-only sets, and partial/missing-notes IRs:
1. Original design summary & material faithfulness table (graceful fallback when notes missing)
2. Historical vs current mandatory code comparison (A/B/C retrofit class aware)
3. Arch-vs-Struct OR Struct-Internal conflict audit with embedded side-by-side Base64 crops
   and interactive designer decision radio buttons
4. Low-confidence review items & missing-sheet audit summary
"""

from __future__ import annotations

import argparse
import base64
import html
import json
import re
from pathlib import Path


def _md_cell(val) -> str:
    """Escape pipe characters and newlines for safe GitHub-Flavored Markdown table cells."""
    if val is None:
        return ""
    return str(val).replace("|", "\\|").replace("\r\n", "<br>").replace("\n", "<br>")


def _fmt_rebar_cn(spec: str | None) -> str:
    if not spec:
        return "-"
    s = str(spec)
    s = re.sub(
        r"(?<![\d@/-])(\d+(?:/\d+){1,3})(HPB235|HRB335|HPB300|HRB400E?|HRB500|CRB_OLD)-(\d+)(?![@\d])",
        lambda m: f"{sum(int(x) for x in m.group(1).split('/'))}{m.group(2)}-{m.group(3)} {m.group(1)}",
        s,
    )
    for g, sym in (("HPB235-", "Φ"), ("HPB300-", "Φ"), ("HRB335-", "ΦⅡ"), ("HRB400E-", "ΦⅢ"), ("HRB400-", "ΦⅢ"), ("HRB500-", "ΦⅣ"), ("CRB_OLD-", "Φb"), ("UNKNOWN-", "?[待核]")):
        s = s.replace(g, sym)
    return s


def _safe_fmt_elev(val) -> str:
    if val is None or val == "":
        return "-"
    try:
        fv = float(val)
        return "±0.000" if abs(fv) < 1e-4 else f"{fv:.3f}"
    except (TypeError, ValueError):
        return str(val)


def _safe_fmt_h(val) -> str:
    if val is None or val == "" or val == "-":
        return "-"
    try:
        return f"{float(val):.3f}"
    except (TypeError, ValueError):
        return str(val)


def _safe_sort_stories_desc(stories: list[dict]) -> list[dict]:
    parsed = []
    for s in stories:
        v = s.get("struct_elev_m", s.get("elev_m"))
        try:
            parsed.append(float(v) if v not in (None, "") else None)
        except (TypeError, ValueError):
            parsed.append(None)
    if all(p is not None for p in parsed):
        return [s for _, s in sorted(zip(parsed, stories), key=lambda pair: pair[0], reverse=True)]
    return list(reversed(stories))


def _orig_tag_sort_key(tag: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", str(tag))
    return (int(m.group(1)) if m else 999999, str(tag))


def _collect_orig_slab_rebar_tables(ir: dict) -> list[dict]:
    """Collect per-floor original numbered slab negative-bar & slab-panel rebar tables sorted by original tag."""
    out = []
    for fl in ir.get("floors", []):
        neg_map: dict[str, tuple[str, str, str]] = {}
        panel_map: dict[str, tuple[str, str, str]] = {}
        for sl in fl.get("slabs", []):
            if sl.get("kind", "cast_in_place") != "cast_in_place":
                continue
            raw_tag = str(sl.get("tag_name", "") or "").strip()
            if raw_tag and re.fullmatch(r"\(?\d+[A-Za-z']?\)?", raw_tag):
                br = sl.get("bottom_rebar") or {}
                bx = _fmt_rebar_cn(sl.get("bottom_x") or br.get("x"))
                by = _fmt_rebar_cn(sl.get("bottom_y") or br.get("y"))
                th_s = f"h={int(sl['thickness_mm'])}" if sl.get("thickness_mm") else "-"
                if sl.get("elevation_offset_m") is not None and abs(float(sl["elevation_offset_m"])) > 1e-4:
                    th_s += f" ({float(sl['elevation_offset_m']):+.3f})"
                panel_map.setdefault(raw_tag, (th_s, bx, by))
            for nb in sl.get("negative_bars", []):
                ot = str(nb.get("orig_tag", "") or "").strip()
                if not ot:
                    continue
                sp = _fmt_rebar_cn(nb.get("spec"))
                sc = "边支座" if nb.get("support_type") == "exterior" else "内支座"
                l_raw = nb.get("left_mm") if nb.get("left_mm") is not None else nb.get("len_mm")
                r_raw = nb.get("right_mm") if nb.get("right_mm") is not None else nb.get("len_mm")
                l_mm = int(round(float(l_raw))) if l_raw is not None else 0
                r_mm = int(round(float(r_raw))) if r_raw is not None else 0
                ls = f"{max(l_mm, r_mm)}" if sc == "边支座" else f"{l_mm}/{r_mm}"
                neg_map.setdefault(ot, (sp, sc, ls))
        if neg_map or panel_map:
            out.append({
                "floor_id": fl.get("floor_id", ""),
                "name": fl.get("name", fl.get("floor_id", "")),
                "sheet_no": fl.get("slab_sheet_no", ""),
                "neg_rows": [(k, *neg_map[k]) for k in sorted(neg_map.keys(), key=_orig_tag_sort_key)],
                "panel_rows": [(k, *panel_map[k]) for k in sorted(panel_map.keys(), key=_orig_tag_sort_key)],
            })
    return out


def img_to_data_uri(path_str: str | None, base_dir: Path) -> str:
    if not path_str:
        return ""
    raw_p = Path(path_str)
    p = raw_p
    if not p.is_absolute():
        cand = base_dir / raw_p
        p = cand if cand.exists() else raw_p
    if not p.exists():
        import sys
        print(f"[report-warn] 证据截图路径不存在，已跳过: {path_str}", file=sys.stderr)
        return ""
    ext = p.suffix.lower()
    mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/jpeg")
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def risk_badge(risk: str) -> tuple[str, str]:
    r = (risk or "medium").lower()
    if r == "high":
        return ("高风险", "#dc2626")
    if r == "low":
        return ("低风险", "#2563eb")
    return ("中风险", "#d97706")


def _detect_has_arch(meta: dict) -> bool:
    if "has_arch_drawings" in meta:
        return bool(meta["has_arch_drawings"])
    mode = str(meta.get("input_mode", "full")).lower()
    return mode not in {"struct_only", "partial", "struct_partial"}


def _format_scale_summary(meta: dict) -> str:
    parts = []
    if meta.get("stories_above_ground") is not None:
        parts.append(f"{meta['stories_above_ground']} 层")
    if meta.get("building_area_m2") is not None:
        parts.append(f"建筑面积 {meta['building_area_m2']} m²")
    if meta.get("building_height_m") is not None:
        parts.append(f"总高度 {meta['building_height_m']} m")
    return "，".join(parts) if parts else "未注明（缺总说明/残缺图纸，待补）"


def _format_seismic_summary(meta: dict) -> str:
    s = meta.get("seismic") or {}
    if not s:
        return "未见总说明抗震参数（残缺图纸，待核实补充）"
    parts = []
    if s.get("intensity") is not None:
        pga = f"{s['pga_g']}g" if s.get("pga_g") is not None else ""
        grp = f"第{s['seismic_group']}组" if s.get("seismic_group") else ""
        extra = "，".join(x for x in (pga, grp) if x)
        parts.append(f"基本设防烈度 {s['intensity']} 度" + (f"（{extra}）" if extra else ""))
    if s.get("importance_class_cn"):
        meas = f"（按 {s['seismic_measures_intensity']} 度采取抗震措施）" if s.get("seismic_measures_intensity") is not None else ""
        parts.append(f"设防类别 {s['importance_class_cn']}{meas}")
    if s.get("site_class"):
        parts.append(f"{s['site_class']} 类场地")
    if s.get("frame_seismic_grade"):
        parts.append(f"框架抗震等级 {s['frame_seismic_grade']} 级")
    return "，".join(parts) if parts else "未见完整抗震参数（待补）"


def render_markdown(ir: dict) -> str:
    meta = ir.get("project_meta", {})
    mat = ir.get("materials", {})
    has_arch = _detect_has_arch(meta)
    proj_name = meta.get("project_name", "未命名工程")
    report_title = (
        f"{proj_name} — 原设计梳理、规范演进与建结差异比对报告"
        if has_arch
        else f"{proj_name} — 原设计梳理、规范演进与结构图内矛盾审计报告"
    )
    diff_sec_title = (
        "## 三、全楼建筑 vs 结构及图面自身矛盾比对清单"
        if has_arch
        else "## 三、结构图内自相矛盾与疑点核查清单"
    )
    lbl_a, lbl_b = ("建筑图表现", "结构图表现") if has_arch else ("图面依据 A", "图面依据 B")
    decision_md = (
        "`[ ] 以建为准`  `[ ] 以结为准`  `[ ] 现场实测核实`"
        if has_arch
        else "`[ ] 按平面为准`  `[ ] 按详图/表为准`  `[ ] 现场实测核实`"
    )

    rcls = str(meta.get("proposed_retrofit_class") or "C").strip().upper()
    cls_desc = meta.get(
        "retrofit_class_short",
        f"{rcls}类 / {'40年 · GB 50023 B类鉴定' if rcls == 'B' else ('30年 · GB 50023 A类鉴定' if rcls == 'A' else '50年 · 现行全文强制通用规范')}",
    )
    orig_yr = meta.get("design_code_era") or meta.get("design_date") or "原设计/待核实"
    meta_info_parts = [
        x
        for x in (
            meta.get("design_institute"),
            meta.get("design_date"),
            f"工程号 `{meta['project_code']}`" if meta.get("project_code") else "",
        )
        if x
    ]

    has_legacy_conc_md = any(
        ("#" in str(c.get("original_grade", "")) or "号" in str(c.get("original_grade", "")))
        for c in mat.get("concrete", [])
    )
    lines = [
        f"# {report_title}",
        "",
        f"> **鉴定对标分类**：{rcls} 类建筑（{meta.get('retrofit_basis_note', cls_desc)}）",
        f"> **原设计信息**：{' · '.join(meta_info_parts) if meta_info_parts else '未见完整图签/总说明（残缺图纸）'}",
        "> **【工程保真与安全警示】**本报告及配套 CAD 图纸严格忠实于原设计材料与配筋：历史旧牌号（如 `HPB235` / `HRB335` / `200#` / `300#` 等）严禁误按现行等级直接复核承载力；缺失总说明或存疑项须结合现场检测推定强度核实。",
    ]
    if has_legacy_conc_md:
        lines.append(
            "> **【1989 年前旧标号换算硬警示】**本工程含早期旧标号：`200# ≈ C18`（严禁误作 C20）、`300# ≈ C28`（严禁误作 C30）；旧荷载换算 `1t ≈ 9.8kN`、`100kg/m² ≈ 0.98kN/m²`。"
        )
    lines += [
        "",
        "## 一、原设计结构概况与材料保真汇总",
        f"- **建筑规模**：{_format_scale_summary(meta)}",
        f"- **结构体系**：{meta.get('structural_system_cn') or meta.get('structural_system') or '未注明（待核实）'}",
        f"- **抗震参数**：{_format_seismic_summary(meta)}",
        "",
        "### 原设计材料（严禁擅自按新牌号升级）",
        "| 类别 | 部位 / 符号 | 原设计标注 | 现行等效/警示说明 |",
        "| :--- | :--- | :--- | :--- |",
    ]

    mat_row_count = 0
    for c in mat.get("concrete", []):
        mat_row_count += 1
        lines.append(
            f"| 混凝土 | {_md_cell(c.get('scope', '未注明'))} | `{_md_cell(c.get('original_grade', '?'))}` | 等效 `{_md_cell(c.get('equiv_current', '待核实'))}` {_md_cell(c.get('notes', ''))} |"
        )
    for r in mat.get("rebar", []):
        mat_row_count += 1
        fy_txt = f" ($f_y={r['fy_mpa']}$ MPa)" if r.get("fy_mpa") else ""
        warn_txt = (
            "未见总说明，待核实原牌号"
            if r.get("original_grade") == "UNKNOWN"
            else ("已废止/淘汰，严禁误按新牌号复核" if r.get("deprecated") else "现行可用")
        )
        lines.append(
            f"| 钢筋 | 符号 `{_md_cell(r.get('symbol_in_orig', '?'))}` (`{_md_cell(r.get('tssd_code', ''))}`) | **`{_md_cell(r.get('original_grade', 'UNKNOWN'))}`**{fy_txt} | {warn_txt} |"
        )
    for m in mat.get("masonry", []):
        mat_row_count += 1
        th_txt = f" ({m['thickness_mm']}mm)" if m.get("thickness_mm") else ""
        lines.append(
            f"| 砌体 | {_md_cell(m.get('scope', '承重墙'))} | `{_md_cell(m.get('brick', '?'))}` + `{_md_cell(m.get('mortar', '?'))}`{th_txt} | 保留原设计，加固前须现场检测实测强度 |"
        )
    if mat_row_count == 0:
        lines.append("| 待补 | 原设计总说明缺失 | `[缺总说明·待补]` | 请补充原总说明或通过现场检测推定材料强度 |")

    story_tbl = ir.get("story_table")
    if story_tbl and story_tbl.get("stories"):
        st_rows = _safe_sort_stories_desc(list(story_tbl["stories"]))
        lines += [
            "",
            f"### {story_tbl.get('title', '结构层高及混凝土强度等级表')}",
            "| 层号 | 建筑标高 (m) | 结构标高 H (m) | 层高 (m) | 墙砼等级 | 柱砼等级 | 梁、板砼等级 | 降板及备注 |",
            "| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
        for st in st_rows:
            ae_s = _safe_fmt_elev(st.get("arch_elev_m"))
            se_s = _safe_fmt_elev(st.get("struct_elev_m", st.get("elev_m")))
            sh_s = _safe_fmt_h(st.get("story_height_m"))
            lines.append(
                f"| **{_md_cell(st.get('story', ''))}** | `{_md_cell(ae_s)}` | **`{_md_cell(se_s)}`** | `{_md_cell(sh_s)}` | `{_md_cell(st.get('wall_concrete', '-') or '-')}` | `{_md_cell(st.get('column_concrete', '-') or '-')}` | `{_md_cell(st.get('beam_slab_concrete', '-') or '-')}` | {_md_cell(st.get('drop_note', '-') or '-')} |"
            )
        for fn in story_tbl.get("footnotes") or []:
            lines.append(f"- {fn}")

    lines += ["", f"## 二、新旧规范演进对比（按 {cls_desc}）"]
    code_items = ir.get("code_comparisons", [])
    if code_items:
        lines += [
            f"| 核查项 | 原设计取值（{orig_yr}） | 现行鉴定与规范要求（{cls_desc}） | 风险等级 | 加固改造重点提示 |",
            "| :--- | :--- | :--- | :---: | :--- |",
        ]
        for item in code_items:
            lbl, _ = risk_badge(item.get("risk", "medium"))
            lines.append(
                f"| **{_md_cell(item.get('topic', ''))}** | {_md_cell(item.get('original', ''))} | {_md_cell(item.get('current', ''))} | {lbl} | {_md_cell(item.get('advice', ''))} |"
            )
    else:
        lines.append("- 本次交付未录入规范演进对比项（如属缺总说明残缺图或纯现状转绘模式，待补齐设计年代与参数后可追加）。")

    lines += ["", diff_sec_title]
    diffs = ir.get("arch_struct_diffs", [])
    if diffs:
        for d in diffs:
            lbl, _ = risk_badge(d.get("risk", "medium"))
            det_a = d.get("arch_detail") or d.get("evidence_a") or ""
            det_b = d.get("struct_detail") or d.get("evidence_b") or ""
            lines += [
                f"### [{d.get('code', 'DIFF')}] {d.get('summary', '')}（{lbl} · {d.get('location_grid', '全局')}）",
                f"- **差异类别**：{d.get('category', '图面核查')}",
                f"- **{lbl_a}**：{det_a}",
                f"- **{lbl_b}**：{det_b}",
                f"- **工程建议**：{d.get('recommendation', '')}",
                f"- **设计师裁决**：{decision_md}",
                "",
            ]
    else:
        lines.append("- 现有图纸范围内暂未检出明显图面矛盾项（未提供建筑图时已自动跳过建结比对）。")
        lines.append("")

    lines += ["## 四、图面存疑与校核层（`CHECK_REVIEW`）清单"]
    reviews = ir.get("review_items", [])
    if reviews:
        for r in reviews:
            lines.append(
                f"- **[{r.get('code', 'REV')}]** ({r.get('location_grid', '全局')}) {r.get('issue', '')} — 处理状态：{r.get('resolved_value') or '待核实（已入 CHECK_REVIEW 云线层）'}"
            )
    else:
        lines.append("- 当前无未决存疑项。")

    if ir.get("missing_sheet_refs"):
        lines += [
            "",
            "## 五、跨页缺图索引审计总表（零编造显性化）",
            "| 缺失图号 | 索引来源页 | 涉及构件/内容 | 对转绘与鉴定复核的影响 |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for mref in ir["missing_sheet_refs"]:
            lines.append(
                f"| **`{_md_cell(mref.get('expected_sheet', ''))}`** | {_md_cell(mref.get('found_on', ''))} | `{_md_cell(mref.get('ref_label', ''))}` | {_md_cell(mref.get('impact', ''))} |"
            )

    slab_tbls = _collect_orig_slab_rebar_tables(ir)
    if slab_tbls:
        lines += [
            "",
            "## 六、原图楼板钢筋编号配筋校对对照表（与原图编号一一对应）",
            "> 说明：CAD 板配筋平面图已按现行 22G101 平法直接注写实配钢筋规格与伸出长度，图面不再标注原编号；下表按各层原图编号顺序完整列出对应配筋，便于逐号校对。",
        ]
        for st in slab_tbls:
            hdr = f"### {st['name']}" + (f"（{st['sheet_no']}）" if st["sheet_no"] else "")
            lines.append("")
            lines.append(hdr)
            if st["neg_rows"]:
                lines += [
                    "**1. 原图板支座负筋编号对照表**",
                    "| 原图编号 | 配筋规格（原牌号） | 支座类型 | 伸出长度 (mm) |",
                    "| :--- | :--- | :--- | :--- |",
                ]
                for k, sp, sc, ls in st["neg_rows"]:
                    lines.append(f"| `{k}` | `{sp}` | {sc} | {ls} |")
            if st["panel_rows"]:
                lines += [
                    "",
                    "**2. 原图楼板编号板厚及底筋对照表**",
                    "| 原图板号 | 板厚 / 标高高差 | X向板底筋 | Y向板底筋 |",
                    "| :--- | :--- | :--- | :--- |",
                ]
                for k, th_s, bx, by in st["panel_rows"]:
                    lines.append(f"| `{k}` | {th_s} | `{bx}` | `{by}` |")

    details_list = ir.get("details") or []
    if details_list:
        lines += [
            "",
            "## 七、结构节点大样转绘清单",
            "| 编号 | 详图名称 | 比例 | 主要配筋与标高标注摘要 |",
            "| :--- | :--- | :---: | :--- |",
        ]
        for idx_d, det in enumerate(details_list, 1):
            did = det.get("detail_id", f"D{idx_d}")
            ttl = det.get("title", "节点大样")
            sub = f"（{det['subtitle']}）" if det.get("subtitle") else ""
            sc_s = f"1:{int(float(det.get('scale', 20)))}"
            callouts = [_fmt_rebar_cn(rc.get("text")) for rc in det.get("rebar_callouts", []) if rc.get("text")]
            elevs = [str(el.get("text")) for el in det.get("elevations", []) if el.get("text")]
            summ = "；".join(callouts[:4] + ([f"标高:{'/'.join(elevs)}"] if elevs else [])) or "-"
            lines.append(f"| `{_md_cell(did)}` | {_md_cell(ttl + sub)} | `{_md_cell(sc_s)}` | {_md_cell(summ)} |")
    return "\n".join(lines) + "\n"


def render_html(ir: dict, base_dir: Path) -> str:
    meta = ir.get("project_meta", {})
    mat = ir.get("materials", {})
    esc = html.escape
    has_arch = _detect_has_arch(meta)
    proj_name = meta.get("project_name", "未命名工程")
    report_title = (
        f"{proj_name} — 原设计梳理、规范演进与建结差异比对报告"
        if has_arch
        else f"{proj_name} — 原设计梳理、规范演进与结构图内矛盾审计报告"
    )
    diff_sec_title = (
        "三、全楼建筑 vs 结构及图面自身矛盾清单（含并排原图证据截图）"
        if has_arch
        else "三、结构图内自相矛盾与疑点核查清单（无建筑图 · 自动跳过建结比对）"
    )
    lbl_a, lbl_b = ("建筑图", "结构图") if has_arch else ("图面依据 A", "图面依据 B")

    mat_rows = []
    for c in mat.get("concrete", []):
        mat_rows.append(
            f"<tr><td>混凝土</td><td>{esc(str(c.get('scope', '未注明')))}</td>"
            f"<td><code>{esc(str(c.get('original_grade', '?')))}</code></td>"
            f"<td>等效 <code>{esc(str(c.get('equiv_current', '待核实')))}</code> {esc(str(c.get('notes', '')))}</td></tr>"
        )
    for r in mat.get("rebar", []):
        if r.get("original_grade") == "UNKNOWN":
            warn = '<span class="pill" style="background:#d97706">缺总说明 · 待核实原牌号</span>'
        elif r.get("deprecated"):
            warn = '<span class="pill pill-red">已废止/淘汰 · 严禁误作新牌号</span>'
        else:
            warn = '<span class="pill pill-blue">现行可用</span>'
        fy_part = f" (fy={esc(str(r['fy_mpa']))} MPa)" if r.get("fy_mpa") else ""
        mat_rows.append(
            f"<tr><td>钢筋</td><td>原图 {esc(str(r.get('symbol_in_orig', '?')))} / TSSD <code>{esc(str(r.get('tssd_code', '')))}</code></td>"
            f"<td><strong>{esc(str(r.get('original_grade', 'UNKNOWN')))}</strong>{fy_part}</td><td>{warn}</td></tr>"
        )
    for m in mat.get("masonry", []):
        th_part = f" ({esc(str(m['thickness_mm']))}mm)" if m.get("thickness_mm") else ""
        mat_rows.append(
            f"<tr><td>砌体</td><td>{esc(str(m.get('scope', '承重墙')))}</td>"
            f"<td>{esc(str(m.get('brick', '?')))} / {esc(str(m.get('mortar', '?')))} {th_part}</td>"
            f"<td>加固复核以现场实测推定强度为准</td></tr>"
        )
    if not mat_rows:
        mat_rows.append(
            '<tr><td>待补</td><td>原设计总说明缺失</td><td><code>[缺总说明·待补]</code></td>'
            '<td><span class="pill" style="background:#d97706">请补齐总说明或现场实测推定强度</span></td></tr>'
        )

    code_items = ir.get("code_comparisons", [])
    code_rows = []
    for item in code_items:
        lbl, col = risk_badge(item.get("risk", "medium"))
        code_rows.append(
            f"<tr><td><strong>{esc(str(item.get('topic', '')))}</strong></td><td>{esc(str(item.get('original', '')))}</td>"
            f"<td>{esc(str(item.get('current', '')))}</td><td><span class='pill' style='background:{col}'>{lbl}</span></td>"
            f"<td>{esc(str(item.get('advice', '')))}</td></tr>"
        )

    diff_cards = []
    for d_idx, d in enumerate(ir.get("arch_struct_diffs", [])):
        lbl, col = risk_badge(d.get("risk", "medium"))
        a_uri = img_to_data_uri(d.get("arch_crop"), base_dir)
        s_uri = img_to_data_uri(d.get("struct_crop"), base_dir)
        imgs_html = ""
        if a_uri or s_uri:
            imgs_html = "<div class='img-pair'>"
            if a_uri:
                a_cap = esc(str(d.get("arch_caption") or "比对原图 A"))
                imgs_html += f"<figure><figcaption>{a_cap}</figcaption><img src='{a_uri}' alt='evidence_a'/></figure>"
            if s_uri:
                s_cap = esc(str(d.get("struct_caption") or "比对原图 B"))
                imgs_html += f"<figure><figcaption>{s_cap}</figcaption><img src='{s_uri}' alt='evidence_b'/></figure>"
            imgs_html += "</div>"
        det_a = d.get("arch_detail") or d.get("evidence_a") or ""
        det_b = d.get("struct_detail") or d.get("evidence_b") or ""
        code_raw = str(d.get("code") or f"DIFF-{d_idx + 1}")
        code_id = esc(code_raw)
        radio_name = f"diff_{d_idx}_{code_id}"
        cur_dec = str(d.get("decision") or "field").lower()
        cur_note = esc(str(d.get("decision_note") or ""))
        if has_arch:
            opts = [("arch", "以建为准"), ("struct", "以结为准"), ("field", "现场实测核实")]
        else:
            opts = [("plan", "按平面为准"), ("detail", "按详图/表为准"), ("field", "现场实测核实")]
        if cur_dec not in {o[0] for o in opts}:
            cur_dec = "field"
        radios_html = "".join(
            f'<label><input type="radio" name="{radio_name}" data-diff-idx="{d_idx}" data-diff-code="{code_id}" value="{val}"{" checked" if cur_dec == val else ""}> {txt}</label>'
            for val, txt in opts
        )
        diff_cards.append(f"""
        <div class="diff-card" data-diff-card="{code_id}" style="border-left: 5px solid {col};">
          <div class="diff-header">
            <span class="pill" style="background:{col}">{lbl}</span>
            <strong>[{code_id}] {esc(str(d.get('summary', '')))}</strong>
            <span class="loc">定位：{esc(str(d.get('location_grid', '全局')))}</span>
          </div>
          <div class="diff-body">
            <p><strong>{lbl_a}：</strong>{esc(str(det_a))}</p>
            <p><strong>{lbl_b}：</strong>{esc(str(det_b))}</p>
            <p><strong>建议措施：</strong>{esc(str(d.get('recommendation', '')))}</p>
            {imgs_html}
            <div class="decision-bar">
              <span>设计师裁决：</span>
              {radios_html}
              <input type="text" class="decision-note" data-diff-note-idx="{d_idx}" data-diff-note-code="{code_id}" value="{cur_note}" placeholder="备注/实测依据（可选）"/>
            </div>
          </div>
        </div>""")

    rev_list = ir.get("review_items", [])
    rev_items = "".join(
        f"<li class='rev-row'><strong>[{esc(str(r.get('code', f'REV-{r_idx + 1}')))}]</strong> "
        f"({esc(str(r.get('location_grid', '全局')))}) {esc(str(r.get('issue', '')))} "
        f"<span class='rev-edit'><input type='text' class='rev-input' data-rev-idx='{r_idx}' "
        f"data-rev-code='{esc(str(r.get('code', f'REV-{r_idx + 1}')))}' "
        f"value='{esc(str(r.get('resolved_value') or ''))}' placeholder='输入现场核实/拍板值（留空则保留 CHECK_REVIEW）'/></span></li>"
        for r_idx, r in enumerate(rev_list)
    )
    if not rev_items:
        rev_items = "<li>当前无未决存疑项。</li>"

    missing_sec_html = ""
    if ir.get("missing_sheet_refs"):
        m_rows = "".join(
            f"<tr><td><strong><code>{esc(str(m.get('expected_sheet', '')))}</code></strong></td>"
            f"<td>{esc(str(m.get('found_on', '')))}</td>"
            f"<td><code>{esc(str(m.get('ref_label', '')))}</code></td>"
            f"<td>{esc(str(m.get('impact', '')))}</td></tr>"
            for m in ir["missing_sheet_refs"]
        )
        missing_sec_html = f"""
  <section>
    <h2>五、跨页缺图索引审计总表（零编造红线显性化）</h2>
    <p style="color:#991b1b;font-size:13.5px;margin-top:0;">下列原图索引指向档案中缺失的图纸页：CAD 施工图严格遵守「零编造」原则，仅保留经实测闭合的几何定位并在图面显性标示 <code>[待补:缺XX]</code> 与 <code>CHECK_REVIEW</code> 红云线，严禁凭空假定配筋。</p>
    <table>
      <thead><tr><th style="width:16%">缺失图号</th><th style="width:18%">索引来源页</th><th style="width:24%">涉及构件 / 索引号</th><th>对转绘与加固复核的影响</th></tr></thead>
      <tbody>{m_rows}</tbody>
    </table>
  </section>"""

    slab_tbl_sec_html = ""
    slab_tbls_html = _collect_orig_slab_rebar_tables(ir)
    if slab_tbls_html:
        blocks = []
        for st in slab_tbls_html:
            hdr = esc(st["name"]) + (f"（{esc(st['sheet_no'])}）" if st["sheet_no"] else "")
            sub = [f"<h3 style='margin:16px 0 8px;color:#1e3a8a;'>{hdr}</h3>"]
            if st["neg_rows"]:
                nr = "".join(
                    f"<tr><td><code>{esc(k)}</code></td><td><code>{esc(sp)}</code></td><td>{esc(sc)}</td><td>{esc(ls)}</td></tr>"
                    for k, sp, sc, ls in st["neg_rows"]
                )
                sub.append(f"<table><thead><tr><th style='width:18%'>原图负筋编号</th><th style='width:32%'>实配钢筋规格</th><th style='width:20%'>支座类型</th><th>伸出长度 (mm)</th></tr></thead><tbody>{nr}</tbody></table>")
            if st["panel_rows"]:
                pr = "".join(
                    f"<tr><td><code>{esc(k)}</code></td><td>{esc(th_s)}</td><td><code>{esc(bx)}</code></td><td><code>{esc(by)}</code></td></tr>"
                    for k, th_s, bx, by in st["panel_rows"]
                )
                sub.append(f"<table style='margin-top:8px;'><thead><tr><th style='width:18%'>原图板号</th><th style='width:26%'>板厚 / 高差</th><th style='width:28%'>X向板底筋</th><th>Y向板底筋</th></tr></thead><tbody>{pr}</tbody></table>")
            blocks.append("".join(sub))
        slab_tbl_sec_html = f"""
  <section>
    <h2>六、原图楼板钢筋编号配筋校对对照表（与原图编号一一对应）</h2>
    <p style="font-size:13.5px;color:#334155;margin-top:0;">CAD 板配筋平面图已按现行 22G101 平法直接注写实配钢筋规格与长度，图面不再标注原编号；下表按原图编号顺序逐层汇总，便于设计师与原蓝图逐号校对。</p>
    {"".join(blocks)}
  </section>"""

    story_tbl_html = ""
    story_tbl = ir.get("story_table")
    if story_tbl and story_tbl.get("stories"):
        st_rows = _safe_sort_stories_desc(list(story_tbl["stories"]))
        st_trs = []
        div_st = str(story_tbl.get("divider_after_story", ""))
        for st in st_rows:
            ae_s = _safe_fmt_elev(st.get("arch_elev_m"))
            se_s = _safe_fmt_elev(st.get("struct_elev_m", st.get("elev_m")))
            sh_s = _safe_fmt_h(st.get("story_height_m"))
            row_style = ' style="border-top:2.5px solid #c026d3;"' if (div_st and str(st.get("story", "")) == div_st) else ""
            st_trs.append(
                f"<tr{row_style}>"
                f"<td style='text-align:center'><strong>{esc(str(st.get('story', '')))}</strong></td>"
                f"<td style='text-align:center'><code>{esc(ae_s)}</code></td>"
                f"<td style='text-align:center'><strong><code>{esc(se_s)}</code></strong></td>"
                f"<td style='text-align:center'><code>{esc(sh_s)}</code></td>"
                f"<td style='text-align:center'>{esc(str(st.get('wall_concrete', '-') or '-'))}</td>"
                f"<td style='text-align:center'>{esc(str(st.get('column_concrete', '-') or '-'))}</td>"
                f"<td style='text-align:center'>{esc(str(st.get('beam_slab_concrete', '-') or '-'))}</td>"
                f"<td>{esc(str(st.get('drop_note', '-') or '-'))}</td>"
                f"</tr>"
            )
        fn_html = "".join(f"<p style='margin:4px 0;font-size:12.5px;color:#475569;'>{esc(str(fn))}</p>" for fn in (story_tbl.get("footnotes") or []))
        story_tbl_html = f"""
    <h3 style="margin:18px 0 8px;color:#1e3a8a;">{esc(str(story_tbl.get('title', '结构层高及混凝土强度等级表')))}</h3>
    <table>
      <thead><tr><th style="text-align:center">层号</th><th style="text-align:center">建筑标高(m)</th><th style="text-align:center">结构标高H(m)</th><th style="text-align:center">层高(m)</th><th style="text-align:center">墙砼等级</th><th style="text-align:center">柱砼等级</th><th style="text-align:center">梁、板砼等级</th><th>降板及备注</th></tr></thead>
      <tbody>{"".join(st_trs)}</tbody>
    </table>
    {fn_html}"""

    has_legacy_conc = any(("#" in str(c.get("original_grade", "")) or "号" in str(c.get("original_grade", ""))) for c in mat.get("concrete", []))
    legacy_note_html = (
        '<div style="background:#fffbeb;border:1px solid #fcd34d;color:#92400e;padding:12px 16px;border-radius:8px;margin-top:12px;font-size:13.5px;">'
        '<strong>【1989 年前旧标号换算硬警示】</strong>本工程采用早期旧标号（如 <code>200#</code>/<code>300#</code> 砼、旧砖/砂浆标号）：按换算参考 <code>200# ≈ C18</code>（严禁误作 C20）、<code>300# ≈ C28</code>（严禁误作 C30）；旧荷载/承载力单位换算 <code>1t ≈ 9.8kN</code>、<code>100kg/m² ≈ 0.98kN/m²</code>。'
        '</div>'
        if has_legacy_conc
        else ""
    )

    rcls = str(meta.get("proposed_retrofit_class") or "C").strip().upper()
    cls_desc = meta.get(
        "retrofit_class_short",
        f"{rcls} 类（{'40年 · GB 50023 B类抗震鉴定' if rcls == 'B' else ('30年 · GB 50023 A类抗震鉴定' if rcls == 'A' else '50年 · 现行全文强制通用规范')}）",
    )
    orig_yr = meta.get("design_code_era") or meta.get("design_date") or "原设计/待核实"
    meta_spans = []
    if meta.get("design_institute"):
        meta_spans.append(f"<span>原设计单位：{esc(str(meta['design_institute']))}</span>")
    if meta.get("design_date"):
        meta_spans.append(f"<span>原设计日期：{esc(str(meta['design_date']))}</span>")
    if meta.get("project_code"):
        meta_spans.append(f"<span>工程号：{esc(str(meta['project_code']))}</span>")
    meta_spans.append(f"<span>规模：{esc(_format_scale_summary(meta))}</span>")
    meta_spans.append(f"<span>对标鉴定基准：<strong>{esc(str(cls_desc))}</strong></span>")

    code_body_html = (
        f"""<table>
      <thead><tr><th style="width:15%">核查项</th><th style="width:22%">原设计取值（{esc(str(orig_yr))}）</th><th style="width:25%">现行要求（{esc(str(cls_desc))}）</th><th style="width:9%">风险</th><th>加固改造重点建议</th></tr></thead>
      <tbody>{"".join(code_rows)}</tbody>
    </table>"""
        if code_rows
        else "<p style='color:#475569;font-size:14px;'>本次交付未录入规范演进对比项（缺总说明残缺图或纯现状转绘模式，补齐设计年代与总说明后可追加）。</p>"
    )
    diff_body_html = (
        "".join(diff_cards)
        if diff_cards
        else "<p style='color:#475569;font-size:14px;'>现有图纸范围内暂未检出明显图面矛盾项（未提供建筑图时已自动跳过建结比对）。</p>"
    )

    details_sec_html = ""
    details_list = ir.get("details") or []
    if details_list:
        d_trs = []
        for idx_d, det in enumerate(details_list, 1):
            did = str(det.get("detail_id", f"D{idx_d}"))
            ttl = str(det.get("title", "节点大样"))
            sub = f"（{det['subtitle']}）" if det.get("subtitle") else ""
            sc_s = f"1:{int(float(det.get('scale', 20)))}"
            callouts = [_fmt_rebar_cn(rc.get("text")) for rc in det.get("rebar_callouts", []) if rc.get("text")]
            elevs = [str(el.get("text")) for el in det.get("elevations", []) if el.get("text")]
            summ = "；".join(callouts[:4] + ([f"标高:{'/'.join(elevs)}"] if elevs else [])) or "-"
            d_trs.append(
                f"<tr><td><code>{esc(did)}</code></td><td>{esc(ttl + sub)}</td>"
                f"<td style='text-align:center'><code>{esc(sc_s)}</code></td><td>{esc(summ)}</td></tr>"
            )
        details_sec_html = (
            "<section><h2>七、结构节点大样转绘清单</h2>"
            "<table><thead><tr><th>编号</th><th>详图名称</th><th style='text-align:center'>比例</th><th>主要配筋与标高标注摘要</th></tr></thead>"
            f"<tbody>{''.join(d_trs)}</tbody></table></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{esc(report_title)}</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0; --accent:#1e3a8a; }}
  body {{ font-family:"Microsoft YaHei","PingFang SC",sans-serif; background:var(--bg); color:var(--ink); margin:0; padding:28px; line-height:1.65; }}
  .container {{ max-width:1280px; margin:0 auto; }}
  header {{ background:linear-gradient(135deg,#0f172a,#1e3a8a); color:#fff; padding:28px 32px; border-radius:12px; margin-bottom:24px; }}
  header h1 {{ margin:0 0 8px 0; font-size:24px; }}
  .meta-strip {{ display:flex; flex-wrap:wrap; gap:18px; font-size:13px; opacity:0.92; }}
  .banner {{ background:#fef2f2; border:1px solid #fecaca; color:#991b1b; padding:14px 18px; border-radius:8px; margin-bottom:22px; font-size:14px; }}
  section {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:22px 26px; margin-bottom:22px; box-shadow:0 1px 3px rgba(0,0,0,.04); }}
  h2 {{ margin-top:0; color:var(--accent); border-bottom:2px solid #e2e8f0; padding-bottom:8px; font-size:18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; margin-top:10px; }}
  th, td {{ border:1px solid var(--border); padding:9px 11px; text-align:left; vertical-align:top; }}
  th {{ background:#f1f5f9; font-weight:600; }}
  code {{ background:#f1f5f9; padding:2px 5px; border-radius:4px; font-family:Consolas,monospace; font-size:12.5px; }}
  .pill {{ display:inline-block; padding:2px 9px; border-radius:999px; color:#fff; font-size:12px; font-weight:600; }}
  .pill-red {{ background:#dc2626; }} .pill-blue {{ background:#2563eb; }}
  .diff-card {{ border:1px solid var(--border); border-radius:8px; margin:16px 0; overflow:hidden; background:#fff; }}
  .diff-header {{ background:#f8fafc; padding:12px 16px; display:flex; align-items:center; gap:12px; flex-wrap:wrap; border-bottom:1px solid var(--border); }}
  .diff-header .loc {{ margin-left:auto; color:var(--muted); font-size:13px; }}
  .diff-body {{ padding:14px 18px; font-size:14px; }}
  .diff-body p {{ margin:6px 0; }}
  .img-pair {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin:14px 0; }}
  .img-pair figure {{ margin:0; border:1px solid var(--border); border-radius:6px; overflow:hidden; background:#0f172a; }}
  .img-pair figcaption {{ background:#1e293b; color:#e2e8f0; font-size:12px; padding:6px 10px; }}
  .img-pair img {{ width:100%; display:block; max-height:420px; object-fit:contain; background:#fff; }}
  .decision-bar {{ margin-top:12px; padding:10px 14px; background:#f8fafc; border-radius:6px; display:flex; flex-wrap:wrap; gap:14px; align-items:center; font-size:13.5px; }}
  .decision-bar label {{ cursor:pointer; }}
  .decision-note {{ flex:1; min-width:220px; padding:5px 9px; border:1px solid #cbd5e1; border-radius:5px; font-size:13px; }}
  .rev-row {{ margin:8px 0; }}
  .rev-edit {{ display:inline-block; margin-left:8px; }}
  .rev-input {{ width:320px; max-width:90vw; padding:4px 8px; border:1px solid #cbd5e1; border-radius:5px; font-size:12.5px; }}
  .export-toolbar {{ position:sticky; bottom:12px; z-index:99; background:#0f172a; color:#f8fafc; padding:12px 18px; border-radius:10px; display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; box-shadow:0 8px 24px rgba(15,23,42,.25); margin-top:20px; font-size:13px; }}
  .export-toolbar button {{ border:none; border-radius:6px; padding:8px 14px; font-weight:600; cursor:pointer; font-size:13px; }}
  .btn-primary {{ background:#2563eb; color:#fff; }}
  .btn-primary:hover {{ background:#1d4ed8; }}
  .btn-ghost {{ background:#334155; color:#e2e8f0; }}
  .btn-ghost:hover {{ background:#475569; }}
  @media print {{ body {{ padding:0; background:#fff; }} section {{ box-shadow:none; break-inside:avoid; }} .export-toolbar {{ display:none !important; }} }}
</style>
</head>
<body>
<div class="container">
  <header>
    <h1>{esc(report_title)}</h1>
    <div class="meta-strip">
      {"".join(meta_spans)}
    </div>
  </header>

  <div class="banner">
    <strong>【工程保真与安全警示】</strong>本报告及配套 CAD 图纸严格忠实于原设计材料与配筋：历史旧牌号（如 <code>HPB235</code> / <code>HRB335</code> / <code>200#</code> / <code>300#</code> 等）严禁误按现行等级直接复核承载力；缺失总说明或存疑项须结合现场检测推定强度核实。
  </div>

  <section>
    <h2>一、原设计概况与材料保真汇总</h2>
    <p><strong>结构体系：</strong>{esc(str(meta.get('structural_system_cn') or meta.get('structural_system') or '未注明（待核实）'))}；<strong>抗震参数：</strong>{esc(_format_seismic_summary(meta))}。</p>
    <table>
      <thead><tr><th>材料类别</th><th>适用部位 / 符号</th><th>原设计标注</th><th>等效换算与安全提示</th></tr></thead>
      <tbody>{"".join(mat_rows)}</tbody>
    </table>
    {story_tbl_html}
    {legacy_note_html}
  </section>

  <section>
    <h2>二、新旧规范演进对比（按 {esc(str(cls_desc))} 对标）</h2>
    {code_body_html}
  </section>

  <section>
    <h2>{esc(diff_sec_title)}</h2>
    {diff_body_html}
  </section>

  <section>
    <h2>四、图面存疑项与 CAD 校核层（<code>CHECK_REVIEW</code>）说明</h2>
    <ul>{rev_items}</ul>
  </section>
  {missing_sec_html}
  {slab_tbl_sec_html}
  {details_sec_html}

  <div class="export-toolbar" id="decisionToolbar">
    <div>
      <strong>裁决闭环工具栏</strong> · 勾选会自动暂存至本地浏览器；导出后运行 <code>python scripts/apply_decisions.py &lt;ir.json&gt; decisions.json --out &lt;ir_resolved.json&gt;</code> 回写 IR 重出图。
      <span id="saveStatus" style="margin-left:10px;color:#86efac;"></span>
    </div>
    <div style="display:flex;gap:8px;">
      <button type="button" class="btn-ghost" onclick="resetDecisions()">恢复默认</button>
      <button type="button" class="btn-primary" onclick="exportDecisionsJson()">导出 decisions.json</button>
    </div>
  </div>
</div>
<script>
(function() {{
  const PROJECT_NAME = {json.dumps(proj_name, ensure_ascii=False)};
  const STORAGE_KEY = "arch_scan_decisions_v1::" + PROJECT_NAME;

  function collectState() {{
    const diffs = [];
    const seen = new Set();
    document.querySelectorAll('input[type="radio"][data-diff-code]').forEach(r => {{
      const key = r.dataset.diffIdx + "::" + r.dataset.diffCode;
      if (seen.has(key)) return;
      seen.add(key);
      const checked = document.querySelector('input[type="radio"][name="' + CSS.escape(r.name) + '"]:checked');
      const noteEl = document.querySelector('input.decision-note[data-diff-note-idx="' + r.dataset.diffIdx + '"]');
      diffs.push({{
        index: Number(r.dataset.diffIdx),
        code: r.dataset.diffCode,
        decision: checked ? checked.value : "field",
        note: noteEl ? noteEl.value.trim() : ""
      }});
    }});
    const reviews = [];
    document.querySelectorAll('input.rev-input[data-rev-code]').forEach(inp => {{
      reviews.push({{
        index: Number(inp.dataset.revIdx),
        code: inp.dataset.revCode,
        resolved_value: inp.value.trim()
      }});
    }});
    return {{
      schema_version: "1.0",
      project_name: PROJECT_NAME,
      exported_at: new Date().toISOString(),
      diff_decisions: diffs,
      review_resolutions: reviews
    }};
  }}

  function saveLocal() {{
    try {{
      localStorage.setItem(STORAGE_KEY, JSON.stringify(collectState()));
      const el = document.getElementById("saveStatus");
      if (el) el.textContent = "已自动暂存 (" + new Date().toLocaleTimeString() + ")";
    }} catch (e) {{}}
  }}

  function restoreLocal() {{
    try {{
      const raw = localStorage.getItem(STORAGE_KEY);
      if (!raw) return;
      const st = JSON.parse(raw);
      (st.diff_decisions || []).forEach(d => {{
        const radio = document.querySelector('input[type="radio"][data-diff-idx="' + d.index + '"][value="' + d.decision + '"]');
        if (radio) radio.checked = true;
        const noteEl = document.querySelector('input.decision-note[data-diff-note-idx="' + d.index + '"]');
        if (noteEl && typeof d.note === "string") noteEl.value = d.note;
      }});
      (st.review_resolutions || []).forEach(r => {{
        const inp = document.querySelector('input.rev-input[data-rev-idx="' + r.index + '"]');
        if (inp && typeof r.resolved_value === "string") inp.value = r.resolved_value;
      }});
    }} catch (e) {{}}
  }}

  window.exportDecisionsJson = function() {{
    const data = collectState();
    const blob = new Blob([JSON.stringify(data, null, 2)], {{ type: "application/json;charset=utf-8" }});
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "decisions.json";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
    saveLocal();
  }};

  window.resetDecisions = function() {{
    try {{ localStorage.removeItem(STORAGE_KEY); }} catch (e) {{}}
    location.reload();
  }};

  restoreLocal();
  document.addEventListener("change", e => {{
    if (e.target.matches('input[type="radio"][data-diff-code], input.decision-note, input.rev-input')) saveLocal();
  }});
  document.addEventListener("input", e => {{
    if (e.target.matches('input.decision-note, input.rev-input')) saveLocal();
  }});
}})();
</script>
</body>
</html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Render P1.5 Markdown & self-contained HTML report from IR JSON")
    parser.add_argument("ir_json")
    parser.add_argument("--out-html", required=True)
    parser.add_argument("--out-md", required=True)
    args = parser.parse_args()

    ir_path = Path(args.ir_json)
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
    base_dir = ir_path.parent

    md_text = render_markdown(ir)
    Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_md).write_text(md_text, encoding="utf-8")
    print(f"[report-md] -> {args.out_md}")

    html_text = render_html(ir, base_dir)
    Path(args.out_html).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_html).write_text(html_text, encoding="utf-8")
    print(f"[report-html] -> {args.out_html}")


if __name__ == "__main__":
    main()
