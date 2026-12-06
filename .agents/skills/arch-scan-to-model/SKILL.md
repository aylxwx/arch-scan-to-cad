---
name: arch-scan-to-model
description: >-
  将老建筑/结构图纸转绘产出的结构语义 IR（或扫描图纸+DXF）转换为上部三维结构计算模型架子，支持「一核四路 · 四选一」：
  (1) 通过 yjk-database 离线生成标准盈建科 .ydb 数据库（YJK 直开 / PKPM 可导入）；
  (2) 通过 YJK 9.0 MCP (direct_pipe) 或 PKPM SDK 外部直连软件建模；
  (3) 接入 PKPM Agent (PKPM 2027R1.0-64+) 生成三维模型包与一键插件；
  (4) 接入 YJK Agent (Y-Agent 1.0) 生成内部 bridge 零冲突建模脚本。
  当用户发出“建模”、“转结构模型”、“转 ydb”、“导入 YJK / PKPM 建模”、“搭三维模型架子”等指令时触发。
---

# 老建筑图纸转三维结构模型技能（`arch-scan-to-model` · 一核四路交互对齐工作流）

本技能承接 `arch-scan-to-cad` 转绘生成的结构语义中间模型（`IR JSON`）与 `22G101 DXF`，将其严格按构件真实尺寸、轴线偏心、层高、混凝土强度与抗震/风荷载计算参数转换为**基础以上的上部三维结构计算模型架子**。

---

## 一、五条不可妥协的工程与交互红线

1. **严禁闷头盲建，先预检诊断再分步对齐**：
   - 二维施工图转三维力学模型必然涉及嵌固端标高选取、历史材料标号近似折算、半层梯梁/短梯柱简化、无门窗表洞高取值以及原图跨层错位/笔误裁决。
   - **在未运行 `model_core.py --diagnose` 并就关键问题与用户沟通确认前，绝对禁止直接批量生成最终模型交付！**
2. **只建上部结构，复杂荷载分阶段解耦**：
   - **不建基础**：自动过滤 `floor_type == "foundation"` 及独基/条基/桩承台，仅建立首层嵌固端（基础顶或刚性拉梁顶）往上的上部结构自然层。
   - **暂缓复杂建筑荷载推导**：首期不自动推导建筑房间做法面层与隔墙线荷载（标准层统一写入软件默认占位恒/活载），优先保证三维几何架子、偏心、层高、材料与总信息 100% 准确跑通。
3. **几何尺寸、偏心、变截面、层高与总参数严保真**：
   - 严格按转绘确认的柱/梁/墙截面尺寸（含同一连续梁跨内 `section_override` 原位变截面，如悬挑跨 `300×950` vs 内跨 `300×600`）、柱 `EccX/EccY` 与梁墙右手螺旋 `Ecc` 偏心、各自然层真实层高、分楼层混凝土等级（联动 `ADR-016 story_table`）以及抗震设防烈度/分组/场地/抗震等级、基本风压/粗糙度写入模型。
   - **关于钢筋的实事求是边界**：YJK 与 PKPM 前处理建模库/API 仅支持写入**钢筋牌号级别**（如 `HPB235=6, HRB335=2, HRB400=3, HPB300=1`）与保护层厚度，无单根实配钢筋（如 `4Φ25`）字段；实配钢筋需在完成前处理模型架子后，在软件『鉴定加固 / 施工图模块』导入本仓库产出的 `22G101 DXF` 平法图挂接。必须向用户坦诚说明。
4. **历史材料标号近似取值强制双通道告知**：
   - 当原图采用历史旧标号（如 `200#` 折算约 `C18`、`150#`、`250#`、`300#`≈`C28`）而软件标准档仅有 `C15/C20/C25/C30...` 时，按最近标准档（如 `200# → C20`，或按用户确认取偏安全档 `C15`）入模，**且必须在对话回复与随附的 `*_manifest.md` 告知单中醒目列出原值、入模近似值及在 YJK/PKPM 软件内的修改位置**。
5. **跨设备零硬编码与零臆测接口**：
   - 严禁在任何代码或脚本中硬编码单机路径（通过 `.env` 与 `scripts/probe_env.py` 动态探测）；严禁手改 `.ydb` `tblProjectPara` 中的变长二进制 `BLOB`；对本地客户端分发的 `PKPMMCP/Base.py` 必须先通过 `probe_env.py --dump-pkpm-api` 或运行时反射核实函数签名。

---

## 二、强制交互式分关口工作流（Step 0 → Step 4）

