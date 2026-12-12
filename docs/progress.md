# 开发进度与跨设备交接（Progress & Handoff）

> 切换设备后，新会话先读本文件和 `docs/decisions.md`，即可恢复上下文。

## 当前状态
- **当前阶段**：**Phase 4.6（`ADR-022` 复杂多体系案例 `simple06` 全楼 7 层 20 图 1:1 精转验收：斜交梁平行标注 / 相似梁归并与共线连续多跨合并 / 引线紧凑避让 / `22G101-1` 标准平法梁编号升级全部达标！）**
  - **回退安全基线**：Git Annotated Tag `v2.0-pre-dual-gear`（指向 `1232b09`）+ 本地完整快照 `outputs/_backup_pre_dual_gear/`。
  - **本阶段最新工程升级**：
    - `scripts/render_dxf.py`：统一 0°/90°/斜交梁 `22G101-1` 平法引线算法（文字严格平行于梁、引线严格垂直于梁、`-90° < rot <= 90°` 防倒置），在 `PlacementManager` 中纳入引线线段冲突（跨字/串扰重罚）、斜翼尺寸带及梁图洞口/楼梯前置障碍；新增非框架相似梁空间聚类自动归并、紧凑短引线限制及自适应字高分级退让；全量 6 张梁图实测 **文字旋转 OBB 重叠 `text_ov=0`、`0` 超长串线**；
    - `outputs/simple06/work/build_simple06_ir.py` & `beam_catalog.json`：合并 `2~6`/`7~11` 共线多跨次梁（包含 `LL7(4A)` `1625mm` 悬挑），全楼 7 层梁号 100% 升级为 `22G101-1` 标准 **`KLx(跨数)` / `KLx(跨数A)` / `WKLx(跨数[A])` / `Lx(跨数)` / `QLx` / `JLx(1)`**（保留 `orig_tag` 原图老编号映射，并依 `结施 26` `1-1` 剖面修正 `YL1` 为 `2HPB235-12` / `3HRB335-14`）；
    - `scripts/render_report.py`：升级 `梁编号配筋表` 优先展示标准平法编号并将原图编号收入备注列，同步刷新 39 截图审计 HTML（`simple06_audit_report.html`）、MD 及 5 表 Excel（`simple06_member_rebar_tables.xlsx`，177 行 `BAD rows=0`）；
    - 既有几何/文档基准保持完好：`validate_ir.py --strict-completeness` **0 Errors**（6 层 `100.0%` 覆盖）、`audit_dxf.py` 总图及 `20/20` 分图 **`21/21 ALL PASS`**。
- **最后更新**：2026-12-09
- **当前目标**：完成 `ADR-021` + `ADR-022` 统一提交与跨设备推送；后续在 Codex / WorkBuddy / 豆包 / OpenCode 实测 Gear 1 托管档并在 YJK/PKPM 真机验收 `.ydb` 三维模型。

---

## 已完成
- [x] 建立 GitHub 仓库与跨设备文档骨架（`AGENTS.md`、`docs/progress.md`、`docs/decisions.md`、`.gitignore`）
- [x] 完成需求对齐与 6 项 `/grill-me` 实施细则锁定（`docs/requirements.md`、`ADR-001 ~ ADR-007`）
- [x] 完成 Phase 0 全套领域知识库（`docs/knowledge/` 5 篇）与外部开源/样本调研（`docs/research/` 2 篇）
- [x] **Phase 1.1 极薄确定性 Python 工具链落地并完成 TSSD 真图级 v3 升级**（零硬编码绝对路径，`requirements.txt` 新增 `shapely>=2.0.0`）：
  - `scripts/preprocess.py`（`pypdfium2` 原生像素安全解码、蓝图 R 通道/去阴影增强、轴网条带与重叠切片）
  - `scripts/validate_ir.py`（轴网 0mm 数学闭合、材质牌号保真、构件轴网拓扑与缺页审计硬校验）
  - `scripts/render_dxf.py`（基于真实设计院 22G101/TSSD 样板图反演校准：`shapely` 2D 布尔墙/梁自动截断与 100% 闭合、洞口断开与窗线/圈梁线、显式 `TEXT width=0.7`、`const_width=50mm` 加粗 `PL` 板筋与 `150mm` 规范弯钩、严格边支座负筋防越界、标准 `22G101-1` 水平/竖向 90° 梁引线及复标引线、全局 2D AABB 避让引擎）
  - `scripts/render_report.py`（P1.5 自包含 HTML + Markdown 报告，支持 C 类规范对比与 Base64 并排原图冲突裁决）
- [x] **Phase 1.2 `simple01`（案例 A 医院病房楼）二层 4 关口闭环 + 9 项审图问题全面根治（v2 交付）**：
  - 像素实测校核原 `结施 4` 与 `建施 3/6`，重构完整精确二层 IR（142 柱、200 墙段含门窗洞口、80 梁、83 板）：全量区分 `370mm` 外围护/核心墙与 `240mm` 内墙并匹配 `370×370`/`370×240`/`240×240` GZ；补齐 `3/34` 轴（`G-H`）、主电梯井 `16~18` 双横墙、10 处 45° 斜角 `XB4` 卫生间墙；清除多余梁墙并将 `L2-11` 精确校正为 `G~G+900`、`18~19/K` 校正为纯 `L2-15` 梁跨。
  - 通过 `validate_ir.py`（0 报错）、程序化实体验算（`TEXT width=0.7` 100%、`WALL/BEAM` 闭合 100%、`SLAB_REIN const_width=50.0` 100%）及 8 个审图热点高倍率视觉放大复检。
  - 沉淀真实设计院 TSSD 样板图校核基准至 `docs/knowledge/cad-ezdxf-tssd-spec.md` 第 3.4 节。

- [x] **沉淀为正式仓库级 Antigravity Skill（跨设备随 Git 自动发现）**：
  - `.agents/skills/arch-scan-to-cad/SKILL.md`（4 关口 `/grill-me` 标准流程、材料保真红线、原图叠框 GZ/墙核查法、4 层交付前自检闭环）
  - `.agents/skills/arch-scan-to-cad/references/autocad-tssd-pitfalls.md`（AutoCAD SHX 大字体纯 `(0,0)` 对齐避坑、显式 `width=0.7`、`50mm PL` 板筋与 150mm 弯钩、`22G101` 梁引线、`shapely` 布尔截断/斜接角/LL 洞口等全量避坑规范）
