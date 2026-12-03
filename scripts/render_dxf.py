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
from shapely.ops import unary_union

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
    ("DOTE", 1, "CENTER", 15, True),
    ("AXIS_TEXT", 2, "Continuous", 18, True),
    ("PUB_DIM", 3, "Continuous", 15, True),
    ("PUB_TEXT", 7, "Continuous", 25, True),
    ("PUB_TBOX", 7, "Continuous", 35, True),
    ("COLU", 2, "Continuous", 40, True),
    ("COLU_GZ", 6, "Continuous", 35, True),
    ("WALL", 7, "Continuous", 40, True),
    ("WALL_OPEN", 8, "Continuous", 15, True),
    ("WALL_PART", 8, "DASHED", 15, True),
    ("COLU_TEXT", 3, "Continuous", 20, True),
    ("COLU_DIM", 3, "Continuous", 15, True),
    ("BEAM", 4, "Continuous", 35, True),
    ("BEAM_QL", 140, "CENTER2", 20, True),
    ("BEAM_TEXT", 3, "Continuous", 20, True),
    ("BEAM_ADD", 1, "Continuous", 25, True),
    ("SLAB_EDGE", 8, "Continuous", 25, True),
    ("SLAB_HATCH", 253, "Continuous", 13, True),
    ("SLAB_REIN", 6, "Continuous", 50, True),
    ("SLAB_REIN_BOT", 6, "Continuous", 50, True),
    ("SLAB_REIN_TOP", 1, "Continuous", 50, True),
    ("SLAB_TEXT", 3, "Continuous", 20, True),
    ("SLAB_YKB", 150, "Continuous", 20, True),
    ("FND_STRIP", 5, "Continuous", 30, True),
    ("FND_ISO", 2, "Continuous", 35, True),
    ("FND_PILE", 1, "Continuous", 25, True),
    ("FND_BEAM", 4, "Continuous", 35, True),
    ("FND_RAFT", 8, "DASHED", 20, True),
    ("FND_TEXT", 3, "Continuous", 20, True),
    ("CHECK_REVIEW", 1, "Continuous", 35, False),
    ("CHECK_ARCH_DIFF", 30, "Continuous", 35, False),
    ("CHECK_ORIG_TAG", 9, "Continuous", 13, False),
    ("REF_UNDERLAY", 8, "Continuous", 13, False),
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
        code = REBAR_TSSD_MAP.get(grade, "%%130")
        return f"{cnt}{code}{rest}"

    return re.sub(r"(\d+)?x?(HPB235|HRB335|HPB300|HRB400E?|HRB500|CRB_OLD)-(\d+(?:[@/]\d+)*)", _repl, s)


def fmt_stirrup(st: dict | None) -> str:
    if not st:
        return ""
    code = REBAR_TSSD_MAP.get(st.get("grade", "HPB235"), "%%130")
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
    doc.header["$LTSCALE"] = scale
    doc.header["$DIMSCALE"] = scale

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


def draw_shapely_geometry(msp, geom, layer: str, linetype: str | None = None, hatch_solid: bool = False):
    """Write all exterior & interior rings of a shapely Polygon/MultiPolygon as closed LWPOLYLINEs."""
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
            hatch = msp.add_hatch(dxfattribs={"layer": layer})
            hatch.set_solid_fill()
            hatch.paths.add_polyline_path(ext_pts, is_closed=True)


