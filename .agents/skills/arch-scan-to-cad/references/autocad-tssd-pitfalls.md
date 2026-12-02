# AutoCAD + TSSD + `ezdxf` Production Pitfalls & Verified Fixes

Every rule below was discovered through real AutoCAD + 探索者 TSSD review rounds and forensic reverse-engineering of real Shandong design-institute `22G101` DWG templates. Violating any one of these causes immediate visual or engineering defects in AutoCAD.

---

## 1. The `TEXT` Alignment Trap with SHX Bigfonts (`tssdeng.shx` + `hztxt.shx`)
- **Symptom**: Text aligned via `ezdxf`'s `ent.set_placement(pos, align=TOP_CENTER / BOTTOM_CENTER / RIGHT)` looks perfect in Matplotlib previews, but in **real AutoCAD + TSSD** snaps back to `(10, 20)` left-baseline — throwing negative-bar length numbers (`1000`, `1200`) directly on top of thick rebar lines and shifting specs off-center!
- **Root Cause**: Real TSSD drawings (`FLOOR_UP_TEXT`, `FLOOR_DOWN_TEXT`, `BEAM_TEXT_HOR`, `BEAM_TEXT_VER`, `COLU_TH_NUM`) use **100% pure `(halign=0, valign=0)` `LEFT` alignment** (`1,064 / 1,064` entities) and never rely on DXF groups `72`/`73` with Bigfont SHX styles.
- **Permanent Rule**: ALWAYS compute the exact bottom-left baseline `(ins_x, ins_y)` in Python (handling `rotation=0°` and `rotation=90°` via exact rotation matrix `(lx*cos - ly*sin, lx*sin + ly*cos)`) and write pure `(halign=0, valign=0)` `TEXT` entities with ONLY `insert=(ins_x, ins_y)`.

## 2. Explicit `width=0.7` on Every `TEXT` Entity
- **Symptom**: Setting `width=0.7` only on `doc.styles.add("TSSD_HZ", ...)` still renders at width `1.0` in AutoCAD.
- **Root Cause**: `ezdxf` defaults DXF group code `41` (`width`) to `1.0` on every individual `TEXT` entity, overriding the style's width factor.
- **Permanent Rule**: Pass `"width": 0.7` explicitly in `dxfattribs` on EVERY `TEXT` entity, and verify programmatically (`Counter(e.dxf.width) == {0.7: N}`).

## 3. Authentic TSSD Slab Rebar Geometry & Pingfa Annotation Offsets
- **Polyline Width**: ALL slab bottom bars and top negative bars MUST be `LWPOLYLINE` with **`const_width = 50.0` mm** (at 1:100 scale), NEVER single-width `LINE`.
- **Hooks (`150mm` TSSD Standard)**:
  - Bottom bars: anchored at real wall/beam support centerlines with **`150mm` 45° hooks** (`106.1 × 106.1 mm`; horizontal hooks point UP-inward, vertical hooks point LEFT-inward).
  - Negative bars: **`150mm` 90° hooks** (horizontal hooks point DOWN `-150`; vertical hooks point RIGHT `+150`).
- **Exterior vs Interior Negative Bars**:
  - `support_type="exterior"`: anchor at exterior wall/beam support and extend **100% INWARD ONLY** (NEVER project outside building!). Print single inward length label.
  - `support_type="interior"`: extend across interior support into both adjacent slabs; place length numbers on BOTH sides shifted clear of the wall/beam half-thickness (`ax ± 0.5*(150 + len)`).
  - **Mirror Trap**: When mirroring a slab from East to West (`left ↔ right`), ALWAYS swap `left_mm` and `right_mm` (and flip `dx0_mm`/`dx1_mm` signs), otherwise mirrored exterior bars collapse to length `0`!