- [x] **`simple01` 二层 v4 终检交付**：全部 976 处文字 100% 转为纯 `(halign=0, valign=0)` TSSD 标准基线定位（根治 AutoCAD SHX 对齐偏移压筋问题）；通过原图叠框核查补齐护士站 `G+1800` 4 根、设备井 `10~11/G`、`11~14/G+1860`、`12~13/H`、主电梯井及 `L2-12`/`L2-13` 支座处共 38 根漏绘构造柱并删去 4 处门洞假柱（共 176 根柱，与原图 1:1 吻合）。

- [x] **`simple01` 全楼 8 个结构层（基础 + 2F~6F + 六层屋面 + 机房层）完整交付（15 张施工图 + 全楼 P1.5 审计报告）**：
  - 升级 `scripts/render_dxf.py` 与 `scripts/validate_ir.py`：新增 `mode="foundation"` 基础施工图模式（`shapely` 条基 `J1~J7` 自动并集闭合防交叉线、独基 `ZJ1` 阶梯与四棱台斜线、基础梁 `JL1~JL6`/`KL1~KL3`、筏板加厚区 `h=350/450`）、各层右侧自定义配筋表（`基础一览表`/`基础梁一览表`/`XL6`/`XL7`/`T1-T2 颠倒核查表`）及高标高楼层轴网图框自适应紧贴算法。
  - 完成全楼 **15 张 22G101 施工图**（总图 `simple01_FULL_22G101.dxf` + 15 张 `(0,0)` 原点独立分图）并通过 4 层硬核校验：`validate_ir.py` **0 Errors**（8 层 0mm 轴网闭合 + 基础校验通过 + 全 7 个楼板层 `shapely` 0 悬空负筋）；程序化实体验算 **`16/16` DXF PASS**（**`5,613/5,613` 文字 100% 纯 `(0,0)` 基线 + 显式 `width=0.7`、`0` 未闭合墙/梁/条基、`0` 异常板筋**）；完成 9 处热点高倍率视觉复检与 4 处细节修正。
  - 完成全楼 **12 项高价值工程冲突与原图自身错误深度审计**（新增 `DIFF-06` 全楼楼梯 `T1/T2` 与 `结施10/11` 图号 100% 颠倒、`DIFF-07` `结施5` 轴 6/31 漂移 30mm、`DIFF-08` 东西条基 `J5(2800)` vs `J4(2400)` 非对称减窄、`DIFF-09` 六层悬挑梁 `XL6-1` 立面 `4ΦII25` 与 `1-1` 剖面 `4ΦII20` 配筋少 36%、`DIFF-10` 机房层 `②~⑩` 轴笔误/30mm 标高差及屋面突建占比 32.5% 构成 7 层抗震超限、`DIFF-11` `结施8` 蓝图未归档手写“加预埋件承重 300kg”与东翼多处打叉、`DIFF-12` 六层手术室 `E` 轴重隔墙无梁落板及废止图集 `L91G307`），全部嵌入原图并排 Base64 证据截图。

- [x] **`simple01` 阶段性验收与经验固化（`ADR-008` + Skill 全量升级）**：
  - 根治支座负筋规格跨越梁/墙问题（单侧净退 `>=240mm` 避让），交付 `simple01_FULL_22G101_v2.dxf` 并获阶段性验收；同步更新 `.agents/skills/arch-scan-to-cad/SKILL.md`、`references/autocad-tssd-pitfalls.md`、`docs/knowledge/cad-ezdxf-tssd-spec.md` 与 `docs/decisions.md`（`ADR-008`）。
- [x] **Phase 2.1 `simple03`（案例 C 医院病房楼 · 1994）全套扫描页解码、引擎升级与 `3.600m` 标杆层交付（`v2`）**：
  - 突破 A4 容器陷阱原生像素解码全部 21 页结构图（`6880×4865` 级）与建施图；验证 `simple02` 手机翻拍去阴影增强效果。
  - 升级 `scripts/render_dxf.py` 与 `scripts/render_report.py`：原生支持 **`SLAB_YKB` 亮蓝（ACI `150`）预制空心板排板图例**（虚线框 + 对角线 + 双向承重箭线 + 型号文字）、**圆形框架柱（`KZ1 D=500`）**、**东西分区 Y 轴网与近距双轴自动错开（`14/15`、`F/G` 300mm）**、**正交框架梁原位支座筋避让**、自定义历史材料声明框、防 TSSD 钢筋符断行换行，以及 **A/B/C 类动态鉴定报告模板**。
  - 完成 `G-01` + `G-6`（`3.600m`）+ 全部 8 榀传统框架详图 `KJ-1~KJ-8`（`G-10~G-17` 含花篮梁与钢筋表）转 `22G101` 平法建模（`104` 柱、`119` 墙、`24` 梁、`70` 板），通过 4 层硬核质检（`validate_ir.py` 0 错、`84300×19500mm` 0mm 闭合、`546/546` 文字 100% 纯 `(0,0)` & `width=0.7`、`0` 未闭合构件、`G-6` 四点单应性叠加 1:1 吻合）。
  - 完成 **B 类（40 年 · `GB 50023-2009`）深度审计报告**，查出 **7 项高价值工程实测缺陷**（`S03-DIFF-01` 一/三层 M7.5 低于二层 M10 砂浆倒置、`S03-DIFF-08` `10~13/D~F` 实跨 4500mm `G-6` 误标 `15YKB36-46 L=3580` 短 900mm 经 `G-7` 确证应为 `15YKB45-41`、`S03-DIFF-03` 14-15 防震缝净宽仅 60mm、`S03-DIFF-04` 建施总长自差 240mm 且结构 PDF P21 错混入电施插座图、`S03-DIFF-05` 高级病房 80mm 薄板仅降 40mm、`S03-DIFF-06` `KJ-3` 门厅 `2/B` 大柱配筋漏入原表及花篮梁 120mm 挑耳、`S03-DIFF-07` 预算员铅笔算量涂鸦 100% 语义剥离）。
