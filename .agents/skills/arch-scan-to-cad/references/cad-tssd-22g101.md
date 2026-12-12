# 公司标准图层线形 + 探索者 TSSD / YJK 兼容 `22G101` 制图与门禁规范

本文档固化**第一优先：公司标准图层线形（源自标准样板 `图层线形.dxf`）**与**第二优先：探索者 TSSD / `22G101` 语义补齐规则**，用于**阶段 4（CAD 出图、大样绘制、脚本维护与 4 层交付门禁）**。机器可读版本同步位于 [layer-standard.json](./layer-standard.json)。

---

## 1. DXF 基础环境、全局线型比例与标准图层表

### 1.1 基础环境与全局线型比例（根治虚线过密铁律）
- **DXF 版本**：`R2010`（`AC1024`），`ezdxf.new("R2010", setup=True)`。
- **单位与全局线型比例**：
  - 模型空间 **1:1 毫米绘制**（`$INSUNITS = 4`，`$MEASUREMENT = 1`，`$DIMSCALE = scale`）；
  - **全局线型比例强制 `$LTSCALE = 10.0 * scale`（1:100 出图时为 `1000.0`），`$CELTSCALE = 1.0`，`$PSLTSCALE = 0`**；
  - 安装公司标准 3 种线型数组（与 `$LTSCALE = 1000.0` 配套）：
    - `DOTE`：`[2.42, 2.0, -0.2, 0.02, -0.2]` → 1:100 下为 `2000mm` 长划 / `200mm` 空 / `20mm` 点 / `200mm` 空（轴线与大样轴线）；
    - `DASHED`：`[0.75, 0.5, -0.25]` → 1:100 下为 `500mm` 划 / `250mm` 空（一般位置梁虚线，清晰不密糊）；
    - `DASH`：`[0.35, 0.25, -0.1]` → 1:100 下为 `250mm` 划 / `100mm` 空（降板线/细虚线）。
- **标注样式**：`TSSD_DIM_<S>`（轴网三道尺寸 `dimtxt=3.0`）、`TSSD_FDIM_<S>`（基础/板洞/挑板 `dimtxt=2.0`）、`TSSD_CDIM_<S>`（柱偏心分寸 `dimtxt=1.05`）、`TSSD_DETL_<S>_<DS>`（大样标注 `dimlfac = DS / S` 自动显示真实 mm）。

### 1.2 标准图层、颜色与语义分离体系（公司标准优先 + TSSD 语义补齐）

