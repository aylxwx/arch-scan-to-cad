---
name: arch-scan-to-cad
description: >-
  将中国老建筑/结构扫描图纸、蓝图、PDF或手机实拍照片识别并转换为符合公司标准图层线形、22G101 平法与 AutoCAD+探索者 TSSD/YJK 标准的 DXF 施工图（含基础/柱/梁/板/节点大样与全图紧凑层高表），并输出新旧规范演进与结构审计报告。支持完整建施+结施套装、仅结构图、残缺/单页/局部详图及纯识图审计，针对多 Agent 与不同能力大模型深度加固。
  Convert legacy scanned or photographed Chinese architectural/structural blueprints (full sets, struct-only, or partial/single sheets; foundations, columns, beams, slabs, and node details) into standardized company/TSSD/22G101 AutoCAD+YJK-compatible DXF drawings and engineering audit reports.
---

# 老建筑/结构扫描图转标准 CAD 通用技能（一核双档 · 公司标准优先 · `22G101` + TSSD/YJK）

本 Skill 采用 **“两阶段物理隔离（先完全理解原图 → 再平法转绘）+ 确定性 Python 脚本校验/出图/审计”** 架构，通过**「一核双档（Dual-Gear）」**同时兼顾 **Antigravity + Gemini/Neon 的高效流畅** 与 **Codex / WorkBuddy / 豆包 / OpenCode + DeepSeek / GLM / Qwen / Step / Seed 等受限环境的零漏项、低幻觉、极省 Token 稳定交付**。

---

## 一、五条不可妥协的工程红线

1. **最高铁律一：先完全理解原图，再用现行平法重绘（严禁猜测、严禁边猜边画）**：必须先把原图每一个结构构件、尺寸、定位、偏心与配筋全部摸清并实录落盘，由脚本自动生成《原图完全理解与构件清点确认书》经用户签核无误后，才按**公司标准图层线形（优先）+ 探索者 TSSD / `22G101` 平法（补充）**转绘出图。表达方式升级为现行平法，但工程实质必须 **100% 忠实于原图**。
2. **最高铁律二：完全与用户对齐（两道关口绝不跳过）**：① 开工前必须与用户对齐范围、内容、字号与板表达；② 原图全量读完后必须呈现《原图完全理解与构件清点确认书》及全部模糊点 400% 局部截图请用户拍板。**跨平台暂停铁律**：宿主有交互卡片工具（如 `ask_question`）时优先调用；无表单工具时，**直接在对话输出编号问询单后立即停止调用任何工具、结束本轮回复等待用户回答**。
3. **历史材料牌号严保真**：严禁暗自将旧牌号替换为现行等级（如 `HPB235 → HPB300`、`HRB335 → HRB400`、`200# → C20`、`300# → C30`）。IR 中一律写明牌号（如 `HPB235-8@150`、`HRB335-20`、`HRB400-25`，**严禁写裸 Unicode `Φ`**），看不清记 `UNKNOWN` 并向用户确认，出图保留 TSSD 编码（`%%130`/`%%131`/`%%132`）与红色保真声明框。
4. **绝对零漏项、绝对零偷懒、结构布置严交圈**：
   - 严禁只转绘局部跨格或写 `...`/`其余同`/`省略`（完整性门禁自动拦截）；
   - **结构布置必须严格交圈**：每块现浇板非悬挑支承边、每块预制板（YKB）两端支座必须落在实体梁或承重墙上，严禁悬空无支座；**严禁跨内部次梁/墙合并大板块**及**板块空间重叠**（斜翼须按真实多边形切齐）；
   - **完整板图逐边补齐上部负筋**：原图简略省略的相同受力相邻跨上部负筋必须按对称/连续跨完整传抄；未注支座筋的次梁/墙支承边按构造补齐（如 `HPB235-8@200`）；相邻板块共用内支座梁时仅在单侧标一根 `interior` 贯通筋；
   - **严禁在纯砌体区域凭空编造框架柱或构造柱，严禁将折形/错台/切角/八角形墙简化拉直**：砖混区域无框架柱符号者严禁填充假柱，`GZ` 仅按原图实际位置录入且与墙外皮 0mm 齐平；斜翼/折形/错台外墙、管井与错位壁橱须结合建施图与旋转像素标尺 1:1 实尺还原，并与基础条基上下对齐；
   - **砌体/剪力墙洞口强制探索者 TSSD 标准画法（严禁建筑门窗画法）**：结合建筑平面与门窗表实尺落洞，采用 `WALL` 连续双黄线 + `WALL_HOLE`（白实线）两端垂墙封口与对角 `×` 交叉线；圈梁（`kind="ring_beam"`）自动避让不遮洞口；
   - 图层/线型/全局比例以公司标准（`$LTSCALE = 10 × scale`、`DOTE`/`DASHED`/`DASH`，详 `references/cad-tssd-22g101.md` 与 `references/layer-standard.json`）优先；柱/墙轮廓与填充严格分层；梁板图模板一致且遵循俯视真实投影（边梁/洞口边梁外实内虚、内梁双虚）；梁/板标注文字严格语义分层。