- [x] **Phase 2.2 `simple03` 全楼 9 个结构层（17 张施工图，含基础）完整交付与引擎加固**：
  - 固化 **`ADR-009`**（先理解结构实质，再按最新 `22G101` + TSSD 重绘，绝非描图）；新增 `validate_ir.py` `GZ_WALL_FLUSH_OK` 0mm 构造柱-墙外皮硬校验，新增 `render_dxf.py` 同级梁 L 角自动斜接闭合、主梁齐平边梁外皮、偏心独基/圆柱独基、相邻独基自动布尔融合（`19/D`+`19/E` `J-4'` 双柱整浇联基）、`SLAB_HATCH`（`DOTS` `scale=280`）与 `cross_slab_bars` 跨板受力筋。
  - 按方案 A（严格 `ADR-006` 一层一图）交付全楼 **17 张标准 22G101 + TSSD 图纸**（总图 `simple03_FULL_22G101_v1.dxf` + 17 张 `(0,0)` 独立分图：`FND`、`2F~6F`、`7F`、`RF`、`MR`，含 `822` 柱、`948` 墙、`197` 梁、`451` 板、`56` 段条基、`10` 独基、`1` 电梯井筏板），全部通过 4 层硬核质检：`validate_ir.py` **0 Errors**（9 层 `GRID_CLOSURE_OK` + `GZ_WALL_FLUSH_OK`、8 层 `SLAB_SUPPORTS_OK`、`FND` `FOUNDATION_OK`）；程序化实体验算 **`18/18` DXF PASS**（**`3,869/3,869` 文字 100% 纯 `(0,0)` 基线 & `width=0.7`、`0` 未闭合构件、`323/323` `50mm PL` 板筋**）；完成 10 组高倍率热点复检及 5 项精细视觉抛光。
  - 全楼 B 类（40 年）P1.5 HTML/Markdown 审计报告汇总全部 **12 项高价值实测缺陷（`S03-DIFF-01, 03~13`）**，新增 `S03-DIFF-09` 西翼 `1~3` 轴 `16.800m` 退台结顶界定、`S03-DIFF-10` 七层 `4.04m` 高大手术室鞭梢薄弱层与 `KZ5/KZ6→GZ4` 竖向断柱、`S03-DIFF-11` `14-15` 轴 `8-8` `3400mm` 防震缝共基与东端漏水软化地基、`S03-DIFF-12` `KJ-1` 挑耳筋漏统、`S03-DIFF-13` `G-5` 机房总长误印 `6000→9000` 及 `G-9` `XL7/XL8` `24.300 vs 24.100m` 标高冲突，全部嵌入原图并排 Base64 证据截图。
- [x] **Phase 2.2 / v2 复验升级：`simple03` 基础图 `22G101-3` 平法与标注全面重构（`simple03_FULL_22G101_v2.dxf`）**：
  - 响应 AutoCAD 实图审图意见，同步升级 `scripts/render_dxf.py`（新增 `TSSD_FDIM_100` 紧凑基础尺寸样式、原生 `TJBp`/`DJp` 平法集中引线标注、默认仅绘条基/坡形独基最宽底边外轮廓取消冗余基础顶虚线、自动 `b1/b2` & `h1/h2` 与自定义链式 `foundation_dims` 标注）并将该 3 项规则永久固化至 `.agents/skills/arch-scan-to-cad/references/autocad-tssd-pitfalls.md` 第 9 节。
  - 重构 `simple03` `FND` 基础图：全 56 段条基补全 **`TJBp01~08`（原 `1-1~8-8`）零遗漏标注**，全 10 独基升级为 **`DJp01~04a`（原 `J-1~J-4'`）** 并依 `G-2` 详图同步修正 `DJp03`（`2/B` 圆柱独基）为精确 **`3300×3300`（`1500/1800` 双向偏心）**，取消全部坡形条基顶虚线与独基假台阶框，补全 `72` 处基础宽度/偏心定位尺寸（含 `14-15` 防震缝共基 `1600|300|1500` 与 `19/D~E` 双柱联基 `1930|3000|1930`），通过 `18/18` DXF PASS（`3,912/3,912` 纯 `(0,0)` & `width=0.7`、`0` 条基础顶虚线、`PUB_DIM=137`）与 4 组高倍率视觉二次复检清零。
- [x] **Phase 2.3 实战经验体系化固化（`ADR-010` + Skill + 规范知识库）**：
  - 将 `simple03` 全楼 17 图沉淀的 5 项新规（内横条基零探头收口、相邻独基自动布尔融合、偏心/圆柱独基、窄跨 `cross_slab_bars` 跨板受力筋、悬挑走廊全挑+内锚与 `DOTS scale=280`、全楼 5 类跨层审计靶点及 `GZ_WALL_FLUSH_OK` 4 层自检）全面固化至 `.agents/skills/arch-scan-to-cad/SKILL.md`、`references/autocad-tssd-pitfalls.md`、`docs/decisions.md`（`ADR-010`）与 `docs/knowledge/cad-ezdxf-tssd-spec.md`。
