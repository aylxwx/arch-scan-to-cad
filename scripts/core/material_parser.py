#!/usr/bin/env python3
"""
Single Source of Truth (SSOT) Material, Rebar, Concrete, Masonry & Seismic Parsers.

Handles:
- Legacy Chinese concrete grades with BOTH '#' and '号' (e.g. 200#/200号 -> C20 approx, 300号 -> C30) and C10..C100.
- Legacy brick/mortar grades with BOTH '#' and '号' (e.g. 75号砖 -> MU7.5, 50号混合砂浆 -> M5.0).
- Rebar TSSD formatting (HPB235/HRB335/HPB300/HRB400/HRB400E/HRB500/HRB500E/CRB_OLD/UNKNOWN).
- Exact rebar cross-sectional area As (mm^2) and nominal tensile capacity fy * As (kN)
  for retrofit capacity-gap analysis & BOM steel quantity estimation.
- Unicode Roman numerals (Ⅰ/Ⅱ/Ⅲ/Ⅳ) & Chinese seismic descriptors (一组/二组/三组/三类/特一级).
"""

from __future__ import annotations

import math
import re
from typing import Any

VALID_REBAR_GRADES: set[str] = {
    "HPB235", "HRB335", "HPB300", "HRB400", "HRB400E",
    "HRB500", "HRB500E", "HRBF400", "HRBF500", "CRB550", "CRB600H", "CRB_OLD", "UNKNOWN",
}
DEPRECATED_REBAR_GRADES: set[str] = {"HPB235", "HRB335", "CRB_OLD"}

REBAR_TSSD_MAP: dict[str, str] = {
    "HPB235": "%%130",
    "HPB300": "%%130",
    "HRB335": "%%131",
    "HRB400": "%%132",
    "HRB400E": "%%132",
    "HRBF400": "%%132",
    "HRB500": "%%133",
    "HRB500E": "%%133",
    "HRBF500": "%%133",
    "CRB550": "%%130",
    "CRB600H": "%%130",
    "CRB_OLD": "%%130",
}

# Nominal design tensile strength fy (MPa) per GB 50010 / historical TJ10 & GBJ10 codes
REBAR_FY_MPA: dict[str, float] = {
    "HPB235": 210.0,
    "HPB300": 270.0,
    "HRB335": 300.0,
    "HRB400": 360.0,
    "HRB400E": 360.0,
    "HRBF400": 360.0,
    "HRB500": 435.0,
    "HRB500E": 435.0,
    "HRBF500": 435.0,
    "CRB550": 360.0,
    "CRB600H": 415.0,
    "CRB_OLD": 310.0,
}

RAW_UNICODE_REBAR_RE = re.compile(r"[Φφ∮∅Øøϕ⌀]")

_GRADE_PATTERN = r"(?:HPB235|HRB335|HPB300|HRB400E?|HRB500E?|HRBF400|HRBF500|CRB550|CRB600H|CRB_OLD|UNKNOWN)"

LEGACY_CONCRETE_APPROX: dict[int, tuple[int, str]] = {
    100: (10, "原 100# 砼 (<C10) 近似映射为标准档 C10"),
    150: (15, "原 150# 砼 (≈C13) 近似映射为标准档 C15"),
    200: (20, "原 200# 砼 (≈C18) 近似映射为标准档 C20"),
    250: (25, "原 250# 砼 (≈C23) 近似映射为标准档 C25"),
    300: (30, "原 300# 砼 (≈C28) 近似映射为标准档 C30"),
    400: (35, "原 400# 砼 (≈C38) 近似映射为标准档 C35"),
}


def parse_concrete_grade_mpa(raw_grade: str | None, override_mpa: int | None = None) -> tuple[int, dict[str, Any] | None]:
    """Parse C15..C100 or legacy 150#/200号/300号 concrete grade -> standard MPa integer + approximation notice."""
    if override_mpa is not None:
        return int(override_mpa), None
    if not raw_grade:
        return 30, {
            "item": "混凝土标号（缺省）",
            "original": "未注明",
            "applied": "C30 (默认占位)",
            "notice": "IR 未提供有效混凝土标号，暂按 C30 占位；请核对结构总说明后使用 --concrete-mpa 指定。",
        }
    s = str(raw_grade).strip()
    m_c = re.search(r"C\s*(\d{1,3})\b", s, re.I)
    if m_c:
        val = int(m_c.group(1))
        val = max(15, min(80, int(round(val / 5.0) * 5)))
        return val, None
    m_old = re.search(r"(\d{3})\s*[#号]", s)
    if m_old:
        old_num = int(m_old.group(1))
        std_mpa, note = LEGACY_CONCRETE_APPROX.get(old_num, (20, f"原 {old_num}# 砼近似映射为标准档 C20"))
        return std_mpa, {
            "item": "历史混凝土标号近似折算",
            "original": s,
            "applied": f"C{std_mpa}",
            "notice": f"{note}（前处理枚举仅接受标准 C 级，鉴定/加固复核时须按实测强度折减）。",
        }
    return 30, {
        "item": "混凝土标号（未识别）",
        "original": s,
        "applied": "C30 (默认占位)",
        "notice": f"未能识别混凝土标号 '{s}'，暂按 C30 占位。",
    }


