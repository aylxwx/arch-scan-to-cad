# 开发进度与跨设备交接（Progress & Handoff）

> 切换设备后，新会话先读本文件和 `docs/decisions.md`，即可恢复上下文。

## 当前状态
- **当前阶段**：**三大跨年代真实医院老图案例（`simple01` 2003 15 图 v3 · `simple03` 1994 17 图 v3 · `simple02` 1990 24 图 v4 = 合计 56 张标准 `22G101` + TSSD 施工图 + 3 份全楼 P1.5 审计报告）已全部升级至设计师锁定的「全梁统一双向打断贯通原生 `LINE` 引擎 + 外围/走道框架梁外皮齐柱外皮精确偏心 + `BEAM_OUTSIDE_COLUMN` 硬门禁」并全量零误差通过！同步固化 `ADR-011` 与仓库 Skill 规则库！**
- **最后更新**：2026-12-02
- **当前目标**：请设计师在 AutoCAD + 探索者 TSSD 中复验新版全楼交付（**`outputs/simple02/simple02_FULL_22G101_v4.dxf`**，全楼 13 层 24 图含外围/走道边梁齐柱外皮偏心与双向打断梁线；及 `simple03_FULL_22G101_v3.dxf`、`simple01_FULL_22G101_v3.dxf`），并执行 Git 跨设备提交。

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

---

## 下一步待办（Next Up）
- [x] **Git 跨设备提交与仓库公开**：完成文档案例名称脱敏、历史清理及 `ADR-010`/`ADR-011`、Skill/规范固化、全梁双向打断 `LINE` 引擎同步，并将仓库设为 GitHub 公开库
- [ ] **Git 提交本次梁柱偏心联动引擎升级**：提交 `scripts/render_dxf.py`、`scripts/validate_ir.py`、`autocad-tssd-pitfalls.md`、`docs/decisions.md` 与 `docs/progress.md`
- [ ] **终审与下一阶段方向确认**：待设计师在 AutoCAD + TSSD 中复验 **`simple02 v4`** 交付后，启动 **Phase 4（新工程接入测试或 P2 YJK 导图衔接）**

---

## 交接备忘（Handoff Notes）
- 远程仓库地址：`https://github.com/aylxwx/arch-scan-to-cad.git`
- 运行环境：项目根目录 `.venv`（`pip install -r requirements.txt`，含 `shapely>=2.0.0`），全脚本零硬编码绝对路径。
- 本地三大真实医院案例全楼最新验收产物（合计 **56 张标准 `22G101` + TSSD 施工图**，均位于被 `.gitignore` 忽略的 `outputs/`）：
  - **`simple01`（2003 · 案例 A 医院，全楼 8 层 15 图 `v3`）**：`outputs/simple01/simple01_FULL_22G101_v3.dxf`、`simple01_FULL_report.html`
  - **`simple03`（1994 · 案例 C 医院，全楼 9 层 17 图 `v3`，含 `22G101-3` 基础平法与双向打断梁线）**：`outputs/simple03/simple03_FULL_22G101_v3.dxf`、`outputs/simple03/sheets/simple03_FULL_22G101_v3_*.dxf`、`simple03_FULL_report.html`
  - **`simple02`（1990 · 案例 B 医院，全楼 13 层 24 图 `v4`，含 221 桩、附房、逐段柱偏心、外围/走道边梁齐柱外皮偏心与双向打断梁线）**：
    - 全楼 24 图总装配 DXF：`outputs/simple02/simple02_FULL_22G101_v4.dxf`
    - 24 张 `(0,0)` 原点独立分图：`outputs/simple02/sheets/simple02_FULL_22G101_v4_*.dxf`（`PILE`, `FND`, `2F~9F`, `RF`, `MR10`, `MR11`）
    - A 类（附 B 类对比）全楼 P1.5 缺页与建结审计报告：`outputs/simple02/simple02_FULL_report.html` & `.md`
    - 结构语义 IR 与硬校验：`outputs/simple02/simple02_full_ir.json` & `full_validation_report.json`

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