- [x] **Phase 3.1 `simple02`（案例 B 医院病房楼 · 1990-11~12）全册解码、桩基/缺页引擎升级与标杆 4 图交付**：
  - 原生解码全册 24 页 300 DPI 结施图与 14 页 24MP 手机翻拍建施图（自动旋正 + `--enhance shadow` 去阴影均衡），查清档案缺失下半册为 **`结施 24~50`**（11 组完整缺页索引，含全楼柱纵剖面 `结施 46`、`KJ3~5/7~12/14`、`L1~L29`、`Z1~Z14`、`T1/T2`）。
  - 升级三大确定性脚本：`render_dxf.py` 新增 **`FND_PILE` 预制方桩与多桩承台（支持六边形 7 桩 `KZJ4` 及 14 桩联台 `KZJ7~9`）**、**GB/T 50105 叠式分数轴号圆（`1/4~1/8, 1/K, 1/L, 2/F`）** 与 **零编造 `[待补:缺结施XX]` 梁标注**；`validate_ir.py` 新增 `200#/300#/100#` 1989 年前旧标号保真检测及桩承台校验；`render_report.py` 新增 **第五章跨页缺图审计总表** 与 **1990 旧标号换算警示框**（已通过 `simple03` 零回归测试）。
  - 完成 3 层 4 图标杆交付（`PILE` 结施 3 主楼 29 承台/实绘 `221` 根 `ZH45-45-18C` 方桩、`FND` 结施 2+4~9 全楼桩承台+地梁+120mm 沉降缝+附房条基/斜连廊 `J7`/独基 `ZJ1~4`、`4F` 结施 12+17~23 板图+梁图完整拆解括号套写 **`K1L1a` / `K2L3` / `K6L1` / `K13L1`** 跨间变截面与 `-0.220/-0.030` 标高差），全部通过 4 层质检（`validate_ir.py` `0 Errors`、`5/5` DXF PASS、`806/806` 文字纯 `(0,0)` & `width=0.7`、`0` 未闭合构件、`33/33` `50mm PL` 板筋、7 组高倍率视觉复检清零 5 项微瑕）。
  - 完成 A 类（30 年 · 附 B 类 40 年对比）P1.5 审计报告，汇总 **8 项高价值工程缺陷（`S02-DIFF-01~08`）**（含首创实数 `结施 3` 实绘 **`221` 根方桩 vs 原图手写「共计 222 根桩」差 1 根**、`8~9/G~H` 六层 X 光室 120 混砖墙重荷现浇特例、主楼 6 度三级未提乙类、120mm 沉降缝防震宽不足、屋顶 `37.270 vs 40.300m` 突建、手机翻拍 `P04~P08` 折角物理遮挡取证）。

- [x] **Phase 3.2 `ADR-011` 全梁统一双向打断原生 `LINE` 引擎、柱偏心实测还原与三大案例全楼 `v3` 收官交付（56 张图全量 `59/59` PASS）**：
  - 按设计师锁定样图重写 `scripts/render_dxf.py` 梁渲染内核：以 **全梁统一布尔并集 + 纯 2 梁 `L` 角斜接闭合 + 柱/墙外皮 `0.000mm` 精确扣除 + 共线合并原生 TSSD `LINE` 提取**（`all_beam_union = unary_union(beam_polys + l_miters).difference(base_obs)`）实现全部 `T` 交、`+` 交与 `L` 角双向梁线干净打断贯通（零跨口隔线、零穿柱、零柱/墙面重线盖帽，自由挑梁端封口，板图 `DASHED` 虚线单段等距不断裂），并同步改造独立子平面梁为原生 `LINE`；
  - 逐页核对 `结施 2、3、10~23` 精确还原 `simple02` 全楼 13 结构层逐段柱偏心（`1~7F`、`8~9F`、`RF`、`MR10`、`MR11`）并升级 `COLU_DIM` 为紧凑真线性尺寸样式 `TSSD_CDIM_100`（`dimtxt=1.05`）；修正 `KZJ11` 南挑 `850mm` 定位并补齐附房 `4/A~B` 370mm 承重墙；
  - 完整交付并同步重渲三大案例全楼 **`v3`** 标准施工图（**`simple02` 13 层 24 图 `simple02_FULL_22G101_v3.dxf`**、**`simple03` 9 层 17 图 `simple03_FULL_22G101_v3.dxf`**、**`simple01` 8 层 15 图 `simple01_FULL_22G101_v3.dxf`**，合计 **56 张独立施工图 + 3 份总装配图**），全量通过 `validate_ir.py` `0 Errors` 与 4 项 Layer-2 自动化硬门禁（**`59/59` DXF ALL PASS**：`beam_non_line=0, beam_in_col=0, beam_in_beam=0, beam_on_obs_dup=0, bad_w=0, unclosed=0`）及 7 组 10x 交接大样视觉 1:1 复检，并沉淀入 `ADR-011` 与 Skill 第 10 节。

- [x] **Phase 3.3 框架梁外皮齐柱外皮精确偏心 + 次梁自动吸附 + `BEAM_OUTSIDE_COLUMN` 硬门禁（`simple02` `v4` 交付 `25/25` PASS）**：
  - 像素级复核原 `结施 2、10~15、20~23` 与 `建施` 平面图，按 `边梁/走道梁外皮齐柱外皮` 原则为 `simple02` 全楼 13 个结构层补齐全部外围边梁（`2` 西齐 `-250`、`G` 南齐 `-300`、`K(2~8)` 北齐 `+250`、`1/L` 北齐 `+250`、`9` 东齐 `+225`、`M` 北齐 `+225`、`4(K~1/L)` 东齐 `+250`、`8(K~M)` 西齐 `-250`）、走道框架梁（`H` 北齐 `+300`、`J` 南齐 `-300`）与 `MR10`/`MR11` 机房实标偏心，并同步校准 `2/H,J`（`250/250`）与 `8~9F`/`RF` 柱偏心；
  - 升级 `scripts/render_dxf.py` 新增「次梁/悬挑边梁端点自动吸附偏心主梁真实中心线」与续跨段 `hide_label` 支持；升级 `scripts/validate_ir.py` 新增 **`BEAM_OUTSIDE_COLUMN`（`FRAME_BEAM_COL_CONTAINED_OK`）** 硬门禁；
  - 交付 **`outputs/simple02/simple02_FULL_22G101_v4.dxf`**（含 24 张分图），全量通过 `validate_ir.py` **`0 Errors`**、**`25/25` DXF ALL PASS**（`in_col=0, in_beam=0, dup_obs=0, non_line=0, bad_w=0, unclosed=0`）与 7 组角柱/走道/楼梯间/基础/机房放大图视觉核验，并固化入 `ADR-011` 与 Skill 第 10 节。

