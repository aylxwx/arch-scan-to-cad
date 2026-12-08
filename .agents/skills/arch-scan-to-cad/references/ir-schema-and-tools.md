# 结构语义 IR 契约、最小可套用模板、查错表与离线降级指南

本文档专为**跨 Agent 与不同能力大模型**编写：提供可直接复制套用的最小合法 JSON 片段、完整 CLI 选项、`错误码 → 精确修复` 决策表，以及脱离仓库时的独立出图降级指引。

---

## 1. IR 顶层结构与对齐参数字段

```json
{
  "project_meta": {
    "project_name": "工程名称（必填）",
    "input_mode": "full | struct_only | partial | arch_only",
    "has_arch_drawings": true,
    "design_institute": "原设计单位",
    "design_date": "YYYY-MM",
    "design_code_era": "如 2001/02规范 | 1989规范 | 未见总说明",
    "structural_system_cn": "钢筋混凝土框架结构 | 剪力墙结构 | 砌体结构",
    "proposed_retrofit_class": "A | B | C",
    "text_size_mode": "adaptive | fixed",
    "fixed_text_height_mm": 2.5,
    "rebar_disclaimer_lines": ["【原设计材料保真声明（严禁篡改）】", "..."]
  },
  "materials": {
    "missing_general_notes": false,
    "concrete": [{"scope": "梁板柱", "original_grade": "C30", "equiv_current": "C30"}],
    "rebar": [
      {"symbol_in_orig": "Φ", "tssd_code": "%%130", "original_grade": "HPB235", "fy_mpa": 210, "deprecated": true},
      {"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360, "deprecated": false}
    ]
  },
  "story_table": {
    "title": "主楼层高及混凝土强度等级表",
    "show_wall_col": true,
    "show_drop_col": true,
    "divider_after_story": "-1",
    "stories": [
      {"story": "-1", "arch_elev_m": -4.5, "struct_elev_m": -4.6, "story_height_m": 4.55, "wall_concrete": "C40", "column_concrete": "C40", "beam_slab_concrete": "C40", "drop_note": "降板备注"}
    ],
    "brackets": [{"from_story": "-1", "to_story": "1", "label": "地下室及首层"}],
    "footnotes": ["注1：表中标高H(m)为结构梁板顶标高..."]
  },
  "floors": [
    {
      "floor_id": "F02",
      "name": "二层结构平面",
      "floor_type": "standard | foundation | column_plan",
      "elevation_m": 3.600,
      "sheet_modes": ["slab", "beam"],
      "default_thickness_mm": 120,
      "grid": {
        "x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 6000}],
        "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 4800}],
        "closure_check": {"x_total_mm": 6000, "y_total_mm": 4800}
      },
      "columns": [], "walls": [], "beams": [], "slabs": []
    }
  ],
  "details": [],
  "code_comparisons": [
    {"topic": "设防烈度/抗震等级", "original": "6度三级", "current": "7度二级", "risk": "high", "advice": "复核柱轴压比与梁柱节点箍筋"}
  ],
  "arch_struct_diffs": [
    {"code": "DIFF-01", "risk": "high", "location_grid": "2/A~B", "summary": "建结冲突摘要", "arch_detail": "建施表现", "struct_detail": "结施表现", "recommendation": "现场核实"}
  ],
  "review_items": [
    {"code": "REV-01", "floor_id": "F02", "location_grid": "1/A", "issue": "局部配筋字迹模糊", "resolved_value": ""}
  ],
  "missing_sheet_refs": [
    {"expected_sheet": "结施-40", "found_on": "结施-01目录", "ref_label": "机房大样", "impact": "缺详图按零编造留疑"}
  ]
}
```

