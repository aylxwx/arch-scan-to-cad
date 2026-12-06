#!/usr/bin/env python3
"""Unit tests for scripts/core SSOT modules, JSON Schema, and repo hygiene."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from core import geom_engine, layer_standard, material_parser
import audit_dxf
import render_dxf
import validate_ir


def test_layer_standard_ssot_consistency():
    raw = layer_standard.load_layer_standard_raw()
    assert raw is not None, "layer-standard.json must be discoverable"
    assert len(layer_standard.STANDARD_LAYERS) >= 60
    assert render_dxf.STANDARD_LAYERS == layer_standard.STANDARD_LAYERS
    assert audit_dxf.EXPECTED_LINETYPE_LENGTHS == layer_standard.EXPECTED_LINETYPE_LENGTHS
    for lt in ("DOTE", "DASHED", "DASH"):
        assert lt in layer_standard.EXPECTED_LINETYPE_LENGTHS


def test_material_parser_concrete_masonry_seismic():
    assert material_parser.parse_concrete_grade_mpa("C30")[0] == 30
    assert material_parser.parse_concrete_grade_mpa("C100")[0] == 80
    mpa_200, note_200 = material_parser.parse_concrete_grade_mpa("200#")
    assert mpa_200 == 20 and note_200 is not None
    mpa_300, note_300 = material_parser.parse_concrete_grade_mpa("300号混凝土")
    assert mpa_300 == 30 and note_300 is not None

    brick, mortar = material_parser.parse_masonry_grades("75号砖", "50号混合砂浆")
    assert (brick, mortar) == (75, 50)
    assert material_parser.parse_masonry_grades("MU10烧结砖", "M7.5砂浆") == (100, 75)

    assert material_parser.normalize_seismic_text("Ⅱ类场地") == "II类场地"
    assert material_parser.normalize_seismic_text("Ⅲ") == "III"


def test_material_parser_rebar_area_and_capacity():
    # Single count spec: 2 HRB335 dia 20
    r1 = material_parser.parse_rebar_area_mm2("2HRB335-20")
    expected_a1 = 2 * math.pi * (20.0 ** 2) / 4.0
    assert abs(r1["area_mm2"] - expected_a1) < 0.5
    assert r1["fy_mpa"] == 300.0
    assert abs(r1["capacity_kn"] - (expected_a1 * 300.0 / 1000.0)) < 0.5

    # Mixed spec with '+' and multi-row suffix '2/4'
    r2 = material_parser.parse_rebar_area_mm2("6HRB400-25 2/4")
    expected_a2 = 6 * math.pi * (25.0 ** 2) / 4.0
    assert abs(r2["area_mm2"] - expected_a2) < 0.5
    assert r2["fy_mpa"] == 360.0

    # Compound '+' spec
    r3 = material_parser.parse_rebar_area_mm2("2HRB400-25+2HRB400-22")
    expected_a3 = 2 * math.pi * (25.0 ** 2) / 4.0 + 2 * math.pi * (22.0 ** 2) / 4.0
    assert abs(r3["area_mm2"] - expected_a3) < 0.5

    # Spacing spec per 1000mm width: HPB235-8@150
    r4 = material_parser.parse_rebar_area_mm2("HPB235-8@150", width_mm=1000.0)
    expected_a4 = (1000.0 / 150.0) * math.pi * (8.0 ** 2) / 4.0
    assert abs(r4["area_mm2"] - expected_a4) < 0.5
    assert r4["fy_mpa"] == 210.0

    # UNKNOWN grade returns None fy & capacity (zero silent falsification!)
    r5 = material_parser.parse_rebar_area_mm2("4UNKNOWN-18")
    assert r5["area_mm2"] > 0
    assert r5["fy_mpa"] is None
    assert r5["capacity_kn"] is None


def test_geom_engine_helpers():
    assert geom_engine.is_rc_wall_kind("shear_wall") is True
    assert geom_engine.is_rc_wall_kind("retaining_wall") is True
    assert geom_engine.is_masonry_wall_kind("bearing_brick_wall") is True
    assert geom_engine.is_masonry_wall_kind("shear_wall") is False

    # Reversed horizontal/vertical vectors must produce identical offset normal direction
    n1 = geom_engine.consistent_offset_normal(6000.0, 0.0)
    n2 = geom_engine.consistent_offset_normal(-6000.0, 0.0)
    assert n1 == (0.0, 1.0) and n2 == (0.0, 1.0)
    nv1 = geom_engine.consistent_offset_normal(0.0, 6000.0)
    nv2 = geom_engine.consistent_offset_normal(0.0, -6000.0)
    assert nv1 == (1.0, 0.0) and nv2 == (1.0, 0.0)

    # Non-story plan & midstory stair beam filters
    assert geom_engine.is_non_story_plan({"floor_id": "COL_W", "floor_type": "column_plan"}) is True
    assert geom_engine.is_non_story_plan({"floor_id": "F02", "floor_type": "standard", "beams": [{"id": "KL1"}]}) is False
    assert geom_engine.is_midstory_stair_beam({"id": "TL1", "kind": "stair_beam"}) is True
    assert geom_engine.is_midstory_stair_beam({"id": "KL1", "kind": "rc_frame_beam"}) is False


def test_json_schema_validation_rejects_broken_ir():
    bad_ir = {"project_meta": {}, "floors": []}
    res = validate_ir.validate_ir(bad_ir)
    codes = {e["code"] for e in res["errors"]}
    assert "SCHEMA_VIOLATION" in codes or "META_MISSING" in codes


def test_no_hardcoded_local_paths_in_scripts():
    pat = re.compile(r"""['"][A-Za-z]:\\\\(?:AG|Users|PDF-Simple)""", re.IGNORECASE)
    offenders = []
    for py_file in list(SCRIPTS_DIR.rglob("*.py")):
        text = py_file.read_text(encoding="utf-8", errors="ignore")
        if pat.search(text):
            offenders.append(str(py_file.relative_to(REPO_ROOT)))
    assert offenders == [], f"Hardcoded local paths found in: {offenders}"