def make_strip_polygon(p0: tuple[float, float], p1: tuple[float, float], width: float, offset: float = 0.0) -> Polygon | None:
    """Create an exact closed rectangular polygon for a wall/beam segment with optional perpendicular offset."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy)
    if L < 1.0:
        return None
    nx, ny = -dy / L, dx / L
    if abs(dx) >= abs(dy):
        sx, sy = 0.0, 1.0
    else:
        sx, sy = 1.0, 0.0
    if abs(dx) > 1.0 and abs(dy) > 1.0:
        sx, sy = nx, ny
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

    ext = 2600.0
    dim_off_bay = 1500.0
    dim_off_tot = 2400.0
    bub_r = 4.0 * scale  # Exact 400mm radius matching ref_template.dxf!
    bub_off = 3250.0

    common_x = set(north_labels) & set(south_labels)
    y_mid_split = y_map.get("F", (min_y + max_y) * 0.5)
    for a in x_axes:
        lbl = str(a["label"])
        x = ox + float(a["coord_mm"])
        if lbl in common_x:
            msp.add_line((x, oy + min_y - ext), (x, oy + top_y + ext), dxfattribs={"layer": "DOTE"})
        elif lbl in north_labels:
            msp.add_line((x, oy + y_mid_split - 1200), (x, oy + top_y + ext), dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((x, oy + min_y - ext), (x, oy + y_mid_split + 1200), dxfattribs={"layer": "DOTE"})

    common_y = set(west_y_labels) & set(east_y_labels)
    x_mid_split = 0.5 * (min_x + max_x)
    for a in y_axes:
        lbl = str(a["label"])
        y = oy + float(a["coord_mm"])
        if lbl in common_y:
            msp.add_line((ox + min_x - ext, y), (ox + max_x + ext, y), dxfattribs={"layer": "DOTE"})
        elif lbl in west_y_labels:
            msp.add_line((ox + min_x - ext, y), (ox + x_mid_split + 1200, y), dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((ox + x_mid_split - 1200, y), (ox + max_x + ext, y), dxfattribs={"layer": "DOTE"})

    def draw_bubble(cx: float, cy: float, label: str):
        msp.add_circle((cx, cy), radius=bub_r, dxfattribs={"layer": "AXIS_TEXT"})
        if "/" in label:
            num, den = label.split("/", 1)
            bar_half = bub_r * 0.62
            msp.add_line((cx - bar_half, cy), (cx + bar_half, cy), dxfattribs={"layer": "AXIS_TEXT"})
            frac_h = 2.35 * scale
            add_text(msp, num.strip(), (cx, cy + bub_r * 0.37), frac_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
            add_text(msp, den.strip(), (cx, cy - bub_r * 0.37), frac_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            txt_h = 3.5 * scale if len(label) <= 2 else 2.7 * scale
            add_text(msp, label, (cx, cy), txt_h, "AXIS_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.MIDDLE_CENTER)

    def compute_dodged(labels: list[str], coord_map: dict[str, float], min_gap: float) -> dict[str, float]:
        xs = {lbl: coord_map[lbl] for lbl in labels}
        for i in range(len(labels) - 1):
            a, b = labels[i], labels[i + 1]
            gap = xs[b] - xs[a]
            if gap < min_gap:
                push = 0.5 * (min_gap - gap)
                xs[a] -= push
                xs[b] += push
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
            msp.add_lwpolyline([(x, oy + top_y + ext), (x, oy + top_y + ext + 180), (bx, y_top_bub - bub_r)], dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((x, oy + top_y + ext), (bx, y_top_bub - bub_r), dxfattribs={"layer": "DOTE"})
        draw_bubble(bx, y_top_bub, lbl)
    for i in range(len(north_labels) - 1):
        xa, xb = ox + x_map[north_labels[i]], ox + x_map[north_labels[i + 1]]
        msp.add_linear_dim(base=(0.5 * (xa + xb), oy + top_y + dim_off_bay), p1=(xa, oy + top_y + 400), p2=(xb, oy + top_y + 400), dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()
    msp.add_linear_dim(base=(ox + 0.5 * (min_x + max_x), oy + top_y + dim_off_tot), p1=(ox + min_x, oy + top_y + 400), p2=(ox + max_x, oy + top_y + 400), dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()

    y_bot_bub = oy + min_y - bub_off
    for lbl in south_labels:
        x, bx = ox + x_map[lbl], ox + south_bub_x[lbl]
        if abs(bx - x) > 1.0:
            msp.add_lwpolyline([(x, oy + min_y - ext), (x, oy + min_y - ext - 180), (bx, y_bot_bub + bub_r)], dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((x, oy + min_y - ext), (bx, y_bot_bub + bub_r), dxfattribs={"layer": "DOTE"})
        draw_bubble(bx, y_bot_bub, lbl)
    for i in range(len(south_labels) - 1):
        xa, xb = ox + x_map[south_labels[i]], ox + x_map[south_labels[i + 1]]
        msp.add_linear_dim(base=(0.5 * (xa + xb), oy + min_y - dim_off_bay), p1=(xa, oy + min_y - 400), p2=(xb, oy + min_y - 400), dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()
    msp.add_linear_dim(base=(ox + 0.5 * (min_x + max_x), oy + min_y - dim_off_tot), p1=(ox + min_x, oy + min_y - 400), p2=(ox + max_x, oy + min_y - 400), dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()

    x_left_bub = ox + min_x - bub_off
    x_right_bub = ox + max_x + bub_off
    for lbl in west_y_labels:
        y, by = oy + y_map[lbl], oy + west_bub_y[lbl]
        if abs(by - y) > 1.0:
            msp.add_lwpolyline([(ox + min_x - ext, y), (ox + min_x - ext - 180, y), (x_left_bub + bub_r, by)], dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((ox + min_x - ext, y), (x_left_bub + bub_r, by), dxfattribs={"layer": "DOTE"})
        draw_bubble(x_left_bub, by, lbl)
    for lbl in east_y_labels:
        y, by = oy + y_map[lbl], oy + east_bub_y[lbl]
        if abs(by - y) > 1.0:
            msp.add_lwpolyline([(ox + max_x + ext, y), (ox + max_x + ext + 180, y), (x_right_bub - bub_r, by)], dxfattribs={"layer": "DOTE"})
        else:
            msp.add_line((ox + max_x + ext, y), (x_right_bub - bub_r, by), dxfattribs={"layer": "DOTE"})
        draw_bubble(x_right_bub, by, lbl)
    for i in range(len(west_y_labels) - 1):
        ya, yb = oy + y_map[west_y_labels[i]], oy + y_map[west_y_labels[i + 1]]
        msp.add_linear_dim(base=(ox + min_x - dim_off_bay, 0.5 * (ya + yb)), p1=(ox + min_x - 400, ya), p2=(ox + min_x - 400, yb), angle=90, dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()
    for i in range(len(east_y_labels) - 1):
        ya, yb = oy + y_map[east_y_labels[i]], oy + y_map[east_y_labels[i + 1]]
        msp.add_linear_dim(base=(ox + max_x + dim_off_bay, 0.5 * (ya + yb)), p1=(ox + max_x + 400, ya), p2=(ox + max_x + 400, yb), angle=90, dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()
    msp.add_linear_dim(base=(ox + min_x - dim_off_tot, oy + 0.5 * (min_y + max_y)), p1=(ox + min_x - 400, oy + min_y), p2=(ox + min_x - 400, oy + max_y), angle=90, dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()
    msp.add_linear_dim(base=(ox + max_x + dim_off_tot, oy + 0.5 * (min_y + max_y)), p1=(ox + max_x + 400, oy + min_y), p2=(ox + max_x + 400, oy + max_y), angle=90, dimstyle=dim_style, dxfattribs={"layer": "PUB_DIM"}).render()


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
    # 1. Columns (KZ & GZ)
    rc_col_polys = []
    gz_col_polys = []
    for col in floor.get("columns", []):
        cx, cy = resolve_pt(col["grid_pos"], x_map, y_map, ox, oy)
        sec = col["section"]
        b, h = float(sec["b_mm"]), float(sec["h_mm"])
        wl = float(sec.get("west_mm", b / 2.0))
        wr = float(sec.get("east_mm", b / 2.0))
        hb = float(sec.get("south_mm", h / 2.0))
        ht = float(sec.get("north_mm", h / 2.0))
        if sec.get("shape") == "circle":
            poly = Point(cx, cy).buffer(0.5 * b, resolution=12)
        else:
            poly = sbox(cx - wl, cy - hb, cx + wr, cy + ht)
        pm.add_geom_box(cx - wl, cy - hb, cx + wr, cy + ht)
        if col.get("kind") == "rc_column":
            rc_col_polys.append(poly)
        else:
            gz_col_polys.append(poly)

    rc_col_union = unary_union(rc_col_polys) if rc_col_polys else Polygon()
    gz_col_union = unary_union(gz_col_polys) if gz_col_polys else Polygon()
    all_col_union = unary_union([rc_col_union, gz_col_union])

    draw_shapely_geometry(msp, rc_col_union, layer="COLU", hatch_solid=True)
    draw_shapely_geometry(msp, gz_col_union, layer="COLU_GZ", hatch_solid=True)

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
            bminx, bminy, bmaxx, bmaxy = poly.bounds
            pm.add_geom_box(bminx, bminy, bmaxx, bmaxy)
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

    # 3. Bearing Walls (exact mitered corner closure + LL-style flush opening projection lines!)
    wall_polys = []
    wall_solid_segs: list[tuple[tuple[float, float], tuple[float, float], float]] = []
    opening_draw_jobs: list[tuple[tuple[float, float], tuple[float, float], float, str]] = []

    for wall in floor.get("walls", []):
        p0 = resolve_pt(wall["start_grid"], x_map, y_map, ox, oy)
        p1 = resolve_pt(wall["end_grid"], x_map, y_map, ox, oy)
        thick = float(wall.get("thickness_mm", 240.0))
        off = float(wall.get("offset_mm", 0.0))

        dx, dy = p1[0] - p0[0], p1[1] - p0[1]
        L = math.hypot(dx, dy)
        if L < 1.0:
            continue
        ux, uy = dx / L, dy / L
        sx, sy = (0.0, 1.0) if abs(dx) >= abs(dy) else (1.0, 0.0)
        if abs(dx) > 1.0 and abs(dy) > 1.0:
            sx, sy = -uy, ux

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
                wall_polys.append(poly)
                c0 = (sp0[0] + sx * off, sp0[1] + sy * off)
                c1 = (sp1[0] + sx * off, sp1[1] + sy * off)
                wall_solid_segs.append((c0, c1, thick))
                bminx, bminy, bmaxx, bmaxy = poly.bounds
                pm.add_geom_box(bminx, bminy, bmaxx, bmaxy)

    # Exact geometric miter-join closure at ALL angled wall corners (45-deg, 90-deg, 135-deg -> ZERO V-notches!)
    wall_polys.extend(_compute_miter_polys(wall_solid_segs))

    # Exact boolean union of ALL walls + miter corners, minus ALL columns & GZ -> 100% closed!
    wall_union_raw = unary_union(wall_polys).buffer(0) if wall_polys else Polygon()
    wall_clean = wall_union_raw.difference(all_col_union)
    draw_shapely_geometry(msp, wall_clean, layer="WALL", hatch_solid=False)

    # Draw masonry openings (LL coupling-beam style: flush outer wall lines at exact +-thick/2!)
    # - Door openings: two flush DASHED outer lines at +-0.50*thick (matching shear-wall LL lintel convention!)
    # - Window openings (240mm & 370mm): two flush Continuous outer lines at +-0.50*thick + two inner sash lines (+-45mm)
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
            # Flush outer wall faces (+-thick/2) + centered double window sash lines (+-45mm)
            for off_n in (-half, half):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_OPEN",
                    linetype="Continuous",
                )
            sash_off = min(45.0, thick * 0.16)
            for off_n in (-sash_off, sash_off):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_OPEN",
                    linetype="Continuous",
                )
        else:
            # Door / passage opening: LL coupling-beam style flush outer lines (+-thick/2, DASHED!)
            for off_n in (-half, half):
                _draw_clipped_line(
                    (op_p0[0] + nx * off_n, op_p0[1] + ny * off_n),
                    (op_p1[0] + nx * off_n, op_p1[1] + ny * off_n),
                    layer="WALL_OPEN",
                    linetype="DASHED",
                )

    # Unified Open-Junction TSSD LINE Beam Engine (designer-locked 图2 convention):
    # - ALL intersecting beams (T-junctions, +-crossings, L-corners, regardless of primary/secondary tier)
    #   are boolean-unioned into one unified beam network so BOTH intersecting beam edges break open cleanly
    #   into crisp 90-deg L-corners with ZERO dividing lines crossing any beam mouth!
    # - Columns & bearing walls (base_obs) are subtracted at exact 0.000mm OSNAP precision, and all contact
    #   faces lying on column/wall boundaries are stripped (ZERO duplicate cyan caps over yellow COLU or white WALL).
    # - Free cantilever tips remain cleanly capped; collinear ring segments are merged into single native LINEs
    #   for crisp uniform DASHED phasing on slab plans.
    base_obs = unary_union([all_col_union, wall_union_raw]).buffer(0)
    base_obs_eps = base_obs.buffer(0.02, join_style=2) if not base_obs.is_empty else Polygon()
    beam_clean = all_beam_union.difference(base_obs) if not all_beam_union.is_empty else Polygon()

    lt = None if mode in ("beam", "foundation") else "DASHED"
    beam_layer = "FND_BEAM" if mode == "foundation" else "BEAM"
    beam_attribs: dict[str, Any] = {"layer": beam_layer}
    if lt:
        beam_attribs["linetype"] = lt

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

    def _emit_beam_edge(seg: LineString) -> None:
        if seg.length <= 5.0:
            return
        if base_obs.is_empty:
            coords = list(seg.coords)
            msp.add_line(coords[0], coords[-1], dxfattribs=beam_attribs)
            return
        # Exact 0.000mm subtraction of any portion lying on column/wall faces
        rem = seg.difference(base_obs)
        stack = [rem]
        while stack:
            g = stack.pop()
            if g is None or g.is_empty:
                continue
            if g.geom_type == "LineString":
                if g.length <= 5.0:
                    continue
                # Guard against 1e-12mm floating-point drift on oblique column/wall contact faces
                if not base_obs_eps.is_empty and g.intersection(base_obs_eps).length > 0.98 * g.length:
                    continue
                coords = list(g.coords)
                msp.add_line(coords[0], coords[-1], dxfattribs=beam_attribs)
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
                        dxfattribs={"layer": "PUB_DIM"},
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
                        dxfattribs={"layer": "PUB_DIM"},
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
        draw_shapely_geometry(msp, outer_u, layer="FND_STRIP", hatch_solid=False)
    if strip_inner_polys:
        inner_u = unary_union(strip_inner_polys).buffer(0)
        draw_shapely_geometry(msp, inner_u, layer="FND_STRIP", linetype="DASHED", hatch_solid=False)

    # 2. Isolated footings (DJp/DJj / ZJ, supporting eccentric footing offsets, circular columns, 22G101-3 Pingfa & PUB_DIM!)
    iso_outer_polys = []
    iso_label_jobs = []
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
        # Inner step ONLY when explicitly set for stepped DJj (sloped DJp draws NO intermediate box!)
        step_b = float(iso.get("step_bx_mm", 0.0))
        step_h = float(iso.get("step_by_mm", 0.0))
        if step_b > cb + 100 and step_h > ch + 100:
            shx, shy = step_b * 0.5, step_h * 0.5
            msp.add_lwpolyline([(fx - shx, fy - shy), (fx + shx, fy - shy), (fx + shx, fy + shy), (fx - shx, fy + shy)], close=True, dxfattribs={"layer": "FND_ISO"})
        # 4 diagonal pyramid hip lines from column pedestal to outer footing corners
        for sx_s, sy_s in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            msp.add_line((cx + sx_s * chx, cy + sy_s * chy), (fx + sx_s * hx, fy + sy_s * hy), dxfattribs={"layer": "FND_ISO"})
        pm.add_geom_box(fx - hx, fy - hy, fx + hx, fy + hy)

        # Isolated footing b1/b2 & h1/h2 positioning dimensions (PUB_DIM)
        if iso.get("show_dim", False):
            dy_side = float(iso.get("dim_y_side", -1.0))
            dx_side = float(iso.get("dim_x_side", -1.0))
            if not iso.get("dim_skip_x", False):
                yd = (fy - hy - 380.0) if dy_side < 0 else (fy + hy + 380.0)
                for xa, xb in [(fx - hx, cx), (cx, fx + hx)]:
                    if abs(xb - xa) >= 100.0:
                        msp.add_linear_dim(base=(0.5 * (xa + xb), yd), p1=(xa, fy + dy_side * hy), p2=(xb, fy + dy_side * hy), dimstyle=fdim_style, dxfattribs={"layer": "PUB_DIM"}).render()
                pm.add_geom_box(fx - hx, yd - 240, fx + hx, yd + 240)
            if not iso.get("dim_skip_y", False):
                xd = (fx - hx - 380.0) if dx_side < 0 else (fx + hx + 380.0)
                for ya, yb in [(fy - hy, cy), (cy, fy + hy)]:
                    if abs(yb - ya) >= 100.0:
                        msp.add_linear_dim(base=(xd, 0.5 * (ya + yb)), p1=(fx + dx_side * hx, ya), p2=(fx + dx_side * hx, yb), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "PUB_DIM"}).render()
                pm.add_geom_box(xd - 240, fy - hy, xd + 240, fy + hy)

        if iso.get("pingfa_lines"):
            iso_pingfa_jobs.append((iso["pingfa_lines"], fx, fy, hx, hy, float(iso.get("label_x_side", 1.0)), float(iso.get("label_y_side", 1.0)), float(iso.get("leader_mm", 480.0)), bool(iso.get("force_side", False))))
        elif iso.get("show_label", True):
            iso_label_jobs.append((iso["id"], fx, fy, hx, hy))

    # 2b. Multi-pile caps (KZJ1~11) & precast square/circular piles (FND_PILE)
    def _draw_single_pile(px: float, py: float, psize: float, pshape: str = "rect"):
        hp = psize * 0.5
        if pshape == "circle":
            msp.add_circle((px, py), radius=hp, dxfattribs={"layer": "FND_PILE"})
            msp.add_line((px - hp * 0.7, py - hp * 0.7), (px + hp * 0.7, py + hp * 0.7), dxfattribs={"layer": "FND_PILE"})
            msp.add_line((px - hp * 0.7, py + hp * 0.7), (px + hp * 0.7, py - hp * 0.7), dxfattribs={"layer": "FND_PILE"})
        else:
            msp.add_lwpolyline([(px - hp, py - hp), (px + hp, py - hp), (px + hp, py + hp), (px - hp, py + hp)], close=True, dxfattribs={"layer": "FND_PILE"})
            msp.add_line((px - hp, py - hp), (px + hp, py + hp), dxfattribs={"layer": "FND_PILE"})
            msp.add_line((px - hp, py + hp), (px + hp, py - hp), dxfattribs={"layer": "FND_PILE"})

    for cap in floor.get("pile_caps", []):
        cx, cy = resolve_pt(cap["grid_pos"], x_map, y_map, ox, oy)
        fx = cx + float(cap.get("cap_dx_mm", 0.0))
        fy = cy + float(cap.get("cap_dy_mm", 0.0))
        if cap.get("polygon_rel"):
            pts = [(fx + float(dx), fy + float(dy)) for dx, dy in cap["polygon_rel"]]
            cpoly = Polygon(pts)
            iso_outer_polys.append(cpoly)
            minx, miny, maxx, maxy = cpoly.bounds
            hx, hy = 0.5 * (maxx - minx), 0.5 * (maxy - miny)
            lfx, lfy = 0.5 * (minx + maxx), 0.5 * (miny + maxy)
        else:
            bx = float(cap["bx_mm"])
            by = float(cap["by_mm"])
            hx, hy = bx * 0.5, by * 0.5
            lfx, lfy = fx, fy
            iso_outer_polys.append(sbox(fx - hx, fy - hy, fx + hx, fy + hy))
            step_b = float(cap.get("step_bx_mm", 0.0))
            step_h = float(cap.get("step_by_mm", 0.0))
            if step_b > 200 and step_h > 200:
                shx, shy = step_b * 0.5, step_h * 0.5
                msp.add_lwpolyline([(fx - shx, fy - shy), (fx + shx, fy - shy), (fx + shx, fy + shy), (fx - shx, fy + shy)], close=True, dxfattribs={"layer": "FND_ISO"})
        psize = float(cap.get("pile_size_mm", 450.0))
        pshape = cap.get("pile_shape", "rect")
        for pdx, pdy in cap.get("piles_rel", []):
            _draw_single_pile(fx + float(pdx), fy + float(pdy), psize, pshape)
        pm.add_geom_box(lfx - hx, lfy - hy, lfx + hx, lfy + hy)
        if cap.get("show_label", True):
            iso_label_jobs.append((cap["id"], lfx, lfy, hx, hy))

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
        draw_shapely_geometry(msp, iso_u, layer="FND_ISO", hatch_solid=False)

    # 2c. Explicit custom chained foundation dimensions (e.g., twin combined DJp04a 1930|3000|1930, elevator raft!)
    for fdim in floor.get("foundation_dims", []):
        ori = fdim.get("orientation", "horizontal")
        if ori == "horizontal":
            y_base = oy + y_map[str(fdim["y_axis"])] + float(fdim.get("dy_mm", 0.0))
            pts_x = [ox + x_map[str(p["x"])] + float(p.get("dx_mm", 0.0)) for p in fdim["points"]]
            for i_p in range(len(pts_x) - 1):
                xa, xb = pts_x[i_p], pts_x[i_p + 1]
                msp.add_linear_dim(base=(0.5 * (xa + xb), y_base), p1=(xa, y_base), p2=(xb, y_base), dimstyle=fdim_style, dxfattribs={"layer": "PUB_DIM"}).render()
            pm.add_geom_box(min(pts_x), y_base - 250, max(pts_x), y_base + 250)
        else:
            x_base = ox + x_map[str(fdim["x_axis"])] + float(fdim.get("dx_mm", 0.0))
            pts_y = [oy + y_map[str(p["y"])] + float(p.get("dy_mm", 0.0)) for p in fdim["points"]]
            for i_p in range(len(pts_y) - 1):
                ya, yb = pts_y[i_p], pts_y[i_p + 1]
                msp.add_linear_dim(base=(x_base, 0.5 * (ya + yb)), p1=(x_base, ya), p2=(x_base, yb), angle=90, dimstyle=fdim_style, dxfattribs={"layer": "PUB_DIM"}).render()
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
        msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "FND_RAFT", "linetype": "DASHED"})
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
            add_text(msp, ln, (tx, yl), raft_h, "FND_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)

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
            msp.add_line((ax, ey), (ax, yt if ss > 0 else yb), dxfattribs={"layer": "FND_TEXT"})
            for idx, ln in enumerate(flines):
                add_text(msp, ln, (ax + 70, yt - pf_h - idx * pf_gap), pf_h, "FND_TEXT")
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
            msp.add_line((ex, ay), (xl if ss < 0 else xr, ay), dxfattribs={"layer": "FND_TEXT"})
            for idx, ln in enumerate(flines):
                add_text(msp, ln, (xl + pf_h + idx * pf_gap, ay + 70), pf_h, "FND_TEXT", rotation=90)

    # 4b. Short 22G101-3 Strip Footing IDs on ALL remaining segments (zero omitted bays!)
    tag_h = 1.95 * scale
    for tag, lx, ly, w_mm, off_mm, orient, sgn in strip_label_jobs:
        tw = visual_char_units(tag) * tag_h
        # Place cleanly in open band between wall face (~200mm) and outer footing edge (w_mm/2)
        if orient == "horizontal":
            band_pos = off_mm + sgn * max(360.0, min(w_mm * 0.5 - 220.0, 620.0))
            band_neg = off_mm - sgn * max(360.0, min(w_mm * 0.5 - 220.0, 620.0))
            cands = [
                ((lx, ly + band_pos), (lx - tw / 2, ly + band_pos - tag_h / 2, lx + tw / 2, ly + band_pos + tag_h / 2)),
                ((lx, ly + band_neg), (lx - tw / 2, ly + band_neg - tag_h / 2, lx + tw / 2, ly + band_neg + tag_h / 2)),
                ((lx + 650, ly + band_pos), (lx + 650 - tw / 2, ly + band_pos - tag_h / 2, lx + 650 + tw / 2, ly + band_pos + tag_h / 2)),
            ]
            (px, py), _ = pm.pick_best(cands, register_pad=35.0)
            add_text(msp, tag, (px, py), tag_h, "FND_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
        else:
            band_pos = off_mm + sgn * max(380.0, min(w_mm * 0.5 - 220.0, 680.0))
            band_neg = off_mm - sgn * max(380.0, min(w_mm * 0.5 - 220.0, 680.0))
            cands = [
                ((lx + band_pos, ly), (lx + band_pos - tag_h / 2, ly - tw / 2, lx + band_pos + tag_h / 2, ly + tw / 2)),
                ((lx + band_neg, ly), (lx + band_neg - tag_h / 2, ly - tw / 2, lx + band_neg + tag_h / 2, ly + tw / 2)),
                ((lx + band_pos, ly + 650), (lx + band_pos - tag_h / 2, ly + 650 - tw / 2, lx + band_pos + tag_h / 2, ly + 650 + tw / 2)),
            ]
            (px, py), _ = pm.pick_best(cands, register_pad=35.0)
            add_text(msp, tag, (px, py), tag_h, "FND_TEXT", align=TextEntityAlignment.MIDDLE_CENTER, rotation=90)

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
        msp.add_line((px0, py0), (px0, yt if ssy > 0 else yb), dxfattribs={"layer": "FND_TEXT"})
        for idx, ln in enumerate(flines):
            add_text(msp, ln, (tx_l, yt - pf_h - idx * pf_gap), pf_h, "FND_TEXT")

    for iso_id, cx, cy, hx, hy in iso_label_jobs:
        tw = visual_char_units(iso_id) * tag_h
        cands = [
            ((cx + hx + 160, cy - hy + 120), (cx + hx + 160, cy - hy + 120, cx + hx + 160 + tw, cy - hy + 120 + tag_h)),
            ((cx - hx - tw - 160, cy - hy + 120), (cx - hx - tw - 160, cy - hy + 120, cx - hx - 160, cy - hy + 120 + tag_h)),
            ((cx + hx + 160, cy + hy - tag_h - 120), (cx + hx + 160, cy + hy - tag_h - 120, cx + hx + 160 + tw, cy + hy - 120)),
        ]
        (px, py), _ = pm.pick_best(cands, register_pad=45.0)
        add_text(msp, iso_id, (px, py), tag_h, "FND_TEXT")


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
):
    """
    Authentic 22G101-1 / TSSD beam annotations (calibrated to real Shandong design-institute DWG):
    Pass 1: In-situ span rebar & hangers (collision-checked via PlacementManager)
    Pass 2: KZ1 outer-corner column labels (automatically dodge in-situ beam rebar!)
    Pass 3: Full 22G101 centralized blocks:
            - Horizontal beams: vertical stem from beam edge, 0-deg text +70mm right, pitch 1.28*h
            - Vertical beams: horizontal stem from beam edge, 90-deg head-left text +70mm above,
              leftmost character flush inside stem tip (x_col = x_left + h + idx*pitch)
    Pass 4: Duplicate beam tags with short perpendicular leader stems (matching TSSD template!)
    """
    # --- PASS 1: In-situ beam annotations (22G101-1 §4.2.4 span overrides, cantilevers, add_stirrups & hangers) ---
    insitu_h = 1.95 * scale
    insitu_gap = 2.45 * scale
    for bm, x0, y0, x1, y1, b_mm, orient in beam_geoms_meta:
        for sp in (bm.get("spans") or bm.get("in_situ_spans") or []):
            # Assemble stacked mid-span in-situ lines (bottom rebar + section/stirrup/waist/elev overrides per 22G101-1!)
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
                sp_h = (1.50 * scale) if sp_len < 2200.0 else insitu_h
                sp_gap = (1.95 * scale) if sp_len < 2200.0 else insitu_gap
                if sp.get("cantilever_top") or sp.get("mid_top"):
                    t = fmt_rebar(sp.get("cantilever_top") or sp.get("mid_top"))
                    tw = visual_char_units(t) * sp_h
                    cands = [
                        ((sm, y0 + b_mm / 2 + 110), (sm - tw / 2, y0 + b_mm / 2 + 110, sm + tw / 2, y0 + b_mm / 2 + 110 + sp_h)),
                        ((sm - 140, y0 + b_mm / 2 + 310), (sm - 140 - tw / 2, y0 + b_mm / 2 + 310, sm - 140 + tw / 2, y0 + b_mm / 2 + 310 + sp_h)),
                        ((sm - 220, y0 + b_mm / 2 + 110), (sm - 220 - tw / 2, y0 + b_mm / 2 + 110, sm - 220 + tw / 2, y0 + b_mm / 2 + 110 + sp_h)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=40.0)
                    add_text(msp, t, (px, py), sp_h, "BEAM_TEXT", align=TextEntityAlignment.BOTTOM_CENTER)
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
                    add_text(msp, t, (px, py), insitu_h, "BEAM_TEXT")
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
                    add_text(msp, t, (px, py), insitu_h, "BEAM_TEXT", align=TextEntityAlignment.RIGHT)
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
                        add_text(msp, ln, (px, py - idx_m * sp_gap), sp_h, "BEAM_TEXT", align=TextEntityAlignment.TOP_CENTER)
            else:
                sa = oy + y_map[str(sp["from_axis"])] + float(sp.get("from_offset_mm", 0.0))
                sb = oy + y_map[str(sp["to_axis"])] + float(sp.get("to_offset_mm", 0.0))
                sm = 0.5 * (sa + sb)
                sp_len = abs(sb - sa)
                sp_h = (1.50 * scale) if sp_len < 2200.0 else insitu_h
                sp_gap = (1.95 * scale) if sp_len < 2200.0 else insitu_gap
                if sp.get("cantilever_top") or sp.get("mid_top"):
                    t = fmt_rebar(sp.get("cantilever_top") or sp.get("mid_top"))
                    tw = visual_char_units(t) * sp_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sm), (x0 - b_mm / 2 - 110 - sp_h, sm - tw / 2, x0 - b_mm / 2 - 110, sm + tw / 2)),
                        ((x0 - b_mm / 2 - 310, sm - 120), (x0 - b_mm / 2 - 310 - sp_h, sm - 120 - tw / 2, x0 - b_mm / 2 - 310, sm - 120 + tw / 2)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=40.0)
                    add_text(msp, t, (px, py), sp_h, "BEAM_TEXT", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)
                if sp.get("left_support_top"):
                    t = fmt_rebar(sp["left_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sa + 520), (x0 - b_mm / 2 - 110 - insitu_h, sa + 520, x0 - b_mm / 2 - 110, sa + 520 + tw)),
                        ((x0 - b_mm / 2 - 110, sa + 820), (x0 - b_mm / 2 - 110 - insitu_h, sa + 820, x0 - b_mm / 2 - 110, sa + 820 + tw)),
                        ((x0 - b_mm / 2 - 370, sa + 520), (x0 - b_mm / 2 - 370 - insitu_h, sa + 520, x0 - b_mm / 2 - 370, sa + 520 + tw)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_TEXT", rotation=90)
                if sp.get("right_support_top"):
                    t = fmt_rebar(sp["right_support_top"])
                    tw = visual_char_units(t) * insitu_h
                    cands = [
                        ((x0 - b_mm / 2 - 110, sb - 520), (x0 - b_mm / 2 - 110 - insitu_h, sb - 520 - tw, x0 - b_mm / 2 - 110, sb - 520)),
                        ((x0 - b_mm / 2 - 110, sb - 820), (x0 - b_mm / 2 - 110 - insitu_h, sb - 820 - tw, x0 - b_mm / 2 - 110, sb - 820)),
                        ((x0 - b_mm / 2 - 370, sb - 520), (x0 - b_mm / 2 - 370 - insitu_h, sb - 520 - tw, x0 - b_mm / 2 - 370, sb - 520)),
                    ]
                    (px, py), _ = pm.pick_best(cands, register_pad=55.0)
                    add_text(msp, t, (px, py), insitu_h, "BEAM_TEXT", align=TextEntityAlignment.RIGHT, rotation=90)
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
                        add_text(msp, ln, (px + idx_m * sp_gap, py), sp_h, "BEAM_TEXT", align=TextEntityAlignment.TOP_CENTER, rotation=90)

        # Primary-Secondary Beam Intersection Additional Stirrups (TSSD iconic 3+3 red ticks on BEAM_ADD!)
        for ast in bm.get("add_stirrups", []):
            sec_b = float(ast.get("sec_b_mm", 240.0))
            n_side = int(ast.get("count_each_side", 3))
            step_mm = float(ast.get("spacing_mm", 55.0))
            tick_half = b_mm * 0.5 + 45.0
            if orient == "horizontal":
                cx_s = ox + (x_map[str(ast["x_axis"])] + float(ast.get("dx_mm", 0.0)) if "x_axis" in ast else float(ast["at_mm"]))
                for sgn in (-1.0, 1.0):
                    for k in range(n_side):
                        tx_k = cx_s + sgn * (sec_b * 0.5 + 50.0 + k * step_mm)
                        msp.add_line((tx_k, y0 - tick_half), (tx_k, y0 + tick_half), dxfattribs={"layer": "BEAM_ADD"})
            else:
                cy_s = oy + (y_map[str(ast["y_axis"])] + float(ast.get("dy_mm", 0.0)) if "y_axis" in ast else float(ast["at_mm"]))
                for sgn in (-1.0, 1.0):
                    for k in range(n_side):
                        ty_k = cy_s + sgn * (sec_b * 0.5 + 50.0 + k * step_mm)
                        msp.add_line((x0 - tick_half, ty_k), (x0 + tick_half, ty_k), dxfattribs={"layer": "BEAM_ADD"})

        # Hanger bars (吊筋) with smart collision-avoiding spec text placement
        hg_h = 1.75 * scale
        for hg in bm.get("hangers", []):
            hx = ox + float(hg["x_mm"])
            hy = oy + float(hg["y_mm"])
            pts_h = [(hx - 300, hy + 150), (hx - 150, hy - 150), (hx + 150, hy - 150), (hx + 300, hy + 150)]
            msp.add_lwpolyline(pts_h, dxfattribs={"layer": "BEAM_ADD"})
            txt = fmt_rebar(hg["spec"])
            tw = visual_char_units(txt) * hg_h
            cands = [
                ((hx + 180, hy + 190), (hx + 180, hy + 190, hx + 180 + tw, hy + 190 + hg_h)),
                ((hx + 180, hy - 190 - hg_h), (hx + 180, hy - 190 - hg_h, hx + 180 + tw, hy - 190)),
                ((hx - 180 - tw, hy + 190), (hx - 180 - tw, hy + 190, hx - 180, hy + 190 + hg_h)),
                ((hx - 180 - tw, hy - 190 - hg_h), (hx - 180 - tw, hy - 190 - hg_h, hx - 180, hy - 190)),
                ((hx + 180, hy + 430), (hx + 180, hy + 430, hx + 180 + tw, hy + 430 + hg_h)),
            ]
            (tx, ty), _ = pm.pick_best(cands, register_pad=35.0)
            add_text(msp, txt, (tx, ty), hg_h, "BEAM_ADD")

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

    # --- PASS 3: Full 22G101-1 / TSSD Centralized Annotation Blocks ---
    txt_h = 2.25 * scale
    line_gap = 2.95 * scale  # 1.31 * h (matches TSSD 375/300 = 1.25 tight professional pitch!)
    stem_text_gap = 75.0     # Matches ref_template.dxf +61mm tight alignment!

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
                        ay_edge = y0 + sgn * (b_mm / 2.0)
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
            msp.add_line((ax, ay_edge), (ax, stem_end), dxfattribs={"layer": "BEAM_TEXT"})
            for idx, ln in enumerate(lines):
                y_ln = y_top - txt_h - idx * line_gap
                add_text(msp, ln, (ax + stem_text_gap, y_ln), txt_h, "BEAM_TEXT")
        else:
            # Exact TSSD vertical beam rule (verified on ref_template.dxf Leader#00..#06):
            # Horizontal leader stem from beam edge; 90-deg head-left text +75mm ABOVE stem;
            # Character body of line idx spans [x_left + idx*line_gap, x_left + idx*line_gap + txt_h],
            # so insert.x = x_left + txt_h + idx*line_gap! Stem tip aligns FLUSH with outer edge!
            for sgn in side_order:
                for tf in (t_pref, 0.35, 0.65, 0.22, 0.78, 0.50):
                    for l_ext in (lead_pref, lead_pref + 550, lead_pref + 1150, lead_pref + 1900):
                        ax_edge = x0 + sgn * (b_mm / 2.0)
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
            msp.add_line((ax_edge, ay), (stem_end, ay), dxfattribs={"layer": "BEAM_TEXT"})
            for idx, ln in enumerate(lines):
                x_col = x_left + txt_h + idx * line_gap
                add_text(msp, ln, (x_col, ay + stem_text_gap), txt_h, "BEAM_TEXT", rotation=90)

    # --- PASS 4: Duplicate beam tags (with short TSSD perpendicular leader stems!) ---
    dup_h = 2.1 * scale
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
            msp.add_line((ax, ay_edge), (ax, y_top if sgn > 0 else y_bot), dxfattribs={"layer": "BEAM_TEXT"})
            add_text(msp, lbl, (ax + 70, y_bot), dup_h, "BEAM_TEXT")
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
            msp.add_line((ax_edge, ay), (x_left if sgn < 0 else x_right, ay), dxfattribs={"layer": "BEAM_TEXT"})
            add_text(msp, lbl, (x_left + dup_h, ay + 70), dup_h, "BEAM_TEXT", rotation=90)


def draw_separate_beam_subplans(msp, floor: dict, x_map: dict[str, float], y_map: dict[str, float], ox: float, oy: float, scale: float):
    sub_beams = [b for b in floor.get("beams", []) if b.get("separate_subplan")]
    if not sub_beams:
        return
    base_x = ox + x_map.get("24", 65000.0)
    base_y = oy + y_map.get("B", 6000.0) - 800.0

    for idx, bm in enumerate(sub_beams):
        sy = base_y - idx * 4800.0
        span_axes = bm.get("subplan_axes", ["15", "17", "20", "22"])
        x0_orig = x_map[span_axes[0]]
        xs = [base_x + (x_map[a] - x0_orig) for a in span_axes]
        cent = bm["centralized"]
        b_mm = float(cent["b_mm"])

        add_text(msp, bm.get("subplan_title", f"{bm['id']} 独立标高子平面"), (xs[0], sy + 2000), 3.0 * scale, "PUB_TEXT", style="TSSD_TITLE")
        msp.add_lwpolyline([(xs[0] - 900, sy - 1700), (xs[-1] + 900, sy - 1700), (xs[-1] + 900, sy + 2600), (xs[0] - 900, sy + 2600)], close=True, dxfattribs={"layer": "SLAB_EDGE", "linetype": "DASHED"})

        col_polys = []
        for ax, cx in zip(span_axes, xs):
            col_polys.append(sbox(cx - 250, sy - 250, cx + 250, sy + 250))
            msp.add_line((cx, sy - 900), (cx, sy + 900), dxfattribs={"layer": "DOTE"})
            msp.add_circle((cx, sy - 1250), radius=3.2 * scale, dxfattribs={"layer": "AXIS_TEXT"})
            add_text(msp, ax, (cx, sy - 1250), 2.6 * scale, "AXIS_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)

        col_u = unary_union(col_polys)
        bm_poly = make_strip_polygon((xs[0], sy), (xs[-1], sy), width=b_mm)
        draw_shapely_geometry(msp, col_u, layer="COLU", hatch_solid=True)
        for side_y in (sy - b_mm * 0.5, sy + b_mm * 0.5):
            rem_s = LineString([(xs[0], side_y), (xs[-1], side_y)]).difference(col_u)
            for g in (list(rem_s.geoms) if hasattr(rem_s, "geoms") else [rem_s]):
                if g.geom_type == "LineString" and g.length > 5.0:
                    c = list(g.coords)
                    msp.add_line(c[0], c[-1], dxfattribs={"layer": "BEAM"})

        lines = [
            f"{bm['id']}{bm.get('span_count_tag', '')} {int(b_mm)}x{int(cent['h_mm'])}",
            fmt_stirrup(cent.get("stirrup")),
            fmt_rebar(cent.get("top_continuous")),
            f"({float(cent.get('elevation_offset_m', 0)):+.3f}) [顶标高{bm.get('abs_elevation_m', 4.200):.3f}m]",
        ]
        lx = 0.5 * (xs[1] + xs[2])
        txt_h = 2.2 * scale
        line_gap = 2.9 * scale
        y_bot = sy + b_mm / 2 + 350
        y_top = y_bot + (len(lines) - 1) * line_gap + txt_h
        msp.add_line((lx, sy + b_mm / 2), (lx, y_top), dxfattribs={"layer": "BEAM_TEXT"})
        for li, ln in enumerate(lines):
            add_text(msp, ln, (lx + 75, y_top - txt_h - li * line_gap), txt_h, "BEAM_TEXT")

        for si, sp in enumerate(bm.get("spans", [])):
            sa, sb = xs[si], xs[si + 1]
            if sp.get("left_support_top"):
                add_text(msp, fmt_rebar(sp["left_support_top"]), (sa + 350, sy + b_mm / 2 + 100), 1.95 * scale, "BEAM_TEXT")
            if sp.get("right_support_top"):
                add_text(msp, fmt_rebar(sp["right_support_top"]), (sb - 350, sy + b_mm / 2 + 100), 1.95 * scale, "BEAM_TEXT", align=TextEntityAlignment.RIGHT)
            if sp.get("mid_bottom"):
                add_text(msp, fmt_rebar(sp["mid_bottom"]), (0.5 * (sa + sb), sy - b_mm / 2 - 100), 1.95 * scale, "BEAM_TEXT", align=TextEntityAlignment.TOP_CENTER)


def _text_aabb(pos: tuple[float, float], text: str, h: float, align: TextEntityAlignment, rotation: float = 0.0) -> tuple[float, float, float, float]:
    """Compute exact 2D AABB for 0-deg or 90-deg TSSD TEXT entity matching add_text() geometry."""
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
    if abs(rotation - 90.0) < 1e-3:
        # Local x -> +Y, local y -> -X
        ins_x = px - ly
        ins_y = py + lx
        return (ins_x - h, ins_y, ins_x, ins_y + tw)
    ins_x = px + lx
    ins_y = py + ly
    return (ins_x, ins_y, ins_x + tw, ins_y + h)


def _add_bar_geom_to_pm(pm: PlacementManager, orient: str, coord: float, p1: float, p2: float, hook_len: float, is_bottom: bool = False):
    """Register exact bar body + separate end hooks in PlacementManager (zero phantom solid box under bar!)."""
    half_w = 34.0
    if orient == "H":
        pm.add_geom_box(p1, coord - half_w, p2, coord + half_w)
        if is_bottom:
            pm.add_geom_box(p1, coord, p1 + hook_len, coord + hook_len)
            pm.add_geom_box(p2 - hook_len, coord, p2, coord + hook_len)
        else:
            pm.add_geom_box(p1 - 28.0, coord - hook_len, p1 + 28.0, coord)
            pm.add_geom_box(p2 - 28.0, coord - hook_len, p2 + 28.0, coord)
    else:
        pm.add_geom_box(coord - half_w, p1, coord + half_w, p2)
        if is_bottom:
            pm.add_geom_box(coord - hook_len, p1, coord, p1 + hook_len)
            pm.add_geom_box(coord - hook_len, p2 - hook_len, coord, p2)
        else:
            pm.add_geom_box(coord, p1 - 28.0, coord + hook_len, p1 + 28.0)
            pm.add_geom_box(coord, p2 - 28.0, coord + hook_len, p2 + 28.0)


def draw_slabs_layer(msp, floor: dict, x_map: dict[str, float], y_map: dict[str, float], ox: float, oy: float, scale: float, pm: PlacementManager, support_union=None):
    """
    Exact TSSD / 22G101 slab reinforcement with full rebar-to-rebar & 2D AABB text collision avoidance:
    - const_width = 50.0mm bold LWPOLYLINE for ALL bottom & negative bars
    - Rebar-to-rebar avoidance: negative bars default to staggered 0.65 track with active parallel/orthogonal
      avoidance; bottom bars actively dodge all entering negative-bar tracks and tips (~0.35 track)
    - Strict 2D AABB text avoidance via spatial-hashed PlacementManager for EVERY spec, length, and h=xxx label
    - Optional floor['default_bottom_rebar'] support for uniform-default note suppression when configured
    """
    pl_w = 0.50 * scale  # Exact 50.0 mm TSSD standard from reference DWG!
    hook_45 = 150.0 / math.sqrt(2.0)  # Exact 150mm 45-deg hook (106.1 x 106.1)!
    neg_hook_std = 150.0              # Exact 150mm 90-deg hook!
    def_bot_fmt = fmt_rebar(floor.get("default_bottom_rebar")) if floor.get("default_bottom_rebar") else ""

    # Pass 0: Resolve all slab geometries, render openings / stairs / precast YKB, collect cast-in-place panels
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

        if sl.get("kind", "cast_in_place") == "opening":
            msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "SLAB_EDGE"})
            if sl.get("opening_style") == "stair" or max(w_pan, h_pan) >= 3500.0:
                msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "SLAB_EDGE"})
                if sl.get("label"):
                    lbl_pos = (cx, y0 + 0.62 * h_pan)
                    add_text(msp, sl["label"], lbl_pos, 2.0 * scale, "SLAB_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
                    pm.add_text_box(*_text_aabb(lbl_pos, sl["label"], 2.0 * scale, TextEntityAlignment.MIDDLE_CENTER), pad=40.0)
            else:
                msp.add_line((x0, y0), (x1, y1), dxfattribs={"layer": "SLAB_EDGE"})
                msp.add_line((x0, y1), (x1, y0), dxfattribs={"layer": "SLAB_EDGE"})
                if sl.get("label"):
                    lbl_h = 2.1 * scale if min(w_pan, h_pan) >= 2200 else 1.45 * scale
                    add_text(msp, sl["label"], (cx, cy), lbl_h, "SLAB_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
                    pm.add_text_box(*_text_aabb((cx, cy), sl["label"], lbl_h, TextEntityAlignment.MIDDLE_CENTER), pad=35.0)
            continue

        if sl.get("kind") == "stair_flight":
            msp.add_lwpolyline([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], close=True, dxfattribs={"layer": "SLAB_EDGE"})
            tread_mm = float(sl.get("tread_mm", 280.0))
            run_dir = str(sl.get("run_dir", "x"))
            ls_mm = float(sl.get("landing_start_mm", 0.0))
            le_mm = float(sl.get("landing_end_mm", 0.0))
            if run_dir == "x":
                tx_s, tx_e = x0 + ls_mm, x1 - le_mm
                n_tr = max(1, int(round((tx_e - tx_s) / max(tread_mm, 50.0))))
                for kt in range(1, n_tr):
                    tx_k = tx_s + kt * (tx_e - tx_s) / n_tr
                    msp.add_line((tx_k, y0), (tx_k, y1), dxfattribs={"layer": "SLAB_EDGE"})
                if le_mm > 50.0:
                    msp.add_line((tx_e, y0), (tx_e, y1), dxfattribs={"layer": "SLAB_EDGE"})
                if ls_mm > 50.0:
                    msp.add_line((tx_s, y0), (tx_s, y1), dxfattribs={"layer": "SLAB_EDGE"})
                ay_m = cy
                ax_a, ax_b = x0 + 180.0, x1 - 180.0
                if sl.get("reverse_arrow"):
                    ax_a, ax_b = ax_b, ax_a
                msp.add_line((ax_a, ay_m), (ax_b, ay_m), dxfattribs={"layer": "SLAB_TEXT"})
                sgn = 1.0 if ax_b >= ax_a else -1.0
                msp.add_lwpolyline([(ax_b - sgn * 160.0, ay_m + 85.0), (ax_b, ay_m), (ax_b - sgn * 160.0, ay_m - 85.0)], dxfattribs={"layer": "SLAB_TEXT"})
            else:
                ty_s, ty_e = y0 + ls_mm, y1 - le_mm
                n_tr = max(1, int(round((ty_e - ty_s) / max(tread_mm, 50.0))))
                for kt in range(1, n_tr):
                    ty_k = ty_s + kt * (ty_e - ty_s) / n_tr
                    msp.add_line((x0, ty_k), (x1, ty_k), dxfattribs={"layer": "SLAB_EDGE"})
                ax_m = cx
                ay_a, ay_b = y0 + 180.0, y1 - 180.0
                if sl.get("reverse_arrow"):
                    ay_a, ay_b = ay_b, ay_a
                msp.add_line((ax_m, ay_a), (ax_m, ay_b), dxfattribs={"layer": "SLAB_TEXT"})
                sgn = 1.0 if ay_b >= ay_a else -1.0
                msp.add_lwpolyline([(ax_m - 85.0, ay_b - sgn * 160.0), (ax_m, ay_b), (ax_m + 85.0, ay_b - sgn * 160.0)], dxfattribs={"layer": "SLAB_TEXT"})
            if sl.get("label"):
                st_h = 1.65 * scale
                lbl_pos = (cx, y0 + 0.25 * h_pan) if sl.get("label_inside", True) else (cx, y1 + 160.0)
                add_text(msp, sl["label"], lbl_pos, st_h, "SLAB_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)
                pm.add_text_box(*_text_aabb(lbl_pos, sl["label"], st_h, TextEntityAlignment.MIDDLE_CENTER), pad=35.0)
            pm.add_geom_box(x0, y0, x1, y1 + 120.0)
            continue

        if sl.get("kind") == "precast_ykb":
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
            ykb_h = 2.15 * scale if min(w_pan, h_pan) >= 2600 else (1.35 * scale if min(w_pan, h_pan) < 2000 else 1.70 * scale)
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
        for fe in sl.get("free_edges", []):
            fe_ext0 = float(sl.get("free_edge_ext0_mm", 0.0))
            fe_ext1 = float(sl.get("free_edge_ext1_mm", 0.0))
            if fe == "top":
                msp.add_line((x0 - fe_ext0, y1), (x1 + fe_ext1, y1), dxfattribs={"layer": "SLAB_EDGE"})
            elif fe == "bottom":
                msp.add_line((x0 - fe_ext0, y0), (x1 + fe_ext1, y0), dxfattribs={"layer": "SLAB_EDGE"})
            elif fe == "left":
                msp.add_line((x0, y0 - fe_ext0), (x0, y1 + fe_ext1), dxfattribs={"layer": "SLAB_EDGE"})
            elif fe == "right":
                msp.add_line((x1, y0 - fe_ext0), (x1, y1 + fe_ext1), dxfattribs={"layer": "SLAB_EDGE"})
        is_drop_or_wet = (elev_off is not None and abs(float(elev_off)) > 1e-4) or bool(sl.get("hatch_wet", False))
        if is_drop_or_wet:
            drop_pts = [(x0 + 160, y0 + 160), (x1 - 160, y0 + 160), (x1 - 160, y1 - 160), (x0 + 160, y1 - 160)]
            if elev_off is not None and abs(float(elev_off)) > 1e-4:
                msp.add_lwpolyline(drop_pts, close=True, dxfattribs={"layer": "SLAB_EDGE", "linetype": "DASHED"})
            if ((elev_off is not None and float(elev_off) < -1e-4) or bool(sl.get("hatch_wet", False))) and sl.get("hatch_dropped", True) and (x1 - x0) > 400 and (y1 - y0) > 400:
                ht = msp.add_hatch(dxfattribs={"layer": "SLAB_HATCH"})
                ht.set_pattern_fill("DOTS", scale=280.0)
                ht.paths.add_polyline_path(drop_pts, is_closed=True)

        min_dim = min(w_pan, h_pan)
        neg_hook = 120.0 if min_dim < 3000.0 else neg_hook_std
        density_tier = 2 if min_dim < 2200.0 else (1 if min_dim <= 4400.0 else 0)
        for nb in sl.get("negative_bars", []):
            edge = nb["edge"]
            spec = fmt_rebar(nb["spec"])
            sup_type = nb.get("support_type", "interior")
            l_mm = float(nb.get("left_mm", nb.get("len_mm", 900.0)))
            r_mm = float(nb.get("right_mm", nb.get("len_mm", 900.0)))
            bm_off = float(nb.get("beam_offset_mm", 0.0))
            has_explicit = ("pos_mm" in nb)

            if edge in {"left", "right"}:
                ex = (x0 if edge == "left" else x1) + bm_off
                nom_ny = (y0 + float(nb["pos_mm"])) if has_explicit else (y0 + h_pan * float(nb.get("pos_frac", 0.65)))
                if sup_type == "exterior":
                    inward_len = r_mm if (edge == "left" and r_mm > 0) else (l_mm if (edge == "right" and l_mm > 0) else max(l_mm, r_mm))
                    p_l = ex if edge == "left" else ex - inward_len
                    p_r = ex + inward_len if edge == "left" else ex
                    ny = _pick_neg_track("H", nom_ny, y0, y1, p_l, p_r, has_explicit)
                    msp.add_lwpolyline([(p_l, ny - neg_hook), (p_l, ny), (p_r, ny), (p_r, ny - neg_hook)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "H", ny, p_l, p_r, neg_hook, is_bottom=False)
                    placed_neg_h.append((ny, p_l, p_r))
                    neg_label_jobs.append(("H_EXT", ex, ny, p_l, p_r, inward_len, 0.0, spec, nb.get("orig_tag"), density_tier))
                else:
                    p_l, p_r = ex - l_mm, ex + r_mm
                    ny = _pick_neg_track("H", nom_ny, y0, y1, p_l, p_r, has_explicit)
                    msp.add_lwpolyline([(p_l, ny - neg_hook), (p_l, ny), (p_r, ny), (p_r, ny - neg_hook)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "H", ny, p_l, p_r, neg_hook, is_bottom=False)
                    placed_neg_h.append((ny, p_l, p_r))
                    neg_label_jobs.append(("H_INT", ex, ny, p_l, p_r, l_mm, r_mm, spec, nb.get("orig_tag"), density_tier))
            else:
                ey = (y1 if edge == "top" else y0) + bm_off
                nom_nx = (x0 + float(nb["pos_mm"])) if has_explicit else (x0 + w_pan * float(nb.get("pos_frac", 0.65)))
                if sup_type == "exterior":
                    inward_len = l_mm if (edge == "top" and l_mm > 0) else (r_mm if (edge == "bottom" and r_mm > 0) else max(l_mm, r_mm))
                    p_b = ey - inward_len if edge == "top" else ey
                    p_t = ey if edge == "top" else ey + inward_len
                    nx = _pick_neg_track("V", nom_nx, x0, x1, p_b, p_t, has_explicit)
                    msp.add_lwpolyline([(nx + neg_hook, p_b), (nx, p_b), (nx, p_t), (nx + neg_hook, p_t)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "V", nx, p_b, p_t, neg_hook, is_bottom=False)
                    placed_neg_v.append((nx, p_b, p_t))
                    neg_label_jobs.append(("V_EXT", nx, ey, p_b, p_t, inward_len, 0.0, spec, nb.get("orig_tag"), density_tier))
                else:
                    p_b, p_t = ey - l_mm, ey + r_mm
                    nx = _pick_neg_track("V", nom_nx, x0, x1, p_b, p_t, has_explicit)
                    msp.add_lwpolyline([(nx + neg_hook, p_b), (nx, p_b), (nx, p_t), (nx + neg_hook, p_t)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
                    _add_bar_geom_to_pm(pm, "V", nx, p_b, p_t, neg_hook, is_bottom=False)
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

        tx_spec = fmt_rebar(sl.get("top_x")) or (bx if sl.get("double_layer") else "")
        ty_spec = fmt_rebar(sl.get("top_y")) or (by if sl.get("double_layer") else "")
        if tx_spec:
            ty_line = bar_y + (260.0 if (bar_y < y0 + 0.65 * h_pan) else -260.0)
            msp.add_lwpolyline([(x0, ty_line - neg_hook_std), (x0, ty_line), (x1, ty_line), (x1, ty_line - neg_hook_std)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "H", ty_line, x0, x1, neg_hook_std, is_bottom=False)
        if ty_spec:
            tx_line = bar_x + (-260.0 if (bar_x > x0 + 0.35 * w_pan) else 260.0)
            msp.add_lwpolyline([(tx_line + neg_hook_std, y0), (tx_line, y0), (tx_line, y1), (tx_line + neg_hook_std, y1)], dxfattribs={"layer": "SLAB_REIN_TOP", "const_width": pl_w})
            _add_bar_geom_to_pm(pm, "V", tx_line, y0, y1, neg_hook_std, is_bottom=False)

        bx_lbl, by_lbl = bx, by
        if sl.get("double_layer") and bx_lbl and not sl.get("top_x"):
            bx_lbl = f"双层双向 {bx_lbl}" if bx_lbl == by_lbl else f"B&T:{bx_lbl}"
            if by_lbl and by_lbl != fmt_rebar(sl.get("bottom_x")):
                by_lbl = f"B&T:{by_lbl}"
            elif bx_lbl.startswith("双层双向 "):
                by_lbl = ""
        elif def_bot_fmt:
            if bx_lbl == def_bot_fmt:
                bx_lbl = ""
            if by_lbl == def_bot_fmt:
                by_lbl = ""

        slab_label_jobs.append((sl, x0, y0, x1, y1, w_pan, h_pan, bar_x, bar_y, bx_lbl, by_lbl, elev_off))

    # Helper: smart collision-checked placement for EVERY slab text (never blind add_text!)
    def _place_smart(text: str, raw_cands: list[tuple[float, float, TextEntityAlignment, float]], rotation: float = 0.0, pad: float = 20.0):
        """raw_cands: list of (px, py, align, height). Automatically picks 0-overlap candidate & registers in pm."""
        cands = [((px, py, aln, ch), _text_aabb((px, py), text, ch, aln, rotation)) for px, py, aln, ch in raw_cands]
        (px, py, aln, ch), box, _ = pm.pick_best_with_score(cands, register_pad=pad, register=True)
        add_text(msp, text, (px, py), ch, "SLAB_TEXT", align=aln, rotation=rotation)
        return px, py, aln, ch, box

    # Pass 2A: Place ALL Cross-slab continuous top bar labels via PlacementManager
    for orient_c, a0, a1, coord, ext1, ext2, spec in cross_label_jobs:
        if orient_c == "H":
            ch = 1.75 * scale
            lh = 1.55 * scale
            mx = 0.5 * (a0 + a1)
            _place_smart(spec, [
                (mx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (mx, coord - 85.0, TextEntityAlignment.TOP_CENTER, ch),
                (mx + 300.0, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (mx - 300.0, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, ch),
            ], rotation=0.0, pad=22.0)
            if ext1 > 10.0:
                lx = a0 - 0.5 * (150.0 + ext1)
                _place_smart(f"{int(ext1)}", [
                    (lx, coord - 85.0, TextEntityAlignment.TOP_CENTER, lh),
                    (lx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], rotation=0.0, pad=18.0)
            if ext2 > 10.0:
                rx = a1 + 0.5 * (150.0 + ext2)
                _place_smart(f"{int(ext2)}", [
                    (rx, coord - 85.0, TextEntityAlignment.TOP_CENTER, lh),
                    (rx, coord + 85.0, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], rotation=0.0, pad=18.0)
        else:
            ch = 1.75 * scale
            lh = 1.55 * scale
            my = 0.5 * (a0 + a1)
            _place_smart(spec, [
                (coord - 85.0, my, TextEntityAlignment.BOTTOM_CENTER, ch),
                (coord + 85.0, my, TextEntityAlignment.TOP_CENTER, ch),
                (coord - 85.0, my + 300.0, TextEntityAlignment.BOTTOM_CENTER, ch),
                (coord - 85.0, my - 300.0, TextEntityAlignment.BOTTOM_CENTER, ch),
            ], rotation=90.0, pad=22.0)
            if ext1 > 10.0:
                ly = a0 - 0.5 * (150.0 + ext1)
                _place_smart(f"{int(ext1)}", [
                    (coord + 85.0, ly, TextEntityAlignment.TOP_CENTER, lh),
                    (coord - 85.0, ly, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], rotation=90.0, pad=18.0)
            if ext2 > 10.0:
                ry = a1 + 0.5 * (150.0 + ext2)
                _place_smart(f"{int(ext2)}", [
                    (coord + 85.0, ry, TextEntityAlignment.TOP_CENTER, lh),
                    (coord - 85.0, ry, TextEntityAlignment.BOTTOM_CENTER, lh),
                ], rotation=90.0, pad=18.0)

    # Pass 2B: Place ALL Negative-Bar SPEC labels first (consistent waffle-side preference + full fallback avoidance)
    neg_len_deferred: list[tuple] = []
    bar_clear = 76.0        # 76mm from bar centerline = 51mm crisp gap outside 50mm bold PL!
    sup_half = 150.0        # shift length numbers clear of support beam thickness
    sup_spec_clear = 215.0  # clear gap from support beam centerline so spec NEVER touches beam lines!

    for kind, ax, ay, p1, p2, len1, len2, spec, orig_tag, density_tier in neg_label_jobs:
        if density_tier >= 2:
            cur_spec_h, cur_len_h = 1.15 * scale, 1.02 * scale
        elif density_tier == 1:
            cur_spec_h, cur_len_h = 1.32 * scale, 1.16 * scale
        else:
            cur_spec_h, cur_len_h = 1.72 * scale, 1.50 * scale
        if min(len1, len2 if len2 > 0 else len1) < 420.0:
            cur_len_h = min(cur_len_h, 1.05 * scale)
        cmp_spec_h = cur_spec_h * 0.86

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
                # Consistent waffle rhythm: prefer RIGHT of support (unless left leg is much longer!)
                if len1 > len2 + 120.0:
                    order = [("L", xl_pos), ("R", xr_pos)]
                else:
                    order = [("R", xr_pos), ("L", xl_pos)]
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
            _, _, _, _, sbox_placed = _place_smart(spec, rcands, rotation=0.0, pad=20.0)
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
                # Consistent waffle rhythm: prefer ABOVE support (unless bottom leg is much longer!)
                if len1 > len2 + 120.0:
                    order = [("B", yb_pos), ("T", yt_pos)]
                else:
                    order = [("T", yt_pos), ("B", yb_pos)]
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
            _, _, _, _, sbox_placed = _place_smart(spec, rcands, rotation=90.0, pad=20.0)
            if orig_tag and floor.get("show_orig_tag_on_plan", False):
                add_text(msp, str(orig_tag), (sbox_placed[0] - 65.0, 0.5 * (sbox_placed[1] + sbox_placed[3])), 1.45 * scale, "CHECK_ORIG_TAG", align=TextEntityAlignment.BOTTOM_CENTER, rotation=90)
            neg_len_deferred.append((kind, ax, ay, p1, p2, len1, len2, cur_len_h))

    # Pass 2C: Place EVERY Negative-Bar LENGTH label via PlacementManager (zero overlaps!)
    for kind, ax, ay, p1, p2, len1, len2, cur_len_h in neg_len_deferred:
        cmp_len_h = cur_len_h * 0.86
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
                _place_smart(txt, lcands, rotation=0.0, pad=16.0)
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
                _place_smart(txt, lcands, rotation=90.0, pad=16.0)

    # Pass 3: Place Bottom-bar specs and Non-default Slab thickness / elevation tags via PlacementManager
    for sl, x0, y0, x1, y1, w_pan, h_pan, bar_x, bar_y, bx, by, elev_off in slab_label_jobs:
        min_dim = min(w_pan, h_pan)
        if min_dim < 2200.0:
            bar_txt_h = 1.15 * scale
        elif min_dim <= 4400.0:
            bar_txt_h = 1.32 * scale
        else:
            bar_txt_h = 1.72 * scale
        cmp_bar_h = bar_txt_h * 0.86

        if bx:
            # Build rich candidates across BOTH clear segments (wider segment first!) above & below bar_y
            segs = []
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
            _place_smart(bx, bcands, rotation=0.0, pad=18.0)

        if by:
            # Prefer wider vertical clear segment (above bar_y first!) and RIGHT of bar_x (away from left neg bars!)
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
            _place_smart(by, vcands, rotation=90.0, pad=18.0)

        # 22G101-1 §5.2: Omit redundant default slab thickness AND omit purely numeric original rebar-code panel tags on plan!
        def_th = floor.get("default_thickness_mm")
        head_lines = []
        raw_tag = str(sl.get("tag_name", "") or "").strip()
        is_numeric_orig_code = bool(re.fullmatch(r"\(?\d+[A-Za-z']?\)?", raw_tag))
        tag = "" if (is_numeric_orig_code and not floor.get("show_orig_tag_on_plan", False)) else raw_tag
        th = sl.get("thickness_mm")
        show_th = th is not None and (def_th is None or int(th) != int(def_th) or bool(tag))
        head = f"{tag} h={int(th)}" if (tag and show_th) else (f"h={int(th)}" if show_th else tag)
        if head:
            head_lines.append(head)
        if elev_off is not None and abs(float(elev_off)) > 1e-4:
            head_lines.append(f"({float(elev_off):+.3f})")
        if head_lines:
            lbl_h = 1.65 * scale if min_dim >= 3600 else (1.35 * scale if min_dim >= 2200 else 1.15 * scale)
            bw = max(visual_char_units(ln) for ln in head_lines) * lbl_h
            bh = len(head_lines) * lbl_h * 1.32
            cands = []
            for fx, fy in [(0.50, 0.54), (0.36, 0.72), (0.64, 0.54), (0.28, 0.24), (0.68, 0.24), (0.50, 0.78), (0.26, 0.54), (0.72, 0.76), (0.50, 0.22)]:
                tx = x0 + w_pan * fx
                ty = y0 + h_pan * fy
                cands.append(((tx, ty), (tx - bw / 2, ty - bh / 2, tx + bw / 2, ty + bh / 2)))
            (tx, ty), _ = pm.pick_best(cands, register_pad=28.0)
            for i, ln in enumerate(head_lines):
                y_ln = ty + (0.5 * (len(head_lines) - 1) - i) * lbl_h * 1.32
                add_text(msp, ln, (tx, y_ln), lbl_h, "SLAB_TEXT", align=TextEntityAlignment.MIDDLE_CENTER)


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
            code = rb.get("tssd_code") or REBAR_TSSD_MAP.get(rb.get("original_grade", ""), "%%130")
            grade = rb.get("original_grade", "UNKNOWN")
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
) -> tuple[float, float]:
    margin_l, margin_b, margin_t = 6500.0, 9500.0, 7500.0
    side_panel_w = 27500.0
    frame_x0 = ox - margin_l
    frame_y0 = oy - margin_b
    frame_w = plan_w + margin_l + 6500.0 + side_panel_w
    extra_table_h = 0.0
    if custom_tables:
        for tbl in custom_tables:
            extra_table_h += 1800.0 + len(tbl.get("rows", [])) * float(tbl.get("row_h", 820.0)) + 900.0
    elif include_tables:
        extra_table_h = 11500.0
    min_panel_h = 12000.0 + len(notes) * 1200.0 + extra_table_h + 10000.0
    frame_h = max(plan_h + margin_b + margin_t, min_panel_h, 48000.0)
    frame_x1 = frame_x0 + frame_w
    frame_y1 = frame_y0 + frame_h

    def wrap_cn(text: str, max_units: float = 34.0) -> list[str]:
        # Keep %%130 / %%131 / %%132 / %%133 TSSD rebar codes atomic when wrapping
        tokens = re.findall(r"%%\d{3}[0-9A-Za-z@/\-\.\(\)]*|.", text)
        out, cur, w = [], [], 0.0
        for tok in tokens:
            if tok.startswith("%%"):
                cw = 1.0 + max(0, len(tok) - 5) * 0.55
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
        return out

    msp.add_lwpolyline([(frame_x0, frame_y0), (frame_x1, frame_y0), (frame_x1, frame_y1), (frame_x0, frame_y1)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    msp.add_lwpolyline([(frame_x0 + 800, frame_y0 + 800), (frame_x1 - 800, frame_y0 + 800), (frame_x1 - 800, frame_y1 - 800), (frame_x0 + 800, frame_y1 - 800)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    panel_x0 = frame_x1 - side_panel_w - 800
    msp.add_line((panel_x0, frame_y0 + 800), (panel_x0, frame_y1 - 800), dxfattribs={"layer": "PUB_TBOX"})

    # Drawing title with authentic TSSD bold (80mm) + thin double underline
    title_x = ox + plan_w * 0.5
    title_y = oy - 6200.0
    add_text(msp, f"{sheet_title}  1:{int(scale)}", (title_x, title_y), 7.5 * scale, "PUB_TEXT", style="TSSD_TITLE", align=TextEntityAlignment.BOTTOM_CENTER)
    msp.add_lwpolyline([(title_x - 9000, title_y - 200), (title_x + 9000, title_y - 200)], dxfattribs={"layer": "PUB_TEXT", "const_width": 0.80 * scale})
    msp.add_line((title_x - 9000, title_y - 460), (title_x + 9000, title_y - 460), dxfattribs={"layer": "PUB_TEXT"})

    cur_y = frame_y1 - 2200.0
    box_x0, box_x1 = panel_x0 + 900, frame_x1 - 1600
    disc_lines = ir.get("project_meta", {}).get("rebar_disclaimer_lines") or _build_default_disclaimer_lines(ir)
    box_h = len(disc_lines) * 620 + 1200
    msp.add_lwpolyline([(box_x0, cur_y - box_h), (box_x1, cur_y - box_h), (box_x1, cur_y), (box_x0, cur_y)], close=True, dxfattribs={"layer": "CHECK_REVIEW"})
    for i, dl in enumerate(disc_lines):
        add_text(msp, dl, (box_x0 + 400, cur_y - 720 - i * 620), 3.0 * scale, "PUB_TEXT", color=1 if i == 0 else None)
    cur_y -= (box_h + 1400)

    add_text(msp, "图纸说明：", (box_x0, cur_y), 3.8 * scale, "PUB_TEXT", style="TSSD_TITLE")
    cur_y -= 720
    for n in notes:
        for wi, wln in enumerate(wrap_cn(n, max_units=34.0)):
            prefix = "" if wi == 0 else "   "
            add_text(msp, prefix + wln, (box_x0 + 200, cur_y), 2.8 * scale, "PUB_TEXT")
            cur_y -= 540
        cur_y -= 100

    if custom_tables:
        for tbl in custom_tables:
            cur_y -= 700
            add_text(msp, tbl.get("title", "构件配筋一览表"), (box_x0, cur_y), 3.3 * scale, "PUB_TEXT", style="TSSD_TITLE")
            cur_y -= 580
            rows = tbl.get("rows", [])
            col_ws = tbl.get("col_ws", [4400, 4200, 4600, 6200, 5200])
            row_h = float(tbl.get("row_h", 820.0))
            txt_sz = float(tbl.get("font_mm", 2.15)) * scale
            for ri, rdata in enumerate(rows):
                ry_top = cur_y - ri * row_h
                ry_bot = ry_top - row_h
                cx = box_x0
                for cell, cw in zip(rdata, col_ws):
                    msp.add_lwpolyline([(cx, ry_bot), (cx + cw, ry_bot), (cx + cw, ry_top), (cx, ry_top)], close=True, dxfattribs={"layer": "PUB_TEXT"})
                    add_text(msp, str(cell), (cx + 150, 0.5 * (ry_top + ry_bot)), txt_sz, "PUB_TEXT", align=TextEntityAlignment.MIDDLE_LEFT)
                    cx += cw
            cur_y -= len(rows) * row_h + 480
            if tbl.get("footnote"):
                for wln in wrap_cn(tbl["footnote"], max_units=36.0):
                    add_text(msp, wln, (box_x0, cur_y), 2.3 * scale, "PUB_TEXT")
                    cur_y -= 460
    elif include_tables:
        cur_y -= 800
        add_text(msp, "框架柱 KZ1 及 圈梁/构造柱配筋一览表（自结施1、结施2核实）", (box_x0, cur_y), 3.4 * scale, "PUB_TEXT", style="TSSD_TITLE")
        cur_y -= 620
        rows = [
            ("构件编号", "截面 b×h(mm)", "纵筋(原牌号)", "箍筋", "备注"),
            ("KZ1(12根)", "500×500", "12%%13120", "%%1308@100/200(4x4)", "柱顶5.670"),
            ("QL1(-0.06)", "370×240", "8%%13012*", "%%1308@200", "370墙基圈梁"),
            ("QL1(-0.06)", "240×240", "6%%13012*", "%%1308@200", "240墙基圈梁"),
            ("QL(板顶)", "240×240", "4%%13012*", "%%1306@200", "240墙圈梁"),
            ("QL(板顶)", "370×240", "6%%13012*", "%%1306@200", "370墙圈梁"),
            ("GZ(240墙)", "240×240", "4%%13014*", "%%1308@100/200", "拉结2%%1306@500"),
            ("GZ(240x370)", "240×370", "6%%13014*", "%%1308@100/200", "370外墙T交"),
            ("GZ(370墙)", "370×370", "8%%13014*", "%%1308@100/200", "370外墙转角"),
        ]
        col_ws = [4400, 4200, 4600, 6200, 5200]
        row_h = 850
        for ri, rdata in enumerate(rows):
            ry_top = cur_y - ri * row_h
            ry_bot = ry_top - row_h
            cx = box_x0
            for cell, cw in zip(rdata, col_ws):
                msp.add_lwpolyline([(cx, ry_bot), (cx + cw, ry_bot), (cx + cw, ry_top), (cx, ry_top)], close=True, dxfattribs={"layer": "PUB_TEXT"})
                add_text(msp, cell, (cx + 180, 0.5 * (ry_top + ry_bot)), 2.3 * scale, "PUB_TEXT", align=TextEntityAlignment.MIDDLE_LEFT)
                cx += cw
        cur_y -= len(rows) * row_h + 550
        for wln in wrap_cn("*注：原结施1大样中QL/GZ纵筋符号为HPB235(%%130)，加固复核建议现场实测核实。", max_units=36.0):
            add_text(msp, wln, (box_x0, cur_y), 2.4 * scale, "PUB_TEXT")
            cur_y -= 480

    tb_y0, tb_y1 = frame_y0 + 800, frame_y0 + 8200
    msp.add_lwpolyline([(panel_x0, tb_y0), (frame_x1 - 800, tb_y0), (frame_x1 - 800, tb_y1), (panel_x0, tb_y1)], close=True, dxfattribs={"layer": "PUB_TBOX"})
    meta = ir.get("project_meta", {})
    orig_meta_str = " / ".join(x for x in (meta.get("design_date", ""), meta.get("project_code", "")) if x)
    inst_str = meta.get("design_institute", "") or "未注明"
    tb_lines = [
        f"工程名称：{meta.get('project_name', '未命名工程')}",
        f"原设计院：{inst_str}" + (f"（{orig_meta_str}）" if orig_meta_str else ""),
        f"图    名：{sheet_title}（22G101 规范转绘）",
        f"图    号：{sheet_no}  比例：1:{int(scale)}",
    ]
    for i, tl in enumerate(tb_lines):
        add_text(msp, tl, (panel_x0 + 700, tb_y1 - 1400 - i * 1550), 3.1 * scale, "PUB_TEXT", style="TSSD_TITLE" if i == 2 else "TSSD_HZ")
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


def render_floor_sheet(doc: ezdxf.document.Drawing, ir: dict, floor: dict, mode: str, ox: float, oy: float, scale: float) -> tuple[float, float]:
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

    # Register axis dimension bands as geometry obstacles so beam/slab labels NEVER dip onto dimension lines!
    pm.add_geom_box(ox + min_x - 3500, oy + min_y - 3800, ox + max_x + 3500, oy + min_y - 750)
    pm.add_geom_box(ox + min_x - 3500, oy + max_y + north_ext + 750, ox + max_x + 3500, oy + max_y + north_ext + 3800)

    draw_grid_system(msp, grid, ox, oy, scale=scale, dim_style=f"TSSD_DIM_{int(scale)}")
    beam_meta, support_union = build_and_draw_structural_geometry(msp, floor, x_map, y_map, ox, oy, scale, pm, mode)

    custom_tables = None
    if mode == "foundation":
        draw_foundation_layer(msp, floor, x_map, y_map, ox, oy, scale, pm)
        draw_beam_annotations(msp, floor, beam_meta, x_map, y_map, ox, oy, scale, pm)
        notes = floor.get("foundation_sheet_notes", floor.get("beam_sheet_notes", []))
        title = floor.get("sheet_title", f"{floor['name']}平面布置图")
        sheet_no = floor.get("sheet_no", f"结施-{floor['floor_id']}")
        include_tables = False
        custom_tables = floor.get("custom_tables")
    elif mode == "slab":
        draw_slabs_layer(msp, floor, x_map, y_map, ox, oy, scale, pm, support_union=support_union)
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
        draw_beam_annotations(msp, floor, beam_meta, x_map, y_map, ox, oy, scale, pm)
        draw_separate_beam_subplans(msp, floor, x_map, y_map, ox, oy, scale)
        # Render exterior stair flight outlines lightly on beam sheet when flagged show_on_beam=True
        for sl in floor.get("slabs", []):
            if sl.get("kind") == "stair_flight" and sl.get("show_on_beam", False):
                bg = sl["boundary_grids"]
                sx0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
                sx1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
                sy0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
                sy1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
                if sx0 > sx1: sx0, sx1 = sx1, sx0
                if sy0 > sy1: sy0, sy1 = sy1, sy0
                msp.add_lwpolyline([(sx0, sy0), (sx1, sy0), (sx1, sy1), (sx0, sy1)], close=True, dxfattribs={"layer": "SLAB_EDGE", "linetype": "DASHED"})
                if sl.get("beam_label") or sl.get("label"):
                    add_text(msp, sl.get("beam_label", sl.get("label", "")), (0.5 * (sx0 + sx1), 0.5 * (sy0 + sy1)), 1.75 * scale, "SLAB_EDGE", align=TextEntityAlignment.MIDDLE_CENTER)
            elif sl.get("free_edges"):
                bg = sl["boundary_grids"]
                fx0 = ox + x_map[str(bg["x"][0])] + float(bg.get("dx0_mm", 0.0))
                fx1 = ox + x_map[str(bg["x"][1])] + float(bg.get("dx1_mm", 0.0))
                fy0 = oy + y_map[str(bg["y"][0])] + float(bg.get("dy0_mm", 0.0))
                fy1 = oy + y_map[str(bg["y"][1])] + float(bg.get("dy1_mm", 0.0))
                if fx0 > fx1: fx0, fx1 = fx1, fx0
                if fy0 > fy1: fy0, fy1 = fy1, fy0
                fe_ext0 = float(sl.get("free_edge_ext0_mm", 0.0))
                fe_ext1 = float(sl.get("free_edge_ext1_mm", 0.0))
                for fe in sl.get("free_edges", []):
                    if fe == "top":
                        msp.add_line((fx0 - fe_ext0, fy1), (fx1 + fe_ext1, fy1), dxfattribs={"layer": "SLAB_EDGE"})
                    elif fe == "bottom":
                        msp.add_line((fx0 - fe_ext0, fy0), (fx1 + fe_ext1, fy0), dxfattribs={"layer": "SLAB_EDGE"})
                    elif fe == "left":
                        msp.add_line((fx0, fy0 - fe_ext0), (fx0, fy1 + fe_ext1), dxfattribs={"layer": "SLAB_EDGE"})
                    elif fe == "right":
                        msp.add_line((fx1, fy0 - fe_ext0), (fx1, fy1 + fe_ext1), dxfattribs={"layer": "SLAB_EDGE"})
        notes = floor.get("beam_sheet_notes", [])
        title = f"{floor['name']}梁平法施工图"
        sheet_no = floor.get("beam_sheet_no", f"结施-{floor['floor_id']}-梁")
        include_tables = floor.get("include_default_kz_table", False)
        custom_tables = floor.get("beam_custom_tables")

    draw_review_and_diff_overlays(msp, ir, floor["floor_id"], x_map, y_map, ox, oy, scale=scale)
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
            ent.dxf.text = t.replace("%%130", "Φ").replace("%%131", "ΦⅡ").replace("%%132", "ΦⅢ")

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


def main() -> None:
    parser = argparse.ArgumentParser(description="Render structural IR JSON to TSSD/YJK compatible DXF (v3)")
    parser.add_argument("ir_json", help="Input validated IR JSON path")
    parser.add_argument("--out", required=True, help="Output combined DXF path")
    parser.add_argument("--scale", type=float, default=100.0)
    parser.add_argument("--split-sheets", action="store_true")
    parser.add_argument("--preview-dir", help="Optional directory to export offline self-check PNG previews")
    parser.add_argument("--preview-dpi", type=int, default=160, help="Preview PNG DPI (default 160)")
    args = parser.parse_args()

    ir = json.loads(Path(args.ir_json).read_text(encoding="utf-8"))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def _floor_sheet_modes(fl: dict) -> list[str]:
        explicit = fl.get("sheet_modes")
        if explicit:
            return [str(m) for m in explicit]
        return ["foundation"] if fl.get("floor_type") == "foundation" else ["slab", "beam"]

    doc = create_base_doc(scale=args.scale)
    # Stack rows UPWARD (+Y) from cur_y=0 and normalize each row's left edge by -min_x_fl so
    # sheets of arbitrary differing heights/sub-grids NEVER overlap (guaranteed >=15,000mm gap!).
    cur_y = 0.0
    for fl in ir.get("floors", []):
        min_x_fl = min(float(a["coord_mm"]) for a in fl["grid"]["x_axes"])
        min_y_fl = min(float(a["coord_mm"]) for a in fl["grid"]["y_axes"])
        oy_fl = cur_y - min_y_fl
        modes = _floor_sheet_modes(fl)
        cur_x = 0.0
        row_max_h = 0.0
        for mode in modes:
            ox_fl = cur_x - min_x_fl
            fw, fh = render_floor_sheet(doc, ir, fl, mode, ox=ox_fl, oy=oy_fl, scale=args.scale)
            cur_x += fw + 15000.0
            row_max_h = max(row_max_h, fh)
        cur_y += row_max_h + 15000.0
    doc.saveas(str(out_path))
    print(f"[dxf-combined] -> {out_path}")

    single_files: list[Path] = []
    if args.split_sheets or args.preview_dir:
        split_dir = out_path.parent / "sheets"
        split_dir.mkdir(parents=True, exist_ok=True)
        for fl in ir.get("floors", []):
            for mode in _floor_sheet_modes(fl):
                sdoc = create_base_doc(scale=args.scale)
                render_floor_sheet(sdoc, ir, fl, mode, ox=0.0, oy=0.0, scale=args.scale)
                sp = split_dir / f"{out_path.stem}_{fl['floor_id']}_{mode}.dxf"
                sdoc.saveas(str(sp))
                single_files.append(sp)
                print(f"[dxf-sheet] -> {sp}")

    if args.preview_dir:
        pdir = Path(args.preview_dir)
        for sp in single_files:
            export_preview_png(sp, pdir / f"{sp.stem}_preview.png", dpi=args.preview_dpi)


if __name__ == "__main__":
    main()