> **钢筋字符串铁律（严防乱码）**：IR 中**严禁写裸 Unicode `Φ`**！必须写 `<数量><牌号>-<直径>` 或 `<牌号>-<直径>@<间距>`，例如：`HPB235-8@150`、`HRB400-12@150`、`4HRB400-20`、`16HRB400-25 6/6/4`（或 `6/6/4HRB400-25` 自动转写为 `16%%13225 6/6/4`）。

---

## 2. 高频构件最小可套用 JSON 模板（照抄零出错）

### 2.1 柱（含圆柱统一 `diameter_mm`）、剪力墙、边缘构件与基础
```json
"columns": [
  {"id": "KZ1", "kind": "rc_column", "grid_pos": {"x": "1", "y": "A"}, "section": {"b_mm": 500, "h_mm": 500, "west_mm": 250, "east_mm": 250, "south_mm": 250, "north_mm": 250}, "rebar_all": "12HRB400-20", "stirrup": {"grade": "HPB235", "d": 10, "dense": 100, "normal": 200, "limbs": 4}, "show_label": true},
  {"id": "KZ2", "kind": "rc_column", "grid_pos": {"x": "2", "y": "A"}, "section": {"shape": "circle", "diameter_mm": 600}},
  {"id": "YBZ1", "kind": "edge_member", "grid_pos": {"x": "1", "y": "B"}, "section": {"b_mm": 400, "h_mm": 400}, "rebar_all": "8HRB400-16", "stirrup": {"grade": "HPB235", "d": 10, "normal": 100, "limbs": 2}}
],
"walls": [
  {"id": "Q1", "kind": "shear_wall", "start_grid": {"x": "1", "y": "A"}, "end_grid": {"x": "1", "y": "C"}, "thickness_mm": 250, "openings": [{"offset_mm": 3600, "width_mm": 1200, "kind": "door"}]}
],
"strip_footings": [{"id": "TJBp01", "start_grid": {"x": "1", "y": "A"}, "end_grid": {"x": "2", "y": "A"}, "width_mm": 1800, "offset_mm": 0}],
"isolated_footings": [{"id": "DJp01", "grid_pos": {"x": "1", "y": "B"}, "bx_mm": 2200, "by_mm": 2200}],
"pile_caps": [{"id": "CT1", "grid_pos": {"x": "2", "y": "B"}, "bx_mm": 2400, "by_mm": 2400, "piles_rel": [[-600, -600], [600, 600]]}]
```

### 2.2 框架梁、次梁、连梁、多排支座筋与加粗吊筋/附加箍筋
```json
"beams": [
  {
    "id": "KL1", "kind": "rc_frame_beam", "span_count_tag": "(2)",
    "axis_line": {"type": "horizontal", "axis": "A", "from": "1", "to": "3", "offset_mm": 0},
    "centralized": {"b_mm": 300, "h_mm": 600, "stirrup": {"grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2}, "top_continuous": "2HRB400-20"},
    "spans": [{"from_axis": "1", "to_axis": "2", "left_support_top": "10HRB400-25 6/4", "mid_bottom": "4HRB400-22"}],
    "add_stirrups": [{"x_axis": "2", "sec_b_mm": 250, "count_each_side": 3, "spacing_mm": 50}],
    "hangers": [{"x_mm": 4200, "y_mm": 0, "sec_b_mm": 250, "spec": "2HRB400-18"}]
  },
  {"id": "LL1", "kind": "coupling_beam", "axis_line": {"type": "horizontal", "axis": "B", "from": "1", "to": "2"}, "centralized": {"b_mm": 250, "h_mm": 500, "stirrup": {"grade": "HPB235", "d": 8, "normal": 100, "limbs": 2}, "top_continuous": "3HRB400-18", "bottom_continuous": "3HRB400-18"}}
]
```