5. **跨设备与跨平台可移植**：严禁在脚本、IR 或文档中硬编码单机绝对路径；统一使用 `python -X utf8` 与相对路径 CLI 参数；大文件放忽略目录（`outputs/`、`data/`）。

---

## 二、执行状态机：一核双档路由（Step 0 必选档位）

> **环境自检**：检查工作区是否存在 `scripts/cad_workflow.py`、`scripts/preprocess.py`、`scripts/validate_ir.py`、`scripts/render_dxf.py`、`scripts/audit_dxf.py`、`scripts/render_report.py`。存在则走仓库确定性工具链；脱离仓库时按 `references/ir-schema-and-tools.md` 第 4 章平滑降级。

### Step 0：输入盘点、模式路由与「一核双档」选择
1. **输入模式路由**（缺建施/缺总说明/仅单页绝不阻断）：**模式 A（建+结全套）** | **模式 B（仅结构图）** | **模式 C（残缺/单页/缺总说明，`input_mode="partial"`）** | **模式 D（纯识图审计）**。
2. **一核双档选择（严禁弱模型冒充高能档！）**：

| 档位 | 适用环境 | 执行机制与上下文策略 |
| :--- | :--- | :--- |
| **Gear 1：强管控托管档（默认安全档）** | **Codex / WorkBuddy / 豆包 / OpenCode / Cursor / Cline** 等工具，及 **DeepSeek / GLM / Qwen / Step / Seed** 等视觉或上下文受限模型 | **立刻读取 [references/guided-strict-mode.md](./references/guided-strict-mode.md) 并 100% 服从 `scripts/cad_workflow.py` 单步状态机**！严禁手写整份单体 `ir.json`；使用 `--budget eco --prune-blank --with-ruler` 切片、`1~2` 片/轮 + **扁平 CSV 分片落盘** + 双物理硬锁（未签对齐与理解书禁止出图） |
| **Gear 2：高能直通档（Fast-Track）** | **Antigravity + Gemini Pro/Neon** 等超长上下文高敏视觉原生环境，或用户明确指令“高能直通/快速模式” | 无需加载 `guided-strict-mode.md`（0 额外 Token 负担）；按本页 Step 1~4 高效并发读图与构 IR，出图前调用 `cad_workflow.py build-dossier --from-ir` 产出《原图理解确认书》请用户签核，并通过 `--strict-completeness` 与 15 项门禁 |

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
   - **柱/墙**：核实逐层收分与偏心；构造柱与相交砖墙 `0mm` 齐平；外边梁外皮齐柱外皮（严禁梁悬出柱外）；**斜翼/折形/错台/八角形砖混墙必须结合建筑平面与门窗表实尺还原（斜翼须旋正并叠像素标尺实测），精准区分双卫竖向管井与玄关背靠背壁橱 `Z` 形折墙，严禁拉直简化，且与基础平面条基上下一致**；**柱平法施工图必须附全柱 `COLU_DIM` 截面分寸（`b1|b2`、`h1|h2`）及全部偏离轴网柱定位尺寸**；**若原图存在柱配筋大样图（各剖面箍筋与纵筋断面），必须 1:1 实录转绘至 `details[]` 随图输出，严禁漏绘**。
   - **梁**：拆分多楼层括号合并编号；逐支座实读单/双/三排钢筋（同直径多排一律按 `22G101-1` 写为 `总根数+钢筋符+直径 排1/排2(/排3)`，如 `16HRB400-25 6/6/4`）；核实附加箍筋与吊筋（渲染自动加粗且严禁超出梁宽）。
   - **板与开洞**：逐切片实录每块板与每根负筋（含复现编号负筋与降板密集子板）；原图采用编号表示时，平面图直标实配钢筋并在右侧/报告自动生成《原图楼板钢筋编号配筋对照表》；强化识别并准确录入**全房间开洞（`opening_style="full_room"`）、楼梯洞（`stair`）、自动扶梯（`kind="escalator"`）、室外梯段（`stair_flight`）及悬挑自由边（`free_edges`, `is_cantilever=true`）**。
   - **大样（当选“大样”或原图含柱配筋大样/重要节点大样时）**：按原图实尺（真实 mm 坐标）录入 `details[]`（支持柱配筋大样断面、承台/基础剖面、扶梯/电梯井道底板剖面、剪力墙约束边缘构件 `YBZ`/`GBZ`、连梁 `LL`、构造柱/圈梁/挑耳节点等），标注标高、真实 mm 尺寸（含斜边 `aligned` 尺寸）、多筋梳状引出标注与保真钢筋规格。