| 分组 | 图层名 | 工程语义（供程序/BIM 自动识别） | ACI 颜色 | 线型 | 线宽 | 打印 |
| :--- | :--- | :--- | :---: | :--- | :---: | :---: |
| **通用** | `TITL` | 图名、详图标题与 `60mm` 加粗双下划线 | `7` | `Continuous` | `35` | 是 |
| | `CGB` | 层高表表格线、分隔线与右侧斜线括号 | `7` | `Continuous` | `18` | 是 |
| | `TAB` | 其他配筋表/原图编号对照表表格线 | `83` | `Continuous` | `18` | 是 |
| | `TEXT` | 图纸说明、表内文字与图签文字 | `7` | `Continuous` | `20` | 是 |
| | `INDX` / `THIN` / `THIC` / `DIM` | 剖切索引 / 细线 / 加粗线 / 通用标注 | `3`/`3`/`6`/`3` | `Continuous` | `18`~`50` | 是 |
| | `PUB_TBOX` | 图框与标题栏外框 | `7` | `Continuous` | `35` | 是 |
| **轴网** | `AXIS` | 定位轴线（公司标准） | `9` | `DOTE` | `15` | 是 |
| | `AXIS_NUM` / `AXIS_TEXT` / `AXIS_DIM` | 轴号圈 / 轴号文字 / 轴网三道尺寸 | `7`/`7`/`3` | `Continuous` | `18`/`18`/`15` | 是 |
| **柱墙** | `COLU` / **`COLU_HATCH`** | 框架柱**外轮廓**（0 填充） / **柱实体填充（BYLAYER）** | `7` / `253` | `Continuous` | `40` / `13` | 是 |
| | `COLU_TH` / **`COLU_TH_HATCH`** | 剪力墙边缘构件(`YBZ`/`GBZ`)轮廓 / 填充 | `7` / `253` | `Continuous` | `40` / `13` | 是 |
| | `COLU_GZ` / `COLU_DIM` / `COLU_TEXT` / `COLU_TH_TEXT` | 构造柱轮廓（填充居 `COLU_HATCH`） / 柱偏心尺寸 / 柱编号注写 | `6`/`3`/`7`/`7` | `Continuous` | `35`~`15` | 是 |
| | `WALL` / **`WALL_HATCH`** | 承重砖墙·剪力墙轮廓（0 填充） / 剪力墙填充 | `2` / `253` | `Continuous` | `40` / `13` | 是 |
| | `WALL_HOLE` / `WALL_BEAM` / `WALL_TEXT` / `WALL_PART` | 探索者结构墙洞（`WALL`连续双黄线 + `WALL_HOLE`白实线两端封口+对角`×`线，禁用建筑门窗画法）/ 剪力墙连梁(`LL`) / 墙标注 / 轻质隔墙 | `7`/`6`/`7`/`8` | `Cont`/`Cont`/`Cont`/`DASH` | `18`~`30` | 是 |
| **梁** | **`BEAM`** / **`BEAM_CON`** | 一般位置框架主梁（双侧有板，**虚线**） / 边梁·洞口边主梁（**实线**） | `4` / `4` | **`DASHED`** / **`Continuous`** | `30` / `35` | 是 |
| | **`BEAM_SE`** / **`BEAM_SE_CON`** | 一般位置次梁（双侧有板，**虚线**） / 边次梁·洞口边次梁（**实线**） | `144` / `144` | **`DASHED`** / **`Continuous`** | `25` / `30` | 是 |
| | **`BEAM_CONC_TEXT`** | 梁集中标注文字、引出线与重复梁编号（独立语义层） | `3` | `Continuous` | `20` | 是 |
| | **`BEAM_INSITU_TEXT`** | 梁原位标注（左右支座负筋/跨中底筋/单跨覆盖） | `2` | `Continuous` | `20` | 是 |
| | **`BEAM_ADD`** / **`BEAM_ADD_TEXT`** | 加粗附加箍筋与吊筋 PL（**严禁超梁宽**） / 吊筋规格文字 | `1` / `1` | `Continuous` | `30` / `20` | 是 |
| | `BEAM_DIM` / `BEAM_QL` | 梁定位尺寸 / 砌体圈梁中心线 | `3` / `140` | `Cont` / `DOTE` | `15` / `20` | 是 |
| **板** | `FLOOR` / `FLOOR_DIM` / `FLOOR_HATCH` | 悬挑自由边·降板边·梯段 / 挑板尺寸 / 降板湿区 `DOTS` 填充 | `7`/`80`/`253` | `Continuous` | `30`/`15`/`13` | 是 |
| | **`FLOOR_HOLE`** / **`FLOOR_HOLE_DIM`** | **开洞闭合外框+X叉/对角/扶梯符号（不加多余角部三角填充）** / 洞口尺寸 | `7`/`110` | `Continuous` | `30`/`15` | 是 |
| | `SLAB_REIN_BOT` / `SLAB_REIN_TOP` | 板底筋 `50mm` 加粗 PL / 板顶负筋·跨板筋 `50mm` 加粗 PL | `6` / `1` | `Continuous` | `50` / `50` | 是 |
| | **`SLAB_BOT_TEXT`** / **`SLAB_TOP_TEXT`** / **`SLAB_TOP_LEN`** | 板底筋规格 / 板顶负筋规格 / 负筋伸出长度（**三层严格分离**） | `6`/`3`/`2` | `Continuous` | `20`/`20`/`18` | 是 |
| | **`SLAB_TAG`** / **`FLOOR_TEXT`** / `SLAB_YKB` | 精简画法楼板编号(`LB1`) / 板厚`h=xxx`·高差·洞名 / 预制板 | `4`/`7`/`150` | `Continuous` | `20` | 是 |
| **基础** | `BASE` / `BASE_BEAM` / `BASE_DIM` / `BASE_TEXT` | 条基·独基实线 / 基础梁虚线 / 基础尺寸 / 基础平法文字 | `7`/`4`/`3`/`7` | `Cont`/`DASHED`/`Cont`/`Cont` | `35`~`15` | 是 |
| | `CAP` / `CAP_TEXT` / `PILE` / `PILE_AXIS` / `FND_RAFT` | 桩承台 / 承台字 / 桩位 / 桩轴线 / 筏板虚框 | `50`/`7`/`134`/`210`/`8` | `Cont`/`Cont`/`Cont`/`DOTE`/`DASH` | `35`~`15` | 是 |
| **大样** | **`DETL`** / **`DETL_AXIS`** / **`DETL_HATCH`** | 大样混凝土剖面外框与锯齿截断线 / 大样轴线 / 剖面填充(`AR-CONC`/`ANSI31`) | `7`/`200`/`253` | `Cont`/`DOTE`/`Cont` | `30`/`15`/`13` | 是 |
| | **`REIN`** / **`DETL_DIM`** / **`DETL_TEXT`** | 大样加粗钢筋 PL 与实心红圆点 / 大样实尺标注 / 引出配筋与标高三角 | `1`/`3`/`7` | `Continuous` | `40`/`15`/`20` | 是 |
| **校核** | `CHECK_REVIEW` / `CHECK_ARCH_DIFF` / `CHECK_ORIG_TAG` | 存疑缺图云线 / 差异云线 / 原号溯源（**全部默认不打印**） | `1`/`30`/`9` | `Continuous` | `35`/`35`/`13` | **否** |