### 2.3 现浇板、全房间开洞、自动扶梯与悬挑板
```json
"slabs": [
  {"id": "S1", "kind": "cast_in_place", "tag_name": "LB1", "thickness_mm": 120, "boundary_grids": {"x": ["1", "2"], "y": ["A", "B"]}, "bottom_x": "HRB400-8@150", "bottom_y": "HRB400-8@150", "negative_bars": [{"edge": "right", "support_type": "interior", "spec": "HRB400-10@150", "left_mm": 900, "right_mm": 900}]},
  {"id": "S2", "kind": "opening", "opening_style": "full_room", "label": "全房间开洞", "show_dim": true, "boundary_grids": {"x": ["2", "3"], "y": ["B", "C"]}},
  {"id": "S3", "kind": "escalator", "label": "自动扶梯", "run_dir": "x", "boundary_grids": {"x": ["2", "3"], "y": ["A", "B"]}},
  {"id": "S4", "kind": "cast_in_place", "tag_name": "XB1", "is_cantilever": true, "free_edges": ["top"], "thickness_mm": 120, "boundary_grids": {"x": ["1", "2"], "y": ["B", "C"]}, "bottom_x": "HRB400-8@150", "bottom_y": "HRB400-8@150"}
]
```

### 2.4 结构节点大样（`details[]`，直接填真实 mm 坐标，自动缩放换算）
```json
"details": [
  {
    "detail_id": "YBZ1",
    "title": "YBZ1 约束边缘构件配筋大样",
    "subtitle": "剪力墙端柱",
    "scale": 15,
    "section_polygons": [{"pts": [[0,0],[600,0],[600,250],[250,250],[250,600],[0,600]], "hatch": "AR-CONC", "layer": "DETL"}],
    "break_lines": [],
    "rebar_lines": [{"pts": [[25,25],[575,25],[575,225],[25,225]], "closed": true, "width_mm": 0.40}],
    "rebar_dots": [{"x": 40, "y": 40, "r_mm": 9}, {"x": 560, "y": 40, "r_mm": 9}],
    "dims": [{"p1": [0,0], "p2": [600,0], "offset_mm": -140, "orientation": "horizontal"}],
    "elevations": [{"pt": [600, 250], "text": "-0.050", "dir": "right"}],
    "rebar_callouts": [{"target": [560, 40], "elbow": [720, 120], "text": "12HRB400-16", "side": "right"}]
  }
]
```

---

## 3. 仓库确定性工具链 CLI 与「报错码 → 精确修复」查错表