- [x] **Phase 3.4 `ADR-012` 手机实拍高难度老图突破：`simple04`（案例 D · 1991 3 层全现浇 RC 框架大悬挑洗衣房/浴室）全楼 4 层 7 图完整交付与经验固化**：
  - 全套 17 页 25MP 结构 + 6 页 12MP 建筑手机实拍图（零缺页）经 LAB 背景除法去阴影增强 + 2x 局部精读与 4 角柱心透视单应性叠图校核，精准还原倒 T 形柱下条基（`TJ1/TJ2/TJ3` + `JZL1/1a/2/6` + `DJp1(ZJ1)` + `JL3/4/5`）、全高 3.30m 南侧无柱大悬挑（`LL1/LL2/LL5/LL6/LL7/LL9/LL10`）、室外楼梯（`TB1/TB2/TL/TZ`）、三层重载水箱间（`L6/L7/L8/双L9` + `KL2` 三道吊筋 + 跨板筋）与 2% 坡上人屋面；以 `E~F` 跨 `L=3025 vs 3030`（5mm 差）与 `TL=1750mm` 毫米级自洽互证 `KL1(-5mm)`/`LL2(-30mm)` 偏心；
  - 响应 AutoCAD 实图审图意见，升级 `scripts/render_dxf.py` 新增 **三面支承自由边板边线（`free_edges`）**、**`stair_flight` 室外梯段**、**`hatch_wet` 湿区点填** 与 **SHX 安全字符净化器（`sanitize_shx_text`，彻底根治 `①~⑥` 在 AutoCAD 大字体中显示 `?` 问号问题）**；
  - 交付全楼 4 层 7 张标准图（`outputs/simple04/simple04_FULL_22G101_v1.dxf` + 7 张 `(0,0)` 独立分图）与全楼纯 A 类（30 年 · 旧标号 `200#`/`3号钢`/`16锰钢` 从严口径）P1.5 报告（10 项 `S04-DIFF-01~10`，含捕获 `结施 13` 全部三层 `LL2/LL6/LL10` `B~C` 跨同源误标 `3300 vs 3900`、场地防空洞、300mm 梁宽单排 `5Φ25` 净距不足、浴室 10mm 找坡冲突、水箱间/仓库荷载缺位与竣工手写变更），全量通过 `validate_ir.py` `0 Errors` 与 **`8/8` DXF ALL PASS**（新增 `bad_shx=0` 十项门禁）并同步固化入 `ADR-012` 与仓库 Skill。

- [x] **Phase 3.5 `ADR-013` 通用型中文 Skill 重构与配套脚本防阻断加固**：
  - 将 `.agents/skills/arch-scan-to-cad/` 彻底去样例过拟合（`0` 样例编号、`0` 内部 `ADR`、`0` 平台专属命令、`0` 绝对路径、`0` 断链），重构为「89 行精简中文 `SKILL.md`（双语 YAML 触发头 + 4 红线 + Step 0 四模式智能分流）+ 4 份自包含中文主题参考文档（`input-and-image-prep.md`、`structural-reading-audit.md`、`cad-tssd-22g101.md`、`ir-schema-and-tools.md`）」，支持仓库模式与脱离仓库独立降级模式，适配多大模型与多 Agent 平台；
  - 同步加固 `scripts/validate_ir.py`（支持 `partial`/`missing_general_notes`/`--partial` 降级放行与 `UNKNOWN` 占位）、`scripts/render_report.py`（消除 `seismic`/`materials` 缺失 `KeyError`，无建筑图时自动切换「结构图内矛盾审计」视图）、`scripts/render_dxf.py`（`include_default_kz_table` 默认改 `False`、动态生成材料保真/缺总说明声明、新增 `sheet_modes` 单图出图），全部通过模式 B（仅结构图）、模式 C（残缺单页缺总说明）及既有全楼完整 IR 零回归测试。

- [x] **Phase 3.6 `ADR-014` 超大型公建案例 `simple05`（2003 · 51,348 m² 商业综合楼，12 层 22 张主图）全量 `v4` 1:1 精转与 Skill/引擎升级**：
  - 突破 `147.0m × 95.4m` 东西双区 22 张施工图合图排版难题，完成全楼 **12 个结构层 22 张施工图**（桩位图 `PILE`、承台基础图 `FND`、以及 `±0.000`/`6.000`/`12.000`/`17.500`/`21.500m` 东西双区各板图+梁图），零重叠装配入单张总 DXF（`outputs/simple05/simple05_FULL_EXACT_v4.dxf`）+ 22 张 `(0,0)` 独立分图；
  - 完成全 10 个上部楼层 **梁纵筋 100% `HRB400`（`%%132`）/ 箍筋 `HPB235`（`%%130`）** 校正、补齐 `6.000m` 东区楼梯四南侧 2 根漏绘竖向次梁、全量补齐梁原位支座筋/跨中筋、落实全部外围及 `880mm` 伸缩缝边梁外皮 0mm 齐平柱外皮偏心、并对 10 层全部连续次梁支座逐一对照原图 1:1 修正为双排/三排配筋（`4/2`、`4/3`、`4/4`、`5/2`、`5/3`、`5/4`、`5/5`、`4/4/2`、`5/5/2`）；
  - 升级 `scripts/render_dxf.py` 与 `scripts/render_report.py`：默认不在楼板平面图上打印原图编号（`PLAN_TAGS=0`），改为直接注写实配钢筋规格与伸出长度，同时在每张板施工图右侧说明栏与审计报告第六章自动按原图数字序 `(1), (2), ...` 生成「原图楼板支座负筋/底筋编号配筋校对对照表」；将「看不清钢筋符号必向用户确认」「次梁多排严禁模板化」「板图去编号+附原图编号对照表」三大铁律永久固化入 `.agents/skills/arch-scan-to-cad/`；
  - 全量通过 4 层硬核质检：`validate_ir.py` **`0 Errors`**（49 项通过）、`22` 张外图框 **`overlaps=0`**、**`23/23` DXF ALL PASS**（扫描 `25,328` 处文字，10 张梁图 `HRB335=0`，10 张板图 `PLAN_TAGS=0` 且 `ORIG_TABLE=OK`）及 7 组高倍率视觉放大复检。

