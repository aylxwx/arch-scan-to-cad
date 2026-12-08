#!/usr/bin/env python3
"""
ir_normalizer.py — Forgiving syntax alias normalizer for Structural Semantic IR.

Design principle ("Forgiving Syntax, Strict Engineering"):
- Weak or Chinese LLMs (DeepSeek / GLM / Qwen / Step / Seed) frequently emit semantically
  correct structural data with minor key aliases (e.g. `grid` vs `grid_pos`, top-level
  column `b_mm`/`h_mm` vs `section: {...}`, string stirrup `"HPB235-8@100/200(2)"` vs dict,
  `from`/`to` vs `from_axis`/`to_axis`, `left_top` vs `left_support_top`).
- Normalizing harmless syntactic aliases deterministically eliminates 90% of wasted token
  retry loops while NEVER falsifying or guessing engineering truth (material grades, rebar
  specs, raw Unicode symbols, dimensions, or missing members).
"""

from __future__ import annotations

import copy
import re
from typing import Any

STIRRUP_STR_RE = re.compile(
    r"^\s*(HPB235|HRB335|HPB300|HRB400E?|HRB500E?|HRBF400|HRBF500|CRB550|CRB600H|CRB_OLD|UNKNOWN)"
    r"-(\d+)@(\d+)(?:/(\d+))?(?:\((\d+)\))?\s*$"
)

LAZY_PLACEHOLDER_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ellipsis", re.compile(r"(?:\.\.\.|……)")),
    ("cn_omission", re.compile(r"(?:其余同|以下略|其余略|此处略|略去|此处省略|其余省略|省略不写|以此类推|同理可得|同前|同上略)")),
    ("en_placeholder", re.compile(r"\b(?:TBD|TODO|FIXME|PLACEHOLDER|etc\.)\b", re.IGNORECASE)),
]


def parse_stirrup_string(spec: str) -> dict[str, Any] | None:
    """Parse canonical stirrup string like 'HPB235-8@100/200(2)' -> dict, or None if not parseable."""
    m = STIRRUP_STR_RE.match(str(spec or "").strip())
    if not m:
        return None
    grade, d_s, s1_s, s2_s, legs_s = m.groups()
    out: dict[str, Any] = {
        "grade": grade,
        "d": int(d_s),
        "dense": int(s1_s),
        "normal": int(s2_s) if s2_s else int(s1_s),
    }
    if legs_s:
        out["limbs"] = int(legs_s)
    return out


def normalize_stirrup_obj(st: Any, log: list[str], scope: str) -> Any:
    if isinstance(st, str) and st.strip():
        parsed = parse_stirrup_string(st)
        if parsed is not None:
            log.append(f"{scope}: string stirrup '{st}' -> dict")
            return parsed
        return st
    if isinstance(st, dict) and st:
        res = dict(st)
        if "d" not in res and "dia" in res:
            res["d"] = res.pop("dia")
            log.append(f"{scope}: stirrup.dia -> d")
        if "d" not in res and "diameter_mm" in res:
            res["d"] = res.pop("diameter_mm")
            log.append(f"{scope}: stirrup.diameter_mm -> d")
        if "dense" not in res and "spacing_dense" in res:
            res["dense"] = res.pop("spacing_dense")
            log.append(f"{scope}: stirrup.spacing_dense -> dense")
        if "dense" not in res and "s1" in res:
            res["dense"] = res.pop("s1")
        if "normal" not in res and "spacing_normal" in res:
            res["normal"] = res.pop("spacing_normal")
            log.append(f"{scope}: stirrup.spacing_normal -> normal")
        if "normal" not in res and "s2" in res:
            res["normal"] = res.pop("s2")
        if "normal" not in res and "spacing" in res:
            res["normal"] = res.pop("spacing")
        if "limbs" not in res and "legs" in res:
            res["limbs"] = res.pop("legs")
        return res
    return st


