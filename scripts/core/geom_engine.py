#!/usr/bin/env python3
"""
Single Source of Truth (SSOT) 2D Structural Geometry & Element Classification Kernel.

Eliminates duplicated `resolve_pt`, `make_strip_polygon`, normal-offset math, and element-kind
classification across `validate_ir.py`, `render_dxf.py`, `model_core.py`, `validate_ydb.py`,
`export_bom.py`, and `check_capacity_gap.py`.
"""

from __future__ import annotations

import math
import re
from typing import Any

from shapely.geometry import Polygon, box as sbox

RC_WALL_KINDS: set[str] = {"shear_wall", "rc_wall", "retaining_wall"}
MASONRY_WALL_KINDS: set[str] = {"bearing_brick_wall", "masonry_wall", "brick_wall"}
OPENING_SLAB_KINDS: set[str] = {"opening", "escalator", "stair_flight"}
EMBEDDED_COL_KINDS: set[str] = {"edge_member", "ybz", "gbz"}


def normalize_cad_angle(deg: float) -> float:
    """Normalize text/entity angle into (-90, 90] degrees so text never renders upside down."""
    a = float(deg) % 360.0
    if a > 180.0:
        a -= 360.0
    if a <= -90.0:
        a += 180.0
    elif a > 90.0:
        a -= 180.0
    return 0.0 if abs(a) < 1e-4 or abs(abs(a) - 180.0) < 1e-4 else a


def consistent_offset_normal(dx: float, dy: float) -> tuple[float, float]:
    """
    Continuous unit offset normal matching +Y for near-horizontal & +X for near-vertical
    segments (zero 180-degree sign discontinuity on diagonal beams/walls!).
    """
    L = math.hypot(dx, dy)
    if L < 1e-6:
        return (0.0, 1.0)
    nx, ny = -dy / L, dx / L
    if abs(dx) >= abs(dy):
        return (nx, ny) if ny >= 0.0 else (-nx, -ny)
    return (nx, ny) if nx >= 0.0 else (-nx, -ny)


def resolve_oblique_pt(
    origin_xy: tuple[float, float],
    angle_deg: float,
    u_mm: float,
    v_mm: float,
) -> tuple[float, float]:
    """Transform wing-local (u_mm, v_mm) rotated by angle_deg CCW around origin_xy into world (x, y) mm."""
    rad = math.radians(float(angle_deg))
    c, s = math.cos(rad), math.sin(rad)
    ox_w, oy_w = origin_xy
    return (ox_w + u_mm * c - v_mm * s, oy_w + u_mm * s + v_mm * c)


def build_wings_map(
    grid: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
) -> dict[str, dict[str, Any]]:
    """Build lookup dictionary for optional oblique_wings in floor.grid."""
    wings: dict[str, dict[str, Any]] = {}
    for w in grid.get("oblique_wings") or []:
        wid = str(w.get("id", "")).strip()
        if not wid:
            continue
        og = w.get("origin_grid") or {}
        if str(og.get("x")) in x_map and str(og.get("y")) in y_map:
            ox_w = x_map[str(og["x"])] + float(og.get("dx_mm", 0.0))
            oy_w = y_map[str(og["y"])] + float(og.get("dy_mm", 0.0))
        elif "origin_mm" in w:
            ox_w = float(w["origin_mm"][0])
            oy_w = float(w["origin_mm"][1])
        else:
            ox_w, oy_w = 0.0, 0.0
        ang = float(w.get("angle_deg", 0.0))
        u_map = {str(a["label"]): float(a["coord_mm"]) for a in (w.get("u_axes") or []) if "label" in a and "coord_mm" in a}
        v_map = {str(a["label"]): float(a["coord_mm"]) for a in (w.get("v_axes") or []) if "label" in a and "coord_mm" in a}
        wings[wid] = {
            "spec": w,
            "id": wid,
            "origin_xy": (ox_w, oy_w),
            "angle_deg": ang,
            "u_map": u_map,
            "v_map": v_map,
        }
    return wings


