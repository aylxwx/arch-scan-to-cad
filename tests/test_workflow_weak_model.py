#!/usr/bin/env python3
"""Adversarial tests simulating weak Agents / Chinese VLMs and verifying Dual-Gear zero regression."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from core import ir_normalizer
import audit_dxf
import cad_workflow
import preprocess
import validate_ir
from test_cad_pipeline import make_comprehensive_test_ir


def _run_py(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPTS_DIR / script), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=str(REPO_ROOT),
    )


def test_ir_normalizer_forgives_aliases_without_falsifying_grades():
    weak_ir = {
        "project_meta": {"project_name": "弱模型别名容错测试"},
        "materials": {
            "concrete": [{"scope": "全楼", "original_grade": "C30", "equiv_current": "C30"}],
            "rebar": [{"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360, "deprecated": False}],
        },
        "floors": [
            {
                "floor_id": "F02",
                "name": "二层结构平面",
                "sheet_modes": ["beam", "slab"],
                "grid": {
                    "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 6000}],
                    "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 6000}],
                },
                "columns": [
                    # Weak model shortcuts: grid as list, top-level b_mm/h_mm, all_longitudinal, string stirrup
                    {"id": "KZ1", "grid": ["1", "A"], "b_mm": 500, "h_mm": 500, "all_longitudinal": "8HRB400-20", "stirrup": "HPB235-8@100/200(2)"},
                    {"id": "KZ2", "grid": {"x": "2", "y": "A"}, "shape": "round", "d_mm": 600},
                    {"id": "KZ3", "grid": ["1", "B"], "b_mm": 500, "h_mm": 500},
                    {"id": "KZ4", "grid": ["2", "B"], "b_mm": 500, "h_mm": 500},
                ],
                "beams": [
                    # Weak model shortcuts: h orient, string stirrup, spans with from/to/left_top/bottom
                    {
                        "id": "KL1",
                        "axis_line": {"type": "h", "axis": "A", "from": "1", "to": "2"},
                        "b_mm": 300,
                        "h_mm": 600,
                        "stirrup": "HPB235-8@100/200(2)",
                        "top_continuous": "2HRB400-20",
                        "bottom_continuous": "3HRB400-20",
                        "spans": [{"from": "1", "to": "2", "left_top": "4HRB400-20", "bottom": "4HRB400-20", "right_top": "4HRB400-20"}],
                    },
                    {"id": "KL2", "axis_line": {"type": "h", "axis": "B", "from": "1", "to": "2"}, "b_mm": 300, "h_mm": 600, "stirrup": "UNKNOWN-8@200(2)", "bottom_continuous": "3HRB400-18"},
                    {"id": "KL3", "axis_line": {"type": "v", "axis": "1", "from": "A", "to": "B"}, "b_mm": 250, "h_mm": 500, "stirrup": "HPB235-8@100/200(2)", "top_continuous": "2HRB400-18", "bottom_continuous": "2HRB400-18"},
                    {"id": "KL4", "axis_line": {"type": "v", "axis": "2", "from": "A", "to": "B"}, "b_mm": 250, "h_mm": 500, "stirrup": "HPB235-8@100/200(2)", "top_continuous": "2HRB400-18", "bottom_continuous": "2HRB400-18"},
                ],
                "slabs": [
                    # Weak model shortcuts: list boundary_grids, h_mm, single 'bottom', 'ext' support_type
                    {"id": "B1", "boundary_grids": ["1", "2", "A", "B"], "h_mm": 120, "bottom": "HRB400-8@150", "negative_bars": [{"edge": "left", "support_type": "ext", "spec": "HRB400-10@150", "len_mm": 750}]}
                ],
            }
        ],
    }
    norm, log = ir_normalizer.normalize_ir(weak_ir)
    assert len(log) >= 8
    # UNKNOWN stirrup grade must NEVER be silently upgraded!
    assert norm["floors"][0]["beams"][1]["centralized"]["stirrup"]["grade"] == "UNKNOWN"
    rep = validate_ir.validate_ir(norm, strict_completeness=True)
    assert rep["passed"] is True, f"Normalized IR failed validate_ir: {rep['errors']}"


def test_anti_laziness_completeness_gates_catch_partial_conversion():
    # Build a 4x2 = 8 bay frame where a lazy weak model only entered 1 slab, skipped beams on half the columns, and wrote '其余同'
    ir = {
        "project_meta": {"project_name": "偷懒弱模型对抗样本"},
        "materials": {"rebar": [{"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360}]},
        "floors": [
            {
                "floor_id": "F02",
                "name": "二层结构平面",
                "sheet_modes": ["beam", "slab"],
                "grid": {
                    "x_axes": [{"label": str(i), "coord_mm": (i - 1) * 6000} for i in range(1, 6)],
                    "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 6000}, {"label": "C", "coord_mm": 12000}],
                },
                "columns": [
                    {"id": f"KZ_{x}_{y}", "kind": "frame_column", "grid_pos": {"x": str(x), "y": y}, "section": {"b_mm": 500, "h_mm": 500}}
                    for x in range(1, 6) for y in ("A", "B", "C")
                ],
                "beams": [
                    # Only enclose the bottom-left 1 bay + outer frame, leaving middle columns orphaned!
                    {"id": "KL1", "axis_line": {"type": "horizontal", "axis": "A", "from": "1", "to": "5"}, "centralized": {"b_mm": 300, "h_mm": 600}},  # Missing rebar!
                    {"id": "KL2", "axis_line": {"type": "horizontal", "axis": "C", "from": "1", "to": "5"}, "centralized": {"b_mm": 300, "h_mm": 600, "top_continuous": "2HRB400-20"}},
                    {"id": "KL3", "axis_line": {"type": "vertical", "axis": "1", "from": "A", "to": "C"}, "centralized": {"b_mm": 300, "h_mm": 600, "top_continuous": "2HRB400-20"}},
                    {"id": "KL4", "axis_line": {"type": "vertical", "axis": "5", "from": "A", "to": "C"}, "centralized": {"b_mm": 300, "h_mm": 600, "top_continuous": "其余同KL3..."}},
                ],
                "slabs": [
                    # Only 1 bay out of 8 covered (12.5%!) AND missing bottom rebar!
                    {"id": "B1", "kind": "cast_in_place", "thickness_mm": 120, "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]}}
                ],
            }
        ],
    }
    rep = validate_ir.validate_ir(ir, strict_completeness=True)
    assert rep["passed"] is False
    codes = {e["code"] for e in rep["errors"]}
    assert "LAZY_PLACEHOLDER_DETECTED" in codes
    assert "SLAB_COVERAGE_LOW" in codes
    assert "ORPHAN_COLUMN_NO_BEAM" in codes
    assert "BEAM_MISSING_REBAR" in codes
    assert "SLAB_MISSING_REBAR" in codes
    # Verify missing bays are pinpointed!
    cov_err = next(e for e in rep["errors"] if e["code"] == "SLAB_COVERAGE_LOW")
    assert "2~3/" in cov_err["message"] or "3~4/" in cov_err["message"]


def test_preprocess_eco_prune_blank_ruler_and_vector_extract(tmp_path: Path):
    # Create a 2400x1200 synthetic sheet: left half has dense drawing lines, right half is completely blank margin!
    img = Image.new("RGB", (2400, 1200), (255, 255, 255))
    dr = ImageDraw.Draw(img)
    for x in range(80, 1100, 80):
        dr.line([(x, 80), (x, 1120)], fill=(20, 20, 20), width=3)
    for y in range(80, 1120, 80):
        dr.line([(80, y), (1100, y)], fill=(20, 20, 20), width=3)
    scan_p = tmp_path / "sheet.png"
    img.save(scan_p)

    tiles_dir = tmp_path / "tiles"
    res = _run_py(
        "preprocess.py", "tiles", str(scan_p),
        "--out", str(tiles_dir), "--cols", "4", "--rows", "2",
        "--overlap", "0.05", "--budget", "eco", "--prune-blank", "--with-ruler",
    )
    assert res.returncode == 0, res.stderr
    manifest = json.loads((tiles_dir / "tiles_manifest.json").read_text(encoding="utf-8"))
    pruned = [t for t in manifest if t["status"] == "pruned_blank"]
    active = [t for t in manifest if t["status"] == "active"]
    assert len(pruned) >= 2, f"Expected right-half blank margin tiles to be pruned, got {manifest}"
    assert len(active) >= 2
    for t in active:
        assert max(t["saved_px"]) <= 1400, f"eco budget must cap tile <= 1400px, got {t['saved_px']}"
        assert Path(t["path"]).is_file()


def test_two_phase_hard_gated_workflow_and_csv_shards_end_to_end(tmp_path: Path):
    work = tmp_path / "work"
    # 1. init -> state AWAITING_ALIGNMENT
    r_init = _run_py("cad_workflow.py", "init", "--work-dir", str(work))
    assert r_init.returncode == 0

    # 2. Attempting to assemble or render BEFORE alignment MUST be physically blocked (exit 10)!
    r_blk_a = _run_py("cad_workflow.py", "assemble", "--work-dir", str(work))
    assert r_blk_a.returncode == cad_workflow.EXIT_LOCK_ALIGNMENT

    # 3. Confirm alignment (unlocks Lock A)
    r_al = _run_py(
        "cad_workflow.py", "confirm-alignment", "--work-dir", str(work),
        "--scope", "all", "--elements", "beam,slab", "--text-mode", "adaptive", "--slab-mode", "full",
    )
    assert r_al.returncode == 0

    # 4. Register 2 active tiles + 1 pruned blank tile
    t_man = tmp_path / "tiles_manifest.json"
    t_man.write_text(json.dumps([
        {"tile_id": "T_r1c1", "status": "active", "path": "T_r1c1.jpg"},
        {"tile_id": "T_r1c2", "status": "active", "path": "T_r1c2.jpg"},
        {"tile_id": "T_r1c3", "status": "pruned_blank", "path": None},
    ]), encoding="utf-8")
    assert _run_py("cad_workflow.py", "register-tiles", "--work-dir", str(work), "--floor", "F02", "--tiles-manifest", str(t_man)).returncode == 0

    # 5. Save meta & 0mm-closed grid
    meta_f = tmp_path / "meta.json"
    meta_f.write_text(json.dumps({
        "project_meta": {"project_name": "弱模型托管全闭环测试楼", "input_mode": "struct_only", "design_date": "2002-05", "structural_system_cn": "框架结构"},
        "materials": {
            "concrete": [{"scope": "梁板柱", "original_grade": "C30", "equiv_current": "C30"}],
            "rebar": [
                {"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210, "deprecated": True},
                {"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360, "deprecated": False},
            ],
        },
        "story_table": {"stories": [{"story": "2", "struct_elev_m": 3.6, "story_height_m": 3.6, "column_concrete": "C30", "beam_slab_concrete": "C30"}]},
    }, ensure_ascii=False), encoding="utf-8")
    assert _run_py("cad_workflow.py", "save-meta", "--work-dir", str(work), "--file", str(meta_f)).returncode == 0

    grid_f = tmp_path / "grid.json"
    grid_f.write_text(json.dumps({
        "floor_id": "F02", "name": "二层结构平面", "elevation_m": 3.6, "sheet_modes": ["beam", "slab"],
        "grid": {
            "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 6000}],
            "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 6000}],
            "closure_check": {"x_total_mm": 6000, "y_total_mm": 6000},
        },
    }, ensure_ascii=False), encoding="utf-8")
    assert _run_py("cad_workflow.py", "save-grid", "--work-dir", str(work), "--floor", "F02", "--file", str(grid_f)).returncode == 0

    # 6. Feed flat CSV shards for T_r1c1 (including an intentional doubt on one beam!)
    cols_csv = tmp_path / "cols.csv"
    cols_csv.write_text(
        "id,kind,x,y,dx_mm,dy_mm,shape,b_mm,h_mm,diameter_mm,rebar_all,stirrup,doubt\n"
        "KZ1,frame_column,1,A,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),\n"
        "KZ2,frame_column,2,A,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),\n"
        "KZ3,frame_column,1,B,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),\n"
        "KZ4,frame_column,2,B,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),\n",
        encoding="utf-8",
    )
    assert _run_py("cad_workflow.py", "add-shard", "--work-dir", str(work), "--floor", "F02", "--category", "columns", "--tile", "T_r1c1", "--file", str(cols_csv)).returncode == 0

    beams_csv = tmp_path / "beams.csv"
    beams_csv.write_text(
        "id,kind,orient,axis,from,to,offset_mm,b_mm,h_mm,stirrup,top_cont,bot_cont,side_rebar,spans_spec,doubt\n"
        'KL1,rc_frame_beam,h,A,1,2,0,300,600,HPB235-8@100/200(2),2HRB400-20,3HRB400-20,,"1-2:L=4HRB400-20|M=3HRB400-20|R=4HRB400-20",核实右支座是否为4根20\n'
        "KL2,rc_frame_beam,h,B,1,2,0,300,600,HPB235-8@100/200(2),2HRB400-20,3HRB400-20,,,\n"
        "KL3,rc_frame_beam,v,1,A,B,0,250,550,HPB235-8@100/200(2),2HRB400-18,2HRB400-18,,,\n"
        "KL4,rc_frame_beam,v,2,A,B,0,250,550,HPB235-8@100/200(2),2HRB400-18,2HRB400-18,,,\n",
        encoding="utf-8",
    )
    assert _run_py("cad_workflow.py", "add-shard", "--work-dir", str(work), "--floor", "F02", "--category", "beams", "--tile", "T_r1c1", "--file", str(beams_csv)).returncode == 0

    slabs_csv = tmp_path / "slabs.csv"
    slabs_csv.write_text(
        "id,kind,x0,x1,y0,y1,h_mm,elev_off_m,bot_x,bot_y,top_x,top_y,free_edges,neg_bars,doubt\n"
        'B1,cast_in_place,1,2,A,B,120,0,HPB235-8@150,HPB235-8@150,,,,"left:ext:HPB235-10@150:700;right:ext:HPB235-10@150:700;top:ext:HPB235-10@150:700;bottom:ext:HPB235-10@150:700",\n',
        encoding="utf-8",
    )
    assert _run_py("cad_workflow.py", "add-shard", "--work-dir", str(work), "--floor", "F02", "--category", "slabs", "--tile", "T_r1c1", "--file", str(slabs_csv)).returncode == 0

    # 7. Trying to assemble while T_r1c2 is still unread MUST block (exit 12)!
    assert _run_py("cad_workflow.py", "assemble", "--work-dir", str(work)).returncode == cad_workflow.EXIT_LOCK_UNREAD_TILES

    # Mark T_r1c2 empty confirmed -> now blocked by blocking doubt (exit 13)!
    assert _run_py("cad_workflow.py", "mark-tile-empty", "--work-dir", str(work), "--floor", "F02", "--tile", "T_r1c2", "--reason", "图签说明区无构件").returncode == 0
    assert _run_py("cad_workflow.py", "assemble", "--work-dir", str(work)).returncode == cad_workflow.EXIT_LOCK_BLOCKING_DOUBTS

    # Resolve doubt -> now blocked by Lock B understanding dossier signoff (exit 11)!
    assert _run_py("cad_workflow.py", "resolve-doubt", "--work-dir", str(work), "--id", "DOUBT-001", "--resolution", "用户已核实确为4HRB400-20").returncode == 0
    assert _run_py("cad_workflow.py", "assemble", "--work-dir", str(work)).returncode == cad_workflow.EXIT_LOCK_UNDERSTANDING

    # Build Understanding Dossier & verify its contents
    r_dos = _run_py("cad_workflow.py", "build-dossier", "--work-dir", str(work))
    assert r_dos.returncode == 0
    dossier_txt = (work / "02_understanding_dossier.md").read_text(encoding="utf-8")
    assert "原图完全理解与构件清点确认书" in dossier_txt
    assert "100.0%" in dossier_txt
    assert "2/2" in dossier_txt

    # render_dxf --session MUST still block BEFORE confirm-understanding!
    dummy_ir = tmp_path / "dummy_ir.json"
    dummy_ir.write_text(json.dumps(make_comprehensive_test_ir(), ensure_ascii=False), encoding="utf-8")
    assert _run_py("render_dxf.py", str(dummy_ir), "--out", str(tmp_path / "blocked.dxf"), "--session", str(work / "00_session.json")).returncode == 11

    # Confirm understanding -> assemble -> render_dxf --session -> 15-gate audit ALL PASS!
    assert _run_py("cad_workflow.py", "confirm-understanding", "--work-dir", str(work)).returncode == 0
    out_ir = tmp_path / "final_ir.json"
    r_asm = _run_py("cad_workflow.py", "assemble", "--work-dir", str(work), "--out", str(out_ir))
    assert r_asm.returncode == 0, r_asm.stdout + r_asm.stderr

    out_dxf = tmp_path / "final_out.dxf"
    r_ren = _run_py("render_dxf.py", str(out_ir), "--out", str(out_dxf), "--session", str(work / "00_session.json"))
    assert r_ren.returncode == 0, r_ren.stderr
    aud = audit_dxf.audit_dxf(str(out_dxf), scale=100.0)
    assert aud["passed"] is True, f"Assembled DXF audit failed: {aud['failures']}"


def test_structural_closure_and_full_neg_bars_gates():
    base_ir = {
        "project_meta": {"project_name": "结构交圈与完整负筋门禁测试", "slab_mode": "full"},
        "materials": {"rebar": [{"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210}]},
        "floors": [
            {
                "floor_id": "F02",
                "name": "二层结构平面",
                "sheet_modes": ["beam", "slab"],
                "grid": {
                    "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 4000}, {"label": "3", "coord_mm": 8000}],
                    "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 4000}],
                },
                "beams": [
                    {"id": "L1", "axis_line": {"type": "horizontal", "axis": "A", "from": "1", "to": "3"}, "centralized": {"b_mm": 250, "h_mm": 400, "top_continuous": "2HPB235-12"}},
                    {"id": "L2", "axis_line": {"type": "horizontal", "axis": "B", "from": "1", "to": "3"}, "centralized": {"b_mm": 250, "h_mm": 400, "top_continuous": "2HPB235-12"}},
                    {"id": "L3", "axis_line": {"type": "vertical", "axis": "1", "from": "A", "to": "B"}, "centralized": {"b_mm": 250, "h_mm": 400, "top_continuous": "2HPB235-12"}},
                    {"id": "L4_MID", "axis_line": {"type": "vertical", "axis": "2", "from": "A", "to": "B"}, "centralized": {"b_mm": 250, "h_mm": 400, "top_continuous": "2HPB235-12"}},
                    # Omit vertical beam on Axis 3 -> right edge of B2 unsupported!
                ],
                "slabs": [
                    # Merged mega-slab across L4_MID + overlapping duplicate + missing negative bars!
                    {"id": "B_MEGA", "kind": "cast_in_place", "boundary_grids": {"x": ["1", "3"], "y": ["A", "B"]}, "thickness_mm": 100, "bottom_x": "HPB235-8@200", "bottom_y": "HPB235-8@200"},
                    {"id": "B_DUP", "kind": "cast_in_place", "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]}, "thickness_mm": 100, "bottom_x": "HPB235-8@200", "bottom_y": "HPB235-8@200"},
                ],
            }
        ],
    }
    rep_bad = validate_ir.validate_ir(base_ir, strict_completeness=True)
    assert rep_bad["passed"] is False
    bad_codes = {e["code"] for e in rep_bad["errors"]}
    assert "SLAB_OVERLAP_COLLISION" in bad_codes
    assert "SLAB_SLICED_BY_BEAM_OR_WALL" in bad_codes
    assert "SLAB_EDGE_UNSUPPORTED" in bad_codes
    assert "SLAB_FULL_MISSING_NEG_BAR" in bad_codes

    # Fix framing (add L5 on Axis 3), split B_MEGA into B1 + B2, share one interior bar on L4_MID
    base_ir["floors"][0]["beams"].append(
        {"id": "L5", "axis_line": {"type": "vertical", "axis": "3", "from": "A", "to": "B"}, "centralized": {"b_mm": 250, "h_mm": 400, "top_continuous": "2HPB235-12"}}
    )
    base_ir["floors"][0]["slabs"] = [
        {
            "id": "B1", "kind": "cast_in_place", "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]}, "thickness_mm": 100,
            "bottom_x": "HPB235-8@200", "bottom_y": "HPB235-8@200",
            "negative_bars": [
                {"edge": "left", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
                {"edge": "right", "support_type": "interior", "spec": "HPB235-8@200", "left_mm": 700, "right_mm": 700},
                {"edge": "top", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
                {"edge": "bottom", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
            ],
        },
        {
            "id": "B2", "kind": "cast_in_place", "boundary_grids": {"x": ["2", "3"], "y": ["A", "B"]}, "thickness_mm": 100,
            "bottom_x": "HPB235-8@200", "bottom_y": "HPB235-8@200",
            # Note: 'left' edge shares B1's interior bar across Axis 2 (L4_MID) without duplicating!
            "negative_bars": [
                {"edge": "right", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
                {"edge": "top", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
                {"edge": "bottom", "support_type": "exterior", "spec": "HPB235-8@200", "len_mm": 700},
            ],
        },
    ]
    rep_ok = validate_ir.validate_ir(base_ir, strict_completeness=True)
    assert rep_ok["passed"] is True, f"Fixed IR failed: {rep_ok['errors']}"


def test_fast_track_build_dossier_from_ir_zero_regression(tmp_path: Path):
    # Gear 2 (Antigravity + Neon Fast-Track): generate dossier directly from a whole IR in 1 command!
    ir_p = tmp_path / "fast_ir.json"
    ir_p.write_text(json.dumps(make_comprehensive_test_ir(), ensure_ascii=False), encoding="utf-8")
    dos_p = tmp_path / "fast_dossier.md"
    r = _run_py("cad_workflow.py", "build-dossier", "--from-ir", str(ir_p), "--out", str(dos_p))
    assert r.returncode == 0, r.stderr
    txt = dos_p.read_text(encoding="utf-8")
    assert "合成综合回归测试楼" in txt
    assert "直通模式" in txt