---

## 2. AutoCAD + SHX 大字体排版三大铁律 & 文字大小双模式

1. **100% 纯 `(halign=0, valign=0)` 左下基线定位 + 显式 `"width": 0.7`**：所有文字必须通过 `add_text()` 计算精确左下角基点以纯 `LEFT` 写入，且每个 `TEXT` 显式设 `width=0.7`。
2. **钢筋符号编码与 SHX 防 `?` 净化**：严禁输出裸 Unicode `Φ/φ/∅`，必须使用 `%%130`(一级)/`%%131`(二级)/`%%132`(三级)/`%%133`(四级)；禁止 `①~⑩`、`→`、`≈`、`≤`、`≥`、`·`、`γ` 等 SHX 缺失字符。
3. **文字大小双模式（开工前与用户对齐）**：
   - **自适应模式（默认，`text_size_mode="adaptive"`）**：根据板跨密度分档动态调节字高并经 `PlacementManager` 保证 `TXT_OV == 0`；
   - **固定字号模式（`text_size_mode="fixed"`, `fixed_text_height_mm=<mm>`）**：按用户指定纸面字高统一出字（仍运行 `PlacementManager` 避让）。

---

## 3. 结构模板一致化、柱墙填充分离与加粗梁内吊筋/附加箍筋

1. **柱/墙轮廓与填充严格分离 + 探索者标准结构墙洞画法 + 柱图完整尺寸标注（`COLU_DIM`）**：
   - `COLU`/`COLU_TH`/`COLU_GZ`/`WALL` 只放闭合 `LWPOLYLINE` 轮廓；所有 `SOLID` 填充放 `COLU_HATCH`/`COLU_TH_HATCH`/`WALL_HATCH`，且必须传 **`color=256`（BYLAYER）** 确保填充遵循图层色（ACI `253`）而非默认白色！
   - **探索者标准结构墙洞画法（`WALL_HOLE`，严禁建筑门窗画法）**：对照公司样板 `图层线形.dxf`，砌体/剪力墙洞口统一采用 **`WALL` 保持连续双黄线 + `WALL_HOLE`（白色 `ACI 7`、`Continuous` 实线）绘制两端垂墙封口线与对角 `×` 交叉线**（4 线结构墙洞符号，严禁画建筑四线窗扇或双虚线门）；剪力墙 `WALL_HATCH` 在洞口内自动断开；墙顶圈梁（`kind="ring_beam"`）与普通框架/次梁物理分离，确保圈梁绝不覆盖或吞掉 `WALL_HOLE` 墙洞符号。
   - **在柱平法施工图（`mode="column"`）中**，默认必须为每根柱绘制 `COLU_DIM` 截面轴线分寸（`b1|b2`、`h1|h2`，如 `400|400`、`300|300` 或偏心分寸），并自动补全全部偏离轴网柱（`dx_mm`/`dy_mm != 0`）的轴线定位尺寸，经 `PlacementManager` 与 `COLU_TEXT` 零重叠避让。
