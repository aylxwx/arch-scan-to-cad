#!/usr/bin/env python3
"""
cad_workflow.py — 两阶段硬门禁确定性状态机与极简 CSV/分片组装总控（专治弱 Agent / 国产模型）

设计理念（ADR-021 一核双档）：
1. 把「流程控制、防偷懒完整性检查、分片考勤、格式容错、双硬锁」全部下沉到确定性 Python 代码，
   彻底取代仅靠 Prompt 文本提醒的软约束。
2. 物理拆分为两大阶段：
   - Phase I（原图完全理解与全量盘点）：
     硬锁 A（开工对齐 `01_alignment.json`）-> 省流切片考勤 -> 轴网 0mm 闭合 ->
     逐切片增量落盘（支持极简扁平 CSV 或 JSON，自动归一化 + 即时拦截省略词/裸 Φ）->
     叠图自检 -> 确定性汇总生成《原图完全理解与构件清点确认书》（`02_understanding_dossier.md`）->
     硬锁 B（用户审阅签核 `confirm-understanding`）。
   - Phase II（22G101 平法拼装与出图审计）：
     仅当硬锁 A/B 全部解锁、非空切片 100% 考勤完成且阻塞疑点清零后，`assemble` 才合并输出
     标准 `ir.json` 并强制通过 `validate_ir.py --strict-completeness`。
3. 零损高能直通档（Antigravity + Gemini/Neon）：提供 `build-dossier --from-ir <ir.json>`
   一键从整份 IR 直接生成同等规范的理解确认书，零额外微操作负担。
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core.ir_normalizer import (
    normalize_beam,
    normalize_column,
    normalize_ir,
    normalize_slab,
    parse_stirrup_string,
    scan_lazy_placeholders,
)
from core.material_parser import RAW_UNICODE_REBAR_RE
import validate_ir as val_mod


EXIT_LOCK_ALIGNMENT = 10
EXIT_LOCK_UNDERSTANDING = 11
EXIT_LOCK_UNREAD_TILES = 12
EXIT_LOCK_BLOCKING_DOUBTS = 13
EXIT_VALIDATION_FAILED = 2


CSV_TEMPLATES: dict[str, str] = {
    "columns": (
        "id,kind,x,y,dx_mm,dy_mm,shape,b_mm,h_mm,diameter_mm,rebar_all,stirrup,doubt\n"
        "KZ1,frame_column,1,A,0,0,rect,500,500,,8HRB400-20,HPB235-8@100/200(2),"
    ),
    "walls": (
        "id,kind,x0,y0,x1,y1,thickness_mm,offset_mm,openings_spec,doubt\n"
        "Q1,shear_wall,1,A,1,B,250,0,door:1200@3000:h2100,"
    ),
    "beams": (
        "id,kind,orient,axis,from,to,offset_mm,b_mm,h_mm,stirrup,top_cont,bot_cont,side_rebar,spans_spec,doubt\n"
        'KL1,rc_frame_beam,h,A,1,3,0,300,600,HPB235-8@100/200(2),2HRB400-20,3HRB400-20,,"1-2:L=4HRB400-20|M=4HRB400-20|R=5HRB400-22 3/2",'
    ),
    "slabs": (
        "id,kind,x0,x1,y0,y1,h_mm,elev_off_m,bot_x,bot_y,top_x,top_y,free_edges,neg_bars,doubt\n"
        'B1,cast_in_place,1,2,A,B,120,0,HPB235-8@150,HPB235-8@150,,,,"left:ext:HPB235-10@150:650;right:int:HRB335-10@150:1100/1100",'
    ),
}

ALIGNMENT_PROMPT_TEMPLATE = """【开工前强制对齐（请回复选项编号，未确认前绝不盲目出图）】
1. **转换部位（选 1 项）**：
   - (1) 全楼（含基础） [推荐]
   - (2) 仅上部结构（不含基础）
   - (3) 指定楼层或标高范围（请注明如：2~4层 或 5.95~17.45m）
2. **转换内容（可多选，默认选梁、板）**：
   - 基础 / 柱 / 梁（默认） / 板（默认） / 大样
3. **文字大小模式（选 1 项）**：
   - (1) 自适应字号防重叠 [推荐]
   - (2) 固定纸面字高（请注明 mm，如 2.5mm）
4. **楼板配筋表达（若勾选“板”，选 1 项）**：
   - (1) 完整绘图（逐格拆分、四向负筋与底筋完整表达，便于加固/建模）[推荐]
   - (2) 简化表示（按柱网典型表达）
5. **鉴定规范对标类别（若需审计报告）**：
   - A类(30年) / B类(40年) / C类(50年·现行强条) / 仅现状转绘"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _session_path(work_dir: Path) -> Path:
    return work_dir / "00_session.json"


def _load_session(work_dir: Path) -> dict[str, Any]:
    sp = _session_path(work_dir)
    if not sp.is_file():
        raise FileNotFoundError(f"会话文件不存在，请先运行 cad_workflow.py init --work-dir {work_dir}")
    return json.loads(sp.read_text(encoding="utf-8"))


def _save_session(work_dir: Path, sess: dict[str, Any]) -> None:
    sess["updated_at"] = _now_iso()
    work_dir.mkdir(parents=True, exist_ok=True)
    _session_path(work_dir).write_text(json.dumps(sess, ensure_ascii=False, indent=2), encoding="utf-8")


def _load_doubts(work_dir: Path) -> list[dict[str, Any]]:
    dp = work_dir / "doubts.json"
    if not dp.is_file():
        return []
    return json.loads(dp.read_text(encoding="utf-8"))


def _save_doubts(work_dir: Path, doubts: list[dict[str, Any]]) -> None:
    (work_dir / "doubts.json").write_text(json.dumps(doubts, ensure_ascii=False, indent=2), encoding="utf-8")


def _parse_float_opt(val: str | None, default: float = 0.0) -> float:
    s = str(val or "").strip()
    return float(s) if s else default


def _parse_spans_spec(spec: str) -> list[dict[str, Any]]:
    """Parse compact span notation: '1-2:L=4HRB400-20|M=4HRB400-20|R=5HRB400-22 3/2;2-3:...'"""
    spans: list[dict[str, Any]] = []
    for part in str(spec or "").split(";"):
        part = part.strip()
        if not part or ":" not in part:
            continue
        rng, body = part.split(":", 1)
        if "-" not in rng:
            continue
        fa, ta = [x.strip() for x in rng.split("-", 1)]
        sp: dict[str, Any] = {"from_axis": fa, "to_axis": ta}
        for tok in body.split("|"):
            tok = tok.strip()
            if "=" not in tok:
                continue
            k, v = [x.strip() for x in tok.split("=", 1)]
            ku = k.upper()
            if ku in ("L", "LT", "LEFT", "LEFT_TOP"):
                sp["left_support_top"] = v
            elif ku in ("R", "RT", "RIGHT", "RIGHT_TOP"):
                sp["right_support_top"] = v
            elif ku in ("M", "B", "MB", "MID", "BOTTOM", "MID_BOTTOM"):
                sp["mid_bottom"] = v
            elif ku in ("MT", "MID_TOP"):
                sp["mid_top"] = v
            elif ku in ("C", "CANT", "CANTILEVER"):
                sp["cantilever_top"] = v
            elif ku in ("SEC", "SECTION"):
                sp["section_override"] = v
        spans.append(sp)
    return spans