### 交互式沟通准则
- **先运行诊断脚本抓全事实，再向用户发问**：先自查清楚所有标高线索、原图审图冲突（`arch_struct_diffs`）、跨层无下柱位置与缺失参数，绝不把脚本能查清的事甩给用户。
- **一次只对齐 1 个关口（拒绝长问卷轰炸）**：每个关口提供 2~3 个清晰选项，首项标 `(推荐)` 并附一句工程理由；若当前环境支持 `ask_question` 提问卡片工具，优先调用卡片交互。

### Step 0：输入盘点、预检诊断与本机环境探测
1. 检查目标工程是否已有通过校验的 `*_ir.json`：
   - 若用户直接给的是原始扫描图/PDF 且尚未转绘出 `IR JSON`，先调用 `arch-scan-to-cad` 技能完成轴网闭合、构件尺寸核对与 `IR JSON` 生成；
   - 若已有 `IR JSON`，立即并行执行建模前预检与环境探测：
     ```bash
     .\.venv\Scripts\python.exe -X utf8 scripts/model_core.py <path/to/ir.json> --diagnose
     .\.venv\Scripts\python.exe -X utf8 scripts/probe_env.py
     ```
2. 向用户简明汇报识别到的**上部自然层数、总高度、构件概览**，以及原图本身存在且影响三维力学的**图纸问题发现**（如跨层托柱/局部地下室顶板外扩、挑梁跨长标注笔误、缺详图构件等）。

### Step 1（关口 1）：竖向边界与特殊拓扑简化对齐
若诊断报告检出以下 `[DECISION_REQUIRED]` 项，逐项请用户拍板：
1. **首层嵌固端（柱底）标高确认**（当缺少 `story_table` 显式底标高时）：
   - 例如：`1. (推荐) 按 ±0.000m（室内刚性地面/拉梁顶）起算首层层高` vs `2. 按基础顶/地梁顶负标高（如 -0.700m / -1.200m）延伸首层柱长`。
2. **结构特殊构件简化口径**（按图纸实际检出项提问，无则跳过）：
   - **半层休息平台梯梁与室外短梯柱（`TL` / `TZ`）**：`(推荐) 楼梯间按开洞处理，同步跳过半层梯梁与独立短梯柱以保持主楼层刚性隔板干净（防悬臂孤立柱）` vs `开启 --include-midstory-beams 按节点降标高并入标准层`；
   - **砖混结构构造柱（`GZ`）**：`(推荐) 计算架子仅建承重墙与真框架柱，不将构造柱建为普通 RC 柱以免夸大抗侧刚度` vs `开启 --include-gz 建入节点柱`；
   - **无门窗表时的墙洞高度**：确认默认门高 `2100mm` / 窗台 `900mm`+窗高 `1500mm`（自动避让层高与梁高）或由用户补充门窗高度；
   - **预制空心板（`YKB`）**：`(推荐) 按等效板厚 + 原图跨向单向导荷楼板建入` vs `按全房间开洞留待人工定义装配板`。

### Step 2（关口 2）：历史材料近似取值与抗震/风荷载计算参数对齐
向用户展示拟写入模型的材料与总体计算参数，请用户确认或微调：
- **历史混凝土近似映射**：如原图 `200#`（≈`C18`）→ `(推荐) 取最近标准档 C20 入模并在交付清单醒目标注` vs `改取偏安全低一档 C15 入模`；
- **抗震与风荷载参数**：核对设防烈度、设计地震分组、场地类别、抗震等级，以及老图总说明常漏写的**项目所在地基本风压 `w0`（kN/m²）与地面粗糙度类别（A/B/C/D）**。

### Step 3（关口 3）：四条建模技术路线选择（四选一）
结合 `probe_env.py` 探测结果，请用户选择本次执行的建模路线（若用户已在指令中明确指定如“先转 ydb”，则直接采用无需重复追问）：

| 选项 | 路线名称 | 适用场景与特点 | 对应执行脚本 |
| :---: | :--- | :--- | :--- |
| **1** | **(推荐先测) `yjk-database` 离线生成 `.ydb`** | 零外部软件版本锁死，毫秒级生成 SQLite `.ydb` + 三道硬门禁反演自检；YJK 全版本直开，PKPM 可通过『导入 → YJK 文件(ydb)』读入 | `scripts/build_ydb.py` + `scripts/validate_ydb.py` |
| **2** | **外部 MCP / SDK 直连软件建模** | 不打开厂商智能体窗口，由外部 CPython 3.12 通过 YJK 9.0 `direct_pipe`（需关闭 YJK Agent 面板）实时驱动建模 | `scripts/yjk_api_driver.py --live` |
| **3** | **接入 PKPM Agent 建模** | 面向 `PKPM 2027R1.0-64+` + `PKPM Agent 2.5.9+`，导出三维物理坐标数据包与带运行时 `PKPMMCP/Base.py` 签名核验的一键插件 | `scripts/pkpm_agent_pack.py` |
| **4** | **接入 YJK Agent (`Y-Agent`) 建模** | 生成零依赖单文件 `yjk_api` 脚本，在 `YJK 9.0` 内置 `YJK Agent` 中借道 `bridge` 零管道冲突一键建模 | `scripts/yjk_api_driver.py --export-script` |