- **Clear Offsets (`bar_clear = 95mm` from bar centerline, `sup_spec_clear = 240mm` from support wall/beam centerline)**:
  - **NEVER center negative-bar specs (`Φ8@200`, `Φ12@200`) or `(orig_tag)` directly on top of the support wall/beam axis!** Always place the spec & original tag cleanly on **ONE clear side** of the support beam/wall (`>= 240mm` from centerline, auto-selected by `PlacementManager` on the wider/unobstructed arm):
    - Horizontal bar: spec `y = ay + 95` (above), `x` on left (`BOTTOM_RIGHT` at `ax - 240 - slack`) or right (`BOTTOM_LEFT` at `ax + 240 + slack`) of the vertical beam/wall; lengths `y = ay - 95` (`TOP_CENTER`) centered in each clear room span.
    - Vertical bar (`rot = 90°`): spec `x = ax - 95` (left), `y` above (`BOTTOM_LEFT` at `ay + 240 + slack`) or below (`BOTTOM_RIGHT` at `ay - 240 - slack`) the horizontal beam/wall; lengths `x = ax + 95` (`TOP_CENTER`) centered in each clear room span.
  - Bottom bars automatically shift `bar_x`/`bar_y` away from negative bars (`has_right_neg`, `has_bot_neg`) and interior chamfered walls (`support_union`).

## 4. Authentic `22G101-1` / TSSD Beam Centralized Leaders
- **Horizontal Beams**: Vertical continuous stem from beam edge (`ay ± b/2`) ending flush with outer text line; `0°` stacked text at `x = ax + 75mm`, pitch `1.31 × h`.
- **Vertical Beams**: Horizontal continuous stem from beam edge (`ax ± b/2`) ending flush with leftmost glyph edge; **`90°` rotated text (head facing LEFT)** at `y = ay + 75mm`; remember AutoCAD draws `90°` glyphs to the **LEFT** of `insert.x` by `h`, so `insert.x = x_left + h + idx * pitch`!
- **Duplicate Beam Tags**: Draw with a short perpendicular leader stem (`320~680mm`) parallel to the beam, placed via `PlacementManager`.
- **Collision Avoidance Priority Order**: Register columns, walls, beams, and axis dimension bands as obstacles FIRST → Pass 1: in-situ span rebar & hangers → Pass 2: outer-corner `KZ` labels → Pass 3: full centralized blocks → Pass 4: duplicate beam tags.

## 5. `shapely` 2D Boolean Closure, Mitered Wall Corners & LL-Style Openings
- **Mitered Corners**: Flat-capped rectangular wall strips leave ugly V-notches at `45°`/`135°`/`90°` corners. Always run the miter-join pass computing the exact outer-face intersection point `M` at every non-collinear shared wall endpoint and union the miter quad BEFORE subtracting columns/GZ.
- **Masonry Wall Openings (Shear-Wall `LL` Coupling-Beam Style)**:
  - NEVER leave openings as bare gaps with a single floating centerline, and NEVER step window lines inward from a `370mm` wall face!
  - **Door openings**: Two **`DASHED`** lines on `WALL_OPEN` strictly **flush with both wall outer faces (`±thick/2`)**, clipped against `all_col_union`.
  - **Window openings (`240mm` & `370mm`)**: Two thin `Continuous` lines strictly **flush with both wall outer faces (`±thick/2`)** + two centered thin sash lines (`±45mm`), clipped against `all_col_union`.
  - **RC Beam Override**: Where a cast-in-place beam spans over an opening, suppress `WALL_OPEN` to prevent double lines.
- **Unified Open-Junction Native `LINE` Beam Trimming**: Superseded the legacy 2-tier closed `LWPOLYLINE` beam-box trimming — ALWAYS use Section 10's unified boolean-union + 2-beam L-corner miter + collinearity-merged native `LINE` extraction engine (`beam_non_line == 0`, `beam_in_beam == 0`, `beam_in_col == 0`, `beam_on_obs_dup == 0`).

## 6. Reference Template Inspection & Windows File-Lock Safety
- When the user provides a reference `.dwg` (even while open in AutoCAD), copy it read-only via `.NET FileStream(..., FileShare.ReadWrite)` and convert with AutoCAD's `accoreconsole.exe /i ... /s convert.scr` (`DXFOUT` R2010) to inspect exact institute layer/style/geometry standards.
- When updating a DXF the user already has open in AutoCAD on Windows, always increment the version suffix (`_v2.dxf`, `_v3.dxf`, `_v4.dxf`) to prevent file-lock collisions.


---