### 3.1 四步确定性命令
```bash
# 0. 两阶段硬门禁状态机（Gear 1 强管控托管档全程必用；Gear 2 高能直通档用 build-dossier --from-ir 一键出确认书）
python -X utf8 scripts/cad_workflow.py init --work-dir outputs/<case>/work --input <图纸路径>
python -X utf8 scripts/cad_workflow.py next --work-dir outputs/<case>/work
python -X utf8 scripts/cad_workflow.py build-dossier --from-ir outputs/<case>/ir.json --out outputs/<case>/understanding_dossier.md

# 1. Layer-1 IR 硬校验（--strict-completeness 启用 6 项防偷懒完整性门禁；--normalize 容错吸收常见键别名；残缺图追加 --partial）
python -X utf8 scripts/validate_ir.py outputs/<case>/ir.json --strict-completeness --out outputs/<case>/validation.json

# 2. 生成 DXF（按用户对齐结果传 --scope / --floors / --elements / --text-size-mode）
python scripts/render_dxf.py outputs/<case>/ir.json \
  --out outputs/<case>/<case>_v1.dxf --split-sheets \
  --scope all --elements foundation,column,beam,slab,detail \
  --text-size-mode adaptive
# 示例（局部楼层 + 固定字高 2.5mm）：
# python scripts/render_dxf.py ir.json --out out.dxf --scope floors --floors F06_E,F06_W --elements beam,slab --text-size-mode fixed --text-height-mm 2.5
# 示例（按标高范围筛选）：--scope floors --floors elev:5.5~12.5

# 3. Layer-2 一键 15 项 DXF 质量硬审计（附 --ir 同步校验全楼梁内吊筋零探出；固定大字号可加 --allow-fixed-overlap）
python scripts/audit_dxf.py outputs/<case>/<case>_v1.dxf --scale 100 --ir outputs/<case>/ir.json --out outputs/<case>/audit.json

# 4. 生成 P1.5 离线 HTML + Markdown 工程审计报告（HTML 内置本地暂存与一键导出 decisions.json）
python scripts/render_report.py outputs/<case>/ir.json \
  --out-md outputs/<case>/<case>_report.md \
  --out-html outputs/<case>/<case>_report.html

# 5. 进阶闭环与加固工具（按需启用）
# 5a. 一键原图叠图核查（支持 2 点相似 / 3 点仿射 / 4 点单应性纠偏 + 2x2 局部放大切片）
python scripts/preprocess.py overlay --image <scan.png> --ir outputs/<case>/ir.json --floor F02 \
  --anchors '[{"grid":["1","A"],"px":[150,680]},{"grid":["3","A"],"px":[1050,670]},{"grid":["1","B"],"px":[170,140]},{"grid":["3","B"],"px":[1030,150]}]' \
  --out outputs/<case>/overlay.png --grid-crops outputs/<case>/overlay_crops

# 5b. 设计师 HTML 裁决回写 IR（闭环重出图）
python scripts/apply_decisions.py outputs/<case>/ir.json decisions.json --out outputs/<case>/ir_resolved.json

# 5c. 改造加固「原图实配 vs 现行计算」强度折算配筋缺口热力图（红/黄/绿 DXF + MD/CSV）
python scripts/check_capacity_gap.py --ir outputs/<case>/ir.json --calc calc_demand.csv \
  --out-dxf outputs/<case>/gap_heatmap.dxf --out-md outputs/<case>/gap_report.md --out-csv outputs/<case>/gap_list.csv

# 5d. 全楼结构材料工程量估算清册（BOM：砼/砌体/现浇板面积/原牌号钢筋分直径估算重量）
python scripts/export_bom.py outputs/<case>/ir.json \
  --out-md outputs/<case>/bom.md --out-csv outputs/<case>/bom.csv --out-table-json outputs/<case>/bom_table.json

# 5e. 历史老旧 DXF 逆向提取轴网/柱/梁骨架为 IR 草案
python scripts/import_legacy_dxf.py <legacy.dxf> --out outputs/<case>/draft_ir.json
```

### 3.2 「报错码 → 精确修复」弱模型零猜错决策表

