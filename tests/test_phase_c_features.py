#!/usr/bin/env python3
"""Tests for Phase C high-value features: overlay, apply_decisions, check_capacity_gap, export_bom, import_legacy_dxf."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import ezdxf
import numpy as np
from PIL import Image, ImageDraw
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import apply_decisions
import check_capacity_gap
import export_bom
import import_legacy_dxf
import preprocess
import render_dxf
import validate_ir
from test_cad_pipeline import make_comprehensive_test_ir


def test_preprocess_enhance_and_overlay_homography(tmp_path: Path):
    # Create synthetic dark-blue cyanotype scan (white lines on dark blue)
    img = Image.new("RGB", (1200, 800), (25, 45, 130))
    dr = ImageDraw.Draw(img)
    dr.rectangle([100, 100, 1100, 700], outline=(240, 245, 255), width=3)
    enh_bp = preprocess.enhance_image(img, "blueprint")
    enh_sh = preprocess.enhance_image(img, "shadow")
    assert enh_bp.size == (1200, 800) and enh_sh.size == (1200, 800)
    # Inverted cyanotype should now have bright background (>150 median)
    assert float(np.median(np.array(enh_bp))) > 150.0

    scan_p = tmp_path / "scan.png"
    img.save(scan_p)
    ir = make_comprehensive_test_ir()

    # 4-point homography anchors mapping (0,0)-(12000,6000) -> image pixels
    anchors = [
        {"grid": ["1", "A"], "px": [150, 680]},
        {"grid": ["3", "A"], "px": [1050, 670]},
        {"grid": ["1", "B"], "px": [170, 140]},
        {"grid": ["3", "B"], "px": [1030, 150]},
    ]
    out_ov = tmp_path / "overlay.png"
    crops_dir = tmp_path / "ov_crops"
    res = preprocess.render_ir_overlay(scan_p, ir, "F02", anchors, out_ov, grid_crops_dir=crops_dir)
    assert out_ov.is_file()
    assert res["method"] == "homography"
    assert res["rms_px"] < 1.0
    assert res["counts"]["columns"] == 6
    assert res["counts"]["beams"] == 3
    assert len(res["grid_crops"]) == 4

    # 2-point similarity mode
    out_ov2 = tmp_path / "overlay_2pt.png"
    res2 = preprocess.render_ir_overlay(scan_p, ir, "F02", anchors[:2], out_ov2)
    assert res2["method"] == "similarity_yflip"
    assert res2["rms_px"] < 1.0


def test_apply_decisions_roundtrip():
    ir = make_comprehensive_test_ir()
    decisions = {
        "schema_version": "1.0",
        "diff_decisions": [{"index": 0, "code": "DIFF-01", "decision": "struct", "note": "现场凿除核实确为圆柱D=600"}],
        "review_resolutions": [{"index": 0, "code": "REV-01", "resolved_value": "HPB235-8@200(2)"}],
        "field_patches": [{"path": "floors[0].beams[1].centralized.stirrup", "value": "HPB235-8@200(2)"}],
    }
    updated, summary = apply_decisions.apply_decisions_to_ir(ir, decisions)
    assert summary["diffs_updated"] == 1
    assert summary["reviews_resolved"] == 1
    assert summary["patches_applied"] == 1
    assert updated["arch_struct_diffs"][0]["decision"] == "struct"
    assert updated["review_items"][0]["resolved_value"] == "HPB235-8@200(2)"
    assert updated["floors"][0]["beams"][1]["centralized"]["stirrup"] == "HPB235-8@200(2)"
    assert len(updated["project_meta"]["decision_audit_log"]) == 1


def test_capacity_gap_strength_adjusted_heatmap(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    manifest = check_capacity_gap.extract_rebar_manifest(ir)
    # KL1 span1 left_top has 4HRB335-20: As = 4 * 314.16 = 1256.6 mm2, fy = 300 MPa -> cap = 377.0 kN
    # If YJK calculated demand is 1256.6 mm2 at HRB400 (360 MPa -> cap = 452.4 kN):
    # Naive area check would say 100% SAFE, but strength-adjusted eta = 300/360 = 0.833 < 0.85 -> CRITICAL!
    calc_csv = tmp_path / "calc.csv"
    calc_csv.write_text(
        "floor_id,element_type,element_id,location,as_calc_mm2,fy_calc_mpa\n"
        "F02,beam,KL1,span1_left_top,1256.6,360\n"
        "F02,beam,KL3,mid_bottom,350.0,360\n"
        "F02,column,KZ2,total,2800.0,360\n",
        encoding="utf-8",
    )
    demands = check_capacity_gap.load_calc_demands(calc_csv)
    gaps = check_capacity_gap.evaluate_capacity_gaps(manifest, demands)
    by_id = {g["element_id"]: g for g in gaps}

    assert by_id["KL1"]["status"] == "CRITICAL"
    assert abs(by_id["KL1"]["eta"] - 0.833) < 0.01
    assert by_id["KL1"]["extra_hrb400_mm2"] > 200.0
    assert by_id["KL3"]["status"] == "SAFE"
    assert by_id["KZ2"]["status"] == "SAFE"

    dxf_out = tmp_path / "gap_heatmap.dxf"
    md_out = tmp_path / "gap_report.md"
    csv_out = tmp_path / "gap_list.csv"
    check_capacity_gap.render_gap_heatmap_dxf(ir, gaps, dxf_out)
    md_out.write_text(check_capacity_gap.render_gap_markdown("测试楼", gaps), encoding="utf-8")
    check_capacity_gap.write_gap_csv(gaps, csv_out)

    assert dxf_out.is_file() and md_out.is_file() and csv_out.is_file()
    doc = ezdxf.readfile(str(dxf_out))
    layers_used = {e.dxf.layer for e in doc.modelspace()}
    assert "GAP_CRITICAL" in layers_used and "GAP_SAFE" in layers_used


def test_export_bom_quantities(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    bom = export_bom.compute_bom(ir)
    # Net cast-in-place slab area: only B1 (6m x 6m = 36m2); ESC1 escalator opening excluded!
    assert abs(bom["total_slab_area_m2"] - 36.0) < 0.1
    assert bom["total_concrete_m3"] > 20.0
    # Masonry wall W1: 6m * 3.6m = 21.6m2 minus 1.5*1.5=2.25m2 window = 19.35m2 * 0.24m = 4.644 m3
    assert abs(bom["total_masonry_m3"] - 4.64) < 0.15
    assert bom["total_steel_kg"] > 500.0

    tbl = export_bom.build_dxf_custom_table(bom)
    assert len(tbl["rows"]) == 2  # F02 + 合计
    md = export_bom.render_bom_markdown(bom)
    assert "200#" in md and "HRB335" in md


def test_import_legacy_dxf_roundtrip(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    # Render a single beam sheet DXF and reverse-extract it!
    ir["floors"][0]["sheet_modes"] = ["beam"]
    dxf_p = tmp_path / "legacy_beam.dxf"
    render_dxf.render_ir_to_dxf(ir, str(dxf_p), scale=100.0)

    draft_ir = import_legacy_dxf.extract_draft_ir_from_dxf(dxf_p)
    fl = draft_ir["floors"][0]
    assert len(fl["grid"]["x_axes"]) == 3
    assert len(fl["grid"]["y_axes"]) == 2
    assert len(fl["columns"]) == 6
    assert len(fl["beams"]) >= 2

    # Extracted draft IR must pass validate_ir schema & semantic checks cleanly!
    vres = validate_ir.validate_ir(draft_ir)
    assert vres["passed"] is True, f"Reverse-imported draft IR failed validate_ir: {vres['errors']}"
