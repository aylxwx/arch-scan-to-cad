---
name: arch-scan-to-cad
description: >-
  Convert legacy scanned or photographed Chinese architectural and structural
  blueprints (PDF/images) into standardized 22G101 AutoCAD+TSSD/YJK-compatible
  DXF drawings plus P1.5 code-evolution and arch-vs-struct diff audit reports.
  Use when digitizing, redrafting, verifying, or auditing old structural/architectural
  drawings, or when extending an existing building to additional floors.
---

# Arch-Scan-to-CAD Production Skill (22G101 + TSSD/YJK)

An LLM-First, deterministic-shell workflow for turning legacy Chinese blueprints (1980s–2000s scans, blueprints, or phone photos) into production-grade AutoCAD + 探索者 TSSD `.dxf` drawings and engineering audit reports.

---

## Core Safety Red Lines (Non-Negotiable)

1. **Understand-Then-Redraw, NEVER Trace (`ADR-009`)**: ALWAYS comprehend the structural mechanics, load paths, and member geometry first, then **regenerate cleanly under the latest `22G101` Pingfa + 探索者 TSSD drafting conventions**. Drawing expression MAY differ from 1980s–2000s drafting habits (e.g., translating traditional elevations to `22G101-1` Pingfa + in-situ section overrides, standard `22G101` column schedules + `COLU_DIM` eccentricities, bottom/top rebar layer separation, dropped-slab `DOTS` hatch, default-thickness omission, clean `GB/T 50105` precast slab diagonals, `3+3` red additional stirrups), while **engineering substance** (exact geometry, load paths, original rebar grades/counts/diameters, original concrete/masonry grades) remains **100% faithful**.
2. **Historical Material Faithfulness**: NEVER silently upgrade obsolete grades (`HPB235 → HPB300`, `HRB335 → HRB400`, `200# → C20`, `300# → C30`). Preserve literal original grades (`HPB235` = `%%130`, `HRB335` = `%%131`, `200# ≈ C18`, `300# ≈ C28`) and print a prominent red disclaimer box on EVERY sheet.
3. **Zero Fabrication**: NEVER invent missing/occluded rebar, sections, or missing sheets. Tag every low-confidence or missing item into `review_items` (`CHECK_REVIEW` revcloud layer) and `missing_sheet_refs`.
4. **Cross-Device Portability**: NEVER hardcode machine-local absolute paths in committed scripts or docs. Use CLI arguments or relative paths; keep raw PDFs/DXFs/outputs under git-ignored `outputs/` / `data/`.

---

## 4-Gate Interactive Workflow (`/grill-me` Standard)

Never blindly redraft an entire building in one shot. Confirm engineering choices with the designer at 4 checkpoints:

### Gate ①: General Notes (`结施1`) & Code-Comparison Baseline
1. Inspect raw PDFs with `scripts/preprocess.py inspect` (check native embedded image pixels vs PDF page size to avoid A4-container DPI traps).
2. Render `结施1` (and `建施1` / `建施3 门窗表`) with `scripts/preprocess.py render` + `crop` (use `--enhance blueprint` for blue-line scans, `--enhance shadow` for phone photos).
3. Extract design year, seismic parameters, concrete/rebar/masonry grades, and `QL`/`GZ` detail rebar by 1:1 zooming ambiguous symbols.
4. Confirm with designer: appraisal code class (**A / B / C 类** per `GB 55021`/`GB 50023`) and any literal-vs-suspected-typo notes.

### Gate ②: Grid System & 0mm Mathematical Closure
1. Crop all 4 axis strips (`scripts/preprocess.py axis-bands`) to read bay dimensions and total lengths.
2. Verify **exact 0mm closure** (`sum(bays) == total_length`) in both X and Y, including seismic-joint double axes (e.g. 360mm) and north/south staggered axes.
3. Confirm with designer: symmetry expansion (expand omitted symmetric wings fully unless asymmetric walls/beams exist).

### Gate ③: Member Reading, Calibration & Arch-vs-Struct Audit
1. **Pixel-Calibrate Wall Thicknesses & Offsets**: Measure actual wall pixel widths on the beam/wall plan calibrated against outer grid anchors. Distinguish `370mm` walls (typically `250mm` outer / `120mm` inner offset = `±65mm`) vs `240mm` walls, and size every `GZ` (`370×370`, `370×240`, `240×240`) to match!
2. **Audit Door/Window Openings from Arch Drawings**: Read `门窗表` + corresponding floor `建施` plan for exact opening widths (`C1~C8`, `M1~M5`, `FHM`) and verify openings never intersect abutting transverse walls.
3. **Mandatory GZ & Wall Overlay Audit**: Before drawing CAD, project all modeled `columns` (`GZ`/`KZ`) and `walls` back onto the calibrated original scan image as green boxes and visually inspect! This catches missed off-axis `GZ` (window jambs, lintel beam piers, elevator dividers, secondary beam supports) and false extra columns/walls in seconds.
4. **Audit Real Slab Supports & Beam-Avoiding Negative Bar Labels**: Every slab panel boundary and negative bar MUST terminate on a REAL wall or beam (NEVER leave a negative bar floating in mid-air!). Place every negative-bar spec (`Φ8@200`, `Φ12@200`) and `(orig_tag)` cleanly on **ONE clear side** of the support beam/wall (`>= 240mm` from centerline), NEVER centered on top of the beam/wall lines.
5. **P1.5 Full-Building Arch-vs-Struct & Internal-Contradiction Audit**: Compare `建施` vs `结施` column grids, heavy partition walls without supporting beams, dropped-slab depths vs architectural build-up, asymmetric rooms, AND multi-floor internal defects:
   - Staircase detail sheet numbers (`T1`/`T2`) vs actual staircase bay axes & dimensions;
   - Cantilever beam elevation rebar vs its own adjacent cross-section `1-1` rebar;
   - Precast `YKB` plank nominal span (`36`/`45`/`60`) vs actual axis-to-axis bay distance across floors (`YKB36-46` in a `4500mm` bay = 900mm short typo!);
   - Upper-floor wing setback / parapet boundaries (`建施` roof termination vs `结施` parapet outline), top-story sudden height jumps, and RC frame column downgrades to `GZ` (whip-effect weak top stories);
   - Seismic-joint double walls sharing a monolithic strip footing (`不兼沉降缝`) combined with general-notes soil-softening warnings;
   - Footnotes below legacy hand-tabulated steel schedules omitting corbels or columns (`挑耳筋/柱筋未作统计`);
   - Roof penthouse/machine-room total area vs 30% roof-area seismic threshold, printed-total typos (`6000→9000`), and cross-sheet elevation conflicts (`24.300` vs `24.100`);
   - Handwritten field modification notes & X-marks on original blueprints, plus missing-sheet index chains (`结施 24~48`) and phone-photo folded-corner occlusions;
   - Symmetric strip footing widths (`J5` vs `J4`) across mirrored wings on Foundation plans (`floor_type="foundation"`).
   Capture side-by-side blueprint crops for every finding in the HTML report.