2. **梁板图结构模板 100% 一致（真实俯视可见性投影）**：
   - 梁平法图、板配筋图、柱墙图共用同一套 `build_and_draw_structural_geometry()` 梁模板：
   - 对统一布尔求并后的每条梁边线，在开洞角点自动切段并仅探测**该边线自身外侧（`-180mm`）**：
     - **该侧无实体楼板遮挡（建筑外边线、洞口临空边、上翻梁或双侧无板梁）→ 可见实线层 `BEAM_CON`/`BEAM_SE_CON`**；
     - **该侧有实体楼板覆盖（边梁/洞口边梁的室内板下内侧边、一般内梁双侧边）→ 被板遮挡虚线层 `BEAM`/`BEAM_SE`**（继承 `DASHED` 线型与 `$LTSCALE=1000`）；
     - 从而精准实现“边梁/洞口边梁外侧实线、内侧虚线，一般位置梁双侧虚线，双侧无板悬空梁/上翻梁双侧实线”。
3. **梁附加箍筋与吊筋（加粗且严禁超出梁宽）**：
   - **附加箍筋**：`BEAM_ADD` 层加粗 `LWPOLYLINE`（`const_width = min(0.30*scale, 0.14*b_mm)`），半长 `tick_half = max(0.5*b_mm - 35, 0.30*b_mm)`，含半线宽仍严格留 `>=20mm` 梁内净空，**绝对不探出梁边**；
   - **吊筋**：`BEAM_ADD` 层加粗梯形弯起 `LWPOLYLINE`（`const_width = min(0.35*scale, 0.15*b_mm)`），同时支持水平梁与竖向梁自动转置，横向半高 `hh = max(min(0.5*b_mm - 40, 130), 0.28*b_mm)` 严格收敛在梁宽以内；配筋规格文字独立置 **`BEAM_ADD_TEXT`** 层。

---

## 4. 现浇板、强化开洞/扶梯/悬挑板与大样图制图规范

1. **楼板语义文字分色分层与旋转 OBB 零碰撞避让**：`SLAB_BOT_TEXT`(洋红) / `SLAB_TOP_TEXT`(绿) / `SLAB_TOP_LEN`(黄) / `SLAB_TAG`(青，精简画法板号) / `FLOOR_TEXT`(白，板厚/高差/洞名)；钢筋 `SLAB_REIN_BOT`(洋红 50mm PL) 与 `SLAB_REIN_TOP`(红 50mm PL) 错轨避让 + `PlacementManager` **旋转 OBB 精确碰撞检测**（覆盖 45° 斜翼与窄小板块的负筋与 `h=xxx` 板厚字高降档避让），保证总图及全部独立分图 **`slab_text_overlaps == 0`**。
2. **板洞、楼梯、扶梯与悬挑板强化表达**（同时同步到梁图模板）：
   - **全房间开洞 / 井道 / 中庭（`kind="opening"`, `opening_style="full_room"`）**：`FLOOR_HOLE` 闭合外框 + 满格 `X` 对角叉线（不添加角部实心三角填充）+ `FLOOR_HOLE_DIM` 洞内尺寸（可选）+ `FLOOR_TEXT` 洞名；
   - **楼梯间开洞（`opening_style="stair"`）**：`FLOOR_HOLE` 闭合外框 + 单对角线 + 梯名；
   - **自动扶梯（`kind="escalator"`）**：`FLOOR_HOLE` 闭合外框 + 两端休息区踏步线 + 方向居中箭头 + 对角线 + 扶梯名称；
   - **悬挑板（`is_cantilever=true`, `free_edges`）**：`FLOOR` 连续自由边实线 + `FLOOR_DIM` 挑出长度尺寸。