def _parse_neg_bars_spec(spec: str) -> list[dict[str, Any]]:
    """Parse compact slab negative bars: 'left:ext:HPB235-10@150:650;right:int:HRB335-10@150:1100/1100'."""
    out: list[dict[str, Any]] = []
    for part in str(spec or "").split(";"):
        part = part.strip()
        if not part:
            continue
        cols = [x.strip() for x in part.split(":")]
        if len(cols) < 3:
            continue
        edge = cols[0].lower()
        stype_raw = cols[1].lower()
        stype = "exterior" if stype_raw in ("ext", "exterior", "edge", "outer") else "interior"
        rb_spec = cols[2]
        nb: dict[str, Any] = {"edge": edge, "support_type": stype, "spec": rb_spec}
        if len(cols) >= 4 and cols[3]:
            lens = cols[3]
            if "/" in lens:
                l_s, r_s = [x.strip() for x in lens.split("/", 1)]
                nb["left_mm"] = float(l_s)
                nb["right_mm"] = float(r_s)
            else:
                nb["len_mm"] = float(lens)
        if len(cols) >= 5 and cols[4]:
            nb["orig_tag"] = cols[4]
        out.append(nb)
    return out


def _parse_openings_spec(spec: str) -> list[dict[str, Any]]:
    """Parse compact wall openings: 'door:1200@3000:h2100;window:1500@1800:h1500:s900'."""
    out: list[dict[str, Any]] = []
    for part in str(spec or "").split(";"):
        part = part.strip()
        if not part:
            continue
        toks = [x.strip() for x in part.split(":")]
        if len(toks) < 2 or "@" not in toks[1]:
            continue
        kind = toks[0].lower()
        w_s, off_s = toks[1].split("@", 1)
        op: dict[str, Any] = {"kind": kind, "width_mm": float(w_s), "offset_mm": float(off_s)}
        for extra in toks[2:]:
            el = extra.lower()
            if el.startswith("h"):
                op["height_mm"] = float(el[1:])
            elif el.startswith("s"):
                op["sill_height_mm"] = float(el[1:])
        out.append(op)
    return out


