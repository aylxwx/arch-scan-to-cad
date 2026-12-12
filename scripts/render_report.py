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


def img_to_data_uri(path_str: str | None, base_dir: Path, max_side: int = 1400, jpeg_quality: int = 84) -> str:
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
    raw_bytes = p.read_bytes()
    # Compress large lossless PNG/JPG evidence crops so self-contained HTML stays fast & crisp (~3-6 MB instead of 100+ MB)
    if len(raw_bytes) > 180_000:
        try:
            import io
            from PIL import Image
            with Image.open(io.BytesIO(raw_bytes)) as im:
                im = im.convert("RGB")
                if max(im.size) > max_side:
                    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                return f"data:image/jpeg;base64,{b64}"
        except Exception:
            pass
    ext = p.suffix.lower()
    mime = {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(ext, "image/jpeg")
    b64 = base64.b64encode(raw_bytes).decode("ascii")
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
        return "未见总说明抗震参数（待核实补充）"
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
    if s.get("notes"):
        parts.append(str(s["notes"]))
    return "；".join(parts) if parts else "未见完整抗震参数（待补）"


def _collect_floor_inventory(ir: dict) -> tuple[list[dict], dict]:
    """Automatically tally structural elements per floor and project-wide directly from IR."""
    rows: list[dict] = []
    totals = {
        "rc_cols": 0, "gz_cols": 0, "walls": 0, "wall_openings": 0,
        "beams": 0, "cip_slabs": 0, "ykb_slabs": 0, "openings": 0,
        "strips": 0, "isos": 0,
    }
    for fl in ir.get("floors") or []:
        cols = fl.get("columns") or []
        rc_c = sum(1 for c in cols if str(c.get("kind", "")).lower() != "masonry_tie_column")
        gz_c = sum(1 for c in cols if str(c.get("kind", "")).lower() == "masonry_tie_column")
        walls = fl.get("walls") or []
        w_cnt = len(walls)
        w_ops = sum(len(w.get("openings") or []) for w in walls)
        b_cnt = len(fl.get("beams") or [])
        slabs = fl.get("slabs") or []
        cip_c = sum(1 for s in slabs if str(s.get("kind", "cast_in_place")).lower() == "cast_in_place")
        ykb_c = sum(1 for s in slabs if str(s.get("kind", "")).lower() == "precast_ykb")
        op_c = sum(1 for s in slabs if str(s.get("kind", "")).lower() in ("opening", "stair_flight", "escalator"))
        fnd = fl.get("foundation") or {}
        st_c = len(fnd.get("strips") or fl.get("strip_footings") or [])
        iso_c = len(fnd.get("isolated") or fl.get("isolated_footings") or [])
        rows.append({
            "floor_id": fl.get("floor_id", ""),
            "name": fl.get("name", fl.get("floor_id", "")),
            "elev": _safe_fmt_elev(fl.get("elevation_m")),
            "rc_cols": rc_c, "gz_cols": gz_c, "walls": w_cnt, "wall_openings": w_ops,
            "beams": b_cnt, "cip_slabs": cip_c, "ykb_slabs": ykb_c, "openings": op_c,
            "strips": st_c, "isos": iso_c,
        })
        for k, v in (
            ("rc_cols", rc_c), ("gz_cols", gz_c), ("walls", w_cnt), ("wall_openings", w_ops),
            ("beams", b_cnt), ("cip_slabs", cip_c), ("ykb_slabs", ykb_c), ("openings", op_c),
            ("strips", st_c), ("isos", iso_c),
        ):
            totals[k] += v
    return rows, totals


def _rebar_ratio_note(fy_mpa) -> str:
    try:
        fy = float(fy_mpa)
    except (TypeError, ValueError):
        return ""
    if fy <= 0:
        return ""
    pct = fy / 360.0 * 100.0
    return f"等效 HRB400 强度比 {pct:.1f}%"


def _priority_badge(pri: str) -> tuple[str, str]:
    p = str(pri or "P1").strip().upper()
    if p.startswith("P0"):
        return ("P0 阻塞/开工前必测", "#dc2626")
    if p.startswith("P2"):
        return ("P2 常规复核", "#2563eb")
    return ("P1 施工图前必测", "#d97706")


def _fmt_stirrup_cn(st) -> str:
    if not st:
        return "-"
    if isinstance(st, str):
        return _fmt_rebar_cn(st)
    if isinstance(st, dict):
        grade = str(st.get("grade") or "HPB235")
        d = st.get("d", "")
        s1 = st.get("dense", st.get("s1"))
        s2 = st.get("normal", st.get("s2"))
        limbs = st.get("limbs", st.get("legs"))
        sp = f"{s1}/{s2}" if (s1 and s2 and str(s1) != str(s2)) else str(s1 or s2 or "")
        limb_s = f"({limbs})" if limbs else ""
        raw = f"{grade}-{d}@{sp}{limb_s}" if sp else f"{grade}-{d}{limb_s}"
        return _fmt_rebar_cn(raw)
    return str(st)


def _fmt_grid_pos(gp: dict | None) -> str:
    if not gp:
        return "-"
    if gp.get("wing"):
        s = f"{gp['wing']}:{gp.get('u', '')}/{gp.get('v', '')}"
        du, dv = gp.get("du_mm"), gp.get("dv_mm")
        if du or dv:
            s += f" ({du or 0:+.0f},{dv or 0:+.0f})"
        return s
    s = f"{gp.get('x', '')}/{gp.get('y', '')}"
    dx, dy = gp.get("dx_mm"), gp.get("dy_mm")
    if dx or dy:
        s += f" ({dx or 0:+.0f},{dy or 0:+.0f})"
    return s


def _fmt_beam_spans(spans: list[dict] | None) -> str:
    if not spans:
        return "-"
    parts = []
    for sp in spans:
        seg = f"{sp.get('from_axis', '')}~{sp.get('to_axis', '')}"
        items = []
        if sp.get("left_support_top"):
            items.append(f"左支:{_fmt_rebar_cn(sp['left_support_top'])}")
        if sp.get("mid_bottom"):
            items.append(f"跨中底:{_fmt_rebar_cn(sp['mid_bottom'])}")
        if sp.get("mid_top"):
            items.append(f"跨中顶:{_fmt_rebar_cn(sp['mid_top'])}")
        if sp.get("right_support_top"):
            items.append(f"右支:{_fmt_rebar_cn(sp['right_support_top'])}")
        if items:
            parts.append(f"[{seg}] " + " ".join(items))
    return "；".join(parts) if parts else "-"


def _natural_tag_sort_key(tag: str) -> tuple:
    """Sort member tags naturally: pure numbers (1, 2, ..., 10) first, then prefix+series+number (L1..L14, L01b..L22b), YKB last."""
    s = str(tag or "").strip()
    su = s.upper()
    if "YKB" in su:
        tokens = [(0, int(tok), "") if tok.isdigit() else (1, 0, tok) for tok in re.split(r"(\d+)", su) if tok]
        return (2, "YKB", "", tokens, s)
    if re.fullmatch(r"\(?\d+(?:/\d+)?[A-Za-z']?\)?", s):
        tokens = [(0, int(tok), "") if tok.isdigit() else (1, 0, tok) for tok in re.split(r"(\d+)", su) if tok]
        return (0, "", "", tokens, s)
    # Match structured code like L01b, L12, WL14b, KJ_2, ZJ010 -> keep 0-prefixed series (J01..J09, ZJ01..ZJ010) grouped separately from J1..J12, ZJ1..ZJ9
    m_code = re.match(r"^([A-Za-z\u4e00-\u9fff]+)_?(\d+)([A-Za-z']*)$", s)
    if m_code:
        pref = m_code.group(1).upper()
        num_str = m_code.group(2)
        zero_grp = 1 if (len(num_str) > 1 and num_str.startswith("0")) else 0
        num = int(num_str)
        suf = m_code.group(3).lower()
        return (1, pref, f"{zero_grp}_{suf}", [(0, num, "")], s)
    m = re.match(r"^([A-Za-z\u4e00-\u9fff]*)", s)
    prefix = (m.group(1) or "").upper()
    rest = s[len(prefix):]
    tokens = [
        (0, int(tok), "") if tok.isdigit() else (1, 0, tok.upper())
        for tok in re.split(r"(\d+)", rest)
        if tok
    ]
    return (1, prefix, "", tokens, s)


def _clean_member_tag(raw_id: str, member_kind: str = "beam") -> str:
    """Extract clean blueprint member tag from IR id by stripping internal bay/grid disambiguator suffixes."""
    s = str(raw_id or "").strip()
    if not s:
        return "-"
    if member_kind == "beam":
        # Strip optional oblique wing prefix W_ when followed by standard structural beam tag (e.g. W_QL1 -> QL1, W_L1a -> L1a)
        m_w = re.match(r"^W_((?:WKL|JZL|JQL|KJ|KL|WL|LL|JL|QL|TL|YL|YB|GL|LA|L)\d*[a-zA-Z]?)(?:_|$)", s)
        if m_w:
            return m_w.group(1)
        # Standard numbered beam tag with internal axis/bay suffix (e.g. L19b_12_15_H -> L19b, WL20b_16E -> WL20b, JL1_PORCH_6 -> JL1)
        m_b = re.match(r"^((?:WKL|JZL|JQL|KJ|KL|WL|LL|JL|QL|TL|YL|YB|GL|L)\d+[a-zA-Z]?)(?:_|$)", s)
        if m_b:
            return m_b.group(1)
        # Collapse repetitive internal bay suffixes on descriptive secondary beams (e.g. BATH_N_2_S1 -> BATH_N, COV_BEAM_2_3 -> COV_BEAM)
        m_bay = re.match(r"^([A-Za-z]+(?:_[A-Za-z]+)?)_\d+(?:_(?:\d+|S\d+|[A-Za-z]\d*))?$", s)
        if m_bay and not s.startswith("KJ_"):
            return m_bay.group(1)
        return s
    if member_kind == "column":
        # e.g. Z7_12_E -> Z7, GZ1_15_F -> GZ1, KZ1 -> KZ1
        m_c = re.match(r"^((?:KZ|GZ|TZ|AZ|YZ|Z|C)\d+[a-zA-Z]?)(?:_|$)", s)
        if m_c:
            return m_c.group(1)
        # Generic grid-keyed frame column IDs like C_2_C or Z_F_3 -> group cleanly as C / Z
        m_cg = re.match(r"^([ZC])_[A-Za-z0-9]+_[A-Za-z0-9_]+$", s)
        if m_cg:
            return f"{m_cg.group(1)}(框架柱)"
        return s
    if member_kind == "footing":
        # e.g. ZJ06_3F -> ZJ06, ZJ010(暂按ZJ09待核) -> ZJ010, J07_2_C -> J07, TJBp01_1 -> TJBp01
        m_f = re.match(r"^((?:TJBp|TJB|DJp|DJ|KZJ|ZJ|TJ|Jo|J)\d+[a-zA-Z']?)(?:_|\(|$)", s)
        if m_f:
            return m_f.group(1)
        return s
    return s


def export_member_rebar_excel(ir: dict, out_xlsx: Path) -> Path:
    """Export standalone Excel workbook with clean (层数, 编号, 配筋) sheets sorted by 层数-编号."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    meta = ir.get("project_meta", {})
    proj_name = str(meta.get("project_name", "未命名工程"))

    navy_fill = PatternFill("solid", fgColor="1E3A8A")
    sub_fill = PatternFill("solid", fgColor="DBEAFE")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    total_fill = PatternFill("solid", fgColor="EEF2FF")
    thin = Side(style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    title_font = Font(name="Microsoft YaHei", size=12, bold=True, color="1E3A8A")
    hdr_font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
    body_font = Font(name="Microsoft YaHei", size=10, color="0F172A")
    bold_font = Font(name="Microsoft YaHei", size=10, bold=True, color="0F172A")

    def _display_width(val) -> int:
        lines = str(val or "").splitlines() or [""]
        return max(sum(2 if ord(ch) > 127 else 1 for ch in ln) for ln in lines)

    def _style_sheet(
        ws,
        title_text: str,
        headers: list[str],
        rows: list[list],
        center_cols: set[int] | None = None,
        total_last: bool = False,
        min_widths: dict[int, int] | None = None,
    ):
        center_cols = center_cols or set()
        min_widths = min_widths or {}
        ncols = len(headers)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=ncols)
        c0 = ws.cell(row=1, column=1, value=title_text)
        c0.font = title_font
        c0.fill = sub_fill
        c0.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[1].height = 26

        for ci, h in enumerate(headers, 1):
            cell = ws.cell(row=2, column=ci, value=h)
            cell.font = hdr_font
            cell.fill = navy_fill
            cell.border = border
            cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        ws.row_dimensions[2].height = 24

        max_w = [_display_width(h) for h in headers]
        for ri, row in enumerate(rows, 3):
            is_tot = total_last and (ri == len(rows) + 2)
            max_lines = 1
            for ci, val in enumerate(row, 1):
                cell = ws.cell(row=ri, column=ci, value=val)
                cell.font = bold_font if (is_tot or (not total_last and ci == 2)) else body_font
                cell.border = border
                if is_tot:
                    cell.fill = total_fill
                elif ri % 2 == 0:
                    cell.fill = zebra_fill
                horiz = "center" if ci in center_cols else "left"
                cell.alignment = Alignment(horizontal=horiz, vertical="center", wrap_text=True)
                s_val = str(val or "")
                max_lines = max(max_lines, len(s_val.splitlines()) or 1)
                w = min(_display_width(s_val), 56)
                if w > max_w[ci - 1]:
                    max_w[ci - 1] = w
            ws.row_dimensions[ri].height = max(21, 17 * max_lines + 6)

        for ci, w in enumerate(max_w, 1):
            mw = min_widths.get(ci, 12)
            ws.column_dimensions[get_column_letter(ci)].width = max(mw, min(w + 4, 60))
        ws.freeze_panes = "A3"
        if rows:
            ws.auto_filter.ref = f"A2:{get_column_letter(ncols)}{len(rows) + 2}"

    floors = ir.get("floors") or []

    # Build optional fallback rebar lookup from ir["details"] (FND_DETAILS strip_types / isolated_types)
    detail_strip_map: dict[str, dict] = {}
    detail_iso_map: dict[str, dict] = {}
    for det in ir.get("details") or []:
        for st in det.get("strip_types") or []:
            k = _clean_member_tag(str(st.get("id") or ""), "footing")
            if k:
                detail_strip_map.setdefault(k, st)
        for it in det.get("isolated_types") or []:
            k = _clean_member_tag(str(it.get("id") or ""), "footing")
            if k:
                detail_iso_map.setdefault(k, it)

    # Sheet 1: 梁编号配筋表（分列：层数 | 编号 | 截面尺寸(b×h) | 上部纵筋 | 下部纵筋 | 箍筋 | 腰筋/原位标注）
    ws_beam = wb.active
    ws_beam.title = "梁编号配筋表"
    beam_rows: list[list[str]] = []
    for fl in floors:
        fname = str(fl.get("name") or fl.get("floor_id") or "")
        grouped: dict[str, list[tuple[str, str, str, str, str]]] = {}
        for bm in fl.get("beams") or []:
            tag_raw = str(bm.get("tag_name") or bm.get("label") or "").strip()
            tag = tag_raw or _clean_member_tag(bm.get("id", ""), "beam")
            sct = str(bm.get("span_count_tag") or "").strip()
            if sct and not re.search(r"\([^)]+\)$", tag):
                tag = f"{tag}{sct}"
            cen = bm.get("centralized") or {}
            b_mm, h_mm = cen.get("b_mm"), cen.get("h_mm")
            sec_s = f"{b_mm}×{h_mm}" if (b_mm and h_mm) else "-"
            top_s = _fmt_rebar_cn(cen.get("top_continuous"))
            bot_s = _fmt_rebar_cn(cen.get("bottom_continuous"))
            st_s = _fmt_stirrup_cn(cen.get("stirrup"))
            extra_parts = []
            side_s = _fmt_rebar_cn(cen.get("side_bars") or cen.get("side_rebar"))
            if side_s != "-":
                extra_parts.append(f"腰 {side_s}")
            sp_s = _fmt_beam_spans(bm.get("spans"))
            if sp_s != "-":
                extra_parts.append(f"原位: {sp_s}")
            orig_ref = str(bm.get("orig_tag") or "").strip()
            if orig_ref and orig_ref != re.sub(r"\([^)]+\)$", "", tag):
                extra_parts.append(f"原图:{orig_ref}")
            extra_s = "；".join(extra_parts) if extra_parts else "-"
            rec = (sec_s, top_s, bot_s, st_s, extra_s)
            lst = grouped.setdefault(tag, [])
            if rec not in lst:
                lst.append(rec)
        for tag in sorted(grouped.keys(), key=_natural_tag_sort_key):
            for rec in grouped[tag]:
                beam_rows.append([fname, tag, *rec])
    _style_sheet(
        ws_beam,
        f"{proj_name} — 梁编号配筋表（按层数-编号排序 · 尺寸与上下纵筋/箍筋分列 · 历史牌号严保真）",
        ["层数", "编号", "截面尺寸(b×h)", "上部纵筋", "下部纵筋", "箍筋", "腰筋 / 原位标注"],
        beam_rows,
        center_cols={1, 2, 3},
        min_widths={1: 22, 2: 14, 3: 15, 4: 18, 5: 18, 6: 18, 7: 20},
    )

    # Sheet 2: 板编号配筋表（分列：层数 | 编号 | 类别/板厚 | X向底筋/负筋规格 | Y向底筋/支座类型 | 伸出长度/板长(mm)）
    ws_slab = wb.create_sheet("板编号配筋表")
    slab_rows: list[list[str]] = []
    for fl in floors:
        fname = str(fl.get("name") or fl.get("floor_id") or "")
        grouped_slab: dict[str, list[tuple[str, str, str, str]]] = {}
        has_named_items = False

        for sl in fl.get("slabs") or []:
            kd = str(sl.get("kind", "cast_in_place")).lower()
            if kd == "precast_ykb":
                ykb_tag = str(sl.get("ykb_spec") or sl.get("ykb_model") or sl.get("label") or "").strip()
                if ykb_tag:
                    has_named_items = True
                    plen = sl.get("plank_len_mm")
                    plen_s = f"{int(round(float(plen)))}" if plen else "-"
                    rec = ("预制空心板", "按原图预制图集", "预制板", plen_s)
                    lst = grouped_slab.setdefault(ykb_tag, [])
                    if rec not in lst:
                        lst.append(rec)
                continue
            if kd != "cast_in_place":
                continue

            # 1) Numbered slab negative bars (orig_tag)
            for nb in sl.get("negative_bars") or []:
                ot = str(nb.get("orig_tag") or "").strip()
                if not ot:
                    continue
                has_named_items = True
                sp = _fmt_rebar_cn(nb.get("spec"))
                sc = "边支座" if nb.get("support_type") == "exterior" else "内支座"
                l_raw = nb.get("left_mm") if nb.get("left_mm") is not None else nb.get("len_mm")
                r_raw = nb.get("right_mm") if nb.get("right_mm") is not None else nb.get("len_mm")
                l_mm = int(round(float(l_raw))) if l_raw is not None else 0
                r_mm = int(round(float(r_raw))) if r_raw is not None else 0
                ls = f"{max(l_mm, r_mm)}" if sc == "边支座" else f"{l_mm}/{r_mm}"
                rec = ("板支座负筋", sp, sc, ls)
                lst = grouped_slab.setdefault(ot, [])
                if rec not in lst:
                    lst.append(rec)

            # 2) Numbered slab panels (tag_name)
            tname = str(sl.get("tag_name") or "").strip()
            if tname:
                has_named_items = True
                br = sl.get("bottom_rebar") or {}
                bx = _fmt_rebar_cn(sl.get("bottom_x") or br.get("x"))
                by = _fmt_rebar_cn(sl.get("bottom_y") or br.get("y"))
                th = sl.get("thickness_mm")
                th_s = f"现浇板 h={int(round(float(th)))}" if th is not None else "现浇板"
                eo = sl.get("elev_offset_mm")
                if eo is None and sl.get("elevation_offset_m") is not None:
                    eo = int(round(float(sl["elevation_offset_m"]) * 1000))
                if eo is not None and abs(float(eo)) > 0.5:
                    th_s += f" ({int(eo):+d})"
                tx, ty = _fmt_rebar_cn(sl.get("top_x")), _fmt_rebar_cn(sl.get("top_y"))
                top_note = f"顶筋 {tx} / {ty}" if (tx != "-" or ty != "-") else "-"
                rec = (th_s, bx, by, top_note)
                lst = grouped_slab.setdefault(tname, [])
                if rec not in lst:
                    lst.append(rec)

        if not has_named_items:
            for sl in fl.get("slabs") or []:
                if str(sl.get("kind", "cast_in_place")).lower() != "cast_in_place":
                    continue
                sid = str(sl.get("id") or "-")
                br = sl.get("bottom_rebar") or {}
                bx = _fmt_rebar_cn(sl.get("bottom_x") or br.get("x"))
                by = _fmt_rebar_cn(sl.get("bottom_y") or br.get("y"))
                th = sl.get("thickness_mm")
                th_s = f"现浇板 h={int(round(float(th)))}" if th is not None else "现浇板"
                tx, ty = _fmt_rebar_cn(sl.get("top_x")), _fmt_rebar_cn(sl.get("top_y"))
                extra = []
                if tx != "-" or ty != "-":
                    extra.append(f"顶筋 {tx}/{ty}")
                for nb in sl.get("negative_bars") or []:
                    sp = _fmt_rebar_cn(nb.get("spec"))
                    sc = "边" if nb.get("support_type") == "exterior" else "内"
                    l_raw = nb.get("left_mm") if nb.get("left_mm") is not None else nb.get("len_mm")
                    r_raw = nb.get("right_mm") if nb.get("right_mm") is not None else nb.get("len_mm")
                    ln = f"{int(round(float(l_raw or r_raw or 0)))}" if sc == "边" else f"{int(round(float(l_raw or 0)))}/{int(round(float(r_raw or 0)))}"
                    extra.append(f"{nb.get('edge', '')}:{sp}({ln})")
                rec = (th_s, bx, by, "；".join(extra) if extra else "-")
                lst = grouped_slab.setdefault(sid, [])
                if rec not in lst:
                    lst.append(rec)

        for tag in sorted(grouped_slab.keys(), key=_natural_tag_sort_key):
            for rec in grouped_slab[tag]:
                slab_rows.append([fname, tag, *rec])
    _style_sheet(
        ws_slab,
        f"{proj_name} — 板编号配筋表（按层数-编号排序 · 类别/配筋/支座与伸出长度分列 · 历史牌号严保真）",
        ["层数", "编号", "类别 / 板厚", "底X / 负筋规格", "底Y / 支座类型", "伸出长度 / 板长(mm)"],
        slab_rows,
        center_cols={1, 2, 3, 5, 6},
        min_widths={1: 22, 2: 16, 3: 16, 4: 18, 5: 16, 6: 18},
    )

    # Sheet 3: 柱编号配筋表（分列：层数 | 编号 | 截面尺寸(mm) | 全部纵筋 | 箍筋）
    ws_col = wb.create_sheet("柱编号配筋表")
    col_rows: list[list[str]] = []
    for fl in floors:
        fname = str(fl.get("name") or fl.get("floor_id") or "")
        grouped_col: dict[str, list[tuple[str, str, str]]] = {}
        for c in fl.get("columns") or []:
            tag = _clean_member_tag(c.get("id", ""), "column")
            sec_d = c.get("section") or {}
            sec_s = f"D={sec_d['diameter_mm']}" if sec_d.get("diameter_mm") else f"{sec_d.get('b_mm', '')}×{sec_d.get('h_mm', '')}"
            reb = _fmt_rebar_cn(c.get("rebar_all"))
            st = _fmt_stirrup_cn(c.get("stirrup"))
            rec = (sec_s, reb, st)
            lst = grouped_col.setdefault(tag, [])
            if rec not in lst:
                lst.append(rec)
        for tag in sorted(grouped_col.keys(), key=_natural_tag_sort_key):
            for rec in grouped_col[tag]:
                col_rows.append([fname, tag, *rec])
    _style_sheet(
        ws_col,
        f"{proj_name} — 柱与构造柱编号配筋表（按层数-编号排序 · 截面/纵筋/箍筋分列 · 历史牌号严保真）",
        ["层数", "编号", "截面尺寸(mm)", "全部纵筋", "箍筋"],
        col_rows,
        center_cols={1, 2, 3},
        min_widths={1: 22, 2: 15, 3: 16, 4: 22, 5: 20},
    )

    # Sheet 4: 基础编号配筋表（分列：层数 | 编号 | 基础类型 | 截面/底面尺寸(mm) | 底板受力筋(X向) | 分布筋/Y向配筋 | 垫层与备注）
    ws_fnd = wb.create_sheet("基础编号配筋表")
    fnd_rows: list[list[str]] = []
    for fl in floors:
        fname = str(fl.get("name") or fl.get("floor_id") or "")
        fnd = fl.get("foundation") or {}
        grouped_fnd: dict[str, list[tuple[str, str, str, str, str]]] = {}
        for sf in (fnd.get("strips") or fl.get("strip_footings") or []):
            raw_tag = str(sf.get("tag") or sf.get("id") or "-")
            tag = _clean_member_tag(raw_tag, "footing")
            norm_lookup = tag.replace("Jo", "J0") if tag.startswith("Jo") else tag
            d_fb = detail_strip_map.get(norm_lookup) or detail_strip_map.get(tag) or {}
            ftype = str(sf.get("footing_type") or ("毛石条形基础" if d_fb.get("ring_beam") else "条形基础"))
            w_mm = sf.get("width_mm") or d_fb.get("width_mm") or "-"
            h_mm = sf.get("height_mm") or d_fb.get("height_mm")
            dim_s = f"B={w_mm}, H={h_mm}" if h_mm else f"B={w_mm}"
            rx = _fmt_rebar_cn(sf.get("rebar_x") or sf.get("rebar") or d_fb.get("rebar"))
            ry = _fmt_rebar_cn(sf.get("rebar_y") or sf.get("dist_rebar") or (f"顶设{d_fb['ring_beam']}" if d_fb.get("ring_beam") else None))
            note = str(sf.get("notes") or d_fb.get("cushion") or "-")
            rec = (ftype, dim_s, rx, ry, note)
            lst = grouped_fnd.setdefault(tag, [])
            if rec not in lst:
                lst.append(rec)
        for iso in (fnd.get("isolated") or fl.get("isolated_footings") or []):
            raw_tag = str(iso.get("id") or iso.get("tag") or "-")
            tag = _clean_member_tag(raw_tag, "footing")
            d_fb = detail_iso_map.get(tag) or {}
            bx = iso.get("bx_mm") or iso.get("b_mm") or d_fb.get("A_mm") or ""
            by = iso.get("by_mm") or iso.get("h_mm") or d_fb.get("B_mm") or ""
            h_mm = iso.get("height_mm") or d_fb.get("H_mm")
            dim_s = f"{bx}×{by}, H={h_mm}" if h_mm else f"{bx}×{by}"
            rx = _fmt_rebar_cn(iso.get("rebar_x") or iso.get("rebar") or iso.get("bottom_rebar") or d_fb.get("rebar"))
            ry = _fmt_rebar_cn(iso.get("rebar_y") or iso.get("rebar") or iso.get("bottom_rebar") or d_fb.get("rebar"))
            note = str(iso.get("notes") or "-")
            rec = ("独立基础", dim_s, rx, ry, note)
            lst = grouped_fnd.setdefault(tag, [])
            if rec not in lst:
                lst.append(rec)
        for tag in sorted(grouped_fnd.keys(), key=_natural_tag_sort_key):
            for rec in grouped_fnd[tag]:
                fnd_rows.append([fname, tag, *rec])
    _style_sheet(
        ws_fnd,
        f"{proj_name} — 基础编号配筋表（按层数-编号排序 · 尺寸与双向配筋分列 · 历史牌号严保真）",
        ["层数", "编号", "基础类型", "截面 / 底面尺寸(mm)", "底板受力筋(X向)", "分布筋 / Y向配筋", "垫层与备注"],
        fnd_rows,
        center_cols={1, 2, 3, 4},
        min_widths={1: 18, 2: 12, 3: 15, 4: 20, 5: 18, 6: 22, 7: 26},
    )

    # Sheet 5: 构件体量总览
    ws_sum = wb.create_sheet("构件体量总览")
    inv_rows, inv_tot = _collect_floor_inventory(ir)
    s_rows = [
        [
            r["name"], r["elev"], r["rc_cols"], r["gz_cols"],
            r["walls"], r["wall_openings"], r["beams"], r["cip_slabs"],
            r["ykb_slabs"], r["openings"], r["strips"], r["isos"],
        ]
        for r in inv_rows
    ]
    s_rows.append([
        "全楼合计", "-", inv_tot["rc_cols"], inv_tot["gz_cols"],
        inv_tot["walls"], inv_tot["wall_openings"], inv_tot["beams"], inv_tot["cip_slabs"],
        inv_tot["ykb_slabs"], inv_tot["openings"], inv_tot["strips"], inv_tot["isos"],
    ])
    _style_sheet(
        ws_sum,
        f"{proj_name} — 全楼结构构件定量统计总览",
        ["层数", "结构标高(m)", "框架柱", "构造柱", "墙段数", "墙洞数", "梁数", "现浇板", "预制YKB", "开洞/梯", "条基", "独基"],
        s_rows,
        center_cols={2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12},
        total_last=True,
    )

    out_xlsx.parent.mkdir(parents=True, exist_ok=True)
    wb.save(str(out_xlsx))
    return out_xlsx


def render_markdown(ir: dict, include_rebar_tables: bool = False, xlsx_name: str | None = None) -> str:
    meta = ir.get("project_meta", {})
    mat = ir.get("materials", {})
    has_arch = _detect_has_arch(meta)
    proj_name = meta.get("project_name", "未命名工程")
    report_title = (
        f"{proj_name} — 既有结构规范演进、荷载抗震、图面审计与改造设计指导报告"
        if has_arch
        else f"{proj_name} — 既有结构规范演进、荷载抗震与结构审计指导报告"
    )
    diff_sec_title = (
        "## 五、建筑与结构不符及原设计自身问题（含原图核查）"
        if has_arch
        else "## 五、结构图内自相矛盾与原设计自身问题清单"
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
        "## 一、原设计概况、总说明参数与材料保真汇总",
        f"- **建筑规模**：{_format_scale_summary(meta)}",
        f"- **结构体系**：{meta.get('structural_system_cn') or meta.get('structural_system') or '未注明（待核实）'}",
        f"- **抗震参数**：{_format_seismic_summary(meta)}",
    ]
    if meta.get("general_notes_highlights"):
        lines += ["", "### 原图结构设计总说明关键参数摘录"]
        for nh in meta["general_notes_highlights"]:
            lines.append(f"- {nh}")

    lines += [
        "",
        "### 原设计材料（严禁擅自按新牌号升级）",
        "| 类别 | 部位 / 符号 | 原设计标注 | 现行等效/强度折算比与警示 |",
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
        ratio_md = _rebar_ratio_note(r.get("fy_mpa"))
        lines.append(
            f"| 钢筋 | 符号 `{_md_cell(r.get('symbol_in_orig', '?'))}` (`{_md_cell(r.get('tssd_code', ''))}`) | **`{_md_cell(r.get('original_grade', 'UNKNOWN'))}`**{fy_txt} | {warn_txt}{('；' + ratio_md) if ratio_md else ''} |"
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
        for fn in story_tbl.get("footnotes") or story_tbl.get("notes") or []:
            lines.append(f"- {fn}")

    inv_rows_md, inv_tot_md = _collect_floor_inventory(ir)
    if inv_rows_md:
        lines += [
            "",
            "### 全楼结构构件定量统计总览（由 IR 自动精确汇总）",
            "| 楼层 | 结构标高(m) | 框架柱 | 构造柱 | 墙段(洞口) | 梁 | 现浇板 | 预制YKB | 开洞/梯 | 基础(条/独) |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
        ]
        for r in inv_rows_md:
            fnd_s = f"{r['strips']}/{r['isos']}" if (r["strips"] or r["isos"]) else "-"
            lines.append(
                f"| {_md_cell(r['name'])} | `{r['elev']}` | {r['rc_cols']} | {r['gz_cols']} | {r['walls']}({r['wall_openings']}) | {r['beams']} | {r['cip_slabs']} | {r['ykb_slabs']} | {r['openings']} | {fnd_s} |"
            )
        lines.append(
            f"| **全楼合计** | - | **{inv_tot_md['rc_cols']}** | **{inv_tot_md['gz_cols']}** | **{inv_tot_md['walls']}({inv_tot_md['wall_openings']})** | **{inv_tot_md['beams']}** | **{inv_tot_md['cip_slabs']}** | **{inv_tot_md['ykb_slabs']}** | **{inv_tot_md['openings']}** | **{inv_tot_md['strips']}/{inv_tot_md['isos']}** |"
        )
        xlsx_ref = f"`{xlsx_name}`" if xlsx_name else "独立配套 Excel 清册（`*_member_rebar_tables.xlsx`）"
        lines.append(
            f"> 注：逐层梁板编号、板支座负筋、柱表及基础大样配筋清册已在 CAD 施工图中完整注写，并已单独导出至 {xlsx_ref}，本报告不再冗余罗列，聚焦规范、荷载、抗震、图面冲突与改造设计指导。"
        )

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

    load_cfg = ir.get("load_analysis") or {}
    seis_cfg = ir.get("seismic_assessment") or {}
    if load_cfg or seis_cfg:
        lines += ["", "## 三、荷载复核与抗震专项评估"]
        if load_cfg:
            lines.append("### 3.1 荷载取值对比与使用功能变更复核")
            if load_cfg.get("summary"):
                lines.append(f"> **荷载总体判别**：{load_cfg['summary']}")
            l_items = load_cfg.get("items") or []
            if l_items:
                lines += [
                    "| 荷载类别 / 房间与部位 | 原设计取值（原规范/实注） | 现行 GB 55001-2021 要求 | 风险等级 | 改造荷载控制与复核建议 |",
                    "| :--- | :--- | :--- | :---: | :--- |",
                ]
                for it in l_items:
                    lbl, _ = risk_badge(it.get("risk", "medium"))
                    lines.append(
                        f"| **{_md_cell(it.get('category', ''))}** | {_md_cell(it.get('original', ''))} | {_md_cell(it.get('current', ''))} | {lbl} | {_md_cell(it.get('advice', ''))} |"
                    )
            lines.append("")
        if seis_cfg:
            lines.append("### 3.2 抗震设防、结构体系与薄弱环节专项评估")
            if seis_cfg.get("summary"):
                lines.append(f"> **抗震总体研判**：{seis_cfg['summary']}")
            s_items = seis_cfg.get("items") or []
            if s_items:
                lines += [
                    "| 抗震核查维度 | 现状实录与构造特征 | 规范/鉴定对标判别 | 风险等级 | 抗震加固与抗震措施建议 |",
                    "| :--- | :--- | :--- | :---: | :--- |",
                ]
                for it in s_items:
                    lbl, _ = risk_badge(it.get("risk", "medium"))
                    lines.append(
                        f"| **{_md_cell(it.get('dimension', ''))}** | {_md_cell(it.get('status', ''))} | {_md_cell(it.get('code_check', ''))} | {lbl} | {_md_cell(it.get('action', ''))} |"
                    )
            lines.append("")

    dg = ir.get("design_guidance") or {}
    if dg:
        lines += ["", "## 四、设计改造、三维建模与现场检测实操建议（总工简报）"]
        if dg.get("executive_summary"):
            lines += [f"> **核心研判**：{dg['executive_summary']}", ""]
        if dg.get("structural_zones"):
            lines += [
                "### 4.1 分区域结构体系、传力路径与改造红线",
                "| 结构分区 / 轴号 | 结构体系与基础形式 | 楼屋盖特征 | 抗震薄弱点与严禁改动红线 |",
                "| :--- | :--- | :--- | :--- |",
            ]
            for z in dg["structural_zones"]:
                lines.append(
                    f"| **{_md_cell(z.get('zone', ''))}** | {_md_cell(z.get('system', ''))} | {_md_cell(z.get('floor_roof', ''))} | {_md_cell(z.get('redline', ''))} |"
                )
            lines.append("")
        if dg.get("modeling_guidance"):
            lines += [
                "### 4.2 三维结构计算建模实操参数（YJK / PKPM 前处理）",
                "| 建模控制项 | 推荐取值与建模操作 | 工程依据与避坑要点 |",
                "| :--- | :--- | :--- |",
            ]
            for m in dg["modeling_guidance"]:
                lines.append(
                    f"| **{_md_cell(m.get('topic', ''))}** | {_md_cell(m.get('action', ''))} | {_md_cell(m.get('rationale', ''))} |"
                )
            lines.append("")
        if dg.get("retrofit_strategies"):
            lines += [
                "### 4.3 分构件改造加固策略矩阵",
                "| 构件类别 | 典型现状短板 | 推荐加固工法 | 适用边界与施工避坑 |",
                "| :--- | :--- | :--- | :--- |",
            ]
            for rt in dg["retrofit_strategies"]:
                lines.append(
                    f"| **{_md_cell(rt.get('member', ''))}** | {_md_cell(rt.get('weakness', ''))} | {_md_cell(rt.get('methods', ''))} | {_md_cell(rt.get('caution', ''))} |"
                )
            lines.append("")
        if dg.get("field_investigation_checklist"):
            lines += [
                "### 4.4 改造前必做现场检测、抽检与开挖探坑清单",
                "| 优先级 | 检测部位 / 轴号 | 实测内容与检测方法 | 关联疑点 | 对设计与计算的影响 |",
                "| :---: | :--- | :--- | :---: | :--- |",
            ]
            for fi in dg["field_investigation_checklist"]:
                lines.append(
                    f"| **{_md_cell(fi.get('priority', 'P1'))}** | {_md_cell(fi.get('location', ''))} | {_md_cell(fi.get('method', ''))} | `{_md_cell(fi.get('ref_code', '-'))}` | {_md_cell(fi.get('impact', ''))} |"
                )
            lines.append("")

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

    lines += ["## 六、图纸表达不清晰、印章去色复原与注意事项（`CHECK_REVIEW`）"]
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
            "## 七、跨页缺图索引审计总表（零编造显性化）",
            "| 缺失图号 | 索引来源页 | 涉及构件/内容 | 对转绘与鉴定复核的影响 |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for mref in ir["missing_sheet_refs"]:
            lines.append(
                f"| **`{_md_cell(mref.get('expected_sheet', ''))}`** | {_md_cell(mref.get('found_on', ''))} | `{_md_cell(mref.get('ref_label', ''))}` | {_md_cell(mref.get('impact', ''))} |"
            )

    if include_rebar_tables:
        slab_tbls = _collect_orig_slab_rebar_tables(ir)
        if slab_tbls:
            lines += [
                "",
                "## 附表一、原图楼板钢筋编号配筋校对对照表（与原图编号一一对应）",
                "> 说明：CAD 板配筋平面图已按现行 22G101 平法直接注写实配钢筋规格与伸出长度；下表按各层原图编号顺序完整列出对应配筋。",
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
                "## 附表二、结构节点大样转绘清单",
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


def render_html(ir: dict, base_dir: Path, include_rebar_tables: bool = False, xlsx_name: str | None = None) -> str:
    meta = ir.get("project_meta", {})
    mat = ir.get("materials", {})
    esc = html.escape
    has_arch = _detect_has_arch(meta)
    proj_name = meta.get("project_name", "未命名工程")
    report_title = (
        f"{proj_name} — 既有结构规范演进、荷载抗震、图面审计与改造设计指导报告"
        if has_arch
        else f"{proj_name} — 既有结构规范演进、荷载抗震与结构审计指导报告"
    )
    diff_sec_title = (
        "五、建筑与结构不符及原设计自身问题（含并排原图证据截图）"
        if has_arch
        else "五、结构图内自相矛盾与原设计自身问题（含并排原图证据截图）"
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
        ratio_s = _rebar_ratio_note(r.get("fy_mpa"))
        ratio_html = f" <span style='font-size:12px;color:#475569;'>（{esc(ratio_s)}）</span>" if ratio_s else ""
        mat_rows.append(
            f"<tr><td>钢筋</td><td>原图 {esc(str(r.get('symbol_in_orig', '?')))} / TSSD <code>{esc(str(r.get('tssd_code', '')))}</code></td>"
            f"<td><strong>{esc(str(r.get('original_grade', 'UNKNOWN')))}</strong>{fy_part}</td><td>{warn}{ratio_html}</td></tr>"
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
        <div class="diff-card filterable-card" data-risk="{esc(str(d.get('risk', 'medium')).lower())}" data-diff-card="{code_id}" style="border-left: 5px solid {col};">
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
    rev_blocks = []
    for r_idx, r in enumerate(rev_list):
        r_code = str(r.get("code", f"REV-{r_idx + 1}"))
        r_loc = str(r.get("location_grid", "全局"))
        r_issue = str(r.get("issue", ""))
        r_val = str(r.get("resolved_value") or "")
        r_cat = str(r.get("category") or "")
        r_risk = str(r.get("risk") or "")
        c1_uri = img_to_data_uri(r.get("crop"), base_dir)
        c2_uri = img_to_data_uri(r.get("crop_after"), base_dir)
        if c1_uri or c2_uri:
            rlbl, rcol = risk_badge(r_risk or "medium")
            pair_cls = "img-pair" if (c1_uri and c2_uri) else "img-pair single"
            r_imgs = f"<div class='{pair_cls}'>"
            if c1_uri:
                c1_cap = esc(str(r.get("crop_caption") or "原图存疑局部截图"))
                r_imgs += f"<figure><figcaption>{c1_cap}</figcaption><img src='{c1_uri}' alt='rev_crop_1'/></figure>"
            if c2_uri:
                c2_cap = esc(str(r.get("crop_after_caption") or "去章/对照复原截图"))
                r_imgs += f"<figure><figcaption>{c2_cap}</figcaption><img src='{c2_uri}' alt='rev_crop_2'/></figure>"
            r_imgs += "</div>"
            cat_badge = f"<span class='pill pill-blue'>{esc(r_cat)}</span>" if r_cat else ""
            rev_blocks.append(f"""
        <div class="diff-card rev-card filterable-card" data-risk="{esc(str(r_risk or 'medium').lower())}" style="border-left: 5px solid {rcol};">
          <div class="diff-header">
            <span class="pill" style="background:{rcol}">{rlbl}</span>
            {cat_badge}
            <strong>[{esc(r_code)}] {esc(r_loc)}</strong>
          </div>
          <div class="diff-body">
            <p><strong>图面疑点 / 注意事项：</strong>{esc(r_issue)}</p>
            {r_imgs}
            <div class="decision-bar">
              <span>核实/拍板结论：</span>
              <input type="text" class="rev-input" style="flex:1;min-width:260px;" data-rev-idx="{r_idx}" data-rev-code="{esc(r_code)}" value="{esc(r_val)}" placeholder="输入现场核实/拍板值（留空则保留 CHECK_REVIEW）"/>
            </div>
          </div>
        </div>""")
        else:
            rev_blocks.append(
                f"<li class='rev-row'><strong>[{esc(r_code)}]</strong> "
                f"({esc(r_loc)}) {esc(r_issue)} "
                f"<span class='rev-edit'><input type='text' class='rev-input' data-rev-idx='{r_idx}' "
                f"data-rev-code='{esc(r_code)}' "
                f"value='{esc(r_val)}' placeholder='输入现场核实/拍板值（留空则保留 CHECK_REVIEW）'/></span></li>"
            )
    if not rev_blocks:
        rev_section_body = "<ul><li>当前无未决存疑项。</li></ul>"
    elif any("rev-card" in b for b in rev_blocks):
        cards_part = "".join(b for b in rev_blocks if "rev-card" in b)
        list_part = "".join(b for b in rev_blocks if "rev-card" not in b)
        rev_section_body = cards_part + (f"<ul>{list_part}</ul>" if list_part else "")
    else:
        rev_section_body = f"<ul>{''.join(rev_blocks)}</ul>"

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
  <section id="sec-missing">
    <h2>七、跨页缺图索引审计总表（零编造红线显性化）</h2>
    <p style="color:#991b1b;font-size:13.5px;margin-top:0;">下列原图索引指向档案中缺失的图纸页：CAD 施工图严格遵守「零编造」原则，仅保留经实测闭合的几何定位并在图面显性标示 <code>[待补:缺XX]</code> 与 <code>CHECK_REVIEW</code> 红云线，严禁凭空假定配筋。</p>
    <table>
      <thead><tr><th style="width:16%">缺失图号</th><th style="width:18%">索引来源页</th><th style="width:24%">涉及构件 / 索引号</th><th>对转绘与加固复核的影响</th></tr></thead>
      <tbody>{m_rows}</tbody>
    </table>
  </section>"""

    slab_tbl_sec_html = ""
    if include_rebar_tables:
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
  <section id="sec-slabtbl">
    <h2>附表一、原图楼板钢筋编号配筋校对对照表（与原图编号一一对应）</h2>
    <p style="font-size:13.5px;color:#334155;margin-top:0;">CAD 板配筋平面图已按现行 22G101 平法直接注写实配钢筋规格与长度；下表按原图编号顺序逐层汇总。</p>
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
        fn_html = "".join(f"<p style='margin:4px 0;font-size:12.5px;color:#475569;'>{esc(str(fn))}</p>" for fn in (story_tbl.get("footnotes") or story_tbl.get("notes") or []))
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
    if include_rebar_tables:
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
                "<section id='sec-details'><h2>附表二、结构节点大样转绘清单</h2>"
                "<table><thead><tr><th>编号</th><th>详图名称</th><th style='text-align:center'>比例</th><th>主要配筋与标高标注摘要</th></tr></thead>"
                f"<tbody>{''.join(d_trs)}</tbody></table></section>"
            )

    inv_rows_h, inv_tot_h = _collect_floor_inventory(ir)
    inv_tbl_html = ""
    if inv_rows_h:
        inv_trs = []
        for r in inv_rows_h:
            fnd_s = f"{r['strips']} / {r['isos']}" if (r["strips"] or r["isos"]) else "-"
            inv_trs.append(
                f"<tr><td><strong>{esc(str(r['name']))}</strong></td><td style='text-align:center'><code>{esc(str(r['elev']))}</code></td>"
                f"<td style='text-align:center'>{r['rc_cols']}</td><td style='text-align:center'>{r['gz_cols']}</td>"
                f"<td style='text-align:center'>{r['walls']} ({r['wall_openings']})</td><td style='text-align:center'>{r['beams']}</td>"
                f"<td style='text-align:center'>{r['cip_slabs']}</td><td style='text-align:center'>{r['ykb_slabs']}</td>"
                f"<td style='text-align:center'>{r['openings']}</td><td style='text-align:center'>{esc(fnd_s)}</td></tr>"
            )
        inv_trs.append(
            f"<tr style='background:#eef2ff;font-weight:700;'><td>全楼合计</td><td style='text-align:center'>-</td>"
            f"<td style='text-align:center'>{inv_tot_h['rc_cols']}</td><td style='text-align:center'>{inv_tot_h['gz_cols']}</td>"
            f"<td style='text-align:center'>{inv_tot_h['walls']} ({inv_tot_h['wall_openings']})</td><td style='text-align:center'>{inv_tot_h['beams']}</td>"
            f"<td style='text-align:center'>{inv_tot_h['cip_slabs']}</td><td style='text-align:center'>{inv_tot_h['ykb_slabs']}</td>"
            f"<td style='text-align:center'>{inv_tot_h['openings']}</td><td style='text-align:center'>{inv_tot_h['strips']} / {inv_tot_h['isos']}</td></tr>"
        )
        xlsx_note_h = (
            f"<code>{esc(xlsx_name)}</code>"
            if xlsx_name
            else "独立配套 Excel 清册（<code>*_member_rebar_tables.xlsx</code>）"
        )
        inv_tbl_html = f"""
    <h3 style="margin:20px 0 8px;color:#1e3a8a;">全楼结构构件定量统计总览（IR 自动统计，可直接对照建模体量）</h3>
    <table>
      <thead><tr><th>楼层</th><th style="text-align:center">结构标高(m)</th><th style="text-align:center">框架柱</th><th style="text-align:center">构造柱</th><th style="text-align:center">墙段(洞口)</th><th style="text-align:center">梁</th><th style="text-align:center">现浇板</th><th style="text-align:center">预制YKB</th><th style="text-align:center">开洞/梯</th><th style="text-align:center">基础(条/独)</th></tr></thead>
      <tbody>{"".join(inv_trs)}</tbody>
    </table>
    <p style="font-size:13px;color:#475569;margin:8px 0 0;">注：逐层梁板编号、板支座负筋、柱表及基础大样配筋清册已在 CAD 施工图中完整注写，并已单独导出至 {xlsx_note_h}，本报告不再冗余罗列。</p>"""

    load_cfg = ir.get("load_analysis") or {}
    seis_cfg = ir.get("seismic_assessment") or {}
    load_seismic_sec_html = ""
    ls_parts = []
    if load_cfg:
        l_sub = ['<h3 style="margin:12px 0 8px;color:#1e3a8a;">3.1 荷载取值对比与使用功能变更复核</h3>']
        if load_cfg.get("summary"):
            l_sub.append(f'<div class="exec-callout" style="border-left-color:#0284c7;background:#f0f9ff;"><strong>【荷载总体判别】</strong>{esc(str(load_cfg["summary"]))}</div>')
        l_trs = []
        for it in (load_cfg.get("items") or []):
            llbl, lcol = risk_badge(it.get("risk", "medium"))
            l_trs.append(
                f"<tr><td><strong>{esc(str(it.get('category', '')))}</strong></td>"
                f"<td>{esc(str(it.get('original', '')))}</td>"
                f"<td>{esc(str(it.get('current', '')))}</td>"
                f"<td><span class='pill' style='background:{lcol}'>{llbl}</span></td>"
                f"<td>{esc(str(it.get('advice', '')))}</td></tr>"
            )
        if l_trs:
            l_sub.append(
                '<table><thead><tr><th style="width:17%">荷载类别 / 部位</th><th style="width:21%">原设计取值（原规范/实注）</th>'
                '<th style="width:22%">现行 GB 55001-2021 要求</th><th style="width:9%">风险</th><th>改造荷载控制与复核建议</th></tr></thead>'
                f'<tbody>{"".join(l_trs)}</tbody></table>'
            )
        ls_parts.append("".join(l_sub))
    if seis_cfg:
        s_sub = ['<h3 style="margin:20px 0 8px;color:#1e3a8a;">3.2 抗震设防、结构体系与薄弱环节专项评估</h3>']
        if seis_cfg.get("summary"):
            s_sub.append(f'<div class="exec-callout" style="border-left-color:#dc2626;background:#fef2f2;color:#7f1d1d;"><strong>【抗震总体研判】</strong>{esc(str(seis_cfg["summary"]))}</div>')
        s_trs = []
        for it in (seis_cfg.get("items") or []):
            slbl, scol = risk_badge(it.get("risk", "medium"))
            s_trs.append(
                f"<tr><td><strong>{esc(str(it.get('dimension', '')))}</strong></td>"
                f"<td>{esc(str(it.get('status', '')))}</td>"
                f"<td>{esc(str(it.get('code_check', '')))}</td>"
                f"<td><span class='pill' style='background:{scol}'>{slbl}</span></td>"
                f"<td>{esc(str(it.get('action', '')))}</td></tr>"
            )
        if s_trs:
            s_sub.append(
                '<table><thead><tr><th style="width:17%">抗震核查维度</th><th style="width:23%">现状实录与构造特征</th>'
                '<th style="width:22%">规范 / 鉴定对标判别</th><th style="width:9%">风险</th><th>抗震加固与抗震措施建议</th></tr></thead>'
                f'<tbody>{"".join(s_trs)}</tbody></table>'
            )
        ls_parts.append("".join(s_sub))
    if ls_parts:
        load_seismic_sec_html = f"""
  <section id="sec-load-seismic">
    <h2>三、荷载复核与抗震专项评估（直接指导鉴定计算与抗震措施）</h2>
    {"".join(ls_parts)}
  </section>"""

    dg = ir.get("design_guidance") or {}
    guidance_sec_html = ""
    field_sec_html = ""
    if dg:
        g_parts = []
        if dg.get("executive_summary"):
            g_parts.append(
                f'<div class="exec-callout"><strong>【总工核心研判与设计总路线】</strong>{esc(str(dg["executive_summary"]))}</div>'
            )
        if dg.get("structural_zones"):
            z_trs = "".join(
                f"<tr><td><strong>{esc(str(z.get('zone', '')))}</strong></td>"
                f"<td>{esc(str(z.get('system', '')))}</td>"
                f"<td>{esc(str(z.get('floor_roof', '')))}</td>"
                f"<td style='color:#991b1b;'>{esc(str(z.get('redline', '')))}</td></tr>"
                for z in dg["structural_zones"]
            )
            g_parts.append(f"""
    <h3 style="margin:16px 0 8px;color:#1e3a8a;">4.1 分区域结构体系、传力路径与严禁改动红线</h3>
    <table>
      <thead><tr><th style="width:18%">结构分区 / 轴号</th><th style="width:24%">结构体系与基础形式</th><th style="width:22%">楼屋盖特征</th><th>抗震薄弱点与改造红线</th></tr></thead>
      <tbody>{z_trs}</tbody>
    </table>""")
        if dg.get("modeling_guidance"):
            m_cards = "".join(
                f"<div class='guide-card'><div class='guide-title'>{esc(str(m.get('topic', '')))}</div>"
                f"<p><strong>实操取值：</strong>{esc(str(m.get('action', '')))}</p>"
                f"<p class='guide-why'><strong>依据与避坑：</strong>{esc(str(m.get('rationale', '')))}</p></div>"
                for m in dg["modeling_guidance"]
            )
            g_parts.append(f"""
    <h3 style="margin:18px 0 8px;color:#1e3a8a;">4.2 三维计算建模实操指南（对接 YJK / PKPM 前处理）</h3>
    <div class="guide-grid">{m_cards}</div>""")
        if dg.get("retrofit_strategies"):
            r_trs = "".join(
                f"<tr><td><strong>{esc(str(rt.get('member', '')))}</strong></td>"
                f"<td>{esc(str(rt.get('weakness', '')))}</td>"
                f"<td style='color:#1e3a8a;font-weight:500;'>{esc(str(rt.get('methods', '')))}</td>"
                f"<td>{esc(str(rt.get('caution', '')))}</td></tr>"
                for rt in dg["retrofit_strategies"]
            )
            g_parts.append(f"""
    <h3 style="margin:18px 0 8px;color:#1e3a8a;">4.3 分构件改造加固策略参考矩阵</h3>
    <table>
      <thead><tr><th style="width:16%">构件类别</th><th style="width:24%">典型现状短板</th><th style="width:28%">推荐加固工法</th><th>适用边界与施工避坑</th></tr></thead>
      <tbody>{r_trs}</tbody>
    </table>""")
        if g_parts:
            guidance_sec_html = f"""
  <section id="sec-guidance">
    <h2>四、设计改造、三维计算建模与加固实操建议（总工简报）</h2>
    {"".join(g_parts)}
  </section>"""
        if dg.get("field_investigation_checklist"):
            fi_trs = []
            for fi_idx, fi in enumerate(dg["field_investigation_checklist"]):
                plbl, pcol = _priority_badge(fi.get("priority", "P1"))
                fi_trs.append(
                    f"<tr><td style='text-align:center'><input type='checkbox' class='field-chk' data-fi='{fi_idx}' style='transform:scale(1.2);cursor:pointer;'/></td>"
                    f"<td><span class='pill' style='background:{pcol}'>{esc(plbl)}</span></td>"
                    f"<td><strong>{esc(str(fi.get('location', '')))}</strong></td>"
                    f"<td>{esc(str(fi.get('method', '')))}</td>"
                    f"<td style='text-align:center'><code>{esc(str(fi.get('ref_code', '-')))}</code></td>"
                    f"<td>{esc(str(fi.get('impact', '')))}</td></tr>"
                )
            field_sec_html = f"""
  <section id="sec-field">
    <h2>4.4 改造前必做现场检测、抽检与开挖探坑行动清单（可勾选核销）</h2>
    <p style="font-size:13.5px;color:#475569;margin-top:0;">按 <code>P0</code>（建模/方案阻塞项）→ <code>P1</code>（施工图前必测）→ <code>P2</code>（常规复核）排序，建议直接打印或发给检测单位按项执行。</p>
    <table>
      <thead><tr><th style="width:5%;text-align:center">完成</th><th style="width:15%">优先级</th><th style="width:18%">检测部位 / 轴号</th><th style="width:26%">实测内容与检测方法</th><th style="width:10%;text-align:center">关联疑点</th><th>对设计与计算的影响</th></tr></thead>
      <tbody>{"".join(fi_trs)}</tbody>
    </table>
  </section>"""

    high_risk_cnt = (
        sum(1 for x in code_items if str(x.get("risk", "")).lower() == "high")
        + sum(1 for x in (load_cfg.get("items") or []) if str(x.get("risk", "")).lower() == "high")
        + sum(1 for x in (seis_cfg.get("items") or []) if str(x.get("risk", "")).lower() == "high")
        + sum(1 for x in (ir.get("arch_struct_diffs") or []) if str(x.get("risk", "")).lower() == "high")
        + sum(1 for x in rev_list if str(x.get("risk", "")).lower() == "high")
    )
    total_elems = (
        inv_tot_h["rc_cols"] + inv_tot_h["gz_cols"] + inv_tot_h["walls"]
        + inv_tot_h["beams"] + inv_tot_h["cip_slabs"] + inv_tot_h["ykb_slabs"]
        + inv_tot_h["strips"] + inv_tot_h["isos"]
    )
    embedded_img_cnt = (
        sum(1 for d in (ir.get("arch_struct_diffs") or []) if d.get("arch_crop"))
        + sum(1 for d in (ir.get("arch_struct_diffs") or []) if d.get("struct_crop"))
        + sum(1 for r in rev_list if r.get("crop"))
        + sum(1 for r in rev_list if r.get("crop_after"))
    )
    kpi_html = f"""
  <div class="kpi-grid">
    <div class="kpi-card"><div class="kpi-val">{len(ir.get('floors') or [])} 层</div><div class="kpi-lbl">已转绘结构层（含基础）</div></div>
    <div class="kpi-card"><div class="kpi-val">{total_elems:,}</div><div class="kpi-lbl">构件总量（清册见独立 Excel）</div></div>
    <div class="kpi-card kpi-danger"><div class="kpi-val">{high_risk_cnt} 项</div><div class="kpi-lbl">高风险项（规范/荷载/抗震/冲突）</div></div>
    <div class="kpi-card kpi-warn"><div class="kpi-val">{len(ir.get('arch_struct_diffs') or [])} / {len(rev_list)}</div><div class="kpi-lbl">建结与原设计问题 / 不清与注意事项</div></div>
    <div class="kpi-card"><div class="kpi-val">{len(ir.get('missing_sheet_refs') or [])} 处</div><div class="kpi-lbl">跨页缺图索引（零编造显性化）</div></div>
    <div class="kpi-card kpi-ok"><div class="kpi-val">{embedded_img_cnt} 张</div><div class="kpi-lbl">内嵌高清原图/去章对比截图</div></div>
  </div>
  <nav class="quick-nav">
    <a href="#sec-overview">一、概况与材料</a>
    <a href="#sec-code">二、新旧规范</a>
    {"<a href='#sec-load-seismic'>三、荷载与抗震</a>" if load_seismic_sec_html else ""}
    {"<a href='#sec-guidance'>四、设计建模建议</a>" if guidance_sec_html else ""}
    {"<a href='#sec-field'>现场检测探坑</a>" if field_sec_html else ""}
    <a href="#sec-diff">五、建结不符与原设计问题</a>
    <a href="#sec-rev">六、图纸不清与注意事项</a>
    {"<a href='#sec-missing'>七、缺图索引</a>" if missing_sec_html else ""}
    {"<a href='#sec-slabtbl'>附表·板编号</a>" if slab_tbl_sec_html else ""}
    {"<a href='#sec-details'>附表·大样</a>" if details_sec_html else ""}
  </nav>"""

    notes_hi = meta.get("general_notes_highlights") or []
    notes_hi_html = ""
    if notes_hi:
        nh_items = "".join(f"<li>{esc(str(x))}</li>" for x in notes_hi)
        notes_hi_html = f"""
    <div style="background:#f0f9ff;border:1px solid #bae6fd;color:#0c4a6e;padding:12px 16px;border-radius:8px;margin-top:12px;font-size:13.5px;">
      <strong>【原图结构设计总说明关键设计参数摘录】</strong>
      <ul style="margin:6px 0 0 18px;padding:0;">{nh_items}</ul>
    </div>"""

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
  .img-pair.single {{ grid-template-columns:1fr; max-width:760px; }}
  .img-pair figure {{ margin:0; border:1px solid var(--border); border-radius:6px; overflow:hidden; background:#0f172a; }}
  .img-pair figcaption {{ background:#1e293b; color:#e2e8f0; font-size:12px; padding:6px 10px; }}
  .img-pair img {{ width:100%; display:block; max-height:420px; object-fit:contain; background:#fff; cursor:zoom-in; }}
  .decision-bar {{ margin-top:12px; padding:10px 14px; background:#f8fafc; border-radius:6px; display:flex; flex-wrap:wrap; gap:14px; align-items:center; font-size:13.5px; }}
  .decision-bar label {{ cursor:pointer; }}
  .decision-note {{ flex:1; min-width:220px; padding:5px 9px; border:1px solid #cbd5e1; border-radius:5px; font-size:13px; }}
  .rev-row {{ margin:8px 0; }}
  .rev-edit {{ display:inline-block; margin-left:8px; }}
  .rev-input {{ width:320px; max-width:90vw; padding:4px 8px; border:1px solid #cbd5e1; border-radius:5px; font-size:12.5px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(175px,1fr)); gap:12px; margin-bottom:18px; }}
  .kpi-card {{ background:#fff; border:1px solid var(--border); border-radius:10px; padding:14px 16px; box-shadow:0 1px 2px rgba(0,0,0,.04); border-top:3px solid #2563eb; }}
  .kpi-card.kpi-danger {{ border-top-color:#dc2626; }} .kpi-card.kpi-danger .kpi-val {{ color:#dc2626; }}
  .kpi-card.kpi-warn {{ border-top-color:#d97706; }} .kpi-card.kpi-warn .kpi-val {{ color:#b45309; }}
  .kpi-card.kpi-ok {{ border-top-color:#059669; }} .kpi-card.kpi-ok .kpi-val {{ color:#047857; }}
  .kpi-val {{ font-size:22px; font-weight:700; color:#0f172a; line-height:1.2; }}
  .kpi-lbl {{ font-size:12px; color:var(--muted); margin-top:4px; }}
  .quick-nav {{ position:sticky; top:0; z-index:90; background:rgba(255,255,255,.96); backdrop-filter:blur(6px); border:1px solid var(--border); border-radius:9px; padding:9px 14px; margin-bottom:20px; display:flex; flex-wrap:wrap; gap:8px; box-shadow:0 2px 8px rgba(15,23,42,.06); }}
  .quick-nav a {{ text-decoration:none; color:#1e3a8a; background:#eff6ff; padding:5px 11px; border-radius:6px; font-size:12.5px; font-weight:600; }}
  .quick-nav a:hover {{ background:#dbeafe; }}
  .exec-callout {{ background:#eff6ff; border-left:5px solid #1d4ed8; padding:14px 18px; border-radius:6px; font-size:14px; color:#1e293b; margin-bottom:14px; }}
  .guide-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:14px; margin-top:10px; }}
  .guide-card {{ background:#f8fafc; border:1px solid var(--border); border-left:4px solid #2563eb; border-radius:8px; padding:12px 15px; font-size:13.5px; }}
  .guide-title {{ font-weight:700; color:#1e3a8a; margin-bottom:6px; font-size:14.5px; }}
  .guide-card p {{ margin:5px 0; }}
  .guide-why {{ color:#475569; font-size:13px; }}
  .filter-bar {{ display:flex; align-items:center; gap:8px; margin-bottom:12px; flex-wrap:wrap; font-size:13px; }}
  .filter-btn {{ border:1px solid #cbd5e1; background:#fff; color:#334155; padding:4px 12px; border-radius:999px; cursor:pointer; font-size:12.5px; font-weight:600; }}
  .filter-btn.active {{ background:#1e3a8a; color:#fff; border-color:#1e3a8a; }}
  .lightbox {{ display:none; position:fixed; inset:0; z-index:9999; background:rgba(15,23,42,.92); align-items:center; justify-content:center; flex-direction:column; padding:24px; cursor:zoom-out; }}
  .lightbox.open {{ display:flex; }}
  .lightbox img {{ max-width:94vw; max-height:84vh; object-fit:contain; border-radius:6px; box-shadow:0 12px 40px rgba(0,0,0,.6); background:#fff; }}
  .lightbox-cap {{ color:#f1f5f9; font-size:14px; margin-top:12px; text-align:center; max-width:90vw; }}
  .export-toolbar {{ position:sticky; bottom:12px; z-index:99; background:#0f172a; color:#f8fafc; padding:12px 18px; border-radius:10px; display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; box-shadow:0 8px 24px rgba(15,23,42,.25); margin-top:20px; font-size:13px; }}
  .export-toolbar button {{ border:none; border-radius:6px; padding:8px 14px; font-weight:600; cursor:pointer; font-size:13px; }}
  .btn-primary {{ background:#2563eb; color:#fff; }}
  .btn-primary:hover {{ background:#1d4ed8; }}
  .btn-ghost {{ background:#334155; color:#e2e8f0; }}
  .btn-ghost:hover {{ background:#475569; }}
  @media print {{ body {{ padding:0; background:#fff; }} section {{ box-shadow:none; break-inside:avoid; }} .export-toolbar, .quick-nav, .filter-bar, .lightbox {{ display:none !important; }} }}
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
  {kpi_html}

  <section id="sec-overview">
    <h2>一、原设计概况、材料保真与全楼构件体量汇总</h2>
    <p><strong>结构体系：</strong>{esc(str(meta.get('structural_system_cn') or meta.get('structural_system') or '未注明（待核实）'))}；<strong>抗震参数：</strong>{esc(_format_seismic_summary(meta))}。</p>
    {notes_hi_html}
    <table>
      <thead><tr><th>材料类别</th><th>适用部位 / 符号</th><th>原设计标注</th><th>等效换算、强度折算比与安全提示</th></tr></thead>
      <tbody>{"".join(mat_rows)}</tbody>
    </table>
    {story_tbl_html}
    {inv_tbl_html}
    {legacy_note_html}
  </section>

  <section id="sec-code">
    <h2>二、新旧规范演进对比（按 {esc(str(cls_desc))} 对标）</h2>
    {code_body_html}
  </section>
  {load_seismic_sec_html}
  {guidance_sec_html}
  {field_sec_html}

  <section id="sec-diff">
    <h2>{esc(diff_sec_title)}</h2>
    <div class="filter-bar"><span>按风险筛选：</span><button type="button" class="filter-btn active" onclick="filterCards('sec-diff','all',this)">全部</button><button type="button" class="filter-btn" onclick="filterCards('sec-diff','high',this)">仅看高风险</button><button type="button" class="filter-btn" onclick="filterCards('sec-diff','other',this)">中/低风险</button><span style="margin-left:auto;color:#64748b;font-size:12px;">提示：点击任意截图可全屏放大核对细节</span></div>
    {diff_body_html}
  </section>

  <section id="sec-rev">
    <h2>六、图纸表达不清晰、印章去色复原与注意事项（<code>CHECK_REVIEW</code>）</h2>
    <div class="filter-bar"><span>按风险筛选：</span><button type="button" class="filter-btn active" onclick="filterCards('sec-rev','all',this)">全部</button><button type="button" class="filter-btn" onclick="filterCards('sec-rev','high',this)">仅看高风险</button><button type="button" class="filter-btn" onclick="filterCards('sec-rev','other',this)">中/低风险</button><span style="margin-left:auto;color:#64748b;font-size:12px;">提示：点击任意截图可全屏放大核对细节</span></div>
    {rev_section_body}
  </section>
  {missing_sec_html}
  {slab_tbl_sec_html}
  {details_sec_html}
  <div class="lightbox" id="imgLightbox" onclick="closeLightbox()"><img id="lightboxImg" src="" alt="zoom"/><div class="lightbox-cap" id="lightboxCap"></div></div>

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

  window.filterCards = function(secId, mode, btn) {{
    const sec = document.getElementById(secId);
    if (!sec) return;
    sec.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
    if (btn) btn.classList.add('active');
    sec.querySelectorAll('.filterable-card').forEach(c => {{
      const rk = (c.dataset.risk || 'medium').toLowerCase();
      const show = (mode === 'all') || (mode === 'high' && rk === 'high') || (mode === 'other' && rk !== 'high');
      c.style.display = show ? '' : 'none';
    }});
  }};

  window.closeLightbox = function() {{
    const lb = document.getElementById('imgLightbox');
    if (lb) lb.classList.remove('open');
  }};

  document.addEventListener('click', e => {{
    if (e.target && e.target.matches('.img-pair img')) {{
      const lb = document.getElementById('imgLightbox');
      const im = document.getElementById('lightboxImg');
      const cap = document.getElementById('lightboxCap');
      if (lb && im) {{
        im.src = e.target.src;
        const fc = e.target.closest('figure') && e.target.closest('figure').querySelector('figcaption');
        if (cap) cap.textContent = fc ? fc.textContent : '';
        lb.classList.add('open');
      }}
    }}
  }});
  document.addEventListener('keydown', e => {{ if (e.key === 'Escape') window.closeLightbox(); }});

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
    parser = argparse.ArgumentParser(
        description="Render P1.5 Markdown & self-contained HTML engineering audit report (+ optional standalone member/rebar Excel)"
    )
    parser.add_argument("ir_json")
    parser.add_argument("--out-html", required=True)
    parser.add_argument("--out-md", required=True)
    parser.add_argument("--out-xlsx", default=None, help="Optional standalone Excel (.xlsx) path for beam/slab/column/foundation rebar tables")
    parser.add_argument("--include-rebar-tables", action="store_true", help="Also embed slab rebar numbering & detail tables inside the report (default off)")
    args = parser.parse_args()

    ir_path = Path(args.ir_json)
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
    base_dir = ir_path.parent
    xlsx_name = Path(args.out_xlsx).name if args.out_xlsx else None

    md_text = render_markdown(ir, include_rebar_tables=args.include_rebar_tables, xlsx_name=xlsx_name)
    Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_md).write_text(md_text, encoding="utf-8")
    print(f"[report-md] -> {args.out_md}")

    html_text = render_html(ir, base_dir, include_rebar_tables=args.include_rebar_tables, xlsx_name=xlsx_name)
    Path(args.out_html).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_html).write_text(html_text, encoding="utf-8")
    print(f"[report-html] -> {args.out_html}")

    if args.out_xlsx:
        out_xlsx = export_member_rebar_excel(ir, Path(args.out_xlsx))
        print(f"[report-xlsx] -> {out_xlsx}")


if __name__ == "__main__":
    main()
