# 公司标准 + 探索者 TSSD / YJK 兼容结构 CAD 与 `ezdxf` 编程控制规范

> **文档状态**：v2.0（`ADR-018` 公司标准优先 + 语义图层严格分离，2026-12-06）
> **适配环境**：第一优先遵循公司标准样板 `图层线形.dxf`；未定义项按探索者 TSSD / `22G101` 补齐；完整机器可读清单见 [.agents/skills/arch-scan-to-cad/references/layer-standard.json](../../.agents/skills/arch-scan-to-cad/references/layer-standard.json)，详版制图与门禁细则见 [.agents/skills/arch-scan-to-cad/references/cad-tssd-22g101.md](../../.agents/skills/arch-scan-to-cad/references/cad-tssd-22g101.md)。

---

## 1. DXF 基础环境与全局线型比例约定

| 配置项 | 标准取值 | 说明与避坑要点 |
| :--- | :--- | :--- |
| **DXF 版本** | `R2010` (`AC1024`) | `ezdxf.new("R2010", setup=True)`；原生 UTF-8 中文支持，全版本 AutoCAD / TSSD / YJK 无警告打开 |
| **绘图单位** | 毫米（mm） | `$INSUNITS = 4`，`$MEASUREMENT = 1`；模型空间 **1:1 实尺绘制** |
| **出图比例** | 默认 **1:100**（大样支持 `1:10`~`1:50`） | 大样以 `sheet_scale / detail_scale` 放大绘制并配合 `DIMLFAC = detail_scale / sheet_scale` 显示真 mm |
| **全局线型比例** | **`$LTSCALE = 10.0 * scale`（1:100 为 `1000.0`）** | 配套公司自定义线型 `DOTE` (`[2.42, 2.0, -0.2, 0.02, -0.2]`)、`DASHED` (`[0.75, 0.5, -0.25]`)、`DASH` (`[0.35, 0.25, -0.1]`)，`$CELTSCALE=1.0, $PSLTSCALE=0`，彻底根治虚线过密 |
| **实体填充颜色** | **全部 `color=256`（BYLAYER）** | `ezdxf` 的 `set_solid_fill()` / `set_pattern_fill()` 默认设白（ACI `7`），必须显式传 `color=256` 遵循 `COLU_HATCH`/`WALL_HATCH`/`FLOOR_HATCH`/`DETL_HATCH`/`REIN` 图层色 |

---

## 2. 标准图层与语义分离体系（公司标准优先 + TSSD 语义补齐）

