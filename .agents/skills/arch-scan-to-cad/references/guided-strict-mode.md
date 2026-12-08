# Gear 1：强管控托管档操作手册（专为 Codex / WorkBuddy / 豆包 / OpenCode 及国产/弱视觉模型设计）

> **适用对象**：Codex、WorkBuddy、豆包、OpenCode、Cursor、Cline 等通用 Agent，搭配 DeepSeek、GLM、Qwen、Step、Seed 等视觉或上下文受限模型。
> **核心铁律**：**不要靠大脑记全套流程，不要自己手写整份单体 `ir.json`，永远让 `scripts/cad_workflow.py` 推着你一步一步走！**

---

## 一、绝对禁止的 6 条翻车红线（违者必出废图或烧爆 Token）

1. **严禁直接手写完整 `ir.json`**：大段嵌套 JSON 会导致输出截断、漏画 70% 构件与语法死循环。**必须用极简扁平 CSV 分片逐张切片落盘**，由 `cad_workflow.py assemble` 确定性拼装！
2. **严禁一轮对话加载超过 2 张图片**：历史图片在单线程上下文中会反复计费造成 $O(N^2)$ Token 爆炸！每轮最多只读 **1~2 张 `1400px` 经济瓦片**，立刻 `add-shard` 落盘。
3. **严禁跳过开工对齐或跳过《原图理解确认书》**：`cad_workflow.py` 与 `render_dxf.py --session` 会物理拦截退出码 `10`/`11`。
4. **严禁猜测模糊字符或未见跨格**：看不清 `Φ/ΦⅡ/ΦⅢ`、模糊数字或重叠文字，**立刻在 CSV 的 `doubt` 列写明疑点（或调用 `add-doubt`），并切 400% 高清局部图发给用户确认**。
5. **严禁写偷懒省略词**：写 `...`、`同理`、`其余同`、`省略`、`TBD`、`etc.` 会被 `add-shard` 当场拒收。
6. **严禁把整页 8000px 原图直接喂给视觉模型**：必须先用 `--budget eco --prune-blank --with-ruler` 切片，让每个钢筋字符放大到国产视觉模型清晰可读的尺寸，同时自动剔除 30%~50% 空白边瓦片。

---

## 二、零脑力负担「单步跟跑」标准流程

每完成一步后，若不确定下一步做什么，直接运行：
```bash
python -X utf8 scripts/cad_workflow.py next --work-dir outputs/<case>/work
```
脚本会直接输出**当前唯一 1 步任务、当前 1 张切片路径、10 行 CSV 表头模板与下一条精确命令**！

### 阶段 0：初始化与硬锁 A（开工对齐）
```bash
# 1. 初始化工作区，获取标准化对齐问询单
python -X utf8 scripts/cad_workflow.py init --work-dir outputs/<case>/work --input <图纸路径>
```
→ 把返回的 `alignment_prompt` 原样发给用户，**立刻结束本轮回复，停止调用任何工具，等待用户回复！**

用户回复后解锁硬锁 A：
```bash
python -X utf8 scripts/cad_workflow.py confirm-alignment \
  --work-dir outputs/<case>/work \
  --scope all --elements beam,slab --text-mode adaptive --slab-mode full --retrofit-class C
```

### 阶段 1：极省 Token 预处理（先提矢量字，再切 `eco` 标尺瓦片）
```bash
# 1. 若输入是 PDF：先探测并尝试 0 视觉 Token 提取矢量文本层
python -X utf8 scripts/preprocess.py inspect <input.pdf> --out outputs/<case>/inspect.json
python -X utf8 scripts/preprocess.py extract-text <input.pdf> --pages all --out outputs/<case>/text_layer.json

# 2. 按需渲染原图 + 切经济型带标尺瓦片（自动剔除空白片，1400px 适配 GLM/Qwen/Step/Seed！）
#    建议按柱网密度设置 --cols/--rows，让每张瓦片只覆盖 2x2 ~ 3x2 个柱网跨格！
python -X utf8 scripts/preprocess.py render <input.pdf> --pages 1-4 --out outputs/<case>/pages --enhance shadow --overview
python -X utf8 scripts/preprocess.py axis-bands outputs/<case>/pages/<sheet>_raw.png --out outputs/<case>/axes --enhance shadow
python -X utf8 scripts/preprocess.py tiles outputs/<case>/pages/<sheet>_raw.png \
  --out outputs/<case>/tiles_F02 --cols 4 --rows 3 --overlap 0.22 \
  --budget eco --prune-blank --with-ruler --ocr-hint

# 3. 登记本层非空切片考勤表（漏读任何一片，后面 assemble 会物理拦截！）
python -X utf8 scripts/cad_workflow.py register-tiles \
  --work-dir outputs/<case>/work --floor F02 \
  --tiles-manifest outputs/<case>/tiles_F02/tiles_manifest.json
```

### 阶段 2A：锁定总说明、材料原牌号、层高表与轴网 0mm 闭合
```bash
# 保存材料与层高表
python -X utf8 scripts/cad_workflow.py save-meta --work-dir outputs/<case>/work --file outputs/<case>/work/meta_draft.json

# 保存单层轴网（当场校验 0mm 闭合，不闭合拒绝入库）
python -X utf8 scripts/cad_workflow.py save-grid --work-dir outputs/<case>/work --floor F02 --file outputs/<case>/work/grid_F02.json
```

### 阶段 2B：逐切片极简 CSV 增量实录（核心省 65% Token！）
循环调用 `cad_workflow.py next`，每次**只看 1 张瓦片**，写出 5~25 行极简 CSV，立即落盘：

