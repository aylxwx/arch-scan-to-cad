#!/usr/bin/env python3
"""Integration tests for P1 CAD pipeline (validate_ir -> render_dxf -> audit_dxf -> render_report)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import ezdxf
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import audit_dxf
import render_dxf
import render_report
import validate_ir


def make_comprehensive_test_ir() -> dict:
    return {
        "project_meta": {
            "project_name": "合成综合回归测试楼 | A栋",
            "input_mode": "full",
            "has_arch_drawings": True,
            "design_institute": "测试设计院",
            "design_date": "1995-06",
            "design_code_era": "1989规范",
            "structural_system_cn": "钢筋混凝土框架-剪力墙结构",
            "proposed_retrofit_class": "b",
            "seismic": {"intensity": 7, "pga_g": 0.1, "seismic_group": 1, "site_class": "II", "frame_seismic_grade": "三级"},
        },
        "materials": {
            "missing_general_notes": False,
            "concrete": [{"scope": "梁板柱墙", "original_grade": "200#", "equiv_current": "C18"}],
            "rebar": [
                {"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210, "deprecated": True},
                {"symbol_in_orig": "ΦⅡ", "tssd_code": "%%131", "original_grade": "HRB335", "fy_mpa": 300, "deprecated": True},
                {"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360, "deprecated": False},
            ],
        },
        "story_table": {
            "title": "主楼层高及混凝土强度等级表",
            "stories": [
                {"story": "1", "arch_elev_m": 0.0, "struct_elev_m": -0.05, "story_height_m": 3.6, "wall_concrete": "200#", "column_concrete": "200#", "beam_slab_concrete": "200#"},
                {"story": "2", "arch_elev_m": 3.6, "struct_elev_m": 3.55, "story_height_m": 3.6, "wall_concrete": "200#", "column_concrete": "200#", "beam_slab_concrete": "200#"},
            ],
        },
        "floors": [
            {
                "floor_id": "F02",
                "name": "二层结构平面",
                "floor_type": "standard",
                "elevation_m": 3.55,
                "sheet_modes": ["column", "beam", "slab"],
                "grid": {
                    "x_axes": [
                        {"label": "1", "coord_mm": 0},
                        {"label": "2", "coord_mm": 6000},
                        {"label": "3", "coord_mm": 12000},
                    ],
                    "y_axes": [
                        {"label": "A", "coord_mm": 0},
                        {"label": "B", "coord_mm": 6000},
                    ],
                },
                "columns": [
                    {"id": "KZ1", "kind": "frame_column", "grid_pos": {"x": "1", "y": "A"}, "section": {"b_mm": 500, "h_mm": 500}, "rebar_all": "8HRB335-20"},
                    {"id": "KZ2", "kind": "frame_column", "grid_pos": {"x": "2", "y": "A"}, "section": {"shape": "circle", "diameter_mm": 600}, "rebar_all": "10HRB400-20"},
                    {"id": "KZ3", "kind": "frame_column", "grid_pos": {"x": "3", "y": "A"}, "section": {"b_mm": 500, "h_mm": 500}, "rebar_all": "8HRB335-20"},
                    {"id": "KZ4", "kind": "frame_column", "grid_pos": {"x": "1", "y": "B"}, "section": {"b_mm": 500, "h_mm": 500}, "rebar_all": "8HRB335-20"},
                    {"id": "KZ5", "kind": "frame_column", "grid_pos": {"x": "2", "y": "B"}, "section": {"b_mm": 500, "h_mm": 500}, "rebar_all": "8HRB335-20"},
                    {"id": "KZ6", "kind": "frame_column", "grid_pos": {"x": "3", "y": "B"}, "section": {"b_mm": 500, "h_mm": 500}, "rebar_all": "8HRB335-20"},
                ],
                "walls": [
                    {"id": "Q1", "kind": "shear_wall", "start_grid": {"x": "1", "y": "A"}, "end_grid": {"x": "1", "y": "B"}, "thickness_mm": 250},
                    {"id": "W1", "kind": "bearing_brick_wall", "start_grid": {"x": "3", "y": "A"}, "end_grid": {"x": "3", "y": "B"}, "thickness_mm": 240, "openings": [{"kind": "window", "width_mm": 1500, "offset_mm": 3000, "height_mm": 1500, "sill_height_mm": 900}]},
                ],
                "beams": [
                    {
                        "id": "KL1",
                        "kind": "rc_frame_beam",
                        "axis_line": {"type": "horizontal", "axis": "A", "from": "1", "to": "3", "offset_mm": 0},
                        "centralized": {
                            "b_mm": 300,
                            "h_mm": 600,
                            "stirrup": {"grade": "HPB235", "d": 8, "s1": 100, "s2": 200, "legs": 2},
                            "top_continuous": "2HRB335-20",
                            "bottom_continuous": "3HRB335-20",
                        },
                        "spans": [
                            {"from_axis": "1", "to_axis": "2", "left_support_top": "4HRB335-20", "mid_bottom": "4HRB335-20", "right_support_top": "5HRB335-22 3/2"},
                            {"from_axis": "2", "to_axis": "3", "left_support_top": "5HRB335-22 3/2", "mid_bottom": "3HRB335-20", "right_support_top": "4HRB335-20"},
                        ],
                    },
                    {
                        "id": "KL2",
                        "kind": "rc_frame_beam",
                        "axis_line": {"type": "horizontal", "axis": "B", "from": "1", "to": "3", "offset_mm": 0},
                        "centralized": {
                            "b_mm": 300,
                            "h_mm": 600,
                            "stirrup": {"grade": "UNKNOWN", "d": 8, "s1": 100, "s2": 200, "legs": 2},
                            "bottom_continuous": "3HRB400-18",
                        },
                    },
                    {
                        "id": "KL3",
                        "kind": "rc_frame_beam",
                        "axis_line": {"type": "vertical", "axis": "2", "from": "A", "to": "B", "offset_mm": 0},
                        "centralized": {
                            "b_mm": 250,
                            "h_mm": 550,
                            "stirrup": {"grade": "HPB235", "d": 8, "s1": 100, "s2": 200, "legs": 2},
                            "top_continuous": "2HRB335-18",
                            "bottom_continuous": "2HRB335-18",
                        },
                    },
                ],
                "slabs": [
                    {
                        "id": "B1",
                        "kind": "cast_in_place",
                        "thickness_mm": 120,
                        "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]},
                        "bottom_x": "HPB235-8@150",
                        "bottom_y": "HPB235-8@150",
                        "top_x": "HRB335-10@180",
                        "top_y": "HRB335-10@180",
                        "negative_bars": [
                            {"edge": "left", "support_type": "exterior", "spec": "HPB235-10@150", "len_mm": 650},
                            {"edge": "right", "support_type": "interior", "spec": "HRB335-10@150", "left_mm": 1100, "right_mm": 1100},
                        ],
                    },
                    {
                        "id": "ESC1",
                        "kind": "escalator",
                        "boundary_grids": {"x": ["2", "3"], "y": ["A", "B"]},
                        "label": "扶梯洞",
                    },
                ],
            }
        ],
        "arch_struct_diffs": [
            {
                "code": "DIFF-01",
                "risk": "high",
                "location_grid": "2/A",
                "category": "柱截面 | 建结差异",
                "summary": "2/A 轴柱建结截面不一致",
                "arch_detail": "建筑图绘方形 500x500",
                "struct_detail": "结构图注圆柱 D=600",
                "recommendation": "以结构图为准并现场核实",
            }
        ],
        "review_items": [
            {"code": "REV-01", "location_grid": "B轴", "issue": "KL2 箍筋牌号字迹模糊", "resolved_value": ""}
        ],
    }


def test_validate_ir_clean_and_error_checks():
    ir = make_comprehensive_test_ir()
    res = validate_ir.validate_ir(ir)
    assert res["passed"] is True, f"Unexpected IR errors: {res['errors']}"

    # Raw unicode rebar symbol must be rejected
    bad_ir = json.loads(json.dumps(ir))
    bad_ir["floors"][0]["beams"][0]["centralized"]["top_continuous"] = "2Ø20"
    res_bad = validate_ir.validate_ir(bad_ir)
    assert res_bad["passed"] is False
    assert any(e["code"] == "REBAR_RAW_UNICODE" for e in res_bad["errors"])


@pytest.mark.parametrize("scale", [50.0, 100.0, 200.0])
def test_render_dxf_and_15_gate_audit_across_scales(tmp_path: Path, scale: float):
    ir = make_comprehensive_test_ir()
    dxf_path = tmp_path / f"test_s{int(scale)}.dxf"
    render_dxf.render_ir_to_dxf(ir, str(dxf_path), scale=scale)
    assert dxf_path.is_file()

    audit = audit_dxf.audit_dxf(str(dxf_path), scale=scale)
    assert audit["passed"] is True, f"Scale 1:{int(scale)} audit failed: {audit['failures']}"

    doc = ezdxf.readfile(str(dxf_path))
    msp = doc.modelspace()
    texts = [e.dxf.text if e.dxftype() == "TEXT" else e.plain_text() for e in msp if e.dxftype() in ("TEXT", "MTEXT")]
    all_text = "\n".join(texts)

    # P0 checks: explicit top_x/top_y text, exterior 650 preserved, UNKNOWN stirrup, circular D=600
    assert any(e.dxf.layer == "SLAB_TOP_TEXT" for e in msp if e.dxftype() in ("TEXT", "MTEXT"))
    assert "650" in all_text
    assert "?[待核]" in all_text
    assert "D=600" in all_text

    # RC shear wall hatched on WALL_HATCH; masonry brick wall NOT hatched (only 1 wall hatch per sheet)
    wall_hatches = [e for e in msp if e.dxftype() == "HATCH" and e.dxf.layer == "WALL_HATCH"]
    assert len(wall_hatches) >= 1
    assert len(wall_hatches) <= 3  # 3 sheets (col/beam/slab), 1 RC wall each, masonry excluded


def test_render_report_md_and_html_interactive_toolbar(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    md = render_report.render_markdown(ir)
    html_s = render_report.render_html(ir, tmp_path)

    assert "工程保真与安全警示" in md
    assert "1989 年前旧标号换算硬警示" in md
    assert "exportDecisionsJson" in html_s
    assert 'data-diff-code="DIFF-01"' in html_s
    assert "data-rev-code='REV-01'" in html_s or 'data-rev-code="REV-01"' in html_s
    assert "B类" in md or "B 类" in html_s