def resolve_pt(
    pt: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float = 0.0,
    oy: float = 0.0,
    wings_map: dict[str, dict[str, Any]] | None = None,
) -> tuple[float, float]:
    """Resolve an IR ortho point `{x, y, dx_mm?, dy_mm?}` or wing point `{wing, u, v, du_mm?, dv_mm?}` into `(x, y)` mm."""
    if "wing" in pt and pt.get("wing") is not None:
        w = (wings_map or {})[str(pt["wing"])]
        u = w["u_map"][str(pt["u"])] + float(pt.get("du_mm", 0.0))
        v = w["v_map"][str(pt["v"])] + float(pt.get("dv_mm", 0.0))
        wx, wy = resolve_oblique_pt(w["origin_xy"], w["angle_deg"], u, v)
        return (ox + wx, oy + wy)
    x = ox + x_map[str(pt["x"])] + float(pt.get("dx_mm", 0.0))
    y = oy + y_map[str(pt["y"])] + float(pt.get("dy_mm", 0.0))
    return (x, y)


def make_rotated_rect_polygon(
    cx: float,
    cy: float,
    wl: float,
    wr: float,
    hb: float,
    ht: float,
    angle_deg: float = 0.0,
) -> Polygon:
    """Create a rotated rectangle polygon centered around `(cx, cy)` with local extents."""
    if abs(angle_deg) < 1e-4:
        return sbox(cx - wl, cy - hb, cx + wr, cy + ht)
    rad = math.radians(float(angle_deg))
    c, s = math.cos(rad), math.sin(rad)
    corners = [(-wl, -hb), (wr, -hb), (wr, ht), (-wl, ht)]
    return Polygon([(cx + dx * c - dy * s, cy + dx * s + dy * c) for dx, dy in corners])


def resolve_slab_polygon(
    sl: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float = 0.0,
    oy: float = 0.0,
    wings_map: dict[str, dict[str, Any]] | None = None,
) -> Polygon | None:
    """Resolve any slab (`boundary_grids`, `wing_boundary`, or arbitrary `polygon_pts`) into a valid Shapely Polygon."""
    if sl.get("polygon_pts"):
        pts_world: list[tuple[float, float]] = []
        for item in sl["polygon_pts"]:
            if isinstance(item, (list, tuple)) and len(item) >= 2:
                pts_world.append((ox + float(item[0]), oy + float(item[1])))
            elif isinstance(item, dict):
                pts_world.append(resolve_pt(item, x_map, y_map, ox, oy, wings_map=wings_map))
        if len(pts_world) >= 3:
            poly = Polygon(pts_world)
            if not poly.is_valid:
                poly = poly.buffer(0)
            if not poly.is_empty and poly.area > 100.0:
                return poly
        return None

    wb = sl.get("wing_boundary")
    if wb and wings_map and str(wb.get("wing")) in wings_map:
        w = wings_map[str(wb["wing"])]
        us, vs = wb.get("u") or [], wb.get("v") or []
        if len(us) != 2 or len(vs) != 2:
            return None
        u0 = w["u_map"][str(us[0])] + float(wb.get("du0_mm", 0.0))
        u1 = w["u_map"][str(us[1])] + float(wb.get("du1_mm", 0.0))
        v0 = w["v_map"][str(vs[0])] + float(wb.get("dv0_mm", 0.0))
        v1 = w["v_map"][str(vs[1])] + float(wb.get("dv1_mm", 0.0))
        if u0 > u1:
            u0, u1 = u1, u0
        if v0 > v1:
            v0, v1 = v1, v0
        if (u1 - u0) < 50.0 or (v1 - v0) < 50.0:
            return None
        pts = [
            resolve_oblique_pt(w["origin_xy"], w["angle_deg"], u_c, v_c)
            for u_c, v_c in ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        ]
        return Polygon([(ox + px, oy + py) for px, py in pts])

    bg = sl.get("boundary_grids")
    if not bg:
        return None
    xs_b, ys_b = bg.get("x") or [], bg.get("y") or []
    if len(xs_b) != 2 or len(ys_b) != 2:
        return None
    sx0 = ox + x_map[str(xs_b[0])] + float(bg.get("dx0_mm", 0.0))
    sx1 = ox + x_map[str(xs_b[1])] + float(bg.get("dx1_mm", 0.0))
    sy0 = oy + y_map[str(ys_b[0])] + float(bg.get("dy0_mm", 0.0))
    sy1 = oy + y_map[str(ys_b[1])] + float(bg.get("dy1_mm", 0.0))
    if sx0 > sx1:
        sx0, sx1 = sx1, sx0
    if sy0 > sy1:
        sy0, sy1 = sy1, sy0
    if (sx1 - sx0) < 50.0 or (sy1 - sy0) < 50.0:
        return None
    return sbox(sx0, sy0, sx1, sy1)