def parse_csv_shard(category: str, csv_text: str, tile_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Convert flat CSV rows into canonical IR items + auto-captured doubts."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    items: list[dict[str, Any]] = []
    doubts: list[dict[str, Any]] = []

    for r_idx, row in enumerate(reader, 1):
        # Skip empty lines or comment lines
        first_val = next((str(v or "").strip() for v in row.values() if v), "")
        if not first_val or first_val.startswith("#"):
            continue
        clean = {str(k).strip(): str(v or "").strip() for k, v in row.items() if k is not None}
        doubt_txt = clean.get("doubt", "")
        item_id = clean.get("id") or f"{category[:3].upper()}_{tile_id}_{r_idx}"

        if doubt_txt:
            doubts.append({
                "location": f"{item_id} ({tile_id})",
                "issue": doubt_txt,
                "source_tile": tile_id,
                "blocking": True,
            })

        if category == "columns":
            shape = (clean.get("shape") or "rect").lower()
            sec: dict[str, Any] = (
                {"shape": "circle", "diameter_mm": _parse_float_opt(clean.get("diameter_mm") or clean.get("b_mm"), 500.0)}
                if shape in ("circle", "round", "circular")
                else {"b_mm": _parse_float_opt(clean.get("b_mm"), 400.0), "h_mm": _parse_float_opt(clean.get("h_mm"), 400.0)}
            )
            obj: dict[str, Any] = {
                "id": item_id,
                "kind": clean.get("kind") or "frame_column",
                "grid_pos": {
                    "x": clean["x"],
                    "y": clean["y"],
                    "dx_mm": _parse_float_opt(clean.get("dx_mm"), 0.0),
                    "dy_mm": _parse_float_opt(clean.get("dy_mm"), 0.0),
                },
                "section": sec,
                "source_tile": tile_id,
            }
            if clean.get("rebar_all"):
                obj["rebar_all"] = clean["rebar_all"]
            if clean.get("stirrup"):
                obj["stirrup"] = parse_stirrup_string(clean["stirrup"]) or clean["stirrup"]
            items.append(obj)

        elif category == "walls":
            obj = {
                "id": item_id,
                "kind": clean.get("kind") or "shear_wall",
                "start_grid": {"x": clean["x0"], "y": clean["y0"]},
                "end_grid": {"x": clean["x1"], "y": clean["y1"]},
                "thickness_mm": _parse_float_opt(clean.get("thickness_mm"), 240.0),
                "offset_mm": _parse_float_opt(clean.get("offset_mm"), 0.0),
                "source_tile": tile_id,
            }
            if clean.get("openings_spec"):
                obj["openings"] = _parse_openings_spec(clean["openings_spec"])
            items.append(obj)

        elif category == "beams":
            orient_raw = (clean.get("orient") or "h").lower()
            orient = "vertical" if orient_raw in ("v", "vert", "vertical", "y") else "horizontal"
            cent: dict[str, Any] = {
                "b_mm": _parse_float_opt(clean.get("b_mm"), 250.0),
                "h_mm": _parse_float_opt(clean.get("h_mm"), 500.0),
            }
            if clean.get("stirrup"):
                cent["stirrup"] = parse_stirrup_string(clean["stirrup"]) or clean["stirrup"]
            if clean.get("top_cont"):
                cent["top_continuous"] = clean["top_cont"]
            if clean.get("bot_cont"):
                cent["bottom_continuous"] = clean["bot_cont"]
            if clean.get("side_rebar"):
                cent["side_rebar"] = clean["side_rebar"]
            obj = {
                "id": item_id,
                "kind": clean.get("kind") or "rc_frame_beam",
                "axis_line": {
                    "type": orient,
                    "axis": clean["axis"],
                    "from": clean["from"],
                    "to": clean["to"],
                    "offset_mm": _parse_float_opt(clean.get("offset_mm"), 0.0),
                },
                "centralized": cent,
                "source_tile": tile_id,
            }
            if clean.get("spans_spec"):
                obj["spans"] = _parse_spans_spec(clean["spans_spec"])
            items.append(obj)

        elif category == "slabs":
            obj = {
                "id": item_id,
                "kind": clean.get("kind") or "cast_in_place",
                "boundary_grids": {"x": [clean["x0"], clean["x1"]], "y": [clean["y0"], clean["y1"]]},
                "source_tile": tile_id,
            }
            if clean.get("h_mm"):
                obj["thickness_mm"] = float(clean["h_mm"])
            if clean.get("elev_off_m") and abs(float(clean["elev_off_m"])) > 1e-4:
                obj["elevation_offset_m"] = float(clean["elev_off_m"])
            if clean.get("bot_x"):
                obj["bottom_x"] = clean["bot_x"]
            if clean.get("bot_y"):
                obj["bottom_y"] = clean["bot_y"]
            if clean.get("top_x"):
                obj["top_x"] = clean["top_x"]
            if clean.get("top_y"):
                obj["top_y"] = clean["top_y"]
            if clean.get("free_edges"):
                obj["free_edges"] = [x.strip() for x in re.split(r"[;|/]", clean["free_edges"]) if x.strip()]
            if clean.get("neg_bars"):
                obj["negative_bars"] = _parse_neg_bars_spec(clean["neg_bars"])
            items.append(obj)
        else:
            raise ValueError(f"CSV 分片暂不支持类别 '{category}'，请使用 JSON 分片。")

    return items, doubts


def _dedup_items(items: list[dict[str, Any]], category: str) -> list[dict[str, Any]]:
    """Deterministic deduplication across overlapping tiles (keeps richer record on duplicate key)."""
    by_key: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for i, it in enumerate(items):
        if category == "columns":
            gp = it.get("grid_pos") or {}
            key = f"col::{it.get('id','')}::{gp.get('x','')}::{gp.get('y','')}::{gp.get('dx_mm',0)}::{gp.get('dy_mm',0)}"
        elif category == "walls":
            sg, eg = it.get("start_grid") or {}, it.get("end_grid") or {}
            pts = sorted([(str(sg.get("x", "")), str(sg.get("y", ""))), (str(eg.get("x", "")), str(eg.get("y", "")))])
            key = f"wall::{pts[0]}::{pts[1]}::{it.get('offset_mm', 0)}"
        elif category == "beams":
            al = it.get("axis_line") or {}
            if al:
                ep = sorted([str(al.get("from", "")), str(al.get("to", ""))])
                key = f"beam::{it.get('id','')}::{al.get('type','')}::{al.get('axis','')}::{ep[0]}::{ep[1]}::{al.get('offset_mm',0)}"
            else:
                key = f"beam::{it.get('id','')}::{i}"
        elif category == "slabs":
            bg = it.get("boundary_grids") or {}
            gx = sorted([str(x) for x in (bg.get("x") or [])])
            gy = sorted([str(y) for y in (bg.get("y") or [])])
            key = f"slab::{gx}::{gy}::{bg.get('dx0_mm',0)}::{bg.get('dy0_mm',0)}::{it.get('kind','')}"
        else:
            key = f"{category}::{it.get('id', it.get('detail_id', i))}::{i}"

        if key not in by_key:
            by_key[key] = it
            order.append(key)
        else:
            # Prefer record with more populated fields / longer JSON representation
            if len(json.dumps(it, ensure_ascii=False)) > len(json.dumps(by_key[key], ensure_ascii=False)):
                by_key[key] = it
    return [by_key[k] for k in order]


def build_ir_from_workspace(work_dir: Path) -> tuple[dict[str, Any], list[str]]:
    """Assemble normalized IR dict from sharded workspace files (without checking locks)."""
    meta_p = work_dir / "02_meta_and_stories.json"
    meta_blob = json.loads(meta_p.read_text(encoding="utf-8")) if meta_p.is_file() else {}
    align_p = work_dir / "01_alignment.json"
    align = json.loads(align_p.read_text(encoding="utf-8")) if align_p.is_file() else {}

    ir: dict[str, Any] = {
        "project_meta": dict(meta_blob.get("project_meta") or {"project_name": "未命名工程"}),
        "materials": dict(meta_blob.get("materials") or {}),
        "floors": [],
    }
    if align.get("text_mode"):
        ir["project_meta"].setdefault("text_size_mode", align["text_mode"])
    if align.get("text_height_mm"):
        ir["project_meta"].setdefault("fixed_text_height_mm", align["text_height_mm"])
    if align.get("retrofit_class"):
        ir["project_meta"].setdefault("proposed_retrofit_class", align["retrofit_class"])

    for opt_key in ("story_table", "missing_sheet_refs", "code_comparisons", "arch_struct_diffs", "review_items"):
        if meta_blob.get(opt_key):
            ir[opt_key] = meta_blob[opt_key]

    # Sync unresolved doubts into review_items
    doubts = _load_doubts(work_dir)
    if doubts:
        revs = list(ir.get("review_items") or [])
        existing_codes = {str(r.get("code", "")) for r in revs}
        for d in doubts:
            if d["id"] not in existing_codes:
                revs.append({
                    "code": d["id"],
                    "floor_id": d.get("floor_id", ""),
                    "location_grid": d.get("location", "全局"),
                    "issue": d.get("issue", ""),
                    "resolved_value": d.get("resolution", "") if d.get("status") == "resolved" else "",
                })
        ir["review_items"] = revs

    grids_dir = work_dir / "grids"
    shards_root = work_dir / "shards"
    for gfile in sorted(grids_dir.glob("*.json")) if grids_dir.is_dir() else []:
        fl = json.loads(gfile.read_text(encoding="utf-8"))
        fid = str(fl.get("floor_id") or gfile.stem)
        fl.setdefault("columns", [])
        fl.setdefault("walls", [])
        fl.setdefault("beams", [])
        fl.setdefault("slabs", [])

        f_sdir = shards_root / fid
        if f_sdir.is_dir():
            buckets: dict[str, list[dict[str, Any]]] = {"columns": [], "walls": [], "beams": [], "slabs": [], "foundation": []}
            for sf in sorted(f_sdir.glob("*.json")):
                payload = json.loads(sf.read_text(encoding="utf-8"))
                cat = str(payload.get("category", ""))
                if cat in buckets:
                    buckets[cat].extend(payload.get("items") or [])
            for cat in ("columns", "walls", "beams", "slabs"):
                merged = list(fl.get(cat) or []) + buckets[cat]
                fl[cat] = _dedup_items(merged, cat)
            if buckets["foundation"]:
                for f_item in buckets["foundation"]:
                    for fk in ("strip_footings", "isolated_footings", "pile_caps", "piles", "raft_zones"):
                        if fk in f_item:
                            fl.setdefault(fk, []).extend(f_item[fk])
        ir["floors"].append(fl)

    details_dir = work_dir / "details"
    if details_dir.is_dir():
        dets = list(meta_blob.get("details") or [])
        for df in sorted(details_dir.glob("*.json")):
            payload = json.loads(df.read_text(encoding="utf-8"))
            dets.extend(payload.get("items") or ([payload] if "detail_id" in payload else []))
        if dets:
            ir["details"] = _dedup_items(dets, "details")

    return normalize_ir(ir)


def generate_understanding_dossier_md(
    ir_data: dict[str, Any],
    sess: dict[str, Any] | None = None,
    doubts: list[dict[str, Any]] | None = None,
) -> str:
    """Deterministically generate 《原图完全理解与构件清点确认书》 from real IR / workspace shards."""
    meta = ir_data.get("project_meta") or {}
    mats = ir_data.get("materials") or {}
    val_rep = val_mod.validate_ir(ir_data, strict_completeness=False)
    comp_by_fl = {c["floor_id"]: c for c in (val_rep.get("completeness") or [])}

    lines = [
        f"# 原图完全理解与构件清点确认书 — {meta.get('project_name', '未命名工程')}",
        "",
        "> **【铁律签核】**本确认书由确定性脚本直接从已实录构件数据汇总生成（严禁模型口头编造计数）。请工程师逐项审阅以下原图理解结果；确认无漏项、无误读、疑点全部拍板后，方解锁进入现行 `22G101` 平法出图阶段。",
        "",
        "## 一、原图基本信息与历史材料保真汇总",
        f"- **结构体系**：{meta.get('structural_system_cn') or '待核实'}",
        f"- **原设计年代/规范**：{meta.get('design_date') or '未注明'} / {meta.get('design_code_era') or '未注明'}",
        f"- **鉴定对标分类**：{meta.get('proposed_retrofit_class') or '未指定'}",
        "",
        "| 类别 | 部位 / 原图符号 | 原图历史标号（严禁篡改） | 备注 |",
        "| :--- | :--- | :--- | :--- |",
    ]
    for c in mats.get("concrete") or []:
        lines.append(f"| 混凝土 | {c.get('scope', '-')} | `{c.get('original_grade', '?')}` | 等效参考 `{c.get('equiv_current', '-')}` |")
    for r in mats.get("rebar") or []:
        lines.append(f"| 钢筋 | `{r.get('symbol_in_orig', '?')}` (`{r.get('tssd_code', '')}`) | **`{r.get('original_grade', 'UNKNOWN')}`** | fy={r.get('fy_mpa', '?')} MPa |")
    for m in mats.get("masonry") or []:
        lines.append(f"| 砌体 | {m.get('scope', '承重墙')} | `{m.get('brick', '?')}` + `{m.get('mortar', '?')}` | 保留原标号 |")

    st_tbl = ir_data.get("story_table") or {}
    if st_tbl.get("stories"):
        lines += [
            "",
            "## 二、全楼层高与标高闭合清点",
            "| 层号 | 建筑标高(m) | 结构标高(m) | 层高(m) | 柱砼 | 梁板砼 | 降板备注 |",
            "| :---: | :---: | :---: | :---: | :---: | :---: | :--- |",
        ]
        for s in st_tbl["stories"]:
            lines.append(
                f"| **{s.get('story', '')}** | `{s.get('arch_elev_m', '-')}` | **`{s.get('struct_elev_m', s.get('elev_m', '-'))}`** | "
                f"`{s.get('story_height_m', '-')}` | `{s.get('column_concrete', '-')}` | `{s.get('beam_slab_concrete', '-')}` | {s.get('drop_note', '-') or '-'} |"
            )

    lines += [
        "",
        "## 三、逐层原图实录构件清点与防漏项自检总表",
        "| 楼层ID | 图名 | 轴网(X×Y) | 柱 | 墙 | 梁 | 板/洞/扶梯 | 楼板覆盖率 | 孤立无梁柱 | 切片考勤 |",
        "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    tiles_reg = (sess or {}).get("tiles") or {}
    for fl in ir_data.get("floors") or []:
        fid = str(fl.get("floor_id", ""))
        g = fl.get("grid") or {}
        nx, ny = len(g.get("x_axes") or []), len(g.get("y_axes") or [])
        c_met = comp_by_fl.get(fid) or {}
        cov = f"{c_met['slab_coverage_pct']}%" if c_met.get("slab_coverage_pct") is not None else "-"
        orph = str(c_met.get("orphan_columns", 0))
        fl_tiles = tiles_reg.get(fid) or {}
        if fl_tiles:
            active_t = [t for t in fl_tiles.values() if t.get("status") != "pruned_blank"]
            done_t = [t for t in active_t if t.get("status") in ("done", "empty_confirmed")]
            t_str = f"{len(done_t)}/{len(active_t)}"
        else:
            t_str = "直通模式"
        n_open = sum(1 for s in (fl.get("slabs") or []) if str(s.get("kind", "")).lower() in ("opening", "stair", "escalator", "stair_flight"))
        lines.append(
            f"| `{fid}` | {fl.get('name', '')} | {nx}×{ny} | {len(fl.get('columns') or [])} | {len(fl.get('walls') or [])} | "
            f"{len(fl.get('beams') or [])} | {len(fl.get('slabs') or [])}（含洞/梯 {n_open}） | **{cov}** | {orph} | {t_str} |"
        )
        if c_met.get("missing_bays"):
            lines.append(f"| ↳ 漏格提示 | `{fid}` 疑似缺失楼板跨格：{', '.join(c_met['missing_bays'][:10])} | | | | | | | | |")

    if ir_data.get("details"):
        lines += ["", f"- **已实录节点/柱配筋大样数**：`{len(ir_data['details'])}` 个"]

    lines += ["", "## 四、待用户拍板疑点与缺页索引清单（严禁猜字）"]
    pending_doubts = [d for d in (doubts or []) if d.get("status") != "resolved"]
    if pending_doubts:
        for d in pending_doubts:
            crop_s = f"（局部高清图：`{d['crop_path']}`）" if d.get("crop_path") else ""
            blk = "【阻塞出图】" if d.get("blocking") else "【非阻塞】"
            lines.append(f"- **{blk} [{d['id']}]** {d.get('location', '')}：{d.get('issue', '')} {crop_s}")
    else:
        lines.append("- 当前无未决阻塞疑点。")

    if ir_data.get("missing_sheet_refs"):
        lines.append("")
        lines.append("**缺页索引（零编造显性化）**：")
        for m in ir_data["missing_sheet_refs"]:
            lines.append(f"- 缺 `{m.get('expected_sheet', '?')}`（源自 {m.get('found_on', '')}，涉及 `{m.get('ref_label', '')}`）")

    if val_rep["errors"] or val_rep["warnings"]:
        lines += ["", "## 五、自动预检发现的问题（请核查）"]
        for e in val_rep["errors"][:15]:
            lines.append(f"- **[ERROR] `{e['code']}`** ({e.get('scope', '')}): {e['message']}")
        for w in val_rep["warnings"][:15]:
            lines.append(f"- **[WARN] `{w['code']}`** ({w.get('scope', '')}): {w['message']}")

    lines += [
        "",
        "---",
        "### 下一步签核动作",
        "请用户核对上述原图理解清点结果：",
        "- 若发现漏柱、漏梁、漏板或误读钢筋，请直接指出，我立即补录修正；",
        "- 若确认原图已 100% 理解准确，请回复 **「确认理解无误，开始按 22G101 平法转绘出图」**。",
    ]
    return "\n".join(lines) + "\n"


def _require_alignment(sess: dict[str, Any]) -> None:
    if not sess.get("alignment_confirmed"):
        print(json.dumps({
            "ok": False,
            "blocked_by": "ALIGNMENT_NOT_CONFIRMED",
            "message": "闸门 A 未解锁：严禁在未与用户完成开工对齐前进入读图或出图！请先向用户发送对齐问询单并等待回复，然后执行 confirm-alignment。",
            "alignment_prompt": ALIGNMENT_PROMPT_TEMPLATE,
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_LOCK_ALIGNMENT)


def cmd_init(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    inp_p = Path(args.input) if args.input else None
    discovered: list[str] = []
    if inp_p:
        if inp_p.is_dir():
            for ext in ("*.pdf", "*.png", "*.jpg", "*.jpeg", "*.tif", "*.tiff", "*.dxf"):
                discovered.extend(str(p) for p in sorted(inp_p.glob(ext)))
        elif inp_p.is_file():
            discovered.append(str(inp_p))

    sess = {
        "schema_version": "2.0",
        "gear": args.gear,
        "work_dir": str(work_dir),
        "input_path": str(inp_p) if inp_p else "",
        "discovered_files": discovered,
        "state": "AWAITING_ALIGNMENT",
        "alignment_confirmed": False,
        "understanding_confirmed": False,
        "meta_saved": False,
        "grids_saved": [],
        "tiles": {},
        "overlay_checked_floors": [],
        "created_at": _now_iso(),
    }
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "state": "AWAITING_ALIGNMENT",
        "discovered_file_count": len(discovered),
        "discovered_files": discovered[:20],
        "action_required": "立即向用户发送以下对齐问询单，然后结束本轮对话等待用户回复，严禁擅自开始画图！",
        "alignment_prompt": ALIGNMENT_PROMPT_TEMPLATE,
        "next_command_after_user_reply": (
            f"python -X utf8 scripts/cad_workflow.py confirm-alignment --work-dir {work_dir} "
            "--scope all --elements beam,slab --text-mode adaptive --slab-mode full"
        ),
    }, ensure_ascii=False, indent=2))


def cmd_confirm_alignment(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    align = {
        "confirmed_at": _now_iso(),
        "scope": args.scope,
        "floors": args.floors or "",
        "elements": [e.strip() for e in args.elements.split(",") if e.strip()],
        "text_mode": args.text_mode,
        "text_height_mm": args.text_height_mm,
        "slab_mode": args.slab_mode,
        "retrofit_class": args.retrofit_class,
        "user_note": args.note or "",
    }
    (work_dir / "01_alignment.json").write_text(json.dumps(align, ensure_ascii=False, indent=2), encoding="utf-8")
    sess["alignment_confirmed"] = True
    sess["state"] = "PHASE1_PREP_AND_READ"
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "state": sess["state"],
        "alignment": align,
        "next_action": "使用 preprocess.py（托管档推荐 --budget eco --prune-blank --with-ruler）解码切片，再运行 register-tiles、save-meta 与 save-grid。",
    }, ensure_ascii=False, indent=2))


