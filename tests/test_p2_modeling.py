#!/usr/bin/env python3
"""Integration tests for P2 3D structural modeling (model_core, build_ydb, validate_ydb, PKPM/YJK drivers, probe_env)."""

from __future__ import annotations

import ast
import json
import sqlite3
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import build_ydb
import model_core
import pkpm_agent_pack
import probe_env
import validate_ydb
import yjk_api_driver
from test_cad_pipeline import make_comprehensive_test_ir


def test_p2_full_ydb_pipeline_and_independent_validator(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    # Add an auxiliary column-only plan that MUST be excluded from P2 natural stories
    col_only = json.loads(json.dumps(ir["floors"][0]))
    col_only["floor_id"] = "COL_W"
    col_only["floor_type"] = "column_plan"
    col_only["beams"] = []
    col_only["slabs"] = []
    ir["floors"].append(col_only)

    # Add a flush-left wall opening (offset_mm=0, from_center=False)
    ir["floors"][0]["walls"][1]["openings"].append(
        {"kind": "door", "width_mm": 900, "offset_mm": 0, "from_center": False, "height_mm": 2100, "sill_height_mm": 0}
    )

    model = model_core.build_normalized_model(ir)
    assert len(model["stories"]) == 1, f"COL_W should be filtered out, got {len(model['stories'])}"
    st = model["stories"][0]
    # Shear wall is RC (mat=6), brick wall is masonry (mat=1)
    wall_mats = {model["wall_sections"][w["sect_idx"]]["mat"] for w in st["walls"]}
    assert 6 in wall_mats and 1 in wall_mats
    # Escalator slab becomes RoomIsHole=1
    assert any(int(sl["room_is_hole"]) == 1 for sl in st["slabs"])

    out_ydb = tmp_path / "test_model.ydb"
    stats = build_ydb.write_normalized_model_to_ydb(model, out_ydb)
    assert out_ydb.is_file()
    assert stats["counts"]["floors"] == 1

    # Verify Kind 24 (Dead=5) & Kind 25 (Live=2), companion tblSlabHole, and raw GBK project name
    conn = sqlite3.connect(str(out_ydb))
    try:
        kinds = dict(conn.execute("SELECT Kind, ParaVal FROM tblStdFlrPara WHERE Kind IN (24, 25)").fetchall())
        assert str(kinds.get(24)) == "5" and str(kinds.get(25)) == "2", f"Wrong Dead/Live Kind mapping: {kinds}"

        n_hole_rooms = conn.execute("SELECT COUNT(*) FROM tblSlab WHERE RoomIsHole=1").fetchone()[0]
        n_comp_holes = conn.execute("SELECT COUNT(*) FROM tblSlabHole WHERE SectID IS NULL").fetchone()[0]
        assert n_hole_rooms >= 1 and n_comp_holes == n_hole_rooms

        raw_name = conn.execute("SELECT CAST(ParaVal AS BLOB) FROM tblProjectPara WHERE ID=2").fetchone()[0]
        decoded = raw_name.decode("gbk")
        assert "合成综合回归测试楼" in decoded
    finally:
        conn.close()

    # Independent raw-IR validation (breaks tautological self-check!) + idNew mirror links
    idnew_issues = validate_ydb.check_idnew_mirror_links(out_ydb)
    assert idnew_issues == [], f"idNew mirror issues: {idnew_issues}"
    vrep = validate_ydb.roundtrip_verify_against_ir(out_ydb, ir)
    assert vrep["geom_errors"] == [], f"validate_ydb geom_errors: {vrep['geom_errors']}"
    assert len(vrep["stories"]) == 1
    assert vrep["stories"][0]["col_max_center_err_mm"] < 1.0
    assert vrep["stories"][0]["beam_sym_diff_pct"] < 1.0
    assert vrep["stories"][0]["wall_sym_diff_pct"] < 1.0


def test_pkpm_agent_pack_compiles_cleanly(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    model = model_core.build_normalized_model(ir)
    out_dir = tmp_path / "pkpm_pack"
    bundle = pkpm_agent_pack.export_pkpm_agent_bundle(model, out_dir)
    plugin_py = Path(bundle["plugin_main_py"])
    assert plugin_py.is_file()
    src = plugin_py.read_text(encoding="utf-8")
    tree = ast.parse(src, filename=str(plugin_py))
    compile(tree, str(plugin_py), "exec")


def test_yjk_api_driver_safe_base64_and_no_exec(tmp_path: Path):
    ir = make_comprehensive_test_ir()
    ir["project_meta"]["project_name"] = '含"""三引号与反斜杠\\测试工程'
    model = model_core.build_normalized_model(ir)
    out_py = tmp_path / "yjk_bridge.py"
    yjk_api_driver.export_standalone_yjk_script(model, out_py)
    src = out_py.read_text(encoding="utf-8")
    assert "exec(" not in src
    assert "base64" in src and "zlib" in src
    tree = ast.parse(src, filename=str(out_py))
    compile(tree, str(out_py), "exec")


def test_probe_env_dump_gbk_and_async(tmp_path: Path):
    fake_base = tmp_path / "Base.py"
    fake_base.write_bytes(
        'class PKPMClient:\n    """中文GBK文档注释"""\n    async def create_beam(self, x1, y1):\n        pass\n\ndef ping(host):\n    return True\n'.encode("gbk")
    )
    sig = probe_env.dump_pkpm_base_py_signatures(fake_base)
    assert sig["class_count"] == 1
    assert sig["classes"][0]["methods"][0]["name"] == "create_beam"
    assert sig["classes"][0]["methods"][0]["is_async"] is True
    assert sig["function_count"] == 1


def test_simple05_v12_speed_and_regression_if_present():
    s5_ir = REPO_ROOT / "outputs" / "simple05" / "simple05_FULL_EXACT_v12_ir.json"
    if not s5_ir.is_file():
        pytest.skip("Local outputs/simple05 dataset not present in this checkout")
    ir = json.loads(s5_ir.read_text(encoding="utf-8"))
    t0 = time.perf_counter()
    m = model_core.build_normalized_model(ir)
    dt = time.perf_counter() - t0
    assert dt < 8.0, f"model_core took {dt:.2f}s on simple05 (expected <8s)"
    assert all(st["height_mm"] > 0 for st in m["stories"]), "Zero-height phantom story detected!"
    assert len(m["stories"]) == 5