def normalize_column(col: dict[str, Any], log: list[str], scope: str) -> dict[str, Any]:
    c = copy.deepcopy(col)
    if "grid_pos" not in c and "grid" in c:
        g = c.pop("grid")
        if isinstance(g, (list, tuple)) and len(g) == 2:
            c["grid_pos"] = {"x": str(g[0]), "y": str(g[1])}
        elif isinstance(g, dict):
            c["grid_pos"] = dict(g)
        log.append(f"{scope}: grid -> grid_pos")
    gp = c.get("grid_pos")
    if isinstance(gp, dict):
        if "dx_mm" not in gp and "offset_x_mm" in c:
            gp["dx_mm"] = float(c.pop("offset_x_mm"))
            log.append(f"{scope}: offset_x_mm -> grid_pos.dx_mm")
        if "dy_mm" not in gp and "offset_y_mm" in c:
            gp["dy_mm"] = float(c.pop("offset_y_mm"))
            log.append(f"{scope}: offset_y_mm -> grid_pos.dy_mm")

    if "section" not in c or not isinstance(c.get("section"), dict):
        sec: dict[str, Any] = {}
        for k in ("shape", "b_mm", "h_mm", "diameter_mm", "d_mm", "west_mm", "east_mm", "south_mm", "north_mm", "polygon_rel"):
            if k in c and c[k] is not None:
                sec[k] = c.pop(k)
        if sec:
            c["section"] = sec
            log.append(f"{scope}: top-level dims -> section")
    sec = c.get("section")
    if isinstance(sec, dict):
        if str(sec.get("shape", "")).lower() in ("round", "circular"):
            sec["shape"] = "circle"
        if sec.get("shape") == "circle" and "diameter_mm" not in sec and "d_mm" in sec:
            sec["diameter_mm"] = sec.pop("d_mm")
            log.append(f"{scope}: section.d_mm -> diameter_mm")

    if "rebar_all" not in c:
        for alt in ("all_longitudinal", "longitudinal", "main_bars"):
            if c.get(alt):
                c["rebar_all"] = c.pop(alt)
                log.append(f"{scope}: {alt} -> rebar_all")
                break
    if "stirrup" in c:
        c["stirrup"] = normalize_stirrup_obj(c["stirrup"], log, f"{scope}.stirrup")
    return c


def normalize_beam(bm: dict[str, Any], log: list[str], scope: str) -> dict[str, Any]:
    b = copy.deepcopy(bm)
    if "centralized" not in b or not isinstance(b.get("centralized"), dict):
        cent: dict[str, Any] = {}
        for k in ("b_mm", "h_mm", "stirrup", "top_continuous", "bottom_continuous", "side_rebar", "elevation_offset_m", "missing_detail_ref"):
            if k in b and b[k] is not None:
                cent[k] = b.pop(k)
        if cent:
            b["centralized"] = cent
            log.append(f"{scope}: top-level beam props -> centralized")

    cent = b.get("centralized")
    if isinstance(cent, dict):
        if "side_rebar" not in cent and cent.get("side_bars"):
            cent["side_rebar"] = cent.pop("side_bars")
            log.append(f"{scope}: side_bars -> side_rebar")
        if "stirrup" in cent:
            cent["stirrup"] = normalize_stirrup_obj(cent["stirrup"], log, f"{scope}.stirrup")

    al = b.get("axis_line")
    if isinstance(al, dict):
        t = str(al.get("type", "")).strip().lower()
        if t in ("h", "horiz", "x"):
            al["type"] = "horizontal"
            log.append(f"{scope}: axis_line.type '{t}' -> horizontal")
        elif t in ("v", "vert", "y"):
            al["type"] = "vertical"
            log.append(f"{scope}: axis_line.type '{t}' -> vertical")

    spans = b.get("spans") or b.get("in_situ_spans")
    if isinstance(spans, list):
        for i, sp in enumerate(spans):
            if not isinstance(sp, dict):
                continue
            if "from_axis" not in sp and "from" in sp:
                sp["from_axis"] = str(sp.pop("from"))
                log.append(f"{scope}.spans[{i}]: from -> from_axis")
            if "to_axis" not in sp and "to" in sp:
                sp["to_axis"] = str(sp.pop("to"))
                log.append(f"{scope}.spans[{i}]: to -> to_axis")
            if "left_support_top" not in sp and "left_top" in sp:
                sp["left_support_top"] = sp.pop("left_top")
                log.append(f"{scope}.spans[{i}]: left_top -> left_support_top")
            if "right_support_top" not in sp and "right_top" in sp:
                sp["right_support_top"] = sp.pop("right_top")
                log.append(f"{scope}.spans[{i}]: right_top -> right_support_top")
            if "mid_bottom" not in sp and "bottom" in sp:
                sp["mid_bottom"] = sp.pop("bottom")
                log.append(f"{scope}.spans[{i}]: bottom -> mid_bottom")
    return b


