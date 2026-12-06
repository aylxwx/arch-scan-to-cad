# P2 老建筑转三维结构模型 —— 四路线深度可行性调研与排雷报告

> **归档日期**：2026-12-04  
> **证据基准**：盈建科官方 Gitee 仓库（`yjk-opensource/yjk-mcp` v9.0.0、`yjkapi-python` v0.3.1 `.whl` 拆包与 `docs/API.md`）、构力科技 `whocareyw/PKPMAgentRelease` v2.5.9 手册与官方网壳插件源码、清华大学陆新征团队 `structureclaw` 生产级转换源码、`yjk-database` 样本库（`mini.ydb`、`01~03.ydb` 79 张 SQLite 表字节比对）、本机 `YJK 8.1` DLL 探查及本仓库 `simple01~05` 全量 `IR JSON` 扫描。

---

## 1. 四条技术路线完备度与硬门槛实证结论

| 维度 | 路线 1：`yjk-database` 离线 `.ydb` | 路线 2：外部 MCP / 官方 SDK 直连 | 路线 3：接入 PKPM Agent (`2.5.9`) | 路线 4：接入 YJK Agent (`Y-Agent 1.0`) |
| :--- | :--- | :--- | :--- | :--- |
| **可行性结论** | **100% 可闭环（自主可控最高）** | **YJK 9.0 可闭环（有补丁门槛）；PKPM 无外部独立 MCP（须走 `APIPyInterface`）** | **不支持外部静默遥控聊天；可做成内部插件/脚本运行** | **可闭环！与路线 2-YJK 共用同一套 `yjk_api` 双模代码** |
| **现有轮子完成度** | `yjk_db.py` 仅 ~15%（纯 SQLite 读写与外键检查，0 建模/切分逻辑） | YJK 9.0 约 85%（111 个 `model_*` 工具）；PKPM 外部 MCP 为 0% | 公开代码仅 ~30%（梁/墙/板完整 `Base.py` 位于 `PKPM 2027R1+` 本地安装目录） | 约 85%（底层同调 `YjkStructureToolsPipe.dll` 322/346 工具） |
| **软件与环境要求** | 生成阶段零软件依赖；YJK V5~V9 直开，PKPM 支持「导入 YJK(ydb)」 | YJK 9.0.0+ + **锁死 CPython 3.12** + 覆盖 `YjkStructureToolsPipe.dll` + 修补 `config.json` + 关闭 `YJKAgent` | **`PKPM 2027R1.0-64+`** + `PKPM Agent 2.5.9`，工程须先打开且无模态弹窗 | YJK 9.0.0+ + `SetupYJKAgent_1.0.0`（内部走 `bridge.pyd` 通道，无外部 `pipe_busy`） |
| **实配钢筋写入** | **前处理 `.ydb` 不支持**（仅支持钢筋级别与保护层） | **前处理阶段不支持**（`dsn_*` 配筋接口均为计算后只读） | **前处理建模阶段不支持** | **前处理建模阶段不支持** |

---

## 2. 一手源码与数据库逆向排雷清单（开发红线）

### 2.1 `.ydb` 数据库直写五大铁律
1. **标准层混凝土等级单位勘误**：旧版 `dtlModel.docx` 误写 `tblStdFlrPara` Kind `2/4/5/6` 为 `×10³`，实测 `mini.ydb`、`01.ydb`、`03.ydb` 真实值均为 **`×10`**（例如 `C30 = 300`，`C35 = 350`，砂浆 `M5 = 50`，砌块 `MU10 = 100`）；且 `tblStdFlr.Para` 逗号串前 24 段须与 `tblStdFlrPara` 保持同步。
2. **截面 `ShapeVal` 尾缀规则**：`tblColSect` 与 `tblBeamSect` 的 `ShapeVal`（及梁 `ShapeVal1`）并非纯宽高，实测格式为 `"{Kind},{B},{H},{Mat},{SectID},"`（圆形柱 `Kind=3` 为 `"3,{D},{Mat},{SectID},"`）。
3. **双轨编号外键（`ID` + `idNew`）同步**：现代 `.ydb` 构件表（如 18 列的 `tblBeamSeg`、24 列的 `tblColSeg`、67 列的 `tblSlab`）同时存在 `ID` 体系外键（`StdFlrID/JtID/GridID/SectID`）与 `idNew` 镜像外键（`idNewBzc/idNewNode/idGrid/idDef`），空引用统一填无符号 `-1`（`4294967295`）。
4. **严禁伪造 `tblProjectPara` 二进制 `BLOB`**：对比 `mini/01/03.ydb` 证实，`ID 200, 213, 214, 224, 525, 529, 532, 602, 656` 为随自然层数动态变长的 C++ 二进制结构体字节流；离线建库仅更新明文标量参数（工程名 `2`、最大 ID `4`、结构体系 `101`、粗糙度 `201`、基本风压 `202`、地震分组 `301`、场地类别 `303`、阻尼比 `305`、抗震等级 `701~703`），其余交由 YJK 导入修复时按层数自动重算。
5. **实配钢筋阶段隔离**：`dtlmodel` 建模表仅存储钢筋牌号枚举（`1=HPB300, 2=HRB335, 3=HRB400, 4=HRB500, 6=HPB235`），具体纵筋/箍筋实配信息须在计算数据生成后通过设计库或鉴定加固模块「导入 `22G101 DXF`」挂接。

