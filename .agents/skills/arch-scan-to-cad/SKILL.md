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

### Gate ①: General Notes (`结施1`), Catalog Missing-Sheet Reconnaissance & Code-Comparison Baseline
1. Inspect raw PDFs with `scripts/preprocess.py inspect` (check native embedded image pixels vs PDF page size to avoid A4-container DPI traps).
2. Render `目录`, `结施1`, and `建施1` / `建施门窗表` with `scripts/preprocess.py render` + `crop` (use `--enhance blueprint` for blue-line scans, `--enhance shadow` for phone photos). Immediately audit **drawing catalog vs surviving sheets** to establish the complete `missing_sheet_refs` chain (`[待补:缺结施XX]`) — NEVER fabricate missing beam/column/stair details.
3. Extract design year, seismic parameters, concrete/rebar/masonry grades (including pre-1989 `100#/200#/300#` concrete grades — preserve literally and warn against `C10/C20/C30` substitution!), and `QL`/`GZ` detail rebar by 1:1 zooming ambiguous symbols.
4. Confirm with designer: appraisal code class (**A / B / C 类** per `GB 55021`/`GB 50023`) and any literal-vs-suspected-typo notes.

### Gate ②: Grid System, Fractional Axes & 0mm Mathematical Closure
1. Crop all 4 axis strips (`scripts/preprocess.py axis-bands`) to read bay dimensions, GB/T 50105 stacked fractional axes (`1/4`, `1/K`, `2/F`, `1/L`), and total lengths.
2. Verify **exact 0mm closure** (`sum(bays) == total_length`) in both X and Y, including seismic/settlement-joint double axes (e.g. `120mm` / `300mm` / `360mm`) and north/south staggered or podium/annex sub-grids.
3. Confirm with designer: symmetry expansion (expand omitted symmetric wings fully unless asymmetric walls/beams exist).

### Gate ③: Member Reading, Co-Eccentricity Calibration & Arch-vs-Struct Audit
1. **Pixel-Calibrate Wall Thicknesses & `GZ` Flush Envelopes**: Measure actual wall pixel widths on the beam/wall plan calibrated against outer grid anchors. Distinguish `370mm` walls (typically `250mm` outer / `120mm` inner offset = `±65mm`) vs `240mm` walls, and size every `GZ` (`370×370`, `370×240`, `240×240`) to match with **0mm flush envelope**.
2. **Calibrate Frame Column & Beam Co-Eccentricity (`边梁/走道梁外皮齐柱外皮`)**:
   - NEVER leave eccentric RC columns centered (`b/2, h/2`) AND NEVER leave exterior perimeter or corridor frame beams centered (`offset_mm = 0`) when the columns on that axis are eccentric!
   - Read exact `west_mm/east_mm/south_mm/north_mm` across **EVERY story step-down** (`1~7F → 8~9F → RF → MR`) from plan outer dims (`250`/`225`), frame elevations (`K1L1~3`/`K2L1~4`/`K6L1`), penthouse plans, AND pixel-width checks on scans.
   - Set matching `offset_mm = ±(col_outer - 0.5*b)` on ALL exterior facade beams, protruding stairwell exterior spans (splitting cleanly at the transition column with `hide_label: True` on the continuation segment), and central corridor beams — cross-verified by `YKB` bay-length asymmetry (e.g., `l=3230/3255` vs interior `3130`) and `建施` wall-column flush lines!
   - Annotate representative eccentric axes via compact linear dimensions (`TSSD_CDIM_100`, `COLU_DIM`).