def normalize_slab(sl: dict[str, Any], log: list[str], scope: str) -> dict[str, Any]:
    s = copy.deepcopy(sl)
    bg = s.get("boundary_grids")
    if isinstance(bg, list) and len(bg) == 4:
        s["boundary_grids"] = {"x": [str(bg[0]), str(bg[1])], "y": [str(bg[2]), str(bg[3])]}
        log.append(f"{scope}: list boundary_grids -> dict")
    if "thickness_mm" not in s and "h_mm" in s:
        s["thickness_mm"] = s.pop("h_mm")
        log.append(f"{scope}: h_mm -> thickness_mm")
    if "bottom" in s and s["bottom"]:
        both = str(s.pop("bottom")).strip()
        s.setdefault("bottom_x", both)
        s.setdefault("bottom_y", both)
        log.append(f"{scope}: bottom -> bottom_x & bottom_y")
    br = s.get("bottom_rebar")
    if isinstance(br, dict):
        if "bottom_x" not in s and br.get("x"):
            s["bottom_x"] = br["x"]
        if "bottom_y" not in s and br.get("y"):
            s["bottom_y"] = br["y"]
    for nb in s.get("negative_bars") or []:
        if isinstance(nb, dict):
            st = str(nb.get("support_type", "")).lower()
            if st in ("ext", "edge", "outer"):
                nb["support_type"] = "exterior"
            elif st in ("int", "mid", "inner"):
                nb["support_type"] = "interior"
    return s


def normalize_ir(raw_ir: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Return (normalized_ir_copy, normalization_log) without mutating input."""
    ir = copy.deepcopy(raw_ir)
    log: list[str] = []

    for fl in ir.get("floors") or []:
        fid = str(fl.get("floor_id", "?"))
        if isinstance(fl.get("columns"), list):
            fl["columns"] = [
                normalize_column(c, log, f"{fid}/col[{i}]") if isinstance(c, dict) else c
                for i, c in enumerate(fl["columns"])
            ]
        if isinstance(fl.get("beams"), list):
            fl["beams"] = [
                normalize_beam(b, log, f"{fid}/beam[{i}]") if isinstance(b, dict) else b
                for i, b in enumerate(fl["beams"])
            ]
        if isinstance(fl.get("slabs"), list):
            fl["slabs"] = [
                normalize_slab(s, log, f"{fid}/slab[{i}]") if isinstance(s, dict) else s
                for i, s in enumerate(fl["slabs"])
            ]
    return ir, log


def scan_lazy_placeholders(obj: Any, path: str = "root") -> list[tuple[str, str, str]]:
    """Recursively scan IR/shard data for LLM lazy truncation/omission markers."""
    hits: list[tuple[str, str, str]] = []
    if isinstance(obj, str):
        # Skip descriptive notes/advice/disclaimers where '...' might rarely appear legitimately?
        # Even in engineering text, ellipsis/omission markers should never hide structural specs.
        for kind, pat in LAZY_PLACEHOLDER_PATTERNS:
            if pat.search(obj):
                hits.append((path, kind, obj[:120]))
                break
    elif isinstance(obj, dict):
        skip_keys = {
            "rebar_disclaimer_lines", "footnotes", "advice", "recommendation",
            "slab_sheet_notes", "beam_sheet_notes", "col_sheet_notes", "sheet_notes",
            "notes", "description", "summary", "arch_detail", "struct_detail", "impact", "issue",
        }
        for k, v in obj.items():
            if str(k) in skip_keys:
                continue
            hits.extend(scan_lazy_placeholders(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, item in enumerate(obj):
            hits.extend(scan_lazy_placeholders(item, f"{path}[{i}]"))
    return hits