- **通用/图框/层高表**：`TITL`(7)、`CGB`(7, 层高表)、`TAB`(83, 配筋/对照表)、`TEXT`(7)、`INDX`(3)、`PUB_TBOX`(7)
- **轴网**：`AXIS`(9, `DOTE`)、`AXIS_NUM`(7)、`AXIS_TEXT`(7)、`AXIS_DIM`(3)
- **柱/墙（轮廓与填充严格分层）**：`COLU`(7) + `COLU_HATCH`(253)、`COLU_TH`(7) + `COLU_TH_HATCH`(253)、`COLU_GZ`(6, 填 `COLU_HATCH`)、`COLU_DIM`(3)、`COLU_TEXT`(7)、`WALL`(2) + `WALL_HATCH`(253)、`WALL_HOLE`(7)、`WALL_BEAM`(6)、`WALL_PART`(8, `DASH`)
- **梁（梁板图模板一致 + 标注语义分层）**：`BEAM`(4, `DASHED`) / `BEAM_CON`(4, `Continuous`)、`BEAM_SE`(144, `DASHED`) / `BEAM_SE_CON`(144, `Continuous`)、`BEAM_CONC_TEXT`(3, 集中标注)、`BEAM_INSITU_TEXT`(2, 原位标注)、`BEAM_ADD`(1, 梁内加粗附加箍筋/吊筋 PL)、`BEAM_ADD_TEXT`(1, 吊筋文字)、`BEAM_QL`(140, `DOTE`)
- **板与开洞（文字语义五层分离）**：`FLOOR`(7)、`FLOOR_DIM`(80)、`FLOOR_HATCH`(253)、`FLOOR_HOLE`(7, 闭合外框+X叉/楼梯/扶梯符号)、`FLOOR_HOLE_HATCH`(253)、`FLOOR_HOLE_DIM`(110)、`SLAB_REIN_BOT`(6, 50mm PL)、`SLAB_REIN_TOP`(1, 50mm PL)、`SLAB_BOT_TEXT`(6)、`SLAB_TOP_TEXT`(3)、`SLAB_TOP_LEN`(2)、`SLAB_TAG`(4, 精简板号)、`FLOOR_TEXT`(7, 板厚/高差/洞名)、`SLAB_YKB`(150)
- **基础**：`BASE`(7)、`BASE_BEAM`(4, `DASHED`)、`BASE_DIM`(3)、`BASE_TEXT`(7)、`CAP`(50)、`CAP_TEXT`(7)、`PILE`(134)、`PILE_AXIS`(210, `DOTE`)、`FND_RAFT`(8, `DASH`)
- **大样**：`DETL`(7)、`DETL_AXIS`(200, `DOTE`)、`DETL_HATCH`(253)、`REIN`(1, 加粗 PL+红实心圆点)、`DETL_DIM`(3)、`DETL_TEXT`(7)
- **校核（不打印）**：`CHECK_REVIEW`(1)、`CHECK_ARCH_DIFF`(30)、`CHECK_ORIG_TAG`(9)、`REF_UNDERLAY`(8)

> 下方第 3 节起保留历次实图校准的字体基线、布尔闭合与避让工程笔记；最新 15 项自动化门禁已固化于 `scripts/audit_dxf.py`。

---

## 3. 文字样式、TSSD 钢筋符号与标注样式规范

### 3.1 SHX 大字体正确注册方式（`ezdxf` 关键避坑）
在 AutoCAD + TSSD 中，单线英文/钢筋符号字体 `tssdeng.shx` **必须**作为主字体（`font`），汉字大字体 `hztxt.shx` 作为大字体（`bigfont`）成对绑定，宽高比按建筑结构惯例设为 `0.7`：

```python
doc.styles.add(
    "TSSD_HZ",
    font="tssdeng.shx",
    dxfattribs={
        "bigfont": "hztxt.shx",
        "width": 0.7,
    },
)
doc.styles.add(
    "TSSD_TITLE",
    font="tssdeng.shx",
    dxfattribs={
        "bigfont": "hztxt.shx",
        "width": 0.8,
    },
)
```
> **避坑提醒**：
> - 严禁把 `hztxt.shx` 填到 `font` 字段，否则 AutoCAD 找不到大字体定义且无法解析 `%%130`/`%%131`；
> - 在 `TEXT`（单行文字）与 `MTEXT`（多行文字）中，`%%130`（HPB235/I级钢）、`%%131`（HRB335/II级钢）、`%%132`（HRB400/III级钢）均原生生效；**若使用 `MTEXT`，注意避免意外包含 `\P` 外的反斜杠转义冲突**。

### 3.2 1:100 比例尺下的模型空间尺寸常数（通用系数 $S = \text{scale}$，默认 $100$）
| 图元 | 出图图纸尺寸 (mm) | 1:100 模型空间值 (mm) | 说明 |
| :--- | :---: | :---: | :--- |
| 常规标注文字（梁平法/板筋/尺寸） | 3.0 ~ 3.5 | **`300` ~ `350`** | 密集区域（如井字梁）最低不低于 `250` |
| 轴号文字 / 轴号圆半径 | 字高 4.0 / 半径 4.5 | **`400` / `450`** | 轴号圆直径 9mm，与国内设计院常用 8~10mm 一致 |
| 分图名称（如 `二层楼面梁平法施工图`） | 6.0 ~ 7.0 | **`600` ~ `700`** | 下方配粗/细双横线，右侧附 `1:100`（字高 `350`） |
| 图纸说明与历史牌号保真声明 | 3.5 | **`350`** | 行距因子 `1.5` |
| 尺寸三道线间距（建筑轴网外侧） | 8 / 16 / 24 | **`800` / `1600` / `2400`** | 第 1 道构件细部、第 2 道轴间尺寸、第 3 道总尺寸 |