3. **Audit Door/Window Openings from Arch Drawings**: Read `门窗表` + corresponding floor `建施` plan for exact opening widths (`C1~C8`, `M1~M5`, `FHM`) and verify openings never intersect abutting transverse walls.
4. **Mandatory Column/GZ/Wall Overlay Audit**: Before drawing CAD, project all modeled `columns` (`GZ`/`KZ`), `walls`, and `pile_caps` back onto the calibrated original scan image as green boxes and visually inspect! This catches missed off-axis `GZ` (window jambs, lintel beam piers, elevator dividers, secondary beam supports), wrong column widths, and false extra members in seconds.
5. **Audit Real Slab Supports & Beam-Avoiding Negative Bar Labels**: Every slab panel boundary and negative bar MUST terminate on a REAL wall or beam (NEVER leave a negative bar floating in mid-air!). Place every negative-bar spec (`Φ8@200`, `Φ12@200`) and `(orig_tag)` cleanly on **ONE clear side** of the support beam/wall (`>= 240mm` from centerline), NEVER centered on top of the beam/wall lines.
6. **P1.5 Full-Building Arch-vs-Struct & Internal-Contradiction Audit**: Compare `建施` vs `结施` column grids, heavy partition walls without supporting beams, dropped-slab depths vs architectural build-up, asymmetric rooms, AND multi-floor internal defects:
   - **Precast Pile Count Verification**: Manually count EVERY drawn pile per cap (`KZJ1~N`) vs the original drawing's printed total (catches classic `221 vs 222` hand-count discrepancies!);
   - **Bracketed Multi-Floor Detail Disambiguation & Floor Exceptions**: Disambiguate parenthesized beam elevations (`K1L1(K1L1a)`, `K2L3(K2L3a) 无⑧筋`) strictly per floor (`ADR-006` 1-floor-per-sheet!) and catch floor-specific heavy-load rooms (`6F` X-ray `h=120`) or single-floor openings (`仅九层楼面有`);
   - Staircase detail sheet numbers (`T1`/`T2`) vs actual staircase bay axes & dimensions;
   - Cantilever beam elevation rebar vs its own adjacent cross-section `1-1` rebar;
   - Precast `YKB` plank nominal span (`36`/`45`/`60`) vs actual axis-to-axis bay distance across floors (`YKB36-46` in a `4500mm` bay = 900mm short typo!);
   - Upper-floor wing setback / parapet boundaries (`建施` roof termination vs `结施` parapet outline), top-story sudden height jumps, and RC frame column downgrades to `GZ` (whip-effect weak top stories);
   - Seismic-joint double walls sharing a monolithic strip footing (`不兼沉降缝`) or undersized settlement joints (`120mm`) combined with general-notes soil-softening warnings;
   - Footnotes below legacy hand-tabulated steel schedules omitting corbels or columns (`挑耳筋/柱筋未作统计`);
   - Roof penthouse/machine-room total area vs 30% roof-area seismic threshold, printed-total typos (`6000→9000`), systematic copied-span typos across stacked elevations (`B~C 3300 vs 3900`), and cross-sheet elevation/drainage-slope conflicts (`4.170` struct vs `4.180` 1% slope, `24.300` vs `24.100`, sloped roof ridge/eave heights);
   - Handwritten field modification notes & X-marks on original blueprints (e.g., lowered cantilever ground-beam tops, added trench openings, "防空洞" site warnings), misapplied live-load/door-window tables from sibling buildings, missing-sheet index chains (`结施 24~50`), and phone-photo folded-corner occlusions;
   - Symmetric strip footing widths (`J5` vs `J4`) and inverted-T column strip footings (`TJ1/TJ2` + `JZL` rib beams + cantilevered ground beams) on Foundation plans (`floor_type="foundation"`).
   - **22G101-1 §4.2.4 & General-Note Fidelity**: Annotate symmetric intermediate beam supports ONCE (one side only) to prevent span label clutter; verify non-default general-note rules such as **`4Φ8@50` (`count_each_side=4`)** additional stirrups instead of defaulting to `3+3`; explicitly declare `free_edges` (`["top"]`, `["top","left","right"]`) on every 3-sided supported landing/balcony/canopy so free slab edges NEVER lack boundary lines (`SLAB_EDGE`)!
   Capture side-by-side blueprint crops for every finding in the HTML report.

### Gate ④: Deterministic Validation, DXF Generation & 4-Layer Pre-Delivery Verification
Run the thin deterministic toolchain (`.venv\Scripts\python.exe`):
```powershell
# 1. Hard validate IR (0mm grid closure + legacy-grade faithfulness + GZ-wall flush + BEAM_OUTSIDE_COLUMN + shapely slab-support & foundation/pile check)
.\.venv\Scripts\python.exe scripts\validate_ir.py outputs\<case>\<case>_full_ir.json --out outputs\<case>\validation_report.json

# 2. Generate combined + split TSSD/YJK-compatible DXF (supports piles/foundation + standard floors + right-panel custom_tables)
.\.venv\Scripts\python.exe scripts\render_dxf.py outputs\<case>\<case>_full_ir.json --out outputs\<case>\<case>_FULL_22G101_vN.dxf --split-sheets --preview-dir outputs\<case>\previews_vN

# 3. Generate self-contained P1.5 HTML + Markdown audit report (includes Chapter 5 missing-sheet audit table)
.\.venv\Scripts\python.exe scripts\render_report.py outputs\<case>\<case>_full_ir.json --out-md outputs\<case>\<case>_FULL_report.md --out-html outputs\<case>\<case>_FULL_report.html
```

