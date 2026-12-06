#!/usr/bin/env python3
"""
apply_decisions.py — 设计师交互裁决（decisions.json）回写结构语义 IR 闭环工具

功能：
1. 读取由 P1.5 HTML 报告一键导出的 `decisions.json`（含 `diff_decisions`、`review_resolutions`
   以及可选 `field_patches`）；
2. 将已拍板的建结差异裁决（`arch`/`struct`/`plan`/`detail`/`field` + `note`）与存疑核实值
   回写至结构语义 IR，自动清除已解决项的未决告警状态，并在 `project_meta.decision_audit_log` 留痕；
3. 输出新的 `*_resolved.json`（默认不覆盖原 IR，除非显式传 `--in-place`），可直接接续
   `validate_ir.py` -> `render_dxf.py` -> `audit_dxf.py` 重新出图！
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _apply_dotted_patch(root: Any, path_expr: str, value: Any) -> bool:
    """Apply a simple dotted/indexed path patch like 'floors[0].beams[2].centralized.h_mm'."""
    tokens = re.findall(r"([A-Za-z0-9_]+)|\[(\d+)\]", path_expr)
    if not tokens:
        return False
    cur = root
    for i, (key, idx) in enumerate(tokens):
        is_last = i == len(tokens) - 1
        if key:
            if not isinstance(cur, dict):
                return False
            if is_last:
                cur[key] = value
                return True
            if key not in cur:
                return False
            cur = cur[key]
        else:
            n = int(idx)
            if not isinstance(cur, list) or not (0 <= n < len(cur)):
                return False
            if is_last:
                cur[n] = value
                return True
            cur = cur[n]
    return False


def apply_decisions_to_ir(ir_data: dict[str, Any], decisions_data: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (updated_ir, changelog_summary) without mutating the input IR dict."""
    ir = copy.deepcopy(ir_data)
    ts = decisions_data.get("exported_at") or datetime.now(timezone.utc).isoformat()

    diffs = ir.get("arch_struct_diffs") or []
    diff_by_code = {str(d.get("code", "")): d for d in diffs if d.get("code")}
    updated_diffs: list[dict[str, Any]] = []
    unmatched_diffs: list[str] = []

    for dec in decisions_data.get("diff_decisions") or []:
        code = str(dec.get("code") or "")
        idx = dec.get("index")
        target = None
        if isinstance(idx, int) and 0 <= idx < len(diffs):
            cand = diffs[idx]
            if not code or str(cand.get("code") or f"DIFF-{idx + 1}") == code:
                target = cand
        if target is None and code and code in diff_by_code:
            target = diff_by_code[code]
        if target is None:
            unmatched_diffs.append(code or str(idx))
            continue

        choice = str(dec.get("decision") or "field").strip().lower()
        note = str(dec.get("note") or "").strip()
        old_choice = target.get("decision")
        target["decision"] = choice
        if note:
            target["decision_note"] = note
        target["resolved"] = choice != "field" or bool(note)
        target["resolved_at"] = ts
        updated_diffs.append({
            "code": code or target.get("code", ""),
            "old_decision": old_choice,
            "new_decision": choice,
            "note": note,
        })

    reviews = ir.get("review_items") or []
    rev_by_code = {str(r.get("code", "")): r for r in reviews if r.get("code")}
    updated_reviews: list[dict[str, Any]] = []
    unmatched_reviews: list[str] = []

    for res in decisions_data.get("review_resolutions") or []:
        code = str(res.get("code") or "")
        idx = res.get("index")
        val = str(res.get("resolved_value") or "").strip()
        if not val:
            continue
        target = None
        if isinstance(idx, int) and 0 <= idx < len(reviews):
            cand = reviews[idx]
            if not code or str(cand.get("code") or f"REV-{idx + 1}") == code:
                target = cand
        if target is None and code and code in rev_by_code:
            target = rev_by_code[code]
        if target is None:
            unmatched_reviews.append(code or str(idx))
            continue

        old_val = target.get("resolved_value")
        target["resolved_value"] = val
        target["status"] = "resolved"
        target["resolved_at"] = ts
        updated_reviews.append({
            "code": code or target.get("code", ""),
            "old_value": old_val,
            "new_value": val,
        })

    applied_patches: list[dict[str, Any]] = []
    failed_patches: list[str] = []
    for p in decisions_data.get("field_patches") or []:
        p_expr = str(p.get("path") or "").strip()
        if not p_expr:
            continue
        if _apply_dotted_patch(ir, p_expr, p.get("value")):
            applied_patches.append({"path": p_expr, "value": p.get("value")})
        else:
            failed_patches.append(p_expr)

    meta = ir.setdefault("project_meta", {})
    log = meta.setdefault("decision_audit_log", [])
    log.append({
        "applied_at": ts,
        "diffs_updated": len(updated_diffs),
        "reviews_resolved": len(updated_reviews),
        "patches_applied": len(applied_patches),
    })

    summary = {
        "diffs_updated": len(updated_diffs),
        "reviews_resolved": len(updated_reviews),
        "patches_applied": len(applied_patches),
        "unmatched_diffs": unmatched_diffs,
        "unmatched_reviews": unmatched_reviews,
        "failed_patches": failed_patches,
        "updated_diffs": updated_diffs,
        "updated_reviews": updated_reviews,
        "applied_patches": applied_patches,
    }
    return ir, summary


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="将 HTML 报告导出的 decisions.json 回写至结构语义 IR")
    parser.add_argument("ir_json", help="原始结构语义 IR JSON 路径")
    parser.add_argument("decisions_json", help="设计师导出的 decisions.json 路径")
    parser.add_argument("--out", default=None, help="输出更新后的 IR JSON 路径")
    parser.add_argument("--in-place", action="store_true", help="直接原地覆盖原 IR JSON（谨慎使用）")
    args = parser.parse_args()

    ir_p = Path(args.ir_json)
    dec_p = Path(args.decisions_json)
    ir_data = json.loads(ir_p.read_text(encoding="utf-8"))
    dec_data = json.loads(dec_p.read_text(encoding="utf-8"))

    updated_ir, summary = apply_decisions_to_ir(ir_data, dec_data)

    if args.in_place:
        out_p = ir_p
    elif args.out:
        out_p = Path(args.out)
    else:
        out_p = ir_p.with_name(f"{ir_p.stem}_resolved.json")

    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(updated_ir, ensure_ascii=False, indent=2), encoding="utf-8")
    summary["out_path"] = str(out_p)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
