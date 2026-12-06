---
name: arch-scan-to-cad
description: >-
  将中国老建筑/结构扫描图纸、蓝图、PDF或手机实拍照片识别并转换为符合公司标准图层线形、22G101 平法与 AutoCAD+探索者 TSSD/YJK 标准的 DXF 施工图（含基础/柱/梁/板/节点大样与全图紧凑层高表），并输出新旧规范演进与结构审计报告。支持完整建施+结施套装、仅结构图、残缺/单页/局部详图及纯识图审计，针对多 Agent 与不同能力大模型深度加固。
  Convert legacy scanned or photographed Chinese architectural/structural blueprints (full sets, struct-only, or partial/single sheets; foundations, columns, beams, slabs, and node details) into standardized company/TSSD/22G101 AutoCAD+YJK-compatible DXF drawings and engineering audit reports.
---

# 老建筑/结构扫描图转标准 CAD 通用技能（公司标准优先 · `22G101` + TSSD/YJK）

本 Skill 采用 **“大模型语义理解 + 确定性 Python 脚本校验/出图/审计”** 双层架构，专为**跨 Agent（Antigravity / Claude Code / Codex / Cursor / Gemini CLI）与不同能力大模型**设计：凡易出错的几何闭合、模板虚实线判定、文字/钢筋防重叠、图层语义分离、SHX 防乱码与 15 项出图门禁，全部下沉到确定性脚本执行。

---

## 一、五条不可妥协的工程红线

1. **先理解再重绘，严禁机械描图**：先读懂结构传力路径、构件几何与配筋意图，再按**公司标准图层线形（优先）+ 探索者 TSSD / `22G101` 平法（补充）**重绘。表达方式可升级为现行平法，但**工程实质**（几何尺寸、偏心、传力路径、原钢筋牌号/根数/直径、原混凝土/砌体标号）必须 **100% 忠实于原图**。
2. **历史材料牌号严保真**：严禁暗自将旧牌号替换为现行等级（如 `HPB235 → HPB300`、`HRB335 → HRB400`、`200# → C20`、`300# → C30`）。IR 中一律写明牌号（如 `HPB235-8@150`、`HRB335-20`、`HRB400-25`，**严禁写裸 Unicode `Φ`**），出图保留 TSSD 编码（`%%130`/`%%131`/`%%132`）并在每张图打印红色保真声明框。
3. **严肃工程铁律：绝对零漏项、绝对零编造、遇不清必主动向用户确认**：结构转绘关系工程安全，**绝对不可以漏掉内容**（含密集区子板、原图圆圈编号复现负筋、次梁双/三排支座筋、全房间开洞/扶梯/悬挑板及节点大样），**绝对不可以编造或用模板公式猜配筋**。遇到任何看不清、字形相近或拿不准的地方（如 `Φ`/`ΦⅡ`/`ΦⅢ`、模糊数字、重叠文字、缺页详图），**必须裁切 400% 高清局部图主动向用户确认后再出图**；无法核实的缺页项写入待核查清单并在 CAD 图面标 `CHECK_REVIEW` 云线及 `[待补:缺XX]`。
4. **公司标准优先 + 语义图层严格分离**：图层/颜色/线型/全局比例以公司标准（`$LTSCALE = 10 × scale`、`DOTE`/`DASHED`/`DASH`，详 `references/cad-tssd-22g101.md` 与 `references/layer-standard.json`）为第一优先级，未定义项按 TSSD 补齐；柱/墙轮廓与填充严格分层（`COLU`/`COLU_HATCH`、`WALL`/`WALL_HATCH`）；梁板图结构模板完全一致且遵循真实俯视投影（外露无板侧梁边实线 `BEAM_CON`/`BEAM_SE_CON`，板下被遮挡侧梁边虚线 `BEAM`/`BEAM_SE`——即边梁/洞口边梁“外侧/临洞侧实线、内侧板下虚线”，一般内梁双侧虚线，上翻梁/双侧临空梁双侧实线）；梁集中/原位/吊筋文字分层（`BEAM_CONC_TEXT`/`BEAM_INSITU_TEXT`/`BEAM_ADD_TEXT`）；板底筋/负筋/负筋长度/精简板号/板厚洞口文字严格分层（`SLAB_BOT_TEXT`/`SLAB_TOP_TEXT`/`SLAB_TOP_LEN`/`SLAB_TAG`/`FLOOR_TEXT`）。
5. **跨设备与跨平台可移植**：严禁在脚本、IR 或文档中硬编码单机绝对路径；大体积扫描件与生成产物放忽略目录（`outputs/`、`data/`），脚本统一用相对路径与 CLI 参数。