### 2.2 YJK 9.0 `yjk-mcp` / `yjk_api` 与 `YJK Agent` 双模机制
- 拆解 `yjk_api-0.3.1-cp312-cp312-win_amd64.whl` 证实：`yjk_api.get_client()` 内置 `bridge.pyd`（由 `YJK Agent` 内部 `execute_python` 调用）与 `direct_pipe.pyd`（外部直连 `YjkAgentPipeBase.agent.structure.<PID>` 单客户端管道），**一套批量脚本可同时服务路线 2 与路线 4**。
- 公开包 `0.3.1` 存在 `manifest` 产品名 `"yjk-structure"` 与 `config.json` 键名 `"yjk_structure_yjks"` 不一致的官方 Bug，连接前需检查补齐别名。
- 官方 `examples/README.md` 明确标注 9.0 暂缺楼梯（`stair`）与消能器建模 API，楼梯间统一按楼板全房间开洞建模。

### 2.3 PKPM 外部 SDK 与 `PKPM Agent` 边界
- 构力未发布外部独立 `stdio` MCP 包：外部脚本直生模型走 `APIPyInterface`（产出 `.jws`），而 `PKPM Agent 2.5.9` 内部插件走 `connect_to_server("pkpmmcp")`（要求 `PKPM 2027R1.0-64+`）。
- 编写路线 3 插件前，必须先从装有 `PKPM 2027R1+` 的目标机提取 `Ribbon/PythonEnv/PKPMMCP/Base.py` 完整函数表，严禁凭空猜测未公开函数签名。

---

## 3. 二维转绘图到三维结构模型的 8 项共用工程转换规则

基于 `simple01~05` 全量扫描结果，共用内核 `scripts/model_core.py` 统一执行以下归一化：
1. **仅建基础以上结构**：自动过滤 `floor_type == "foundation"` 及全部基础构件；首期暂缓复杂建筑房间与隔墙线荷载自动推导。
2. **楼面层 ↔ 自然层映射**：施工图 `2F` 梁板映射为模型第 1 自然层顶面梁板，配对首层竖向柱墙；支持显式指定首层柱底（基础顶/嵌固端）标高。
3. **多分区合图与微错层归并**：同标高多分区（如 `simple05` 东西区）按全局轴网合并；`<=100mm` 局部降板/错层转写为构件标高差 `hdiff / cc`。
4. **门窗墙洞竖向高度补全**：2D `IR` 缺洞高时，按安全默认规则（门 `HDiff=0, H=2100`；窗 `HDiff=900, H=1500`）并自动截断至 `层高 - 梁高 - 50mm`，同时向用户输出提示。
5. **平面全交点打断（Planar Graph Split）**：所有主梁、次梁、墙体、悬挑段在交点处精确打断为共享 `Joint` 与 `Grid`（默认 `20mm` 容差归并），防止次梁悬空。
6. **偏心零反号换算**：严格按实测 `01.ydb / 03.ydb` 偏心符号规则转换柱 `EccX/EccY` 与梁/墙 `Ecc`，并通过 `.ydb` 反向 2D 布尔比对（`0mm` 翻转容忍）强制校验。
7. **历史混凝土标号近似映射与显式告知**：对 `200#`（≈C18 → 近似取 `C20`）、`150#`（→ `C15`）、`250#`（→ `C25`）、`300#`（→ `C30`）等老标号取最近标准档写入，**强制在终端摘要与模型清单中醒目列出原标号、近似写入值及修改方法**。
8. **构造柱与预制板语义保护**：区分混凝土剪力墙（`Mat=6`）与砌体承重墙（`Mat=1`）；砖混 `masonry_tie_column` 默认不混同为普通大刚度框架柱（可控开关）；`precast_ykb` 预制板区标记单向导荷。