**Mandatory 4-Layer Self-Audit Before Delivering to User**:
1. **`validate_ir.py` exits 0**: `errors == 0`, `GRID_CLOSURE_OK` on all floors, `GZ_WALL_FLUSH_OK` on all masonry floors, **`FRAME_BEAM_COL_CONTAINED_OK`** (`0` `BEAM_OUTSIDE_COLUMN` errors on all frame floors!), `FOUNDATION_OK` on foundation/piles, `SLAB_SUPPORTS_OK` on all slab floors.
2. **Programmatic DXF Entity Check (ALL combined + split sheets)**:
   - `100%` of `TEXT` entities have pure `(halign=0, valign=0)` alignment, explicit `width=0.7`, `0` bare Unicode `Φ/φ/∅` (`bad_rebar == 0`), AND **`0` SHX-unsupported Unicode glyphs (`bad_shx == 0`: zero `①~⑩`, `→`, `≈`, `≤`, `≥`, `·`, `γ` that render as `?` in AutoCAD `tssdeng.shx+hztxt.shx`!)**;
   - `0` unclosed `WALL`/`FND_STRIP`/`FND_ISO`/`FND_PILE`/`COLU`/`COLU_GZ` polylines AND `0` dashed top/shoulder lines on sloped foundations (`dashed_strip == 0`);
   - **4 Mandatory Native-`LINE` Beam Open-Junction Gates** (`BEAM` & `FND_BEAM`):
     - `beam_non_line == 0` (`100%` native AutoCAD `LINE`, zero closed beam boxes!);
     - `beam_in_col == 0` (zero beam lines penetrating column/GZ interiors);
     - `beam_in_beam == 0` (zero beam lines crossing through intersecting beam mouths — mathematically proves 100% open `T`/`+` junctions!);
     - `beam_on_obs_dup == 0` (zero duplicate cyan lines pasted over column/wall borders);
   - `100%` of `SLAB_REIN_BOT` & `SLAB_REIN_TOP` are `LWPOLYLINE` with `const_width=50.0`, `0` zero-length mirrored negative bars;
   - `100%` consistent `[Sxx-DIFF-NN]` cross-references between DXF sheet footnotes and P1.5 HTML/Markdown report.
3. **Scan / Phone-Photo Homography Overlay Check**: Verify column/GZ/beam/pile-cap overlay on calibrated original blueprint (using **4-corner perspective homography** for mobile-phone photographed drawings!) shows zero missed/extra members.
4. **High-DPI Zoom Visual Audit**: Render and visually inspect macro PNGs of:
   - **Exterior corner columns & corridor axes**: verify perimeter & corridor beams align **0mm flush with column outer/corridor faces** (`边梁/走道梁齐柱外皮`), stepped stairwell transitions absorb offsets cleanly inside the column, and `TSSD_CDIM_100` (`COLU_DIM`) dimensions are crisp;
   - **Beam `T`, `+`, and `L` junctions** (solid `BEAM`, dashed `SLAB`, and `FND_BEAM`): verify ALL intersecting beam mouths break open into crisp 90° inner L-corners, 2-beam L-corners close dead-square, and auto-snapped secondary/cantilever beams have zero air gaps;
   - **Foundation `22G101-3` widest-base-line-only footings**: verify `TJBp`/`DJp`/`JZL` Pingfa labels have zero omitted bays, `TSSD_FDIM_100` (`PUB_DIM`) base dimensions are readable, merged twin/eccentric/circular footings, inverted-T column strip footings & `FND_PILE` pile caps/piles are exact;
   - **3-Sided/Cantilevered Free Slab Edges, Exterior Stairs & Dense Rebar**: verify every beamless free edge (`free_edges`) draws a crisp continuous `SLAB_EDGE` line flush with supporting beam tips, `stair_flight` treads & labels clear dimension bands, `3+3` or `4+4` red `BEAM_ADD` ticks match general notes, `[待补:缺结施XX]` tags are clear, and orthogonal slab rebar/negative bars have zero crossings or `?` glyphs.

---

## Reference Documentation (Progressive Disclosure)

- **AutoCAD + TSSD + `ezdxf` Pitfalls & Exact Drafting Specs** (READ before editing `render_dxf.py` or authoring new IR builders): [autocad-tssd-pitfalls.md](./references/autocad-tssd-pitfalls.md)
- **Repository Domain Knowledge**:
  - `docs/knowledge/cad-ezdxf-tssd-spec.md` — Full TSSD/YJK layer table, styles, and real-template benchmarks
  - `docs/knowledge/design-codes-evolution.md` — Historical-to-modern Chinese code mapping (A/B/C classes, `200#/300#`, `HPB235/HRB335`)
  - `docs/knowledge/drafting-22g101-mapping.md` — Traditional detail / `03G101` → `22G101` translation rules
  - `docs/knowledge/ir-schema-v0.1.md` — Structural semantic IR schema
  - `docs/knowledge/vision-preprocessing-playbook.md` — PDF pixel decoding, dewarping, and denoising strategies