def cmd_register_tiles(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    manifest = json.loads(Path(args.tiles_manifest).read_text(encoding="utf-8"))
    fl_tiles = sess.setdefault("tiles", {}).setdefault(args.floor, {})
    active = 0
    pruned = 0
    for item in manifest:
        tid = str(item["tile_id"])
        st = str(item.get("status", "active"))
        if st == "pruned_blank":
            pruned += 1
            fl_tiles[tid] = {"status": "pruned_blank", "path": None, "categories": []}
        else:
            active += 1
            fl_tiles[tid] = {
                "status": "pending",
                "path": item.get("path"),
                "norm_box": item.get("norm_box"),
                "ocr_hint_path": item.get("ocr_hint_path"),
                "categories": [],
            }
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "floor": args.floor,
        "active_tiles": active,
        "pruned_blank_tiles": pruned,
        "next_command": f"python -X utf8 scripts/cad_workflow.py next --work-dir {work_dir}",
    }, ensure_ascii=False, indent=2))


def cmd_save_meta(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    lazy = scan_lazy_placeholders(data)
    if lazy:
        print(json.dumps({"ok": False, "error": "LAZY_PLACEHOLDER_DETECTED", "hits": lazy}, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)
    if not (data.get("project_meta") or {}).get("project_name"):
        print(json.dumps({"ok": False, "error": "META_NO_NAME", "message": "project_meta.project_name 必填"}, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)
    (work_dir / "02_meta_and_stories.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    sess["meta_saved"] = True
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "meta_saved": True,
        "next_command": f"python -X utf8 scripts/cad_workflow.py next --work-dir {work_dir}",
    }, ensure_ascii=False, indent=2))


def cmd_save_grid(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    fl = json.loads(Path(args.file).read_text(encoding="utf-8"))
    fl.setdefault("floor_id", args.floor)
    fl.setdefault("name", args.floor)

    # Validate grid 0mm closure immediately!
    g = fl.get("grid") or {}
    x_axes = g.get("x_axes") or []
    y_axes = g.get("y_axes") or []
    errs: list[str] = []
    if len(x_axes) < 2 or len(y_axes) < 2:
        errs.append("X/Y 轴线至少各需 2 条")
    for name, arr, tkey in (("X", x_axes, "x_total_mm"), ("Y", y_axes, "y_total_mm")):
        coords = [float(a["coord_mm"]) for a in arr]
        if any(coords[i + 1] <= coords[i] for i in range(len(coords) - 1)):
            errs.append(f"{name} 向轴坐标未严格递增")
        decl = (g.get("closure_check") or {}).get(tkey)
        if decl is not None and abs((coords[-1] - coords[0]) - float(decl)) > 1e-3:
            errs.append(f"{name} 向分轴距之和 ({coords[-1] - coords[0]:.0f}) != 总尺寸 ({decl})，必须 0mm 闭合！")
    if errs:
        print(json.dumps({"ok": False, "error": "GRID_CLOSURE_FAIL", "messages": errs}, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)

    gdir = work_dir / "grids"
    gdir.mkdir(parents=True, exist_ok=True)
    (gdir / f"{args.floor}.json").write_text(json.dumps(fl, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.floor not in sess.setdefault("grids_saved", []):
        sess["grids_saved"].append(args.floor)
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "floor": args.floor,
        "x_axes": len(x_axes),
        "y_axes": len(y_axes),
        "next_command": f"python -X utf8 scripts/cad_workflow.py next --work-dir {work_dir}",
    }, ensure_ascii=False, indent=2))


def cmd_add_shard(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)

    cat = args.category.lower()
    raw_file = Path(args.file)
    auto_doubts: list[dict[str, Any]] = []
    norm_log: list[str] = []

    if raw_file.suffix.lower() in (".csv", ".tsv"):
        items, auto_doubts = parse_csv_shard(cat, raw_file.read_text(encoding="utf-8-sig"), args.tile)
    else:
        raw_obj = json.loads(raw_file.read_text(encoding="utf-8"))
        items = raw_obj if isinstance(raw_obj, list) else (raw_obj.get("items") or raw_obj.get(cat) or [])
        for it in items:
            if isinstance(it, dict):
                it.setdefault("source_tile", args.tile)

    # Normalize & scan for lazy placeholders and raw unicode rebar immediately!
    norm_items: list[dict[str, Any]] = []
    for i, it in enumerate(items):
        if cat == "columns":
            norm_items.append(normalize_column(it, norm_log, f"{args.floor}/{args.tile}/col[{i}]"))
        elif cat == "beams":
            norm_items.append(normalize_beam(it, norm_log, f"{args.floor}/{args.tile}/beam[{i}]"))
        elif cat == "slabs":
            norm_items.append(normalize_slab(it, norm_log, f"{args.floor}/{args.tile}/slab[{i}]"))
        else:
            norm_items.append(it)

    lazy = scan_lazy_placeholders(norm_items)
    if lazy:
        print(json.dumps({
            "ok": False,
            "error": "LAZY_PLACEHOLDER_DETECTED",
            "message": "分片中检出偷懒省略占位符，已物理拒收！请逐一完整录入所有构件。",
            "hits": lazy[:10],
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)

    raw_str = json.dumps(norm_items, ensure_ascii=False)
    if RAW_UNICODE_REBAR_RE.search(raw_str):
        print(json.dumps({
            "ok": False,
            "error": "REBAR_RAW_UNICODE",
            "message": "分片含裸 Unicode 钢筋符号（Φ/Ø），严禁入库！请改写为明确牌号如 HPB235-8@150、HRB400-20，看不清写 UNKNOWN 并登记 doubt。",
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)

    if cat == "details":
        ddir = work_dir / "details"
        ddir.mkdir(parents=True, exist_ok=True)
        out_sf = ddir / f"{args.tile}.json"
    else:
        sdir = work_dir / "shards" / args.floor
        sdir.mkdir(parents=True, exist_ok=True)
        out_sf = sdir / f"{cat}__{args.tile}.json"

    out_sf.write_text(json.dumps({
        "floor_id": args.floor,
        "category": cat,
        "tile_id": args.tile,
        "recorded_at": _now_iso(),
        "items": norm_items,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    # Register any auto-captured doubts
    if auto_doubts:
        doubts = _load_doubts(work_dir)
        for ad in auto_doubts:
            doubts.append({
                "id": f"DOUBT-{len(doubts) + 1:03d}",
                "floor_id": args.floor,
                "location": ad["location"],
                "issue": ad["issue"],
                "crop_path": "",
                "blocking": True,
                "status": "pending",
                "resolution": "",
            })
        _save_doubts(work_dir, doubts)

    # Mark tile attendance
    fl_tiles = sess.setdefault("tiles", {}).setdefault(args.floor, {})
    if args.tile in fl_tiles:
        fl_tiles[args.tile]["status"] = "done"
        if cat not in fl_tiles[args.tile].setdefault("categories", []):
            fl_tiles[args.tile]["categories"].append(cat)
    _save_session(work_dir, sess)

    rem = [tid for tid, info in fl_tiles.items() if info.get("status") == "pending"]
    print(json.dumps({
        "ok": True,
        "floor": args.floor,
        "category": cat,
        "tile": args.tile,
        "items_saved": len(norm_items),
        "auto_doubts_added": len(auto_doubts),
        "normalizations": len(norm_log),
        "remaining_pending_tiles": rem,
        "next_command": f"python -X utf8 scripts/cad_workflow.py next --work-dir {work_dir}",
    }, ensure_ascii=False, indent=2))


def cmd_mark_tile_empty(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    fl_tiles = sess.setdefault("tiles", {}).setdefault(args.floor, {})
    fl_tiles.setdefault(args.tile, {"categories": []})
    fl_tiles[args.tile]["status"] = "empty_confirmed"
    fl_tiles[args.tile]["empty_reason"] = args.reason
    _save_session(work_dir, sess)
    print(json.dumps({"ok": True, "floor": args.floor, "tile": args.tile, "status": "empty_confirmed"}, ensure_ascii=False, indent=2))


def cmd_add_doubt(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    doubts = _load_doubts(work_dir)
    did = f"DOUBT-{len(doubts) + 1:03d}"
    doubts.append({
        "id": did,
        "floor_id": args.floor or "",
        "location": args.location,
        "issue": args.issue,
        "crop_path": args.crop or "",
        "blocking": not args.non_blocking,
        "status": "pending",
        "resolution": "",
    })
    _save_doubts(work_dir, doubts)
    print(json.dumps({"ok": True, "doubt_id": did, "blocking": not args.non_blocking}, ensure_ascii=False, indent=2))


def cmd_resolve_doubt(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    doubts = _load_doubts(work_dir)
    hit = next((d for d in doubts if d["id"] == args.id), None)
    if not hit:
        print(json.dumps({"ok": False, "error": f"未找到疑点 {args.id}"}, ensure_ascii=False))
        sys.exit(2)
    hit["status"] = "resolved"
    hit["resolution"] = args.resolution
    _save_doubts(work_dir, doubts)
    print(json.dumps({"ok": True, "doubt_id": args.id, "resolution": args.resolution}, ensure_ascii=False, indent=2))


def cmd_build_dossier(args: argparse.Namespace) -> None:
    if args.from_ir:
        ir_data = json.loads(Path(args.from_ir).read_text(encoding="utf-8"))
        md = generate_understanding_dossier_md(ir_data, sess=None, doubts=None)
        out_p = Path(args.out) if args.out else Path(args.from_ir).with_name(f"{Path(args.from_ir).stem}_understanding_dossier.md")
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(md, encoding="utf-8")
        print(json.dumps({"ok": True, "mode": "fast_track_from_ir", "dossier_md": str(out_p)}, ensure_ascii=False, indent=2))
        return

    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    ir_data, _ = build_ir_from_workspace(work_dir)
    doubts = _load_doubts(work_dir)
    md = generate_understanding_dossier_md(ir_data, sess=sess, doubts=doubts)
    out_p = Path(args.out) if args.out else (work_dir / "02_understanding_dossier.md")
    out_p.write_text(md, encoding="utf-8")
    sess["state"] = "AWAITING_UNDERSTANDING_SIGNOFF"
    sess["dossier_path"] = str(out_p)
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "state": sess["state"],
        "dossier_md": str(out_p),
        "action_required": "请将《原图完全理解与构件清点确认书》完整汇报给用户并立即停机等待签核！严禁在用户确认前出 DXF！",
        "next_command_after_user_approval": f"python -X utf8 scripts/cad_workflow.py confirm-understanding --work-dir {work_dir}",
    }, ensure_ascii=False, indent=2))


def cmd_confirm_understanding(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)
    sess["understanding_confirmed"] = True
    sess["understanding_confirmed_at"] = _now_iso()
    sess["understanding_note"] = args.note or ""
    sess["state"] = "PHASE2_READY_TO_ASSEMBLE"
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "state": sess["state"],
        "next_command": f"python -X utf8 scripts/cad_workflow.py assemble --work-dir {work_dir} --out {work_dir / 'assembled_ir.json'}",
    }, ensure_ascii=False, indent=2))


def cmd_assemble(args: argparse.Namespace) -> None:
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)
    _require_alignment(sess)

    # Hard Lock: Unread non-blank tiles
    unread: list[str] = []
    for fid, tmap in (sess.get("tiles") or {}).items():
        for tid, info in tmap.items():
            if info.get("status") == "pending":
                unread.append(f"{fid}/{tid}")
    if unread:
        print(json.dumps({
            "ok": False,
            "blocked_by": "UNREAD_TILES",
            "unread_count": len(unread),
            "unread_tiles": unread,
            "message": "存在未读非空切片！请逐片读完并执行 add-shard 或 mark-tile-empty 后再拼装。",
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_LOCK_UNREAD_TILES)

    # Hard Lock: Unresolved blocking doubts
    doubts = _load_doubts(work_dir)
    blk_doubts = [d for d in doubts if d.get("blocking") and d.get("status") != "resolved"]
    if blk_doubts:
        print(json.dumps({
            "ok": False,
            "blocked_by": "BLOCKING_DOUBTS",
            "doubts": blk_doubts,
            "message": "尚有未决阻塞疑点！请切 400% 高清图向用户确认后运行 resolve-doubt 关闭。",
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_LOCK_BLOCKING_DOUBTS)

    # Hard Lock B: Understanding dossier signoff
    if not sess.get("understanding_confirmed"):
        print(json.dumps({
            "ok": False,
            "blocked_by": "UNDERSTANDING_NOT_CONFIRMED",
            "message": "闸门 B 未解锁：请先运行 build-dossier 生成《原图完全理解与构件清点确认书》交用户确认，再执行 confirm-understanding！",
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_LOCK_UNDERSTANDING)

    ir_data, norm_log = build_ir_from_workspace(work_dir)
    val_rep = val_mod.validate_ir(
        ir_data,
        partial_mode=args.partial,
        strict_completeness=not args.no_strict_completeness,
    )
    if not val_rep["passed"]:
        print(json.dumps({
            "ok": False,
            "blocked_by": "IR_VALIDATION_FAILED",
            "errors": val_rep["errors"],
            "completeness": val_rep.get("completeness"),
        }, ensure_ascii=False, indent=2))
        sys.exit(EXIT_VALIDATION_FAILED)

    out_p = Path(args.out) if args.out else (work_dir / "assembled_ir.json")
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(ir_data, ensure_ascii=False, indent=2), encoding="utf-8")
    sess["state"] = "PHASE2_ASSEMBLED"
    sess["assembled_ir"] = str(out_p)
    _save_session(work_dir, sess)
    print(json.dumps({
        "ok": True,
        "state": sess["state"],
        "out_ir": str(out_p),
        "normalizations": len(norm_log),
        "completeness": val_rep.get("completeness"),
        "next_commands": [
            f"python -X utf8 scripts/render_dxf.py {out_p} --out {work_dir.parent / 'output_v1.dxf'} --split-sheets --session {_session_path(work_dir)}",
            f"python -X utf8 scripts/audit_dxf.py {work_dir.parent / 'output_v1.dxf'} --scale 100 --ir {out_p}",
            f"python -X utf8 scripts/render_report.py {out_p} --out-md {work_dir.parent / 'report.md'} --out-html {work_dir.parent / 'report.html'}",
        ],
    }, ensure_ascii=False, indent=2))


def cmd_next(args: argparse.Namespace) -> None:
    """Single-step coach for weak Agents: returns ONLY the exact 1 next action & mini template."""
    work_dir = Path(args.work_dir)
    sess = _load_session(work_dir)

    if not sess.get("alignment_confirmed"):
        print(json.dumps({
            "stage": "STAGE_0_ALIGNMENT",
            "action": "向用户发送 alignment_prompt 并立即结束本轮等待回复，严禁跳过！",
            "alignment_prompt": ALIGNMENT_PROMPT_TEMPLATE,
        }, ensure_ascii=False, indent=2))
        return

    if not sess.get("meta_saved"):
        print(json.dumps({
            "stage": "STAGE_1_META_AND_STORIES",
            "action": "读总说明与层高表后，保存 02_meta.json 并运行 save-meta。",
            "template": {
                "project_meta": {"project_name": "工程名", "input_mode": "struct_only", "design_date": "YYYY-MM", "structural_system_cn": "框架结构"},
                "materials": {"concrete": [{"scope": "梁板柱", "original_grade": "C30", "equiv_current": "C30"}], "rebar": [{"symbol_in_orig": "ΦⅢ", "tssd_code": "%%132", "original_grade": "HRB400", "fy_mpa": 360, "deprecated": False}]},
                "story_table": {"stories": [{"story": "1", "struct_elev_m": 0.0, "story_height_m": 3.6, "column_concrete": "C30", "beam_slab_concrete": "C30"}]},
            },
            "command": f"python -X utf8 scripts/cad_workflow.py save-meta --work-dir {work_dir} --file <meta.json>",
        }, ensure_ascii=False, indent=2))
        return

    if not sess.get("grids_saved"):
        print(json.dumps({
            "stage": "STAGE_2A_GRID_CLOSURE",
            "action": "读四向轴网条带，录入本层轴网并 0mm 闭合锁定。",
            "template": {
                "floor_id": "F02", "name": "二层结构平面", "elevation_m": 3.6, "sheet_modes": ["beam", "slab"],
                "grid": {"x_axes": [{"label": "1", "coord_mm": 0}, {"label": "2", "coord_mm": 6000}], "y_axes": [{"label": "A", "coord_mm": 0}, {"label": "B", "coord_mm": 6000}], "closure_check": {"x_total_mm": 6000, "y_total_mm": 6000}},
            },
            "command": f"python -X utf8 scripts/cad_workflow.py save-grid --work-dir {work_dir} --floor F02 --file <grid.json>",
        }, ensure_ascii=False, indent=2))
        return

    # Find next pending tile
    for fid, tmap in (sess.get("tiles") or {}).items():
        pending = [(tid, info) for tid, info in tmap.items() if info.get("status") == "pending"]
        if pending:
            tid, info = pending[0]
            print(json.dumps({
                "stage": "STAGE_2B_TILE_EXTRACTION",
                "floor": fid,
                "next_tile_id": tid,
                "tile_image_path": info.get("path"),
                "ocr_hint_path": info.get("ocr_hint_path"),
                "remaining_in_floor": len(pending),
                "action": "本轮仅阅读这一张切片！用极简 CSV 写下本切片可见构件并执行 add-shard（如无构件则执行 mark-tile-empty），严禁猜测未见跨格！",
                "csv_templates": CSV_TEMPLATES,
                "command": f"python -X utf8 scripts/cad_workflow.py add-shard --work-dir {work_dir} --floor {fid} --category <columns|walls|beams|slabs> --tile {tid} --file <shard.csv>",
            }, ensure_ascii=False, indent=2))
            return

    doubts = _load_doubts(work_dir)
    blk = [d for d in doubts if d.get("blocking") and d.get("status") != "resolved"]
    if blk:
        print(json.dumps({
            "stage": "STAGE_2C_RESOLVE_DOUBTS",
            "action": "存在阻塞疑点，请切 400% 高清局部图发给用户确认，随后执行 resolve-doubt。",
            "pending_blocking_doubts": blk,
        }, ensure_ascii=False, indent=2))
        return

    if not sess.get("understanding_confirmed"):
        print(json.dumps({
            "stage": "STAGE_2D_UNDERSTANDING_SIGNOFF",
            "action": "全切片已读完！先运行 build-dossier 生成《原图完全理解与构件清点确认书》发给用户签核，用户确认后再执行 confirm-understanding。",
            "command": f"python -X utf8 scripts/cad_workflow.py build-dossier --work-dir {work_dir}",
        }, ensure_ascii=False, indent=2))
        return

    print(json.dumps({
        "stage": "STAGE_3_PHASE2_ASSEMBLE_AND_DRAW",
        "action": "双硬锁已全部解锁！执行 assemble 合并校验并运行 render_dxf / audit_dxf / render_report。",
        "command": f"python -X utf8 scripts/cad_workflow.py assemble --work-dir {work_dir} --out {work_dir / 'assembled_ir.json'}",
    }, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="arch-scan-to-cad 两阶段硬门禁确定性工作流总控 (ADR-021)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser("init", help="初始化工作区状态机并输出开工对齐单")
    p_init.add_argument("--work-dir", required=True)
    p_init.add_argument("--input", default="")
    p_init.add_argument("--gear", choices=["strict", "fast"], default="strict")
    p_init.set_defaults(func=cmd_init)

    p_al = sub.add_parser("confirm-alignment", help="记录用户开工对齐确认并解锁硬锁 A")
    p_al.add_argument("--work-dir", required=True)
    p_al.add_argument("--scope", choices=["all", "upper", "floors"], default="all")
    p_al.add_argument("--floors", default="")
    p_al.add_argument("--elements", default="beam,slab")
    p_al.add_argument("--text-mode", choices=["adaptive", "fixed"], default="adaptive")
    p_al.add_argument("--text-height-mm", type=float, default=None)
    p_al.add_argument("--slab-mode", choices=["full", "simple"], default="full")
    p_al.add_argument("--retrofit-class", choices=["A", "B", "C", "none"], default="C")
    p_al.add_argument("--note", default="")
    p_al.set_defaults(func=cmd_confirm_alignment)

    p_rt = sub.add_parser("register-tiles", help="登记某楼层非空切片考勤清单")
    p_rt.add_argument("--work-dir", required=True)
    p_rt.add_argument("--floor", required=True)
    p_rt.add_argument("--tiles-manifest", required=True)
    p_rt.set_defaults(func=cmd_register_tiles)

    p_sm = sub.add_parser("save-meta", help="保存总说明、材料原牌号与层高表 JSON")
    p_sm.add_argument("--work-dir", required=True)
    p_sm.add_argument("--file", required=True)
    p_sm.set_defaults(func=cmd_save_meta)

    p_sg = sub.add_parser("save-grid", help="保存单层轴网并即时校验 0mm 闭合")
    p_sg.add_argument("--work-dir", required=True)
    p_sg.add_argument("--floor", required=True)
    p_sg.add_argument("--file", required=True)
    p_sg.set_defaults(func=cmd_save_grid)

    p_as = sub.add_parser("add-shard", help="增量录入单切片扁平 CSV 或 JSON 分片并即时归一化防偷懒检查")
    p_as.add_argument("--work-dir", required=True)
    p_as.add_argument("--floor", required=True)
    p_as.add_argument("--category", choices=["columns", "walls", "beams", "slabs", "foundation", "details"], required=True)
    p_as.add_argument("--tile", required=True)
    p_as.add_argument("--file", required=True)
    p_as.set_defaults(func=cmd_add_shard)

    p_me = sub.add_parser("mark-tile-empty", help="显式签核某切片无新构件")
    p_me.add_argument("--work-dir", required=True)
    p_me.add_argument("--floor", required=True)
    p_me.add_argument("--tile", required=True)
    p_me.add_argument("--reason", required=True)
    p_me.set_defaults(func=cmd_mark_tile_empty)

    p_ad = sub.add_parser("add-doubt", help="登记模糊符号/尺寸疑点（默认阻塞出图直到用户拍板）")
    p_ad.add_argument("--work-dir", required=True)
    p_ad.add_argument("--floor", default="")
    p_ad.add_argument("--location", required=True)
    p_ad.add_argument("--issue", required=True)
    p_ad.add_argument("--crop", default="")
    p_ad.add_argument("--non-blocking", action="store_true")
    p_ad.set_defaults(func=cmd_add_doubt)

    p_rd = sub.add_parser("resolve-doubt", help="记录用户拍板结论并关闭疑点")
    p_rd.add_argument("--work-dir", required=True)
    p_rd.add_argument("--id", required=True)
    p_rd.add_argument("--resolution", required=True)
    p_rd.set_defaults(func=cmd_resolve_doubt)

    p_bd = sub.add_parser("build-dossier", help="确定性汇总生成《原图完全理解与构件清点确认书》（同时支持高能档 --from-ir）")
    p_bd.add_argument("--work-dir", default="")
    p_bd.add_argument("--from-ir", default=None, help="高能直通档直接从整份 IR 生成理解确认书")
    p_bd.add_argument("--out", default=None)
    p_bd.set_defaults(func=cmd_build_dossier)

    p_cu = sub.add_parser("confirm-understanding", help="记录用户审阅理解确认书通过并解锁硬锁 B")
    p_cu.add_argument("--work-dir", required=True)
    p_cu.add_argument("--note", default="")
    p_cu.set_defaults(func=cmd_confirm_understanding)

    p_asm = sub.add_parser("assemble", help="核验四大硬锁、合并分片并执行严格完整性校验输出标准 ir.json")
    p_asm.add_argument("--work-dir", required=True)
    p_asm.add_argument("--out", default=None)
    p_asm.add_argument("--partial", action="store_true")
    p_asm.add_argument("--no-strict-completeness", action="store_true")
    p_asm.set_defaults(func=cmd_assemble)

    p_nx = sub.add_parser("next", help="弱模型单步教练：仅返回当前唯一 1 步指令与最小模板")
    p_nx.add_argument("--work-dir", required=True)
    p_nx.set_defaults(func=cmd_next)

    p_st = sub.add_parser("status", help="查看会话状态（同 next）")
    p_st.add_argument("--work-dir", required=True)
    p_st.set_defaults(func=cmd_next)

    return p


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