## 7. Multi-Floor & Foundation Plan Pitfalls (Added After Full-Building `simple01` Audit)
- **Non-Zero Sub-Grid Frame Origin (`min_y > 0`)**: Upper floors that omit lower podium/lobby axes (e.g., `3F~RF` starting at Axis `D = 13800mm`, `MR` starting at `F = 22200mm`) MUST pass `(ox + min_x, oy + min_y)` into `draw_frame_and_notes()` and shift stacked sheet `oy = cur_y - min_y`, otherwise empty blank strips appear at the bottom of the title frame.
- **Strip Footings (`FND_STRIP`) Intersection Cleanup**: ALWAYS `unary_union` all outer strip footing base polygons via `shapely` so T/+ junctions produce ONE crisp closed widest base perimeter with zero `#` crossings (see Section 9 for widest-line-only rule!).
- **Oblique Wall Filtering Across Floor Clones**: When cloning an upper/foundation floor from a lower floor, NEVER filter oblique/stub walls only by `sg["x"] != eg["x"]` — walls defined with `dx_mm`/`dy_mm` offsets from the SAME grid axis have `sg["x"] == eg["x"]`! Always compute resolved millimeter coordinates `_pt_mm(sg), _pt_mm(eg)` to test obliquity or position.
- **High-Value Multi-Floor Audit Targets**: Always check: (1) staircase detail sheet numbers (`T1`/`T2`) against actual staircase bay axes & dimensions; (2) cantilever elevation rebar vs its adjacent cross-section `1-1` rebar; (3) roof machine room axis notes vs floor plan & 30% roof-area 7th-story seismic threshold; (4) handwritten ballpoint/pencil field modification notes & X-marks on legacy blueprints; and (5) symmetric strip footing widths (`J5` vs `J4`) across mirrored wings.

---

## 8. Native `22G101` + TSSD Redrafting Rules (Understand & Redraw, Never Trace — `ADR-009`)
- **Beam Span Overrides & Cantilevers (`22G101-1` §4.2.4)**: Whenever any beam span has a different section `b×h`, stirrup, or elevation from the centralized annotation, ALWAYS write the override in-situ on that span (`section_override`, `stirrup_override`, `side_rebar`), and explicitly annotate cantilever (`A`/`B`) span top/bottom rebar & section on the cantilever segment.
- **Primary-Secondary Additional Stirrups (`BEAM_ADD`)**: Draw TSSD's iconic `3+3` short red stirrup ticks (`add_stirrups`) flanking secondary beam webs on primary beams (and specify spacing/spec in floor notes).
- **Column Eccentricity & `22G101-1` Column Schedule (`COLU_DIM`)**: Annotate eccentric RC columns (`west != east` or `south != north`) directly on the plan with `b1/b2` / `h1/h2` positioning dimensions (`COLU_DIM`) and format the column summary table strictly per `22G101-1` (`柱号 / 标高段 / b×h / b1,b2 & h1,h2 / 角筋+b边+h边 / 箍筋类型与加密`).
- **Slab Layer Color Separation & Dropped-Slab Hatch**: Separate bottom bars (`SLAB_REIN_BOT`, magenta) from top negative / cross-slab bars (`SLAB_REIN_TOP`, red/crimson, matching TSSD `FLOOR_REIN` vs `FLOOR_UP_REIN`), apply airy `DOTS` stipple hatch (`SLAB_HATCH`, ACI `253`, `scale=280.0`) to dropped slabs, omit redundant `h=xxx` on slabs matching `default_thickness_mm`, and state the negative-bar extension origin (`自梁/墙中心线起算`) explicitly in floor notes.
- **Masonry Tie-Column (`GZ`/`YGZ`) 0mm Flush-Envelope Rule**: Every `GZ`/`YGZ` bounding box (`west/east/south/north`) MUST match the exact outer faces (`±thick/2 + offset_mm`) of ALL intersecting walls (`validate_ir.py` enforces `GZ_WALL_ENVELOPE_MISMATCH` automatically!). Never leave a `65mm` or `130mm` step between a `GZ` and a `370mm` exterior wall — otherwise an abutting RC beam will get asymmetrically step-notched during boolean trimming!
- **Beam L-Corner Miter Closure & Auto-Snap to Eccentric Perpendicular Beams**: All true 2-beam L-corners (any angle `45°/90°/135°` or width pair) are automatically miter-closed (`_compute_miter_polys`) before unified boolean union so outer corners are dead-square with zero `b/2 × b/2` notch; AND any terminating secondary/cantilever beam endpoint landing on an axis carrying an eccentric perpendicular beam automatically snaps to that perpendicular beam's true offset centerline (see Section 10).
- **Clean Precast `YKB` Legend (`GB/T 50105` / `SLAB_YKB`)**: Omit redundant inner dashed rectangles hugging walls; draw ONLY a clean diagonal extent line + span-direction double-headed bearing arrow + legible model/length label in bright royal blue (ACI `150`).

