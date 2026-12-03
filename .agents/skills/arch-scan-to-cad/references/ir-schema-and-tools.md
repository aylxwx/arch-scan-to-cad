# 结构语义 IR 契约、仓库脚本调用与脱离仓库降级指南

本文档用于**阶段 4（构建 IR、运行确定性工具链，或在脱离本仓库的其他 Agent 环境中独立出图）**。

---

## 1. 结构语义 IR 最小契约与完整扩展字段

IR（Intermediate Representation，JSON 文件）是连接“大模型识图”与“确定性 CAD/报告生成”的单一事实源。

### 1.1 顶层结构（支持残缺/仅结构图优雅降级）

```json
{
  "project_meta": {
    "project_name": "工程名称（必填，可为残缺图临时命名）",
    "input_mode": "full | struct_only | partial | arch_only",
    "has_arch_drawings": true,
    "design_institute": "原设计单位（缺则留空）",
    "design_date": "YYYY-MM（缺则留空）",
    "design_code_era": "如 1989规范 / 74规范 / 未见总说明",
    "project_code": "工程号（可选）",
    "stories_above_ground": 3,
    "building_area_m2": 1200,
    "building_height_m": 11.4,
    "structural_system_cn": "钢筋混凝土框架结构 / 砌体结构 / 剪力墙结构等",
    "proposed_retrofit_class": "A | B | C",
    "seismic": {
      "intensity": 7,
      "pga_g": 0.10,
      "seismic_group": "一",
      "importance_class_cn": "标准设防类（丙类）",
      "seismic_measures_intensity": 7,
      "site_class": "II",
      "frame_seismic_grade": "三"
    },
    "rebar_disclaimer_lines": [
      "【原设计材料保真声明（严禁篡改）】",
      "..."
    ]
  },
  "materials": {
    "missing_general_notes": false,
    "concrete": [
      {"scope": "梁板柱", "original_grade": "C25", "equiv_current": "C25", "notes": ""}
    ],
    "rebar": [
      {"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210, "deprecated": true}
    ],
    "masonry": [
      {"scope": "承重墙", "brick": "MU10", "mortar": "M7.5", "thickness_mm": 240}
    ]
  },
  "floors": [],
  "code_comparisons": [],
  "arch_struct_diffs": [],
  "review_items": [],
  "missing_sheet_refs": []
}
```

### 1.2 模式化最小必填规则（避免残缺图被卡死）
- **模式 A（`input_mode: "full"`）**：完整填写 `project_meta`、`materials`、`floors`、`code_comparisons`、`arch_struct_diffs`。
- **模式 B（`input_mode: "struct_only"`, `has_arch_drawings: false`）**：无需建筑图；`arch_struct_diffs` 仅放**结构图内自相矛盾**（报告自动切换为“图内矛盾审计”标题与裁决项）。
- **模式 C（`input_mode: "partial"`, `materials.missing_general_notes: true`）**：
  - 必填仅需：`project_meta.project_name` + 至少 1 个有效 `floor`（含 `grid` 与已识构件）；
  - `seismic`、`building_area_m2`、`materials.rebar` 等缺失时允许留空或省略，`validate_ir.py` 自动降级为 `WARNING` 而非阻断 `ERROR`；
  - 未知钢筋牌号可记为 `"UNKNOWN"` 并写入 `review_items`；
  - 单页梁图或板图可在楼层对象设 `"sheet_modes": ["beam"]` 或 `["slab"]`，避免生成空白配对图。

### 1.3 楼层对象（`floors[]`）高频字段速查

