#!/usr/bin/env python3
"""
Single Source of Truth (SSOT) loader for Company Layer & Linetype Standard.

Reads `.agents/skills/arch-scan-to-cad/references/layer-standard.json` dynamically so
`render_dxf.py`, `audit_dxf.py`, `check_capacity_gap.py`, and `import_legacy_dxf.py`
never drift apart. Includes a minimal embedded fallback when executed standalone.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_JSON_CANDIDATES = [
    Path(__file__).resolve().parents[2] / ".agents" / "skills" / "arch-scan-to-cad" / "references" / "layer-standard.json",
    Path.cwd() / ".agents" / "skills" / "arch-scan-to-cad" / "references" / "layer-standard.json",
]

_FALLBACK_LINETYPES: list[tuple[str, str, list[float]]] = [
    ("DOTE", "Company Axis Centerline ____ . ____ . ____", [2.42, 2.0, -0.2, 0.02, -0.2]),
    ("DASHED", "Company Structural Beam Dashed __ __ __", [0.75, 0.5, -0.25]),
    ("DASH", "Company Fine Dashed _ _ _", [0.35, 0.25, -0.1]),
]

_FALLBACK_LAYERS: list[tuple[str, int, str, int, bool]] = [
    ("AXIS", 9, "DOTE", 13, True),
    ("AXIS_NUM", 7, "Continuous", 18, True),
    ("AXIS_TEXT", 7, "Continuous", 18, True),
    ("AXIS_DIM", 3, "Continuous", 18, True),
    ("COLU", 7, "Continuous", 30, True),
    ("COLU_HATCH", 253, "Continuous", 9, True),
    ("COLU_TH", 7, "Continuous", 30, True),
    ("COLU_TH_HATCH", 253, "Continuous", 9, True),
    ("COLU_GZ", 6, "Continuous", 30, True),
    ("COLU_DIM", 3, "Continuous", 18, True),
    ("COLU_TEXT", 7, "Continuous", 18, True),
    ("WALL", 2, "Continuous", 30, True),
    ("WALL_HATCH", 253, "Continuous", 9, True),
    ("WALL_HOLE", 7, "Continuous", 18, True),
    ("WALL_BEAM", 6, "Continuous", 25, True),
    ("WALL_PART", 8, "DASH", 18, True),
    ("BEAM", 4, "DASHED", 25, True),
    ("BEAM_CON", 4, "Continuous", 25, True),
    ("BEAM_SE", 144, "DASHED", 20, True),
    ("BEAM_SE_CON", 144, "Continuous", 20, True),
    ("BEAM_CONC_TEXT", 3, "Continuous", 18, True),
    ("BEAM_INSITU_TEXT", 2, "Continuous", 18, True),
    ("BEAM_ADD", 1, "Continuous", 35, True),
    ("BEAM_ADD_TEXT", 1, "Continuous", 18, True),
    ("FLOOR", 7, "Continuous", 20, True),
    ("FLOOR_DIM", 80, "Continuous", 18, True),
    ("FLOOR_HATCH", 253, "Continuous", 9, True),
    ("FLOOR_HOLE", 7, "Continuous", 25, True),
    ("FLOOR_HOLE_HATCH", 253, "Continuous", 9, True),
    ("FLOOR_HOLE_DIM", 110, "Continuous", 18, True),
    ("FLOOR_TEXT", 7, "Continuous", 18, True),
    ("SLAB_REIN_BOT", 6, "Continuous", 40, True),
    ("SLAB_REIN_TOP", 1, "Continuous", 40, True),
    ("SLAB_BOT_TEXT", 6, "Continuous", 18, True),
    ("SLAB_TOP_TEXT", 3, "Continuous", 18, True),
    ("SLAB_TOP_LEN", 2, "Continuous", 18, True),
    ("SLAB_TAG", 4, "Continuous", 18, True),
    ("SLAB_YKB", 150, "DASHED", 20, True),
    ("BASE", 7, "Continuous", 25, True),
    ("BASE_BEAM", 4, "DASHED", 25, True),
    ("BASE_DIM", 3, "Continuous", 18, True),
    ("BASE_TEXT", 7, "Continuous", 18, True),
    ("CAP", 50, "Continuous", 25, True),
    ("CAP_TEXT", 7, "Continuous", 18, True),
    ("PILE", 134, "Continuous", 25, True),
    ("PILE_AXIS", 210, "DOTE", 13, True),
    ("FND_RAFT", 8, "DASH", 20, True),
    ("DETL", 7, "Continuous", 30, True),
    ("DETL_AXIS", 200, "DOTE", 13, True),
    ("DETL_HATCH", 253, "Continuous", 9, True),
    ("REIN", 1, "Continuous", 40, True),
    ("DETL_DIM", 3, "Continuous", 18, True),
    ("DETL_TEXT", 7, "Continuous", 18, True),
    ("TITL", 7, "Continuous", 35, True),
    ("CGB", 7, "Continuous", 18, True),
    ("TAB", 83, "Continuous", 18, True),
    ("TEXT", 7, "Continuous", 18, True),
    ("INDX", 3, "Continuous", 18, True),
    ("PUB_TBOX", 7, "Continuous", 35, True),
    ("CHECK_REVIEW", 1, "Continuous", 25, False),
    ("CHECK_ARCH_DIFF", 30, "Continuous", 25, False),
    ("CHECK_ORIG_TAG", 9, "Continuous", 13, False),
    ("REF_UNDERLAY", 8, "Continuous", 13, False),
]


def load_layer_standard_raw() -> dict[str, Any] | None:
    for p in _JSON_CANDIDATES:
        if p.is_file():
            return json.loads(p.read_text(encoding="utf-8"))
    return None


def _build_constants() -> tuple[list[tuple[str, int, str, int, bool]], list[tuple[str, str, list[float]]], dict[str, float]]:
    raw = load_layer_standard_raw()
    if not raw:
        lt_lens = {name: float(pat[0]) for name, _, pat in _FALLBACK_LINETYPES}
        return list(_FALLBACK_LAYERS), list(_FALLBACK_LINETYPES), lt_lens

    linetypes: list[tuple[str, str, list[float]]] = []
    lt_lens: dict[str, float] = {}
    for name, spec in (raw.get("linetypes") or {}).items():
        pat = [float(x) for x in spec["pattern"]]
        linetypes.append((str(name), str(spec.get("desc") or spec.get("description") or name), pat))
        lt_lens[str(name)] = float(pat[0])

    layers: list[tuple[str, int, str, int, bool]] = []
    raw_layers = raw.get("layers")
    if isinstance(raw_layers, dict):
        for name, spec in raw_layers.items():
            layers.append((
                str(name),
                int(spec["color"]),
                str(spec["linetype"]),
                int(spec.get("lw", spec.get("lineweight", 18))),
                bool(spec.get("plot", True)),
            ))
    elif isinstance(raw_layers, list):
        for spec in raw_layers:
            if not isinstance(spec, dict) or not spec.get("name"):
                continue
            layers.append((
                str(spec["name"]),
                int(spec["color"]),
                str(spec["linetype"]),
                int(spec.get("lw", spec.get("lineweight", 18))),
                bool(spec.get("plot", True)),
            ))
    return layers, linetypes, lt_lens


STANDARD_LAYERS, COMPANY_LINETYPES, EXPECTED_LINETYPE_LENGTHS = _build_constants()
STANDARD_LAYER_NAMES: set[str] = {row[0] for row in STANDARD_LAYERS}

DEPRECATED_LAYERS: set[str] = {
    "BEAM_TEXT", "SLAB_TEXT", "PUB_TEXT", "PUB_DIM", "WALL_OPEN", "SLAB_EDGE",
    "SLAB_HATCH", "FND_STRIP", "FND_ISO", "FND_PILE", "FND_BEAM", "FND_TEXT",
}
OUTLINE_ONLY_LAYERS: set[str] = {"COLU", "COLU_TH", "COLU_GZ", "WALL"}
BYLAYER_HATCH_LAYERS: set[str] = {
    "COLU_HATCH", "COLU_TH_HATCH", "WALL_HATCH", "FLOOR_HATCH",
    "FLOOR_HOLE_HATCH", "DETL_HATCH", "REIN",
}
BEAM_GEOM_LAYERS: set[str] = {"BEAM", "BEAM_CON", "BEAM_SE", "BEAM_SE_CON"}
SLAB_TEXT_LAYERS: set[str] = {"SLAB_BOT_TEXT", "SLAB_TOP_TEXT", "SLAB_TOP_LEN", "SLAB_TAG", "FLOOR_TEXT"}