### 3.3 建筑结构标注样式（`TSSD_DIM_100`）
使用 `ezdxf` 创建标注样式时，必须配置**建筑斜线箭头 `_ARCHTICK`**（禁止默认的机械实心三角形）及零小数位毫米整数：
```python
dimstyle = doc.dimstyles.new("TSSD_DIM_100")
dimstyle.dxf.dimscale = 100.0
dimstyle.dxf.dimtxt = 3.0       # 字高 3mm * 100 = 300mm
dimstyle.dxf.dimasz = 2.0       # 斜线尺寸 2mm * 100 = 200mm
dimstyle.dxf.dimblk = "_ARCHTICK"
dimstyle.dxf.dimtxsty = "TSSD_HZ"
dimstyle.dxf.dimdec = 0         # 整数毫米，无小数
dimstyle.dxf.dimtad = 1         # 文字置于尺寸线上方
dimstyle.dxf.dimtih = 0         # 文字与尺寸线对齐
dimstyle.dxf.dimtoh = 0
dimstyle.dxf.dimexe = 2.0       # 超出尺寸线 200mm
dimstyle.dxf.dimexo = 2.0       # 起点偏移 200mm
dimstyle.dxf.dimclrd = 3        # 尺寸线绿
dimstyle.dxf.dimclre = 3        # 尺寸界线绿
dimstyle.dxf.dimclrt = 3        # 文字绿
```
> **重要**：`ezdxf` 添加线性标注 `msp.add_linear_dim(...)` 后，**必须调用 `.render()`**，否则 AutoCAD 打开后看不到标注几何块，直到手动刷新标注！

### 3.4 生产级 TSSD 平法实测校核基准（参考真实设计院 22G101 样板图沉淀）
> 对照真实设计院 AutoCAD + TSSD 施工图样板反演校核后，锁定以下必须严格执行的确定性制图硬约束（已固化进 `scripts/render_dxf.py`）：
1. **文字宽度因子硬约束**：`ezdxf` 创建 `TEXT` 实体时默认将组码 `41`（宽度因子）设为 `1.0` 而覆盖样式值；因此**每一个 `TEXT` 实体必须显式传入 `width=0.7`**。
2. **标注与轴号比例（对标 `TSSD_100_100`）**：`dimtxt=3.0`（300mm）、`dimasz=1.0`（100mm 斜线）、`dimexe=1.0`、`dimexo=2.5`、`dimdec=0`；轴号圆半径 `400mm`；图名下横线采用 `const_width=80mm` 加粗 `LWPOLYLINE` + 下方细实线双线形式。
3. **板配筋加粗多段线规范（对标 `FLOOR_REIN` / `FLOOR_UP_REIN`）**：
   - 所有板底筋与支座负筋统一用加粗 `LWPOLYLINE`，**固定线宽 `const_width = 50mm`**（1:100 图面 0.50mm）；
   - **板底筋**：严格伸入两侧支座中心线，端钩为 **45° 弯钩（长度 `150mm`，即 `106×106mm`）**，水平筋钩朝上、竖向筋钩朝左；
   - **板支座负筋**：端钩为 **90° 弯钩（长度 `150mm`）**，水平筋钩朝下、竖向筋钩朝右；**边支座负筋必须锚于外墙/边梁并仅向室内侧延伸（严禁伸出外墙外侧！）**，中支座负筋跨过支座并在两侧标注伸出长度，规格文字居上/左、长度数字居下/右。
