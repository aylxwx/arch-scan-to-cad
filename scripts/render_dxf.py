#!/usr/bin/env python3
"""
Production-grade TSSD / YJK compatible structural DXF generator (ezdxf + shapely).

Calibrated directly against real design-institute TSSD/22G101 reference drawings:
1. Wall openings cleanly broken with closed masonry end-caps + window sill lines + QL centerline
   (automatically suppressed where a cast-in-place RC beam spans the opening).
2. Exact 370mm / 240mm wall thicknesses with asymmetric outer/inner axis offsets & matching GZ sizes.
3. Exact 2D boolean trimming & full closure via shapely:
   - Walls unioned & trimmed against columns/GZ (zero open ends, clean L/T/+ & 45-deg corners).
   - All intersecting beams boolean-unioned (with exact L-corner miter closure) and subtracted against
     columns/walls, then emitted as clean native TSSD LINE segments with open T/+ junctions (zero lines
     crossing beam mouths, zero duplicate caps on column/wall faces, closed cantilever tips).
4. Explicit width=0.7 on EVERY TEXT entity (group code 41) & TSSD_100_100 dimension/axis parameters.
5. Exact TSSD slab rebar geometry (const_width=50mm LWPOLYLINE, 150mm 45-deg bottom hooks anchored
   at support centerlines, 150mm 90-deg negative-bar hooks, strict exterior vs interior support
   distinction so exterior negative bars NEVER project outside building, plus full label avoidance).
6. Exact 22G101-1 / TSSD beam leaders (horizontal beams: vertical stem + 0-deg text at +70mm right;
   vertical beams: horizontal stem + 90-deg head-left text at +70mm above, flush with stem tip;
   duplicate tags with short perpendicular leader stems).
7. Global 2D AABB text, leader-stem, and structural-obstacle collision avoidance engine.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely.geometry import LineString, MultiPolygon, Point, Polygon, box as sbox
from shapely.ops import polygonize, split as shapely_split, unary_union
from shapely.prepared import prep

REBAR_TSSD_MAP = {
    "HPB235": "%%130",
    "HRB335": "%%131",
    "HPB300": "%%130",
    "HRB400": "%%132",
    "HRB400E": "%%132",
    "HRB500": "%%133",
    "CRB_OLD": "%%130",
}

STANDARD_LAYERS = [
    # --- Priority #1: Company Standard (图层线形.dxf) + Priority #2: TSSD Semantic Extensions ---
    # 1. General / Title / Tables / Index / Frame
    ("TITL", 7, "Continuous", 35, True),
    ("CGB", 7, "Continuous", 18, True),
    ("TAB", 83, "Continuous", 18, True),
    ("TEXT", 7, "Continuous", 20, True),
    ("INDX", 3, "Continuous", 18, True),
    ("THIN", 3, "Continuous", 15, True),
    ("THIC", 6, "Continuous", 50, True),
    ("DIM", 3, "Continuous", 15, True),
    ("PUB_TBOX", 7, "Continuous", 35, True),
    # 2. Axis System (图层线形.dxf exact)
    ("AXIS", 9, "DOTE", 15, True),
    ("AXIS_NUM", 7, "Continuous", 18, True),
    ("AXIS_TEXT", 7, "Continuous", 18, True),
    ("AXIS_DIM", 3, "Continuous", 15, True),
    # 3. Foundation System (图层线形.dxf exact)
    ("BASE", 7, "Continuous", 35, True),
    ("BASE_BEAM", 4, "DASHED", 30, True),
    ("BASE_DIM", 3, "Continuous", 15, True),
    ("BASE_TEXT", 7, "Continuous", 20, True),
    ("CAP", 50, "Continuous", 35, True),
    ("CAP_DIM", 3, "Continuous", 15, True),
    ("CAP_TEXT", 7, "Continuous", 20, True),
    ("PILE", 134, "Continuous", 25, True),
    ("PILE_AXIS", 210, "DOTE", 15, True),
    ("PILE_DIM", 3, "Continuous", 15, True),
    ("FND_RAFT", 8, "DASH", 20, True),
    # 4. Columns & Walls (Strict Outline vs Hatch Separation per 图层线形.dxf & TSSD)
    ("COLU", 7, "Continuous", 40, True),
    ("COLU_HATCH", 253, "Continuous", 13, True),
    ("COLU_DIM", 3, "Continuous", 15, True),
    ("COLU_TEXT", 7, "Continuous", 20, True),
    ("COLU_TH", 7, "Continuous", 40, True),
    ("COLU_TH_HATCH", 253, "Continuous", 13, True),
    ("COLU_TH_NUM", 7, "Continuous", 20, True),
    ("COLU_TH_TEXT", 7, "Continuous", 20, True),
    ("COLU_GZ", 6, "Continuous", 35, True),
    ("WALL", 2, "Continuous", 40, True),
    ("WALL_HATCH", 253, "Continuous", 13, True),
    ("WALL_DIM", 3, "Continuous", 15, True),
    ("WALL_TEXT", 7, "Continuous", 20, True),
    ("WALL_HOLE", 7, "Continuous", 18, True),
    ("WALL_HOLE_DIM", 70, "Continuous", 15, True),
    ("WALL_HOLE_TEXT", 4, "Continuous", 18, True),
    ("WALL_BEAM", 6, "Continuous", 30, True),
    ("WALL_BEAM_DIM", 3, "Continuous", 15, True),
    ("WALL_BEAM_TEXT", 7, "Continuous", 20, True),
    ("WALL_PART", 8, "DASH", 15, True),
    # 5. Beams (Unified Formwork Solid/Dashed + Semantic Text Separation)
    ("BEAM", 4, "DASHED", 30, True),             # General interior frame/main beam (DASHED)
    ("BEAM_CON", 4, "Continuous", 35, True),     # Edge / opening-edge frame/main beam (SOLID)
    ("BEAM_SE", 144, "DASHED", 25, True),        # General interior secondary beam (DASHED)
    ("BEAM_SE_CON", 144, "Continuous", 30, True),# Edge / opening-edge secondary beam (SOLID)
    ("BEAM_DIM", 3, "Continuous", 15, True),
    ("BEAM_QL", 140, "DOTE", 20, True),
    ("BEAM_CONC_TEXT", 3, "Continuous", 20, True),   # Beam centralized annotation + leader + duplicate tag
    ("BEAM_INSITU_TEXT", 2, "Continuous", 20, True), # Beam in-situ support/mid-span rebar & overrides
    ("BEAM_ADD", 1, "Continuous", 30, True),         # Thickened in-beam additional stirrups & hangers
    ("BEAM_ADD_TEXT", 1, "Continuous", 20, True),    # Hanger / additional stirrup spec text
    # 6. Slabs & Openings (Semantic Text Separation + Enhanced Opening Layers)
    ("FLOOR", 7, "Continuous", 30, True),            # Cantilever/free/drop slab edges & stair flights
    ("FLOOR_DIM", 80, "Continuous", 15, True),       # Cantilever overhang / slab local dims
    ("FLOOR_HATCH", 253, "Continuous", 13, True),    # Dropped/wet slab DOTS hatch
    ("FLOOR_HOLE", 7, "Continuous", 30, True),       # Closed opening boundary + X/diagonal/escalator symbols
    ("FLOOR_HOLE_HATCH", 253, "Continuous", 13, True), # Opening corner triangle hatch
    ("FLOOR_HOLE_DIM", 110, "Continuous", 15, True), # Opening width/length dims
    ("FLOOR_TEXT", 7, "Continuous", 20, True),       # h=xxx, elevation offset, opening/stair/escalator names
    ("SLAB_TAG", 4, "Continuous", 20, True),         # Simplified-mode slab panel tags (LB1/B1)
    ("SLAB_REIN_BOT", 6, "Continuous", 50, True),    # Bottom rebar 50mm bold PL + 45-deg hooks
    ("SLAB_REIN_TOP", 1, "Continuous", 50, True),    # Top negative / cross-slab rebar 50mm bold PL + 90-deg hooks
    ("SLAB_BOT_TEXT", 6, "Continuous", 20, True),    # Bottom rebar spec text ONLY
    ("SLAB_TOP_TEXT", 3, "Continuous", 20, True),    # Top / support negative rebar spec text ONLY
    ("SLAB_TOP_LEN", 2, "Continuous", 18, True),     # Negative bar extension length numbers ONLY
    ("SLAB_YKB", 150, "Continuous", 20, True),       # Precast hollow-core plank symbol & text
    # 7. Structural Node Details (大样图, 图层线形.dxf exact)
    ("DETL", 7, "Continuous", 30, True),             # Detail concrete/section outlines & break lines
    ("DETL_AXIS", 200, "DOTE", 15, True),            # Detail positioning axis lines
    ("DETL_HATCH", 253, "Continuous", 13, True),     # Detail section hatch
    ("REIN", 1, "Continuous", 40, True),             # Detail bold rebar polylines & filled cross-section dots
    ("DETL_DIM", 3, "Continuous", 15, True),         # Detail linear dimensions
    ("DETL_TEXT", 7, "Continuous", 20, True),        # Detail callouts, leaders, elevation flags, titles
    # 8. Non-Printing Audit / Review Layers
    ("CHECK_REVIEW", 1, "Continuous", 35, False),
    ("CHECK_ARCH_DIFF", 30, "Continuous", 35, False),
    ("CHECK_ORIG_TAG", 9, "Continuous", 13, False),
    ("REF_UNDERLAY", 8, "Continuous", 13, False),
]

# Custom linetype patterns extracted verbatim from company standard 图层线形.dxf
# Paired with $LTSCALE = 10.0 * scale (1000.0 at 1:100):
#   DOTE   -> 2000mm dash, 200mm gap, 20mm dot, 200mm gap
#   DASHED -> 500mm dash, 250mm gap
#   DASH   -> 250mm dash, 100mm gap
COMPANY_LINETYPES = [
    ("DOTE", "TSSD Axis Centerline ____ . ____", [2.42, 2.0, -0.2, 0.02, -0.2]),
    ("DASHED", "TSSD Standard Beam Dashed __ __ __", [0.75, 0.5, -0.25]),
    ("DASH", "TSSD Fine Dashed _ _ _", [0.35, 0.25, -0.1]),
]


def fmt_rebar(expr: str | None) -> str:
    if not expr:
        return ""
    s = str(expr)

    # 22G101-1 §4.2.4 canonicalization: multi-row same-diameter beam rebar
    # e.g. "6/6/4HRB400-25" -> "16HRB400-25 6/6/4", "12/8HRB400-25" -> "20HRB400-25 12/8"
    # (Mixed-diameter rows like "2HRB400-22/6HRB400-25" already have symbols on both sides and stay untouched.)
    def _canon_multirow(m: re.Match) -> str:
        rows_str = m.group(1)
        grade = m.group(2)
        diam = m.group(3)
        total = sum(int(x) for x in rows_str.split("/"))
        return f"{total}{grade}-{diam} {rows_str}"

    s = re.sub(
        r"(?<![\d@/-])(\d+(?:/\d+){1,3})(HPB235|HRB335|HPB300|HRB400E?|HRB500|CRB_OLD)-(\d+)(?![@\d])",
        _canon_multirow,
        s,
    )

    def _repl(m: re.Match) -> str:
        cnt = m.group(1) or ""
        grade = m.group(2)
        rest = m.group(3)
        if grade == "UNKNOWN":
            return f"{cnt}?[待核]{rest}"
        code = REBAR_TSSD_MAP.get(grade)
        if not code:
            return m.group(0)
        return f"{cnt}{code}{rest}"

    return re.sub(r"(\d+)?x?(HPB235|HRB335|HPB300|HRB400E?|HRB500|CRB_OLD|UNKNOWN)-(\d+(?:[@/]\d+)*)", _repl, s)


def fmt_stirrup(st: dict | None) -> str:
    if not st:
        return ""
    grade = str(st.get("grade") or "UNKNOWN")
    if grade == "UNKNOWN":
        code = "?[待核]"
    else:
        code = REBAR_TSSD_MAP.get(grade, "?[待核]")
    d = st["d"]
    dense = st.get("dense")
    normal = st.get("normal")
    limbs = st.get("limbs", 2)
    spacing = f"{dense}/{normal}" if (dense and normal and dense != normal) else f"{normal or dense}"
    return f"{code}{d}@{spacing}({limbs})"


def visual_char_units(text: str) -> float:
    """Estimate rendered width in em-units at width_factor=0.7 (%%130/%%131 count as 1 char)."""
    cleaned = re.sub(r"%%13[0-9]", "Φ", text)
    u = 0.0
    for ch in cleaned:
        u += 1.0 if ord(ch) > 127 else 0.65
    return u * 0.74


def create_base_doc(scale: float = 100.0) -> ezdxf.document.Drawing:
    doc = ezdxf.new("R2010", setup=True)
    doc.header["$INSUNITS"] = 4
    doc.header["$MEASUREMENT"] = 1
    # Exact company/TSSD global linetype scale from 图层线形.dxf ($LTSCALE = 1000.0 at 1:100)
    doc.header["$LTSCALE"] = 10.0 * scale
    doc.header["$CELTSCALE"] = 1.0
    doc.header["$PSLTSCALE"] = 0
    doc.header["$DIMSCALE"] = scale

    # Install exact company linetypes (DOTE, DASHED, DASH) so dashed beams & axes match 图层线形.dxf 1:1
    for lt_name, lt_desc, lt_pat in COMPANY_LINETYPES:
        if lt_name in doc.linetypes:
            try:
                doc.linetypes.remove(lt_name)
            except Exception:
                continue
        doc.linetypes.add(lt_name, pattern=lt_pat, description=lt_desc)

    if "TSSD_HZ" not in doc.styles:
        doc.styles.add("TSSD_HZ", font="tssdeng.shx", dxfattribs={"bigfont": "hztxt.shx", "width": 0.7})
    if "TSSD_TITLE" not in doc.styles:
        doc.styles.add("TSSD_TITLE", font="tssdeng.shx", dxfattribs={"bigfont": "hztxt.shx", "width": 0.7})

    for name, color, ltype, lw, plot in STANDARD_LAYERS:
        if name not in doc.layers:
            lt = ltype if ltype in doc.linetypes else "Continuous"
            layer = doc.layers.add(name, color=color, linetype=lt, lineweight=lw)
            layer.dxf.plot = 1 if plot else 0

    dim_name = f"TSSD_DIM_{int(scale)}"
    if dim_name not in doc.dimstyles:
        # Calibrated directly to TSSD_100_100 in real Shandong design-institute DWG template
        ds = doc.dimstyles.new(dim_name)
        ds.dxf.dimscale = scale
        ds.dxf.dimtxt = 3.0
        ds.dxf.dimasz = 1.0
        ds.dxf.dimblk = "_ARCHTICK"
        ds.dxf.dimtxsty = "TSSD_HZ"
        ds.dxf.dimdec = 0
        ds.dxf.dimtad = 1
        ds.dxf.dimtih = 0
        ds.dxf.dimtoh = 0
        ds.dxf.dimexe = 1.0
        ds.dxf.dimexo = 2.5
        ds.dxf.dimclrd = 3
        ds.dxf.dimclre = 3
        ds.dxf.dimclrt = 3
    fdim_name = f"TSSD_FDIM_{int(scale)}"
    if fdim_name not in doc.dimstyles:
        fds = doc.dimstyles.new(fdim_name)
        fds.dxf.dimscale = scale
        fds.dxf.dimtxt = 2.0
        fds.dxf.dimasz = 0.75
        fds.dxf.dimblk = "_ARCHTICK"
        fds.dxf.dimtxsty = "TSSD_HZ"
        fds.dxf.dimdec = 0
        fds.dxf.dimtad = 1
        fds.dxf.dimtih = 0
        fds.dxf.dimtoh = 0
        fds.dxf.dimexe = 0.7
        fds.dxf.dimexo = 1.0
        fds.dxf.dimclrd = 3
        fds.dxf.dimclre = 3
        fds.dxf.dimclrt = 3
    cdim_name = f"TSSD_CDIM_{int(scale)}"
    if cdim_name not in doc.dimstyles:
        cds = doc.dimstyles.new(cdim_name)
        cds.dxf.dimscale = scale
        cds.dxf.dimtxt = 1.05
        cds.dxf.dimasz = 0.45
        cds.dxf.dimblk = "_ARCHTICK"
        cds.dxf.dimtxsty = "TSSD_HZ"
        cds.dxf.dimdec = 0
        cds.dxf.dimtad = 1
        cds.dxf.dimtih = 0
        cds.dxf.dimtoh = 0
        cds.dxf.dimexe = 0.45
        cds.dxf.dimexo = 0.65
        cds.dxf.dimclrd = 3
        cds.dxf.dimclre = 3
        cds.dxf.dimclrt = 3
    return doc


SHX_SAFE_MAP = str.maketrans({
    "①": "(1)", "②": "(2)", "③": "(3)", "④": "(4)", "⑤": "(5)",
    "⑥": "(6)", "⑦": "(7)", "⑧": "(8)", "⑨": "(9)", "⑩": "(10)",
    "→": "~", "←": "~", "↔": "-", "≈": "~", "≤": "<=", "≥": ">=",
    "·": ".", "γ": "r",
})


def sanitize_shx_text(text: str) -> str:
    """Replace Unicode symbols missing from AutoCAD SHX bigfonts (tssdeng.shx+hztxt.shx) that render as '?'."""
    return str(text).translate(SHX_SAFE_MAP)


def add_text(
    msp,
    text: str,
    pos: tuple[float, float],
    height: float,
    layer: str,
    style: str = "TSSD_HZ",
    align: TextEntityAlignment = TextEntityAlignment.LEFT,
    rotation: float = 0.0,
    color: int | None = None,
    width_factor: float = 0.7,
):
    """
    Add TEXT entity using PURE (halign=0, valign=0) LEFT baseline coordinates + explicit width=0.7!

    Why (verified against real AutoCAD+TSSD DWG template ref_template.dxf where 1,064/1,064
    structural texts use halign=0, valign=0):
    AutoCAD with SHX Bigfonts (tssdeng.shx + hztxt.shx) can fall back to group (10,20) baseline
    when DXF halign/valign (groups 72/73) are set by ezdxf, shifting TOP_CENTER/BOTTOM_CENTER
    labels straight onto rebar lines. Computing the exact baseline (x, y) in pure (0,0) mode
    guarantees 100% pixel-identical placement in AutoCAD, TSSD, ZWCAD, and matplotlib!
    """
    text = sanitize_shx_text(text)
    px, py = float(pos[0]), float(pos[1])
    tw = visual_char_units(text) * height * (width_factor / 0.7)

    # Local text offsets (lx along text baseline direction, ly along glyph ascender direction)
    if align in (TextEntityAlignment.CENTER, TextEntityAlignment.BOTTOM_CENTER, TextEntityAlignment.MIDDLE_CENTER, TextEntityAlignment.TOP_CENTER):
        lx = -0.5 * tw
    elif align in (TextEntityAlignment.RIGHT, TextEntityAlignment.BOTTOM_RIGHT, TextEntityAlignment.MIDDLE_RIGHT, TextEntityAlignment.TOP_RIGHT):
        lx = -tw
    else:
        lx = 0.0

    if align in (TextEntityAlignment.MIDDLE_LEFT, TextEntityAlignment.MIDDLE_CENTER, TextEntityAlignment.MIDDLE_RIGHT, TextEntityAlignment.MIDDLE):
        ly = -0.5 * height
    elif align in (TextEntityAlignment.TOP_LEFT, TextEntityAlignment.TOP_CENTER, TextEntityAlignment.TOP_RIGHT):
        ly = -height
    else:
        ly = 0.0

    rad = math.radians(rotation)
    cos_r, sin_r = math.cos(rad), math.sin(rad)
    ins_x = px + lx * cos_r - ly * sin_r
    ins_y = py + lx * sin_r + ly * cos_r

    attribs: dict[str, Any] = {
        "layer": layer,
        "style": style,
        "height": height,
        "rotation": rotation,
        "width": width_factor,
        "insert": (ins_x, ins_y),
    }
    if color is not None:
        attribs["color"] = color
    return msp.add_text(text, dxfattribs=attribs)


def add_revcloud(
    msp,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    layer: str = "CHECK_REVIEW",
    arc_step: float = 950.0,
    bulge: float = 0.48,
):
    pts: list[tuple[float, float, float, float, float]] = []

    def append_edge(ax, ay, bx, by):
        dist = math.hypot(bx - ax, by - ay)
        n = max(2, int(round(dist / arc_step)))
        for i in range(n):
            t = i / n
            pts.append((ax + (bx - ax) * t, ay + (by - ay) * t, 0.0, 0.0, bulge))

    append_edge(x0, y0, x1, y0)
    append_edge(x1, y0, x1, y1)
    append_edge(x1, y1, x0, y1)
    append_edge(x0, y1, x0, y0)
    msp.add_lwpolyline(pts, format="xyseb", close=True, dxfattribs={"layer": layer})


def ensure_detail_dimstyle(doc: ezdxf.document.Drawing, sheet_scale: float, detail_scale: float) -> str:
    """Create a detail dimstyle with DIMLFAC = detail_scale / sheet_scale so scaled details show true mm."""
    dname = f"TSSD_DETL_{int(sheet_scale)}_{int(detail_scale)}"
    if dname not in doc.dimstyles:
        ds = doc.dimstyles.new(dname)
        ds.dxf.dimscale = sheet_scale
        ds.dxf.dimlfac = float(detail_scale) / float(sheet_scale)
        ds.dxf.dimtxt = 2.4
        ds.dxf.dimasz = 0.85
        ds.dxf.dimblk = "_ARCHTICK"
        ds.dxf.dimtxsty = "TSSD_HZ"
        ds.dxf.dimdec = 0
        ds.dxf.dimtad = 1
        ds.dxf.dimtih = 0
        ds.dxf.dimtoh = 0
        ds.dxf.dimexe = 0.8
        ds.dxf.dimexo = 1.2
        ds.dxf.dimclrd = 3
        ds.dxf.dimclre = 3
        ds.dxf.dimclrt = 3
    return dname


def resolve_text_config(ir: dict, cli_mode: str | None = None, cli_height_mm: float | None = None) -> dict[str, Any]:
    """Resolve user-selected text sizing mode: 'adaptive' (default) vs 'fixed' (explicit paper mm)."""
    meta = ir.get("project_meta", {}) or {}
    mode = str(cli_mode or meta.get("text_size_mode") or "adaptive").strip().lower()
    if mode not in ("adaptive", "fixed"):
        mode = "adaptive"
    fixed_mm = cli_height_mm if cli_height_mm is not None else meta.get("fixed_text_height_mm")
    fixed_mm_f = float(fixed_mm) if fixed_mm is not None else 2.5
    fixed_mm_f = max(1.0, min(6.0, fixed_mm_f))
    return {"mode": mode, "fixed_mm": fixed_mm_f}


def draw_shapely_geometry(
    msp,
    geom,
    layer: str,
    linetype: str | None = None,
    hatch_solid: bool = False,
    hatch_layer: str | None = None,
):
    """Write all exterior & interior rings of a shapely Polygon/MultiPolygon as closed LWPOLYLINEs.
    When hatch_solid=True, puts SOLID hatch on hatch_layer (strict outline/hatch separation!)."""
    if geom is None or geom.is_empty:
        return
    polys: list[Polygon] = []
    if isinstance(geom, Polygon):
        polys = [geom]
    elif isinstance(geom, MultiPolygon):
        polys = list(geom.geoms)
    elif hasattr(geom, "geoms"):
        for g in geom.geoms:
            if isinstance(g, Polygon):
                polys.append(g)

    attribs: dict[str, Any] = {"layer": layer}
    if linetype:
        attribs["linetype"] = linetype
    h_layer = hatch_layer or layer

    for poly in polys:
        if poly.area < 100.0:
            continue
        ext_pts = list(poly.exterior.coords)[:-1]
        if len(ext_pts) >= 3:
            msp.add_lwpolyline(ext_pts, close=True, dxfattribs=attribs)
        for interior in poly.interiors:
            int_pts = list(interior.coords)[:-1]
            if len(int_pts) >= 3:
                msp.add_lwpolyline(int_pts, close=True, dxfattribs=attribs)
        if hatch_solid and len(ext_pts) >= 3:
            hatch = msp.add_hatch(dxfattribs={"layer": h_layer})
            hatch.set_solid_fill(color=256)  # BYLAYER so COLU_HATCH/WALL_HATCH obey ACI 253!
            hatch.paths.add_polyline_path(ext_pts, is_closed=True)
            for interior in poly.interiors:
                int_pts = list(interior.coords)[:-1]
                if len(int_pts) >= 3:
                    hatch.paths.add_polyline_path(int_pts, is_closed=True)


def _consistent_offset_normal(dx: float, dy: float) -> tuple[float, float]:
    """Continuous unit offset normal matching +Y for near-horizontal & +X for near-vertical (zero 180-deg flip)."""
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return (0.0, 1.0)
    nx, ny = -dy / L, dx / L
    if abs(dx) >= abs(dy):
        return (nx, ny) if ny >= 0.0 else (-nx, -ny)
    return (nx, ny) if nx >= 0.0 else (-nx, -ny)


def make_strip_polygon(p0: tuple[float, float], p1: tuple[float, float], width: float, offset: float = 0.0) -> Polygon | None:
    """Create an exact closed rectangular polygon for a wall/beam segment with continuous perpendicular offset."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy)
    if L < 1.0:
        return None
    nx, ny = -dy / L, dx / L
    sx, sy = _consistent_offset_normal(dx, dy)
    c0x, c0y = x0 + sx * offset, y0 + sy * offset
    c1x, c1y = x1 + sx * offset, y1 + sy * offset
    half = width / 2.0
    return Polygon([
        (c0x - nx * half, c0y - ny * half),
        (c1x - nx * half, c1y - ny * half),
        (c1x + nx * half, c1y + ny * half),
        (c0x + nx * half, c0y + ny * half),
    ])


def resolve_pt(pt: dict, x_map: dict[str, float], y_map: dict[str, float], ox: float, oy: float) -> tuple[float, float]:
    x = ox + x_map[str(pt["x"])] + float(pt.get("dx_mm", 0.0))
    y = oy + y_map[str(pt["y"])] + float(pt.get("dy_mm", 0.0))
    return x, y