| 字段 | 关键说明 |
| :--- | :--- |
| `floor_id` / `name` / `floor_type` | `floor_type`: `"standard"`（默认）或 `"foundation"`；可选 `sheet_modes: ["beam"]` / `["slab"]` / `["foundation"]` |
| `default_thickness_mm` / `default_bottom_rebar` | 本层未注明板厚（同厚现浇板自动省略 `h=xxx`）；可选 `default_bottom_rebar`（配置后匹配该默认值的底筋仅绘筋线、省略重复文字并在说明注“未注明板底筋均为 XXX”，留空则全量直标） |
| `grid` | `x_axes: [{label, coord_mm}]`、`y_axes: [...]`、`closure_check: {x_total_mm, y_total_mm}`（须严格递增且 0mm 闭合） |
| `columns[]` | `id`, `kind` (`rc_column` / `masonry_tie_column`), `grid_pos: {x, y, dx_mm, dy_mm}`, `section: {b_mm, h_mm, west_mm, east_mm, south_mm, north_mm}`（圆柱用 `shape: "circle", d_mm`）, `show_ecc_dim`, `show_label` |
| `walls[]` | `id`, `start_grid`, `end_grid`, `thickness_mm`, `offset_mm`, `openings: [{kind: "door"\|"window", pos_frac/offset_mm, width_mm}]` |
| `beams[]` | `id`, `kind` (`rc_frame_beam` / `rc_secondary_beam` / `cantilever_beam`), `axis_line: {type: "horizontal"\|"vertical", axis, from, to, offset_mm, extend_start_mm, extend_end_mm}`（斜梁用 `start_grid`/`end_grid`）, `centralized: {b_mm, h_mm, missing_detail_ref, stirrup, top_continuous, bottom_continuous, side_rebar, elevation_offset_m}`, `spans[]`（兼容别名 `in_situ_spans[]`）, `add_stirrups[]`（含 `count_each_side`, `spacing_mm`）, `hangers[]`, `compact_label`, `hide_label` |
| `slabs[]` | `kind`: `cast_in_place` / `precast_ykb` / `opening` / `stair_flight`；`boundary_grids: {x:[a,b], y:[c,d], dx0_mm...}`；现浇板含 `thickness_mm`, `elevation_offset_m`, `hatch_wet`, `free_edges` (`["top","bottom","left","right"]`), `bottom_x`/`bottom_y`（兼容别名 `bottom_rebar: {x, y}`）, `negative_bars[]`（`edge`, `support_type: "exterior"\|"interior"`, `left_mm`, `right_mm`, `beam_offset_mm`, `pos_frac`/`pos_mm`, `spec`, `orig_tag`）, `cross_slab_bars[]` |
| 基础元素（`floor_type="foundation"`） | `strip_footings[]`（`draw_step_lines: false`, `pingfa_lines`, `show_dim`, `dim_splits_mm`, `extend_start_mm/end_mm`）、`isolated_footings[]`（`footing_dx_mm/dy_mm`, `col_shape`, `step_bx_mm: 0`）、`pile_caps[]`（`bx_mm/by_mm` 或 `polygon_rel`, `piles_rel`）、`piles[]`、`raft_zones[]`（`rebar_note`）、`foundation_dims[]` |
| 右侧附表与图注 | `slab_sheet_notes`、`beam_sheet_notes`、`foundation_sheet_notes`、`custom_tables` / `beam_custom_tables` / `slab_custom_tables` |

---

## 2. 仓库内确定性脚本一键调用（跨平台）

```bash
# 1. 硬校验 IR（残缺缺总说明时可追加 --partial，或在 IR 内写 input_mode="partial"）
python scripts/validate_ir.py outputs/<case>/ir.json --out outputs/<case>/validation.json

# 2. 生成总装配 + 单张独立 (0,0) 原点 DXF 及离线预检图
python scripts/render_dxf.py outputs/<case>/ir.json \
  --out outputs/<case>/<case>_22G101_v1.dxf \
  --split-sheets \
  --preview-dir outputs/<case>/previews_v1

# 3. 生成单文件离线 HTML + Markdown 工程审计报告（自动适配完整/仅结构图/残缺模式）
python scripts/render_report.py outputs/<case>/ir.json \
  --out-md outputs/<case>/<case>_report.md \
  --out-html outputs/<case>/<case>_report.html
```

---

## 3. 脱离本仓库时的独立降级指南（跨 Agent 通用）

若本 Skill 被单独安装到其他项目或 Agent（Claude Code / Codex / Cursor / Gemini CLI 等），当前工作目录没有 `scripts/`：

1. **纯识图与审计任务（模式 D 或前期审核）**：完全无需脚本，直接遵循 `SKILL.md` 四条红线与 `references/structural-reading-audit.md` 输出结构化 Markdown 审计报告与缺失项清单即可。
2. **需要输出标准 DXF 图纸**：检查 Python 环境是否安装 `ezdxf` 与 `shapely`（`pip install ezdxf shapely`），然后生成一个独立的最小出图脚本，**必须固化以下 6 条底线**（详见 `references/cad-tssd-22g101.md`）：
   - `doc = ezdxf.new("R2010", setup=True)`，设置 `$INSUNITS=4`、`$MEASUREMENT=1`、`$LTSCALE=100`、`$DIMSCALE=100`；
   - 定义样式 `TSSD_HZ`（`font="tssdeng.shx"`, `bigfont="hztxt.shx"`, `width=0.7`）与标准图层（`DOTE`/`AXIS_TEXT`/`COLU`/`WALL`/`BEAM`/`SLAB_REIN_BOT`/`SLAB_REIN_TOP`/`PUB_DIM`/`PUB_TEXT`/`CHECK_REVIEW`）；
   - 封装 `add_text()`：先执行 SHX 字符净化（禁 `①~⑩/→/≈/≤/≥`）与钢筋编码替换（`%%130/%%131/%%132`），计算精确左下角基点后以纯 `(halign=0, valign=0)` + 显式 `"width": 0.7` 写入；
   - 用 `shapely` 将所有梁做 `unary_union` 并减去柱/墙，过滤接触重合段后拆成原生 `LINE` 输出（确保 T/+ 开口、零重线）；
   - 板筋全部用 `const_width=50.0` 加粗 `LWPOLYLINE` + `150mm` 标准弯钩，外支座负筋严禁伸出建筑外缘；
   - 生成完成后立刻用 `ezdxf.readfile()` 跑一遍程序化自检脚本，验证 `bad_shx == 0`、`bad_rebar == 0`、100% `width == 0.7` 与 `(halign=0, valign=0)`、`beam_non_line == 0`、`beam_in_beam == 0`。
