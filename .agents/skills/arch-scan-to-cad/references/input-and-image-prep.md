# 多模态识图预处理与原图叠图核验指南

本文档用于**阶段 1（图纸解码与增强）**与**阶段 3/4（原图叠图自检）**，覆盖扫描 PDF、矢量 PDF、单张扫描图及手机实拍图纸。

---

## 1. 四类常见输入的解码策略

| 输入类型 | 核心风险 | 正确处理方式 |
| :--- | :--- | :--- |
| **扫描版 PDF（含 A4 容器套大图）** | 直接按页面尺寸（如 A4 210×297mm）200 DPI 渲染会严重降采样，小字号钢筋符号直接糊死 | 必须先探测页内**嵌入图像的原生像素宽高**，按接近原生像素（如长边 `max_side=8000~10000`）渲染 |
| **矢量版 PDF** | 线条极细、缩放不足时小数点与钢筋符号易黏连 | 按 `250~300 DPI` 渲染，对配筋表/节点大样局部裁切放大；同时可提取文本层辅助校对（仍须视觉复核防乱码） |
| **高清扫描单图（JPG/PNG/TIF）** | 分辨率常超 50MP~100MP，直接送入大模型会被自动压缩 | 禁止全图直读细部：先出 2000px 缩略总览定位区域，再对轴网、表头、配筋区按 1:1 局部裁切分批精读 |
| **手机实拍图纸** | 存在强烈光照不均、阴影、折痕反光、梯形透视畸变与局部卷角遮挡 | 先做 LAB 亮度通道去影增强，再对高密节点做 2x 微距裁切；几何复核必须采用 **4 点透视单应性变换** 而非简单线性缩放 |

---

## 2. 非破坏性图像增强策略

**铁律**：永远保留一份未处理的 `_raw` 原图，增强图仅作辅助读字，**严禁做粗暴全局二值化**（会抹掉细虚线、折痕处淡铅笔字和圆圈钢筋符号）。

| 图纸外观 | 推荐增强模式 | 算法要点 |
| :--- | :--- | :--- |
| **蓝图 / 发黄氨熏图** | `blueprint` | 提取 RGB 的 **R（红）通道**（蓝线最暗、黄底最亮）+ 大核高斯背景除法 + 温和 CLAHE（`clipLimit=2.0`） |
| **手机实拍图（带阴影/台灯反光）** | `shadow` | 转 LAB 空间，仅对 **L 亮度通道**做大核高斯背景除法（`L / GaussianBlur(L) * 238~245`）+ 温和 CLAHE，保留原色区分红笔批注 |
| **淡铅/淡墨黑白老扫描件** | `gray_gamma` | 灰度化 + 大核光照归一化 + Gamma 变暗（`gamma≈1.45`），加深细线而不产生黑斑噪点 |
| **清晰白底黑线扫描件 / 矢量导出** | `none` | 不做额外增强，直接原像素裁切 |

---

## 3. 仓库内标准预处理 CLI（跨平台）

> 下面统一使用 `python` 表示当前环境的 Python 解释器（在虚拟环境中按系统替换为 `.venv/bin/python` 或 `.\.venv\Scripts\python.exe`）。

