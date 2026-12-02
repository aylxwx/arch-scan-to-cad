#!/usr/bin/env python3
"""
P1.5 Self-contained HTML + Markdown Engineering Audit Report Generator.

Generates:
1. Original design summary & material faithfulness table
2. Historical vs current mandatory code comparison (A/B/C retrofit class aware)
3. Arch-vs-Struct conflict audit with embedded side-by-side Base64 original crops
   and interactive designer decision checkboxes ("以建为准 / 以结为准 / 现场实测核实")
4. Low-confidence review items & missing-sheet audit summary
"""

from __future__ import annotations

import argparse
import base64
import html
import json
from pathlib import Path


def img_to_data_uri(path_str: str | None, base_dir: Path) -> str:
    if not path_str:
        return ""
    p = Path(path_str)
    if not p.is_absolute():
        p = base_dir / p
    if not p.exists():
        return ""
    mime = "image/png" if p.suffix.lower() == ".png" else "image/jpeg"
    b64 = base64.b64encode(p.read_bytes()).decode("ascii")
    return f"data:{mime};base64,{b64}"


def risk_badge(risk: str) -> tuple[str, str]:
    r = (risk or "medium").lower()
    if r == "high":
        return ("高风险", "#dc2626")
    if r == "low":
        return ("低风险", "#2563eb")
    return ("中风险", "#d97706")