class PlacementManager:
    """Global 2D AABB collision manager with 2D spatial grid hashing for O(1) fast overlap avoidance."""

    def __init__(self, cell_size: float = 2000.0):
        self.cell_size = float(cell_size)
        self.text_boxes: list[tuple[float, float, float, float]] = []
        self.geom_boxes: list[tuple[float, float, float, float]] = []
        self._text_grid: dict[tuple[int, int], list[int]] = {}
        self._geom_grid: dict[tuple[int, int], list[int]] = {}

    def _cells(self, x0: float, y0: float, x1: float, y1: float):
        cs = self.cell_size
        ix0, ix1 = int(math.floor(x0 / cs)), int(math.floor(x1 / cs))
        iy0, iy1 = int(math.floor(y0 / cs)), int(math.floor(y1 / cs))
        for ix in range(ix0, ix1 + 1):
            for iy in range(iy0, iy1 + 1):
                yield (ix, iy)

    def add_geom_box(self, x0: float, y0: float, x1: float, y1: float):
        b = (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
        idx = len(self.geom_boxes)
        self.geom_boxes.append(b)
        for c in self._cells(*b):
            self._geom_grid.setdefault(c, []).append(idx)

    def add_segment_boxes(self, p0: tuple[float, float], p1: tuple[float, float], width: float):
        """Register tight obstacle AABB(s) along a beam/wall segment; tiles diagonal members so rooms stay open."""
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        half = 0.5 * width
        if abs(dx) <= 10.0 or abs(dy) <= 10.0:
            self.add_geom_box(min(p0[0], p1[0]) - half, min(p0[1], p1[1]) - half, max(p0[0], p1[0]) + half, max(p0[1], p1[1]) + half)
            return
        L = math.hypot(dx, dy)
        steps = max(2, int(math.ceil(L / 1000.0)))
        for k in range(steps):
            t0, t1 = k / steps, (k + 1) / steps
            ax, ay = p0[0] + dx * t0, p0[1] + dy * t0
            bx, by = p0[0] + dx * t1, p0[1] + dy * t1
            self.add_geom_box(min(ax, bx) - half, min(ay, by) - half, max(ax, bx) + half, max(ay, by) + half)

    def add_text_box(self, x0: float, y0: float, x1: float, y1: float, pad: float = 60.0):
        b = (min(x0, x1) - pad, min(y0, y1) - pad, max(x0, x1) + pad, max(y0, y1) + pad)
        idx = len(self.text_boxes)
        self.text_boxes.append(b)
        for c in self._cells(*b):
            self._text_grid.setdefault(c, []).append(idx)

    @staticmethod
    def _overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
        ox = min(a[2], b[2]) - max(a[0], b[0])
        oy = min(a[3], b[3]) - max(a[1], b[1])
        return ox * oy if (ox > 0 and oy > 0) else 0.0

    def _query_indices(self, grid: dict[tuple[int, int], list[int]], box: tuple[float, float, float, float]) -> set[int]:
        out: set[int] = set()
        for c in self._cells(*box):
            ids = grid.get(c)
            if ids:
                out.update(ids)
        return out

    def penalty(self, box: tuple[float, float, float, float], stem_box: tuple[float, float, float, float] | None = None) -> float:
        p = 0.0
        for ti in self._query_indices(self._text_grid, box):
            oa = self._overlap_area(box, self.text_boxes[ti])
            if oa > 0:
                p += 5000.0 + oa * 0.05
        for gi in self._query_indices(self._geom_grid, box):
            oa = self._overlap_area(box, self.geom_boxes[gi])
            if oa > 0:
                p += 450.0 + oa * 0.005
        if stem_box is not None:
            for ti in self._query_indices(self._text_grid, stem_box):
                if self._overlap_area(stem_box, self.text_boxes[ti]) > 0:
                    p += 600.0
            for gi in self._query_indices(self._geom_grid, stem_box):
                oa = self._overlap_area(stem_box, self.geom_boxes[gi])
                if oa > 0:
                    p += 120.0
        return p

    def pick_best_with_score(
        self,
        candidates: list[tuple[Any, tuple[float, float, float, float]] | tuple[Any, tuple[float, float, float, float], tuple[float, float, float, float] | None]],
        register_pad: float = 60.0,
        register: bool = True,
    ) -> tuple[Any, tuple[float, float, float, float], float]:
        best_meta, best_box, best_score = candidates[0][0], candidates[0][1], float("inf")
        for idx, item in enumerate(candidates):
            meta, box = item[0], item[1]
            stem_box = item[2] if len(item) > 2 else None
            score = self.penalty(box, stem_box) + idx * 0.8
            if score < best_score:
                best_score, best_meta, best_box = score, meta, box
            if score < 1.5:
                break
        if register:
            self.add_text_box(*best_box, pad=register_pad)
        return best_meta, best_box, best_score

    def pick_best(
        self,
        candidates: list[tuple[Any, tuple[float, float, float, float]] | tuple[Any, tuple[float, float, float, float], tuple[float, float, float, float] | None]],
        register_pad: float = 60.0,
    ) -> tuple[Any, tuple[float, float, float, float]]:
        meta, box, _ = self.pick_best_with_score(candidates, register_pad=register_pad, register=True)
        return meta, box


def draw_grid_system(msp, grid: dict, ox: float, oy: float, scale: float = 100.0, dim_style: str = "TSSD_DIM_100"):
    x_axes = grid["x_axes"]
    y_axes = grid["y_axes"]
    x_map = {str(a["label"]): float(a["coord_mm"]) for a in x_axes}
    y_map = {str(a["label"]): float(a["coord_mm"]) for a in y_axes}

    min_x, max_x = min(x_map.values()), max(x_map.values())
    min_y, max_y = min(y_map.values()), max(y_map.values())
    north_ext = float(grid.get("north_ext_mm", 0.0))
    top_y = max_y + north_ext
    north_labels = [str(l) for l in grid.get("north_x_labels", [a["label"] for a in x_axes])]
    south_labels = [str(l) for l in grid.get("south_x_labels", [a["label"] for a in x_axes])]
    y_labels = [str(a["label"]) for a in y_axes]
    west_y_labels = [str(l) for l in grid.get("west_y_labels", y_labels)]
    east_y_labels = [str(l) for l in grid.get("east_y_labels", y_labels)]

    sf = scale / 100.0
    ext = 2600.0 * sf
    dim_off_bay = 1500.0 * sf
    dim_off_tot = 2400.0 * sf
    bub_r = 4.0 * scale  # Exact 400mm radius at 1:100 matching ref_template.dxf!
    bub_off = 3250.0 * sf
    dim_p_off = 400.0 * sf
    elbow_jog = 180.0 * sf
    split_over = 1200.0 * sf

    north_labels = sorted(north_labels, key=lambda l: x_map[l])
    south_labels = sorted(south_labels, key=lambda l: x_map[l])
    west_y_labels = sorted(west_y_labels, key=lambda l: y_map[l])
    east_y_labels = sorted(east_y_labels, key=lambda l: y_map[l])

    common_x = set(north_labels) & set(south_labels)
    if grid.get("x_split_y_mm") is not None:
        y_mid_split = float(grid["x_split_y_mm"])
    elif grid.get("x_split_y_axis") and str(grid["x_split_y_axis"]) in y_map:
        y_mid_split = y_map[str(grid["x_split_y_axis"])]
    else:
        y_mid_split = (min_y + max_y) * 0.5
    for a in x_axes:
        lbl = str(a["label"])
        x = ox + float(a["coord_mm"])
        if lbl in common_x:
            msp.add_line((x, oy + min_y - ext), (x, oy + top_y + ext), dxfattribs={"layer": "AXIS"})
        elif lbl in north_labels:
            msp.add_line((x, oy + y_mid_split - split_over), (x, oy + top_y + ext), dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((x, oy + min_y - ext), (x, oy + y_mid_split + split_over), dxfattribs={"layer": "AXIS"})

    common_y = set(west_y_labels) & set(east_y_labels)
    x_mid_split = 0.5 * (min_x + max_x)
    for a in y_axes:
        lbl = str(a["label"])
        y = oy + float(a["coord_mm"])
        if lbl in common_y:
            msp.add_line((ox + min_x - ext, y), (ox + max_x + ext, y), dxfattribs={"layer": "AXIS"})
        elif lbl in west_y_labels:
            msp.add_line((ox + min_x - ext, y), (ox + x_mid_split + split_over, y), dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((ox + x_mid_split - split_over, y), (ox + max_x + ext, y), dxfattribs={"layer": "AXIS"})

    def draw_bubble(cx: float, cy: float, label: str):
        msp.add_circle((cx, cy), radius=bub_r, dxfattribs={"layer": "AXIS_NUM"})
        if "/" in label:
            num, den = label.split("/", 1)
            bar_half = bub_r * 0.62
            msp.add_line((cx - bar_half, cy), (cx + bar_half, cy), dxfattribs={"layer": "AXIS_NUM"})
            frac_h = 2.35 * scale
            add_text(msp, num.strip(), (cx, cy + bub_r * 0.37), frac_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
            add_text(msp, den.strip(), (cx, cy - bub_r * 0.37), frac_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            txt_h = 3.5 * scale if len(label) <= 2 else 2.7 * scale
            add_text(msp, label, (cx, cy), txt_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)

    def compute_dodged(labels: list[str], coord_map: dict[str, float], min_gap: float) -> dict[str, float]:
        xs = {lbl: coord_map[lbl] for lbl in labels}
        for _ in range(40):
            moved = False
            for i in range(len(labels) - 1):
                a, b = labels[i], labels[i + 1]
                gap = xs[b] - xs[a]
                if gap < min_gap - 1e-3:
                    push = 0.5 * (min_gap - gap)
                    xs[a] -= push
                    xs[b] += push
                    moved = True
            if not moved:
                break
        return xs

    min_bub_gap = bub_r * 2.55
    north_bub_x = compute_dodged(north_labels, x_map, min_bub_gap)
    south_bub_x = compute_dodged(south_labels, x_map, min_bub_gap)
    west_bub_y = compute_dodged(west_y_labels, y_map, min_bub_gap)
    east_bub_y = compute_dodged(east_y_labels, y_map, min_bub_gap)

    y_top_bub = oy + top_y + bub_off
    for lbl in north_labels:
        x, bx = ox + x_map[lbl], ox + north_bub_x[lbl]
        if abs(bx - x) > 1.0:
            msp.add_lwpolyline([(x, oy + top_y + ext), (x, oy + top_y + ext + elbow_jog), (bx, y_top_bub - bub_r)], dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((x, oy + top_y + ext), (bx, y_top_bub - bub_r), dxfattribs={"layer": "AXIS"})
        draw_bubble(bx, y_top_bub, lbl)
    for i in range(len(north_labels) - 1):
        xa, xb = ox + x_map[north_labels[i]], ox + x_map[north_labels[i + 1]]
        msp.add_linear_dim(base=(0.5 * (xa + xb), oy + top_y + dim_off_bay), p1=(xa, oy + top_y + dim_p_off), p2=(xb, oy + top_y + dim_p_off), dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()
    if len(north_labels) >= 2:
        nx0, nx1 = ox + x_map[north_labels[0]], ox + x_map[north_labels[-1]]
        msp.add_linear_dim(base=(0.5 * (nx0 + nx1), oy + top_y + dim_off_tot), p1=(nx0, oy + top_y + dim_p_off), p2=(nx1, oy + top_y + dim_p_off), dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()

    y_bot_bub = oy + min_y - bub_off
    for lbl in south_labels:
        x, bx = ox + x_map[lbl], ox + south_bub_x[lbl]
        if abs(bx - x) > 1.0:
            msp.add_lwpolyline([(x, oy + min_y - ext), (x, oy + min_y - ext - elbow_jog), (bx, y_bot_bub + bub_r)], dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((x, oy + min_y - ext), (bx, y_bot_bub + bub_r), dxfattribs={"layer": "AXIS"})
        draw_bubble(bx, y_bot_bub, lbl)
    for i in range(len(south_labels) - 1):
        xa, xb = ox + x_map[south_labels[i]], ox + x_map[south_labels[i + 1]]
        msp.add_linear_dim(base=(0.5 * (xa + xb), oy + min_y - dim_off_bay), p1=(xa, oy + min_y - dim_p_off), p2=(xb, oy + min_y - dim_p_off), dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()
    if len(south_labels) >= 2:
        sx0, sx1 = ox + x_map[south_labels[0]], ox + x_map[south_labels[-1]]
        msp.add_linear_dim(base=(0.5 * (sx0 + sx1), oy + min_y - dim_off_tot), p1=(sx0, oy + min_y - dim_p_off), p2=(sx1, oy + min_y - dim_p_off), dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()

    x_left_bub = ox + min_x - bub_off
    x_right_bub = ox + max_x + bub_off
    for lbl in west_y_labels:
        y, by = oy + y_map[lbl], oy + west_bub_y[lbl]
        if abs(by - y) > 1.0:
            msp.add_lwpolyline([(ox + min_x - ext, y), (ox + min_x - ext - elbow_jog, y), (x_left_bub + bub_r, by)], dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((ox + min_x - ext, y), (x_left_bub + bub_r, by), dxfattribs={"layer": "AXIS"})
        draw_bubble(x_left_bub, by, lbl)
    for lbl in east_y_labels:
        y, by = oy + y_map[lbl], oy + east_bub_y[lbl]
        if abs(by - y) > 1.0:
            msp.add_lwpolyline([(ox + max_x + ext, y), (ox + max_x + ext + elbow_jog, y), (x_right_bub - bub_r, by)], dxfattribs={"layer": "AXIS"})
        else:
            msp.add_line((ox + max_x + ext, y), (x_right_bub - bub_r, by), dxfattribs={"layer": "AXIS"})
        draw_bubble(x_right_bub, by, lbl)
    for i in range(len(west_y_labels) - 1):
        ya, yb = oy + y_map[west_y_labels[i]], oy + y_map[west_y_labels[i + 1]]
        msp.add_linear_dim(base=(ox + min_x - dim_off_bay, 0.5 * (ya + yb)), p1=(ox + min_x - dim_p_off, ya), p2=(ox + min_x - dim_p_off, yb), angle=90, dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()
    for i in range(len(east_y_labels) - 1):
        ya, yb = oy + y_map[east_y_labels[i]], oy + y_map[east_y_labels[i + 1]]
        msp.add_linear_dim(base=(ox + max_x + dim_off_bay, 0.5 * (ya + yb)), p1=(ox + max_x + dim_p_off, ya), p2=(ox + max_x + dim_p_off, yb), angle=90, dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()
    if len(west_y_labels) >= 2:
        wy0, wy1 = oy + y_map[west_y_labels[0]], oy + y_map[west_y_labels[-1]]
        msp.add_linear_dim(base=(ox + min_x - dim_off_tot, 0.5 * (wy0 + wy1)), p1=(ox + min_x - dim_p_off, wy0), p2=(ox + min_x - dim_p_off, wy1), angle=90, dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()
    if len(east_y_labels) >= 2:
        ey0, ey1 = oy + y_map[east_y_labels[0]], oy + y_map[east_y_labels[-1]]
        msp.add_linear_dim(base=(ox + max_x + dim_off_tot, 0.5 * (ey0 + ey1)), p1=(ox + max_x + dim_p_off, ey0), p2=(ox + max_x + dim_p_off, ey1), angle=90, dimstyle=dim_style, dxfattribs={"layer": "AXIS_DIM"}).render()


def build_and_draw_structural_geometry(
    msp,
    floor: dict,
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float,
    oy: float,
    scale: float,
    pm: PlacementManager,
    mode: str,
) -> tuple[Any, Any]:
    """
    Build exact shapely geometries for Columns, Walls (with openings cut!), and Unified Open-Junction
    Native-LINE Beams (with 2-beam L-corner miters & auto-snap to eccentric perpendicular beams),
    perform exact boolean trimming & end closure, draw them cleanly, and register obstacles in PlacementManager.
    """
    # 1. Columns (KZ, YBZ/GBZ edge members, & GZ) — STRICT outline vs hatch layer separation!
    rc_col_polys = []
    th_col_polys = []
    gz_col_polys = []
    for col in floor.get("columns", []):
        cx, cy = resolve_pt(col["grid_pos"], x_map, y_map, ox, oy)
        sec = col["section"]
        if sec.get("shape") == "circle":
            diam = float(sec.get("diameter_mm", sec.get("d_mm", sec.get("b_mm", 500.0))))
            poly = Point(cx, cy).buffer(0.5 * diam, resolution=12)
        elif sec.get("polygon_rel"):
            pts_rel = [(cx + float(dx), cy + float(dy)) for dx, dy in sec["polygon_rel"]]
            poly = Polygon(pts_rel).buffer(0)
        else:
            b, h = float(sec.get("b_mm", 500.0)), float(sec.get("h_mm", 500.0))
            wl = float(sec.get("west_mm", b / 2.0))
            wr = float(sec.get("east_mm", b / 2.0))
            hb = float(sec.get("south_mm", h / 2.0))
            ht = float(sec.get("north_mm", h / 2.0))
            poly = sbox(cx - wl, cy - hb, cx + wr, cy + ht)
        cminx, cminy, cmaxx, cmaxy = poly.bounds
        pm.add_geom_box(cminx, cminy, cmaxx, cmaxy)
        ckind = col.get("kind", "rc_column")
        if ckind == "rc_column":
            rc_col_polys.append(poly)
        elif ckind in ("edge_member", "ybz", "gbz"):
            th_col_polys.append(poly)
        else:
            gz_col_polys.append(poly)

    rc_col_union = unary_union(rc_col_polys) if rc_col_polys else Polygon()
    th_col_union = unary_union(th_col_polys) if th_col_polys else Polygon()
    gz_col_union = unary_union(gz_col_polys) if gz_col_polys else Polygon()
    all_col_union = unary_union([rc_col_union, th_col_union, gz_col_union])

    draw_shapely_geometry(msp, rc_col_union, layer="COLU", hatch_solid=True, hatch_layer="COLU_HATCH")
    draw_shapely_geometry(msp, th_col_union, layer="COLU_TH", hatch_solid=True, hatch_layer="COLU_TH_HATCH")
    draw_shapely_geometry(msp, gz_col_union, layer="COLU_GZ", hatch_solid=True, hatch_layer="COLU_HATCH")

    # 2. Pre-collect Beams first so wall opening QL lines never double-draw inside cast-in-place beams!
    def _compute_miter_polys(segs: list[tuple[tuple[float, float], tuple[float, float], float]]) -> list[Polygon]:
        ep_refs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
        for c0, c1, w_s in segs:
            L_s = math.hypot(c1[0] - c0[0], c1[1] - c0[1])
            if L_s < 1.0:
                continue
            ux, uy = (c1[0] - c0[0]) / L_s, (c1[1] - c0[1]) / L_s
            ep_refs.append((c0, (ux, uy), w_s))
            ep_refs.append((c1, (-ux, -uy), w_s))
        miters: list[Polygon] = []
        n_r = len(ep_refs)
        for i in range(n_r):
            p_i, (u1x, u1y), t1 = ep_refs[i]
            for j in range(i + 1, n_r):
                p_j, (u2x, u2y), t2 = ep_refs[j]
                if math.hypot(p_i[0] - p_j[0], p_i[1] - p_j[1]) > 5.0:
                    continue
                dot_u = u1x * u2x + u1y * u2y
                if not (-0.985 < dot_u < 0.985):
                    continue
                n1x, n1y = -u1y, u1x
                if n1x * u2x + n1y * u2y > 0:
                    n1x, n1y = -n1x, -n1y
                n2x, n2y = -u2y, u2x
                if n2x * u1x + n2y * u1y > 0:
                    n2x, n2y = -n2x, -n2y
                h1, h2 = t1 * 0.5, t2 * 0.5
                det = u1x * u2y - u1y * u2x
                if abs(det) < 1e-6:
                    continue
                px, py = 0.5 * (p_i[0] + p_j[0]), 0.5 * (p_i[1] + p_j[1])
                q1 = (px + h1 * n1x, py + h1 * n1y)
                q2 = (px + h2 * n2x, py + h2 * n2y)
                s_param = ((q2[0] - q1[0]) * u2y - (q2[1] - q1[1]) * u2x) / det
                mx, my = q1[0] + s_param * u1x, q1[1] + s_param * u1y
                if math.hypot(mx - px, my - py) <= 3.0 * max(h1, h2):
                    mp = Polygon([(px, py), q1, (mx, my), q2]).buffer(0)
                    if not mp.is_empty and mp.area > 1.0:
                        miters.append(mp)
        return miters

    raw_beams: list[dict] = []
    for bm in floor.get("beams", []):
        if bm.get("separate_subplan"):
            continue
        cent = bm["centralized"]
        b_mm = float(cent["b_mm"])
        h_mm = float(cent.get("h_mm", 0.0))
        if bm.get("start_grid") and bm.get("end_grid"):
            x0, y0 = resolve_pt(bm["start_grid"], x_map, y_map, ox, oy)
            x1, y1 = resolve_pt(bm["end_grid"], x_map, y_map, ox, oy)
            orient = "horizontal" if abs(x1 - x0) >= abs(y1 - y0) else "vertical"
        else:
            al = bm["axis_line"]
            orient = al["type"]
            off = float(al.get("offset_mm", 0.0))
            ext_s = float(al.get("extend_start_mm", 0.0))
            ext_e = float(al.get("extend_end_mm", 0.0))
            if orient == "horizontal":
                y0 = oy + y_map[str(al["axis"])] + off
                x0 = ox + x_map[str(al["from"])] - ext_s
                x1 = ox + x_map[str(al["to"])] + ext_e
                y1 = y0
            else:
                x0 = ox + x_map[str(al["axis"])] + off
                y0 = oy + y_map[str(al["from"])] - ext_s
                y1 = oy + y_map[str(al["to"])] + ext_e
                x1 = x0
        L_b = math.hypot(x1 - x0, y1 - y0)
        if L_b < 5.0:
            continue
        al_meta = bm.get("axis_line") if not (bm.get("start_grid") and bm.get("end_grid")) else None
        raw_beams.append({
            "bm": bm, "x0": x0, "y0": y0, "x1": x1, "y1": y1,
            "b": b_mm, "h": h_mm, "L": L_b, "orient": orient,
            "al_axis": str(al_meta["axis"]) if al_meta else None,
            "al_from": str(al_meta["from"]) if al_meta else None,
            "al_to": str(al_meta["to"]) if al_meta else None,
            "al_ext_s": float(al_meta.get("extend_start_mm", 0.0)) if al_meta else 0.0,
            "al_ext_e": float(al_meta.get("extend_end_mm", 0.0)) if al_meta else 0.0,
            "cline": LineString([(x0, y0), (x1, y1)]),
        })

    # Auto-snap terminating beam endpoints that land on a grid axis carrying an eccentric (offset) perpendicular beam
    # directly onto that perpendicular beam's true offset centerline (eliminates gaps at T-junctions & cantilever L-corners!).
    for bi in raw_beams:
        if bi["al_axis"] is None:
            continue
        if bi["orient"] == "vertical":
            if abs(bi["al_ext_s"]) < 1.0 and (all_col_union.is_empty or not Point(bi["x0"], bi["y0"]).within(all_col_union.buffer(5.0))):
                for bj in raw_beams:
                    if bj["orient"] == "horizontal" and bj["al_axis"] == bi["al_from"]:
                        if min(bj["x0"], bj["x1"]) - 350.0 <= bi["x0"] <= max(bj["x0"], bj["x1"]) + 350.0:
                            if 1.0 < abs(bj["y0"] - bi["y0"]) <= 350.0:
                                bi["y0"] = bj["y0"]
                                break
            if abs(bi["al_ext_e"]) < 1.0 and (all_col_union.is_empty or not Point(bi["x1"], bi["y1"]).within(all_col_union.buffer(5.0))):
                for bj in raw_beams:
                    if bj["orient"] == "horizontal" and bj["al_axis"] == bi["al_to"]:
                        if min(bj["x0"], bj["x1"]) - 350.0 <= bi["x1"] <= max(bj["x0"], bj["x1"]) + 350.0:
                            if 1.0 < abs(bj["y0"] - bi["y1"]) <= 350.0:
                                bi["y1"] = bj["y0"]
                                break
        elif bi["orient"] == "horizontal":
            if abs(bi["al_ext_s"]) < 1.0 and (all_col_union.is_empty or not Point(bi["x0"], bi["y0"]).within(all_col_union.buffer(5.0))):
                for bj in raw_beams:
                    if bj["orient"] == "vertical" and bj["al_axis"] == bi["al_from"]:
                        if min(bj["y0"], bj["y1"]) - 350.0 <= bi["y0"] <= max(bj["y0"], bj["y1"]) + 350.0:
                            if 1.0 < abs(bj["x0"] - bi["x0"]) <= 350.0:
                                bi["x0"] = bj["x0"]
                                break
            if abs(bi["al_ext_e"]) < 1.0 and (all_col_union.is_empty or not Point(bi["x1"], bi["y1"]).within(all_col_union.buffer(5.0))):
                for bj in raw_beams:
                    if bj["orient"] == "vertical" and bj["al_axis"] == bi["al_to"]:
                        if min(bj["y0"], bj["y1"]) - 350.0 <= bi["y1"] <= max(bj["y0"], bj["y1"]) + 350.0:
                            if 1.0 < abs(bj["x0"] - bi["x1"]) <= 350.0:
                                bi["x1"] = bj["x0"]
                                break
        bi["L"] = math.hypot(bi["x1"] - bi["x0"], bi["y1"] - bi["y0"])
        bi["cline"] = LineString([(bi["x0"], bi["y0"]), (bi["x1"], bi["y1"])])

    # Exact outer miter closure for true 2-beam L-corners (any angle 45/90/135 deg, any widths/tiers)
    # so L-corners form dead-square/cleanly mitered outer joins with zero notches under unified boolean union.
    beam_polys: list[Polygon] = []
    beam_geoms_meta = []
    for bi in raw_beams:
        poly = make_strip_polygon((bi["x0"], bi["y0"]), (bi["x1"], bi["y1"]), width=bi["b"], offset=0.0)
        bi["poly"] = poly
        if poly:
            beam_polys.append(poly)
            pm.add_segment_boxes((bi["x0"], bi["y0"]), (bi["x1"], bi["y1"]), bi["b"])
        beam_geoms_meta.append((bi["bm"], bi["x0"], bi["y0"], bi["x1"], bi["y1"], bi["b"], bi["orient"]))

    l_corner_segs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    n_rb = len(raw_beams)
    for i in range(n_rb):
        bi = raw_beams[i]
        for j in range(i + 1, n_rb):
            bj = raw_beams[j]
            pts_i = [(bi["x0"], bi["y0"]), (bi["x1"], bi["y1"])]
            pts_j = [(bj["x0"], bj["y0"]), (bj["x1"], bj["y1"])]
            hit_pt = None
            for pxi, pyi in pts_i:
                for pxj, pyj in pts_j:
                    if math.hypot(pxi - pxj, pyi - pyj) <= 5.0:
                        hit_pt = (0.5 * (pxi + pxj), 0.5 * (pyi + pyj))
                        break
                if hit_pt is not None:
                    break
            if hit_pt is None:
                continue
            pt_obj = Point(hit_pt)
            if not all_col_union.is_empty and pt_obj.within(all_col_union.buffer(5.0)):
                continue
            # Only fill L-corners where no third beam passes through this vertex
            third_passes = any(
                k != i and k != j and pt_obj.distance(raw_beams[k]["cline"]) <= 5.0
                for k in range(n_rb)
            )
            if third_passes:
                continue
            l_corner_segs.append(((bi["x0"], bi["y0"]), (bi["x1"], bi["y1"]), bi["b"]))
            l_corner_segs.append(((bj["x0"], bj["y0"]), (bj["x1"], bj["y1"]), bj["b"]))
    if l_corner_segs:
        beam_polys.extend(_compute_miter_polys(l_corner_segs))

    all_beam_union = unary_union(beam_polys).buffer(0) if beam_polys else Polygon()

    # 3. Bearing Walls (strict RC shear/retaining vs masonry separation + mitered corner closure + LL-style openings!)
    rc_wall_polys: list[Polygon] = []
    masonry_wall_polys: list[Polygon] = []
    rc_wall_solid_segs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    masonry_wall_solid_segs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    opening_draw_jobs: list[tuple[tuple[float, float], tuple[float, float], float, str]] = []

    for wall in floor.get("walls", []):
        p0 = resolve_pt(wall["start_grid"], x_map, y_map, ox, oy)
        p1 = resolve_pt(wall["end_grid"], x_map, y_map, ox, oy)
        thick = float(wall.get("thickness_mm", 240.0))
        off = float(wall.get("offset_mm", 0.0))
        is_rc_wall = str(wall.get("kind", "")).lower() in ("shear_wall", "rc_wall", "retaining_wall")

        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        if L < 1.0:
            continue
        ux, uy = dx / L, dy / L
        sx, sy = _consistent_offset_normal(dx, dy)

        openings = sorted(wall.get("openings", []), key=lambda o: float(o["offset_mm"]))
        cut_intervals: list[tuple[float, float, str]] = []
        for op in openings:
            od = float(op["offset_mm"])
            ow = float(op["width_mm"])
            if op.get("from_center", True):
                s_d, e_d = od - ow / 2.0, od + ow / 2.0
            else:
                s_d, e_d = od, od + ow
            s_d, e_d = max(0.0, s_d), min(L, e_d)
            if e_d - s_d > 50.0:
                cut_intervals.append((s_d, e_d, op.get("kind", "window")))

        cur = 0.0
        solid_spans: list[tuple[float, float]] = []
        for s_d, e_d, op_kind in cut_intervals:
            if s_d > cur + 20.0:
                solid_spans.append((cur, s_d))
            op_p0 = (p0[0] + ux * s_d + sx * off, p0[1] + uy * s_d + sy * off)
            op_p1 = (p0[0] + ux * e_d + sx * off, p0[1] + uy * e_d + sy * off)
            op_line = LineString([op_p0, op_p1])
            covered_by_rc_beam = (not all_beam_union.is_empty) and (op_line.intersection(all_beam_union).length > 0.6 * op_line.length)
            if not covered_by_rc_beam:
                opening_draw_jobs.append((op_p0, op_p1, thick, op_kind))
            cur = max(cur, e_d)
        if L > cur + 20.0:
            solid_spans.append((cur, L))

        for s_d, e_d in solid_spans:
            sp0 = (p0[0] + ux * s_d, p0[1] + uy * s_d)
            sp1 = (p0[0] + ux * e_d, p0[1] + uy * e_d)
            poly = make_strip_polygon(sp0, sp1, width=thick, offset=off)
            if poly:
                c0 = (sp0[0] + sx * off, sp0[1] + sy * off)
                c1 = (sp1[0] + sx * off, sp1[1] + sy * off)
                if is_rc_wall:
                    rc_wall_polys.append(poly)
                    rc_wall_solid_segs.append((c0, c1, thick))
                else:
                    masonry_wall_polys.append(poly)
                    masonry_wall_solid_segs.append((c0, c1, thick))
                pm.add_segment_boxes(c0, c1, thick)

    # Exact geometric miter-join closure per wall material group (RC shear/retaining vs masonry -> ZERO false hatching!)
    if rc_wall_solid_segs:
        rc_wall_polys.extend(_compute_miter_polys(rc_wall_solid_segs))
    if masonry_wall_solid_segs:
        masonry_wall_polys.extend(_compute_miter_polys(masonry_wall_solid_segs))

    rc_wall_union = unary_union(rc_wall_polys).buffer(0) if rc_wall_polys else Polygon()
    masonry_wall_union = unary_union(masonry_wall_polys).buffer(0) if masonry_wall_polys else Polygon()
    wall_union_raw = unary_union([rc_wall_union, masonry_wall_union]).buffer(0)
    if not rc_wall_union.is_empty:
        draw_shapely_geometry(msp, rc_wall_union.difference(all_col_union), layer="WALL", hatch_solid=True, hatch_layer="WALL_HATCH")
    if not masonry_wall_union.is_empty:
        masonry_clean = masonry_wall_union.difference(unary_union([all_col_union, rc_wall_union]))
        draw_shapely_geometry(msp, masonry_clean, layer="WALL", hatch_solid=False, hatch_layer=None)

    # Draw masonry/shear-wall openings (LL coupling-beam style: flush outer wall lines at exact +-thick/2!)
    def _draw_clipped_line(lp0: tuple[float, float], lp1: tuple[float, float], layer: str, linetype: str | None = None):
        seg = LineString([lp0, lp1]).difference(all_col_union)
        if seg.is_empty:
            return
        geoms = list(seg.geoms) if hasattr(seg, "geoms") else [seg]
        attribs: dict[str, Any] = {"layer": layer}
        if linetype:
            attribs["linetype"] = linetype
        for g in geoms:
            if isinstance(g, LineString) and g.length > 10.0:
                coords = list(g.coords)
                msp.add_line(coords[0], coords[-1], dxfattribs=attribs)

    for op_p0, op_p1, thick, op_kind in opening_draw_jobs:
        dx, dy = op_p1[0] - op_p0[0], op_p1[1] - op_p0[1]
        L = math.hypot(dx, dy)
        if L < 10.0:
            continue
        nx, ny = -dy / L, dx / L
        half = thick * 0.5
        if op_kind == "window":
            for off_n in (-half, half):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_HOLE",
                    linetype="Continuous",
                )
            sash_off = min(45.0, thick * 0.16)
            for off_n in (-sash_off, sash_off):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_HOLE",
                    linetype="Continuous",
                )
        else:
            for off_n in (-half, half):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_HOLE",
                    linetype="DASHED",
                )

    # Unified Structural Formwork Beam Engine (Identical on Beam, Slab, & Column plans!):
    # - Per company standard 图层线形.dxf + TSSD:
    #   * Outer perimeter edge beams & opening-edge beams -> SOLID (BEAM_CON primary / BEAM_SE_CON secondary)
    #   * General interior beams (solid slab on BOTH sides) -> DASHED (BEAM primary / BEAM_SE secondary)
    #   * Foundation beams -> BASE_BEAM; Coupling beams (kind="coupling_beam") -> WALL_BEAM
    # - ALL intersecting beams boolean-unioned into clean open T/+ junctions with zero crossing lines;
    #   long edges are auto-split at opening boundaries so spans switch crisply between DASHED and SOLID!
    base_obs = unary_union([all_col_union, wall_union_raw]).buffer(0)
    base_obs_eps = base_obs.buffer(0.02, join_style=2) if not base_obs.is_empty else Polygon()
    beam_clean = all_beam_union.difference(base_obs) if not all_beam_union.is_empty else Polygon()

    def _classify_beam_tier(bm: dict) -> str:
        if str(bm.get("kind", "")).lower() == "coupling_beam":
            return "coupling"
        explicit_tier = str(bm.get("beam_tier", "")).strip().lower()
        if explicit_tier in ("primary", "frame", "main"):
            return "primary"
        if explicit_tier in ("secondary", "sec"):
            return "secondary"
        bid = str(bm.get("id", "")).strip().upper()
        if re.match(r"^LL([-0-9A-Z]|$)", bid):
            return "coupling"
        if re.match(r"^(W?KL|KZL|JZL|JKL|DKL|BKL|GL|ZKL|JCL|DL|XKZL)", bid):
            return "primary"
        if re.match(r"^(L|CL|TL|XL|YL|SL)([-0-9A-Z]|$)", bid):
            return "secondary"
        return "primary"

    for bi in raw_beams:
        bi["tier"] = _classify_beam_tier(bi["bm"])
        # Only force both faces SOLID for upturned beams or explicit CONTINUOUS override (not generic edge beams!)
        bi["is_edge_forced"] = bool(bi["bm"].get("is_upturned", False)) or str(bi["bm"].get("linetype", "")).upper() == "CONTINUOUS"

    # Build exact solid slab footprint & opening polygons for edge-beam vs interior-beam classification
    solid_slab_polys: list[Polygon] = []
    opening_polys: list[Polygon] = []
    opening_cutters: list[LineString] = []
    for sl in floor.get("slabs", []):
        bg = sl.get("boundary_grids")
        if not bg:
            continue
        sx0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
        sx1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
        sy0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
        sy1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
        if sx0 > sx1:
            sx0, sx1 = sx1, sx0
        if sy0 > sy1:
            sy0, sy1 = sy1, sy0
        if (sx1 - sx0) < 50.0 or (sy1 - sy0) < 50.0:
            continue
        spoly = sbox(sx0, sy0, sx1, sy1)
        skind = str(sl.get("kind", "cast_in_place")).lower()
        if skind in ("opening", "escalator", "stair_flight"):
            opening_polys.append(spoly)
            # Extend opening edges by 900mm so they cleanly slice adjacent beam edges at opening corners
            ext_c = 900.0
            opening_cutters.extend([
                LineString([(sx0, sy0 - ext_c), (sx0, sy1 + ext_c)]),
                LineString([(sx1, sy0 - ext_c), (sx1, sy1 + ext_c)]),
                LineString([(sx0 - ext_c, sy0), (sx1 + ext_c, sy0)]),
                LineString([(sx0 - ext_c, sy1), (sx1 + ext_c, sy1)]),
            ])
        else:
            solid_slab_polys.append(spoly)

    opening_union = unary_union(opening_polys).buffer(0) if opening_polys else Polygon()
    if solid_slab_polys:
        # Buffer by 40mm before subtracting opening so abutting sub-panels never leave hairline seams
        slab_solid_raw = unary_union(solid_slab_polys).buffer(40.0, join_style=2)
    else:
        # Beam-only partial plan fallback: polygonize beam+wall centerlines to infer interior slab footprint
        clines = [bi["cline"] for bi in raw_beams]
        for wall in floor.get("walls", []):
            wp0 = resolve_pt(wall["start_grid"], x_map, y_map, ox, oy)
            wp1 = resolve_pt(wall["end_grid"], x_map, y_map, ox, oy)
            if math.hypot(wp1[0] - wp0[0], wp1[1] - wp0[1]) > 50.0:
                clines.append(LineString([wp0, wp1]))
        poly_cells = list(polygonize(unary_union(clines))) if clines else []
        slab_solid_raw = unary_union(poly_cells).buffer(40.0, join_style=2) if poly_cells else Polygon()

    # Solid interior footprint = solid slabs + columns/walls, minus openings (shrunk 20mm so beam-face openings register cleanly!)
    opening_shrink = opening_union.buffer(-20.0, join_style=2) if not opening_union.is_empty else Polygon()
    solid_footprint = unary_union([slab_solid_raw, all_col_union, wall_union_raw]).difference(opening_shrink).buffer(0)
    solid_footprint_prep = prep(solid_footprint) if not solid_footprint.is_empty else None
    all_beam_prep = prep(all_beam_union) if not all_beam_union.is_empty else None
    cutter_union = unary_union(opening_cutters) if opening_cutters else None

    def _classify_beam_edge_layer(seg: LineString) -> str:
        if mode == "foundation":
            return "BASE_BEAM"
        coords = list(seg.coords)
        p0, p1 = coords[0], coords[-1]
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        if L < 1.0:
            return "BEAM"
        mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
        nx, ny = -dy / L, dx / L
        # Orient normal INWARD toward beam interior
        p_in_test = Point(mx + 22.0 * nx, my + 22.0 * ny)
        p_out_test = Point(mx - 22.0 * nx, my - 22.0 * ny)
        if all_beam_prep is not None and not all_beam_prep.contains(p_in_test) and all_beam_prep.contains(p_out_test):
            nx, ny = -nx, -ny

        # Find owning beam for tier & width (fast bbox filter first)
        probe_in = Point(mx + 25.0 * nx, my + 25.0 * ny)
        tier = "primary"
        b_local = 300.0
        is_forced_solid = False
        best_match = None
        for bi in raw_beams:
            bp = bi.get("poly")
            if bp is None:
                continue
            bx0, by0, bx1, by1 = bp.bounds
            if bx0 - 5.0 <= probe_in.x <= bx1 + 5.0 and by0 - 5.0 <= probe_in.y <= by1 + 5.0:
                if bp.buffer(5.0).contains(probe_in):
                    # Prefer beam whose direction is roughly parallel to seg (not a crossing beam!)
                    bdx, bdy = bi["x1"] - bi["x0"], bi["y1"] - bi["y0"]
                    bL = max(bi["L"], 1.0)
                    align_dot = abs((dx * bdx + dy * bdy) / (L * bL))
                    if best_match is None or align_dot > best_match[0]:
                        best_match = (align_dot, bi)
        if best_match is not None:
            owner = best_match[1]
            tier = owner["tier"]
            b_local = float(owner["b"])
            is_forced_solid = owner["is_edge_forced"]

        if tier == "coupling":
            return "WALL_BEAM"

        is_edge_solid = is_forced_solid
        if not is_edge_solid:
            if solid_footprint_prep is None:
                # Partial/isolated beam drawing with no slabs and no closed bays -> default SOLID so beams are visible!
                is_edge_solid = True
            else:
                # True top-down structural projection rule (GB/T 50105 & TSSD):
                # Tight 45mm probe outside THIS edge prevents jumping across 100-150mm seismic joints or narrow pipe shafts!
                probe_d = 45.0
                p_near = Point(mx - probe_d * nx, my - probe_d * ny)
                near_has_slab = solid_footprint_prep.contains(p_near)
                is_edge_solid = not near_has_slab

        if tier == "secondary":
            return "BEAM_SE_CON" if is_edge_solid else "BEAM_SE"
        return "BEAM_CON" if is_edge_solid else "BEAM"

    def _extract_clean_ring_segments(ring_coords) -> list[LineString]:
        pts = list(ring_coords)
        if len(pts) >= 2 and math.hypot(pts[0][0] - pts[-1][0], pts[0][1] - pts[-1][1]) < 1e-6:
            pts = pts[:-1]
        dedup: list[tuple[float, float]] = []
        for p in pts:
            if not dedup or math.hypot(p[0] - dedup[-1][0], p[1] - dedup[-1][1]) > 0.1:
                dedup.append((float(p[0]), float(p[1])))
        if len(dedup) >= 2 and math.hypot(dedup[0][0] - dedup[-1][0], dedup[0][1] - dedup[-1][1]) <= 0.1:
            dedup.pop()
        if len(dedup) < 3:
            return []
        corners: list[tuple[float, float]] = []
        m = len(dedup)
        for k in range(m):
            p_prev = dedup[(k - 1) % m]
            p_curr = dedup[k]
            p_next = dedup[(k + 1) % m]
            v1x, v1y = p_curr[0] - p_prev[0], p_curr[1] - p_prev[1]
            v2x, v2y = p_next[0] - p_curr[0], p_next[1] - p_curr[1]
            l1, l2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
            if l1 < 1e-6 or l2 < 1e-6:
                continue
            cross_u = abs((v1x * v2y - v1y * v2x) / (l1 * l2))
            dot_u = (v1x * v2x + v1y * v2y) / (l1 * l2)
            if cross_u > 1e-3 or dot_u < 0.0:
                corners.append(p_curr)
        if len(corners) < 3:
            return []
        nc = len(corners)
        return [LineString([corners[k], corners[(k + 1) % nc]]) for k in range(nc)]

    def _emit_single_beam_subseg(g: LineString) -> None:
        if g.length <= 5.0:
            return
        if not base_obs_eps.is_empty and g.intersection(base_obs_eps).length > 0.98 * g.length:
            return
        sub_pieces = [g]
        if cutter_union is not None and g.length > 300.0 and g.intersects(cutter_union):
            try:
                sp = shapely_split(g, cutter_union)
                sub_pieces = [sg for sg in sp.geoms if sg.geom_type == "LineString" and sg.length > 5.0]
            except Exception:
                sub_pieces = [g]
        for piece in sub_pieces:
            coords = list(piece.coords)
            lyr = _classify_beam_edge_layer(piece)
            msp.add_line(coords[0], coords[-1], dxfattribs={"layer": lyr})

    def _emit_beam_edge(seg: LineString) -> None:
        if seg.length <= 5.0:
            return
        if base_obs.is_empty:
            _emit_single_beam_subseg(seg)
            return
        # Exact 0.000mm subtraction of any portion lying on column/wall faces
        rem = seg.difference(base_obs)
        stack = [rem]
        while stack:
            g = stack.pop()
            if g is None or g.is_empty:
                continue
            if g.geom_type == "LineString":
                _emit_single_beam_subseg(g)
            elif hasattr(g, "geoms"):
                stack.extend(g.geoms)

    def _collect_beam_polys(geom) -> list[Polygon]:
        out_p: list[Polygon] = []
        if geom is None or geom.is_empty:
            return out_p
        if geom.geom_type == "Polygon":
            out_p.append(geom)
        elif hasattr(geom, "geoms"):
            for sub in geom.geoms:
                out_p.extend(_collect_beam_polys(sub))
        return out_p

    for poly in _collect_beam_polys(beam_clean):
        for seg in _extract_clean_ring_segments(poly.exterior.coords):
            _emit_beam_edge(seg)
        for hole in poly.interiors:
            for seg in _extract_clean_ring_segments(hole.coords):
                _emit_beam_edge(seg)

    return beam_geoms_meta, unary_union([wall_union_raw, all_beam_union])


def draw_foundation_layer(
    msp,
    floor: dict,
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float,
    oy: float,
    scale: float,
    pm: PlacementManager,
):
    """
    Draw Foundation Plan elements (authentic 22G101-3 / TSSD standard):
    1. Strip footings (TJBp/TJBj): ONLY outermost widest base perimeter via shapely unary_union
       (NO cluttered inner top/shoulder dashed lines unless draw_step_lines=True!), plus native
       22G101-3 Pingfa callouts (pingfa_lines / tag on every bay) & PUB_DIM b1/b2 width dimensions.
    2. Isolated column footings (DJp/DJj): closed widest base (auto-unioned for combined twin footings),
       4 diagonal pyramid hip lines (inner step ONLY when explicitly specified for stepped DJj),
       native 22G101-3 Pingfa callouts & PUB_DIM b1/b2 + h1/h2 positioning dimensions.
    3. Multi-pile caps (KZJ) & precast piles (FND_PILE) + thickened raft pads + custom foundation_dims.
    """
    fdim_style = f"TSSD_FDIM_{int(scale)}"

    # 1. Strip footings (union outermost base polygons ONLY — clean widest footing line!)
    strip_outer_polys = []
    strip_inner_polys = []
    strip_label_jobs = []
    strip_pingfa_jobs = []

    for sf in floor.get("strip_footings", []):
        p0 = resolve_pt(sf["start_grid"], x_map, y_map, ox, oy)
        p1 = resolve_pt(sf["end_grid"], x_map, y_map, ox, oy)
        w_mm = float(sf["width_mm"])
        off_mm = float(sf.get("offset_mm", 0.0))
        ext_s = float(sf.get("extend_start_mm", w_mm * 0.5))
        ext_e = float(sf.get("extend_end_mm", w_mm * 0.5))
        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        if L < 1.0:
            continue
        ux, uy = dx / L, dy / L
        ep0 = (p0[0] - ux * ext_s, p0[1] - uy * ext_s)
        ep1 = (p1[0] + ux * ext_e, p1[1] + uy * ext_e)
        poly = make_strip_polygon(ep0, ep1, width=w_mm, offset=off_mm)
        if poly:
            strip_outer_polys.append(poly)
        # Inner step line ONLY if explicitly requested for true multi-step TJBj (default False per TSSD practice!)
        if sf.get("draw_step_lines", False):
            step_w = float(sf.get("step_width_mm", 0.0))
            if step_w > 600.0:
                spoly = make_strip_polygon(p0, p1, width=step_w, offset=off_mm)
                if spoly:
                    strip_inner_polys.append(spoly)

        orient = "horizontal" if abs(dx) >= abs(dy) else "vertical"
        # Base-width & eccentricity PUB_DIM dimensions (b1 | b2 relative to wall axis!)
        if sf.get("show_dim", False):
            dt = float(sf.get("dim_t", 0.32))
            mx, my = p0[0] + dx * dt, p0[1] + dy * dt
            if orient == "horizontal":
                y_ax = p0[1]
                splits = sf.get("dim_splits_mm") or [off_mm - w_mm * 0.5, 0.0, off_mm + w_mm * 0.5]
                for i_s in range(len(splits) - 1):
                    ya, yb = y_ax + float(splits[i_s]), y_ax + float(splits[i_s + 1])
                    if abs(yb - ya) < 50.0:
                        continue
                    msp.add_linear_dim(
                        base=(mx, 0.5 * (ya + yb)),
                        p1=(mx, ya),
                        p2=(mx, yb),
                        angle=90,
                        dimstyle=fdim_style,
                        dxfattribs={"layer": "BASE_DIM"},
                    ).render()
                    pm.add_geom_box(mx - 280, min(ya, yb), mx + 280, max(ya, yb))
            else:
                x_ax = p0[0]
                splits = sf.get("dim_splits_mm") or [off_mm - w_mm * 0.5, 0.0, off_mm + w_mm * 0.5]
                for i_s in range(len(splits) - 1):
                    xa, xb = x_ax + float(splits[i_s]), x_ax + float(splits[i_s + 1])
                    if abs(xb - xa) < 50.0:
                        continue
                    msp.add_linear_dim(
                        base=(0.5 * (xa + xb), my),
                        p1=(xa, my),
                        p2=(xb, my),
                        dimstyle=fdim_style,
                        dxfattribs={"layer": "BASE_DIM"},
                    ).render()
                    pm.add_geom_box(min(xa, xb), my - 260, max(xa, xb), my + 260)

        t_pos = float(sf.get("label_t", 0.5))
        lx = p0[0] + dx * t_pos
        ly = p0[1] + dy * t_pos
        if sf.get("pingfa_lines"):
            strip_pingfa_jobs.append((sf["pingfa_lines"], lx, ly, w_mm, off_mm, orient, float(sf.get("label_side", 1.0)), float(sf.get("leader_mm", 450.0)), bool(sf.get("force_side", False))))
        elif sf.get("tag") and not sf.get("hide_label", False):
            strip_label_jobs.append((sf["tag"], lx, ly, w_mm, off_mm, orient, float(sf.get("label_side", 1.0))))

    if strip_outer_polys:
        outer_u = unary_union(strip_outer_polys).buffer(0)
        draw_shapely_geometry(msp, outer_u, layer="BASE", hatch_solid=False)
    if strip_inner_polys:
        inner_u = unary_union(strip_inner_polys).buffer(0)
        draw_shapely_geometry(msp, inner_u, layer="BASE", linetype="DASHED", hatch_solid=False)

    # 2. Isolated footings (DJp/DJj / ZJ, supporting eccentric footing offsets, circular columns, 22G101-3 Pingfa & BASE_DIM!)
    iso_outer_polys = []
    cap_outer_polys = []
    iso_label_jobs = []
    cap_label_jobs = []
    iso_pingfa_jobs = []
    for iso in floor.get("isolated_footings", []):
        cx, cy = resolve_pt(iso["grid_pos"], x_map, y_map, ox, oy)
        fx = cx + float(iso.get("footing_dx_mm", 0.0))
        fy = cy + float(iso.get("footing_dy_mm", 0.0))
        bx = float(iso["bx_mm"])
        by = float(iso["by_mm"])
        cb = float(iso.get("col_b_mm", 500.0))
        ch = float(iso.get("col_h_mm", 500.0))
        hx, hy = bx * 0.5, by * 0.5
        is_circ = iso.get("col_shape") == "circle"
        chx, chy = (cb * 0.5 * 0.7071, cb * 0.5 * 0.7071) if is_circ else (cb * 0.5, ch * 0.5)
        iso_outer_polys.append(sbox(fx - hx, fy - hy, fx + hx, fy + hy))
        step_b = float(iso.get("step_bx_mm", 0.0))
        step_h = float(iso.get("step_by_mm", 0.0))
        if step_b > cb + 100 and step_h > ch + 100:
            shx, shy = step_b * 0.5, step_h * 0.5
            msp.add_lwpolyline([(fx - shx, fy - shy), (fx + shx, fy - shy), (fx + shx, fy + shy), (fx - shx, fy + shy)], close=True, dxfattribs={"layer": "BASE"})
        for sx_s, sy_s in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            msp.add_line((cx + sx_s * chx, cy + sy_s * chy), (fx + sx_s * hx, fy + sy_s * hy), dxfattribs={"layer": "BASE"})
        pm.add_geom_box(fx - hx, fy - hy, fx + hx, fy + hy)

        if iso.get("show_dim", False):
            dy_side = float(iso.get("dim_y_side", -1.0))
            dx_side = float(iso.get("dim_x_side", -1.0))
            if not iso.get("dim_skip_x", False):
                yd = (fy - hy - 380.0) if dy_side < 0 else (fy + hy + 380.0)
                for xa, xb in [(fx - hx, cx), (cx, fx + hx)]:
                    if abs(xb - xa) >= 100.0:
                        msp.add_linear_dim(base=(0.5 * (xa + xb), yd), p1=(xa, fy + dy_side * hy), p2=(xb, fy + dy_side * hy), dimstyle=fdim_style, dxfattribs={"layer": "BASE_DIM"}).render()
                pm.add_geom_box(fx - hx, yd - 240, fx + hx, yd + 240)
            if not iso.get("dim_skip_y", False):
                xd = (fx - hx - 380.0) if dx_side < 0 else (fx + hx + 380.0)
                for ya, yb in [(fy - hy, cy), (cy, fy + hy)]:
                    if abs(yb - ya) >= 100.0:
                        msp.add_linear_dim(base=(xd, 0.5 * (ya + yb)), p1=(fx + dx_side * hx, ya), p2=(fx + dx_side * hx, yb), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "BASE_DIM"}).render()
                pm.add_geom_box(xd - 240, fy - hy, xd + 240, fy + hy)

        if iso.get("pingfa_lines"):
            iso_pingfa_jobs.append((iso["pingfa_lines"], fx, fy, hx, hy, float(iso.get("label_x_side", 1.0)), float(iso.get("label_y_side", 1.0)), float(iso.get("leader_mm", 480.0)), bool(iso.get("force_side", False))))
        elif iso.get("show_label", True):
            iso_label_jobs.append((iso["id"], fx, fy, hx, hy))

    # 2b. Multi-pile caps (CAP) & precast square/circular piles (PILE)
    def _draw_single_pile(px: float, py: float, psize: float, pshape: str = "rect"):
        hp = psize * 0.5
        if pshape == "circle":
            msp.add_circle((px, py), radius=hp, dxfattribs={"layer": "PILE"})
            msp.add_line((px - hp * 0.7, py - hp * 0.7), (px + hp * 0.7, py + hp * 0.7), dxfattribs={"layer": "PILE"})
            msp.add_line((px - hp * 0.7, py + hp * 0.7), (px + hp * 0.7, py - hp * 0.7), dxfattribs={"layer": "PILE"})
        else:
            msp.add_lwpolyline([(px - hp, py - hp), (px + hp, py - hp), (px + hp, py + hp), (px - hp, py + hp)], close=True, dxfattribs={"layer": "PILE"})
            msp.add_line((px - hp, py - hp), (px + hp, py + hp), dxfattribs={"layer": "PILE"})
            msp.add_line((px - hp, py + hp), (px + hp, py - hp), dxfattribs={"layer": "PILE"})

    for cap in floor.get("pile_caps", []):
        cx, cy = resolve_pt(cap["grid_pos"], x_map, y_map, ox, oy)
        fx = cx + float(cap.get("cap_dx_mm", 0.0))
        fy = cy + float(cap.get("cap_dy_mm", 0.0))
        if cap.get("polygon_rel"):
            pts = [(fx + float(dx), fy + float(dy)) for dx, dy in cap["polygon_rel"]]
            cpoly = Polygon(pts)
            cap_outer_polys.append(cpoly)
            minx, miny, maxx, maxy = cpoly.bounds
            hx, hy = 0.5 * (maxx - minx), 0.5 * (maxy - miny)
            lfx, lfy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
        else:
            bx = float(cap["bx_mm"])
            by = float(cap["by_mm"])
            hx, hy = bx * 0.5, by * 0.5
            lfx, lfy = fx, fy
            cap_outer_polys.append(sbox(fx - hx, fy - hy, fx + hx, fy + hy))
            step_b = float(cap.get("step_bx_mm", 0.0))
            step_h = float(cap.get("step_by_mm", 0.0))
            if step_b > 200 and step_h > 200:
                shx, shy = step_b * 0.5, step_h * 0.5
                msp.add_lwpolyline([(fx - shx, fy - shy), (fx + shx, fy - shy), (fx + shx, fy + shy), (fx - shx, fy + shy)], close=True, dxfattribs={"layer": "CAP"})
        psize = float(cap.get("pile_size_mm", 450.0))
        pshape = cap.get("pile_shape", "rect")
        for pdx, pdy in cap.get("piles_rel", []):
            _draw_single_pile(fx + float(pdx), fy + float(pdy), psize, pshape)
        pm.add_geom_box(lfx - hx, lfy - hy, lfx + hx, lfy + hy)
        if cap.get("show_label", True):
            cap_label_jobs.append((cap["id"], lfx, lfy, hx, hy))

    for pl in floor.get("piles", []):
        px, py = resolve_pt(pl["grid_pos"], x_map, y_map, ox, oy)
        psz = float(pl.get("size_mm", 450.0))
        _draw_single_pile(px, py, psz, pl.get("shape", "rect"))
        bell_d = float(pl.get("bell_d_mm", 0.0))
        if bell_d > psz:
            msp.add_circle((px, py), radius=bell_d * 0.5, dxfattribs={"layer": "FND_RAFT", "linetype": "DASHED"})
        if pl.get("id") and pl.get("show_label", True):
            r_box = max(psz, bell_d) * 0.5
            iso_label_jobs.append((str(pl["id"]), px, py, r_box, r_box))

    if iso_outer_polys:
        iso_u = unary_union(iso_outer_polys).buffer(0)
        draw_shapely_geometry(msp, iso_u, layer="BASE", hatch_solid=False)
    if cap_outer_polys:
        cap_u = unary_union(cap_outer_polys).buffer(0)
        draw_shapely_geometry(msp, cap_u, layer="CAP", hatch_solid=False)

    # 2c. Explicit custom chained foundation dimensions (BASE_DIM)
    for fdim in floor.get("foundation_dims", []):
        ori = fdim.get("orientation", "horizontal")
        if ori == "horizontal":
            y_base = oy + y_map[str(fdim["y_axis"])] + float(fdim.get("dy_mm", 0.0))
            pts_x = [ox + x_map[str(p["x"])] + float(p.get("dx_mm", 0.0)) for p in fdim["points"]]
            for i_p in range(len(pts_x) - 1):
                xa, xb = pts_x[i_p], pts_x[i_p + 1]
                msp.add_linear_dim(base=(0.5 * (xa + xb), y_base), p1=(xa, y_base), p2=(xb, y_base), dimstyle=fdim_style, dxfattribs={"layer": "BASE_DIM"}).render()
            pm.add_geom_box(min(pts_x), y_base - 250, max(pts_x), y_base + 250)
        else:
            x_base = ox + x_map[str(fdim["x_axis"])] + float(fdim.get("dx_mm", 0.0))
            pts_y = [oy + y_map[str(p["y"])] + float(p.get("dy_mm", 0.0)) for p in fdim["points"]]
            for i_p in range(len(pts_y) - 1):
                ya, yb = pts_y[i_p], pts_y[i_p + 1]
                msp.add_linear_dim(base=(x_base, 0.5 * (ya + yb)), p1=(x_base, ya), p2=(x_base, yb), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "BASE_DIM"}).render()
            pm.add_geom_box(x_base - 250, min(pts_y), x_base + 250, max(pts_y))

    # 3. Thickened raft / mat foundation zones (h=350 / h=450 / h=500)
    raft_h = 2.0 * scale
    for rz in floor.get("raft_zones", []):
        bg = rz["boundary_grids"]
        x0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
        x1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
        y0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
        y1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "FND_RAFT"})
        msp.add_line((x0 + 180, y0 + 180), (x1 - 180, y1 - 180), dxfattribs={"layer": "FND_RAFT"})
        lines = [rz.get("title") or f"筏板 h={int(rz['thickness_mm'])}"]
        if rz.get("rebar_note"):
            lines.append(fmt_rebar(rz["rebar_note"]))
        bw = max(visual_char_units(ln) for ln in lines) * raft_h
        bh = len(lines) * raft_h * 1.35
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        cands = [
            ((cx, cy), (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2)),
            ((x0 + 0.74 * (x1 - x0), cy), (x0 + 0.74 * (x1 - x0) - bw / 2, cy - bh / 2, x0 + 0.74 * (x1 - x0) + bw / 2, cy + bh / 2)),
            ((x0 + 0.26 * (x1 - x0), cy), (x0 + 0.26 * (x1 - x0) - bw / 2, cy - bh / 2, x0 + 0.26 * (x1 - x0) + bw / 2, cy + bh / 2)),
            ((cx, y0 + 0.30 * (y1 - y0)), (cx - bw / 2, y0 + 0.30 * (y1 - y0) - bh / 2, cx + bw / 2, y0 + 0.30 * (y1 - y0) + bh / 2)),
            ((cx, y0 + 0.72 * (y1 - y0)), (cx - bw / 2, y0 + 0.72 * (y1 - y0) - bh / 2, cx + bw / 2, y0 + 0.72 * (y1 - y0) + bh / 2)),
        ]
        (tx, ty), _ = pm.pick_best(cands, register_pad=45.0)
        for idx, ln in enumerate(lines):
            yl = ty + (0.5 * (len(lines) - 1) - idx) * raft_h * 1.35
            add_text(msp, ln, (tx, yl), raft_h, "BASE_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)

    # 4a. Full 22G101-3 Strip Footing Pingfa Callouts (with crisp TSSD leader stems!)
    pf_h = 1.95 * scale
    pf_gap = 2.55 * scale
    for plines, lx, ly, w_mm, off_mm, orient, sgn, lead_ext, force_s in strip_pingfa_jobs:
        flines = [fmt_rebar(ln) for ln in plines]
        bw = max(visual_char_units(ln) for ln in flines) * pf_h
        bh = (len(flines) - 1) * pf_gap + pf_h
        side_list = (sgn,) if force_s else (sgn, -sgn)
        if orient == "horizontal":
            cands = []
            for ss in side_list:
                ey = ly + off_mm + ss * (w_mm * 0.5)
                for le in (lead_ext, lead_ext + 450, lead_ext + 950):
                    for dx_t in (0.0, 900.0, -900.0):
                        ax = lx + dx_t
                        if ss > 0:
                            yb, yt = ey + le, ey + le + bh
                        else:
                            yt, yb = ey - le, ey - le - bh
                        box = (ax + 70, yb, ax + 70 + bw, yt)
                        cands.append(((ax, ey, yb, yt, ss), box))
            (ax, ey, yb, yt, ss), _ = pm.pick_best(cands, register_pad=55.0)
            msp.add_line((ax, ey), (ax, yt if ss > 0 else yb), dxfattribs={"layer": "BASE_TEXT"})
            for idx, ln in enumerate(flines):
                add_text(msp, ln, (ax + 70, yt - pf_h - idx * pf_gap), pf_h, "BASE_TEXT")
        else:
            cands = []
            for ss in side_list:
                ex = lx + off_mm + ss * (w_mm * 0.5)
                for le in (lead_ext, lead_ext + 450, lead_ext + 950):
                    for dy_t in (0.0, 800.0, -800.0):
                        ay = ly + dy_t
                        if ss < 0:
                            xr, xl = ex - le, ex - le - bh
                        else:
                            xl, xr = ex + le, ex + le + bh
                        box = (xl, ay + 70, xr, ay + 70 + bw)
                        cands.append(((ex, ay, xl, xr, ss), box))
            (ex, ay, xl, xr, ss), _ = pm.pick_best(cands, register_pad=55.0)
            msp.add_line((ex, ay), (xl if ss < 0 else xr, ay), dxfattribs={"layer": "BASE_TEXT"})
            for idx, ln in enumerate(flines):
                add_text(msp, ln, (xl + pf_h + idx * pf_gap, ay + 70), pf_h, "BASE_TEXT", rotation=90)

    # 4b. Short 22G101-3 Strip Footing IDs on ALL remaining segments (zero omitted bays!)
    tag_h = 1.95 * scale
    for tag, lx, ly, w_mm, off_mm, orient, sgn in strip_label_jobs:
        tw = visual_char_units(tag) * tag_h
        if orient == "horizontal":
            band_pos = off_mm + sgn * max(360.0, min(w_mm * 0.5 - 220.0, 620.0))
            band_neg = off_mm - sgn * max(360.0, min(w_mm * 0.5 - 220.0, 620.0))
            cands = [
                ((lx, ly + band_pos), (lx - tw / 2, ly + band_pos - tag_h / 2, lx + tw / 2, ly + band_pos + tag_h / 2)),
                ((lx, ly + band_neg), (lx - tw / 2, ly + band_neg - tag_h / 2, lx + tw / 2, ly + band_neg + tag_h / 2)),
                ((lx + 650, ly + band_pos), (lx + 650 - tw / 2, ly + band_pos - tag_h / 2, lx + 650 + tw / 2, ly + band_pos + tag_h / 2)),
            ]
            (px, py), _ = pm.pick_best(cands, register_pad=35.0)
            add_text(msp, tag, (px, py), tag_h, "BASE_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            band_pos = off_mm + sgn * max(380.0, min(w_mm * 0.5 - 220.0, 680.0))
            band_neg = off_mm - sgn * max(380.0, min(w_mm * 0.5 - 220.0, 680.0))
            cands = [
                ((lx + band_pos, ly), (lx + band_pos - tag_h / 2, ly - tw / 2, lx + band_pos + tag_h / 2, ly + tw / 2)),
                ((lx + band_neg, ly), (lx + band_neg - tag_h / 2, ly - tw / 2, lx + band_neg + tag_h / 2, ly + tw / 2)),
                ((lx + band_pos, ly + 650), (lx + band_pos - tag_h / 2, ly + 650 - tw / 2, lx + band_pos + tag_h / 2, ly + 650 + tw / 2)),
            ]
            (px, py), _ = pm.pick_best(cands, register_pad=35.0)
            add_text(msp, tag, (px, py), tag_h, "BASE_TEXT", align=TextEntityAlignment.MIDDLE_CENTER, rotation=90)

    # 4c. Full 22G101-3 Isolated Footing Pingfa Callouts (with leader!) & short IDs
    for plines, fx, fy, hx, hy, sx_p, sy_p, le_p, force_s in iso_pingfa_jobs:
        flines = [fmt_rebar(ln) for ln in plines]
        bw = max(visual_char_units(ln) for ln in flines) * pf_h
        bh = (len(flines) - 1) * pf_gap + pf_h
        quads = [(sx_p, sy_p)] if force_s else [(sx_p, sy_p), (-sx_p, sy_p), (sx_p, -sy_p), (-sx_p, -sy_p)]
        cands = []
        for ssx, ssy in quads:
            px0 = fx + ssx * (hx * 0.65)
            py0 = fy + ssy * hy
            for le in (le_p, le_p + 450.0):
                if ssy > 0:
                    yb, yt = py0 + le, py0 + le + bh
                else:
                    yt, yb = py0 - le, py0 - le - bh
                tx_l = (px0 + 70) if ssx >= 0 else (px0 - 70 - bw)
                box = (tx_l, yb, tx_l + bw, yt)
                cands.append(((px0, py0, tx_l, yb, yt, ssy), box))
        (px0, py0, tx_l, yb, yt, ssy), _ = pm.pick_best(cands, register_pad=55.0)
        msp.add_line((px0, py0), (px0, yt if ssy > 0 else yb), dxfattribs={"layer": "BASE_TEXT"})
        for idx, ln in enumerate(flines):
            add_text(msp, ln, (tx_l, yt - pf_h - idx * pf_gap), pf_h, "BASE_TEXT")

    for iso_id, cx, cy, hx, hy in iso_label_jobs:
        tw = visual_char_units(iso_id) * tag_h
        cands = [
            ((cx + hx + 160, cy - hy + 120), (cx + hx + 160, cy - hy + 120, cx + hx + 160 + tw, cy - hy + 120 + tag_h)),
            ((cx - hx - tw - 160, cy - hy + 120), (cx - hx - tw - 160, cy - hy + 120, cx - hx - 160, cy - hy + 120 + tag_h)),
            ((cx + hx + 160, cy + hy - tag_h - 120), (cx + hx + 160, cy + hy - tag_h - 120, cx + hx + 160 + tw, cy + hy - 120)),
        ]
        (px, py), _ = pm.pick_best(cands, register_pad=45.0)
        add_text(msp, iso_id, (px, py), tag_h, "BASE_TEXT")

    for cap_id, cx, cy, hx, hy in cap_label_jobs:
        tw = visual_char_units(cap_id) * tag_h
        cands = [
            ((cx + hx + 160, cy - hy + 120), (cx + hx + 160, cy - hy + 120, cx + hx + 160 + tw, cy - hy + 120 + tag_h)),
            ((cx - hx - tw - 160, cy - hy + 120), (cx - hx - tw - 160, cy - hy + 120, cx - hx - 160, cy - hy + 120 + tag_h)),
            ((cx + hx + 160, cy + hy - tag_h - 120), (cx + hx + 160, cy + hy - tag_h - 120, cx + hx + 160 + tw, cy + hy - 120)),
        ]
        (px, py), _ = pm.pick_best(cands, register_pad=45.0)
        add_text(msp, cap_id, (px, py), tag_h, "CAP_TEXT")


def draw_beam_annotations(
    msp,
    floor: dict,
    beam_geoms_meta: list,
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float,
    oy: float,
    scale: float,
    pm: PlacementManager,
    text_cfg: dict | None = None,
):
    """
    Authentic 22G101-1 / TSSD beam annotations with semantic layer separation:
    Pass 1: In-situ span rebar on BEAM_INSITU_TEXT + thickened in-beam add_stirrups & hangers on BEAM_ADD / BEAM_ADD_TEXT
    Pass 2: KZ1 outer-corner column labels on COLU_TEXT + COLU_DIM eccentricity dims
    Pass 3: Full 22G101 centralized blocks & leader stems on BEAM_CONC_TEXT
    Pass 4: Duplicate beam tags with short perpendicular leader stems on BEAM_CONC_TEXT
    """
    tcfg = text_cfg or {"mode": "adaptive", "fixed_mm": 2.5}
    is_fixed_txt = (tcfg.get("mode") == "fixed")
    fixed_mm = float(tcfg.get("fixed_mm", 2.5))

    # --- PASS 1: In-situ beam annotations (BEAM_INSITU_TEXT) + Thickened In-Beam Add-Stirrups & Hangers (BEAM_ADD) ---
    insitu_h = (fixed_mm * 0.90 if is_fixed_txt else 1.95) * scale
    insitu_gap = insitu_h * 1.26
    for bm, x0, y0, x1, y1, b_mm, orient in beam_geoms_meta:
        for sp in (bm.get("spans") or bm.get("in_situ_spans") or []):
            mid_lines = []
            if sp.get("mid_bottom"):
                mid_lines.append(fmt_rebar(sp["mid_bottom"]))
            if sp.get("section_override"):
                mid_lines.append(str(sp["section_override"]))
            if sp.get("stirrup_override"):
                mid_lines.append(fmt_rebar(sp["stirrup_override"]))
            if sp.get("side_rebar_override"):
                mid_lines.append(fmt_rebar(sp["side_rebar_override"]))
            if sp.get("elevation_override_m") is not None:
                mid_lines.append(f"({float(sp['elevation_override_m']):+.3f})")

            if orient == "horizontal":
                sa = ox + x_map[str(sp["from_axis"])] + float(sp.get("from_offset_mm", 0.0))
                sb = ox + x_map[str(sp["to_axis"])] + float(sp.get("to_offset_mm", 0.0))
                sm = 0.5 * (sa + sb)
                sp_len = abs(sb - sa)
                sp_h = insitu_h if is_fixed_txt else ((1.50 * scale) if sp_len < 2200.0 else insitu_h)
                sp_gap = sp_h * 1.28
                if sp.get("cantilever_top") or sp.get("mid_top"):
                    t = fmt_rebar(sp.get("cantilever_top") or sp.get("mid_top"))
                    tw = visual_char_units(t) * sp_h
                    cands = [
                        ((sm, y0 + b_mm / 2 + 110), (sm - tw / 2, y0 + b_mm / 2 + 110, sm + tw / 2, y0 + b_mm / 2 + 110 + sp_h)),
                        ((sm - 140, y0 + b_mm / 2 + 310), (sm - 140 - tw / 2, y0 + b_mm / 2 + 310, sm - 140 + tw / 2, y0 + b_mm / 2 + 310 + sp_h)),
                        ((sm - 220, y0 + b_mm / 2 + 110), (sm - 220 - tw / 2, y0 + b_mm / 2 + 110, sm - 220 + tw / 2, y0 + b_mm / 2 + 110 + sp_h)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=40.0)
                    add_text(msp, t, (px, py), sp_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.BOTTOM_CENTER)
                if sp.get("left_support_top"):
                    t = fmt_rebar(sp["left_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((sa + 500, y0 + b_mm / 2 + 110), (sa + 500, y0 + b_mm / 2 + 110, sa + 500 + tw, y0 + b_mm / 2 + 110 + insitu_h)),
                        ((sa + 780, y0 + b_mm / 2 + 110), (sa + 780, y0 + b_mm / 2 + 110, sa + 780 + tw, y0 + b_mm / 2 + 110 + insitu_h)),
                        ((sa + 500, y0 + b_mm / 2 + 370), (sa + 500, y0 + b_mm / 2 + 370, sa + 500 + tw, y0 + b_mm / 2 + 370 + insitu_h)),
                        ((sa + 780, y0 + b_mm / 2 + 370), (sa + 780, y0 + b_mm / 2 + 370, sa + 780 + tw, y0 + b_mm / 2 + 370 + insitu_h)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_INSITU_TEXT")
                if sp.get("right_support_top"):
                    t = fmt_rebar(sp["right_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((sb - 500, y0 + b_mm / 2 + 110), (sb - 500 - tw, y0 + b_mm / 2 + 110, sb - 500, y0 + b_mm / 2 + 110 + insitu_h)),
                        ((sb - 780, y0 + b_mm / 2 + 110), (sb - 780 - tw, y0 + b_mm / 2 + 110, sb - 780, y0 + b_mm / 2 + 110 + insitu_h)),
                        ((sb - 500, y0 + b_mm / 2 + 370), (sb - 500 - tw, y0 + b_mm / 2 + 370, sb - 500, y0 + b_mm / 2 + 370 + insitu_h)),
                        ((sb - 780, y0 + b_mm / 2 + 370), (sb - 780 - tw, y0 + b_mm / 2 + 370, sb - 780, y0 + b_mm / 2 + 370 + insitu_h)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.RIGHT)
                if mid_lines:
                    bw_m = max(visual_char_units(ln) for ln in mid_lines) * sp_h
                    bh_m = (len(mid_lines) - 1) * sp_gap + sp_h
                    cands = [
                        ((sm, y0 - b_mm / 2 - 110), (sm - bw_m / 2, y0 - b_mm / 2 - 110 - bh_m, sm + bw_m / 2, y0 - b_mm / 2 - 110)),
                        ((sm - 140, y0 - b_mm / 2 - 110), (sm - 140 - bw_m / 2, y0 - b_mm / 2 - 110 - bh_m, sm - 140 + bw_m / 2, y0 - b_mm / 2 - 110)),
                        ((sm + 520, y0 - b_mm / 2 - 110), (sm + 520 - bw_m / 2, y0 - b_mm / 2 - 110 - bh_m, sm + 520 + bw_m / 2, y0 - b_mm / 2 - 110)),
                        ((sm - 520, y0 - b_mm / 2 - 110), (sm - 520 - bw_m / 2, y0 - b_mm / 2 - 110 - bh_m, sm - 520 + bw_m / 2, y0 - b_mm / 2 - 110)),
                        ((sm, y0 - b_mm / 2 - 390), (sm - bw_m / 2, y0 - b_mm / 2 - 390 - bh_m, sm + bw_m / 2, y0 - b_mm / 2 - 390)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=45.0)
                    for idx_m, ln in enumerate(mid_lines):
                        add_text(msp, ln, (px, py - idx_m * sp_gap), sp_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.TOP_CENTER)
            else:
                sa = oy + y_map[str(sp["from_axis"])] + float(sp.get("from_offset_mm", 0.0))
                sb = oy + y_map[str(sp["to_axis"])] + float(sp.get("to_offset_mm", 0.0))
                sm = 0.5 * (sa + sb)
                sp_len = abs(sb - sa)
                sp_h = insitu_h if is_fixed_txt else ((1.50 * scale) if sp_len < 2200.0 else insitu_h)
                sp_gap = sp_h * 1.28
                if sp.get("cantilever_top") or sp.get("mid_top"):
                    t = fmt_rebar(sp.get("cantilever_top") or sp.get("mid_top"))
                    tw = visual_char_units(t) * sp_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sm), (x0 - b_mm / 2 - 110 - sp_h, sm - tw / 2, x0 - b_mm / 2 - 110, sm + tw / 2)),
                        ((x0 - b_mm / 2 - 310, sm - 120), (x0 - b_mm / 2 - 310 - sp_h, sm - 120 - tw / 2, x0 - b_mm / 2 - 310, sm - 120 + tw / 2)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=40.0)
                    add_text(msp, t, (px, py), sp_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)
                if sp.get("left_support_top"):
                    t = fmt_rebar(sp["left_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sa + 520), (x0 - b_mm / 2 - 110 - insitu_h, sa + 520, x0 - b_mm / 2 - 110, sa + 520 + tw)),
                        ((x0 - b_mm / 2 - 110, sa + 820), (x0 - b_mm / 2 - 110 - insitu_h, sa + 820, x0 - b_mm / 2 - 110, sa + 820 + tw)),
                        ((x0 - b_mm / 2 - 370, sa + 520), (x0 - b_mm / 2 - 370 - insitu_h, sa + 520, x0 - b_mm / 2 - 370, sa + 520 + tw)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_INSITU_TEXT", rotation=90)
                if sp.get("right_support_top"):
                    t = fmt_rebar(sp["right_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sb - 520), (x0 - b_mm / 2 - 110 - insitu_h, sb - 520 - tw, x0 - b_mm / 2 - 110, sb - 520)),
                        ((x0 - b_mm / 2 - 110, sb - 820), (x0 - b_mm / 2 - 110 - insitu_h, sb - 820 - tw, x0 - b_mm / 2 - 110, sb - 820)),
                        ((x0 - b_mm / 2 - 370, sb - 520), (x0 - b_mm / 2 - 370 - insitu_h, sb - 520 - tw, x0 - b_mm / 2 - 370, sb - 520)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.RIGHT, rotation=90)
                if mid_lines:
                    bw_m = max(visual_char_units(ln) for ln in mid_lines) * sp_h
                    bh_m = (len(mid_lines) - 1) * sp_gap + sp_h
                    cands = [
                        ((x0 + b_mm / 2 + 110, sm), (x0 + b_mm / 2 + 110, sm - bw_m / 2, x0 + b_mm / 2 + 110 + bh_m, sm + bw_m / 2)),
                        ((x0 + b_mm / 2 + 110, sm - 140), (x0 + b_mm / 2 + 110, sm - 140 - bw_m / 2, x0 + b_mm / 2 + 110 + bh_m, sm - 140 + bw_m / 2)),
                        ((x0 + b_mm / 2 + 110, sm + 500), (x0 + b_mm / 2 + 110, sm + 500 - bw_m / 2, x0 + b_mm / 2 + 110 + bh_m, sm + 500 + bw_m / 2)),
                        ((x0 + b_mm / 2 + 110, sm - 500), (x0 + b_mm / 2 + 110, sm - 500 - bw_m / 2, x0 + b_mm / 2 + 110 + bh_m, sm - 500 + bw_m / 2)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=45.0)
                    for idx_m, ln in enumerate(mid_lines):
                        add_text(msp, ln, (px + idx_m * sp_gap, py), sp_h, "BEAM_INSITU_TEXT", align=TextEntityAlignment.TOP_CENTER, rotation=90)

        # Primary-Secondary Beam Intersection Additional Stirrups (BOLD PL strictly INSIDE beam width b_mm!)
        stir_pl_w = min(0.30 * scale, b_mm * 0.14)
        tick_half = max(b_mm * 0.5 - 35.0, b_mm * 0.30)
        for ast in bm.get("add_stirrups", []):
            sec_b = float(ast.get("sec_b_mm", 240.0))
            n_side = int(ast.get("count_each_side", 3))
            step_mm = float(ast.get("spacing_mm", 55.0))
            if orient == "horizontal":
                cx_s = ox + (x_map[str(ast["x_axis"])] + float(ast.get("dx_mm", 0.0)) if "x_axis" in ast else float(ast["at_mm"]))
                for sgn in (-1.0, 1.0):
                    for k in range(n_side):
                        tx_k = cx_s + sgn * (sec_b * 0.5 + 50.0 + k * step_mm)
                        msp.add_lwpolyline(
                            [(tx_k, y0 - tick_half), (tx_k, y0 + tick_half)],
                            dxfattribs={"layer": "BEAM_ADD", "const_width": stir_pl_w},
                        )
            else:
                cy_s = oy + (y_map[str(ast["y_axis"])] + float(ast.get("dy_mm", 0.0)) if "y_axis" in ast else float(ast["at_mm"]))
                for sgn in (-1.0, 1.0):
                    for k in range(n_side):
                        ty_k = cy_s + sgn * (sec_b * 0.5 + 50.0 + k * step_mm)
                        msp.add_lwpolyline(
                            [(x0 - tick_half, ty_k), (x0 + tick_half, ty_k)],
                            dxfattribs={"layer": "BEAM_ADD", "const_width": stir_pl_w},
                        )

        # Hanger bars (吊筋): BOLD PL strictly INSIDE beam width, properly oriented on BOTH H & V beams!
        hg_h = (fixed_mm * 0.85 if is_fixed_txt else 1.75) * scale
        hg_pl_w = min(0.35 * scale, b_mm * 0.15)
        hh = max(min(b_mm * 0.5 - 40.0, 130.0), b_mm * 0.28)
        for hg in bm.get("hangers", []):
            # Support BOTH explicit x_mm/y_mm AND grid-axis x_axis/y_axis (weak-LLM friendly!)
            if "x_mm" in hg:
                hx = ox + float(hg["x_mm"])
            elif "x_axis" in hg and str(hg["x_axis"]) in x_map:
                hx = ox + x_map[str(hg["x_axis"])] + float(hg.get("dx_mm", 0.0))
            else:
                hx = x0
            if "y_mm" in hg:
                hy = oy + float(hg["y_mm"])
            elif "y_axis" in hg and str(hg["y_axis"]) in y_map:
                hy = oy + y_map[str(hg["y_axis"])] + float(hg.get("dy_mm", 0.0))
            else:
                hy = y0
            sec_b = float(hg.get("sec_b_mm", 300.0))
            bot_half = sec_b * 0.5 + 50.0
            slope_dx = max(90.0, hh * 1.25)
            tail_dx = 110.0
            if orient == "horizontal":
                hy_c = y0 if abs(hy - y0) <= b_mm * 0.6 else hy
                pts_h = [
                    (hx - bot_half - slope_dx - tail_dx, hy_c + hh),
                    (hx - bot_half - slope_dx, hy_c + hh),
                    (hx - bot_half, hy_c - hh),
                    (hx + bot_half, hy_c - hh),
                    (hx + bot_half + slope_dx, hy_c + hh),
                    (hx + bot_half + slope_dx + tail_dx, hy_c + hh),
                ]
                msp.add_lwpolyline(pts_h, dxfattribs={"layer": "BEAM_ADD", "const_width": hg_pl_w})
                txt = fmt_rebar(hg["spec"])
                tw = visual_char_units(txt) * hg_h
                cands = [
                    ((hx + 160, hy_c + b_mm * 0.5 + 90), (hx + 160, hy_c + b_mm * 0.5 + 90, hx + 160 + tw, hy_c + b_mm * 0.5 + 90 + hg_h)),
                    ((hx + 160, hy_c - b_mm * 0.5 - 90 - hg_h), (hx + 160, hy_c - b_mm * 0.5 - 90 - hg_h, hx + 160 + tw, hy_c - b_mm * 0.5 - 90)),
                    ((hx - 160 - tw, hy_c + b_mm * 0.5 + 90), (hx - 160 - tw, hy_c + b_mm * 0.5 + 90, hx - 160, hy_c + b_mm * 0.5 + 90 + hg_h)),
                    ((hx - 160 - tw, hy_c - b_mm * 0.5 - 90 - hg_h), (hx - 160 - tw, hy_c - b_mm * 0.5 - 90 - hg_h, hx - 160, hy_c - b_mm * 0.5 - 90)),
                    ((hx + 160, hy_c + b_mm * 0.5 + 320), (hx + 160, hy_c + b_mm * 0.5 + 320, hx + 160 + tw, hy_c + b_mm * 0.5 + 320 + hg_h)),
                ]
                (tx, ty), _ = pm.pick_best(cands, register_pad=35.0)
                add_text(msp, txt, (tx, ty), hg_h, "BEAM_ADD_TEXT")
            else:
                hx_c = x0 if abs(hx - x0) <= b_mm * 0.6 else hx
                pts_h = [
                    (hx_c - hh, hy - bot_half - slope_dx - tail_dx),
                    (hx_c - hh, hy - bot_half - slope_dx),
                    (hx_c + hh, hy - bot_half),
                    (hx_c + hh, hy + bot_half),
                    (hx_c - hh, hy + bot_half + slope_dx),
                    (hx_c - hh, hy + bot_half + slope_dx + tail_dx),
                ]
                msp.add_lwpolyline(pts_h, dxfattribs={"layer": "BEAM_ADD", "const_width": hg_pl_w})
                txt = fmt_rebar(hg["spec"])
                tw = visual_char_units(txt) * hg_h
                cands = [
                    ((hx_c - b_mm * 0.5 - 90, hy + 160), (hx_c - b_mm * 0.5 - 90 - hg_h, hy + 160, hx_c - b_mm * 0.5 - 90, hy + 160 + tw)),
                    ((hx_c + b_mm * 0.5 + 90 + hg_h, hy + 160), (hx_c + b_mm * 0.5 + 90, hy + 160, hx_c + b_mm * 0.5 + 90 + hg_h, hy + 160 + tw)),
                    ((hx_c - b_mm * 0.5 - 90, hy - 160 - tw), (hx_c - b_mm * 0.5 - 90 - hg_h, hy - 160 - tw, hx_c - b_mm * 0.5 - 90, hy - 160)),
                    ((hx_c + b_mm * 0.5 + 90 + hg_h, hy - 160 - tw), (hx_c + b_mm * 0.5 + 90, hy - 160 - tw, hx_c + b_mm * 0.5 + 90 + hg_h, hy - 160)),
                ]
                (tx, ty), _ = pm.pick_best(cands, register_pad=35.0)
                add_text(msp, txt, (tx, ty), hg_h, "BEAM_ADD_TEXT", rotation=90)

    # --- PASS 2: RC Column KZ Labels + Authentic TSSD COLU_DIM Eccentricity Dimensions (22G101-1 §2.2) ---
    x_mid_all = ox + 0.5 * (min(x_map.values()) + max(x_map.values()))
    y_mid_all = oy + 0.5 * (min(y_map.values()) + max(y_map.values()))
    cdim_style = f"TSSD_CDIM_{int(scale)}"
    for col in floor.get("columns", []):
        if col.get("kind") != "rc_column":
            continue
        cx, cy = resolve_pt(col["grid_pos"], x_map, y_map, ox, oy)
        sec = col["section"]
        cb_mm = float(sec.get("b_mm", 500.0))
        ch_mm = float(sec.get("h_mm", 500.0))
        wl = float(sec.get("west_mm", cb_mm * 0.5))
        wr = float(sec.get("east_mm", cb_mm * 0.5))
        hb = float(sec.get("south_mm", ch_mm * 0.5))
        ht = float(sec.get("north_mm", ch_mm * 0.5))

        # Draw authentic TSSD COLU_DIM b1|b2 & h1|h2 linear dimensions on eccentric columns!
        if sec.get("shape", "rect") != "circle" and col.get("show_ecc_dim", False):
            if abs(wl - wr) > 5.0:
                sy_e = float(col.get("ecc_y_side", -1.0 if cy < y_mid_all else 1.0))
                yd = (cy - hb - 280.0) if sy_e < 0 else (cy + ht + 280.0)
                y_face = (cy - hb) if sy_e < 0 else (cy + ht)
                for xa, xb in ((cx - wl, cx), (cx, cx + wr)):
                    if abs(xb - xa) >= 50.0:
                        msp.add_linear_dim(
                            base=(0.5 * (xa + xb), yd),
                            p1=(xa, y_face),
                            p2=(xb, y_face),
                            dimstyle=cdim_style,
                            dxfattribs={"layer": "COLU_DIM"},
                        ).render()
                pm.add_geom_box(cx - wl, yd - 180, cx + wr, yd + 180)
            if abs(hb - ht) > 5.0:
                sx_e = float(col.get("ecc_x_side", -1.0 if cx < x_mid_all else 1.0))
                xd = (cx - wl - 280.0) if sx_e < 0 else (cx + wr + 280.0)
                x_face = (cx - wl) if sx_e < 0 else (cx + wr)
                for ya, yb in ((cy - hb, cy), (cy, cy + ht)):
                    if abs(yb - ya) >= 50.0:
                        msp.add_linear_dim(
                            base=(xd, 0.5 * (ya + yb)),
                            p1=(x_face, ya),
                            p2=(x_face, yb),
                            angle=90,
                            dimstyle=cdim_style,
                            dxfattribs={"layer": "COLU_DIM"},
                        ).render()
                pm.add_geom_box(xd - 180, cy - hb, xd + 180, cy + ht)

        if not col.get("show_label", False):
            continue
        th = 2.4 * scale
        tw = visual_char_units(col["id"]) * th
        is_west = cx < x_mid_all
        is_south = cy < y_mid_all
        q_bl = ((cx - wl - tw - 220, cy - hb - th - 160), (cx - wl - tw - 220, cy - hb - th - 160, cx - wl - 220, cy - hb - 160))
        q_br = ((cx + wr + 220, cy - hb - th - 160), (cx + wr + 220, cy - hb - th - 160, cx + wr + 220 + tw, cy - hb - 160))
        q_tl = ((cx - wl - tw - 220, cy + ht + 160), (cx - wl - tw - 220, cy + ht + 160, cx - wl - 220, cy + ht + 160 + th))
        q_tr = ((cx + wr + 220, cy + ht + 160), (cx + wr + 220, cy + ht + 160, cx + wr + 220 + tw, cy + ht + 160 + th))
        if is_west and is_south:
            cands = [q_bl, q_tl, q_br, q_tr]
        elif (not is_west) and is_south:
            cands = [q_br, q_bl, q_tr, q_tl]
        elif is_west and (not is_south):
            cands = [q_tl, q_tr, q_bl, q_br]
        else:
            cands = [q_tr, q_tl, q_br, q_bl]
        (tx, ty), _ = pm.pick_best(cands, register_pad=60.0)
        add_text(msp, col["id"], (tx, ty), th, "COLU_TEXT")

    # --- PASS 3: Full 22G101-1 / TSSD Centralized Annotation Blocks (BEAM_CONC_TEXT) ---
    txt_h = (fixed_mm if is_fixed_txt else 2.25) * scale
    line_gap = txt_h * 1.31  # Tight professional TSSD pitch
    stem_text_gap = 75.0

    for bm, x0, y0, x1, y1, b_mm, orient in beam_geoms_meta:
        if bm.get("compact_label") or bm.get("hide_label"):
            continue
        cent = bm["centralized"]
        h_val = cent.get("h_mm")
        sec_str = f"{int(b_mm)}x{int(h_val)}" if (h_val and float(h_val) > 0) else f"{int(b_mm)}x?"
        lines = [f"{bm['id']}{bm.get('span_count_tag', '')} {sec_str}"]
        if cent.get("missing_detail_ref"):
            lines.append(f"[待补:{cent['missing_detail_ref']}]")
        st_str = fmt_stirrup(cent.get("stirrup"))
        if st_str:
            lines.append(st_str)
        top_c = fmt_rebar(cent.get("top_continuous"))
        bot_c = fmt_rebar(cent.get("bottom_continuous"))
        if top_c and bot_c:
            lines.append(f"{top_c};{bot_c}")
        elif top_c:
            lines.append(top_c)
        elif bot_c:
            lines.append(f";{bot_c}")
        if cent.get("side_rebar"):
            lines.append(fmt_rebar(cent["side_rebar"]))
        elev_off = cent.get("elevation_offset_m")
        if elev_off is not None and abs(float(elev_off)) > 1e-4:
            lines.append(f"({float(elev_off):+.3f})")

        block_w = max(visual_char_units(ln) for ln in lines) * txt_h
        block_h = (len(lines) - 1) * line_gap + txt_h
        t_pref = float(bm.get("label_t", 0.5))
        side_pref = float(bm.get("label_side", 1.0))
        lead_pref = float(bm.get("leader_mm", 450.0))

        cands = []
        side_order = (side_pref,) if bm.get("force_side") else (side_pref, -side_pref)
        if orient == "horizontal":
            for sgn in side_order:
                for tf in (t_pref, 0.35, 0.65, 0.22, 0.78, 0.50):
                    for l_ext in (lead_pref, lead_pref + 550, lead_pref + 1150, lead_pref + 1900):
                        ax = x0 + (x1 - x0) * tf
                        ay_edge = (y0 + (y1 - y0) * tf) + sgn * (b_mm / 2.0)
                        if sgn > 0:
                            y_bot = ay_edge + l_ext
                            y_top = y_bot + block_h
                            box = (ax + stem_text_gap, y_bot, ax + stem_text_gap + block_w, y_top)
                            sbox_stem = None if bm.get("force_side") else (ax - 25, ay_edge + 50, ax + 25, y_top)
                        else:
                            y_top = ay_edge - l_ext
                            y_bot = y_top - block_h
                            box = (ax + stem_text_gap, y_bot, ax + stem_text_gap + block_w, y_top)
                            sbox_stem = None if bm.get("force_side") else (ax - 25, y_bot, ax + 25, ay_edge - 50)
                        cands.append(((ax, ay_edge, y_bot, y_top, sgn), box, sbox_stem))
            (ax, ay_edge, y_bot, y_top, sgn), _ = pm.pick_best(cands, register_pad=70.0)
            stem_end = y_top if sgn > 0 else y_bot
            msp.add_line((ax, ay_edge), (ax, stem_end), dxfattribs={"layer": "BEAM_CONC_TEXT"})
            for idx, ln in enumerate(lines):
                y_ln = y_top - txt_h - idx * line_gap
                add_text(msp, ln, (ax + stem_text_gap, y_ln), txt_h, "BEAM_CONC_TEXT")
        else:
            for sgn in side_order:
                for tf in (t_pref, 0.35, 0.65, 0.22, 0.78, 0.50):
                    for l_ext in (lead_pref, lead_pref + 550, lead_pref + 1150, lead_pref + 1900):
                        ax_edge = (x0 + (x1 - x0) * tf) + sgn * (b_mm / 2.0)
                        ay = y0 + (y1 - y0) * tf
                        if sgn < 0:
                            x_right = ax_edge - l_ext
                            x_left = x_right - block_h
                            box = (x_left, ay + stem_text_gap, x_right, ay + stem_text_gap + block_w)
                            sbox_stem = None if bm.get("force_side") else (x_left, ay - 25, ax_edge - 50, ay + 25)
                        else:
                            x_left = ax_edge + l_ext
                            x_right = x_left + block_h
                            box = (x_left, ay + stem_text_gap, x_right, ay + stem_text_gap + block_w)
                            sbox_stem = None if bm.get("force_side") else (ax_edge + 50, ay - 25, x_right, ay + 25)
                        cands.append(((ax_edge, ay, x_left, x_right, sgn), box, sbox_stem))
            (ax_edge, ay, x_left, x_right, sgn), _ = pm.pick_best(cands, register_pad=70.0)
            stem_end = x_left if sgn < 0 else x_right
            msp.add_line((ax_edge, ay), (stem_end, ay), dxfattribs={"layer": "BEAM_CONC_TEXT"})
            for idx, ln in enumerate(lines):
                x_col = x_left + txt_h + idx * line_gap
                add_text(msp, ln, (x_col, ay + stem_text_gap), txt_h, "BEAM_CONC_TEXT", rotation=90)

    # --- PASS 4: Duplicate beam tags (with short TSSD perpendicular leader stems on BEAM_CONC_TEXT!) ---
    dup_h = (fixed_mm * 0.92 if is_fixed_txt else 2.1) * scale
    for bm, x0, y0, x1, y1, b_mm, orient in beam_geoms_meta:
        if not bm.get("compact_label") or bm.get("hide_label"):
            continue
        lbl = f"{bm['id']}{bm.get('span_count_tag', '')}"
        tw = visual_char_units(lbl) * dup_h
        t_pref = float(bm.get("label_t", 0.50))
        side_pref = float(bm.get("label_side", 1.0 if orient == "horizontal" else -1.0))
        cands = []
        if orient == "horizontal":
            for sgn in (side_pref, -side_pref):
                for tf in (t_pref, 0.32, 0.68, 0.50, 0.22, 0.78):
                    for l_ext in (320.0, 680.0, 1100.0):
                        ax = x0 + (x1 - x0) * tf
                        ay_edge = y0 + sgn * (b_mm / 2.0)
                        if sgn > 0:
                            y_bot = ay_edge + l_ext
                            y_top = y_bot + dup_h
                            box = (ax + 70, y_bot, ax + 70 + tw, y_top)
                            sbox_stem = (ax - 20, ay_edge + 40, ax + 20, y_top)
                        else:
                            y_top = ay_edge - l_ext
                            y_bot = y_top - dup_h
                            box = (ax + 70, y_bot, ax + 70 + tw, y_top)
                            sbox_stem = (ax - 20, y_bot, ax + 20, ay_edge - 40)
                        cands.append(((ax, ay_edge, y_bot, y_top, sgn), box, sbox_stem))
            (ax, ay_edge, y_bot, y_top, sgn), _ = pm.pick_best(cands, register_pad=55.0)
            msp.add_line((ax, ay_edge), (ax, y_top if sgn > 0 else y_bot), dxfattribs={"layer": "BEAM_CONC_TEXT"})
            add_text(msp, lbl, (ax + 70, y_bot), dup_h, "BEAM_CONC_TEXT")
        else:
            for sgn in (side_pref, -side_pref):
                for tf in (t_pref, 0.35, 0.65, 0.50, 0.22, 0.78):
                    for l_ext in (320.0, 680.0, 1100.0):
                        ax_edge = x0 + sgn * (b_mm / 2.0)
                        ay = y0 + (y1 - y0) * tf
                        if sgn < 0:
                            x_right = ax_edge - l_ext
                            x_left = x_right - dup_h
                            box = (x_left, ay + 70, x_right, ay + 70 + tw)
                            sbox_stem = (x_left, ay - 20, ax_edge - 40, ay + 20)
                        else:
                            x_left = ax_edge + l_ext
                            x_right = x_left + dup_h
                            box = (x_left, ay + 70, x_right, ay + 70 + tw)
                            sbox_stem = (ax_edge + 40, ay - 20, x_right, ay + 20)
                        cands.append(((ax_edge, ay, x_left, x_right, sgn), box, sbox_stem))
            (ax_edge, ay, x_left, x_right, sgn), _ = pm.pick_best(cands, register_pad=55.0)
            msp.add_line((ax_edge, ay), (x_left if sgn < 0 else x_right, ay), dxfattribs={"layer": "BEAM_CONC_TEXT"})
            add_text(msp, lbl, (x_left + dup_h, ay + 70), dup_h, "BEAM_CONC_TEXT", rotation=90)


def draw_column_plan_annotations(
    msp,
    floor: dict,
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float,
    oy: float,
    scale: float,
    pm: PlacementManager,
    text_cfg: dict | None = None,
):
    """Dedicated 22G101-1 Column & Shear-Wall Plan annotations (COLU_TEXT, COLU_TH_TEXT, COLU_DIM, WALL_TEXT).

    Draws:
    1. Column section & axis-split dimensions (`b1|b2` in X and `h1|h2` in Y on `COLU_DIM`) for all
       columns on column plans (`show_col_dims=True` by default) or eccentric columns;
    2. Off-grid positioning dimensions (`dx_mm` / `dy_mm` relative to reference grid axis on `COLU_DIM`);
    3. Optional explicit chained/custom `floor["column_dims"]` on `COLU_DIM`;
    4. Collision-free column labels (`COLU_TEXT` / `COLU_TH_TEXT`) and wall labels (`WALL_TEXT`).
    """
    tcfg = text_cfg or {"mode": "adaptive", "fixed_mm": 2.5}
    txt_h = (float(tcfg.get("fixed_mm", 2.5)) if tcfg.get("mode") == "fixed" else 2.25) * scale
    line_gap = txt_h * 1.32
    min_x_all, max_x_all = ox + min(x_map.values()), ox + max(x_map.values())
    min_y_all, max_y_all = oy + min(y_map.values()), oy + max(y_map.values())
    cdim_style = f"TSSD_CDIM_{int(scale)}"
    fdim_style = f"TSSD_FDIM_{int(scale)}"
    show_all_dims = bool(floor.get("show_col_dims", True))

    # Deduplicate identical off-grid positioning dims (e.g. a row of columns all at A+4500)
    drawn_off_x: set[tuple[int, int, int]] = set()
    drawn_off_y: set[tuple[int, int, int]] = set()

    for col in floor.get("columns", []):
        gp = col["grid_pos"]
        cx, cy = resolve_pt(gp, x_map, y_map, ox, oy)
        ref_x = ox + x_map[str(gp["x"])]
        ref_y = oy + y_map[str(gp["y"])]
        dx_off = float(gp.get("dx_mm", 0.0))
        dy_off = float(gp.get("dy_mm", 0.0))
        sec = col["section"]
        cb_mm = float(sec.get("b_mm", 500.0))
        ch_mm = float(sec.get("h_mm", 500.0))
        wl = float(sec.get("west_mm", cb_mm * 0.5))
        wr = float(sec.get("east_mm", cb_mm * 0.5))
        hb = float(sec.get("south_mm", ch_mm * 0.5))
        ht = float(sec.get("north_mm", ch_mm * 0.5))
        ckind = col.get("kind", "rc_column")
        t_layer = "COLU_TH_TEXT" if ckind in ("edge_member", "ybz", "gbz") else "COLU_TEXT"

        # 1. Column section & axis-split dimensions (b1|b2, h1|h2) on COLU_DIM
        is_ecc_x = abs(wl - wr) > 5.0
        is_ecc_y = abs(hb - ht) > 5.0
        want_sec_dim = show_all_dims or is_ecc_x or is_ecc_y or bool(col.get("show_col_dim", False)) or bool(col.get("show_ecc_dim", False))
        if want_sec_dim and sec.get("shape", "rect") != "circle":
            # Prefer bottom & left (TSSD standard), flipping inward on outermost south/west rows
            sy_e = float(col.get("ecc_y_side", 1.0 if abs(cy - min_y_all) < 600.0 else -1.0))
            sx_e = float(col.get("ecc_x_side", 1.0 if abs(cx - min_x_all) < 600.0 else -1.0))
            yd = (cy - hb - 300.0) if sy_e < 0 else (cy + ht + 300.0)
            y_face = (cy - hb) if sy_e < 0 else (cy + ht)
            for xa, xb in ((cx - wl, cx), (cx, cx + wr)):
                if abs(xb - xa) >= 50.0:
                    msp.add_linear_dim(
                        base=(0.5 * (xa + xb), yd),
                        p1=(xa, y_face),
                        p2=(xb, y_face),
                        dimstyle=cdim_style,
                        dxfattribs={"layer": "COLU_DIM"},
                    ).render()
            pm.add_geom_box(cx - wl - 60, yd - 180, cx + wr + 60, yd + 180)

            xd = (cx - wl - 300.0) if sx_e < 0 else (cx + wr + 300.0)
            x_face = (cx - wl) if sx_e < 0 else (cx + wr)
            for ya, yb in ((cy - hb, cy), (cy, cy + ht)):
                if abs(yb - ya) >= 50.0:
                    msp.add_linear_dim(
                        base=(xd, 0.5 * (ya + yb)),
                        p1=(x_face, ya),
                        p2=(x_face, yb),
                        angle=90,
                        dimstyle=cdim_style,
                        dxfattribs={"layer": "COLU_DIM"},
                    ).render()
            pm.add_geom_box(xd - 180, cy - hb - 60, xd + 180, cy + ht + 60)
        elif want_sec_dim and sec.get("shape") == "circle":
            rad = 0.5 * float(sec.get("diameter_mm", sec.get("d_mm", cb_mm)))
            yd = cy - rad - 300.0
            dim_c = msp.add_linear_dim(
                base=(cx, yd),
                p1=(cx - rad, cy - rad),
                p2=(cx + rad, cy - rad),
                dimstyle=cdim_style,
                dxfattribs={"layer": "COLU_DIM"},
            )
            dim_c.dimension.dxf.text = f"D={int(round(rad * 2))}"
            dim_c.render()
            pm.add_geom_box(cx - rad - 60, yd - 180, cx + rad + 60, yd + 180)

        # 2. Off-grid positioning dimensions (dx_mm / dy_mm relative to reference grid axis) on COLU_DIM
        if abs(dx_off) > 5.0:
            key_x = (round(ref_x / 10.0), round(cx / 10.0), round(cy / 100.0))
            if key_x not in drawn_off_x:
                drawn_off_x.add(key_x)
                y_pos_d = cy + ht + 980.0 if (cy + ht + 1200.0 < max_y_all + 200.0) else (cy - hb - 980.0)
                msp.add_linear_dim(
                    base=(0.5 * (ref_x + cx), y_pos_d),
                    p1=(ref_x, cy),
                    p2=(cx, cy),
                    dimstyle=fdim_style,
                    dxfattribs={"layer": "COLU_DIM"},
                ).render()
                pm.add_geom_box(min(ref_x, cx), y_pos_d - 220, max(ref_x, cx), y_pos_d + 220)
        if abs(dy_off) > 5.0:
            key_y = (round(ref_y / 10.0), round(cy / 10.0), round(cx / 2500.0))
            # Avoid duplicating identical Y offset dim on tightly adjacent columns in the same band
            same_row_key = (round(ref_y / 10.0), round(cy / 10.0), 0)
            if (cx <= min_x_all + 12000.0 or cx >= max_x_all - 12000.0 or same_row_key not in drawn_off_y) and key_y not in drawn_off_y:
                drawn_off_y.add(key_y)
                drawn_off_y.add(same_row_key)
                x_pos_d = cx - wl - 980.0 if cx > min_x_all + 1500.0 else (cx + wr + 980.0)
                msp.add_linear_dim(
                    base=(x_pos_d, 0.5 * (ref_y + cy)),
                    p1=(cx, ref_y),
                    p2=(cx, cy),
                    angle=90,
                    dimstyle=fdim_style,
                    dxfattribs={"layer": "COLU_DIM"},
                ).render()
                pm.add_geom_box(x_pos_d - 220, min(ref_y, cy), x_pos_d + 220, max(ref_y, cy))

        # 3. Column ID / full label on COLU_TEXT (collision-free against COLU_DIM via PlacementManager)
        if col.get("compact_label"):
            lines = [str(col["id"])]
        else:
            if sec.get("shape") == "circle":
                diam = float(sec.get("diameter_mm", sec.get("d_mm", cb_mm)))
                lines = [f"{col['id']} D={int(round(diam))}"]
            else:
                lines = [f"{col['id']} {int(cb_mm)}x{int(ch_mm)}"]
            if col.get("rebar_all"):
                lines.append(fmt_rebar(col["rebar_all"]))
            if col.get("stirrup"):
                st = col["stirrup"]
                lines.append(fmt_stirrup(st) if isinstance(st, dict) else fmt_rebar(str(st)))
        bw = max(visual_char_units(ln) for ln in lines) * txt_h
        bh = (len(lines) - 1) * line_gap + txt_h
        cands = [
            ((cx + wr + 260, cy + ht + 200), (cx + wr + 260, cy + ht + 200, cx + wr + 260 + bw, cy + ht + 200 + bh)),
            ((cx - wl - bw - 260, cy + ht + 200), (cx - wl - bw - 260, cy + ht + 200, cx - wl - 260, cy + ht + 200 + bh)),
            ((cx + wr + 260, cy - hb - bh - 200), (cx + wr + 260, cy - hb - bh - 200, cx + wr + 260 + bw, cy - hb - 200)),
            ((cx - wl - bw - 260, cy - hb - bh - 200), (cx - wl - bw - 260, cy - hb - bh - 200, cx - wl - 260, cy - hb - 200)),
            ((cx + wr + 520, cy + ht + 480), (cx + wr + 520, cy + ht + 480, cx + wr + 520 + bw, cy + ht + 480 + bh)),
        ]
        (tx, ty), _ = pm.pick_best(cands, register_pad=55.0)
        for idx, ln in enumerate(lines):
            add_text(msp, ln, (tx, ty + bh - txt_h - idx * line_gap), txt_h, t_layer)

    # Optional explicit custom positioning dimensions on COLU_DIM
    for cdm in floor.get("column_dims", []):
        p1 = resolve_pt(cdm["p1"], x_map, y_map, ox, oy)
        p2 = resolve_pt(cdm["p2"], x_map, y_map, ox, oy)
        ori = str(cdm.get("orientation", "horizontal")).lower()
        off = float(cdm.get("offset_mm", 900.0))
        if ori == "vertical":
            bx = (min(p1[0], p2[0]) - abs(off)) if off < 0 else (max(p1[0], p2[0]) + abs(off))
            d_ent = msp.add_linear_dim(base=(bx, 0.5 * (p1[1] + p2[1])), p1=p1, p2=p2, angle=90, dimstyle=fdim_style, dxfattribs={"layer": "COLU_DIM"})
        elif ori == "aligned":
            d_ent = msp.add_aligned_dim(p1=p1, p2=p2, distance=off, dimstyle=fdim_style, dxfattribs={"layer": "COLU_DIM"})
        else:
            by = (min(p1[1], p2[1]) - abs(off)) if off < 0 else (max(p1[1], p2[1]) + abs(off))
            d_ent = msp.add_linear_dim(base=(0.5 * (p1[0] + p2[0]), by), p1=p1, p2=p2, dimstyle=fdim_style, dxfattribs={"layer": "COLU_DIM"})
        if cdm.get("text_override"):
            d_ent.dimension.dxf.text = str(cdm["text_override"])
        d_ent.render()

    for wall in floor.get("walls", []):
        if not wall.get("id"):
            continue
        p0 = resolve_pt(wall["start_grid"], x_map, y_map, ox, oy)
        p1 = resolve_pt(wall["end_grid"], x_map, y_map, ox, oy)
        mx, my = 0.5 * (p0[0] + p1[0]), 0.5 * (p0[1] + p1[1])
        thick = float(wall.get("thickness_mm", 200.0))
        wl_txt = f"{wall['id']} ({int(thick)})"
        tw = visual_char_units(wl_txt) * txt_h
        orient = "horizontal" if abs(p1[0] - p0[0]) >= abs(p1[1] - p0[1]) else "vertical"
        if orient == "horizontal":
            cands = [
                ((mx, my + thick * 0.5 + 140), (mx - tw / 2, my + thick * 0.5 + 140, mx + tw / 2, my + thick * 0.5 + 140 + txt_h)),
                ((mx, my - thick * 0.5 - 140 - txt_h), (mx - tw / 2, my - thick * 0.5 - 140 - txt_h, mx + tw / 2, my - thick * 0.5 - 140)),
            ]
            (tx, ty), _ = pm.pick_best(cands, register_pad=45.0)
            add_text(msp, wl_txt, (tx, ty), txt_h, "WALL_TEXT", align=TextEntityAlignment.BOTTOM_CENTER)
        else:
            cands = [
                ((mx - thick * 0.5 - 140, my), (mx - thick * 0.5 - 140 - txt_h, my - tw / 2, mx - thick * 0.5 - 140, my + tw / 2)),
                ((mx + thick * 0.5 + 140 + txt_h, my), (mx + thick * 0.5 + 140, my - tw / 2, mx + thick * 0.5 + 140 + txt_h, my + tw / 2)),
            ]
            (tx, ty), _ = pm.pick_best(cands, register_pad=45.0)
            add_text(msp, wl_txt, (tx, ty), txt_h, "WALL_TEXT", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)


def draw_separate_beam_subplans(msp, floor: dict, x_map: dict[str, float], y_map: dict[str, float], ox: float, oy: float, scale: float) -> float:
    """Draw separate-elevation beam subplans cleanly to the right of the main grid (zero sample hardcoding!).
    Returns extra horizontal width (mm) required beyond max_x so the sheet frame never collides."""
    sub_beams = [b for b in floor.get("beams", []) if b.get("separate_subplan")]
    if not sub_beams:
        return 0.0
    sf = scale / 100.0
    max_x_plan = max(x_map.values())
    min_y_plan = min(y_map.values())
    max_y_plan = max(y_map.values())
    base_x = ox + max_x_plan + 6200.0 * sf
    base_y = oy + max_y_plan - 2800.0 * sf
    max_right = ox + max_x_plan

    # Lookup column half-sizes by axis label if present
    col_sz_by_x: dict[str, tuple[float, float]] = {}
    for c in floor.get("columns", []):
        xl = str(c.get("grid_pos", {}).get("x", ""))
        sec = c.get("section", {})
        if xl and xl not in col_sz_by_x:
            cb = float(sec.get("b_mm", sec.get("diameter_mm", 500.0)))
            ch = float(sec.get("h_mm", sec.get("diameter_mm", 500.0)))
            col_sz_by_x[xl] = (cb * 0.5, ch * 0.5)

    for idx, bm in enumerate(sub_beams):
        sy = base_y - idx * (5400.0 * sf)
        raw_axes = bm.get("subplan_axes")
        if raw_axes:
            span_axes = [str(a) for a in raw_axes if str(a) in x_map]
        else:
            # Derive span axes from spans or axis_line endpoints
            derived: list[str] = []
            for sp in bm.get("spans", []):
                for k in ("from_axis", "to_axis"):
                    av = str(sp.get(k, ""))
                    if av in x_map and (not derived or derived[-1] != av):
                        derived.append(av)
            if len(derived) < 2:
                al = bm.get("axis_line", {})
                for k in ("from", "to"):
                    av = str(al.get(k, ""))
                    if av in x_map and av not in derived:
                        derived.append(av)
            span_axes = derived
        if len(span_axes) < 2:
            continue
        x0_orig = x_map[span_axes[0]]
        xs = [base_x + (x_map[a] - x0_orig) for a in span_axes]
        cent = bm["centralized"]
        b_mm = float(cent["b_mm"])
        h_val = cent.get("h_mm")
        sec_str = f"{int(b_mm)}x{int(h_val)}" if (h_val and float(h_val) > 0) else f"{int(b_mm)}x?"

        add_text(msp, bm.get("subplan_title", f"{bm['id']} 独立标高子平面"), (xs[0], sy + 2000.0 * sf), 3.0 * scale, "TITL", style="TSSD_TITLE")
        pad_box = 900.0 * sf
        msp.add_lwpolyline([(xs[0] - pad_box, sy - 1700.0 * sf), (xs[-1] + pad_box, sy - 1700.0 * sf), (xs[-1] + pad_box, sy + 2600.0 * sf), (xs[0] - pad_box, sy + 2600.0 * sf)], close=True, dxfattribs={"layer": "FLOOR", "linetype": "DASHED"})
        max_right = max(max_right, xs[-1] + pad_box + 800.0 * sf)

        col_polys = []
        for ax, cx in zip(span_axes, xs):
            hb_x, hb_y = col_sz_by_x.get(ax, (250.0, 250.0))
            col_polys.append(sbox(cx - hb_x, sy - hb_y, cx + hb_x, sy + hb_y))
            msp.add_line((cx, sy - 900.0 * sf), (cx, sy + 900.0 * sf), dxfattribs={"layer": "AXIS"})
            msp.add_circle((cx, sy - 1250.0 * sf), radius=3.2 * scale, dxfattribs={"layer": "AXIS_NUM"})
            add_text(msp, ax, (cx, sy - 1250.0 * sf), 2.6 * scale, "AXIS_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)

        col_u = unary_union(col_polys)
        draw_shapely_geometry(msp, col_u, layer="COLU", hatch_solid=True, hatch_layer="COLU_HATCH")
        for side_y in (sy - b_mm * 0.5, sy + b_mm * 0.5):
            rem_s = LineString([(xs[0], side_y), (xs[-1], side_y)]).difference(col_u)
            for g in (list(rem_s.geoms) if hasattr(rem_s, "geoms") else [rem_s]):
                if g.geom_type == "LineString" and g.length > 5.0:
                    c = list(g.coords)
                    msp.add_line(c[0], c[-1], dxfattribs={"layer": "BEAM_CON"})

        lines = [f"{bm['id']}{bm.get('span_count_tag', '')} {sec_str}"]
        st_s = fmt_stirrup(cent.get("stirrup"))
        if st_s:
            lines.append(st_s)
        top_c, bot_c = fmt_rebar(cent.get("top_continuous")), fmt_rebar(cent.get("bottom_continuous"))
        if top_c and bot_c:
            lines.append(f"{top_c};{bot_c}")
        elif top_c:
            lines.append(top_c)
        elif bot_c:
            lines.append(f";{bot_c}")
        elev_line = f"({float(cent.get('elevation_offset_m', 0)):+.3f})"
        if bm.get("abs_elevation_m") is not None:
            elev_line += f" [顶标高{float(bm['abs_elevation_m']):.3f}m]"
        lines.append(elev_line)

        mid_idx = max(0, (len(xs) - 1) // 2)
        lx = 0.5 * (xs[mid_idx] + xs[mid_idx + 1])
        txt_h = 2.2 * scale
        line_gap = 2.9 * scale
        y_bot = sy + b_mm / 2 + 350.0 * sf
        y_top = y_bot + (len(lines) - 1) * line_gap + txt_h
        msp.add_line((lx, sy + b_mm / 2), (lx, y_top), dxfattribs={"layer": "BEAM_CONC_TEXT"})
        for li, ln in enumerate(lines):
            add_text(msp, ln, (lx + 75.0 * sf, y_top - txt_h - li * line_gap), txt_h, "BEAM_CONC_TEXT")

        for si, sp in enumerate(bm.get("spans", [])):
            if si + 1 >= len(xs):
                break
            sa, sb = xs[si], xs[si + 1]
            if sa > sb:
                sa, sb = sb, sa
            inset = min(350.0, 0.25 * (sb - sa))
            if sp.get("left_support_top"):
                add_text(msp, fmt_rebar(sp["left_support_top"]), (sa + inset, sy + b_mm / 2 + 100.0 * sf), 1.95 * scale, "BEAM_INSITU_TEXT")
            if sp.get("right_support_top"):
                add_text(msp, fmt_rebar(sp["right_support_top"]), (sb - inset, sy + b_mm / 2 + 100.0 * sf), 1.95 * scale, "BEAM_INSITU_TEXT", align=TextEntityAlignment.RIGHT)
            if sp.get("mid_bottom"):
                add_text(msp, fmt_rebar(sp["mid_bottom"]), (0.5 * (sa + sb), sy - b_mm / 2 - 100.0 * sf), 1.95 * scale, "BEAM_INSITU_TEXT", align=TextEntityAlignment.TOP_CENTER)

    return max(0.0, max_right - (ox + max_x_plan))


def _text_aabb(pos: tuple[float, float], text: str, h: float, align: TextEntityAlignment, rotation: float = 0.0) -> tuple[float, float, float, float]:
    """Compute exact 2D AABB for ANY rotation angle of TSSD TEXT entity matching add_text() geometry."""
    tw = visual_char_units(text) * h
    px, py = float(pos[0]), float(pos[1])
    if align in (TextEntityAlignment.CENTER, TextEntityAlignment.BOTTOM_CENTER, TextEntityAlignment.MIDDLE_CENTER, TextEntityAlignment.TOP_CENTER):
        lx = -0.5 * tw
    elif align in (TextEntityAlignment.RIGHT, TextEntityAlignment.BOTTOM_RIGHT, TextEntityAlignment.MIDDLE_RIGHT, TextEntityAlignment.TOP_RIGHT):
        lx = -tw
    else:
        lx = 0.0
    if align in (TextEntityAlignment.MIDDLE_LEFT, TextEntityAlignment.MIDDLE_CENTER, TextEntityAlignment.MIDDLE_RIGHT, TextEntityAlignment.MIDDLE):
        ly = -0.5 * h
    elif align in (TextEntityAlignment.TOP_LEFT, TextEntityAlignment.TOP_CENTER, TextEntityAlignment.TOP_RIGHT):
        ly = -h
    else:
        ly = 0.0
    rad = math.radians(rotation)
    c, s = math.cos(rad), math.sin(rad)
    corners = [
        (px + x_l * c - y_l * s, py + x_l * s + y_l * c)
        for x_l, y_l in ((lx, ly), (lx + tw, ly), (lx + tw, ly + h), (lx, ly + h))
    ]
    xs_c = [p[0] for p in corners]
    ys_c = [p[1] for p in corners]
    return (min(xs_c), min(ys_c), max(xs_c), max(ys_c))


def _add_bar_geom_to_pm(pm: PlacementManager, orient: str, coord: float, p1: float, p2: float, hook_len: float, is_bottom: bool = False, scale: float = 100.0):
    """Register exact bar body + separate end hooks in PlacementManager (zero phantom solid box under bar!)."""
    half_w = max(34.0, 0.34 * scale)
    hook_w = max(28.0, 0.28 * scale)
    if orient == "H":
        pm.add_geom_box(p1, coord - half_w, p2, coord + half_w)
        if is_bottom:
            pm.add_geom_box(p1, coord, p1 + hook_len, coord + hook_len)
            pm.add_geom_box(p2 - hook_len, coord, p2, coord + hook_len)
        else:
            pm.add_geom_box(p1 - hook_w, coord - hook_len, p1 + hook_w, coord)
            pm.add_geom_box(p2 - hook_w, coord - hook_len, p2 + hook_w, coord)
    else:
        pm.add_geom_box(coord - half_w, p1, coord + half_w, p2)
        if is_bottom:
            pm.add_geom_box(coord - hook_len, p1, coord, p1 + hook_len)
            pm.add_geom_box(coord - hook_len, p2 - hook_len, coord, p2)
        else:
            pm.add_geom_box(coord, p1 - hook_w, coord + hook_len, p1 + hook_w)
            pm.add_geom_box(coord, p2 - hook_w, coord + hook_len, p2 + hook_w)


def _draw_opening_symbol(
    msp,
    sl: dict,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    scale: float,
    pm: PlacementManager | None = None,
    compact_for_beam: bool = False,
) -> None:
    """
    Draw enhanced TSSD/company-standard slab opening, stairwell, or escalator symbol:
    - Closed boundary LWPOLYLINE on FLOOR_HOLE (mandatory for full-room & shaft openings!)
    - Opening symbol: full X-cross for full-room/shaft/atrium openings, single diagonal for stairs,
      landing treads + directional travel arrow + diagonal for escalators, slope arrow for ramps
    - Corner triangle SOLID hatch on FLOOR_HOLE_HATCH
    - Optional opening dimensions on FLOOR_HOLE_DIM + clear label on FLOOR_TEXT
    """
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    w_pan, h_pan = x1 - x0, y1 - y0
    min_dim = min(w_pan, h_pan)
    skind = str(sl.get("kind", "opening")).lower()
    style = str(sl.get("opening_style", "")).lower()

    # 1. Closed opening boundary curve (always FLOOR_HOLE! Pure outline + opening symbol, NO corner triangle hatch!)
    msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "FLOOR_HOLE"})

    # 2. Kind-specific opening symbols (pure TSSD linework: X-cross / stair diagonal / escalator treads+arrow / ramp arrow)
    if skind == "escalator" or style in ("escalator", "escalator_pit"):
        run_dir = str(sl.get("run_dir", "x" if w_pan >= h_pan else "y")).lower()
        msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "FLOOR_HOLE"})
        if run_dir == "x":
            land = min(1200.0, 0.16 * w_pan)
            msp.add_line((x0 + land, y0), (x0 + land, y1), dxfattribs={"layer": "FLOOR_HOLE"})
            msp.add_line((x1 - land, y0), (x1 - land, y1), dxfattribs={"layer": "FLOOR_HOLE"})
            # Step tread bands at both escalator ends
            for kt in range(1, 5):
                dt = kt * min(220.0, (w_pan - 2 * land) * 0.08)
                if x0 + land + dt < cx - 200.0:
                    msp.add_line((x0 + land + dt, y0), (x0 + land + dt, y1), dxfattribs={"layer": "FLOOR_HOLE"})
                if x1 - land - dt > cx + 200.0:
                    msp.add_line((x1 - land - dt, y0), (x1 - land - dt, y1), dxfattribs={"layer": "FLOOR_HOLE"})
            # Directional travel arrow along centerline
            ax_a, ax_b = x0 + land * 0.45, x1 - land * 0.45
            if sl.get("reverse_arrow"):
                ax_a, ax_b = ax_b, ax_a
            msp.add_line((ax_a, cy), (ax_b, cy), dxfattribs={"layer": "FLOOR_HOLE"})
            sgn = 1.0 if ax_b >= ax_a else -1.0
            ah = min(260.0, 0.18 * h_pan)
            msp.add_lwpolyline([(ax_b - sgn * ah, cy + ah * 0.55), (ax_b, cy), (ax_b - sgn * ah, cy - ah * 0.55)], dxfattribs={"layer": "FLOOR_HOLE"})
        else:
            land = min(1200.0, 0.16 * h_pan)
            msp.add_line((x0, y0 + land), (x1, y0 + land), dxfattribs={"layer": "FLOOR_HOLE"})
            msp.add_line((x0, y1 - land), (x1, y1 - land), dxfattribs={"layer": "FLOOR_HOLE"})
            for kt in range(1, 5):
                dt = kt * min(220.0, (h_pan - 2 * land) * 0.08)
                if y0 + land + dt < cy - 200.0:
                    msp.add_line((x0, y0 + land + dt), (x1, y0 + land + dt), dxfattribs={"layer": "FLOOR_HOLE"})
                if y1 - land - dt > cy + 200.0:
                    msp.add_line((x0, y1 - land - dt), (x1, y1 - land - dt), dxfattribs={"layer": "FLOOR_HOLE"})
            ay_a, ay_b = y0 + land * 0.45, y1 - land * 0.45
            if sl.get("reverse_arrow"):
                ay_a, ay_b = ay_b, ay_a
            msp.add_line((cx, ay_a), (cx, ay_b), dxfattribs={"layer": "FLOOR_HOLE"})
            sgn = 1.0 if ay_b >= ay_a else -1.0
            ah = min(260.0, 0.18 * w_pan)
            msp.add_lwpolyline([(cx - ah * 0.55, ay_b - sgn * ah), (cx, ay_b), (cx + ah * 0.55, ay_b - sgn * ah)], dxfattribs={"layer": "FLOOR_HOLE"})
    elif style == "stair":
        msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "FLOOR_HOLE"})
    elif style == "ramp":
        msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "FLOOR_HOLE"})
        run_dir = str(sl.get("run_dir", "x" if w_pan >= h_pan else "y")).lower()
        if run_dir == "x":
            msp.add_line((x0 + 200.0, cy), (x1 - 200.0, cy), dxfattribs={"layer": "FLOOR_HOLE"})
            msp.add_lwpolyline([(x1 - 440.0, cy + 120.0), (x1 - 200.0, cy), (x1 - 440.0, cy - 120.0)], dxfattribs={"layer": "FLOOR_HOLE"})
        else:
            msp.add_line((cx, y0 + 200.0), (cx, y1 - 200.0), dxfattribs={"layer": "FLOOR_HOLE"})
            msp.add_lwpolyline([(cx - 120.0, y1 - 440.0), (cx, y1 - 200.0), (cx + 120.0, y1 - 440.0)], dxfattribs={"layer": "FLOOR_HOLE"})
    else:
        # Full-room opening / shaft / atrium: authentic full X-cross diagonals!
        msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "FLOOR_HOLE"})
        msp.add_line((x0, y1), (x1, y0), dxfattribs={"layer": "FLOOR_HOLE"})

    # 4. Opening dimensions on FLOOR_HOLE_DIM placed cleanly INSIDE opening edges (zero clash with adjacent slabs!)
    if (not compact_for_beam) and sl.get("show_dim", False):
        fdim_style = f"TSSD_FDIM_{int(scale)}"
        in_off = min(380.0, 0.16 * min_dim)
        msp.add_linear_dim(base=(cx, y0 + in_off), p1=(x0, y0), p2=(x1, y0), dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_HOLE_DIM"}).render()
        msp.add_linear_dim(base=(x0 + in_off, cy), p1=(x0, y0), p2=(x0, y1), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_HOLE_DIM"}).render()

    # 5. Opening / stair / escalator label on FLOOR_TEXT
    lbl = sl.get("label") or ("自动扶梯开洞" if skind == "escalator" else ("板开洞" if style == "full_room" else ""))
    if lbl:
        if compact_for_beam:
            lbl_h = 1.65 * scale if min_dim >= 2200.0 else 1.25 * scale
            add_text(msp, lbl, (cx, cy), lbl_h, "FLOOR_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            lbl_h = 2.0 * scale if min_dim >= 2200.0 else 1.45 * scale
            lbl_pos = (cx, y0 + 0.64 * h_pan) if style == "stair" else ((cx, y0 + 0.30 * h_pan) if skind == "escalator" else (cx, cy))
            add_text(msp, lbl, lbl_pos, lbl_h, "FLOOR_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
            if pm is not None:
                pm.add_text_box(*_text_aabb(lbl_pos, lbl, lbl_h, TextEntityAlignment.MIDDLE_CENTER), pad=35.0)


def draw_slabs_layer(
    msp,
    floor: dict,
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float,
    oy: float,
    scale: float,
    pm: PlacementManager,
    support_union=None,
    text_cfg: dict | None = None,
):
    """
    Exact TSSD / company-standard slab reinforcement with semantic layer separation & zero overlap:
    - SLAB_REIN_BOT / SLAB_REIN_TOP: 50mm bold LWPOLYLINE with rebar-to-rebar avoidance
    - Semantic text layers for downstream CAD/BIM parsing:
        * SLAB_BOT_TEXT (ACI 6): bottom rebar specs
        * SLAB_TOP_TEXT (ACI 3): top/support negative rebar & cross-slab rebar specs
        * SLAB_TOP_LEN  (ACI 2): negative bar extension lengths
        * SLAB_TAG      (ACI 4): simplified-mode slab panel tags (LB1/B1)
        * FLOOR_TEXT    (ACI 7): slab thickness h=xxx, elevation offsets, opening/stair/escalator labels
    - Enhanced openings (FLOOR_HOLE / FLOOR_HOLE_HATCH / FLOOR_HOLE_DIM), escalators, stairs & cantilevers
    - Supports both user-selected 'adaptive' and 'fixed' text sizing modes!
    """
    tcfg = text_cfg or {"mode": "adaptive", "fixed_mm": 2.5}
    is_fixed_txt = (tcfg.get("mode") == "fixed")
    fixed_mm = float(tcfg.get("fixed_mm", 2.5))

    pl_w = 0.50 * scale  # Exact 50.0 mm TSSD standard from reference DWG!
    hook_45 = 150.0 / math.sqrt(2.0)  # Exact 150mm 45-deg hook (106.1 x 106.1)!
    neg_hook_std = 150.0              # Exact 150mm 90-deg hook!
    def_bot_fmt = fmt_rebar(floor.get("default_bottom_rebar")) if floor.get("default_bottom_rebar") else ""

    # Pass 0: Resolve all slab geometries, render openings / escalators / stairs / precast YKB, collect cast-in-place panels
    cip_panels: list[tuple[dict, float, float, float, float, float, float]] = []
    for sl in floor.get("slabs", []):
        bg = sl["boundary_grids"]
        x0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
        x1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
        y0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
        y1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
        if x0 > x1:
            x0, x1 = x1, x0
        if y0 > y1:
            y0, y1 = y1, y0
        cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        w_pan, h_pan = x1 - x0, y1 - y0
        skind = str(sl.get("kind", "cast_in_place")).lower()

        if skind in ("opening", "escalator"):
            _draw_opening_symbol(msp, sl, x0, y0, x1, y1, scale, pm=pm, compact_for_beam=False)
            continue

        if skind == "stair_flight":
            msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "FLOOR"})
            tread_mm = float(sl.get("tread_mm", 280.0))
            run_dir = str(sl.get("run_dir", "x"))
            ls_mm = float(sl.get("landing_start_mm", 0.0))
            le_mm = float(sl.get("landing_end_mm", 0.0))
            if run_dir == "x":
                tx_s, tx_e = x0 + ls_mm, x1 - le_mm
                n_tr = max(1, int(round((tx_e - tx_s) / max(tread_mm, 50.0))))
                for kt in range(1, n_tr):
                    tx_k = tx_s + kt * (tx_e - tx_s) / n_tr
                    msp.add_line((tx_k, y0), (tx_k, y1), dxfattribs={"layer": "FLOOR"})
                if le_mm > 50.0:
                    msp.add_line((tx_e, y0), (tx_e, y1), dxfattribs={"layer": "FLOOR"})
                if ls_mm > 50.0:
                    msp.add_line((tx_s, y0), (tx_s, y1), dxfattribs={"layer": "FLOOR"})
                ay_m = cy
                ax_a, ax_b = x0 + 180.0, x1 - 180.0
                if sl.get("reverse_arrow"):
                    ax_a, ax_b = ax_b, ax_a
                msp.add_line((ax_a, ay_m), (ax_b, ay_m), dxfattribs={"layer": "FLOOR_TEXT"})
                sgn = 1.0 if ax_b >= ax_a else -1.0
                msp.add_lwpolyline([(ax_b - sgn * 160.0, ay_m + 85.0), (ax_b, ay_m), (ax_b - sgn * 160.0, ay_m - 85.0)], dxfattribs={"layer": "FLOOR_TEXT"})
            else:
                ty_s, ty_e = y0 + ls_mm, y1 - le_mm
                n_tr = max(1, int(round((ty_e - ty_s) / max(tread_mm, 50.0))))
                for kt in range(1, n_tr):
                    ty_k = ty_s + kt * (ty_e - ty_s) / n_tr
                    msp.add_line((x0, ty_k), (x1, ty_k), dxfattribs={"layer": "FLOOR"})
                ax_m = cx
                ay_a, ay_b = y0 + 180.0, y1 - 180.0
                if sl.get("reverse_arrow"):
                    ay_a, ay_b = ay_b, ay_a
                msp.add_line((ax_m, ay_a), (ax_m, ay_b), dxfattribs={"layer": "FLOOR_TEXT"})
                sgn = 1.0 if ay_b >= ay_a else -1.0
                msp.add_lwpolyline([(ax_m - 85.0, ay_b - sgn * 160.0), (ax_m, ay_b), (ax_m + 85.0, ay_b - sgn * 160.0)], dxfattribs={"layer": "FLOOR_TEXT"})
            if sl.get("label"):
                st_h = 1.65 * scale
                lbl_pos = (cx, y0 + 0.25 * h_pan) if sl.get("label_inside", True) else (cx, y1 + 160.0)
                add_text(msp, sl["label"], lbl_pos, st_h, "FLOOR_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
                pm.add_text_box(*_text_aabb(lbl_pos, sl["label"], st_h, TextEntityAlignment.MIDDLE_CENTER), pad=35.0)
            pm.add_geom_box(x0, y0, x1, y1 + 120.0)
            continue

        if skind == "precast_ykb":
            pad = min(280.0, 0.10 * min(w_pan, h_pan))
            dx0, dy0, dx1, dy1 = x0 + pad, y0 + pad, x1 - pad, y1 - pad
            msp.add_line((dx0, dy0), (dx1, dy1), dxfattribs={"layer": "SLAB_YKB"})
            dlen = math.hypot(dx1 - dx0, dy1 - dy0)
            if dlen > 100.0:
                nx_d, ny_d = -(dy1 - dy0) / dlen * 90.0, (dx1 - dx0) / dlen * 90.0
                msp.add_line((dx0 - nx_d, dy0 - ny_d), (dx0 + nx_d, dy0 + ny_d), dxfattribs={"layer": "SLAB_YKB"})
                msp.add_line((dx1 - nx_d, dy1 - ny_d), (dx1 + nx_d, dy1 + ny_d), dxfattribs={"layer": "SLAB_YKB"})
            span_dir = sl.get("span_dir", "x" if w_pan <= h_pan else "y")
            arr_len = min(0.32 * (w_pan if span_dir == "x" else h_pan), 900.0)
            ah = 140.0
            if span_dir == "x":
                ay_arr = y0 + 0.24 * h_pan
                ax0, ax1 = cx - arr_len, cx + arr_len
                msp.add_line((ax0, ay_arr), (ax1, ay_arr), dxfattribs={"layer": "SLAB_YKB"})
                msp.add_lwpolyline([(ax0 + ah, ay_arr + ah * 0.5), (ax0, ay_arr), (ax0 + ah, ay_arr - ah * 0.5)], dxfattribs={"layer": "SLAB_YKB"})
                msp.add_lwpolyline([(ax1 - ah, ay_arr + ah * 0.5), (ax1, ay_arr), (ax1 - ah, ay_arr - ah * 0.5)], dxfattribs={"layer": "SLAB_YKB"})
            else:
                ax_arr = x0 + 0.78 * w_pan
                ay0, ay1 = cy - arr_len, cy + arr_len
                msp.add_line((ax_arr, ay0), (ax_arr, ay1), dxfattribs={"layer": "SLAB_YKB"})
                msp.add_lwpolyline([(ax_arr - ah * 0.5, ay0 + ah), (ax_arr, ay0), (ax_arr + ah * 0.5, ay0 + ah)], dxfattribs={"layer": "SLAB_YKB"})
                msp.add_lwpolyline([(ax_arr - ah * 0.5, ay1 - ah), (ax_arr, ay1), (ax_arr + ah * 0.5, ay1 - ah)], dxfattribs={"layer": "SLAB_YKB"})

            ykb_lines = [sl.get("ykb_spec", "YKB")]
            if sl.get("plank_len_mm"):
                ykb_lines.append(f"L={int(sl['plank_len_mm'])}")
            if sl.get("sub_note"):
                ykb_lines.append(str(sl["sub_note"]))
            ykb_h = (fixed_mm * 0.85 if is_fixed_txt else (2.15 if min(w_pan, h_pan) >= 2600 else (1.35 if min(w_pan, h_pan) < 2000 else 1.70))) * scale
            bw = max(visual_char_units(ln) for ln in ykb_lines) * ykb_h
            bh = len(ykb_lines) * ykb_h * 1.32
            cands = [
                ((cx, y0 + 0.58 * h_pan), (cx - bw / 2, y0 + 0.58 * h_pan - bh / 2, cx + bw / 2, y0 + 0.58 * h_pan + bh / 2)),
                ((cx, y0 + 0.42 * h_pan), (cx - bw / 2, y0 + 0.42 * h_pan - bh / 2, cx + bw / 2, y0 + 0.42 * h_pan + bh / 2)),
                ((x0 + 0.38 * w_pan, y0 + 0.62 * h_pan), (x0 + 0.38 * w_pan - bw / 2, y0 + 0.62 * h_pan - bh / 2, x0 + 0.38 * w_pan + bw / 2, y0 + 0.62 * h_pan + bh / 2)),
            ]
            (tx, ty), _ = pm.pick_best(cands, register_pad=45.0)
            for idx_y, ln in enumerate(ykb_lines):
                yl = ty + (0.5 * (len(ykb_lines) - 1) - idx_y) * ykb_h * 1.32
                add_text(msp, ln, (tx, yl), ykb_h, "SLAB_YKB", align=TextEntityAlignment.MIDDLE_CENTER)
            continue

        cip_panels.append((sl, x0, y0, x1, y1, w_pan, h_pan))

    # Pass 1A: Draw free edges, dropped-slab hatches, and ALL Top Negative Bars FIRST with active rebar-to-rebar avoidance!
    placed_neg_h: list[tuple[float, float, float]] = []  # (ny, p_l, p_r)
    placed_neg_v: list[tuple[float, float, float]] = []  # (nx, p_b, p_t)
    neg_label_jobs: list[tuple] = []

    def _pick_neg_track(orient: str, nominal: float, lo: float, hi: float, p1: float, p2: float, has_explicit: bool) -> float:
        span = hi - lo
        margin = min(420.0, 0.16 * span)
        cands = [nominal]
        if has_explicit:
            for d in (240.0, -240.0, 460.0, -460.0):
                v = nominal + d
                if lo + margin <= v <= hi - margin:
                    cands.append(v)
        else:
            for fr in (0.65, 0.60, 0.70, 0.54, 0.76, 0.46, 0.36):
                v = lo + span * fr
                if lo + margin <= v <= hi - margin:
                    cands.append(v)
        best_v, best_cost = cands[0], float("inf")
        for idx_c, v in enumerate(cands):
            cost = idx_c * 2.0
            if orient == "H":
                for ny_e, pl_e, pr_e in placed_neg_h:
                    if pl_e < p2 + 120.0 and pr_e > p1 - 120.0:
                        dy = abs(v - ny_e)
                        if dy < 120.0:
                            cost += 50000.0
                        elif dy < 440.0:
                            cost += (440.0 - dy) * 20.0
                for nx_e, pb_e, pt_e in placed_neg_v:
                    if p1 - 60.0 <= nx_e <= p2 + 60.0 and pb_e - 60.0 <= v <= pt_e + 60.0:
                        cost += 2500.0
            else:
                for nx_e, pb_e, pt_e in placed_neg_v:
                    if pb_e < p2 + 120.0 and pt_e > p1 - 120.0:
                        dx = abs(v - nx_e)
                        if dx < 120.0:
                            cost += 50000.0
                        elif dx < 440.0:
                            cost += (440.0 - dx) * 20.0
                for ny_e, pl_e, pr_e in placed_neg_h:
                    if p1 - 60.0 <= ny_e <= p2 + 60.0 and pl_e - 60.0 <= v <= pr_e + 60.0:
                        cost += 2500.0
            if cost < best_cost:
                best_cost, best_v = cost, v
            if cost < 1.0:
                break
        return best_v

    for sl, x0, y0, x1, y1, w_pan, h_pan in cip_panels:
        elev_off = sl.get("elevation_offset_m")
        fdim_style = f"TSSD_FDIM_{int(scale)}"
        for fe in sl.get("free_edges", []):
            fe_ext0 = float(sl.get("free_edge_ext0_mm", 0.0))
            fe_ext1 = float(sl.get("free_edge_ext1_mm", 0.0))
            if fe == "top":
                msp.add_line((x0 - fe_ext0, y1), (x1 + fe_ext1, y1), dxfattribs={"layer": "FLOOR"})
                if sl.get("is_cantilever") or sl.get("show_overhang_dim"):
                    msp.add_linear_dim(base=(x1 + 320.0, 0.5 * (y0 + y1)), p1=(x1, y0), p2=(x1, y1), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_DIM"}).render()
            elif fe == "bottom":
                msp.add_line((x0 - fe_ext0, y0), (x1 + fe_ext1, y0), dxfattribs={"layer": "FLOOR"})
                if sl.get("is_cantilever") or sl.get("show_overhang_dim"):
                    msp.add_linear_dim(base=(x1 + 320.0, 0.5 * (y0 + y1)), p1=(x1, y0), p2=(x1, y1), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_DIM"}).render()
            elif fe == "left":
                msp.add_line((x0, y0 - fe_ext0), (x0, y1 + fe_ext1), dxfattribs={"layer": "FLOOR"})
                if sl.get("is_cantilever") or sl.get("show_overhang_dim"):
                    msp.add_linear_dim(base=(0.5 * (x0 + x1), y1 + 320.0), p1=(x0, y1), p2=(x1, y1), dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_DIM"}).render()
            elif fe == "right":
                msp.add_line((x1, y0 - fe_ext0), (x1, y1 + fe_ext1), dxfattribs={"layer": "FLOOR"})
                if sl.get("is_cantilever") or sl.get("show_overhang_dim"):
                    msp.add_linear_dim(base=(0.5 * (x0 + x1), y1 + 320.0), p1=(x0, y1), p2=(x1, y1), dimstyle=fdim_style, dxfattribs={"layer": "FLOOR_DIM"}).render()
        is_drop_or_wet = (elev_off is not None and abs(float(elev_off)) > 1e-4) or bool(sl.get("hatch_wet", False))
        if is_drop_or_wet:
            drop_pts = [(x0 + 160, y0 + 160), (x1 - 160, y0 + 160), (x1 - 160, y1 - 160), (x0 + 160, y1 - 160)]
            if elev_off is not None and abs(float(elev_off)) > 1e-4:
                msp.add_lwpolyline(drop_pts, close=True, dxfattribs={"layer": "FLOOR", "linetype": "DASH"})
            if ((elev_off is not None and float(elev_off) < -1e-4) or bool(sl.get("hatch_wet", False))) and sl.get("hatch_dropped", True) and (x1 - x0) > 400 and (y1 - y0) > 400:
                ht = msp.add_hatch(dxfattribs={"layer": "FLOOR_HATCH"})
                ht.set_pattern_fill("DOTS", scale=280.0, color=256)
                ht.paths.add_polyline_path(drop_pts, is_closed=True)

        min_dim = min(w_pan, h_pan)
        neg_hook = 120.0 if min_dim < 3000.0 else neg_hook_std
        density_tier = 2 if min_dim < 2200.0 else (1 if min_dim <= 4400.0 else 0)
        for nb in sl.get("negative_bars", []):
            edge = nb["edge"]
            spec = fmt_rebar(nb["spec"])
            sup_type = nb.get("support_type", "interior")
            raw_len = float(nb["len_mm"]) if nb.get("len_mm") is not None else None
            raw_l = float(nb["left_mm"]) if nb.get("left_mm") is not None else None
            raw_r = float(nb["right_mm"]) if nb.get("right_mm") is not None else None
            l_mm = raw_l if raw_l is not None else (raw_len if raw_len is not None else 900.0)
            r_mm = raw_r if raw_r is not None else (raw_len if raw_len is not None else 900.0)
            bm_off = float(nb.get("beam_offset_mm", 0.0))
            has_explicit = ("pos_mm" in nb)

            if edge in {"left", "right"}:
                ex = (x0 if edge == "left" else x1) + bm_off
                nom_ny = (y0 + float(nb["pos_mm"])) if has_explicit else (y0 + h_pan * float(nb.get("pos_frac", 0.65)))
                if sup_type == "exterior":
                    if edge == "left":
                        inward_len = raw_r if (raw_r is not None and raw_r > 0) else (raw_l if (raw_l is not None and raw_l > 0) else (raw_len if (raw_len is not None and raw_len > 0) else 900.0))
                    else:
                        inward_len = raw_l if (raw_l is not None and raw_l > 0) else (raw_r if (raw_r is not None and raw_r > 0) else (raw_len if (raw_len is not None and raw_len > 0) else 900.0))
                    p_l = ex if edge == "left" else ex - inward_len
                    p_r = ex + inward_len if edge == "left" else ex
                    ny = _pick_neg_track("H", nom_ny, y0, y1, p_l, p_r, has_explicit)
                    msp.add_lwpolyline([(p_l, ny - neg_hook), (p_l, ny), (p_r, ny), (p_r, ny - neg_hook)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "H", ny, p_l, p_r, neg_hook, is_bottom=False, scale=scale)
                    placed_neg_h.append((ny, p_l, p_r))
                    neg_label_jobs.append(("H_EXT", ex, ny, p_l, p_r, inward_len, 0.0, spec, nb.get("orig_tag"), density_tier))
                else:
                    p_l, p_r = ex - l_mm, ex + r_mm
                    ny = _pick_neg_track("H", nom_ny, y0, y1, p_l, p_r, has_explicit)
                    msp.add_lwpolyline([(p_l, ny - neg_hook), (p_l, ny), (p_r, ny), (p_r, ny - neg_hook)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "H", ny, p_l, p_r, neg_hook, is_bottom=False, scale=scale)
                    placed_neg_h.append((ny, p_l, p_r))
                    neg_label_jobs.append(("H_INT", ex, ny, p_l, p_r, l_mm, r_mm, spec, nb.get("orig_tag"), density_tier))
            else:
                ey = (y1 if edge == "top" else y0) + bm_off
                nom_nx = (x0 + float(nb["pos_mm"])) if has_explicit else (x0 + w_pan * float(nb.get("pos_frac", 0.65)))
                if sup_type == "exterior":
                    if edge == "top":
                        inward_len = raw_l if (raw_l is not None and raw_l > 0) else (raw_r if (raw_r is not None and raw_r > 0) else (raw_len if (raw_len is not None and raw_len > 0) else 900.0))
                    else:
                        inward_len = raw_r if (raw_r is not None and raw_r > 0) else (raw_l if (raw_l is not None and raw_l > 0) else (raw_len if (raw_len is not None and raw_len > 0) else 900.0))
                    p_b = ey - inward_len if edge == "top" else ey
                    p_t = ey if edge == "top" else ey + inward_len
                    nx = _pick_neg_track("V", nom_nx, x0, x1, p_b, p_t, has_explicit)
                    msp.add_lwpolyline([(nx + neg_hook, p_b), (nx, p_b), (nx, p_t), (nx + neg_hook, p_t)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "V", nx, p_b, p_t, neg_hook, is_bottom=False, scale=scale)
                    placed_neg_v.append((nx, p_b, p_t))
                    neg_label_jobs.append(("V_EXT", nx, ey, p_b, p_t, inward_len, 0.0, spec, nb.get("orig_tag"), density_tier))
                else:
                    p_b, p_t = ey - l_mm, ey + r_mm
                    nx = _pick_neg_track("V", nom_nx, x0, x1, p_b, p_t, has_explicit)
                    msp.add_lwpolyline([(nx + neg_hook, p_b), (nx, p_b), (nx, p_t), (nx + neg_hook, p_t)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "V", nx, p_b, p_t, neg_hook, is_bottom=False, scale=scale)
                    placed_neg_v.append((nx, p_b, p_t))
                    neg_label_jobs.append(("V_INT", nx, ey, p_b, p_t, l_mm, r_mm, spec, nb.get("orig_tag"), density_tier))

    # Cross-slab continuous top bars (22G101-1 §5.3)
    cross_label_jobs: list[tuple] = []
    for cb in floor.get("cross_slab_bars", []):
        spec = fmt_rebar(cb["spec"])
        orient_c = cb.get("orientation", "horizontal")
        ext1 = float(cb.get("ext1_mm", 0.0))
        ext2 = float(cb.get("ext2_mm", 0.0))
        if orient_c == "horizontal":
            xa = ox + x_map[str(cb["from_x"])] + float(cb.get("dx1_mm", 0.0))
            xb = ox + x_map[str(cb["to_x"])] + float(cb.get("dx2_mm", 0.0))
            ny = oy + y_map[str(cb["y_axis"])] + float(cb.get("dy_mm", 0.0))
            p_l, p_r = xa - ext1, xb + ext2
            msp.add_lwpolyline([(p_l, ny - neg_hook_std), (p_l, ny), (p_r, ny), (p_r, ny - neg_hook_std)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "H", ny, p_l, p_r, neg_hook_std, is_bottom=False)
            placed_neg_h.append((ny, p_l, p_r))
            cross_label_jobs.append(("H", xa, xb, ny, ext1, ext2, spec))
        else:
            ya = oy + y_map[str(cb["from_y"])] + float(cb.get("dy1_mm", 0.0))
            yb = oy + y_map[str(cb["to_y"])] + float(cb.get("dy2_mm", 0.0))
            nx = ox + x_map[str(cb["x_axis"])] + float(cb.get("dx_mm", 0.0))
            p_b, p_t = ya - ext1, yb + ext2
            msp.add_lwpolyline([(nx + neg_hook_std, p_b), (nx, p_b), (nx, p_t), (nx + neg_hook_std, p_t)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "V", nx, p_b, p_t, neg_hook_std, is_bottom=False)
            placed_neg_v.append((nx, p_b, p_t))
            cross_label_jobs.append(("V", ya, yb, nx, ext1, ext2, spec))

    # Pass 1B: Draw ALL Bottom Bars (SLAB_REIN_BOT) with active avoidance of ALL entering negative bars!
    slab_label_jobs: list[tuple] = []
    for sl, x0, y0, x1, y1, w_pan, h_pan in cip_panels:
        elev_off = sl.get("elevation_offset_m")
        br_obj = sl.get("bottom_rebar") or {}
        bx = fmt_rebar(sl.get("bottom_x") or (br_obj.get("x") if isinstance(br_obj, dict) else None))
        by = fmt_rebar(sl.get("bottom_y") or (br_obj.get("y") if isinstance(br_obj, dict) else None))

        # Collect ALL floor negative bars overlapping this sub-panel's interior
        pan_h_negs = [(ny, pl, pr) for ny, pl, pr in placed_neg_h if pl < x1 - 60.0 and pr > x0 + 60.0 and y0 + 50.0 < ny < y1 - 50.0]
        pan_v_negs = [(nx, pb, pt) for nx, pb, pt in placed_neg_v if pb < y1 - 60.0 and pt > y0 + 60.0 and x0 + 50.0 < nx < x1 - 50.0]

        def _pick_bot_y() -> float:
            fracs = [0.36, 0.32, 0.40, 0.28, 0.46, 0.52, 0.22, 0.74, 0.80]
            best_y, best_cost = y0 + 0.36 * h_pan, float("inf")
            for idx_f, fr in enumerate(fracs):
                cy_c = y0 + fr * h_pan
                cost = idx_f * 3.0
                if support_union is not None and (not support_union.is_empty) and w_pan > 900.0:
                    if LineString([(x0 + 350.0, cy_c), (x1 - 350.0, cy_c)]).intersects(support_union):
                        cost += 20000.0
                for ny_e, _, _ in pan_h_negs:
                    dy = abs(cy_c - ny_e)
                    if dy < 140.0:
                        cost += 15000.0
                    elif dy < 420.0:
                        cost += (420.0 - dy) * 18.0
                for _, pb_e, pt_e in pan_v_negs:
                    if pb_e - 50.0 <= cy_c <= pt_e + 50.0:
                        cost += 2800.0
                if cost < best_cost:
                    best_cost, best_y = cost, cy_c
                if cost < 1.0:
                    break
            return best_y

        def _pick_bot_x() -> float:
            fracs = [0.36, 0.32, 0.40, 0.28, 0.46, 0.52, 0.22, 0.74, 0.80]
            best_x, best_cost = x0 + 0.36 * w_pan, float("inf")
            for idx_f, fr in enumerate(fracs):
                cx_c = x0 + fr * w_pan
                cost = idx_f * 3.0
                if support_union is not None and (not support_union.is_empty) and h_pan > 900.0:
                    if LineString([(cx_c, y0 + 350.0), (cx_c, y1 - 350.0)]).intersects(support_union):
                        cost += 20000.0
                for nx_e, _, _ in pan_v_negs:
                    dx = abs(cx_c - nx_e)
                    if dx < 140.0:
                        cost += 15000.0
                    elif dx < 420.0:
                        cost += (420.0 - dx) * 18.0
                for _, pl_e, pr_e in pan_h_negs:
                    if pl_e - 50.0 <= cx_c <= pr_e + 50.0:
                        cost += 2800.0
                if cost < best_cost:
                    best_cost, best_x = cost, cx_c
                if cost < 1.0:
                    break
            return best_x

        bar_y = _pick_bot_y()
        bar_x = _pick_bot_x()

        if bx:
            pts_bx = [(x0 + hook_45, bar_y + hook_45), (x0, bar_y), (x1, bar_y), (x1 - hook_45, bar_y + hook_45)]
            msp.add_lwpolyline(pts_bx, dxfattribs={"layer": "SLAB_REIN_BOT", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "H", bar_y, x0, x1, hook_45, is_bottom=True)
        if by:
            pts_by = [(bar_x - hook_45, y0 + hook_45), (bar_x, y0), (bar_x, y1), (bar_x - hook_45, y1 - hook_45)]
            msp.add_lwpolyline(pts_by, dxfattribs={"layer": "SLAB_REIN_BOT", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "V", bar_x, y0, y1, hook_45, is_bottom=True)

        tx_explicit = fmt_rebar(sl.get("top_x"))
        ty_explicit = fmt_rebar(sl.get("top_y"))
        tx_spec = tx_explicit or (bx if sl.get("double_layer") else "")
        ty_spec = ty_explicit or (by if sl.get("double_layer") else "")
        ty_line: float | None = None
        tx_line: float | None = None
        if tx_spec:
            nom_ty = bar_y + (260.0 if (bar_y < y0 + 0.65 * h_pan) else -260.0)
            ty_line = _pick_neg_track("H", nom_ty, y0, y1, x0, x1, False)
            msp.add_lwpolyline([(x0, ty_line - neg_hook_std), (x0, ty_line), (x1, ty_line), (x1, ty_line - neg_hook_std)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "H", ty_line, x0, x1, neg_hook_std, is_bottom=False, scale=scale)
            placed_neg_h.append((ty_line, x0, x1))
        if ty_spec:
            nom_tx = bar_x + (-260.0 if (bar_x > x0 + 0.35 * w_pan) else 260.0)
            tx_line = _pick_neg_track("V", nom_tx, x0, x1, y0, y1, False)
            msp.add_lwpolyline([(tx_line + neg_hook_std, y0), (tx_line, y0), (tx_line, y1), (tx_line + neg_hook_std, y1)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "V", tx_line, y0, y1, neg_hook_std, is_bottom=False, scale=scale)
            placed_neg_v.append((tx_line, y0, y1))

        bx_lbl, by_lbl = bx, by
        tx_lbl, ty_lbl = "", ""
        if sl.get("double_layer") and bx_lbl and not tx_explicit and not ty_explicit:
            bx_lbl = f"双层双向 {bx_lbl}" if bx_lbl == by_lbl else f"B&T:{bx_lbl}"
            if by_lbl and by_lbl != bx:
                by_lbl = f"B&T:{by_lbl}"
            elif bx_lbl.startswith("双层双向 "):
                by_lbl = ""
        else:
            if tx_explicit:
                tx_lbl = tx_explicit
            if ty_explicit:
                ty_lbl = ty_explicit
            if def_bot_fmt:
                if bx_lbl == def_bot_fmt:
                    bx_lbl = ""
                if by_lbl == def_bot_fmt:
                    by_lbl = ""

        slab_label_jobs.append((sl, x0, y0, x1, y1, w_pan, h_pan, bar_x, bar_y, bx_lbl, by_lbl, elev_off, tx_lbl, ty_lbl, tx_line, ty_line))

    # Helper: smart collision-checked placement for EVERY slab text with explicit semantic layer!
    def _place_smart(
        text: str,
        raw_cands: list[tuple[float, float, TextEntityAlignment, float]],
        layer: str = "FLOOR_TEXT",
        rotation: float = 0.0,
        pad: float = 20.0,
    ):
        """raw_cands: list of (px, py, align, height). Automatically picks 0-overlap candidate & registers in pm."""
        cands = [((px, py, aln, ch), _text_aabb((px, py), text, ch, aln, rotation)) for px, py, aln, ch in raw_cands]
        (px, py, aln, ch), box, _ = pm.pick_best_with_score(cands, register_pad=pad, register=True)
        add_text(msp, text, (px, py), ch, layer, align=aln, rotation=rotation)
        return px, py, aln, ch, box

    # Pass 2A: Place ALL Cross-slab continuous top bar labels (SLAB_TOP_TEXT & SLAB_TOP_LEN)
    for orient_c, a0, a1, coord, ext1, ext2, spec in cross_label_jobs:
        ch = (fixed_mm if is_fixed_txt else 1.75) * scale
        lh = (fixed_mm * 0.88 if is_fixed_txt else 1.55) * scale
        if orient_c == "H":
            mx = 0.5 * (a0 + a1)
            _place_smart(spec, [
                (mx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (mx, coord - 85.0, TextEntityAlignment.TOP_CENTER, ch),
                (mx + 300.0, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (mx - 300.0, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
            ], layer="SLAB_TOP_TEXT", rotation=0.0, pad=22.0)
            if ext1 > 10.0:
                lx = a0 - 0.5 * (150.0 + ext1)
                _place_smart(f"{int(ext1)}", [
                    (lx, coord - 85.0, TextEntityAlignment.TOP_CENTER, lh),
                    (lx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], layer="SLAB_TOP_LEN", rotation=0.0, pad=18.0)
            if ext2 > 10.0:
                rx = a1 + 0.5 * (150.0 + ext2)
                _place_smart(f"{int(ext2)}", [
                    (rx, coord - 85.0, TextEntityAlignment.TOP_CENTER, lh),
                    (rx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], layer="SLAB_TOP_LEN", rotation=0.0, pad=18.0)
        else:
            my = 0.5 * (a0 + a1)
            _place_smart(spec, [
                (coord - 85.0, my, TextEntityAlignment.BOTTOM_CENTER, ch),
                (coord + 85.0, my, TextEntityAlignment.TOP_CENTER, ch),
                (coord - 85.0, my + 300.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (coord - 85.0, my - 300.0, TextEntityAlignment.BOTTOM_CENTER, ch),
            ], layer="SLAB_TOP_TEXT", rotation=90.0, pad=22.0)
            if ext1 > 10.0:
                ly = a0 - 0.5 * (150.0 + ext1)
                _place_smart(f"{int(ext1)}", [
                    (coord + 85.0, ly, TextEntityAlignment.TOP_CENTER, lh),
                    (coord - 85.0, ly, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], layer="SLAB_TOP_LEN", rotation=90.0, pad=18.0)
            if ext2 > 10.0:
                ry = a1 + 0.5 * (150.0 + ext2)
                _place_smart(f"{int(ext2)}", [
                    (coord + 85.0, ry, TextEntityAlignment.TOP_CENTER, lh),
                    (coord - 85.0, ry, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], layer="SLAB_TOP_LEN", rotation=90.0, pad=18.0)

    # Pass 2B: Place ALL Negative-Bar SPEC labels on SLAB_TOP_TEXT
    neg_len_deferred: list[tuple] = []
    bar_clear = 76.0
    sup_half = 150.0
    sup_spec_clear = 215.0

    for kind, ax, ay, p1, p2, len1, len2, spec, orig_tag, density_tier in neg_label_jobs:
        if is_fixed_txt:
            cur_spec_h = fixed_mm * scale
            cur_len_h = fixed_mm * 0.88 * scale
        elif density_tier >= 2:
            cur_spec_h, cur_len_h = 1.15 * scale, 1.02 * scale
        elif density_tier == 1:
            cur_spec_h, cur_len_h = 1.32 * scale, 1.16 * scale
        else:
            cur_spec_h, cur_len_h = 1.72 * scale, 1.50 * scale
        if (not is_fixed_txt) and min(len1, len2 if len2 > 0 else len1) < 420.0:
            cur_len_h = min(cur_len_h, 1.05 * scale)
        cmp_spec_h = cur_spec_h if is_fixed_txt else cur_spec_h * 0.86

        if kind.startswith("H_"):
            sw = visual_char_units(spec) * cur_spec_h
            rcands: list[tuple[float, float, TextEntityAlignment, float]] = []
            if kind == "H_EXT":
                ext_right = (p2 > ax + 10.0)
                slack = min(90.0, 0.4 * max(0.0, len1 - sup_spec_clear - sw))
                if ext_right:
                    sx0 = ax + sup_spec_clear + slack
                    rcands.extend([
                        (sx0, ay + bar_clear, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (ax + sup_spec_clear, ay + bar_clear, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (sx0 + 180.0, ay + bar_clear, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (sx0, ay - bar_clear, TextEntityAlignment.TOP_LEFT, cur_spec_h),
                        (sx0, ay + bar_clear + 150.0, TextEntityAlignment.BOTTOM_LEFT, cmp_spec_h),
                        (ax + sup_spec_clear, ay - bar_clear, TextEntityAlignment.TOP_LEFT, cmp_spec_h),
                    ])
                else:
                    sx0 = ax - sup_spec_clear - slack
                    rcands.extend([
                        (sx0, ay + bar_clear, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (ax - sup_spec_clear, ay + bar_clear, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (sx0 - 180.0, ay + bar_clear, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (sx0, ay - bar_clear, TextEntityAlignment.TOP_RIGHT, cur_spec_h),
                        (sx0, ay + bar_clear + 150.0, TextEntityAlignment.BOTTOM_RIGHT, cmp_spec_h),
                        (ax - sup_spec_clear, ay - bar_clear, TextEntityAlignment.TOP_RIGHT, cmp_spec_h),
                    ])
            else:
                slack_r = min(90.0, 0.4 * max(0.0, len2 - sup_spec_clear - sw))
                slack_l = min(90.0, 0.4 * max(0.0, len1 - sup_spec_clear - sw))
                xr_pos = ax + sup_spec_clear + slack_r
                xl_pos = ax - sup_spec_clear - slack_l
                order = [("L", xl_pos), ("R", xr_pos)] if len1 > len2 + 120.0 else [("R", xr_pos), ("L", xl_pos)]
                for side_tag, sxp in order:
                    aln_u = TextEntityAlignment.BOTTOM_LEFT if side_tag == "R" else TextEntityAlignment.BOTTOM_RIGHT
                    rcands.append((sxp, ay + bar_clear, aln_u, cur_spec_h))
                for side_tag, sxp in order:
                    aln_d = TextEntityAlignment.TOP_LEFT if side_tag == "R" else TextEntityAlignment.TOP_RIGHT
                    rcands.append((sxp, ay - bar_clear, aln_d, cur_spec_h))
                for side_tag, sxp in order:
                    aln_u = TextEntityAlignment.BOTTOM_LEFT if side_tag == "R" else TextEntityAlignment.BOTTOM_RIGHT
                    shift = 180.0 if side_tag == "R" else -180.0
                    rcands.append((sxp + shift, ay + bar_clear, aln_u, cmp_spec_h))
                    rcands.append((sxp, ay + bar_clear + 145.0, aln_u, cmp_spec_h))
            _, _, _, _, sbox_placed = _place_smart(spec, rcands, layer="SLAB_TOP_TEXT", rotation=0.0, pad=20.0)
            if orig_tag and floor.get("show_orig_tag_on_plan", False):
                add_text(msp, str(orig_tag), (0.5 * (sbox_placed[0] + sbox_placed[2]), sbox_placed[3] + 65.0), 1.45 * scale, "CHECK_ORIG_TAG", align=TextEntityAlignment.BOTTOM_CENTER)
            neg_len_deferred.append((kind, ax, ay, p1, p2, len1, len2, cur_len_h))
        else:
            sw = visual_char_units(spec) * cur_spec_h
            rcands = []
            if kind == "V_EXT":
                ext_up = (p2 > ay + 10.0)
                slack = min(90.0, 0.4 * max(0.0, len1 - sup_spec_clear - sw))
                if ext_up:
                    sy0 = ay + sup_spec_clear + slack
                    rcands.extend([
                        (ax - bar_clear, sy0, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (ax - bar_clear, ay + sup_spec_clear, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (ax - bar_clear, sy0 + 180.0, TextEntityAlignment.BOTTOM_LEFT, cur_spec_h),
                        (ax + bar_clear, sy0, TextEntityAlignment.TOP_LEFT, cur_spec_h),
                        (ax - bar_clear - 150.0, sy0, TextEntityAlignment.BOTTOM_LEFT, cmp_spec_h),
                        (ax + bar_clear, ay + sup_spec_clear, TextEntityAlignment.TOP_LEFT, cmp_spec_h),
                    ])
                else:
                    sy0 = ay - sup_spec_clear - slack
                    rcands.extend([
                        (ax - bar_clear, sy0, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (ax - bar_clear, ay - sup_spec_clear, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (ax - bar_clear, sy0 - 180.0, TextEntityAlignment.BOTTOM_RIGHT, cur_spec_h),
                        (ax + bar_clear, sy0, TextEntityAlignment.TOP_RIGHT, cur_spec_h),
                        (ax - bar_clear - 150.0, sy0, TextEntityAlignment.BOTTOM_RIGHT, cmp_spec_h),
                        (ax + bar_clear, ay - sup_spec_clear, TextEntityAlignment.TOP_RIGHT, cmp_spec_h),
                    ])
            else:
                slack_t = min(90.0, 0.4 * max(0.0, len2 - sup_spec_clear - sw))
                slack_b = min(90.0, 0.4 * max(0.0, len1 - sup_spec_clear - sw))
                yt_pos = ay + sup_spec_clear + slack_t
                yb_pos = ay - sup_spec_clear - slack_b
                order = [("B", yb_pos), ("T", yt_pos)] if len1 > len2 + 120.0 else [("T", yt_pos), ("B", yb_pos)]
                for side_tag, syp in order:
                    aln_l = TextEntityAlignment.BOTTOM_LEFT if side_tag == "T" else TextEntityAlignment.BOTTOM_RIGHT
                    rcands.append((ax - bar_clear, syp, aln_l, cur_spec_h))
                for side_tag, syp in order:
                    aln_r = TextEntityAlignment.TOP_LEFT if side_tag == "T" else TextEntityAlignment.TOP_RIGHT
                    rcands.append((ax + bar_clear, syp, aln_r, cur_spec_h))
                for side_tag, syp in order:
                    aln_l = TextEntityAlignment.BOTTOM_LEFT if side_tag == "T" else TextEntityAlignment.BOTTOM_RIGHT
                    shift = 180.0 if side_tag == "T" else -180.0
                    rcands.append((ax - bar_clear, syp + shift, aln_l, cmp_spec_h))
                    rcands.append((ax - bar_clear - 145.0, syp, aln_l, cmp_spec_h))
            _, _, _, _, sbox_placed = _place_smart(spec, rcands, layer="SLAB_TOP_TEXT", rotation=90.0, pad=20.0)
            if orig_tag and floor.get("show_orig_tag_on_plan", False):
                add_text(msp, str(orig_tag), (sbox_placed[0] - 65.0, 0.5 * (sbox_placed[1] + sbox_placed[3])), 1.45 * scale, "CHECK_ORIG_TAG", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)
            neg_len_deferred.append((kind, ax, ay, p1, p2, len1, len2, cur_len_h))

    # Pass 2C: Place EVERY Negative-Bar LENGTH label on SLAB_TOP_LEN
    for kind, ax, ay, p1, p2, len1, len2, cur_len_h in neg_len_deferred:
        cmp_len_h = cur_len_h if is_fixed_txt else cur_len_h * 0.86
        if kind.startswith("H_"):
            legs = []
            if kind == "H_EXT":
                ext_right = (p2 > ax + 10.0)
                legs.append((+1.0 if ext_right else -1.0, len1))
            else:
                legs.append((-1.0, len1))
                legs.append((+1.0, len2))
            for sgn, lv in legs:
                txt = f"{int(lv)}"
                c0 = ax + sgn * (0.5 * (sup_half + lv) if lv > 450.0 else max(210.0, 0.55 * lv))
                c_out = ax + sgn * max(220.0, lv - 220.0)
                c_in = ax + sgn * min(lv - 140.0, sup_half + 180.0)
                lcands = [
                    (c0, ay - bar_clear, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (c_out, ay - bar_clear, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (c_in, ay - bar_clear, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (c0, ay + bar_clear, TextEntityAlignment.BOTTOM_CENTER, cur_len_h),
                    (c_out, ay + bar_clear, TextEntityAlignment.BOTTOM_CENTER, cur_len_h),
                    (c0, ay - bar_clear - 135.0, TextEntityAlignment.TOP_CENTER, cmp_len_h),
                    (c_out, ay - bar_clear, TextEntityAlignment.TOP_CENTER, cmp_len_h),
                ]
                _place_smart(txt, lcands, layer="SLAB_TOP_LEN", rotation=0.0, pad=16.0)
        else:
            legs = []
            if kind == "V_EXT":
                ext_up = (p2 > ay + 10.0)
                legs.append((+1.0 if ext_up else -1.0, len1))
            else:
                legs.append((-1.0, len1))
                legs.append((+1.0, len2))
            for sgn, lv in legs:
                txt = f"{int(lv)}"
                c0 = ay + sgn * (0.5 * (sup_half + lv) if lv > 450.0 else max(210.0, 0.55 * lv))
                c_out = ay + sgn * max(220.0, lv - 220.0)
                c_in = ay + sgn * min(lv - 140.0, sup_half + 180.0)
                lcands = [
                    (ax + bar_clear, c0, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (ax + bar_clear, c_out, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (ax + bar_clear, c_in, TextEntityAlignment.TOP_CENTER, cur_len_h),
                    (ax - bar_clear, c0, TextEntityAlignment.BOTTOM_CENTER, cur_len_h),
                    (ax - bar_clear, c_out, TextEntityAlignment.BOTTOM_CENTER, cur_len_h),
                    (ax + bar_clear + 135.0, c0, TextEntityAlignment.TOP_CENTER, cmp_len_h),
                    (ax + bar_clear, c_out, TextEntityAlignment.TOP_CENTER, cmp_len_h),
                ]
                _place_smart(txt, lcands, layer="SLAB_TOP_LEN", rotation=90.0, pad=16.0)

    # Pass 3: Place Bottom-bar specs (SLAB_BOT_TEXT), Explicit Top-bar specs (SLAB_TOP_TEXT), Slab Tags (SLAB_TAG), and Thickness/Elevation (FLOOR_TEXT)
    for sl, x0, y0, x1, y1, w_pan, h_pan, bar_x, bar_y, bx, by, elev_off, tx_lbl, ty_lbl, tx_line, ty_line in slab_label_jobs:
        min_dim = min(w_pan, h_pan)
        if is_fixed_txt:
            bar_txt_h = fixed_mm * scale
        elif min_dim < 2200.0:
            bar_txt_h = 1.15 * scale
        elif min_dim <= 4400.0:
            bar_txt_h = 1.32 * scale
        else:
            bar_txt_h = 1.72 * scale
        cmp_bar_h = bar_txt_h if is_fixed_txt else bar_txt_h * 0.86

        if tx_lbl and ty_line is not None:
            tcands = [
                (x0 + w_pan * fr, ty_line + 72.0, TextEntityAlignment.BOTTOM_CENTER, bar_txt_h)
                for fr in (0.50, 0.32, 0.68)
            ] + [
                (x0 + w_pan * fr, ty_line - 72.0, TextEntityAlignment.TOP_CENTER, cmp_bar_h)
                for fr in (0.50, 0.32, 0.68)
            ]
            _place_smart(tx_lbl, tcands, layer="SLAB_TOP_TEXT", rotation=0.0, pad=18.0)

        if ty_lbl and tx_line is not None:
            tvcands = [
                (tx_line - 72.0, y0 + h_pan * fr, TextEntityAlignment.BOTTOM_CENTER, bar_txt_h)
                for fr in (0.50, 0.32, 0.68)
            ] + [
                (tx_line + 72.0, y0 + h_pan * fr, TextEntityAlignment.TOP_CENTER, cmp_bar_h)
                for fr in (0.50, 0.32, 0.68)
            ]
            _place_smart(ty_lbl, tvcands, layer="SLAB_TOP_TEXT", rotation=90.0, pad=18.0)

        if bx:
            if (x1 - bar_x) >= (bar_x - x0):
                segs = [(bar_x + 150.0, x1 - 180.0), (x0 + 180.0, bar_x - 150.0)]
            else:
                segs = [(x0 + 180.0, bar_x - 150.0), (bar_x + 150.0, x1 - 180.0)]
            bcands: list[tuple[float, float, TextEntityAlignment, float]] = []
            for sa, sb in segs:
                if sb - sa > 240.0:
                    for fr in (0.50, 0.32, 0.68):
                        xc = sa + fr * (sb - sa)
                        bcands.append((xc, bar_y + 72.0, TextEntityAlignment.BOTTOM_CENTER, bar_txt_h))
                    for fr in (0.50, 0.32, 0.68):
                        xc = sa + fr * (sb - sa)
                        bcands.append((xc, bar_y - 72.0, TextEntityAlignment.TOP_CENTER, bar_txt_h))
            bcands.append((0.5 * (x0 + x1), bar_y + 72.0, TextEntityAlignment.BOTTOM_CENTER, cmp_bar_h))
            bcands.append((0.5 * (x0 + x1), bar_y - 72.0, TextEntityAlignment.TOP_CENTER, cmp_bar_h))
            _place_smart(bx, bcands, layer="SLAB_BOT_TEXT", rotation=0.0, pad=18.0)

        if by:
            if (y1 - bar_y) >= (bar_y - y0):
                vsegs = [(bar_y + 150.0, y1 - 180.0), (y0 + 180.0, bar_y - 150.0)]
            else:
                vsegs = [(y0 + 180.0, bar_y - 150.0), (bar_y + 150.0, y1 - 180.0)]
            vcands: list[tuple[float, float, TextEntityAlignment, float]] = []
            for sa, sb in vsegs:
                if sb - sa > 240.0:
                    for fr in (0.45, 0.65, 0.28):
                        yc = sa + fr * (sb - sa)
                        vcands.append((bar_x + 72.0, yc, TextEntityAlignment.TOP_CENTER, bar_txt_h))
                    for fr in (0.45, 0.65, 0.28):
                        yc = sa + fr * (sb - sa)
                        vcands.append((bar_x - 72.0, yc, TextEntityAlignment.BOTTOM_CENTER, bar_txt_h))
            vcands.append((bar_x + 72.0, 0.5 * (y0 + y1), TextEntityAlignment.TOP_CENTER, cmp_bar_h))
            vcands.append((bar_x - 72.0, 0.5 * (y0 + y1), TextEntityAlignment.BOTTOM_CENTER, cmp_bar_h))
            _place_smart(by, vcands, layer="SLAB_BOT_TEXT", rotation=90.0, pad=18.0)

        # Separate semantic layers for slab panel tag (SLAB_TAG) vs slab thickness/elevation (FLOOR_TEXT)
        def_th = floor.get("default_thickness_mm")
        head_entries: list[tuple[str, str]] = []  # (text, layer)
        raw_tag = str(sl.get("tag_name", "") or "").strip()
        is_numeric_orig_code = bool(re.fullmatch(r"\(?\d+[A-Za-z']?\)?", raw_tag))
        tag = "" if (is_numeric_orig_code and not floor.get("show_orig_tag_on_plan", False)) else raw_tag
        th = sl.get("thickness_mm")
        show_th = th is not None and (def_th is None or int(th) != int(def_th) or bool(tag))
        if tag:
            head_entries.append((tag, "SLAB_TAG"))
        if show_th:
            head_entries.append((f"h={int(th)}", "FLOOR_TEXT"))
        if elev_off is not None and abs(float(elev_off)) > 1e-4:
            head_entries.append((f"({float(elev_off):+.3f})", "FLOOR_TEXT"))
        if head_entries:
            lbl_h = (fixed_mm * 0.95 if is_fixed_txt else (1.65 if min_dim >= 3600 else (1.35 if min_dim >= 2200 else 1.15))) * scale
            bw = max(visual_char_units(ln) for ln, _ in head_entries) * lbl_h
            bh = len(head_entries) * lbl_h * 1.32
            cands = []
            for fx, fy in [(0.50, 0.54), (0.36, 0.72), (0.64, 0.54), (0.28, 0.24), (0.68, 0.24), (0.50, 0.78), (0.26, 0.54), (0.72, 0.76), (0.50, 0.22)]:
                tx = x0 + w_pan * fx
                ty = y0 + h_pan * fy
                cands.append(((tx, ty), (tx - bw / 2, ty - bh / 2, tx + bw / 2, ty + bh / 2)))
            (tx, ty), _ = pm.pick_best(cands, register_pad=28.0)
            for i, (ln, lyr) in enumerate(head_entries):
                y_ln = ty + (0.5 * (len(head_entries) - 1) - i) * lbl_h * 1.32
                add_text(msp, ln, (tx, y_ln), lbl_h, lyr, align=TextEntityAlignment.MIDDLE_CENTER)


def _build_default_disclaimer_lines(ir: dict) -> list[str]:
    """Build universal material-faithfulness disclaimer dynamically from IR materials (zero sample hardcoding)."""
    mat = ir.get("materials", {}) or {}
    rebar_list = mat.get("rebar", [])
    conc_list = mat.get("concrete", [])
    masonry_list = mat.get("masonry", [])
    missing_notes = bool(mat.get("missing_general_notes", False)) or (
        not rebar_list and not conc_list and not masonry_list
    )

    if missing_notes:
        return [
            "【原设计总说明缺失.材料待核实声明】",
            "1. 本图按现行 22G101 平法格式转绘，现有图面几何与配筋严格忠实于原图。",
            "2. 来图缺失结构设计总说明，原设计砼/钢筋/砌体牌号待补齐总说明或现场检测核实。",
            "3. 未经核实前，严禁擅自按现行高强度牌号代入结构承载力复核！",
        ]

    lines = [
        "【原设计材料保真声明（严禁篡改）】",
        "1. 本图按现行 22G101 平法格式重绘，工程实质严格忠实于原设计。",
    ]
    if rebar_list:
        rb_parts = []
        for rb in rebar_list[:4]:
            grade = str(rb.get("original_grade") or "UNKNOWN")
            if grade == "UNKNOWN":
                rb_parts.append("?[待核]=原牌号缺失待现场实测")
                continue
            code = rb.get("tssd_code") or REBAR_TSSD_MAP.get(grade, "?[待核]")
            fy = f", fy={rb['fy_mpa']}MPa" if rb.get("fy_mpa") else ""
            rb_parts.append(f"{code}={grade}{fy}")
        lines.append("2. 原图钢筋牌号：" + "；".join(rb_parts) + "。")
    else:
        lines.append("2. 原图钢筋牌号未见总说明完整定义，请按原图与现场实测核实。")

    other_parts = []
    if conc_list:
        c_grades = sorted({str(c.get("original_grade", "")) for c in conc_list if c.get("original_grade")})
        if c_grades:
            other_parts.append("混凝土 " + "/".join(c_grades))
    if masonry_list:
        m_items = sorted({f"{m.get('brick', '')}/{m.get('mortar', '')}".strip("/") for m in masonry_list})
        if m_items:
            other_parts.append("砌体 " + "/".join(m_items))
    if other_parts:
        lines.append("3. 原设计材料标号保留：" + "，".join(other_parts) + "。")
    lines.append("4. 严禁将历史旧牌号（如 HPB235/HRB335/200#/300#）误按现行新牌号复核承载力！")
    return lines


def _orig_tag_sort_key(tag: str) -> tuple[int, str]:
    m = re.search(r"(\d+)", str(tag))
    return (int(m.group(1)) if m else 999999, str(tag))


def _build_orig_slab_rebar_tables(floor: dict) -> list[dict]:
    """
    Auto-generate Original-Blueprint Slab Rebar Numbering Reconciliation Tables for the right-side panel
    of slab sheets (so the slab plan itself shows clean 22G101 rebar specs with ZERO numeric tags, while
    preserving 1:1 original-tag traceability sorted identically to the original blueprint!).
    """
    neg_map: dict[str, tuple[str, str, str]] = {}
    panel_map: dict[str, tuple[str, str, str]] = {}

    for sl in floor.get("slabs", []):
        if sl.get("kind", "cast_in_place") != "cast_in_place":
            continue
        raw_tag = str(sl.get("tag_name", "") or "").strip()
        if raw_tag and re.fullmatch(r"\(?\d+[A-Za-z']?\)?", raw_tag):
            br = sl.get("bottom_rebar") or {}
            bx = fmt_rebar(sl.get("bottom_x") or br.get("x")) or "-"
            by = fmt_rebar(sl.get("bottom_y") or br.get("y")) or "-"
            th_s = f"h={int(sl['thickness_mm'])}" if sl.get("thickness_mm") else "-"
            if sl.get("elevation_offset_m") is not None and abs(float(sl["elevation_offset_m"])) > 1e-4:
                th_s += f"({float(sl['elevation_offset_m']):+.3f})"
            panel_map.setdefault(raw_tag, (th_s, bx, by))

        for nb in sl.get("negative_bars", []):
            ot = str(nb.get("orig_tag", "") or "").strip()
            if not ot:
                continue
            spec = fmt_rebar(nb.get("spec")) or "-"
            sup_cn = "边支座" if nb.get("support_type") == "exterior" else "内支座"
            l_mm = int(round(float(nb.get("left_mm", nb.get("len_mm", 0.0)))))
            r_mm = int(round(float(nb.get("right_mm", nb.get("len_mm", 0.0)))))
            len_str = f"{max(l_mm, r_mm)}" if sup_cn == "边支座" else f"{l_mm}/{r_mm}"
            neg_map.setdefault(ot, (spec, sup_cn, len_str))

    tables: list[dict] = []
    if neg_map:
        rows = [("原图编号", "负筋规格", "支座类型", "伸出长度(mm)")]
        for k in sorted(neg_map.keys(), key=_orig_tag_sort_key):
            sp, sc, ls = neg_map[k]
            rows.append((k, sp, sc, ls))
        tables.append({
            "title": "原图楼板支座负筋编号配筋对照表（校对用）",
            "rows": rows,
            "col_ws": [4400, 7400, 5200, 7600],
            "row_h": 620.0,
            "font_mm": 1.90,
            "footnote": "注：平面图已按22G101直接注写实配钢筋规格与长度，不再标原编号；本表按原图编号排序供逐号校对。",
        })
    if panel_map:
        rows = [("原图板号", "板厚/高差", "X向板底筋", "Y向板底筋")]
        for k in sorted(panel_map.keys(), key=_orig_tag_sort_key):
            th_s, bx, by = panel_map[k]
            rows.append((k, th_s, bx, by))
        tables.append({
            "title": "原图楼板编号板厚及底筋对照表（校对用）",
            "rows": rows,
            "col_ws": [4400, 6200, 7000, 7000],
            "row_h": 620.0,
            "font_mm": 1.90,
        })
    return tables


def _story_table_height(story_tbl: dict, scale: float = 100.0) -> float:
    """Compute exact total vertical height (mm) of a compact bottom-up structural story table + footnotes."""
    stories = story_tbl.get("stories") or []
    if not stories:
        return 0.0
    sf = scale / 100.0
    row_h = float(story_tbl.get("row_h", 740.0)) * sf
    hdr_h = float(story_tbl.get("header_h", 1120.0)) * sf
    title_h = float(story_tbl.get("title_h", 940.0)) * sf
    fn_lines = 0
    for fn in story_tbl.get("footnotes") or []:
        u = sum(1.0 if ord(c) > 127 else 0.55 for c in str(fn))
        fn_lines += max(1, int(math.ceil(u / 31.0)))
    fn_h = fn_lines * 460.0 * sf + (550.0 * sf if fn_lines else 0.0)
    return 750.0 * sf + len(stories) * row_h + hdr_h + title_h + fn_h + 600.0 * sf


def draw_story_table(msp, story_tbl: dict, box_x0: float, cur_y: float, scale: float, wrap_cn) -> float:
    """
    Draw compact, authentic Chinese design-institute bottom-up Story Height & Concrete Grade Table
    (结构层高及混凝土强度等级表):
    - Tight compact column widths (~12.6m for 6 cols / ~16.7m for 7 cols) matching real TSSD drawings
    - Data rows ordered bottom-to-top (highest story at top, basement/ground at bottom)
    - Two-line stacked header row directly underneath data rows
    - Merged full-width title bar directly underneath header row
    - Optional bold magenta divider line (e.g. ground line / transfer line)
    - Optional right-side architectural bracket(s) with 45-deg ticks & 90-deg vertical text
    - Optional structured footnotes (structural drop, wet-zone drops, pile/blinding concrete)
    """
    raw_stories = list(story_tbl.get("stories") or [])
    if not raw_stories:
        return cur_y

    # Ensure bottom-to-top ascending elevation order internally, then render top-to-bottom on sheet
    def _try_elev(s: dict) -> float | None:
        v = s.get("struct_elev_m", s.get("elev_m"))
        if v is None or v == "":
            return None
        try:
            fv = float(v)
            return fv if math.isfinite(fv) else None
        except (TypeError, ValueError):
            return None

    parsed_elevs = [_try_elev(s) for s in raw_stories]
    if all(ev is not None for ev in parsed_elevs):
        stories_asc = [s for _, s in sorted(zip(parsed_elevs, raw_stories), key=lambda pair: pair[0])]
    else:
        stories_asc = raw_stories
    stories_top_down = list(reversed(stories_asc))

    sf = scale / 100.0
    show_wall = bool(story_tbl.get("show_wall_col", True))
    show_drop = bool(story_tbl.get("show_drop_col", any(str(s.get("drop_note", "")).strip() for s in stories_asc)))
    brackets = list(story_tbl.get("brackets") or [])

    # Sleek compact columns scaled proportionally to paper scale
    cols: list[tuple[str, list[str], float]] = [
        ("story", ["层号"], 1750.0 * sf),
        ("elev", ["标高H(m)"], 2450.0 * sf),
        ("height", ["层高(m)"], 2150.0 * sf),
    ]
    if show_wall:
        cols.append(("wall", ["墙", "砼等级"], 2150.0 * sf))
    cols.append(("col", ["柱", "砼等级"], 1850.0 * sf))
    cols.append(("beam_slab", ["梁、板", "砼等级"], 2200.0 * sf))
    if show_drop:
        cols.append(("drop", ["降板", "及备注"], (4150.0 if brackets else 4500.0) * sf))

    total_w = sum(c[2] for c in cols)
    row_h = float(story_tbl.get("row_h", 740.0)) * sf
    hdr_h = float(story_tbl.get("header_h", 1120.0)) * sf
    title_h = float(story_tbl.get("title_h", 940.0)) * sf
    txt_h = float(story_tbl.get("font_mm", 2.25)) * scale
    hdr_txt_h = float(story_tbl.get("header_font_mm", 2.00)) * scale

    cur_y -= 600.0 * sf
    table_top_y = cur_y
    story_y_bounds: dict[str, tuple[float, float]] = {}  # story_label -> (y_bot, y_top)

    def _fmt_elev(val) -> str:
        if val is None or val == "":
            return "-"
        try:
            fv = float(val)
            return "±0.000" if abs(fv) < 1e-4 else f"{fv:.3f}"
        except (TypeError, ValueError):
            return str(val)

    def _fmt_h(val) -> str:
        if val is None or val == "" or val == "-":
            return "-"
        try:
            return f"{float(val):.3f}"
        except (TypeError, ValueError):
            return str(val)

    # 1. Data rows (top = highest story, bottom = lowest story)
    for ri, st in enumerate(stories_top_down):
        ry_top = table_top_y - ri * row_h
        ry_bot = ry_top - row_h
        ry_mid = 0.5 * (ry_top + ry_bot)
        st_lbl = str(st.get("story", ""))
        story_y_bounds[st_lbl] = (ry_bot, ry_top)

        vals = {
            "story": st_lbl,
            "elev": _fmt_elev(st.get("struct_elev_m", st.get("elev_m"))),
            "height": _fmt_h(st.get("story_height_m")),
            "wall": str(st.get("wall_concrete", "") or "-"),
            "col": str(st.get("column_concrete", "") or "-"),
            "beam_slab": str(st.get("beam_slab_concrete", "") or ""),
            "drop": str(st.get("drop_note", "") or "-"),
        }
        cx = box_x0
        for key, _hdrs, cw in cols:
            msp.add_lwpolyline([(cx, ry_bot), (cx + cw, ry_bot), (cx + cw, ry_top), (cx, ry_top)], close=True, dxfattribs={"layer": "CGB"})
            cell_txt = vals[key]
            if cell_txt:
                est_w = visual_char_units(cell_txt) * txt_h
                max_w = cw - 240.0
                cell_h = txt_h * min(1.0, max_w / est_w) if est_w > max_w else txt_h
                add_text(msp, cell_txt, (cx + 0.5 * cw, ry_mid), cell_h, "TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
            cx += cw

    # Optional bold magenta horizontal divider line (above `divider_after_story`, matching reference screenshot!)
    div_story = story_tbl.get("divider_after_story")
    if div_story is not None and str(div_story) in story_y_bounds:
        _, div_y = story_y_bounds[str(div_story)]
        msp.add_lwpolyline(
            [(box_x0, div_y), (box_x0 + total_w, div_y)],
            dxfattribs={"layer": "CGB", "color": 6, "const_width": 0.65 * scale},
        )

    # 2. Header row directly below lowest story row (authentic design-institute bottom-up style!)
    hdr_top = table_top_y - len(stories_top_down) * row_h
    hdr_bot = hdr_top - hdr_h
    cx = box_x0
    for _key, hdr_lines, cw in cols:
        msp.add_lwpolyline([(cx, hdr_bot), (cx + cw, hdr_bot), (cx + cw, hdr_top), (cx, hdr_top)], close=True, dxfattribs={"layer": "CGB"})
        if len(hdr_lines) == 1:
            est_w = visual_char_units(hdr_lines[0]) * hdr_txt_h
            ch = hdr_txt_h * min(1.0, (cw - 200.0) / est_w) if est_w > cw - 200.0 else hdr_txt_h
            add_text(msp, hdr_lines[0], (cx + 0.5 * cw, 0.5 * (hdr_top + hdr_bot)), ch, "TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            gap = hdr_txt_h * 1.42
            ym = 0.5 * (hdr_top + hdr_bot)
            for li, hln in enumerate(hdr_lines):
                yl = ym + (0.5 * (len(hdr_lines) - 1) - li) * gap
                est_w = visual_char_units(hln) * hdr_txt_h
                ch = hdr_txt_h * min(1.0, (cw - 200.0) / est_w) if est_w > cw - 200.0 else hdr_txt_h
                add_text(msp, hln, (cx + 0.5 * cw, yl), ch, "TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
        cx += cw

    # 3. Full-width merged bottom title row directly below header row
    ttl_top = hdr_bot
    ttl_bot = ttl_top - title_h
    msp.add_lwpolyline([(box_x0, ttl_bot), (box_x0 + total_w, ttl_bot), (box_x0 + total_w, ttl_top), (box_x0, ttl_top)], close=True, dxfattribs={"layer": "CGB"})
    tbl_title = str(story_tbl.get("title", "结构层高及混凝土强度等级表"))
    add_text(msp, tbl_title, (box_x0 + 0.5 * total_w, 0.5 * (ttl_top + ttl_bot)), 2.45 * scale, "TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)

    # 4. Optional right-side architectural dimension bracket(s) (e.g. 底部加强部位 / 地下室及首层)
    tx_right = box_x0 + total_w
    for bi, br in enumerate(brackets):
        fs, ts = str(br.get("from_story", "")), str(br.get("to_story", ""))
        lbl = str(br.get("label", ""))
        if fs not in story_y_bounds or ts not in story_y_bounds or not lbl:
            continue
        yb = min(story_y_bounds[fs][0], story_y_bounds[ts][0])
        yt = max(story_y_bounds[fs][1], story_y_bounds[ts][1])
        ext_x0 = tx_right + 150.0 * sf
        dim_x = tx_right + (1550.0 + bi * 1600.0) * sf
        ext_x1 = dim_x + 340.0 * sf
        msp.add_line((ext_x0, yb), (ext_x1, yb), dxfattribs={"layer": "CGB"})
        msp.add_line((ext_x0, yt), (ext_x1, yt), dxfattribs={"layer": "CGB"})
        msp.add_line((dim_x, yb - 240.0 * sf), (dim_x, yt + 240.0 * sf), dxfattribs={"layer": "CGB"})
        tk = 150.0 * sf
        msp.add_lwpolyline([(dim_x - tk, yb - tk), (dim_x + tk, yb + tk)], dxfattribs={"layer": "CGB", "const_width": 0.40 * scale})
        msp.add_lwpolyline([(dim_x - tk, yt - tk), (dim_x + tk, yt + tk)], dxfattribs={"layer": "CGB", "const_width": 0.40 * scale})
        br_h = min(2.05 * scale, max(1.45 * scale, (yt - yb) / max(len(lbl) * 1.40, 1.0)))
        add_text(msp, lbl, (dim_x - 300.0 * sf, 0.5 * (yb + yt)), br_h, "TEXT", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)

    cur_y = ttl_bot - 460.0 * sf
    for fn in story_tbl.get("footnotes") or []:
        for wln in wrap_cn(str(fn), max_units=36.0):
            add_text(msp, wln, (box_x0, cur_y), 2.10 * scale, "TEXT")
            cur_y -= 420.0 * sf
    return cur_y - 220.0 * sf


def _should_draw_story_table(ir: dict, floor: dict, mode: str) -> bool:
    """Default: include compact Story Height Table on EVERY structural plan sheet unless restricted."""
    st = ir.get("story_table")
    if not st or not st.get("stories"):
        return False
    if floor.get("show_story_table") is True:
        return True
    if floor.get("show_story_table") is False:
        return False
    targets = st.get("target_floors")
    fid = floor.get("floor_id")
    if targets and targets != "all" and "*" not in targets:
        if fid not in targets:
            return False
    t_modes = st.get("target_modes")
    if t_modes and mode not in t_modes:
        return False
    return True


def draw_frame_and_notes(
    msp,
    ir: dict,
    sheet_title: str,
    sheet_no: str,
    notes: list[str],
    ox: float,
    oy: float,
    plan_w: float,
    plan_h: float,
    scale: float,
    include_tables: bool = False,
    custom_tables: list[dict] | None = None,
    story_table: dict | None = None,
    scale_display: str | None = None,
) -> tuple[float, float]:
    sf = scale / 100.0
    margin_l, margin_b, margin_t = 6500.0 * sf, 9500.0 * sf, 7500.0 * sf
    side_panel_w = 27500.0 * sf
    border_in = 800.0 * sf
    frame_x0 = ox - margin_l
    frame_y0 = oy - margin_b
    frame_w = plan_w + margin_l + 6500.0 * sf + side_panel_w

    def wrap_cn(text: str, max_units: float = 34.0) -> list[str]:
        # Preserve explicit newlines and keep %%130..%%133 TSSD rebar codes & decimal numbers atomic when wrapping
        out: list[str] = []
        for para in str(text).splitlines() or [""]:
            tokens = re.findall(r"%%\d{3}[0-9A-Za-z@/\-\.\(\)]*|[±+\-]?\d+(?:\.\d+)?[A-Za-z%]*|.", para)
            cur, w = [], 0.0
            for tok in tokens:
                if tok.startswith("%%"):
                    cw = 1.0 + max(0, len(tok) - 5) * 0.55
                elif len(tok) > 1:
                    cw = sum(1.0 if ord(c) > 127 else 0.55 for c in tok)
                else:
                    cw = 1.0 if ord(tok) > 127 else 0.55
                if w + cw > max_units and cur:
                    out.append("".join(cur))
                    cur, w = [tok], cw
                else:
                    cur.append(tok)
                    w += cw
            if cur:
                out.append("".join(cur))
        return out or [""]

    disc_lines = ir.get("project_meta", {}).get("rebar_disclaimer_lines") or _build_default_disclaimer_lines(ir)
    wrapped_notes = [wrap_cn(n, max_units=34.0) for n in notes]
    notes_h = sum(len(wls) * 540.0 * sf + 100.0 * sf for wls in wrapped_notes) + 1200.0 * sf
    extra_table_h = 0.0
    if story_table and story_table.get("stories"):
        extra_table_h += _story_table_height(story_table, scale=scale)
    if custom_tables:
        for tbl in custom_tables:
            fn_h_t = (len(wrap_cn(tbl["footnote"], max_units=36.0)) * 460.0 * sf) if tbl.get("footnote") else 0.0
            extra_table_h += (1800.0 + len(tbl.get("rows", [])) * float(tbl.get("row_h", 820.0)) + 900.0) * sf + fn_h_t
    disc_h = (len(disc_lines) * 620.0 + 1200.0) * sf
    min_panel_h = 2200.0 * sf + disc_h + 1400.0 * sf + notes_h + extra_table_h + 9800.0 * sf
    frame_h = max(plan_h + margin_b + margin_t, min_panel_h, 48000.0 * sf)
    frame_x1 = frame_x0 + frame_w
    frame_y1 = frame_y0 + frame_h

    msp.add_lwpolyline([(frame_x0, frame_y0), (frame_x1, frame_y0), (frame_x1, frame_y1), (frame_x0, frame_y1)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    msp.add_lwpolyline([(frame_x0 + border_in, frame_y0 + border_in), (frame_x1 - border_in, frame_y0 + border_in), (frame_x1 - border_in, frame_y1 - border_in), (frame_x0 + border_in, frame_y1 - border_in)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    panel_x0 = frame_x1 - side_panel_w - border_in
    msp.add_line((panel_x0, frame_y0 + border_in), (panel_x0, frame_y1 - border_in), dxfattribs={"layer": "PUB_TBOX"})

    # Drawing title on TITL with authentic company/TSSD bold (60mm at 1:100) + thin double underline
    title_x = ox + plan_w * 0.5
    title_y = oy - 6200.0 * sf
    if scale_display is not None:
        scale_label = f"  {scale_display}" if scale_display else ""
        tb_scale_str = scale_display or "见各详图"
    else:
        scale_label = f"  1:{int(scale)}" if scale and scale > 0 else ""
        tb_scale_str = f"1:{int(scale)}"
    add_text(msp, f"{sheet_title}{scale_label}", (title_x, title_y), 7.0 * scale, "TITL", style="TSSD_TITLE", align=TextEntityAlignment.BOTTOM_CENTER)
    msp.add_lwpolyline([(title_x - 9000.0 * sf, title_y - 200.0 * sf), (title_x + 9000.0 * sf, title_y - 200.0 * sf)], dxfattribs={"layer": "TITL", "const_width": 0.60 * scale})
    msp.add_line((title_x - 9000.0 * sf, title_y - 460.0 * sf), (title_x + 9000.0 * sf, title_y - 460.0 * sf), dxfattribs={"layer": "TITL"})

    cur_y = frame_y1 - 2200.0 * sf
    box_x0, box_x1 = panel_x0 + 900.0 * sf, frame_x1 - 1600.0 * sf
    box_h = disc_h
    msp.add_lwpolyline([(box_x0, cur_y - box_h), (box_x1, cur_y - box_h), (box_x1, cur_y), (box_x0, cur_y)], close=True, dxfattribs={"layer": "CHECK_REVIEW"})
    for i, dl in enumerate(disc_lines):
        add_text(msp, dl, (box_x0 + 400.0 * sf, cur_y - (720.0 + i * 620.0) * sf), 3.0 * scale, "TEXT", color=1 if i == 0 else None)
    cur_y -= (box_h + 1400.0 * sf)

    add_text(msp, "图纸说明：", (box_x0, cur_y), 3.8 * scale, "TITL", style="TSSD_TITLE")
    cur_y -= 720.0 * sf
    for wls in wrapped_notes:
        for wi, wln in enumerate(wls):
            prefix = "" if wi == 0 else "   "
            add_text(msp, prefix + wln, (box_x0 + 200.0 * sf, cur_y), 2.8 * scale, "TEXT")
            cur_y -= 540.0 * sf
        cur_y -= 100.0 * sf

    if story_table and story_table.get("stories"):
        cur_y = draw_story_table(msp, story_table, box_x0, cur_y, scale, wrap_cn)

    if custom_tables:
        for tbl in custom_tables:
            cur_y -= 700.0 * sf
            add_text(msp, tbl.get("title", "构件配筋一览表"), (box_x0, cur_y), 3.3 * scale, "TITL", style="TSSD_TITLE")
            cur_y -= 580.0 * sf
            rows = tbl.get("rows", [])
            col_ws = [float(w) * sf for w in tbl.get("col_ws", [4400, 4200, 4600, 6200, 5200])]
            row_h = float(tbl.get("row_h", 820.0)) * sf
            txt_sz = float(tbl.get("font_mm", 2.15)) * scale
            for ri, rdata in enumerate(rows):
                ry_top = cur_y - ri * row_h
                ry_bot = ry_top - row_h
                cx = box_x0
                for cell, cw in zip(rdata, col_ws):
                    msp.add_lwpolyline([(cx, ry_bot), (cx + cw, ry_bot), (cx + cw, ry_top), (cx, ry_top)], close=True, dxfattribs={"layer": "TAB"})
                    cell_s = str(cell)
                    est_w = visual_char_units(cell_s) * txt_sz
                    max_w = max(cw - 240.0 * sf, 100.0 * sf)
                    cell_h = txt_sz * min(1.0, max_w / est_w) if est_w > max_w else txt_sz
                    add_text(msp, cell_s, (cx + 150.0 * sf, 0.5 * (ry_top + ry_bot)), cell_h, "TEXT", align=TextEntityAlignment.MIDDLE_LEFT)
                    cx += cw
            cur_y -= len(rows) * row_h + 480.0 * sf
            if tbl.get("footnote"):
                for wln in wrap_cn(tbl["footnote"], max_units=36.0):
                    add_text(msp, wln, (box_x0, cur_y), 2.3 * scale, "TEXT")
                    cur_y -= 460.0 * sf

    tb_y0, tb_y1 = frame_y0 + border_in, frame_y0 + 8200.0 * sf
    msp.add_lwpolyline([(panel_x0, tb_y0), (frame_x1 - border_in, tb_y0), (frame_x1 - border_in, tb_y1), (panel_x0, tb_y1)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    meta = ir.get("project_meta", {})
    orig_meta_str = " / ".join(x for x in (meta.get("design_date", ""), meta.get("project_code", "")) if x)
    inst_str = meta.get("design_institute", "") or "未注明"
    tb_lines = [
        f"工程名称：{meta.get('project_name', '未命名工程')}",
        f"原设计院：{inst_str}" + (f"（{orig_meta_str}）" if orig_meta_str else ""),
        f"图    名：{sheet_title}（22G101 规范转绘）",
        f"图    号：{sheet_no}  比例：{tb_scale_str}",
    ]
    for i, tl in enumerate(tb_lines):
        add_text(msp, tl, (panel_x0 + 700.0 * sf, tb_y1 - (1400.0 + i * 1550.0) * sf), 3.1 * scale, "TEXT", style="TSSD_TITLE" if i == 2 else "TSSD_HZ")
    return frame_w, frame_h


def draw_review_and_diff_overlays(msp, ir: dict, floor_id: str, x_map: dict[str, float], y_map: dict[str, float], ox: float, oy: float, scale: float):
    def short_tag(s: str, limit: int = 18) -> str:
        return s if len(s) <= limit else s[:limit] + "…(详报告)"

    for item in ir.get("review_items", []):
        if item.get("floor_id") != floor_id or not item.get("grid_box"):
            continue
        gb = item["grid_box"]
        x0, x1 = ox + x_map[str(gb["x"][0])] - 500, ox + x_map[str(gb["x"][1])] + 500
        y0, y1 = oy + y_map[str(gb["y"][0])] - 500, oy + y_map[str(gb["y"][1])] + 500
        add_revcloud(msp, x0, y0, x1, y1, layer="CHECK_REVIEW")
        add_text(msp, f"[{item['code']}] {short_tag(item['issue'])}", (x0, y1 + 320), 2.3 * scale, "CHECK_REVIEW")

    for diff in ir.get("arch_struct_diffs", []):
        if diff.get("floor_id") != floor_id or not diff.get("grid_box"):
            continue
        gb = diff["grid_box"]
        x0, x1 = ox + x_map[str(gb["x"][0])] - 400, ox + x_map[str(gb["x"][1])] + 400
        y0, y1 = oy + y_map[str(gb["y"][0])] - 400, oy + y_map[str(gb["y"][1])] + 400
        add_revcloud(msp, x0, y0, x1, y1, layer="CHECK_ARCH_DIFF", arc_step=1100.0)
        tag = f"[{diff['code']}·{diff.get('risk','').upper()}] {short_tag(diff['summary'])}"
        add_text(msp, tag, (x0, y0 - 420), 2.2 * scale, "CHECK_ARCH_DIFF")


def render_details_sheet(
    doc: ezdxf.document.Drawing,
    ir: dict,
    details: list[dict],
    ox: float,
    oy: float,
    scale: float,
    sheet_title: str = "结构节点大样施工图",
    sheet_no: str = "结施-大样",
    text_cfg: dict | None = None,
) -> tuple[float, float]:
    """
    Universal Structural Node Details Renderer (大样图, Company 图层线形.dxf + TSSD standard):
    - Uses exact layers: DETL (outlines & cut-off break lines), DETL_AXIS (axis centerlines),
      DETL_HATCH (section hatch), REIN (bold rebar PL + filled longitudinal dots), DETL_DIM
      (true-mm linear dims via DIMLFAC = detail_scale / sheet_scale), DETL_TEXT (callouts,
      knee leaders, elevation triangles, notes), TITL (detail subtitles + bold underline).
    - Local coordinates inside each detail are TRUE REAL-WORLD mm — automatically magnified by
      `sf = sheet_scale / detail_scale` (e.g. 5.0x for 1:20 on a 1:100 sheet) and auto-packed
      into a clean multi-column grid with zero overlaps!
    """
    msp = doc.modelspace()
    tcfg = text_cfg or {"mode": "adaptive", "fixed_mm": 2.5}
    base_txt_mm = float(tcfg.get("fixed_mm", 2.5)) if tcfg.get("mode") == "fixed" else 2.25

    def _detail_bbox_local(det: dict) -> tuple[float, float, float, float]:
        xs, ys = [], []
        for pg in det.get("section_polygons", []):
            for px, py in pg.get("pts", []):
                xs.append(float(px)); ys.append(float(py))
        for ln in det.get("lines", []) + det.get("break_lines", []):
            xs.extend([float(ln["p0"][0]), float(ln["p1"][0])])
            ys.extend([float(ln["p0"][1]), float(ln["p1"][1])])
        for rb in det.get("rebar_lines", []):
            for px, py in rb.get("pts", []):
                xs.append(float(px)); ys.append(float(py))
        for rd in det.get("rebar_dots", []):
            xs.append(float(rd["x"])); ys.append(float(rd["y"]))
        for rc in det.get("rebar_callouts", []):
            ex, ey = float(rc["elbow"][0]), float(rc["elbow"][1])
            pts_t = rc.get("targets") or ([rc["target"]] if "target" in rc else [])
            for tp_i in pts_t:
                xs.append(float(tp_i[0])); ys.append(float(tp_i[1]))
            xs.append(ex); ys.append(ey)
            if "text_end_x" in rc:
                xs.append(float(rc["text_end_x"]))
            elif "text_end_y" in rc:
                ys.append(float(rc["text_end_y"]))
            else:
                est_local_w = max(250.0, visual_char_units(fmt_rebar(rc.get("text", ""))) * base_txt_mm * float(det.get("scale", 20.0)))
                ori_rc = str(rc.get("orientation", "horizontal")).lower()
                if ori_rc == "vertical":
                    side = str(rc.get("side", "up")).lower()
                    ys.append(ey + (est_local_w if side == "up" else -est_local_w))
                else:
                    t0x = float(pts_t[0][0]) if pts_t else ex
                    side = str(rc.get("side", "right" if ex >= t0x else "left")).lower()
                    xs.append(ex + (est_local_w if side == "right" else -est_local_w))
        for dm in det.get("dims", []):
            off_d = float(dm.get("offset_mm", 200.0))
            ori_d = str(dm.get("orientation", "horizontal")).lower()
            xs.extend([float(dm["p1"][0]), float(dm["p2"][0])])
            ys.extend([float(dm["p1"][1]), float(dm["p2"][1])])
            if ori_d == "vertical":
                xs.append((min(float(dm["p1"][0]), float(dm["p2"][0])) - abs(off_d)) if off_d < 0 else (max(float(dm["p1"][0]), float(dm["p2"][0])) + abs(off_d)))
            elif ori_d == "aligned":
                dx_a, dy_a = float(dm["p2"][0]) - float(dm["p1"][0]), float(dm["p2"][1]) - float(dm["p1"][1])
                La = max(math.hypot(dx_a, dy_a), 1.0)
                nx_a, ny_a = -dy_a / La, dx_a / La
                xs.extend([float(dm["p1"][0]) + nx_a * off_d, float(dm["p2"][0]) + nx_a * off_d])
                ys.extend([float(dm["p1"][1]) + ny_a * off_d, float(dm["p2"][1]) + ny_a * off_d])
            else:
                ys.append((min(float(dm["p1"][1]), float(dm["p2"][1])) - abs(off_d)) if off_d < 0 else (max(float(dm["p1"][1]), float(dm["p2"][1])) + abs(off_d)))
        for ab in det.get("axis_bubbles", []):
            xs.append(float(ab["pt"][0])); ys.append(float(ab["pt"][1]))
        for el in det.get("elevations", []):
            xs.append(float(el["pt"][0])); ys.append(float(el["pt"][1]))
        for tx in det.get("texts", []):
            xs.append(float(tx["pt"][0])); ys.append(float(tx["pt"][1]))
        if not xs:
            return (0.0, 0.0, 1000.0, 1000.0)
        return (min(xs), min(ys), max(xs), max(ys))

    def _draw_break_line(p0: tuple[float, float], p1: tuple[float, float], amp: float):
        x0, y0 = p0; x1, y1 = p1
        dx, dy = x1 - x0, y1 - y0
        L = math.hypot(dx, dy)
        if L < 10.0:
            return
        ux, uy = dx / L, dy / L
        nx, ny = -uy, ux
        mx, my = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
        z = min(amp, L * 0.14)
        pts = [
            (x0, y0),
            (mx - ux * z, my - uy * z),
            (mx - ux * 0.35 * z + nx * z * 1.15, my - uy * 0.35 * z + ny * z * 1.15),
            (mx + ux * 0.35 * z - nx * z * 1.15, my + uy * 0.35 * z - ny * z * 1.15),
            (mx + ux * z, my + uy * z),
            (x1, y1),
        ]
        msp.add_lwpolyline(pts, dxfattribs={"layer": "DETL"})

    def _draw_elev_flag(pt: tuple[float, float], label: str, direction: str, h_txt: float):
        px, py = pt
        sgn = 1.0 if direction != "left" else -1.0
        tri_h = h_txt * 1.15
        tri_w = tri_h * 0.95
        msp.add_lwpolyline([(px, py), (px - tri_w, py + tri_h), (px + tri_w, py + tri_h), (px, py)], dxfattribs={"layer": "DETL_TEXT"})
        tail_w = max(tri_w * 2.0, visual_char_units(label) * h_txt + 220.0)
        msp.add_line((px, py + tri_h), (px + sgn * tail_w, py + tri_h), dxfattribs={"layer": "DETL_TEXT"})
        aln = TextEntityAlignment.BOTTOM_LEFT if sgn > 0 else TextEntityAlignment.BOTTOM_RIGHT
        add_text(msp, label, (px + sgn * (tri_w + 80.0), py + tri_h + 60.0), h_txt, "DETL_TEXT", align=aln)

    # Measure each detail cell in sheet model units (scaled proportionally to sheet scale)
    sf_sheet = scale / 100.0
    n_det = len(details)
    req_cols = int(details[0].get("grid_cols", 0)) if details else 0
    n_cols = req_cols if req_cols > 0 else (1 if n_det <= 1 else (2 if n_det <= 4 else (3 if n_det <= 6 else 4)))
    cell_specs = []
    for det in details:
        d_scale = float(det.get("scale", 20.0))
        sf = scale / max(d_scale, 1.0)
        lx0, ly0, lx1, ly1 = _detail_bbox_local(det)
        pad_l = float(det.get("pad_left_mm", 3200.0)) * sf_sheet
        pad_r = float(det.get("pad_right_mm", 5200.0)) * sf_sheet
        pad_b = float(det.get("pad_bottom_mm", 4200.0)) * sf_sheet
        pad_t = float(det.get("pad_top_mm", 3200.0)) * sf_sheet
        cw = (lx1 - lx0) * sf + pad_l + pad_r
        ch = (ly1 - ly0) * sf + pad_b + pad_t
        cell_specs.append((det, d_scale, sf, lx0, ly0, lx1, ly1, pad_l, pad_b, cw, ch))

    # Arrange cells in top-to-bottom rows inside the sheet plan region
    rows_grid: list[list[tuple]] = [cell_specs[i:i + n_cols] for i in range(0, len(cell_specs), n_cols)]
    col_widths = [max((r[ci][9] for r in rows_grid if ci < len(r)), default=12000.0 * sf_sheet) for ci in range(n_cols)]
    row_heights = [max(c[10] for c in r) for r in rows_grid]
    gap_x, gap_y = 3400.0 * sf_sheet, 2800.0 * sf_sheet
    plan_w = max(sum(col_widths) + gap_x * max(0, n_cols - 1), 24000.0 * sf_sheet)
    plan_h = max(sum(row_heights) + gap_y * max(0, len(rows_grid) - 1), 22000.0 * sf_sheet)

    y_cursor_top = oy + plan_h
    for ri, row in enumerate(rows_grid):
        rh = row_heights[ri]
        y_cell_bot = y_cursor_top - rh
        x_cursor = ox
        for ci, (det, d_scale, sf, lx0, ly0, lx1, ly1, pad_l, pad_b, cw, ch) in enumerate(row):
            dx0 = x_cursor + pad_l - lx0 * sf
            dy0 = y_cell_bot + pad_b - ly0 * sf
            dimstyle_d = ensure_detail_dimstyle(doc, scale, d_scale)

            def _tx(pt_local) -> tuple[float, float]:
                return (dx0 + float(pt_local[0]) * sf, dy0 + float(pt_local[1]) * sf)

            # 1. Concrete / material section polygons on DETL + hatches on DETL_HATCH
            for pg in det.get("section_polygons", []):
                pts_m = [_tx(p) for p in pg.get("pts", [])]
                if len(pts_m) < 3:
                    continue
                lyr_p = pg.get("layer", "DETL")
                msp.add_lwpolyline(pts_m, close=True, dxfattribs={"layer": lyr_p})
                hpat = str(pg.get("hatch", "AR-CONC") or "NONE").upper()
                if hpat != "NONE":
                    ht = msp.add_hatch(dxfattribs={"layer": "DETL_HATCH"})
                    if hpat == "SOLID":
                        ht.set_solid_fill(color=256)
                    elif hpat == "ANSI31":
                        ht.set_pattern_fill("ANSI31", scale=140.0, color=256)
                    elif hpat == "DOTS":
                        ht.set_pattern_fill("DOTS", scale=180.0, color=256)
                    else:
                        ht.set_pattern_fill("AR-CONC", scale=18.0, color=256)
                    ht.paths.add_polyline_path(pts_m, is_closed=True)

            # 2. Aux / axis / hidden lines
            for ln in det.get("lines", []):
                p0_m, p1_m = _tx(ln["p0"]), _tx(ln["p1"])
                att: dict[str, Any] = {"layer": ln.get("layer", "DETL")}
                if ln.get("linetype"):
                    att["linetype"] = ln["linetype"]
                msp.add_line(p0_m, p1_m, dxfattribs=att)

            # 3. Cut-off zigzag break lines on DETL
            for br in det.get("break_lines", []):
                _draw_break_line(_tx(br["p0"]), _tx(br["p1"]), amp=220.0)

            # 4. Bold reinforcement polylines on REIN (ACI 1)
            for rb in det.get("rebar_lines", []):
                pts_r = [_tx(p) for p in rb.get("pts", [])]
                if len(pts_r) < 2:
                    continue
                rw = float(rb.get("width_mm", 0.42)) * scale
                msp.add_lwpolyline(
                    pts_r,
                    close=bool(rb.get("closed", False)),
                    dxfattribs={"layer": "REIN", "const_width": rw},
                )

            # 5. Longitudinal rebar cross-section filled dots on REIN (ACI 1 BYLAYER red!)
            for rd in det.get("rebar_dots", []):
                cx_d, cy_d = _tx((rd["x"], rd["y"]))
                rad_d = max(45.0, float(rd.get("r_mm", 12.0)) * sf)
                msp.add_circle((cx_d, cy_d), radius=rad_d, dxfattribs={"layer": "REIN"})
                ht_d = msp.add_hatch(dxfattribs={"layer": "REIN"})
                ht_d.set_solid_fill(color=256)  # BYLAYER -> ACI 1 red!
                edge_path = ht_d.paths.add_edge_path()
                edge_path.add_arc((cx_d, cy_d), radius=rad_d, start_angle=0, end_angle=360)

            # 6. Axis bubbles inside detail
            for ab in det.get("axis_bubbles", []):
                ap = _tx(ab["pt"])
                adir = str(ab.get("dir", "down")).lower()
                alen = float(ab.get("len_mm", 350.0)) * sf
                r_b = 3.2 * scale
                if adir == "down":
                    end_p = (ap[0], ap[1] - alen)
                    bc = (end_p[0], end_p[1] - r_b)
                elif adir == "up":
                    end_p = (ap[0], ap[1] + alen)
                    bc = (end_p[0], end_p[1] + r_b)
                elif adir == "left":
                    end_p = (ap[0] - alen, ap[1])
                    bc = (end_p[0] - r_b, end_p[1])
                else:
                    end_p = (ap[0] + alen, ap[1])
                    bc = (end_p[0] + r_b, end_p[1])
                msp.add_line(ap, end_p, dxfattribs={"layer": "DETL_AXIS"})
                msp.add_circle(bc, radius=r_b, dxfattribs={"layer": "AXIS_NUM"})
                add_text(msp, str(ab["label"]), bc, 2.5 * scale, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)

            # 7. Linear & aligned dimensions on DETL_DIM (with true-mm DIMLFAC!)
            for dm in det.get("dims", []):
                p1_m, p2_m = _tx(dm["p1"]), _tx(dm["p2"])
                ori = str(dm.get("orientation", "horizontal")).lower()
                off_m = float(dm.get("offset_mm", 200.0)) * sf
                ov = dm.get("text_override")
                if ori == "vertical":
                    bx = (min(p1_m[0], p2_m[0]) - abs(off_m)) if off_m < 0 else (max(p1_m[0], p2_m[0]) + abs(off_m))
                    dim_ent = msp.add_linear_dim(
                        base=(bx, 0.5 * (p1_m[1] + p2_m[1])),
                        p1=p1_m, p2=p2_m, angle=90,
                        dimstyle=dimstyle_d,
                        override={"dimtxt": base_txt_mm} if tcfg.get("mode") == "fixed" else None,
                        dxfattribs={"layer": "DETL_DIM"},
                    )
                elif ori == "aligned":
                    dim_ent = msp.add_aligned_dim(
                        p1=p1_m, p2=p2_m, distance=off_m,
                        dimstyle=dimstyle_d,
                        override={"dimtxt": base_txt_mm} if tcfg.get("mode") == "fixed" else None,
                        dxfattribs={"layer": "DETL_DIM"},
                    )
                else:
                    by = (min(p1_m[1], p2_m[1]) - abs(off_m)) if off_m < 0 else (max(p1_m[1], p2_m[1]) + abs(off_m))
                    dim_ent = msp.add_linear_dim(
                        base=(0.5 * (p1_m[0] + p2_m[0]), by),
                        p1=p1_m, p2=p2_m,
                        dimstyle=dimstyle_d,
                        override={"dimtxt": base_txt_mm} if tcfg.get("mode") == "fixed" else None,
                        dxfattribs={"layer": "DETL_DIM"},
                    )
                if ov:
                    dim_ent.dimension.dxf.text = str(ov)
                dim_ent.render()

            # 8. Rebar callout knee-leaders & multi-bar comb leaders on DETL_TEXT
            rc_h = base_txt_mm * scale
            for rc in det.get("rebar_callouts", []):
                ep = _tx(rc["elbow"])
                txt_r = fmt_rebar(rc["text"])
                tw = visual_char_units(txt_r) * rc_h
                ori_rc = str(rc.get("orientation", "horizontal")).lower()
                raw_targets = rc.get("targets")
                if raw_targets and len(raw_targets) >= 1:
                    tps = [_tx(p) for p in raw_targets]
                    if ori_rc == "vertical":
                        # Vertical collector line at x = ep[0], horizontal legs from each target dot
                        ys_all = [p[1] for p in tps] + [ep[1]]
                        side = str(rc.get("side", "up")).lower()
                        end_y = _tx((rc["elbow"][0], rc["text_end_y"]))[1] if "text_end_y" in rc else (
                            max(ys_all) + tw + 220.0 if side == "up" else min(ys_all) - tw - 220.0
                        )
                        ys_all.append(end_y)
                        msp.add_line((ep[0], min(ys_all)), (ep[0], max(ys_all)), dxfattribs={"layer": "DETL_TEXT"})
                        for tp in tps:
                            msp.add_circle(tp, radius=42.0, dxfattribs={"layer": "DETL_TEXT"})
                            msp.add_line(tp, (ep[0], tp[1]), dxfattribs={"layer": "DETL_TEXT"})
                        tx_y = ep[1] + 90.0 if side == "up" else ep[1] - 90.0
                        aln = TextEntityAlignment.BOTTOM_LEFT if side == "up" else TextEntityAlignment.BOTTOM_RIGHT
                        add_text(msp, txt_r, (ep[0] - 80.0, tx_y), rc_h, "DETL_TEXT", align=aln, rotation=90)
                    else:
                        # Horizontal collector line at y = ep[1], vertical legs from each target dot
                        xs_all = [p[0] for p in tps] + [ep[0]]
                        side = str(rc.get("side", "right")).lower()
                        end_x = _tx((rc["text_end_x"], rc["elbow"][1]))[0] if "text_end_x" in rc else (
                            max(xs_all) + tw + 220.0 if side == "right" else min(xs_all) - tw - 220.0
                        )
                        xs_all.append(end_x)
                        msp.add_line((min(xs_all), ep[1]), (max(xs_all), ep[1]), dxfattribs={"layer": "DETL_TEXT"})
                        for tp in tps:
                            msp.add_circle(tp, radius=42.0, dxfattribs={"layer": "DETL_TEXT"})
                            msp.add_line(tp, (tp[0], ep[1]), dxfattribs={"layer": "DETL_TEXT"})
                        if side == "right":
                            add_text(msp, txt_r, (ep[0] + 90.0, ep[1] + 80.0), rc_h, "DETL_TEXT", align=TextEntityAlignment.BOTTOM_LEFT)
                        else:
                            add_text(msp, txt_r, (ep[0] - 90.0, ep[1] + 80.0), rc_h, "DETL_TEXT", align=TextEntityAlignment.BOTTOM_RIGHT)
                else:
                    tp = _tx(rc["target"])
                    side = str(rc.get("side", "right" if ep[0] >= tp[0] else "left")).lower()
                    if "text_end_x" in rc:
                        end_x = _tx((rc["text_end_x"], rc["elbow"][1]))[0]
                    else:
                        end_x = ep[0] + (tw + 260.0 if side == "right" else -(tw + 260.0))
                    # Target tick dot + knee leader + horizontal landing
                    msp.add_circle(tp, radius=55.0, dxfattribs={"layer": "DETL_TEXT"})
                    msp.add_lwpolyline([tp, ep, (end_x, ep[1])], dxfattribs={"layer": "DETL_TEXT"})
                    if side == "right":
                        add_text(msp, txt_r, (ep[0] + 100.0, ep[1] + 80.0), rc_h, "DETL_TEXT", align=TextEntityAlignment.BOTTOM_LEFT)
                    else:
                        add_text(msp, txt_r, (ep[0] - 100.0, ep[1] + 80.0), rc_h, "DETL_TEXT", align=TextEntityAlignment.BOTTOM_RIGHT)

            # 9. Elevation triangles & custom texts on DETL_TEXT
            for el in det.get("elevations", []):
                _draw_elev_flag(_tx(el["pt"]), str(el["text"]), str(el.get("dir", "right")), base_txt_mm * scale)
            for tx in det.get("texts", []):
                th_t = float(tx.get("height_mm", base_txt_mm)) * scale
                al_str = str(tx.get("align", "left")).lower()
                al_enum = TextEntityAlignment.MIDDLE_CENTER if al_str == "center" else (TextEntityAlignment.RIGHT if al_str == "right" else TextEntityAlignment.LEFT)
                add_text(msp, fmt_rebar(tx["text"]), _tx(tx["pt"]), th_t, tx.get("layer", "DETL_TEXT"), align=al_enum)

            # 10. Detail title & scale bar on TITL at bottom center of detail
            det_cx = dx0 + 0.5 * (lx0 + lx1) * sf
            det_ty = y_cell_bot + 1050.0
            det_title = str(det.get("title", det.get("detail_id", "节点大样")))
            sub_s = f" ({det['subtitle']})" if det.get("subtitle") else ""
            full_dt = fmt_rebar(f"{det_title}{sub_s}  1:{int(d_scale)}")
            add_text(msp, full_dt, (det_cx, det_ty), 3.6 * scale, "TITL", style="TSSD_TITLE", align=TextEntityAlignment.BOTTOM_CENTER)
            uw = max(2400.0, visual_char_units(full_dt) * 3.6 * scale * 0.66)
            msp.add_lwpolyline([(det_cx - uw, det_ty - 140.0), (det_cx + uw, det_ty - 140.0)], dxfattribs={"layer": "TITL", "const_width": 0.45 * scale})
            msp.add_line((det_cx - uw, det_ty - 320.0), (det_cx + uw, det_ty - 320.0), dxfattribs={"layer": "TITL"})

            x_cursor += col_widths[ci] + gap_x
        y_cursor_top = y_cell_bot - gap_y

    det_notes = list((details[0].get("sheet_notes") if details and details[0].get("sheet_notes") else None) or ir.get("detail_sheet_notes") or [
        "1. 本页各节点大样均按原图实尺转绘，标注尺寸单位均为毫米(mm)，标高单位为米(m)。",
        "2. 详图混凝土剖面轮廓居 DETL 层，填充居 DETL_HATCH 层，钢筋线与截面圆点居 REIN 层，标注居 DETL_DIM/DETL_TEXT 层。",
        "3. 各节点原设计钢筋牌号与混凝土强度等级严格忠实于原图，改造加固复核须结合结构总说明与现场实测执行。",
    ])
    active_story_tbl = ir.get("story_table") if (ir.get("story_table") and ir["story_table"].get("stories")) else None
    return draw_frame_and_notes(
        msp, ir, sheet_title, sheet_no, det_notes,
        ox, oy, plan_w, plan_h, scale=scale,
        include_tables=False, custom_tables=ir.get("detail_custom_tables"),
        story_table=active_story_tbl,
        scale_display="",
    )


def render_floor_sheet(
    doc: ezdxf.document.Drawing,
    ir: dict,
    floor: dict,
    mode: str,
    ox: float,
    oy: float,
    scale: float,
    text_cfg: dict | None = None,
) -> tuple[float, float]:
    msp = doc.modelspace()
    grid = floor["grid"]
    x_map = {str(a["label"]): float(a["coord_mm"]) for a in grid["x_axes"]}
    y_map = {str(a["label"]): float(a["coord_mm"]) for a in grid["y_axes"]}
    min_x, max_x = min(x_map.values()), max(x_map.values())
    min_y, max_y = min(y_map.values()), max(y_map.values())
    north_ext = float(grid.get("north_ext_mm", 0.0))
    plan_w = max_x - min_x
    plan_h = (max_y + north_ext) - min_y
    pm = PlacementManager()
    tcfg = text_cfg or resolve_text_config(ir)

    # Register ALL four axis dimension bands (scaled proportionally) so labels NEVER dip onto dimension lines!
    sf_sh = scale / 100.0
    pm.add_geom_box(ox + min_x - 3500 * sf_sh, oy + min_y - 3800 * sf_sh, ox + max_x + 3500 * sf_sh, oy + min_y - 750 * sf_sh)
    pm.add_geom_box(ox + min_x - 3500 * sf_sh, oy + max_y + north_ext + 750 * sf_sh, ox + max_x + 3500 * sf_sh, oy + max_y + north_ext + 3800 * sf_sh)
    pm.add_geom_box(ox + min_x - 3800 * sf_sh, oy + min_y - 3500 * sf_sh, ox + min_x - 750 * sf_sh, oy + max_y + north_ext + 3500 * sf_sh)
    pm.add_geom_box(ox + max_x + 750 * sf_sh, oy + min_y - 3500 * sf_sh, ox + max_x + 3800 * sf_sh, oy + max_y + north_ext + 3500 * sf_sh)

    draw_grid_system(msp, grid, ox, oy, scale=scale, dim_style=f"TSSD_DIM_{int(scale)}")
    beam_meta, support_union = build_and_draw_structural_geometry(msp, floor, x_map, y_map, ox, oy, scale, pm, mode)

    custom_tables = None
    if mode == "foundation":
        draw_foundation_layer(msp, floor, x_map, y_map, ox, oy, scale, pm)
        draw_beam_annotations(msp, floor, beam_meta, x_map, y_map, ox, oy, scale, pm, text_cfg=tcfg)
        notes = floor.get("foundation_sheet_notes", floor.get("beam_sheet_notes", []))
        title = floor.get("sheet_title", f"{floor['name']}平面布置图")
        sheet_no = floor.get("sheet_no", f"结施-{floor['floor_id']}")
        include_tables = False
        custom_tables = floor.get("custom_tables")
    elif mode == "column":
        draw_column_plan_annotations(msp, floor, x_map, y_map, ox, oy, scale, pm, text_cfg=tcfg)
        notes = floor.get("column_sheet_notes", floor.get("beam_sheet_notes", []))
        title = f"{floor['name']}柱墙平法施工图"
        sheet_no = floor.get("column_sheet_no", f"结施-{floor['floor_id']}-柱")
        include_tables = False
        custom_tables = floor.get("column_custom_tables")
    elif mode == "slab":
        draw_slabs_layer(msp, floor, x_map, y_map, ox, oy, scale, pm, support_union=support_union, text_cfg=tcfg)
        notes = floor.get("slab_sheet_notes", [])
        title = f"{floor['name']}板配筋施工图"
        sheet_no = floor.get("slab_sheet_no", f"结施-{floor['floor_id']}-板")
        include_tables = False
        custom_tables = list(floor.get("slab_custom_tables") or [])
        auto_slab_tbls = _build_orig_slab_rebar_tables(floor)
        if auto_slab_tbls:
            custom_tables.extend(auto_slab_tbls)
        custom_tables = custom_tables or None
    else:
        draw_beam_annotations(msp, floor, beam_meta, x_map, y_map, ox, oy, scale, pm, text_cfg=tcfg)
        sub_extra_w = draw_separate_beam_subplans(msp, floor, x_map, y_map, ox, oy, scale)
        plan_w += sub_extra_w
        # Render openings (FLOOR_HOLE closed curve + symbol), exterior stairs & cantilever free edges on beam sheet!
        for sl in floor.get("slabs", []):
            bg = sl.get("boundary_grids")
            if not bg:
                continue
            sx0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
            sx1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
            sy0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
            sy1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
            if sx0 > sx1: sx0, sx1 = sx1, sx0
            if sy0 > sy1: sy0, sy1 = sy1, sy0
            skind = str(sl.get("kind", "cast_in_place")).lower()
            if skind in ("opening", "escalator"):
                _draw_opening_symbol(msp, sl, sx0, sy0, sx1, sy1, scale, pm=None, compact_for_beam=True)
            elif skind == "stair_flight" and sl.get("show_on_beam", False):
                msp.add_lwpolyline([(sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)], close=True, dxfattribs={"layer": "FLOOR", "linetype": "DASHED"})
                if sl.get("beam_label") or sl.get("label"):
                    add_text(msp, sl.get("beam_label", sl.get("label", "")), (0.5 * (sx0 + sx1), 0.5 * (sy0 + sy1)), 1.75 * scale, "FLOOR_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
            elif sl.get("free_edges"):
                fe_ext0 = float(sl.get("free_edge_ext0_mm", 0.0))
                fe_ext1 = float(sl.get("free_edge_ext1_mm", 0.0))
                for fe in sl.get("free_edges", []):
                    if fe == "top":
                        msp.add_line((sx0 - fe_ext0, sy1), (sx1 + fe_ext1, sy1), dxfattribs={"layer": "FLOOR"})
                    elif fe == "bottom":
                        msp.add_line((sx0 - fe_ext0, sy0), (sx1 + fe_ext1, sy0), dxfattribs={"layer": "FLOOR"})
                    elif fe == "left":
                        msp.add_line((sx0, sy0 - fe_ext0), (sx0, sy1 + fe_ext1), dxfattribs={"layer": "FLOOR"})
                    elif fe == "right":
                        msp.add_line((sx1, sy0 - fe_ext0), (sx1, sy1 + fe_ext1), dxfattribs={"layer": "FLOOR"})
        notes = floor.get("beam_sheet_notes", [])
        title = f"{floor['name']}梁平法施工图"
        sheet_no = floor.get("beam_sheet_no", f"结施-{floor['floor_id']}-梁")
        include_tables = floor.get("include_default_kz_table", False)
        custom_tables = floor.get("beam_custom_tables")

    draw_review_and_diff_overlays(msp, ir, floor["floor_id"], x_map, y_map, ox, oy, scale=scale)
    active_story_tbl = ir.get("story_table") if _should_draw_story_table(ir, floor, mode) else None
    return draw_frame_and_notes(
        msp,
        ir,
        title,
        sheet_no,
        notes,
        ox + min_x,
        oy + min_y,
        plan_w,
        plan_h,
        scale=scale,
        include_tables=include_tables,
        custom_tables=custom_tables,
        story_table=active_story_tbl,
    )


def export_preview_png(dxf_path: Path, png_path: Path, dpi: int = 200) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import Frontend, RenderContext
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    from ezdxf.addons.drawing.config import Configuration, BackgroundPolicy

    plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False

    doc = ezdxf.readfile(str(dxf_path))
    for st in doc.styles:
        st.dxf.font = "Microsoft YaHei"
        st.dxf.bigfont = ""
    for ent in doc.modelspace().query("TEXT MTEXT"):
        if ent.dxftype() == "TEXT":
            t = ent.dxf.text
            ent.dxf.text = t.replace("%%130", "Φ").replace("%%131", "ΦⅡ").replace("%%132", "ΦⅢ").replace("%%133", "ΦⅣ")

    fig = plt.figure(figsize=(22, 10.5), dpi=dpi)
    ax = fig.add_axes([0, 0, 1, 1])
    ctx = RenderContext(doc)
    cfg = Configuration(background_policy=BackgroundPolicy.BLACK)
    out = MatplotlibBackend(ax)
    Frontend(ctx, out, config=cfg).draw_layout(doc.modelspace(), finalize=True)
    png_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(png_path), dpi=dpi, facecolor="#111111")
    plt.close(fig)
    print(f"[preview] -> {png_path}")


def _filter_floors_and_elements(
    ir: dict,
    scope: str = "all",
    floors_arg: str | None = None,
    elements_arg: str | None = None,
) -> tuple[list[tuple[dict, list[str]]], bool]:
    """
    Filter floors and per-floor sheet_modes according to user upfront alignment:
    - scope: 'all' (全楼含基础) | 'upper' (上部结构，自动剔除基础) | 'floors' (具体楼层/标高范围)
    - floors_arg: comma-separated floor_ids OR 'elev:<min>~<max>'
    - elements_arg: comma-separated subset of {foundation, column, beam, slab, detail}
    """
    selected_elems: set[str] | None = None
    if elements_arg:
        selected_elems = {e.strip().lower() for e in elements_arg.split(",") if e.strip()}

    raw_floors = list(ir.get("floors", []))
    matched_floors: list[dict] = []
    if scope == "upper":
        matched_floors = [fl for fl in raw_floors if str(fl.get("floor_type", "")).lower() != "foundation"]
    elif scope == "floors" and floors_arg:
        fa = floors_arg.strip()
        if fa.lower().startswith("elev:"):
            rng = fa[5:].split("~")
            lo = float(rng[0]) if len(rng) >= 1 and rng[0] else -1e9
            hi = float(rng[1]) if len(rng) >= 2 and rng[1] else 1e9
            for fl in raw_floors:
                ev = fl.get("elevation_m")
                if ev is not None and lo - 1e-4 <= float(ev) <= hi + 1e-4:
                    matched_floors.append(fl)
        else:
            want_ids = {tok.strip() for tok in fa.split(",") if tok.strip()}
            for fl in raw_floors:
                if fl.get("floor_id") in want_ids or fl.get("name") in want_ids:
                    matched_floors.append(fl)
    else:
        matched_floors = raw_floors

    plan_jobs: list[tuple[dict, list[str]]] = []
    for fl in matched_floors:
        is_fnd = str(fl.get("floor_type", "")).lower() == "foundation"
        explicit = [str(m) for m in (fl.get("sheet_modes") or [])]
        if selected_elems is not None:
            if explicit:
                # Respect explicit floor sheet_modes (e.g., partial beam-only or dedicated column plans!)
                modes = [m for m in explicit if m in selected_elems]
            elif is_fnd:
                modes = ["foundation"] if "foundation" in selected_elems else []
            else:
                modes = [m for m in ("column", "slab", "beam") if m in selected_elems]
        elif explicit:
            modes = explicit
        else:
            modes = ["foundation"] if is_fnd else ["slab", "beam"]
        if modes:
            plan_jobs.append((fl, modes))

    has_details = bool(ir.get("details"))
    include_details = has_details and (selected_elems is None or "detail" in selected_elems)
    return plan_jobs, include_details


def main() -> None:
    parser = argparse.ArgumentParser(description="Render structural IR JSON to Company/TSSD/YJK compatible DXF (v9)")
    parser.add_argument("ir_json", help="Input validated IR JSON path")
    parser.add_argument("--out", required=True, help="Output combined DXF path")
    parser.add_argument("--scale", type=float, default=100.0)
    parser.add_argument("--split-sheets", action="store_true")
    parser.add_argument("--preview-dir", help="Optional directory to export offline self-check PNG previews")
    parser.add_argument("--preview-dpi", type=int, default=160, help="Preview PNG DPI (default 160)")
    parser.add_argument("--scope", choices=["all", "upper", "floors"], default="all", help="Conversion location scope: all / upper / floors")
    parser.add_argument("--floors", help="Floor IDs (comma-separated) or elevation range 'elev:min~max' when --scope floors")
    parser.add_argument("--elements", help="Comma-separated element types: foundation,column,beam,slab,detail")
    parser.add_argument("--text-size-mode", choices=["adaptive", "fixed"], help="Override IR text sizing mode: adaptive (default) vs fixed")
    parser.add_argument("--text-height-mm", type=float, help="Fixed paper text height in mm when --text-size-mode fixed (e.g. 2.5)")
    args = parser.parse_args()

    ir = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    text_cfg = resolve_text_config(ir, cli_mode=args.text_size_mode, cli_height_mm=args.text_height_mm)
    plan_jobs, include_details = _filter_floors_and_elements(ir, scope=args.scope, floors_arg=args.floors, elements_arg=args.elements)

    doc = create_base_doc(scale=args.scale)
    sheet_gap = 15000.0 * (args.scale / 100.0)
    cur_y = 0.0
    for fl, modes in plan_jobs:
        min_x_fl = min(float(a["coord_mm"]) for a in fl["grid"]["x_axes"])
        min_y_fl = min(float(a["coord_mm"]) for a in fl["grid"]["y_axes"])
        oy_fl = cur_y - min_y_fl
        cur_x = 0.0
        row_max_h = 0.0
        for mode in modes:
            ox_fl = cur_x - min_x_fl
            fw, fh = render_floor_sheet(doc, ir, fl, mode, ox=ox_fl, oy=oy_fl, scale=args.scale, text_cfg=text_cfg)
            cur_x += fw + sheet_gap
            row_max_h = max(row_max_h, fh)
        cur_y += row_max_h + sheet_gap

    # Group details into sheets (by optional sheet_group & configurable max_per_sheet, default 6, up to 12 for compact column sections)
    detail_groups: list[tuple[str, str, list[dict]]] = []
    if include_details:
        by_grp: dict[str, list[dict]] = {}
        for det in ir.get("details", []):
            grp = str(det.get("sheet_group") or "DETAILS_1")
            by_grp.setdefault(grp, []).append(det)
        sheet_seq = 0
        for grp_key, dets in by_grp.items():
            max_ps = max(1, int(dets[0].get("max_per_sheet", 6)))
            n_chunks = (len(dets) + max_ps - 1) // max_ps
            for chunk_idx, chunk_i in enumerate(range(0, len(dets), max_ps)):
                sheet_seq += 1
                chunk = dets[chunk_i:chunk_i + max_ps]
                sfx = f"（{chunk_idx + 1}）" if n_chunks > 1 else (f"（{sheet_seq}）" if len(by_grp) > 1 and not chunk[0].get("sheet_title") else "")
                stitle = str(chunk[0].get("sheet_title") or f"结构节点大样施工图{sfx}")
                if n_chunks > 1 and chunk[0].get("sheet_title"):
                    stitle = f"{stitle}（{chunk_idx + 1}）"
                detail_groups.append((f"{grp_key}_{chunk_idx + 1}", stitle, chunk))
        cur_x = 0.0
        row_max_h = 0.0
        for gi, (gid, stitle, chunk) in enumerate(detail_groups, 1):
            sno = str(chunk[0].get("sheet_no") or f"结施-大样{gi}")
            fw, fh = render_details_sheet(doc, ir, chunk, ox=cur_x, oy=cur_y, scale=args.scale, sheet_title=stitle, sheet_no=sno, text_cfg=text_cfg)
            cur_x += fw + sheet_gap
            row_max_h = max(row_max_h, fh)
        cur_y += row_max_h + sheet_gap

    doc.saveas(str(out_path))
    print(f"[dxf-combined] -> {out_path}")

    single_files: list[Path] = []
    if args.split_sheets or args.preview_dir:
        split_dir = out_path.parent / "sheets"
        split_dir.mkdir(parents=True, exist_ok=True)
        for fl, modes in plan_jobs:
            for mode in modes:
                sdoc = create_base_doc(scale=args.scale)
                render_floor_sheet(sdoc, ir, fl, mode, ox=0.0, oy=0.0, scale=args.scale, text_cfg=text_cfg)
                sp = split_dir / f"{out_path.stem}_{fl['floor_id']}_{mode}.dxf"
                sdoc.saveas(str(sp))
                single_files.append(sp)
                print(f"[dxf-sheet] -> {sp}")
        for gi, (gid, stitle, chunk) in enumerate(detail_groups, 1):
            sno = str(chunk[0].get("sheet_no") or f"结施-大样{gi}")
            sdoc = create_base_doc(scale=args.scale)
            render_details_sheet(sdoc, ir, chunk, ox=0.0, oy=0.0, scale=args.scale, sheet_title=stitle, sheet_no=sno, text_cfg=text_cfg)
            sp = split_dir / f"{out_path.stem}_detail_{gi}.dxf"
            sdoc.saveas(str(sp))
            single_files.append(sp)
            print(f"[dxf-sheet] -> {sp}")

    if args.preview_dir:
        pdir = Path(args.preview_dir)
        for sp in single_files:
            export_preview_png(sp, pdir / f"{sp.stem}_preview.png", dpi=args.preview_dpi)


if __name__ == "__main__":
    main()