### Gate ④: Deterministic Validation, DXF Generation & 4-Layer Pre-Delivery Verification
Run the thin deterministic toolchain (`.venv\Scripts\python.exe`):
```powershell
# 1. Hard validate IR (0mm grid closure + rebar/legacy-grade faithfulness + GZ-wall flush + shapely slab-support & foundation/pile check)
.\.venv\Scripts\python.exe scripts\validate_ir.py outputs\<case>\<case>_full_ir.json --out outputs\<case>\validation_report.json

# 2. Generate combined + split TSSD/YJK-compatible DXF (supports foundation/piles + standard floors + right-panel custom_tables)
.\.venv\Scripts\python.exe scripts\render_dxf.py outputs\<case>\<case>_full_ir.json --out outputs\<case>\<case>_FULL_22G101_vN.dxf --split-sheets --preview-dir outputs\<case>\previews_vN

# 3. Generate self-contained P1.5 HTML + Markdown audit report
.\.venv\Scripts\python.exe scripts\render_report.py outputs\<case>\<case>_full_ir.json --out-md outputs\<case>\<case>_FULL_report.md --out-html outputs\<case>\<case>_FULL_report.html
```

**Mandatory 4-Layer Self-Audit Before Delivering to User**:
1. **`validate_ir.py` exits 0**: `errors == 0`, `GRID_CLOSURE_OK` on all floors, `GZ_WALL_FLUSH_OK` on all floors (0mm flush masonry tie-columns), `FOUNDATION_OK` on foundation/piles, `SLAB_SUPPORTS_OK` on all slab floors.
2. **Programmatic DXF Entity Check**: Verify `100%` of `TEXT` entities across combined + ALL split sheets have `(halign=0, valign=0)` and `width=0.7`; `0` unclosed `WALL`/`BEAM`/`FND_STRIP`/`FND_ISO`/`FND_PILE`/`FND_BEAM`/`COLU`/`COLU_GZ` polylines; `100%` of `SLAB_REIN_BOT` & `SLAB_REIN_TOP` are `LWPOLYLINE` with `const_width=50.0`; `0` zero-length mirrored negative bars; and 100% consistent diff-code cross-references between sheet footnotes and the P1.5 report.
3. **Scan Overlay Check**: Verify green-box column/GZ/pile-cap overlay on calibrated original blueprint shows zero missed/extra members.
4. **High-DPI Zoom Visual Audit**: Render and inspect zoomed PNGs of:
   - Foundation stepped strip unions (`J1~J7` / `1-1~8-8` flush perimeters), merged twin/eccentric/circular isolated footings (`J-3`/`J-4'`), precast pile caps (`KZJ`/`FND_PILE`), raft pads, and foundation beams;
   - Angled/45° wall corners, beam L-corner miters, Tier-1-to-Tier-2 outer-face flush snaps, & LL-style flush door/window openings (`240mm` & `370mm`);
   - Dense beam Pingfa zones (lobbies, cantilevers, bracketed dual-member overrides, vertical beams, `3+3` red `BEAM_ADD` ticks, `[待补:缺结施XX]` tags);
   - Exterior, interior, cantilever, and narrow-bay `cross_slab_bars` slab reinforcement (verifying specs sit cleanly on ONE side clear of beams/walls and nearby bottom bars!).

---

## Reference Documentation (Progressive Disclosure)

- **AutoCAD + TSSD + `ezdxf` Pitfalls & Exact Drafting Specs** (READ before editing `render_dxf.py` or authoring new IR builders): [autocad-tssd-pitfalls.md](./references/autocad-tssd-pitfalls.md)
- **Repository Domain Knowledge**:
  - `docs/knowledge/cad-ezdxf-tssd-spec.md` — Full TSSD/YJK layer table, styles, and real-template benchmarks
  - `docs/knowledge/design-codes-evolution.md` — Historical-to-modern Chinese code mapping (A/B/C classes, `200#/300#`, `HPB235/HRB335`)
  - `docs/knowledge/drafting-22g101-mapping.md` — Traditional detail / `03G101` → `22G101` translation rules
  - `docs/knowledge/ir-schema-v0.1.md` — Structural semantic IR schema
  - `docs/knowledge/vision-preprocessing-playbook.md` — PDF pixel decoding, dewarping, and denoising strategies
