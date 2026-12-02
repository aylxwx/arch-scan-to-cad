# 结构语义中间模型（IR）规范草案 v0.1

> **文档状态**：v0.1 草案（Phase 0 产出，将在 `simple01` 首次 4 关口交互实操后冻结为 v1.0 正式 JSON Schema）
> **设计定位**：作为整套系统的**单一事实源（Single Source of Truth）**，同时驱动 P1（`ezdxf` 规范 CAD）、P1.5（规范演进与建结比对报告）及远期 P2（YJK 建模）。

---

## 1. 顶层结构设计（JSON）

```json
{
  "schema_version": "0.1.0",
  "project_meta": {
    "project_name": "案例 A 医院病房楼（脱敏示例）",
    "project_code": "DEMO-2003-A",
    "design_institute": "某省级建筑设计研究院",
    "design_date": "2003-07",
    "building_area_m2": 11311.8,
    "building_height_m": 21.9,
    "stories_above_ground": 6,
    "stories_below_ground": 0,
    "structural_system": "masonry_with_local_rc_frame",
    "original_codes": ["GB50011-2001", "GB50010-2002", "GB50003-2001", "03G101-1"],
    "seismic": {
      "intensity": 6,
      "pga_g": 0.05,
      "seismic_group": 2,
      "site_class": "II",
      "importance_class": "B",
      "seismic_measures_intensity": 7,
      "frame_seismic_grade": 3
    },
    "proposed_retrofit_class": "B",
    "live_loads_kn_m2": {
      "ward_default": 2.0,
      "elevator_machine_room": 8.0,
      "equipment_room": 3.5,
      "non_accessible_roof": 0.5
    }
  },
  "materials": {
    "concrete": [
      { "scope": "foundation_and_superstructure", "original_grade": "C25", "equiv_current": "C25", "notes": "" },
      { "scope": "blinding", "original_grade": "C15", "equiv_current": "C15", "notes": "100厚" }
    ],
    "rebar": [
      { "symbol_in_orig": "Φ", "original_grade": "HPB235", "tssd_code": "%%130", "fy_mpa": 210, "deprecated": true },
      { "symbol_in_orig": "Φ_bar", "original_grade": "HRB335", "tssd_code": "%%131", "fy_mpa": 300, "deprecated": true }
    ],
    "masonry": [
      { "scope": "below_-0.060", "brick": "MU10机制砖", "mortar": "M10水泥砂浆", "thickness_mm": 370 },
      { "scope": "superstructure", "brick": "MU10机制砖", "mortar": "M10混合砂浆", "thickness_mm": 240 }
    ],
    "cover_mm": { "foundation": 40, "column": 30, "beam": 25, "slab": 15 },
    "defaults": {
      "slab_distribution_rebar": "HPB235-6@200",
      "beam_side_rebar_note": "详见03G101-1第63页Φ12、第65页Φ10",
      "secondary_beam_add_stirrup": "4xHPB235-8(次梁两侧)"
    }
  },
  "drawing_index": [
    { "sheet_no": "结施-1", "title": "结构设计总说明", "pdf_file": "struct.pdf", "pdf_page": 1, "status": "present" }
  ],
  "missing_sheet_refs": [
    { "ref_label": "KJ9/33", "expected_sheet": "结施-33", "found_on": "结施-12", "impact": "缺该框架梁配筋详图，需现场检测补充" }
  ],
  "floors": [
    {
      "floor_id": "2F",
      "name": "二层楼面",
      "base_elevation_m": 3.570,
      "elevation_zones": [
        { "zone_id": "main_wing", "elevation_m": 3.570, "desc": "东西翼砖混主体" },
        { "zone_id": "entrance_lobby", "elevation_m": 5.670, "desc": "主入口大厅框架区" }
      ],
      "grid": {
        "x_axes": [
          { "label": "1", "coord_mm": 0 },
          { "label": "2", "coord_mm": 3900 }
        ],
        "y_axes": [
          { "label": "A", "coord_mm": 0 },
          { "label": "B", "coord_mm": 6000 }
        ],
        "seismic_joints": [
          { "between_axes": ["14", "15"], "axis_spacing_mm": 360, "clear_gap_mm": 120 }
        ],
        "closure_check": { "x_passed": true, "y_passed": true, "x_total_mm": 84300, "y_total_mm": 18600 }
      },
      "columns": [
        {
          "id": "KZ1",
          "kind": "rc_column",
          "grid_pos": { "x": "15", "y": "A", "dx_mm": 0, "dy_mm": 0 },
          "section": { "shape": "rect", "b_mm": 400, "h_mm": 400 },
          "rebar": null,
          "confidence": "high",
          "provenance": { "sheet": "结施-4", "tile": "T_lobby" }
        }
      ],
      "walls": [
        {
          "id": "W1",
          "kind": "bearing_brick_wall",
          "start_grid": { "x": "1", "y": "A" },
          "end_grid": { "x": "14", "y": "A" },
          "thickness_mm": 240,
          "offset_mm": 0,
          "openings": [{ "offset_from_start_mm": 1200, "width_mm": 1500, "lintel": "L98G319-4级" }],
          "confidence": "high"
        }
      ],
      "beams": [
        {
          "id": "WKL2-1",
          "span_count_tag": "(3)",
          "kind": "rc_frame_beam",
          "axis_line": { "type": "horizontal", "axis": "A", "from": "15", "to": "22", "offset_mm": 0 },
          "centralized": {
            "b_mm": 250,
            "h_mm": 600,
            "stirrup": { "grade": "HPB235", "d": 8, "dense": 100, "normal": 200, "limbs": 2 },
            "top_continuous": "2xHRB335-18",
            "bottom_continuous": null,
            "side_rebar": null,
            "elevation_offset_m": 2.100
          },
          "spans": [
            {
              "from_axis": "15",
              "to_axis": "17",
              "left_support_top": "3xHRB335-18",
              "mid_bottom": "4xHRB335-18",
              "right_support_top": "2xHRB335-20",
              "override_section": null,
              "override_elevation_offset_m": null,
              "orig_cutoff_note": null
            }
          ],
          "confidence": "high",
          "provenance": { "sheet": "结施-4", "tile": "T_lobby_south" }
        }
      ],
      "slabs": [
        {
          "id": "B-01",
          "kind": "cast_in_place",
          "boundary_grids": { "x": ["17", "20"], "y": ["A", "B"] },
          "thickness_mm": 110,
          "elevation_offset_m": 2.100,
          "bottom_x": "HPB235-8@150",
          "bottom_y": "HPB235-10@200",
          "negative_bars": [
            { "edge": "top", "spec": "HPB235-8@150", "left_mm": 700, "right_mm": 700, "orig_tag": "(19)" }
          ],
          "precast_spec": null,
          "confidence": "high"
        }
      ]
    }
  ],
  "review_items": [
    {
      "code": "CHK-01",
      "severity": "warning",
      "floor_id": "2F",
      "location_grid": "轴14-15 / B-C",
      "issue": "折痕压字，负筋间距疑似 @150 或 @175",
      "candidates": ["HPB235-8@150", "HPB235-8@175"],
      "resolved_value": null,
      "source_crop": "crops/s01_2f_chk01.png"
    }
  ],
  "arch_struct_diffs": [
    {
      "code": "DIFF-01",
      "risk": "high",
      "floor_id": "2F",
      "location_grid": "轴X-Y / A-B",
      "category": "opening_conflict",
      "summary": "建施门洞与结施构造柱位置冲突",
      "arch_crop": "crops/diff01_arch.png",
      "struct_crop": "crops/diff01_struct.png",
      "decision": "pending"
    }
  ]
}
```