- [x] **Phase 3.7 `ADR-015` 改造加固/建模导图级逐板块完整四向板筋与楼板钢筋/文字双重零碰撞避让（`simple05` `v6` `23/23` PASS）**：
  - 升级 `scripts/render_dxf.py`：`PlacementManager` 升级为 2D 空间哈希网格（`O(1)` 碰撞查询）；新增三段式筋体+弯钩精确障碍注册（`_add_bar_geom_to_pm`）；落地「负筋 `0.65` 错轨主动避让 + 底筋 `0.36` 主动避开全部负筋轨道与伸出端头」的钢筋避让引擎与「100% `SLAB_TEXT` 经 `_place_smart()` 多候选避让」的文字避让引擎，并支持可选 `default_bottom_rebar`；
  - 将 `simple05` 全楼 10 个上部楼层井字梁板格沿真实次梁拓扑拆解为 **`3,358` 个独立封闭板块**（`6,677` 根底筋 + `7,230` 根四边支座负筋，共享内边严格去重、外边/洞口边/降板错台边严格单侧内锚），同步捕获并清零西区 4 处大跨板与小板重叠边界；
  - 交付 **`outputs/simple05/simple05_FULL_EXACT_v6.dxf`** + 22 张独立分图 + 刷新报告与校对总表，全量通过 `validate_ir.py` **`0 Errors`**（49 项通过，7,230 根负筋零悬空）、**`23/23` DXF ALL PASS**（扫描 **`75,268` 处文字**，全 10 张板图 **`TXT_OV = 0`**、**`BAR_COL_OV = 0`**、**`NON132 = 0`**、右侧对照表距图签净空 `+5,155mm ~ +70,615mm`）及 6 组高倍率视觉复检，并永久固化入 `ADR-015` 与仓库 Skill。

- [x] **Phase 3.8 `ADR-016` 结构层高及混凝土强度等级表（`story_table`）全图附带与 `simple05` `v8` 交付**：
  - 固化楼板「完整绘图 vs 简化表示」双模式，升级 `render_dxf.py`、`validate_ir.py` 与 `render_report.py` 默认全图附带自下而上式结构层高表，交付 `simple05_FULL_EXACT_v8.dxf`。

- [x] **Phase 4.1 `ADR-017` P2 老图转三维结构模型（「一核四路 · 四选一」架构 + 路线 1 `.ydb` 全闭环 + 强制交互对齐 Skill）**：
  - 完成一手源码与二进制拆包深度可行性调研（`docs/research/p2-modeling-feasibility.md`）与架构决策归档（`ADR-017`），纳管 `.agents/skills/yjk-database/` 及 30KB 跨设备压缩基准模板 `mini.ydb.zlib`；
  - 落地共用拓扑与诊断内核 `scripts/model_core.py`（并接入 `validate_ir.py --check-modeling`）：内置 `--diagnose` 建模前预检清单，严格执行上部结构过滤、历史混凝土近似映射与显式双通道告知（如 `200# → C20`）、跨内稀疏 `section_override` 变截面保真切分、中间支承柱共节点打断、无梁挑板自由边 `100×100` 虚梁封边、右手螺旋偏心不变式、闭合房间搜板及半层梯梁/孤立短梯柱 `TZ` 协同处理；
  - 落地路线 1 离线建模器 `scripts/build_ydb.py` 与三道门禁反演校验器 `scripts/validate_ydb.py`，在 `simple01~05` 全仓 5 套真实案例（含砖混 727 墙洞、3.3m 大悬挑变截面框架、147m 双区 7,771 梁综合楼）实测全部 `passed: true`（`ID` 外键与 `idNew` 镜像断链均为 `0`，柱中心反演误差 `0.00mm`）；
  - 落地跨机零硬编码环境探测器 `scripts/probe_env.py`（含 `--dump-pkpm-api` AST 签名提取）、YJK 9.0 双模驱动 `scripts/yjk_api_driver.py`（兼容路线 2 `direct_pipe` 与路线 4 `YJK Agent` `bridge`，含 `config.json` 自动补丁）、路线 3 打包器 `scripts/pkpm_agent_pack.py` 以及强制先对齐再建模的仓库级技能 `.agents/skills/arch-scan-to-model/SKILL.md`。

- [x] **Phase 4.5 `ADR-022` `simple06`（1993 会馆主楼 · 全楼 7 层 20 图 + 39 截图审计报告）精转验收与 Skill 经验固化**：
  - 完整还原 45° 纯砖混斜翼 `W45`（`WB` 500mm 内凹折墙、`W2/W4` 双卫 600mm 双壁管井配 `M十八`、`W3` 背靠背壁橱 `Z` 形折墙与 `L` 形玄关板、`XB1~XB4` 精准分带）、乙段二层西翼多段折形/错台外墙与内庭院、乙段屋面正八角形多功能厅及基础平面 `96` 段条基上下对齐；
  - 落地 4 项结构交圈硬门禁、探索者 TSSD 标准 `|×|` 墙洞与圈梁避让、旋转 OBB 文字避让、第四章图文证据卡片与高清压缩 HTML 报告，全部沉淀入 `SKILL.md`、`references/`、`docs/knowledge/cad-ezdxf-tssd-spec.md` 与 `ADR-022`；全仓 `pytest` **28/28 PASS**，`simple06` **20/20 DXF ALL PASS（`slab_text_overlaps=0`）**。

---

## 下一步待办（Next Up）
- [x] **Phase 4.1 共用建模内核 + 路线 1 `.ydb` 生成与反演门禁 + 四路线驱动骨架落地**
- [ ] **Phase 4.1 真机导入验收**：用户在正版 YJK（及 PKPM 导入 YDB）中打开测试 `outputs/simple04/simple04_upper.ydb`，反馈三维视图与总信息读取情况
- [ ] **Phase 4.2 路线 2 & 路线 4 真机联调**：在装有 YJK 9.0 + YJK Agent + CPython 3.12 的环境实测 `scripts/yjk_api_driver.py`（`bridge` 与 `direct_pipe` 双模）
- [ ] **Phase 4.3 路线 3 真机探测与联调**：在装有 `PKPM 2027R1.0-64+` 的环境运行 `python scripts/probe_env.py --dump-pkpm-api` 提取完整 `PKPMMCP/Base.py` 签名并实测 PKPM Agent 一键建模
- [ ] **Phase 4.4 二期进阶能力**：开发基于建筑房间功能 + 当代荷载规范 + 建筑做法与隔墙布置的楼面恒活载与梁间线荷载自动推导模块
- [ ] **Git 提交与跨设备推送**：待用户确认后执行 `git add` / `git commit` / `git push` 同步至远程仓库
- [ ] **`simple06` 建模缺陷**：`build_ydb.py outputs/simple06/simple06_ir.json` 在 `model_core.resolve_pt` 抛 `KeyError: ''`（某柱 `grid_pos` 轴号为空，疑似 45° 斜翼 `W45` 轴网未映射），斜交轴网案例暂无法生成 `.ydb`