def parse_masonry_grades(brick_str: str | None, mortar_str: str | None) -> tuple[int, int]:
    """Parse brick (MU10 / 75号砖 / 75#) and mortar (M5 / M7.5 / 50号混合砂浆 / 50#) -> (brick_mu10, mortar_m10)."""
    brick_mu10 = 100  # MU10 default
    mortar_m10 = 50   # M5.0 default
    if brick_str:
        bs = str(brick_str).strip()
        mb = re.search(r"MU\s*(\d+(?:\.\d+)?)|(\d{2,3})\s*[#号]", bs, re.I)
        if mb:
            v_b = float(mb.group(1)) if mb.group(1) else (float(mb.group(2)) / 10.0)
            brick_mu10 = int(round(v_b * 10))
    if mortar_str:
        ms = str(mortar_str).strip()
        mm = re.search(r"M\s*(\d+(?:\.\d+)?)|(\d{2,3})\s*[#号]", ms, re.I)
        if mm:
            v_m = float(mm.group(1)) if mm.group(1) else (float(mm.group(2)) / 10.0)
            mortar_m10 = int(round(v_m * 10))
    return brick_mu10, mortar_m10


def normalize_seismic_text(val: str | None) -> str:
    """Normalize Unicode Roman numerals (ⅠⅡⅢⅣ) and whitespace for seismic parameter lookup."""
    if not val:
        return ""
    trans = str.maketrans({"Ⅰ": "I", "Ⅱ": "II", "Ⅲ": "III", "Ⅳ": "IV", "ⅰ": "I", "ⅱ": "II", "ⅲ": "III", "ⅳ": "IV"})
    return str(val).strip().translate(trans)


def parse_rebar_area_mm2(spec: str | None, width_mm: float = 1000.0) -> dict[str, Any]:
    """
    Parse an IR rebar specification string into exact steel cross-sectional area As (mm^2)
    and nominal tensile force fy*As (kN).

    Supports:
    - Discrete counts: '4HRB400-20', '16HRB400-25 6/6/4', '2HRB400-20+2HRB400-22', '2HRB400-22/4HRB400-25'
    - Spaced slab/stirrup bars (per `width_mm`, default 1000mm strip): 'HRB400-10@150', 'HPB235-8@200'
    - Multi-term combinations separated by '+' or '/' (for mixed diameters, NOT row counts like '6/4').

    Returns dict: {area_mm2, fy_mpa, capacity_kn, bars: [(grade, count_or_per_m, diam_mm, is_spaced)]}.
    """
    if not spec:
        return {"area_mm2": 0.0, "fy_mpa": 0.0, "capacity_kn": 0.0, "bars": []}

    s = str(spec).strip()
    # Strip trailing row distribution like " 6/6/4" after canonical count "16HRB400-25 6/6/4"
    s_clean = re.sub(r"\s+\d+(?:/\d+){1,3}\b", "", s)
    # Canonicalize prefix slash counts like "6/6/4HRB400-25" -> "16HRB400-25"
    s_clean = re.sub(
        rf"(?<![\d@/-])(\d+(?:/\d+){{1,3}})({_GRADE_PATTERN})-(\d+)(?![@\d])",
        lambda m: f"{sum(int(x) for x in m.group(1).split('/'))}{m.group(2)}-{m.group(3)}",
        s_clean,
    )

    total_area = 0.0
    total_cap_kn = 0.0
    has_unknown_fy = False
    bars: list[dict[str, Any]] = []

    # 1. Spaced bars: e.g. HRB400-10@150 or HPB235-8@100/200
    for m in re.finditer(rf"({_GRADE_PATTERN})-(\d+)@(\d+)(?:/(\d+))?", s_clean):
        grade = m.group(1)
        d = float(m.group(2))
        sp = float(m.group(3))  # Use dense spacing when dual-spaced
        n_bars = width_mm / max(sp, 1.0)
        area = n_bars * (math.pi * 0.25 * d * d)
        fy = REBAR_FY_MPA.get(grade)
        total_area += area
        if fy is None:
            has_unknown_fy = True
        else:
            total_cap_kn += area * fy / 1000.0
        bars.append({
            "grade": grade,
            "count": round(n_bars, 3),
            "diam_mm": int(d),
            "diameter_mm": int(d),
            "area_mm2": round(area, 2),
            "spacing_mm": int(sp),
            "is_spaced": True,
        })

    # Remove spaced matches before parsing discrete counts
    s_rem = re.sub(rf"({_GRADE_PATTERN})-(\d+)@(\d+)(?:/(\d+))?", "", s_clean)

    # 2. Discrete counts: e.g. 4HRB400-20, 2HRB400-18
    for m in re.finditer(rf"(\d+)x?({_GRADE_PATTERN})-(\d+)", s_rem):
        cnt = int(m.group(1))
        grade = m.group(2)
        d = float(m.group(3))
        area = cnt * (math.pi * 0.25 * d * d)
        fy = REBAR_FY_MPA.get(grade)
        total_area += area
        if fy is None:
            has_unknown_fy = True
        else:
            total_cap_kn += area * fy / 1000.0
        bars.append({
            "grade": grade,
            "count": cnt,
            "diam_mm": int(d),
            "diameter_mm": int(d),
            "area_mm2": round(area, 2),
            "spacing_mm": None,
            "is_spaced": False,
        })

    if total_area <= 1e-6:
        return {"area_mm2": 0.0, "fy_mpa": None, "capacity_kn": None, "bars": bars}
    if has_unknown_fy:
        return {"area_mm2": round(total_area, 2), "fy_mpa": None, "capacity_kn": None, "bars": bars}
    eff_fy = total_cap_kn * 1000.0 / total_area
    return {
        "area_mm2": round(total_area, 2),
        "fy_mpa": round(eff_fy, 1),
        "capacity_kn": round(total_cap_kn, 2),
        "bars": bars,
    }