---

## 9. Foundation `22G101-3` Pingfa, Widest-Line Drafting, Base Dimensions & Narrow-Bay/Cantilever Slabs (Crystallized from `simple03` AutoCAD Review)
- **Native `22G101-3` Foundation Pingfa & Zero Omitted Bays**: ALWAYS convert legacy foundation section marks (`1-1~8-8`, `J-1~J-4'`) into native `22G101-3` Pingfa callouts (`TJBp01 250/350` + `B:%%13116@150/%%1308@200`; `DJp01 600/400` + `B:X&Y%%13116@180`, where `h1/h2` = vertical edge height / sloped rise height) using `pingfa_lines` with TSSD perpendicular leader stems on representative spans AND short Pingfa IDs (`hide_label=False`) on **EVERY single remaining footing segment** — NEVER write bare `2-2` text without section symbols or omit bays! Include a 1:1 `平法编号[原剖切]` cross-reference table on the right panel.
- **Widest Base Line ONLY (NO Cluttered Top Dashed Lines)**: For sloped strip footings (`TJBp`) and sloped isolated footings (`DJp`), draw **ONLY the outermost widest base perimeter** (`FND_STRIP` solid continuous polyline; `FND_ISO` outer base + 4 diagonal pyramid hip lines). NEVER draw redundant inner blue dashed top/shoulder lines (`draw_step_lines=False` default) or fake inner step boxes on sloped `DJp` footings (`step_bx_mm=0, step_by_mm=0`); only enable step rectangles for genuine multi-step `TJBj`/`DJj` footings.
- **Mandatory Foundation Base-Width & Eccentricity Dimensions (`TSSD_FDIM_100` / `PUB_DIM`)**: Always dimension every unique strip footing width & wall-axis eccentricity (`show_dim=True` → `b1 | b2`, or `dim_splits_mm=[-1600, 0, 300, 1800]` for shared seismic-joint footings `1600|300|1500`), every isolated footing (`show_dim=True` → `b1 | b2` & `h1 | h2`), and merged twin-column footings (`foundation_dims` → e.g. `1930 | 3000 | 1930`) using the compact `TSSD_FDIM_100` dimstyle (`dimtxt=2.0`, `_ARCHTICK`, green `PUB_DIM`).
- **Flush Transverse Strip Footings (`extend_start_mm=0, extend_end_mm=0`)**: Interior transverse strip footings (`TJBp02`, `TJBp02a`, `TJBp08`) that terminate into perpendicular longitudinal perimeter footings (`TJBp04`, `TJBp05`, `TJBp06`) MUST set `extend_start_mm=0, extend_end_mm=0`; leaving the default `width/2` extension creates jagged saw-tooth protrusions past straight exterior footing lines.
- **Auto-Unioned Combined Isolated Footings (`FND_ISO`)**: When two adjacent eccentric isolated footings touch or overlap (e.g., `19/D` + `19/E` `DJp04a` merging into a `3600×6860mm` twin-column combined footing), ALWAYS run `unary_union(...).buffer(0)` on all `FND_ISO` outer base rectangles so they draw ONE clean closed monolithic perimeter with zero crossing interior lines, while preserving each column's 4 diagonal pyramid hip lines.
- **Eccentric & Circular-Column Isolated Footings**: Support `footing_dx_mm`/`footing_dy_mm` (exact footing centroid shift from column eccentricity, e.g., `±130mm` yielding `1930mm` outer reach) and `col_shape="circle"` (anchoring the 4 diagonal hip lines at `±r/√2` on the circular pedestal perimeter). Always pass `rebar_note` (not `label`) on `raft_zones` so raft rebar specs render cleanly inside the pad.
- **Narrow-Bay `cross_slab_bars` (`22G101-1` §5.3)**: In narrow bays (`<= 1800mm`, e.g., machine room `4~4a` `1500mm`), NEVER place opposing interior negative bars from both bounding beams (they overlap and collide length labels). ALWAYS use continuous `cross_slab_bars` spanning the entire narrow bay and projecting (`ext1_mm`/`ext2_mm`) into adjacent wider bays!
- **Cantilever Corridor/Eaves Top Rebar**: Model exterior cantilever slabs (e.g., `1500mm` south `A'~B`) top rebar with `support_type="interior"` extending across the full cantilever (`~1400mm`) + inward anchor (`>= 1000mm`) into the interior bay so structural anchorage is faithfully drawn and spec text sits cleanly inside open interior room space.
- **Airy `DOTS` Hatch Density**: Set `SLAB_HATCH` `DOTS` `scale = 280.0` (ACI `253`) so dropped slabs remain visually distinct without crowding slab rebar text in either AutoCAD or Matplotlib previews.
- **Diff-Code Consistency**: Before final delivery, verify every `[Sxx-DIFF-NN]` reference in DXF sheet notes/footnotes matches the exact `arch_struct_diffs` code in the P1.5 HTML/Markdown report 1:1.