3. **反投影叠图与《原图完全理解与构件清点确认书》硬签核**：
   - 将 IR 轮廓经 `preprocess.py overlay` 叠回原图查漏（手机照用 4 点单应性变换）；查图内矛盾（全模式）及建结差异（模式 A）。
   - **出图前必做理解签核**：运行 `python -X utf8 scripts/cad_workflow.py build-dossier`（托管档用 `--work-dir`，高能档用 `--from-ir <ir.json>`）生成《原图完全理解与构件清点确认书》，向用户汇报全楼构件实录计数、楼板覆盖率与全部疑点并**经用户确认理解无误后**，再进入 Step 4 出图！

### Step 4：四命令确定性流水线与 4 层硬门禁（任何模型直接照跑）

按以下 **4 条固定命令**依次执行，任一命令返回非 0 则按其输出的 `fix_hint` 精确修复后重跑，严禁跳过：

```bash
# [Gate 1] IR 数学/拓扑/牌号/层高表/大样 + 6 项防偷懒完整性硬校验（必须 errors == 0）
python -X utf8 scripts/validate_ir.py outputs/<case>/ir.json --strict-completeness --out outputs/<case>/validation.json

# [Gate 2a] 生成符合公司标准+TSSD 的总装配 DXF 与单张分图（托管档必加 --session outputs/<case>/work/00_session.json）
python -X utf8 scripts/render_dxf.py outputs/<case>/ir.json \
  --out outputs/<case>/<case>_v1.dxf --split-sheets \
  --scope all --elements foundation,column,beam,slab,detail \
  --text-size-mode adaptive

# [Gate 2b] 一键程序化 DXF 15 项硬审计（必须 passed == true, failures == 0；附 --ir 同步核查梁内吊筋零探出）
python -X utf8 scripts/audit_dxf.py outputs/<case>/<case>_v1.dxf --scale 100 --ir outputs/<case>/ir.json --out outputs/<case>/audit.json

# [P1.5 报告 + 独立配筋清册 Excel] 报告聚焦新旧规范/荷载/抗震/建结不符/图纸不清/原设计问题与改造建模建议（挂齐高清原图截图）；梁板柱基础明细清册单独导出 Excel
python -X utf8 scripts/render_report.py outputs/<case>/ir.json \
  --out-md outputs/<case>/<case>_report.md \
  --out-html outputs/<case>/<case>_report.html \
  --out-xlsx outputs/<case>/<case>_member_rebar_tables.xlsx
```