| 报错码（来源） | 含义 | 精确修复动作 |
| :--- | :--- | :--- |
| `SCHEMA_VIOLATION` (`validate_ir`) | IR 顶层或构件字段不满足 `scripts/core/ir_schema.json` Draft-2020-12 契约 | 按报错 `scope` 路径补齐必填键或修正字段类型（或经 `cad_workflow.py` / `--normalize` 吸收常见别名） |
| `LAZY_PLACEHOLDER_DETECTED` (`validate_ir` / `cad_workflow`) | 检出 `...`、`其余同`、`省略`、`TBD` 等偷懒省略写法 | 彻底删除省略写法，逐一完整录入所有真实构件与配筋 |
| `SLAB_COVERAGE_LOW` (`validate_ir`) | 楼板（含洞口/楼梯/扶梯/预制板）覆盖率低于 85% | 对照报错列出的精确缺失轴网跨格（如 `3~4/B~C`）逐格补全板块或开洞 |
| `ORPHAN_COLUMN_NO_BEAM` (`validate_ir`) | 多根框架柱周围无相连梁或墙 | 对照报错柱号补全漏画主次梁网 |
| `BEAM_MISSING_REBAR` / `SLAB_MISSING_REBAR` (`validate_ir`) | 非缺页梁或现浇板完全缺少配筋 | 补齐原图实配钢筋；确属模糊处标 `UNKNOWN` 并切 400% 截图问用户 |
| `FLOOR_EMPTY_ELEMENTS` (`validate_ir`) | `sheet_modes` 声明了某类图纸但对应构件数组为空 | 补录该类构件或调整 `sheet_modes` |
| `GRID_CLOSURE_FAIL` (`validate_ir`) | 分轴距之和 != 总尺寸 | 复核四向轴网条带，修正 `x_axes`/`y_axes` `coord_mm` 使差值为 `0mm` |
| `REBAR_RAW_UNICODE` (`validate_ir`) | IR 混入裸 Unicode `Φ` | 全部替换为 `HPB235-d` / `HRB335-d` / `HRB400-d`（严禁写 `Φ`） |
| `SLAB_FLOATING_NEG_BAR` (`validate_ir`) | 板负筋落于无墙无梁空区 | 检查 `edge` / `pos_mm` 或补绘遗漏次梁 |
| `BEAM_OUTSIDE_COLUMN` (`validate_ir`) | 框架梁悬出柱外皮 | 调整梁 `axis_line.offset_mm` 使边梁外皮齐柱外皮 |
| `STORY_HEIGHT_MISMATCH` (`validate_ir`) | 层高表标高差 != 层高 | 核对相邻层 `struct_elev_m` 差值与 `story_height_m`（容差 `<=5mm`） |
| `BAD_LTSCALE` / `MISSING_LINETYPE` / `WRONG_LINETYPE_PATTERN` (`audit_dxf`) | 虚线比例错、缺少公司线型或未覆盖默认 ISO 线型 | 设 `$LTSCALE = 10.0 * scale` 并先 remove 再加载 `layer-standard.json` 中 `DOTE/DASHED/DASH` |
| `HATCH_ON_OUTLINE_LAYER` / `HATCH_NOT_BYLAYER` (`audit_dxf`) | 柱/墙轮廓层混入 HATCH 或填充未设 BYLAYER | 将填充放到 `COLU_HATCH` / `COLU_TH_HATCH` / `WALL_HATCH` 并显式设 `color=256` |
| `BEAM_ADD_NOT_BOLD` / `BEAM_ADD_PROTRUDES` (`audit_dxf`) | 附加箍筋/吊筋未加粗或超出梁宽 | 改用加粗 `LWPOLYLINE` 且严格控制在 `±(0.5*b_mm - 35)` 内 |
| `BAD_TEXT_ALIGN` / `BAD_MULTIROW_REBAR` (`audit_dxf`) | 文字非纯 `(0,0)` 基线或梁多排筋斜杠前置 | 统一走 `add_text()` 与 `fmt_rebar()`（`16%%13225 6/6/4`） |
| `SLAB_TEXT_OVERLAP` (`audit_dxf`) | 楼板配筋文字重叠 | 启用 `PlacementManager` 避让或切换 `--text-size-mode adaptive` |
| `DEPRECATED_MONOLITHIC_LAYER` (`audit_dxf`) | 使用了合并旧图层 | 迁移至 `layer-standard.json` 语义分离图层 |

---

## 4. 脱离本仓库时的独立降级指南（跨 Agent 通用）

若本 Skill 被单独安装到无 `scripts/` 的项目或 Agent（Claude Code / Codex / Cursor / Gemini CLI）：
1. **纯识图与审计任务**：直接遵循 `SKILL.md` 与 `references/structural-reading-audit.md` 输出结构化审计报告。
2. **需要独立出 DXF**：加载同目录 [layer-standard.json](./layer-standard.json) 初始化 `$LTSCALE = 10 * scale`、公司线型与语义分离图层；封装 `add_text()`（纯 `(0,0)` 基线 + `width=0.7` + SHX 净化）；所有 `set_solid_fill(color=256)` 遵循 BYLAYER；完成后用 `ezdxf.readfile()` 逐条校验全部 15 项门禁。