---

## 10. Unified Open-Junction TSSD `LINE` Beam Engine & Story-Dependent Column Eccentricities (Designer-Locked `ADR-011`)
- **Unified Open-Junction Native TSSD `LINE` Beam Engine (`0.000mm` OSNAP Exact, Designer-Locked 图2 Convention)**:
  - **NEVER** leave a primary/through beam line running continuous across the mouth of an intersecting beam (rejected 图1), and **NEVER** emit closed `LWPOLYLINE` beam boxes that double-strike column/wall edges!
  - **ALWAYS** boolean-union ALL intersecting beams (`all_beam_union = unary_union(beam_polys + 2_beam_L_corner_miters).buffer(0)`), subtract columns & bearing walls (`beam_clean = all_beam_union.difference(base_obs)`), merge consecutive collinear vertices across each polygon's exterior & interior rings (preserving uniform `DASHED` phasing on slab plans), strip ALL contact segments lying on `base_obs` (`seg.difference(base_obs)` + `0.02mm` oblique-drift guard), and emit clean native AutoCAD `LINE` entities (`BEAM` / `FND_BEAM`).
  - **Guaranteed Result**: Every `T`-junction opens cleanly into **2 crisp 90° inner L-corners** (continuous straight back edge); every `+`-junction opens cleanly into **4 crisp 90° inner L-corners**; every 2-beam `L`-corner forms a dead-square/cleanly mitered outer corner; **ZERO** beam lines cross any beam mouth, **ZERO** beam lines penetrate columns/walls, **ZERO** duplicate cyan caps sit on yellow `COLU` or white `WALL` borders, and free cantilever tips remain cleanly capped!
- **Exact Story-Dependent Column Eccentricities (`west_mm/east_mm/south_mm/north_mm`) + Frame Beam Outer-Face Flush Alignment (`边梁/走道梁外皮齐柱外皮`) + `TSSD_CDIM_100`**:
  - **NEVER** leave eccentric frame columns centered (`b/2, h/2`), AND **NEVER** leave exterior perimeter or corridor frame beams centered (`offset_mm = 0`) when the columns on that axis are eccentric to the facade/corridor face!
  - ALWAYS cross-check **both** the structural plans (`结施` plan + `YKB` bay length asymmetry like `l=3230/3255` vs `3130`!) **and** architectural floor plans (`建施` exterior/corridor wall flush lines) plus frame beam elevations (`K1L1~3`, `K2L1~4`, `K6L1`, penthouse plans) across EVERY story step-down (`1~7F` → `8~9F` → `RF` → `MR`):
    - Exterior facade frame beams MUST align flush with the exterior face of the columns (`offset_mm = ±(col_outer - 0.5*b)` — e.g., west `-250` → `-125`, south `-300` → `-175`, east `+225` → `+100`, north `+250` → `+125`).
    - Central hospital/office corridor beams (`H`/`J`) MUST align flush with the corridor faces of the columns (`+300` / `-300` → `+175` / `-175`) so corridor walls run smooth with zero column pilasters.
    - When a frame axis transitions from an interior bay to an exterior stair/wing wall (e.g., `simple02` Axis `4` & Axis `8` at `K`), split the beam cleanly at the transition column (`offset=0` interior, `offset=±125` exterior, `hide_label: True` on the continuation segment).
    - `render_dxf.py` automatically snaps any terminating secondary/cantilever beam endpoint (`from`/`to`) that lands on an axis carrying an eccentric perpendicular beam directly onto that perpendicular beam's true offset centerline (eliminating 50–175mm air gaps at T-junctions & cantilever L-corners!).
    - `validate_ir.py` enforces **`BEAM_OUTSIDE_COLUMN` (`FRAME_BEAM_COL_CONTAINED_OK`)**: zero superstructure `rc_frame_beam` may overhang past any supporting `rc_column` face!
  - Annotate representative eccentric axes via compact real AutoCAD linear dimensions (`TSSD_CDIM_100`, `dimtxt=1.05`, `COLU_DIM` layer).