def compute_grid_world_bounds(
    grid: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
    wings_map: dict[str, dict[str, Any]] | None = None,
) -> tuple[float, float, float, float]:
    """Return overall `(min_x, min_y, max_x, max_y)` including any oblique_wings."""
    xs = list(x_map.values())
    ys = list(y_map.values())
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    for w in (wings_map or {}).values():
        u_vals = list(w["u_map"].values())
        v_vals = list(w["v_map"].values())
        if not u_vals or not v_vals:
            continue
        u0, u1 = min(u_vals), max(u_vals)
        v0, v1 = min(v_vals), max(v_vals)
        for uc in (u0, u1):
            for vc in (v0, v1):
                wx, wy = resolve_oblique_pt(w["origin_xy"], w["angle_deg"], uc, vc)
                min_x = min(min_x, wx)
                max_x = max(max_x, wx)
                min_y = min(min_y, wy)
                max_y = max(max_y, wy)
    return (min_x, min_y, max_x, max_y)


def make_strip_polygon(
    p0: tuple[float, float],
    p1: tuple[float, float],
    width: float,
    offset: float = 0.0,
) -> Polygon | None:
    """Create a closed rectangular polygon for a wall/beam segment with continuous perpendicular offset."""
    x0, y0 = p0
    x1, y1 = p1
    dx, dy = x1 - x0, y1 - y0
    L = math.hypot(dx, dy)
    if L < 1.0 or width <= 0.0:
        return None
    nx, ny = -dy / L, dx / L
    sx, sy = consistent_offset_normal(dx, dy)
    c0x, c0y = x0 + sx * offset, y0 + sy * offset
    c1x, c1y = x1 + sx * offset, y1 + sy * offset
    half = width * 0.5
    return Polygon([
        (c0x - nx * half, c0y - ny * half),
        (c1x - nx * half, c1y - ny * half),
        (c1x + nx * half, c1y + ny * half),
        (c0x + nx * half, c0y + ny * half),
    ])


def resolve_circle_diameter(sec: dict[str, Any], default: float = 500.0) -> float:
    """Canonical circular column diameter lookup: diameter_mm -> d_mm -> b_mm -> default."""
    for k in ("diameter_mm", "d_mm", "b_mm"):
        if sec.get(k) is not None:
            return float(sec[k])
    return float(default)


def is_rc_wall_kind(kind: str | None) -> bool:
    k = str(kind or "").strip().lower()
    return k in RC_WALL_KINDS or k.startswith("rc")


def is_masonry_wall_kind(kind: str | None) -> bool:
    k = str(kind or "").strip().lower()
    return k in MASONRY_WALL_KINDS


def is_non_story_plan(fl: dict[str, Any]) -> bool:
    """True for plans that should NOT become 3D calculation stories (foundation, column-only, detail)."""
    ftype = str(fl.get("floor_type", "")).lower()
    if ftype in {"foundation", "column_plan", "detail"}:
        return True
    smodes = [str(m).lower() for m in (fl.get("sheet_modes") or [])]
    if smodes and set(smodes) <= {"column", "foundation", "detail"}:
        return True
    if not fl.get("beams") and not fl.get("walls") and not fl.get("slabs"):
        return True
    return False


def is_midstory_stair_beam(bm: dict[str, Any]) -> bool:
    """Identify true half-story stair landing beams without misclassifying split-level RC frame beams."""
    kind = str(bm.get("kind", "")).lower()
    if kind in ("stair_beam", "landing_beam", "midstory_stair_beam"):
        return True
    bid = str(bm.get("id", "")).strip().upper()
    if re.match(r"^(TL|PTL|LTB|TB)([-0-9A-Z]|$)", bid):
        return True
    meta_txt = str(bm.get("note", "")) + str(bm.get("name", ""))
    return any(k in meta_txt for k in ("梯梁", "休息平台", "楼梯平台"))
