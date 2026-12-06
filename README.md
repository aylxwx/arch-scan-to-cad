# arch-scan-to-cad

将老建筑/结构扫描版图纸（蓝图、白图 PDF、手机实拍图）识别并转换为**可编辑的现行 `22G101` + TSSD 平法 CAD 施工图（DXF）**、**新旧规范演进与建结冲突审计报告**，以及**上部三维结构计算模型架子（YJK `.ydb` / YJK 9.0 MCP & Y-Agent / PKPM Agent）**。

## 核心能力与固化技能

1. **老图纸转标准 CAD 与结构审计（P1 + P1.5）**：[`.agents/skills/arch-scan-to-cad/SKILL.md`](./.agents/skills/arch-scan-to-cad/SKILL.md)
   - `scripts/core/`：统一唯一事实源（SSOT）共享内核（`layer_standard.py`、`material_parser.py`、`geom_engine.py`、`ir_schema.json` Draft-2020-12 正式契约）
   - `scripts/preprocess.py`：EXIF 自动旋正、原生像素解码（递归 Form XObject）、4× 快速蓝图/反相晒蓝/手机去阴影增强、四向轴网切片与 `overlay` 2/3/4 点单应性叠图 QA
   - `scripts/validate_ir.py`：Draft-2020-12 Schema + 0mm 轴网闭合、材质保真、梁柱偏心齐平与三维建模预检硬校验（`--check-modeling`）
   - `scripts/render_dxf.py`：符合公司标准 + `22G101` + TSSD 标准的多比例自适应 CAD 与节点/柱大样生成引擎
   - `scripts/audit_dxf.py`：一键 15 项自动化 DXF 质量硬审计门禁（支持单图与多图总装全量梁内吊筋校验及多比例适配）
   - `scripts/render_report.py` + `scripts/apply_decisions.py`：新旧规范对标与建结冲突交互式 HTML/MD 报告（支持浏览器自动暂存、一键导出 `decisions.json` 并闭环回写 IR）
2. **转绘成果转三维结构模型（P2 · 一核四路四选一）**：[`.agents/skills/arch-scan-to-model/SKILL.md`](./.agents/skills/arch-scan-to-model/SKILL.md)
   - **强制交互式预检对齐**：`scripts/model_core.py <ir.json> --diagnose`（空间哈希加速 30×，147m 综合楼 3 秒内归一化）
   - **路线 1（离线数据库）**：`scripts/build_ydb.py` + `scripts/validate_ydb.py`（离线生成标准 `.ydb` + 自动导出 `*_rebar_manifest.json`，执行双轨外键 + 独立原始 IR 轮廓 0mm 反演校验）
   - **路线 2/3/4**：`scripts/yjk_api_driver.py`（Base64+zlib 零注入双模脚本）、`scripts/pkpm_agent_pack.py`（AST 编译自检插件包）、`scripts/probe_env.py`（限深跨机环境探测与 GBK/async AST 提取）
3. **改造加固与逆向增值工具链（Phase C）**：
   - `scripts/check_capacity_gap.py`：原图实配 vs 现行计算**强度折算配筋缺口对比**（$\eta = f_{y,\text{orig}} A_{s,\text{orig}} / f_{y,\text{calc}} A_{s,\text{calc}}$）→ 红/黄/绿热力图 DXF + 优先级清单
   - `scripts/export_bom.py`：分层/全楼混凝土、砌体、现浇板面积与原牌号钢筋工程量清册（MD / CSV / DXF 表格 JSON）
   - `scripts/import_legacy_dxf.py`：从老旧非标 DXF 逆向提取轴网、柱、梁骨架生成通过 Schema 校验的 IR 草案
4. **自动化回归测试（`tests/`）**：`pytest tests -v` 覆盖核心契约、多比例 15 项 CAD 门禁、P2 三维建模与全部 Phase C 工具。

## 快速上手

```bash
# 1. 安装 Python 依赖并运行自动化测试套件
pip install -r requirements.txt
pytest tests -v

# 2. 探测本机 YJK / PKPM 四路线建模环境（跨设备零硬编码，可选配置 .env）
python scripts/probe_env.py

# 3. 运行三维建模前预检与工程师对齐清单
python scripts/model_core.py outputs/simple04/simple04_full_ir.json --diagnose

# 4. 生成上部结构 .ydb 模型、近似参数告知单与实配钢筋承载力清单，并执行几何反演硬校验
python scripts/build_ydb.py outputs/simple04/simple04_full_ir.json --out outputs/simple04/simple04_upper.ydb
python scripts/validate_ydb.py --target outputs/simple04/simple04_upper.ydb --ir outputs/simple04/simple04_full_ir.json --preview-dir outputs/simple04/ydb_previews
```