3. **结构节点大样与原图柱配筋大样图（`details[]`）**：
   - 图层严格对齐 `图层线形.dxf`：`DETL`（剖面外框与锯齿截断线）、`DETL_AXIS`（`DOTE` 轴线）、`DETL_HATCH`（`AR-CONC` scale=18 / `ANSI31` scale=140，BYLAYER；柱配筋断面内部不加填充以保箍筋与纵筋圆点清晰）、`REIN`（加粗外箍/内复合箍筋 PL、135°抗震弯钩与 BYLAYER 红色实心纵筋圆点）、`DETL_DIM`（按 `DIMLFAC = detail_scale / sheet_scale` 自动标注真实 mm，支持水平/竖向/`aligned` 斜边尺寸）、`DETL_TEXT`（支持单点折线与多筋梳状 `targets` 引出标注及倒三角标高符号）、`TITL`（详图标题自动转换钢筋符号+双下划线）；
   - **柱配筋大样强制随图转绘**：凡原图存在柱配筋断面大样图（如各分区 `1-1 ~ N-N` 柱剖面，含异形/五边形/切角柱），须按分区 `sheet_group`（`max_per_sheet=12`, `grid_cols=4`, `scale=20`）1:1 实尺转绘输出独立柱配筋大样图；
   - IR 中大样局部坐标直接填写**真实毫米（mm）**，渲染器按 `sheet_scale / detail_scale` 自动放大并网格排布，混合比例大样图标题栏自动标 `比例：见各详图`。

---

## 5. 层高表与基础平法要点

- **紧凑版全图层高表**：默认附带于每张平面图（基础/柱/梁/板/大样）右侧，表线居 `CGB`、文字居 `TEXT`，自下而上排列，支持洋红分隔线与右侧斜线括号，`validate_ir.py` 强制校核标高闭合（误差 `<=5mm`）。
- **基础平法**：条基/独基外轮廓居 `BASE`（坡形基础仅绘最宽底边，零多余虚线），承台居 `CAP`，桩位居 `PILE`，基础梁居 `BASE_BEAM`，尺寸居 `BASE_DIM`，平法文字居 `BASE_TEXT`/`CAP_TEXT`。

---

## 6. 交付前 4 层质量门禁（一键自动化）

1. **Layer-1（IR 硬校验）**：`python scripts/validate_ir.py <ir.json> --strict-completeness` → `errors == 0`（含 4 项结构交圈与完整负筋门禁：`SLAB_OVERLAP_COLLISION`、`SLAB_SLICED_BY_BEAM_OR_WALL`、`SLAB_EDGE_UNSUPPORTED`、`SLAB_FULL_MISSING_NEG_BAR`）。
2. **Layer-2（15 项一键 DXF 审计）**：`python scripts/audit_dxf.py <out.dxf> --scale 100 --ir <ir.json>` → **总图及全部独立分图均 `passed == true, failures == 0`**（覆盖 `$LTSCALE=10*scale` 与精确线型周期、零 SHX 问号、`width=0.7`、纯 `(0,0)` 基线、零错写多排筋、BYLAYER 填充、柱墙零混填充、纯 `LINE` 梁与虚实线型、零旧合并层、加粗 `BEAM_ADD` 及全图梁宽零探出、比例自适应板筋、`SLAB` 零叠字、图框零重叠、闭合 `FLOOR_HOLE`、加粗 `REIN`）。
3. **Layer-3（原图叠图 + HTML 图文复核）**：线性/4 点单应性反投影复核零漏项，并核查自包含 HTML 报告已嵌入全部建结差异、印章去色复原、缺详图与注意事项高清截图。
4. **Layer-4（220-DPI 局部高清目视）**：必看斜翼/折形/八角墙与探索者 `|×|` 墙洞、基础条基上下对齐、实虚模板、加粗梁内吊筋、语义分色板筋、开洞/扶梯符号、大样剖面与标高尺寸、层高表净空；若目标 DXF 被 AutoCAD 锁定，递增版本号（`_v2.dxf`）输出。