---

## 交接备忘（Handoff Notes）
- 远程仓库地址：`https://github.com/aylxwx/arch-scan-to-cad.git`
- **集团技术建设会议汇报 PPT（2026-12-11）**：`outputs/老旧建筑结构图纸智能转绘与三维建模工具-集团技术建设会议汇报.pptx`（41 页可编辑 PPTX，土木配色，CAD 截图全部从各案例最新 DXF 现场渲染）；ppt-master 工程目录 `outputs/ppt-report_20261211/`（`svg_output/`、`images/`、`notes/`）。
- 运行环境：项目根目录 `.venv`（`pip install -r requirements.txt`，含 `shapely>=2.0.0`），全脚本零硬编码绝对路径。
- 本地五大真实案例全楼最新验收产物（合计 **85 张标准 `22G101` + TSSD 施工图**，均位于被 `.gitignore` 忽略的 `outputs/`）：
  - **`simple01`（2003 · 案例 A，全楼 8 层 15 图 `v3`）**：`outputs/simple01/simple01_FULL_22G101_v3.dxf`、`simple01_FULL_report.html`
  - **`simple03`（1994 · 案例 C，全楼 9 层 17 图 `v3`，含 `22G101-3` 基础平法与双向打断梁线）**：`outputs/simple03/simple03_FULL_22G101_v3.dxf`、`simple03_FULL_report.html`
  - **`simple02`（1990 · 案例 B，全楼 13 层 24 图 `v4`，含 221 桩、附房、梁柱外皮齐平偏心与双向打断梁线）**：`outputs/simple02/simple02_FULL_22G101_v4.dxf`、`simple02_FULL_report.html`
  - **`simple04`（1991 · 案例 D 手机实拍，全楼 4 层 7 图 `v1`，含倒 T 条基、3.3m 大悬挑、室外梯、自由边板边线与 `bad_shx=0`）**：`outputs/simple04/simple04_FULL_22G101_v1.dxf`、`outputs/simple04/sheets/simple04_FULL_22G101_v1_*.dxf`、`simple04_FULL_report.html` & `.md`
  - **`simple05`（2003 · 案例 E 5.1 万㎡商业综合楼，全楼 12 层 22 图 `v8`，3,358 独立板块完整四向 `HRB400` 配筋 + 钢筋/文字零碰撞避让 + 全 22 图紧凑版结构层高表 + 梁三排筋 `22G101-1` + 原图编号配筋对照表）**：`outputs/simple05/simple05_FULL_EXACT_v8.dxf`、`outputs/simple05/simple05_FULL_report.html` & `.md`、`outputs/simple05/simple05_slab_rebar_table.md`
  - **`simple06`（1993 · 案例 F 综合会馆主楼，全楼 7 层 20 图，45° 纯砖混斜翼 `W45` 折墙/管井/`Z`形壁橱 + 乙段西翼折墙 + 正八角多功能厅 + 全楼探索者 `|×|` 结构墙洞 + 39 张高清原图截图 11.09 MB 自包含 HTML 审计报告）**：`outputs/simple06/simple06_22G101.dxf`、`outputs/simple06/sheets/*.dxf`（20/20 PASS）、`outputs/simple06/simple06_audit_report.html` & `.md`

---

