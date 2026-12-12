#!/usr/bin/env python3
"""Tests for universal oblique_wings, rotated columns/footings/slabs, and polygon slabs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

from audit_dxf import audit_dxf
from render_dxf import render_ir_to_dxf
from validate_ir import validate_ir


def _build_oblique_wing_ir() -> dict:
    return {
        "project_meta": {
            "project_name": "ObliqueWingRegression",
            "design_date": "1993-05",
            "input_mode": "full",
            "text_size_mode": "adaptive",
        },
        "materials": {
            "concrete": [{"scope": "主体", "original_grade": "C25", "equiv_current": "C25"}],
            "rebar": [
                {"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210, "deprecated": True},
                {"symbol_in_orig": "ΦⅡ", "tssd_code": "%%131", "original_grade": "HRB335", "fy_mpa": 300, "deprecated": True},
            ],
        },
        "story_table": {
            "stories": [
                {"story": "1", "struct_elev_m": 0.0, "story_height_m": 3.9, "column_concrete": "C25", "beam_slab_concrete": "C25"},
                {"story": "2", "struct_elev_m": 3.9, "story_height_m": "-", "column_concrete": "C25", "beam_slab_concrete": "C25"},
            ]
        },
        "floors": [
            {
                "floor_id": "FND_OBL",
                "name": "基础斜翼测试",
                "floor_type": "foundation",
                "sheet_modes": ["foundation"],
                "grid": {
                    "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 4000}],
                    "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 4000}],
                    "closure_check": {"x_total_mm": 4000, "y_total_mm": 4000},
                    "oblique_wings": [
                        {
                            "id": "W45",
                            "origin_grid": {"x": "1", "y": "A", "dx_mm": -1000.0, "dy_mm": 0.0},
                            "angle_deg": 45.0,
                            "u_axes": [{"label": "W1", "coord_mm": 0}, {"label": "W2", "coord_mm": 3900}],
                            "v_axes": [{"label": "WA", "coord_mm": 0}, {"label": "WB", "coord_mm": 3600}],
                            "closure_check": {"u_total_mm": 3900, "v_total_mm": 3600},
                        }
                    ],
                },
                "columns": [
                    {"id": "Z1", "kind": "rc_column", "grid_pos": {"wing": "W45", "u": "W1", "v": "WA"}, "section": {"b_mm": 350, "h_mm": 350}},
                    {"id": "Z2", "kind": "rc_column", "grid_pos": {"x": "1", "y": "A"}, "section": {"b_mm": 400, "h_mm": 400}},
                ],
                "strip_footings": [
                    {"tag": "J1", "start_grid": {"wing": "W45", "u": "W1", "v": "WB"}, "end_grid": {"wing": "W45", "u": "W2", "v": "WB"}, "width_mm": 1000},
                ],
                "isolated_footings": [
                    {"id": "ZJ1", "grid_pos": {"wing": "W45", "u": "W1", "v": "WA"}, "bx_mm": 1400, "by_mm": 1600, "col_b_mm": 350, "col_h_mm": 350},
                    {"id": "ZJ2", "grid_pos": {"x": "2", "y": "B"}, "bx_mm": 1400, "by_mm": 1400, "col_b_mm": 400, "col_h_mm": 400},
                ],
                "beams": [
                    {
                        "id": "JL1",
                        "start_grid": {"wing": "W45", "u": "W1", "v": "WA"},
                        "end_grid": {"wing": "W45", "u": "W2", "v": "WA"},
                        "centralized": {"b_mm": 350, "h_mm": 450, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-16", "bottom_continuous": "4HRB335-18"},
                    }
                ],
                "slabs": [],
            },
            {
                "floor_id": "F02_OBL",
                "name": "二层斜翼测试",
                "floor_type": "standard",
                "elevation_m": 3.87,
                "sheet_modes": ["column", "beam", "slab"],
                "grid": {
                    "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 6000}, {"label": "3", "coord_mm": 10000}],
                    "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 5400}],
                    "closure_check": {"x_total_mm": 10000, "y_total_mm": 5400},
                    "oblique_wings": [
                        {
                            "id": "W45",
                            "origin_grid": {"x": "1", "y": "A", "dx_mm": -8000.0, "dy_mm": -6000.0},
                            "angle_deg": 45.0,
                            "u_axes": [{"label": "W1", "coord_mm": 0}, {"label": "W2", "coord_mm": 3900}, {"label": "W3", "coord_mm": 7800}],
                            "v_axes": [{"label": "WA", "coord_mm": 0}, {"label": "WB", "coord_mm": 4500}],
                            "closure_check": {"u_total_mm": 7800, "v_total_mm": 4500},
                        }
                    ],
                },
                "columns": [
                    {"id": "KZ1", "kind": "rc_column", "grid_pos": {"x": "1", "y": "A"}, "section": {"b_mm": 400, "h_mm": 400}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@100/200(2)"},
                    {"id": "KZ2", "kind": "rc_column", "grid_pos": {"x": "2", "y": "A"}, "section": {"b_mm": 400, "h_mm": 400}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@100/200(2)"},
                    {"id": "KZ3", "kind": "rc_column", "grid_pos": {"x": "1", "y": "B"}, "section": {"b_mm": 400, "h_mm": 400}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@100/200(2)"},
                    {"id": "KZ4", "kind": "rc_column", "grid_pos": {"x": "2", "y": "B"}, "section": {"b_mm": 400, "h_mm": 400}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@100/200(2)"},
                    {"id": "Z6a", "kind": "rc_column", "grid_pos": {"wing": "W45", "u": "W1", "v": "WA"}, "section": {"b_mm": 370, "h_mm": 370}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@200(2)"},
                    {"id": "Z6b", "kind": "rc_column", "grid_pos": {"wing": "W45", "u": "W2", "v": "WA"}, "section": {"b_mm": 370, "h_mm": 370}, "rebar_all": "8HRB335-18", "stirrup": "HPB235-8@200(2)"},
                ],
                "walls": [
                    {"id": "QW1", "kind": "bearing_brick_wall", "start_grid": {"wing": "W45", "u": "W1", "v": "WB"}, "end_grid": {"wing": "W45", "u": "W3", "v": "WB"}, "thickness_mm": 370},
                    {"id": "QW2", "kind": "bearing_brick_wall", "start_grid": {"wing": "W45", "u": "W1", "v": "WA"}, "end_grid": {"wing": "W45", "u": "W1", "v": "WB"}, "thickness_mm": 370},
                ],
                "beams": [
                    {"id": "KL1", "kind": "rc_frame_beam", "axis_line": {"type": "horizontal", "axis": "A", "from": "1", "to": "2"}, "centralized": {"b_mm": 250, "h_mm": 550, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-18", "bottom_continuous": "3HRB335-20"}},
                    {"id": "KL2", "kind": "rc_frame_beam", "axis_line": {"type": "horizontal", "axis": "B", "from": "1", "to": "2"}, "centralized": {"b_mm": 250, "h_mm": 550, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-18", "bottom_continuous": "3HRB335-20"}},
                    {"id": "KL3", "kind": "rc_frame_beam", "axis_line": {"type": "vertical", "axis": "1", "from": "A", "to": "B"}, "centralized": {"b_mm": 250, "h_mm": 550, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-18", "bottom_continuous": "3HRB335-20"}},
                    {"id": "KL4", "kind": "rc_frame_beam", "axis_line": {"type": "vertical", "axis": "2", "from": "A", "to": "B"}, "centralized": {"b_mm": 250, "h_mm": 550, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-18", "bottom_continuous": "3HRB335-20"}},
                    {
                        "id": "L1",
                        "kind": "rc_secondary_beam",
                        "start_grid": {"wing": "W45", "u": "W1", "v": "WA"},
                        "end_grid": {"wing": "W45", "u": "W3", "v": "WA"},
                        "centralized": {"b_mm": 300, "h_mm": 550, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-16", "bottom_continuous": "3HRB335-22"},
                        "spans": [{"from_axis": "W1", "to_axis": "W2", "mid_bottom": "4HRB335-22", "left_support_top": "4HRB335-22"}],
                        "add_stirrups": [{"at_frac": 0.5, "sec_b_mm": 250, "count_each_side": 3, "spacing_mm": 50}],
                        "hangers": [{"at_pt": {"wing": "W45", "u": "W2", "v": "WA"}, "sec_b_mm": 250, "spec": "2HRB335-14"}],
                    },
                    {
                        "id": "L2",
                        "kind": "rc_secondary_beam",
                        "start_grid": {"wing": "W45", "u": "W2", "v": "WA"},
                        "end_grid": {"wing": "W45", "u": "W2", "v": "WB"},
                        "centralized": {"b_mm": 250, "h_mm": 450, "stirrup": {"grade": "HPB235", "d": 8, "dense": 150, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "3HRB335-18"},
                    },
                    {
                        "id": "L3",
                        "kind": "rc_secondary_beam",
                        "start_grid": {"wing": "W45", "u": "W3", "v": "WA"},
                        "end_grid": {"wing": "W45", "u": "W3", "v": "WB"},
                        "centralized": {"b_mm": 250, "h_mm": 450, "stirrup": {"grade": "HPB235", "d": 8, "dense": 150, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "3HRB335-18"},
                    },
                    # Octagonal roof subplan beams in orthogonal East bay (2..3, A..B)
                    {"id": "WL_O1", "kind": "rc_secondary_beam", "start_grid": {"x": "2", "y": "A", "dx_mm": 1200, "dy_mm": 0}, "end_grid": {"x": "3", "y": "A", "dx_mm": -1200, "dy_mm": 0}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O2", "kind": "rc_secondary_beam", "start_grid": {"x": "3", "y": "A", "dx_mm": -1200, "dy_mm": 0}, "end_grid": {"x": "3", "y": "A", "dx_mm": 0, "dy_mm": 1200}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O3", "kind": "rc_secondary_beam", "start_grid": {"x": "3", "y": "A", "dx_mm": 0, "dy_mm": 1200}, "end_grid": {"x": "3", "y": "B", "dx_mm": 0, "dy_mm": -1200}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O4", "kind": "rc_secondary_beam", "start_grid": {"x": "3", "y": "B", "dx_mm": 0, "dy_mm": -1200}, "end_grid": {"x": "3", "y": "B", "dx_mm": -1200, "dy_mm": 0}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O5", "kind": "rc_secondary_beam", "start_grid": {"x": "3", "y": "B", "dx_mm": -1200, "dy_mm": 0}, "end_grid": {"x": "2", "y": "B", "dx_mm": 1200, "dy_mm": 0}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O6", "kind": "rc_secondary_beam", "start_grid": {"x": "2", "y": "B", "dx_mm": 1200, "dy_mm": 0}, "end_grid": {"x": "2", "y": "B", "dx_mm": 0, "dy_mm": -1200}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                    {"id": "WL_O7", "kind": "rc_secondary_beam", "start_grid": {"x": "2", "y": "A", "dx_mm": 0, "dy_mm": 1200}, "end_grid": {"x": "2", "y": "A", "dx_mm": 1200, "dy_mm": 0}, "centralized": {"b_mm": 200, "h_mm": 400, "stirrup": {"grade": "HPB235", "d": 8, "dense": 200, "normal": 200, "limbs": 2}, "top_continuous": "2HRB335-14", "bottom_continuous": "2HRB335-14"}},
                ],
                "slabs": [
                    {
                        "id": "S_MAIN",
                        "kind": "cast_in_place",
                        "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]},
                        "thickness_mm": 100,
                        "bottom_x": "HPB235-8@150",
                        "bottom_y": "HPB235-8@150",
                        "negative_bars": [{"edge": "left", "spec": "HPB235-8@150", "support_type": "exterior", "len_mm": 800}],
                    },
                    {
                        "id": "S_W12",
                        "kind": "cast_in_place",
                        "wing_boundary": {"wing": "W45", "u": ["W1", "W2"], "v": ["WA", "WB"]},
                        "thickness_mm": 100,
                        "bottom_x": "HPB235-10@150",
                        "bottom_y": "HPB235-8@200",
                        "negative_bars": [
                            {"edge": "right", "spec": "HPB235-10@150", "support_type": "interior", "left_mm": 900, "right_mm": 900},
                            {"edge": "bottom", "spec": "HPB235-8@150", "support_type": "exterior", "len_mm": 750},
                        ],
                    },
                    {
                        "id": "S_W23_YKB",
                        "kind": "precast_ykb",
                        "wing_boundary": {"wing": "W45", "u": ["W2", "W3"], "v": ["WA", "WB"]},
                        "ykb_spec": "5YKB39-49",
                        "plank_len_mm": 3860,
                        "span_dir": "x",
                    },
                    {
                        "id": "S_OCT",
                        "kind": "cast_in_place",
                        "thickness_mm": 120,
                        "bottom_x": "HPB235-10@150",
                        "bottom_y": "HPB235-10@150",
                        "draw_outline": True,
                        "polygon_pts": [
                            {"x": "2", "y": "A", "dx_mm": 1200, "dy_mm": 0},
                            {"x": "3", "y": "A", "dx_mm": -1200, "dy_mm": 0},
                            {"x": "3", "y": "A", "dx_mm": 0, "dy_mm": 1200},
                            {"x": "3", "y": "B", "dx_mm": 0, "dy_mm": -1200},
                            {"x": "3", "y": "B", "dx_mm": -1200, "dy_mm": 0},
                            {"x": "2", "y": "B", "dx_mm": 1200, "dy_mm": 0},
                            {"x": "2", "y": "B", "dx_mm": 0, "dy_mm": -1200},
                            {"x": "2", "y": "A", "dx_mm": 0, "dy_mm": 1200},
                        ],
                    },
                ],
            },
        ],
    }


def test_oblique_wing_validation_render_and_15_gate_audit(tmp_path: Path) -> None:
    ir = _build_oblique_wing_ir()
    rep = validate_ir(ir, strict_completeness=True, auto_normalize=True)
    assert rep["passed"], f"IR errors: {rep['errors']}"
    assert rep["summary"]["errors"] == 0
    comp = {c["floor_id"]: c for c in rep["completeness"]}
    assert comp["F02_OBL"]["slab_coverage_pct"] >= 95.0
    assert comp["F02_OBL"]["orphan_columns"] == 0

    ir_p = tmp_path / "oblique_ir.json"
    dxf_p = tmp_path / "oblique_out.dxf"
    ir_p.write_text(json.dumps(ir, ensure_ascii=False), encoding="utf-8")

    render_ir_to_dxf(ir, dxf_p, scale=100.0, split_sheets=True)
    assert dxf_p.exists()

    aud = audit_dxf(dxf_p, scale=100.0, ir_path=ir_p)
    assert aud["passed"], f"Audit failures: {aud['failures']}"
    assert aud["metrics"]["sheet_frame_overlaps"] == 0
    assert aud["metrics"]["beam_add_protrusion_checked"] is True
    assert aud["metrics"]["beam_add_protrusions"] == 0