1. **柱分片 CSV（`cols_T_r1c1.csv`）**：
   ```csv
   id,kind,x,y,dx_mm,dy_mm,shape,b_mm,h_mm,diameter_mm,rebar_all,stirrup,doubt
   KZ1,frame_column,1,A,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),
   KZ2,frame_column,2,A,0,0,circle,,,600,10HRB400-20,HPB235-8@100/200(2),
   ```
2. **墙分片 CSV（`walls_T_r1c1.csv`）**：
   ```csv
   id,kind,x0,y0,x1,y1,thickness_mm,offset_mm,openings_spec,doubt
   Q1,shear_wall,1,A,1,B,250,0,door:1200@3000:h2100,
   W1,bearing_brick_wall,3,A,3,B,240,0,window:1500@2400:h1500:s900,
   ```
3. **梁分片 CSV（`beams_T_r1c1.csv`）**：
   ```csv
   id,kind,orient,axis,from,to,offset_mm,b_mm,h_mm,stirrup,top_cont,bot_cont,side_rebar,spans_spec,doubt
   KL1,rc_frame_beam,h,A,1,3,0,300,600,HPB235-8@100/200(2),2HRB400-20,3HRB400-20,,"1-2:L=4HRB400-20|M=4HRB400-20|R=5HRB400-22 3/2",
   ```
4. **楼板与开洞分片 CSV（`slabs_T_r1c1.csv`）**：
   ```csv
   id,kind,x0,x1,y0,y1,h_mm,elev_off_m,bot_x,bot_y,top_x,top_y,free_edges,neg_bars,doubt
   B1,cast_in_place,1,2,A,B,120,0,HPB235-8@150,HPB235-8@150,,,,"left:ext:HPB235-10@150:650;right:int:HRB335-10@150:1100/1100",
   H1,opening,2,3,A,B,,,,,,,,,,
   ```
5. **写入分片**（如该切片确实无任何结构构件，用 `mark-tile-empty` 显式签核）：
   ```bash
   python -X utf8 scripts/cad_workflow.py add-shard \
     --work-dir outputs/<case>/work --floor F02 --category beams --tile T_r1c1 --file outputs/<case>/work/beams_T_r1c1.csv
   ```
   > 若瓦片上有局部字迹看不清：借助瓦片四边红色归一化刻度，直接跑 `preprocess.py crop` 切 400% 放大图，并用 `add-doubt --crop <局部图>` 登记疑点，严禁猜！

### 阶段 2C：原图反投影叠图查漏 + 硬锁 B（《原图完全理解与构件清点确认书》）
```bash
# 1. 所有非空切片读完后，先生成《原图完全理解与构件清点确认书》
python -X utf8 scripts/cad_workflow.py build-dossier --work-dir outputs/<case>/work
```
→ 把生成的 `02_understanding_dossier.md`（含逐层构件数、楼板覆盖率 %、孤立柱清点与全部疑点截图）完整展示给用户，**立刻停止调用任何工具，等待用户审阅签核！**

用户回复「确认理解无误」后解锁硬锁 B 并进入 Phase II 出图：
```bash
python -X utf8 scripts/cad_workflow.py confirm-understanding --work-dir outputs/<case>/work
python -X utf8 scripts/cad_workflow.py assemble --work-dir outputs/<case>/work --out outputs/<case>/ir.json
python -X utf8 scripts/render_dxf.py outputs/<case>/ir.json --out outputs/<case>/<case>_v1.dxf --split-sheets --session outputs/<case>/work/00_session.json
python -X utf8 scripts/audit_dxf.py outputs/<case>/<case>_v1.dxf --scale 100 --ir outputs/<case>/ir.json
python -X utf8 scripts/render_report.py outputs/<case>/ir.json --out-md outputs/<case>/report.md --out-html outputs/<case>/report.html
```

---

## 三、多 Agent 省 Token 与防上下文腐烂策略

| 宿主 Agent 类型 | 典型平台 | 强制执行策略 |
| :--- | :--- | :--- |
| **支持子代理 / 独立 Worker** | Codex、OpenCode、Claude Code | **主控 Agent 严禁直接把大量瓦片读进主对话**！为每 `1~2` 张瓦片派发一个干净上下文的读图子代理：子代理看图 → 写 CSV 调 `add-shard` → 仅返回 3 行文本摘要后退出（图片 Token 随子代理销毁，主线程从 $O(N^2)$ 降至 $O(N)$）。 |
| **单线程聊天 / IDE Agent** | WorkBuddy、豆包、Cursor、Cline | 所有进度均已持久化在 `outputs/<case>/work/00_session.json`！每完成 1 层（或完成 Phase I 理解确认后），主动提示用户执行 `/compact` 或新开干净对话并运行 `cad_workflow.py status --work-dir outputs/<case>/work` 无损续跑。 |

### 读图子代理标准固定 Prompt 模板（可直接套用）
> 你是结构工程图纸局部切片实录员。你只需读取切片 `<tile_image_path>`（瓦片编号 `<tile_id>`，楼层 `<floor_id>`，已锁定轴网见 `<grid_json_path>`）。
> 铁律：1) 只记录你在本切片中 100% 清晰看到的构件；2) 严禁推算切片外未见跨格，严禁写 `...`/`同理`/`省略`；3) 严禁写裸 `Φ`，必须写明确牌号（如 `HRB400-20`）；4) 任何模糊/粘连/看不清的数字或钢筋牌号，一律在 CSV 的 `doubt` 列说明具体位置与疑点，绝不猜测！
> 请将本切片可见构件写入极简 CSV 并运行 `cad_workflow.py add-shard`，完成后仅回复写入条数与疑点列表（不超过 5 行）。