---

## 二、执行状态机（按序推进，一步不跳）

> **环境自检**：执行工具前检查工作区是否存在 `scripts/preprocess.py`、`scripts/validate_ir.py`、`scripts/render_dxf.py`、`scripts/audit_dxf.py`、`scripts/render_report.py`。存在则走仓库确定性工具链；脱离仓库时按 `references/ir-schema-and-tools.md` 第 4 章平滑降级。

### Step 0：输入盘点与模式路由
盘点现有文件后自动选定模式（缺建施/缺总说明/仅单页绝不阻断）：
- **模式 A（完整建+结套装）**：全套 DXF + 规范演进与**建结差异**审计报告。
- **模式 B（仅结构图，最常见）**：跳过建结比对；出全套 DXF + 规范演进与**结构图内矛盾**审计报告。
- **模式 C（残缺/单页/散拍/缺总说明）**：设 `input_mode="partial"`、`missing_general_notes=true`，未知牌号标 `UNKNOWN` 并降级告警放行，仅出所需局部图纸。
- **模式 D（纯识图审计 / 仅建筑底图）**：按需仅输出审计报告或建筑参考底图 DXF。

### Step 1：开工前强制逐项对齐协议（跨 Agent / 弱模型安全护栏）
开工画图前，**必须按顺序逐项与用户对齐**（有提问卡片工具如 `ask_question` 时优先调用；否则在对话输出带 `(推荐)` 的编号选项；**每次仅问 1~2 个紧密相关问题，未拍板前严禁盲目批量出图**，除非用户明确指令“全权按推荐默认直接出图”）：

1. **对齐① — 转换部位（先定位置范围）**：
   - `1. (推荐) 全楼（含基础）` → `--scope all`
   - `2. 仅上部结构（不含基础）` → `--scope upper`
   - `3. 指定具体楼层或标高范围`（请用户提供层号如 `2~4层` 或标高如 `5.950~17.450m`） → `--scope floors --floors ...`
2. **对齐② — 转换内容（多选，默认选「梁、板」）**：
   - 可多选：`基础` / `柱` / **`梁`（默认）** / **`板`（默认）** / `大样` → `--elements foundation,column,beam,slab,detail`
3. **对齐③ — 文字大小与楼板表达方式**：
   - **文字大小模式**：`1. (推荐) 自适应文字大小（按板跨/密集度动态调节并确保零重叠）` vs `2. 指定固定文字大小（由用户指定纸面字高如 2.5mm / 3.0mm）` → `project_meta.text_size_mode` / `--text-size-mode adaptive|fixed --text-height-mm <mm>`
   - **（勾选“板”且含井字梁/规整多跨板格时）楼板配筋表达**：`1. (推荐) 完整绘图（在 IR 中将井字梁板格逐格拆分为独立板块并补全底筋与四向负筋，便于改造加固与软件建模识别）` vs `2. 简化表示（IR 中保留传统柱网级简洁表达；二者均作用于 IR 拆格，无独立 CLI 开关）`
4. **对齐④ — 读图疑点确认（有疑点才触发，绝不瞎猜）**：
   - 若发现模糊钢筋级别（`Φ`/`ΦⅡ`/`ΦⅢ`）、轴网总尺寸与分尺寸笔误、缺总说明年代/鉴定分类（A/B/C 类），附 400% 高清局部图逐项请用户拍板。

