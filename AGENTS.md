# arch-scan-to-cad — 项目规则与跨设备上下文指南

## 项目简介
- **仓库**：`aylxwx/arch-scan-to-cad`（Public）
- **目标**：将老建筑扫描版图纸（如纸质蓝图/白图扫描件、PDF、高分辨率影像）识别并转换为**可编辑的 CAD 图纸**（如 DXF / DWG）。

---

## 跨设备协作协议（重要）
本项目会在多台设备间切换开发，所有会话延续都以仓库内的结构化文档为准：

1. **新会话 / 切换设备开始时**：
   - 先读取 `docs/progress.md` 了解当前阶段、已完成事项、阻塞点与下一步计划。
   - 涉及架构、算法或依赖选型时，先查阅 `docs/decisions.md` 确认已有决策，避免重复讨论或推翻既有方案。
2. **完成阶段性任务或准备切换设备前**：
   - 更新 `docs/progress.md` 中的「当前状态」「已完成」「下一步待办」和「交接备忘」。
   - 如有关键技术选型、参数约定或避坑结论，追加记录到 `docs/decisions.md`。
   - 提醒用户执行 `git add` / `git commit` / `git push`，以便另一台设备无缝接续。
3. **跨设备兼容性约束**：
   - **禁止在代码或配置中硬编码单机绝对路径**（如 `F:\...`、`C:\Users\...`）；统一使用相对路径或环境变量配置。
   - 保持文档简洁、高信息密度，不在 `AGENTS.md` 中堆砌临时日志（临时进度统一放 `docs/progress.md`）。

---

## 目录约定（随项目演进更新）
```text
arch-scan-to-cad/
├── AGENTS.md           # 本文件：Antigravity 自动加载的项目规则
├── README.md           # 项目说明与快速上手
├── .gitignore          # 忽略环境、大模型权重、大体积扫描图与临时输出
├── requirements.txt    # 极薄确定性 Python 依赖清单
├── .agents/
│   └── skills/
│       └── arch-scan-to-cad/  # 仓库级固化 Skill（跨设备自动发现）
├── scripts/            # 预处理 / IR 硬校验 / TSSD DXF 生成 / 报告生成脚本
└── docs/
    ├── progress.md     # 跨设备开发进度与交接备忘（高频更新）
    ├── decisions.md    # 关键技术选型与架构决策记录（ADR）
    ├── requirements.md # 项目需求文档
    ├── knowledge/      # 领域规范、22G101、TSSD/ezdxf 与 IR Schema 知识库
    └── research/       # 外部方案与案例样本巡检调研
```

---

## 工程与数据规范
- **大文件不入库**：原始高分辨率扫描图纸、模型权重文件（`.pt` / `.onnx` / `.safetensors` 等）及批量生成的 CAD 产物默认不提交到 Git，统一放在被 `.gitignore` 忽略的本地目录（如 `data/`、`models/`、`outputs/`）。
- **版本提交**：每次提交尽量保持单一清晰意图，提交信息简明扼要。
- **敏感信息**：API Key、Token 等一律通过 `.env` 管理，严禁提交到仓库。