### Step 4：确定性建模执行、0mm 几何反演门禁与透明化交付

#### 路线 1 执行与强制校验命令
```bash
# 1. 生成上部结构 .ydb 与《三维模型交付与近似参数告知单》(*_manifest.md)
.\.venv\Scripts\python.exe -X utf8 scripts/build_ydb.py <ir.json> \
  --out outputs/<case>/<case>_upper.ydb \
  [--base-elev-m 0.0] [--concrete-mpa 20] [--wind-w0 0.40] [--wind-roughness B]

# 2. 运行三道自动化硬门禁（ID外键 + idNew镜像外键 + 2D实体轮廓反演比对与叠图预览）
.\.venv\Scripts\python.exe -X utf8 scripts/validate_ydb.py \
  --target outputs/<case>/<case>_upper.ydb \
  --ir <ir.json> \
  --preview-dir outputs/<case>/ydb_previews \
  --out-report outputs/<case>/ydb_validation.json
```
> **门禁标准**：`passed` 必须为 `true`（缺表数 `0`、`ID` 外键断链 `0`、`idNew` 镜像断链 `0`、柱中心反演最大误差 `<= 1.5mm`、梁/墙布尔对称差 `<= 3%`），且必须打开生成的 `ydb_verify_*F.png` 目视复核无悬空孤立柱、无漏跨、无偏心反号后方可交付！

#### 路线 2 / 路线 4 执行命令（YJK 9.0 `direct_pipe` & `YJK Agent` `bridge`）
```bash
# 生成零依赖双模建模脚本（可在 YJK Agent 内直接执行，或在外部 CPython 3.12 + --live 直连）
.\.venv\Scripts\python.exe -X utf8 scripts/yjk_api_driver.py <ir.json> \
  --export-script outputs/<case>/<case>_yjk9_agent_runner.py
```
- **避坑提醒**：若在 `YJK 9.0` 首次使用外部 MCP / `yjk_api`，需按官方说明确认替换 `<YJK9.0>/iADesignTools/YjkStructureToolsPipe.dll`，并可运行 `--fix-yjk-api-config` 自动修补 `yjk_api 0.3.1` 的 `config.json` 管道别名。建议同时附带同源 `.ydb` 备份文件。

#### 路线 3 执行命令（PKPM Agent `2027R1.0-64+`）
```bash
# 在装有 PKPM 2027R1+ 的测试机先探测提取真实 PKPMMCP/Base.py 函数签名（首次一次即可）
.\.venv\Scripts\python.exe -X utf8 scripts/probe_env.py --dump-pkpm-api outputs/pkpm_api_dump.json

# 生成 PKPM Agent 三维物理坐标数据包与插件目录
.\.venv\Scripts\python.exe -X utf8 scripts/pkpm_agent_pack.py <ir.json> \
  --out-dir outputs/<case>/<case>_pkpm_agent_plugin
```

#### 交付必含内容
每次建模完成后，必须向用户清晰交付：
1. **模型产物路径**（`.ydb` 文件 / Agent 插件脚本）与 **几何反演核验结论 + 各层预览图链接**；
2. **`*_manifest.md` 核对与近似告知单链接**，明确列出所有近似项（如 `200# → C20`、无梁挑板封边虚梁、半层短梯柱处理等）及在软件界面中的具体修改入口；
3. **自动同步导出的 `*_rebar_manifest.json` 既有实配承载力清单**：在 YJK/PKPM 完成现行规范配筋计算后，可直接运行 `scripts/check_capacity_gap.py --ir <ir.json> --calc <calc.csv> --out-dxf <gap_heatmap.dxf>` 生成按历史牌号强度折算（$\eta = f_{y,\text{orig}} A_{s,\text{orig}} / f_{y,\text{calc}} A_{s,\text{calc}}$）的红/黄/绿改造加固配筋缺口热力图与优先级清单。