- **Layer-2 Automated Beam Open-Junction & Zero-Penetration Gates**: Every full-building verification script MUST assert ALL FOUR gates across EVERY generated DXF:
  1. `beam_non_line == 0` (100% native `LINE` entities on `BEAM` / `FND_BEAM`);
  2. `beam_in_col == 0` (zero beam lines penetrating inside any column/GZ interior);
  3. `beam_in_beam == 0` (zero beam lines crossing through the interior of `all_beam_union`, mathematically guaranteeing 100% open T/`+` junctions);
  4. `beam_on_obs_dup == 0` (zero duplicate beam lines pasted on column/wall contact faces).

---

## 11. Pile Foundations (`FND_PILE`), Fractional Axes, Pre-1989 Grades & Missing-Sheet Audits (Crystallized from Full-Building `simple02`)
- **Precast Square Piles & Multi-Pile Caps (`FND_PILE`)**:
  - Support both rectangular caps (`bx_mm`, `by_mm`, optional `cap_dx_mm`/`cap_dy_mm` eccentric shift — e.g., `KZJ11` south overhang `850mm`) and polygonal caps (`polygon_rel` — e.g., 7-pile hexagonal `KZJ4`), drawing every individual precast pile (`piles_rel`) with crisp crossed square legend (`450×450`).
  - ALWAYS assert `sum(len(c["piles_rel"]))` against BOTH manually counted piles on the scan AND the legacy printed total (catches real drawing arithmetic errors such as `221` drawn vs `"共计 222 根桩"`!).
- **GB/T 50105 Stacked Fractional Axis Circles (`1/4`, `1/K`, `2/F`, `1/L`)**: Render fraction axes with horizontal divider bar inside the `AXIS_TEXT` circle (`numerator` above, `denominator` below) using pure `(halign=0, valign=0)` baseline math — never smash `1/4` as wide linear text spilling outside the circle!
- **Pre-1989 Legacy Concrete Grades (`100#`, `200#`, `300#`)**: Preserve literal `#` designations in notes, tables, and the red disclaimer box (`300# ≈ C28`, `200# ≈ C18`, `100# < C10`) and trigger `MAT_LEGACY_CONCRETE_GRADE` info checks in `validate_ir.py` so appraisers never mistake `300#` for `C30` or `200#` for `C20`.
- **Zero-Fabrication Missing-Sheet Indexing (`missing_sheet_refs`)**: When archival drawing sets lack a detail volume (e.g., `结施 24~50`), tag every unverified beam with `"h_mm": 0, "missing_detail_ref": "缺结施XX"` (renders cleanly as `250x?` + `[待补:缺结施XX]` in `BEAM_TEXT`) and populate `missing_sheet_refs` to generate Chapter 5 of the P1.5 HTML/Markdown audit report automatically.
- **Public-Repo & Cross-Device Anonymization**: Never commit real client/hospital names, raw scanned PDFs, DXF outputs, or local absolute paths into tracked docs, scripts, or Skill files; refer to benchmark cases by anonymized codes (`simple01/02/03/04` or `案例 A/B/C/D`).

---