### Step 2：预处理、目录缺页摸底与层高/材料基准
1. 探测 PDF 原生像素并按非破坏性增强渲染/切片（`scripts/preprocess.py`，详 `references/input-and-image-prep.md`）。
2. 建立 `missing_sheet_refs` 缺页链；核对设计年代、抗震参数、材料旧牌号及总说明默认构造（附加箍筋肢数/间距、默认板厚）。
3. **梳理全楼层高表（`story_table`）**：联审建筑剖面/结构总说明/基础顶标高/柱大样/降板注写，构建自下而上 `story_table`（每张平面图右侧自动附带紧凑版层高表，须满足 `上层结构标高 - 本层结构标高 == 层高` 数学闭合）。

### Step 3：轴网闭合、逐构件实录与工程审计
1. **轴网 0mm 闭合**：X/Y 轴距逐跨累加与总尺寸误差严格 `0mm`。
2. **构件逐格实录**（详 `references/structural-reading-audit.md`）：
   - **柱/墙**：核实逐层收分与偏心；构造柱与相交砖墙 `0mm` 齐平；外边梁外皮齐柱外皮（严禁梁悬出柱外）；**柱平法施工图必须附全柱 `COLU_DIM` 截面分寸（`b1|b2`、`h1|h2`）及全部偏离轴网柱定位尺寸**；**若原图存在柱配筋大样图（各剖面箍筋与纵筋断面），必须 1:1 实录转绘至 `details[]` 随图输出，严禁漏绘**。
   - **梁**：拆分多楼层括号合并编号；逐支座实读单/双/三排钢筋（同直径多排一律按 `22G101-1` 写为 `总根数+钢筋符+直径 排1/排2(/排3)`，如 `16HRB400-25 6/6/4`）；核实附加箍筋与吊筋（渲染自动加粗且严禁超出梁宽）。
   - **板与开洞**：逐切片实录每块板与每根负筋（含复现编号负筋与降板密集子板）；原图采用编号表示时，平面图直标实配钢筋并在右侧/报告自动生成《原图楼板钢筋编号配筋对照表》；强化识别并准确录入**全房间开洞（`opening_style="full_room"`）、楼梯洞（`stair`）、自动扶梯（`kind="escalator"`）、室外梯段（`stair_flight`）及悬挑自由边（`free_edges`, `is_cantilever=true`）**。
   - **大样（当选“大样”或原图含柱配筋大样/重要节点大样时）**：按原图实尺（真实 mm 坐标）录入 `details[]`（支持柱配筋大样断面、承台/基础剖面、扶梯/电梯井道底板剖面、剪力墙约束边缘构件 `YBZ`/`GBZ`、连梁 `LL`、构造柱/圈梁/挑耳节点等），标注标高、真实 mm 尺寸（含斜边 `aligned` 尺寸）、多筋梳状引出标注与保真钢筋规格。
3. **反投影叠图与分级审计**：将 IR 轮廓叠回原图查漏（手机照用 4 点单应性变换）；查图内矛盾（全模式）及建结差异（模式 A）。

### Step 4：四命令确定性流水线与 4 层硬门禁（任何模型直接照跑）

按以下 **4 条固定命令**依次执行，任一命令返回非 0 则按其输出的 `fix_hint` 精确修复后重跑，严禁跳过：