---

## 2. 关键设计原则说明

1. **钢筋规格结构化 + 文本兼容**：IR 内部一律显式携带真实牌号（如 `HPB235`、`HRB335`），绝不存裸 `Φ`；由 `ezdxf` 渲染层统一查表转换为 TSSD `%%130`/`%%131`，从源头杜绝新旧牌号混淆。
2. **原生支持非连续轴号与跨间变截面**：`x_axes`/`y_axes` 采用对象数组 `[{label, coord_mm}]`（支持 `28,29,30,32`、`1/5`、`14-15` 双轴）；梁 `spans` 节点自带 `override_section` 与 `override_elevation_offset_m`，天然兼容 `simple02` 1990 年跨间变截面变标高老框架梁。
3. **预制板与现浇板同模型共存**：`slabs[].kind` 支持 `cast_in_place`（现浇）与 `precast_ykb`（预制空心板，如 `precast_spec: "8YKB33-4b, L=3130, 跨向X"`），一套模型通吃全砖混、框架与混杂楼盖。
4. **审校与报告数据闭环**：`missing_sheet_refs`、`review_items`、`arch_struct_diffs` 直接驱动 `CHECK_REVIEW` / `CHECK_ARCH_DIFF` 图层和 P1.5 HTML 报告，确保“查出的问题 100% 落图且可溯源”。