## 12. Mobile-Phone Photographed Blueprints, Free-Edge Slab Lines, SHX `?` Prevention & `22G101-1 §4.2.4` (Crystallized from Full-Building `simple04`)
- **NEVER Emit SHX-Unsupported Unicode Symbols (`bad_shx == 0` Permanent Gate)**:
  - **Symptom**: Unicode circled digits `①~⑩` (used for `CHECK_ORIG_TAG` slab bar numbers) or arrows/math symbols (`→`, `≈`, `≤`, `≥`, `·`, `γ`) look completely normal in Matplotlib previews, but in **real AutoCAD with `tssdeng.shx + hztxt.shx`** render as ugly **`?` question marks**!
  - **Permanent Fix**: `render_dxf.py`'s `add_text()` runs `sanitize_shx_text()` automatically (`①~⑩ → (1)~(10)`, `→/← → ~`, `≈ → ~`, `≤/≥ → <=/>=`, `· → .`, `γ → r`), AND every Layer-2 verification suite MUST assert **`bad_shx == 0`** alongside `bad_rebar == 0` (also guard `arch_struct_diffs` `summary` strings printed on `CHECK_ARCH_DIFF` revclouds against bare `Φ`!).
- **Explicit Free-Edge Slab Boundary Lines (`free_edges` on 3-Sided / Cantilevered Slabs)**:
  - **Symptom**: When a slab is supported on only 3 sides (e.g., exterior stair landing `2~3/2 / F~1/F` bounded west by `LL2`, south by `KL1`, east by `L4`, with a **free north edge**) or is a 3-free-edge canopy (`YP15`), omitting its beamless outer edge leaves the slab visually open and floating!
  - **Permanent Rule**: ALWAYS declare `"free_edges": ["top"]` (or `["top", "left", "right"]`) with exact `free_edge_ext0_mm`/`free_edge_ext1_mm` trim offsets (e.g., `-120.0` to meet flanking beam inner faces with 0mm duplicate cap overlap) so `render_dxf.py` draws crisp continuous `SLAB_EDGE` boundary lines on BOTH slab and beam sheets!
- **`22G101-1 §4.2.4` Symmetric Intermediate Support De-Duplication & Non-Default Additional Stirrups**:
  - When a continuous beam has **identical** top negative rebar on both sides of an intermediate column/beam support, annotate it on **ONE side only** per `22G101-1 §4.2.4` — drastically eliminating short-span (`3040~3300mm`) text clutter while staying 100% code-compliant.
  - NEVER blindly default primary-secondary beam intersection additional stirrups to `3+3` (`count_each_side=3`)! Always read `结施 1` general notes first (e.g., `simple04` explicitly mandates **`4Φ8@50` on each side** → pass `"count_each_side": 4, "spacing_mm": 50.0`).
- **Exterior Stair Flights (`stair_flight`), Wet-Zone Stipple (`hatch_wet`) & Orthogonal Slab Bar Clearance**:
  - Use `kind: "stair_flight"` (`tread_mm`, `run_dir`, `landing_start/end_mm`, `label_inside: True`, `show_on_beam: True`) to draw exterior/attached staircase outlines & treads cleanly without colliding with top axis dimension bands.
  - Use `"hatch_wet": True` for level or raised wet CIP zones (bathhouse / water-tank room) that still need `SLAB_HATCH` (`DOTS scale=280`) visual distinction from adjacent precast `YKB` dry zones.
  - Place orthogonal slab negative bars at staggered `pos_frac` (`~0.41..0.43` for X-direction bars, `~0.48` for Y-direction bars) so horizontal `900mm` arms, vertical `900mm` arms, and magenta bottom bars maintain `>=500mm` mutual clearance.
- **Mobile-Phone Photographed Blueprints (25MP Lighting Normalization & 4-Point Homography Verification)**:
  - Apply LAB-space background illumination division (`L / GaussianBlur(L, sigma=55) * 245`) + gentle CLAHE (`clipLimit=2.0`) on native-resolution crops to strip phone-camera shadows, paper creases, and uneven indoor lighting before reading tiny bar diameters (do 2x micro-crops on dense multi-row cantilever sections like `5Φ25/5Φ25`!).
  - Validate geometry on perspective-distorted phone photos using **4-corner perspective homography** (`cv2.findHomography` from exact eccentric corner column CAD centroids to detected solid column blobs on the raw photo) rather than simple affine scaling.
  - Watch for **cross-floor systematic drafting typos** (e.g., `结施 13` copying `B~C=3300` instead of `3900` across all 3 stories `LL2/LL6/LL10`) and **mm-level physical cross-checks** (`YKB` `L=3025 vs 3030` = `5mm` proving `KL1` `offset=-5mm`; `TL` length `1750mm = 18720 - 16970`).