```bash
# 1. 探测 PDF 页数、纸张尺寸、旋转角与内嵌原图真实像素（第一步必做！）
python -X utf8 scripts/preprocess.py inspect <input.pdf> --out outputs/<case>/inspect.json

# 1b. 若为矢量 PDF，优先 0 视觉 Token 提取全页嵌入式文本与精确坐标（大幅省 Token + 零误读！）
python -X utf8 scripts/preprocess.py extract-text <input.pdf> --pages all --out outputs/<case>/text_layer.json

# 2. 按原生分辨率渲染指定页（支持 --rotate 90/180/270、--split-y 0.50 拆上下双图、--enhance blueprint|shadow|gray_gamma）
python -X utf8 scripts/preprocess.py render <input.pdf> --pages 1,3-5 --out outputs/<case>/pages --enhance shadow --overview

# 3. 裁切四向轴网与尺寸条带（超宽横向/超高竖向条带均自动二分防文字压缩）
python -X utf8 scripts/preprocess.py axis-bands <page_raw.png> --out outputs/<case>/axes --margin 0.18 --enhance blueprint

# 4. 按归一化坐标精准裁切指定大样/配筋表/总说明（name:x0,y0,x1,y1;...）
python -X utf8 scripts/preprocess.py crop <page_raw.png> --boxes "notes:0.65,0.05,0.98,0.85;detail1:0.10,0.40,0.45,0.75" --out outputs/<case>/crops --max-dim 2600

# 5. 生成重叠瓦片与索引图（默认 --prune-blank 自动剔除空白边省 30%~50% Token；
#    跨 Agent/国产视觉模型推荐加 --budget eco --with-ruler，输出 1400px 带坐标刻度瓦片，并可选 --ocr-hint）
python -X utf8 scripts/preprocess.py tiles <page_raw.png> --out outputs/<case>/tiles --cols 4 --rows 3 --overlap 0.22 --roi 0.05,0.08,0.92,0.92 --budget eco --prune-blank --with-ruler
```

**直接拿到单张照片/扫描图（非 PDF）时**：跳过 `inspect` 和 `render`，直接对图片文件运行 `axis-bands`、`crop`、`tiles` 即可。

---

## 4. 脱离仓库时的通用 Python 降级做法

若当前环境没有 `scripts/preprocess.py`，可用几行标准 Python 替代（依赖 `pypdfium2` 或 `pdf2image` + `Pillow` + `opencv-python`）：

1. **避免 PIL 大图报警**：先设 `Image.MAX_IMAGE_PIXELS = None`。
2. **手机照去影增强（核心 6 行）**：
   ```python
   lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
   l, a, b = cv2.split(lab)
   bg = cv2.GaussianBlur(l, (101, 101), 0)
   l_norm = np.clip(l.astype(np.float32) / np.maximum(bg, 1.0) * 242.0, 0, 255).astype(np.uint8)
   enhanced = cv2.cvtColor(cv2.merge([l_norm, a, b]), cv2.COLOR_LAB2RGB)
   ```
3. **局部微距读字原则**：任何宽度超过 `3000px` 的图纸，每次送给视觉模型阅读的裁切片长边控制在 `1800~2600px`，确保单个汉字/数字高度至少 `18~24px`；遇密集双排梁筋或模糊角标，必须再做 1:1 无缩放二次裁剪复核。

---

## 5. 反投影叠图自检（Catch-All 漏项防线）

在正式批量出图前，将 IR 中已录入的**柱/构造柱、承重墙、主次梁或桩承台**轮廓以高对比色（如亮绿色半透明框）反投影回原始底图进行视觉复核：

- **平整扫描件**：取图面最外侧 4 条主轴交点作为基准锚点，建立线性坐标映射 `(x_mm, y_mm) -> (u_px, v_px)`。
- **手机实拍 / 轻微倾斜拍照图**：在图面四角选取 4 个实心柱中心或明确轴交点，使用 `cv2.findHomography(pts_cad_mm, pts_img_px)` 计算 **3×3 单应性透视矩阵**，再将全部 IR 构件顶点通过 `cv2.perspectiveTransform` 投影回原图。
- **重点核查**：
  1. 是否遗漏非主轴交点处的构造柱（窗间墙垛、过梁支座、梯间/电梯分隔墙）或次梁；
  2. 承重墙厚度与偏心方向（外挑/内挑）是否与原图黑实线完全吻合；
  3. 框架柱偏心尺寸与截面变化是否与原图实心柱块逐一重合；
  4. 是否有误判尺寸线/家具线/隔墙线造成的多余构件。