4. **梁平法集中标注引线规范（对标 `22G101-1` / `BEAM_TEXT_HOR` & `BEAM_TEXT_VER`）**：
   - **水平梁**：引线为自梁边垂直拉出的连续竖向直线，多行水平文字（`rot=0°`, `w=0.7`）紧贴引线右侧 `+70mm`、行距 `1.25~1.31h`，引线末端与最外行平齐；
   - **竖向梁**：引线为自梁边水平拉出的连续横向直线，多行文字**旋转 `90°`（字头朝左）**紧贴引线上侧 `+70mm`、列距 `1.25~1.31h`，注意 AutoCAD `90°` 旋转文字的字身位于插入点左侧 `h` 处，因此第 1 列插入点 `x = x_left + h`，使最外侧字身与引线末端严丝合缝；
   - **同编号梁复标**：采用短垂直引线拉出并平行注写编号，纳入全局碰撞避让。
5. **构件闭合与交叉自动截断（`shapely` 2D 布尔内核）**：
   - 砖墙按实测墙厚（370/240mm）及外偏/内偏偏移建模，在所有非共线拐角（含 45°/135° 斜角卫生间墙及 90° 转角）自动计算外边线精确交点补齐斜接角多边形（彻底消除转角 V 形缺口），布尔合并后扣除柱/构造柱确保全闭合；
   - 砌体墙洞口按**剪力墙连梁 / 过梁投影画法**表达：门洞口绘与墙体实测外边线严格平齐（`±thick/2`）的双虚线（`WALL_OPEN`, `DASHED`），240/370 窗洞口绘与墙体外边线平齐（`±thick/2`）的双细实线 + 居中双窗框线（`±45mm`），严禁向内缩肩或裸绘孤立中心线；若洞口上方已有现浇梁则自动抑制洞口线避免重线；
   - 现浇梁与地梁统一采用 **全梁布尔并集 + 纯 2 梁 L 角斜接闭合 + 柱/墙外皮 `0.000mm` 精确扣除 + 共线合并原生 TSSD `LINE` 提取** 内核（设计师锁定规范 `ADR-011`）：所有 `T` 交、`+` 交双向梁线全部打断贯通呈干净 90° 内折角（零跨口隔线、零穿柱、零柱/墙面重线盖帽，仅自由悬挑端封口），并内置次梁端点自动吸附偏心主梁真实中心线机制；
   - `scripts/validate_ir.py` 内置 `shapely` 板筋支座几何硬校验（`SLAB_SUPPORTS_OK`）、构造柱-墙 0mm 齐平校验（`GZ_WALL_FLUSH_OK`）及框架梁-柱外皮收敛硬校验（`FRAME_BEAM_COL_CONTAINED_OK` / `BEAM_OUTSIDE_COLUMN`），杜绝“空中悬空支座”、构造柱错台及框架梁出柱悬边。

---

## 4. 模型空间多图框平铺与单图导出规范（ADR-006）

### 4.1 坐标原点与平铺矩阵
- **单张图局部坐标系**：每张施工图以该层左下角主轴网交点为 `(0, 0)`，向东为 `+X`，向北为 `+Y`。
- **整楼单 `.dxf` 模型空间排布规则**：
  - **横向（列）**：同一楼层的不同图别并排——第 1 列放「板配筋图」、第 2 列放「梁平法图」（如有柱平法图可排第 3 列），水平步距 `stride_x = sheet_frame_w + 15000`；
  - **纵向（行）**：不同楼层从下往上（或从上往下按目录序）排列，垂直步距 `stride_y = sheet_frame_h + 15000`；
  - **严格对齐红利**：设计师在 AutoCAD 中用固定位移量（如 `stride_x`）即可实现同层梁板精确叠图核对，或用 `stride_y` 实现上下层柱墙垂直对齐核对！