def render_markdown(ir: dict) -> str:
    meta = ir["project_meta"]
    mat = ir["materials"]
    lines = [
        f"# {meta['project_name']} — 原设计梳理、规范演进与建结差异比对报告",
        "",
        f"> **鉴定对标分类**：{meta.get('proposed_retrofit_class', 'C')} 类建筑（{meta.get('retrofit_basis_note', '按现行全文强制性通用规范严格对标')}）",
        f"> **原设计信息**：{meta.get('design_institute', '')} · {meta.get('design_date', '')} · 工程号 `{meta.get('project_code', '')}`",
        "",
        "## 一、原设计结构概况与材料保真汇总",
        f"- **建筑规模**：{meta.get('stories_above_ground')} 层，建筑面积 `{meta.get('building_area_m2')} m²`，总高度 `{meta.get('building_height_m')} m`",
        f"- **结构体系**：{meta.get('structural_system_cn', meta.get('structural_system'))}",
        f"- **抗震参数**：基本设防烈度 `{meta['seismic']['intensity']} 度 ({meta['seismic']['pga_g']}g, 第{meta['seismic']['seismic_group']}组)`，设防类别 `{meta['seismic']['importance_class_cn']}`（按 `{meta['seismic']['seismic_measures_intensity']} 度` 采取抗震措施），`{meta['seismic']['site_class']}` 类场地，框架抗震等级 `{meta['seismic']['frame_seismic_grade']} 级`",
        "",
        "### 原设计材料（严禁擅自按新牌号升级）",
        "| 类别 | 部位 | 原设计标注 | 现行等效/警示说明 |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for c in mat.get("concrete", []):
        lines.append(f"| 混凝土 | {c['scope']} | `{c['original_grade']}` | 等效 `{c['equiv_current']}` {c.get('notes','')} |")
    for r in mat.get("rebar", []):
        lines.append(f"| 钢筋 | 符号 `{r['symbol_in_orig']}` (`{r['tssd_code']}`) | **`{r['original_grade']}`** ($f_y={r['fy_mpa']}$ MPa) | {'已废止/淘汰，严禁误按新牌号复核' if r.get('deprecated') else '现行可用'} |")
    for m in mat.get("masonry", []):
        lines.append(f"| 砌体 | {m['scope']} | `{m['brick']}` + `{m['mortar']}` ({m['thickness_mm']}mm) | 保留原设计，加固前须现场检测实测强度 |")

    rcls = meta.get("proposed_retrofit_class", "C")
    cls_desc = meta.get("retrofit_class_short", f"{rcls}类 / {'40年 · GB 50023 B类鉴定' if rcls == 'B' else ('30年 · GB 50023 A类鉴定' if rcls == 'A' else '50年 · 现行全文强制通用规范')}")
    orig_yr = meta.get("design_code_era", meta.get("design_date", "原设计"))
    lines += [
        "",
        f"## 二、新旧规范演进对比（按 {cls_desc}）",
        f"| 核查项 | 原设计取值（{orig_yr}） | 现行鉴定与规范要求（{cls_desc}） | 风险等级 | 加固改造重点提示 |",
        "| :--- | :--- | :--- | :---: | :--- |",
    ]
    for item in ir.get("code_comparisons", []):
        lbl, _ = risk_badge(item.get("risk", "medium"))
        lines.append(f"| **{item['topic']}** | {item['original']} | {item['current']} | {lbl} | {item['advice']} |")

    lines += [
        "",
        "## 三、全楼建筑 vs 结构及图面自身矛盾比对清单",
    ]
    for d in ir.get("arch_struct_diffs", []):
        lbl, _ = risk_badge(d.get("risk", "medium"))
        lines += [
            f"### [{d['code']}] {d['summary']}（{lbl} · {d['location_grid']}）",
            f"- **差异类别**：{d['category']}",
            f"- **建筑图表现**：{d.get('arch_detail', '')}",
            f"- **结构图表现**：{d.get('struct_detail', '')}",
            f"- **工程建议**：{d.get('recommendation', '')}",
            "- **设计师裁决**：`[ ] 以建为准`  `[ ] 以结为准`  `[ ] 现场实测核实`",
            "",
        ]

    lines += [
        "## 四、图面存疑与校核层（`CHECK_REVIEW`）清单",
    ]
    for r in ir.get("review_items", []):
        lines.append(f"- **[{r['code']}]** ({r.get('location_grid', '')}) {r['issue']} — 处理状态：{r.get('resolved_value') or '待核实（已入 CHECK_REVIEW 云线层）'}")

    if ir.get("missing_sheet_refs"):
        lines += [
            "",
            "## 五、跨页缺图索引审计总表（零编造显性化）",
            "| 缺失图号 | 索引来源页 | 涉及构件/内容 | 对转绘与鉴定复核的影响 |",
            "| :--- | :--- | :--- | :--- |",
        ]
        for mref in ir["missing_sheet_refs"]:
            lines.append(
                f"| **`{mref.get('expected_sheet','')}`** | {mref.get('found_on','')} | `{mref.get('ref_label','')}` | {mref.get('impact','')} |"
            )
    return "\n".join(lines) + "\n"


def render_html(ir: dict, base_dir: Path) -> str:
    meta = ir["project_meta"]
    mat = ir["materials"]
    esc = html.escape

    mat_rows = []
    for c in mat.get("concrete", []):
        mat_rows.append(f"<tr><td>混凝土</td><td>{esc(c['scope'])}</td><td><code>{esc(c['original_grade'])}</code></td><td>等效 <code>{esc(c['equiv_current'])}</code> {esc(c.get('notes',''))}</td></tr>")
    for r in mat.get("rebar", []):
        warn = '<span class="pill pill-red">已废止/淘汰 · 严禁误作新牌号</span>' if r.get("deprecated") else '<span class="pill pill-blue">现行可用</span>'
        mat_rows.append(f"<tr><td>钢筋</td><td>原图 {esc(r['symbol_in_orig'])} / TSSD <code>{esc(r['tssd_code'])}</code></td><td><strong>{esc(r['original_grade'])}</strong> (fy={r['fy_mpa']} MPa)</td><td>{warn}</td></tr>")
    for m in mat.get("masonry", []):
        mat_rows.append(f"<tr><td>砌体</td><td>{esc(m['scope'])}</td><td>{esc(m['brick'])} / {esc(m['mortar'])} ({m['thickness_mm']}mm)</td><td>加固复核以现场实测推定强度为准</td></tr>")

    code_rows = []
    for item in ir.get("code_comparisons", []):
        lbl, col = risk_badge(item.get("risk", "medium"))
        code_rows.append(
            f"<tr><td><strong>{esc(item['topic'])}</strong></td><td>{esc(item['original'])}</td>"
            f"<td>{esc(item['current'])}</td><td><span class='pill' style='background:{col}'>{lbl}</span></td>"
            f"<td>{esc(item['advice'])}</td></tr>"
        )

    diff_cards = []
    for d in ir.get("arch_struct_diffs", []):
        lbl, col = risk_badge(d.get("risk", "medium"))
        a_uri = img_to_data_uri(d.get("arch_crop"), base_dir)
        s_uri = img_to_data_uri(d.get("struct_crop"), base_dir)
        imgs_html = ""
        if a_uri or s_uri:
            imgs_html = "<div class='img-pair'>"
            if a_uri:
                a_cap = esc(d.get("arch_caption", "比对原图 A（建筑/原图左侧）"))
                imgs_html += f"<figure><figcaption>{a_cap}</figcaption><img src='{a_uri}' alt='arch'/></figure>"
            if s_uri:
                s_cap = esc(d.get("struct_caption", "比对原图 B（结构/原图右侧）"))
                imgs_html += f"<figure><figcaption>{s_cap}</figcaption><img src='{s_uri}' alt='struct'/></figure>"
            imgs_html += "</div>"
        diff_cards.append(f"""
        <div class="diff-card" style="border-left: 5px solid {col};">
          <div class="diff-header">
            <span class="pill" style="background:{col}">{lbl}</span>
            <strong>[{esc(d['code'])}] {esc(d['summary'])}</strong>
            <span class="loc">定位：{esc(d['location_grid'])}</span>
          </div>
          <div class="diff-body">
            <p><strong>建筑图：</strong>{esc(d.get('arch_detail',''))}</p>
            <p><strong>结构图：</strong>{esc(d.get('struct_detail',''))}</p>
            <p><strong>建议措施：</strong>{esc(d.get('recommendation',''))}</p>
            {imgs_html}
            <div class="decision-bar">
              <span>设计师裁决：</span>
              <label><input type="radio" name="{esc(d['code'])}" value="arch"> 以建为准</label>
              <label><input type="radio" name="{esc(d['code'])}" value="struct"> 以结为准</label>
              <label><input type="radio" name="{esc(d['code'])}" value="field" checked> 现场实测核实</label>
            </div>
          </div>
        </div>""")

    rev_items = "".join(
        f"<li><strong>[{esc(r['code'])}]</strong> ({esc(r.get('location_grid',''))}) {esc(r['issue'])} — <em>{esc(r.get('resolved_value') or '已标入 CHECK_REVIEW 云线层')}</em></li>"
        for r in ir.get("review_items", [])
    )

    missing_sec_html = ""
    if ir.get("missing_sheet_refs"):
        m_rows = "".join(
            f"<tr><td><strong><code>{esc(m.get('expected_sheet',''))}</code></strong></td>"
            f"<td>{esc(m.get('found_on',''))}</td>"
            f"<td><code>{esc(m.get('ref_label',''))}</code></td>"
            f"<td>{esc(m.get('impact',''))}</td></tr>"
            for m in ir["missing_sheet_refs"]
        )
        missing_sec_html = f"""
  <section>
    <h2>五、跨页缺图索引审计总表（零编造红线显性化）</h2>
    <p style="color:#991b1b;font-size:13.5px;margin-top:0;">下列原图索引指向档案中缺失的图纸页：CAD 施工图严格遵守「零编造」原则，仅保留经实测闭合的几何定位并在图面显性标示 <code>[待补:缺结施XX]</code> 与 <code>CHECK_REVIEW</code> 红云线，严禁凭空假定配筋。</p>
    <table>
      <thead><tr><th style="width:16%">缺失图号</th><th style="width:18%">索引来源页</th><th style="width:24%">涉及构件 / 索引号</th><th>对转绘与加固复核的影响</th></tr></thead>
      <tbody>{m_rows}</tbody>
    </table>
  </section>"""

    has_legacy_conc = any(("#" in str(c.get("original_grade", "")) or "号" in str(c.get("original_grade", ""))) for c in mat.get("concrete", []))
    legacy_note_html = (
        '<div style="background:#fffbeb;border:1px solid #fcd34d;color:#92400e;padding:12px 16px;border-radius:8px;margin-top:12px;font-size:13.5px;">'
        '<strong>【1989 年前旧标号换算硬警示】</strong>本工程采用 74 规范旧标号（如 <code>200号</code>/<code>300号</code> 砼、<code>75号</code> 砖、<code>50号/25号</code> 砂浆）：按现行换算关系 <code>200# ≈ C18</code>（严禁误作 C20）、<code>300# ≈ C28</code>（严禁误作 C30）；荷载与桩基旧单位 <code>75吨/根 ≈ 735kN</code>、<code>700kg/m² ≈ 6.86kN/m²</code>。'
        '</div>'
        if has_legacy_conc
        else ""
    )

    rcls = meta.get("proposed_retrofit_class", "C")
    cls_desc = meta.get("retrofit_class_short", f"{rcls} 类（{'40年 · GB 50023 B类抗震鉴定' if rcls == 'B' else ('30年 · GB 50023 A类抗震鉴定' if rcls == 'A' else '50年 · 现行全文强制通用规范')}）")
    orig_yr = meta.get("design_code_era", meta.get("design_date", "原设计"))
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>{esc(meta['project_name'])} — 结构读图、规范演进与建结比对报告</title>
<style>
  :root {{ --bg:#f8fafc; --card:#ffffff; --ink:#0f172a; --muted:#475569; --border:#e2e8f0; --accent:#1e3a8a; }}
  body {{ font-family:"Microsoft YaHei","PingFang SC",sans-serif; background:var(--bg); color:var(--ink); margin:0; padding:28px; line-height:1.65; }}
  .container {{ max-width:1280px; margin:0 auto; }}
  header {{ background:linear-gradient(135deg,#0f172a,#1e3a8a); color:#fff; padding:28px 32px; border-radius:12px; margin-bottom:24px; }}
  header h1 {{ margin:0 0 8px 0; font-size:24px; }}
  .meta-strip {{ display:flex; flex-wrap:wrap; gap:18px; font-size:13px; opacity:0.92; }}
  .banner {{ background:#fef2f2; border:1px solid #fecaca; color:#991b1b; padding:14px 18px; border-radius:8px; margin-bottom:22px; font-size:14px; }}
  section {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:22px 26px; margin-bottom:22px; box-shadow:0 1px 3px rgba(0,0,0,.04); }}
  h2 {{ margin-top:0; color:var(--accent); border-bottom:2px solid #e2e8f0; padding-bottom:8px; font-size:18px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13.5px; margin-top:10px; }}
  th, td {{ border:1px solid var(--border); padding:9px 11px; text-align:left; vertical-align:top; }}
  th {{ background:#f1f5f9; font-weight:600; }}
  code {{ background:#f1f5f9; padding:2px 5px; border-radius:4px; font-family:Consolas,monospace; font-size:12.5px; }}
  .pill {{ display:inline-block; padding:2px 9px; border-radius:999px; color:#fff; font-size:12px; font-weight:600; }}
  .pill-red {{ background:#dc2626; }} .pill-blue {{ background:#2563eb; }}
  .diff-card {{ border:1px solid var(--border); border-radius:8px; margin:16px 0; overflow:hidden; background:#fff; }}
  .diff-header {{ background:#f8fafc; padding:12px 16px; display:flex; align-items:center; gap:12px; flex-wrap:wrap; border-bottom:1px solid var(--border); }}
  .diff-header .loc {{ margin-left:auto; color:var(--muted); font-size:13px; }}
  .diff-body {{ padding:14px 18px; font-size:14px; }}
  .diff-body p {{ margin:6px 0; }}
  .img-pair {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; margin:14px 0; }}
  .img-pair figure {{ margin:0; border:1px solid var(--border); border-radius:6px; overflow:hidden; background:#0f172a; }}
  .img-pair figcaption {{ background:#1e293b; color:#e2e8f0; font-size:12px; padding:6px 10px; }}
  .img-pair img {{ width:100%; display:block; max-height:420px; object-fit:contain; background:#fff; }}
  .decision-bar {{ margin-top:12px; padding:10px 14px; background:#f8fafc; border-radius:6px; display:flex; gap:18px; align-items:center; font-size:13.5px; }}
  .decision-bar label {{ cursor:pointer; }}
  @media print {{ body {{ padding:0; background:#fff; }} section {{ box-shadow:none; break-inside:avoid; }} }}
</style>
</head>
<body>
<div class="container">
  <header>
    <h1>{esc(meta['project_name'])} — 原设计梳理、规范演进与建结差异比对报告</h1>
    <div class="meta-strip">
      <span>原设计单位：{esc(meta.get('design_institute',''))}</span>
      <span>原设计日期：{esc(meta.get('design_date',''))}</span>
      <span>工程号：{esc(meta.get('project_code',''))}</span>
      <span>建筑面积：{meta.get('building_area_m2')} m² / {meta.get('stories_above_ground')} 层 / 高 {meta.get('building_height_m')} m</span>
      <span>对标鉴定基准：<strong>{esc(cls_desc)}</strong></span>
    </div>
  </header>

  <div class="banner">
    <strong>【工程保真与安全警示】</strong>本报告及配套 CAD 图纸严格忠实于原设计材料与配筋：原图采用已废止/淘汰的历史牌号（如 <code>HPB235</code> / <code>HRB335</code> / <code>冷拔低碳钢丝</code> 等），严禁误按现行 <code>HPB300</code>/<code>HRB400</code> 复核承载力；结构加固计算必须结合现场检测推定强度。
  </div>

  <section>
    <h2>一、原设计概况与材料保真汇总</h2>
    <p><strong>结构体系：</strong>{esc(meta.get('structural_system_cn',''))}；<strong>抗震设计：</strong>{meta['seismic']['intensity']} 度（{meta['seismic']['pga_g']}g，第 {meta['seismic']['seismic_group']} 组），{esc(meta['seismic']['importance_class_cn'])}，按 {meta['seismic']['seismic_measures_intensity']} 度采取抗震措施，{esc(meta['seismic']['site_class'])} 类场地，框架抗震等级 {meta['seismic']['frame_seismic_grade']} 级。</p>
    <table>
      <thead><tr><th>材料类别</th><th>适用部位 / 符号</th><th>原设计标注</th><th>等效换算与安全提示</th></tr></thead>
      <tbody>{"".join(mat_rows)}</tbody>
    </table>
    {legacy_note_html}
  </section>

  <section>
    <h2>二、新旧规范演进对比（按 {esc(cls_desc)} 对标）</h2>
    <table>
      <thead><tr><th style="width:15%">核查项</th><th style="width:22%">原设计取值（{esc(orig_yr)}）</th><th style="width:25%">现行要求（{esc(cls_desc)}）</th><th style="width:9%">风险</th><th>加固改造重点建议</th></tr></thead>
      <tbody>{"".join(code_rows)}</tbody>
    </table>
  </section>

  <section>
    <h2>三、全楼建筑 vs 结构及图面自身矛盾清单（含并排原图证据截图）</h2>
    {"".join(diff_cards)}
  </section>

  <section>
    <h2>四、图面存疑项与 CAD 校核层（<code>CHECK_REVIEW</code>）说明</h2>
    <ul>{rev_items}</ul>
  </section>
  {missing_sec_html}
</div>
</body>
</html>"""


def main() -> None:
    parser = argparse.ArgumentParser(description="Render P1.5 Markdown & self-contained HTML report from IR JSON")
    parser.add_argument("ir_json")
    parser.add_argument("--out-html", required=True)
    parser.add_argument("--out-md", required=True)
    args = parser.parse_args()

    ir_path = Path(args.ir_json)
    ir = json.loads(ir_path.read_text(encoding="utf-8"))
    base_dir = ir_path.parent

    md_text = render_markdown(ir)
    Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_md).write_text(md_text, encoding="utf-8")
    print(f"[report-md] -> {args.out_md}")

    html_text = render_html(ir, base_dir)
    Path(args.out_html).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_html).write_text(html_text, encoding="utf-8")
    print(f"[report-html] -> {args.out_html}")


if __name__ == "__main__":
    main()
