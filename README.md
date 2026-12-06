# arch-scan-to-cad

将老建筑/结构扫描版图纸（蓝图、白图 PDF、手机实拍图）识别并转换为**可编辑的现行 `22G101` + TSSD 平法 CAD 施工图（DXF）**、**新旧规范演进与建结冲突审计报告**，以及**上部三维结构计算模型架子（YJK `.ydb` / YJK 9.0 MCP & Y-Agent / PKPM Agent）**。

## 核心能力与固化技能

1. **老图纸转标准 CAD 与结构审计（P1 + P1.5）**：[`.agents/skills/arch-scan-to-cad/SKILL.md`](./.agents/skills/arch-scan-to-cad/SKILL.md)
   - `scripts/preprocess.py`：原生像素解码、蓝图 R 通道增强、手机实拍去阴影增强与切片
   - `scripts/validate_ir.py`：0mm 轴网闭合、材质保真、梁柱偏心齐平与三维建模预检硬校验（`--check-modeling`）
   - `scripts/render_dxf.py`：符合公司标准 + `22G101` + TSSD 标准的全闭合 CAD 与节点/柱大样生成引擎
   - `scripts/audit_dxf.py`：一键 15 项自动化 DXF 质量硬审计门禁（含全图梁内吊筋零探出与多比例适配）
   - `scripts/render_report.py`：新旧规范对标与建结冲突交互式审计报告生成
2. **转绘成果转三维结构模型（P2 · 一核四路四选一）**：[`.agents/skills/arch-scan-to-model/SKILL.md`](./.agents/skills/arch-scan-to-model/SKILL.md)
   - **强制交互式预检对齐**：`scripts/model_core.py <ir.json> --diagnose`（建模前自动排查嵌固端标高、历史混凝土近似折算、半层梯梁/短梯柱、无门窗表洞高及原图跨层错位，逐关口与用户确认，绝不盲建）
   - **路线 1（离线数据库）**：`scripts/build_ydb.py` + `scripts/validate_ydb.py`（基于 [`.agents/skills/yjk-database/`](./.agents/skills/yjk-database/SKILL.md) 离线生成标准 `.ydb` 并执行双轨外键 + 2D 实体轮廓 0mm 反演校验）
   - **路线 2（外部 MCP / SDK 直连）**：`scripts/yjk_api_driver.py --live`（YJK 9.0 `direct_pipe`）
   - **路线 3（接入 PKPM Agent）**：`scripts/pkpm_agent_pack.py` + `scripts/probe_env.py --dump-pkpm-api`
   - **路线 4（接入 YJK Agent / `Y-Agent`）**：`scripts/yjk_api_driver.py --export-script`（`bridge` 零管道冲突模式）

## 快速上手

```bash
# 1. 安装 Python 依赖
pip install -r requirements.txt

# 2. 探测本机 YJK / PKPM 四路线建模环境（跨设备零硬编码，可选配置 .env）
python scripts/probe_env.py

# 3. 运行三维建模前预检与工程师对齐清单
python scripts/model_core.py outputs/simple04/simple04_full_ir.json --diagnose

# 4. 生成上部结构 .ydb 模型与近似参数告知单，并执行几何反演硬校验
python scripts/build_ydb.py outputs/simple04/simple04_full_ir.json --out outputs/simple04/simple04_upper.ydb
python scripts/validate_ydb.py --target outputs/simple04/simple04_upper.ydb --ir outputs/simple04/simple04_full_ir.json --preview-dir outputs/simple04/ydb_previews
```