```bash
# [Gate 1] IR 数学/拓扑/牌号/层高表/大样硬校验（必须 errors == 0）
python scripts/validate_ir.py outputs/<case>/ir.json --out outputs/<case>/validation.json

# [Gate 2a] 生成符合公司标准+TSSD 的总装配 DXF 与单张分图（按 Step 1 对齐结果传入 --scope / --elements）
python scripts/render_dxf.py outputs/<case>/ir.json \
  --out outputs/<case>/<case>_v1.dxf --split-sheets \
  --scope all --elements foundation,column,beam,slab,detail \
  --text-size-mode adaptive

# [Gate 2b] 一键程序化 DXF 15 项硬审计（必须 passed == true, failures == 0；附 --ir 同步核查梁内吊筋零探出）
python scripts/audit_dxf.py outputs/<case>/<case>_v1.dxf --scale 100 --ir outputs/<case>/ir.json --out outputs/<case>/audit.json

# [P1.5 报告] 生成单文件离线 HTML + Markdown 工程审计报告
python scripts/render_report.py outputs/<case>/ir.json \
  --out-md outputs/<case>/<case>_report.md \
  --out-html outputs/<case>/<case>_report.html
```

**交付前 4 层门禁签核**：
1. **Layer-1**：`validate_ir.py` → `errors == 0`（含轴网闭合、层高闭合、支座真实、零裸 Unicode `Φ`、大样完整）。
2. **Layer-2**：`audit_dxf.py` → `passed == true, failures == 0`（自动覆盖 `$LTSCALE=1000`、`DOTE/DASHED/DASH`、零 SHX 问号、`width=0.7`、柱墙轮廓/填充零混层、纯 `LINE` 梁与虚实线型、零废弃合并旧层、加粗 `BEAM_ADD`、`50mm` 板筋、板筋零叠字、图框零重叠、闭合 `FLOOR_HOLE`、加粗大样 `REIN`）。
3. **Layer-3**：原图叠图复核（扫描图线性 / 手机照 4 点单应性）确认零漏构件、零偏位。
4. **Layer-4**：输出高倍 PNG 局部预览并**人工目视复检**角柱/边梁实虚模板、加粗梁内吊筋/附加箍筋、楼板语义分色与开洞/扶梯符号、大样剖面与标高尺寸、层高表与图签净空，确认无误后再交付（若目标 DXF 已被 AutoCAD 打开锁定，递增版本号 `_v2.dxf` 输出）。

---

## 三、按需参考文档索引（Progressive Disclosure）

为节省上下文并让不同能力大模型保持高执行精度，**按当前阶段按需读取**：

| 当前阶段 / 需求 | 按需读取文档 | 核心内容 |
| :--- | :--- | :--- |
| 刚拿到 PDF / 扫描图 / 手机照，需解码、去影、切片、叠图 | [references/input-and-image-prep.md](./references/input-and-image-prep.md) | 原生像素防降采样、蓝图/手机照去影、轴网条带、4 点单应性叠图 |
| 正在读图识构件、核对多排筋/开洞/层高表、做规范与矛盾审计 | [references/structural-reading-audit.md](./references/structural-reading-audit.md) | 多体系识图清单、历史牌号保真、开洞/扶梯/大样识读、残缺图降级 |
| 正在核查图层/线形/模板虚实线/大样画法或排查 AutoCAD 显示 | [references/cad-tssd-22g101.md](./references/cad-tssd-22g101.md) | 公司标准优先图层表、`$LTSCALE=1000` 线型、模板一致化、吊筋/开洞/大样规则 |
| 机器可读图层与线型标准清单（独立脚本直接加载） | [references/layer-standard.json](./references/layer-standard.json) | 完整图层名、ACI 色号、线型、线宽、打印开关及自定义线型数组 |
| 正在构建 IR JSON、查错修复或脱离仓库独立出图 | [references/ir-schema-and-tools.md](./references/ir-schema-and-tools.md) | 可直接套用的最小 IR 模板（含大样/开洞/层高表）、CLI 参数、`错误码→修复` 速查表 |
| 用户发出「建模 / 转结构模型 / 转 ydb / 导入 YJK 或 PKPM」 | [../arch-scan-to-model/SKILL.md](../arch-scan-to-model/SKILL.md) | P2 上部结构三维建模技能（强制预检交互对齐 + 一核四路） |