- **单图独立导出模式**：脚本同时支持 `--split-sheets` 参数，将每张图以本地 `(0, 0)` 原点输出为独立文件（如 `02F_SLAB.dxf`、`02F_BEAM.dxf`），直接用于 YJK 单层导图。

### 4.2 标准图框自适应选择（1:100 模型空间尺寸）
| 图幅 | 纸面尺寸 (mm) | 1:100 模型空间图框 (mm) | 适用场景 |
| :--- | :---: | :---: | :--- |
| **A2** | `594 × 420` | `59400 × 42000` | 小型局部平面、附房 |
| **A1** | `841 × 594` | `84100 × 59400` | 中型标准层平面（如 `simple02` 主楼） |
| **A0** | `1189 × 841` | `118900 × 84100` | 长条形大病房楼（如 `simple01` 总长 ~84m） |
| **A0 加长 (1/4)** | `1486 × 841` | `148600 × 84100` | 超长建筑含两侧说明栏与图签 |

> 每张图框右侧留出 **说明与图签区**（宽度 `18000~22000` mm），顶部固定放置 **【原设计材料保真声明框】**，中部放置该图专用结构说明（默认板厚/分布筋/主次梁附加箍筋/标高基准），底部放置简化标题栏。

---

## 5. 修订云线（`CHECK_REVIEW`）与防文字重叠策略

### 5.1 修订云线确定性生成算法
对需要标红复核的包围盒 `(xmin, ymin, xmax, ymax)` 外扩 `margin = 400` mm，沿周长按步长 `arc_len = 600` mm 离散为顶点序列，生成闭合 `LWPOLYLINE` 并为每段赋予固定凸度 **`bulge = 0.52`**（形成标准外凸弧云线），紧邻云线外侧放置带编号批注文字（如 `[CHK-01] 轴14-15间标高待核实`），全部落于 `CHECK_REVIEW` 图层。

### 5.2 防文字重叠基础规则
1. **梁集中标注**：默认以引线从梁跨中垂直拉出至空白侧（避开墙/柱/相邻梁）；当净跨内空间不足（如井字梁或防震缝双梁，净距 `< 1500mm`）时，自动采用 45° 斜引线拉出至邻近空区或微调文字高度至 `250mm`。
2. **梁原位标注**：上部支座筋居中贴近梁上边线外侧 `+150mm`（左右支座各偏移柱边 `350mm`），下部跨中筋贴近梁下边线外侧 `-150mm`，竖向梁文字旋转 `90°`（字头朝左，严格遵守 `GB/T 50001` 读图方向！）。
3. **碰撞检测微调**：绘图器维护 2D 文本包围盒与实体障碍列表（`PlacementManager`），自动择优避让；**板支座负筋规格及追溯编号严禁压梁/压墙居中放置**，必须距支座中心线净退 `>= 240mm` 标在支座筋单侧无遮挡一臂上（水平筋标于左侧或右侧、竖向筋标于上方或下方）。

---

## 6. 出图离线自检闭环（Draw → Render PNG → Visual Audit）

参考外部开源 `autocad-mcp` 最佳实践，在交付 `.dxf` 前执行全自动离线视觉自检：
1. `ezdxf` 生成正式 `.dxf`（保留 `tssdeng.shx` 与 `%%130`/`%%131`）；
2. 薄脚本在内存中克隆一份用于 `matplotlib` 渲染（将 `%%130`→`Φ`、`%%131`→`ΦⅡ`、字体回退至系统黑体/微软雅黑以支持中文渲染），调用 `ezdxf.addons.drawing` 输出高分辨率预览 PNG；
3. 大模型直接读取预览 PNG 核查：**轴网对齐、图框包络、文字可读性/叠字、修订云线位置**，自检无误后再交由设计师在 AutoCAD + TSSD 中最终审校。
