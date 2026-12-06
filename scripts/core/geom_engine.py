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

from shapely.geometry import Polygon

RC_WALL_KINDS: set[str] = {"shear_wall", "rc_wall", "retaining_wall"}
MASONRY_WALL_KINDS: set[str] = {"bearing_brick_wall", "masonry_wall", "brick_wall"}
OPENING_SLAB_KINDS: set[str] = {"opening", "escalator", "stair_flight"}
EMBEDDED_COL_KINDS: set[str] = {"edge_member", "ybz", "gbz"}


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


def resolve_pt(
    pt: dict[str, Any],
    x_map: dict[str, float],
    y_map: dict[str, float],
    ox: float = 0.0,
    oy: float = 0.0,
) -> tuple[float, float]:
    """Resolve an IR grid point `{x, y, dx_mm?, dy_mm?}` into model-space `(x, y)` mm."""
    x = ox + x_map[str(pt["x"])] + float(pt.get("dx_mm", 0.0))
    y = oy + y_map[str(pt["y"])] + float(pt.get("dy_mm", 0.0))
    return (x, y)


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