**交付前 4 层门禁签核**：
1. **Layer-1**：`validate_ir.py --strict-completeness` → `errors == 0`（含轴网闭合、层高闭合、支座交圈、零板块重叠/穿切、完整板图逐边负筋、构造柱 0mm 齐墙、零裸 Unicode `Φ`、大样完整）。
2. **Layer-2**：`audit_dxf.py` → 总图及全部独立分图均 **`passed == true, failures == 0`**（自动覆盖 `$LTSCALE=1000`、`DOTE/DASHED/DASH`、零 SHX 问号、`width=0.7`、柱墙轮廓/填充零混层、纯 `LINE` 梁与虚实线型、零废弃合并旧层、加粗 `BEAM_ADD`、`30mm` 板筋、板筋零叠字、图框零重叠、闭合 `FLOOR_HOLE`、加粗大样 `REIN`）。
3. **Layer-3**：原图叠图复核（扫描图线性 / 手机照 4 点单应性）确认零漏构件、零偏位；同时核查 HTML 报告已完整嵌入全部建结差异、印章去色前后对照、缺详图与工程注意事项高清截图。
4. **Layer-4**：输出 **220-DPI 局部高清 PNG** 并**人工目视复检**斜翼/折形/八角墙与探索者 `|×|` 墙洞、基础条基上下对应、角柱/边梁实虚模板、加粗梁内吊筋/附加箍筋、楼板语义分色与开洞/扶梯符号、大样剖面与标高尺寸、层高表与图签净空，确认无误后再交付（若目标 DXF 已被 AutoCAD 打开锁定，递增版本号 `_v2.dxf` 输出）。

---

## 三、按需参考文档索引（Progressive Disclosure）

为节省上下文并让不同能力大模型保持高执行精度，**按当前阶段按需读取**：

| 当前阶段 / 需求 | 按需读取文档 | 核心内容 |
| :--- | :--- | :--- |
| **使用 Gear 1 强管控托管档**（Codex/WorkBuddy/豆包/OpenCode + DeepSeek/GLM/Qwen/Step/Seed） | [references/guided-strict-mode.md](./references/guided-strict-mode.md) | `cad_workflow.py` 单步轨道、极简 CSV 分片录入、省 75% Token 策略、子代理/断点续传 |
| 刚拿到 PDF / 扫描图 / 手机照，需解码、去影、切片、叠图 | [references/input-and-image-prep.md](./references/input-and-image-prep.md) | 原生像素防降采样、`eco` 标尺切片、空白片剔除、矢量提字、4 点单应性叠图 |
| 正在读图识构件、核对多排筋/开洞/层高表、做规范与矛盾审计 | [references/structural-reading-audit.md](./references/structural-reading-audit.md) | 多体系识图清单、历史牌号保真、开洞/扶梯/大样识读、残缺图降级 |
| 正在核查图层/线形/模板虚实线/大样画法或排查 AutoCAD 显示 | [references/cad-tssd-22g101.md](./references/cad-tssd-22g101.md) | 公司标准优先图层表、`$LTSCALE=1000` 线型、模板一致化、吊筋/开洞/大样规则 |
| 机器可读图层与线型标准清单（独立脚本直接加载） | [references/layer-standard.json](./references/layer-standard.json) | 完整图层名、ACI 色号、线型、线宽、打印开关及自定义线型数组 |
| 正在构建 IR JSON、查错修复或脱离仓库独立出图 | [references/ir-schema-and-tools.md](./references/ir-schema-and-tools.md) | 可直接套用的最小 IR 模板（含大样/开洞/层高表）、CLI 参数、`错误码→修复` 速查表 |
| 用户发出「建模 / 转结构模型 / 转 ydb / 导入 YJK 或 PKPM」 | [../arch-scan-to-model/SKILL.md](../arch-scan-to-model/SKILL.md) | P2 上部结构三维建模技能（强制预检交互对齐 + 一核四路） |