## 里程碑日志
| 日期 | 摘要 |
| :--- | :--- |
| 2026-11-30 | 创建仓库 `arch-scan-to-cad`，建立跨设备文件化上下文体系 |
| 2026-12-01 | 完成需求对齐（PRD + ADR-002~005）、3 组真实医院老图巡检诊断、6 项 `/grill-me` 决策（ADR-006~007）及 Phase 0 全套知识库与开源调研 |
| 2026-12-01 | 落地 4 个极薄确定性脚本，通过 4 关口交互闭环产出 `simple01` 二层首版 `.dxf` 与 C 类规范/建结比对报告 |
| 2026-12-01 | 吸收真实设计院 TSSD 平法样板图规范与设计师 9 项审图意见，完成 `render_dxf.py`（`shapely` 布尔截断闭合 + `PL=50mm` 板筋 + `22G101` 标准引线 + `width=0.7` + 全局避让）与 `simple01` 二层精确 IR 升级，交付 `simple01_2F_22G101_v2.dxf` |
| 2026-12-01 | 完成 `simple01` 二层 v4 终检交付（全文字纯 `(0,0)` 基线对齐、176 根柱/GZ 1:1 补全）并将完整流程与 AutoCAD/TSSD 避坑经验固化为仓库级 Skill（`.agents/skills/arch-scan-to-cad/`） |
| 2026-12-01 | 完成 `simple01` 全楼 8 层（基础 + 2F~6F + 屋面 + 机房，15 张 22G101 施工图）与 12 项全楼级工程缺陷深度审计报告，通过 16 份 DXF 零误差 4 层质检并获阶段性验收 |
| 2026-12-01 | 完成 `simple03`（案例 C 医院 1994）21 页原生解码、固化 `ADR-009` 纯正 22G101+TSSD 重构引擎升级与 `3.600m` 二层标杆层（`v4` 根治 GZ 错台与梁角闭合） |
| 2026-12-02 | 完成 `simple03` 全楼 9 个结构层（基础 `FND` + `2F~6F` + `7F` 手术室 + `RF` 屋面 + `MR` 机房，**17 张 `22G101` 施工图**）与 **12 项全楼 B 类工程缺陷审计报告**，通过 `18/18` DXF 零误差 4 层质检 |
| 2026-12-02 | 固化 `ADR-010` 与全套 Skill/避坑规范，升级桩基(`FND_PILE`)/分数轴号/`200#-300#`/缺页专章引擎，完成第三案例 **`simple02`（案例 B 医院 1990）**全册解码、4 图标杆与 11 项 `结施 24~50` 缺失索引审计 |
| 2026-12-02 | 响应实图复审，落地 **`ADR-011`**：升级 `22G101-3` 基础平法/最宽底线/`PUB_DIM` 规则、重写「全梁统一双向打断原生 `LINE` 引擎」（零跨口隔线/零穿柱/零重线盖帽）与逐段柱偏心 `TSSD_CDIM_100`，并完成三大真实医院案例全楼 **`v3`** 收官交付（**`simple01` 15 图 + `simple03` 17 图 + `simple02` 24 图 = 56 张施工图、`59/59` DXF 零误差通过！**） |
| 2026-12-02 | 完成全仓案例名称脱敏、历史清理并正式切换为 GitHub 公开仓库 |
| 2026-12-02 | 落地框架梁-柱外皮齐平偏心（`simple02 v4` `25/25` PASS）、次梁自动吸附与 `BEAM_OUTSIDE_COLUMN` 硬门禁，并全量同步固化入仓库 Skill（`SKILL.md` + `autocad-tssd-pitfalls.md` 第 10~11 节）与 `cad-ezdxf-tssd-spec.md` |
| 2026-12-02 | 攻克手机实拍高难度老图 **`simple04`（案例 D · 1991 全楼 4 层 7 图 + 纯 A 类 P1.5 10 项审计报告）**，落地 `ADR-012`（`free_edges` 自由边板边线、`stair_flight`、`hatch_wet`、SHX 安全转译 `bad_shx=0` 门禁与 4 点透视单应性校核），`8/8` DXF 全绿通过并同步固化至仓库 Skill |
| 2026-12-02 | 完成 **`ADR-013` 通用型中文 Skill 重构与配套脚本防阻断加固**：`SKILL.md` 精简至 89 行中文 + 4 份主题化中文 `references/`，建立四模式智能分流（完整/仅结构/残缺单页/纯审计）与跨 Agent 降级指引，并根除脚本样例硬编码与缺字段崩溃，多场景回归与卫生审计全绿通过 |
| 2026-12-03 | 完成 **`simple05`（5.1 万㎡商业综合楼 12 层 22 图 `v4~v5`）全量 1:1 精转与 `ADR-014` 固化**：实现单张总 DXF 零重叠排图（`overlaps=0`）、全楼梁/板 `HRB400` 及连续次梁多排/梁三排筋 `22G101-1` 实录、楼板去编号直标实配+自动生成原图编号配筋对照表，并将“零漏项、零编造、遇不清必向用户确认”铁律写入 Skill |
| 2026-12-03 | 完成 **`ADR-015` 改造加固/建模导图级 `v6` 升级**：全楼 10 层楼板拆解为 **`3,358` 个独立封闭板块**（`6,677` 根双向底筋 + `7,230` 根四向负筋，共享边严去重），升级 `render_dxf.py` 空间哈希 2D 避让与钢筋错轨避让，实测 `23/23` DXF（`75,268` 处文字）全绿通过且 **`TXT_OV=0`、`BAR_COL_OV=0`**，经验固化入 Skill |
| 2026-12-04 | 固化楼板「完整绘图 vs 简化表示」用户双模式选项，并落地 **`ADR-016` 紧凑版设计院自下而上式「结构层高及混凝土强度等级表」（默认全图附带）**（`render_dxf.py` + `validate_ir.py` 标高-层高数学闭合门禁 + `render_report.py` 同步输出），交付 **`simple05` `v8`**（全 22/22 图附带紧凑层高表且 `23/23` DXF 全绿，同步捕出西区柱大样 `4570 vs 4550` 20mm 笔误 `S05-DIFF-04`） |
| 2026-12-04 | 完成 **Phase 4.1（P2 三维结构建模 `ADR-017`）**：沉淀深度可行性调研报告、纳管 `yjk-database` 技能与 30KB 基准模板，交付共用内核 `model_core.py`、路线 1 `build_ydb.py` + `validate_ydb.py`、环境探测器 `probe_env.py`、路线 2/4 `yjk_api_driver.py`、路线 3 `pkpm_agent_pack.py` 与强制交互对齐技能 `arch-scan-to-model`，全仓 5 套真实案例 `.ydb` 反演校验 100% 零误差通过 |
| 2026-12-06 | 完成 **转图 v9 终局体系（`ADR-018`）**：对齐公司标准 `图层线形.dxf`（`$LTSCALE=10*scale`、语义分离图层）、真实俯视梁边虚实投影、加粗梁内吊筋/附加箍筋、全图紧凑层高表、通用结构节点与柱配筋大样引擎及 15 项自动门禁 `audit_dxf.py`，交付 `simple05_FULL_EXACT_v12.dxf`（27 张完整结构图） |
| 2026-12-07 | 完成 **第一性原理全仓深度审查与 Phase A/B/C 一步到位升级（`ADR-019` + `ADR-020`）**：清零全部 28 项 P0 工程/安全漏洞；抽出 `scripts/core/` SSOT 内核与正式 `ir_schema.json`；`model_core.py` 空间哈希提速 30.6×（`98.27s → 3.21s`）；交付五大 Phase C 闭环工具（`preprocess.py overlay`、`apply_decisions.py`、`check_capacity_gap.py` 红/黄/绿配筋缺口热力图、`export_bom.py`、`import_legacy_dxf.py`）并建成 `tests/` 自动化测试套件（`21/21` PASS · 0 告警） |
| 2026-12-08 | 完成 **跨 Agent 与国产/弱模型「一核双档（Dual-Gear）」硬门禁重构（`ADR-021`）**：先打回退标签 `v2.0-pre-dual-gear` + 本地快照备份；落地两阶段硬门禁总控 `cad_workflow.py`（双硬锁 + 极简 CSV 分片 + 单步教练 `next` + 《原图完全理解与构件清点确认书》）、`ir_normalizer.py`、`validate_ir.py` 6 项防偷懒完整性门禁、`preprocess.py` 75% 省流标尺切片与矢量 PDF 0-Token 提字，以及零损 Antigravity+Neon 的双档 Skill；`pytest tests -v` **26/26 全绿 0 告警** |
| 2026-12-09 | 完成 **Phase 4.5 `ADR-022` 复杂多体系案例 `simple06`（7 层 20 图 + 39 截图 HTML 报告）全量精转验收与经验固化**：新增 4 项结构交圈/完整负筋硬门禁、探索者 TSSD 标准 `|×|` 墙洞与圈梁避让、斜翼旋转 OBB 避让及全证据图文压缩 HTML 报告；全部实战规范固化至 `SKILL.md` 及 `references/`，`simple06` **20/20 DXF 全绿（0 重叠）**，全仓 **`pytest` 28/28 全绿** |
