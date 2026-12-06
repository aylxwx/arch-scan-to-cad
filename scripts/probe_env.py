#!/usr/bin/env python3
"""
probe_env.py — 四路线三维建模跨设备环境自检与本地 API 签名探测器（零硬编码路径）

功能：
1. 自动探测当前机器对四条建模路线的就绪状态：
   - 路线 1：yjk-database 离线 .ydb 生成与 0mm 几何反演校验环境
   - 路线 2：外部直驱（YJK 9.0 MCP / yjk_api direct_pipe，或 PKPM APIPyInterface .jws）
   - 路线 3：接入 PKPM Agent（PKPM 2027R1.0-64+ 内置 Ribbon/PythonEnv/PKPMMCP/Base.py）
   - 路线 4：接入 YJK Agent（Y-Agent 1.0 + YJK 9.0 bridge 双模脚本）
2. 支持 `--dump-pkpm-api <out.json>`：当检测到本机装有 PKPM 2027R1+ 时，使用 Python `ast`
   只读提取 `PKPMMCP/Base.py` 全部公开类与函数真实签名（彻底杜绝盲猜未公开接口）。
3. 严守 AGENTS.md 跨设备规范：优先读取 `.env` 与环境变量，自动遍历可用盘符与注册表，零单机硬编码。
"""

from __future__ import annotations

import argparse
import ast
import ctypes
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent


def _load_dotenv(dotenv_path: Path) -> dict[str, str]:
    env_map: dict[str, str] = {}
    if not dotenv_path.is_file():
        return env_map
    for raw_line in dotenv_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            env_map[k] = v
    return env_map


def _list_windows_drives() -> list[Path]:
    if os.name != "nt":
        return []
    drives: list[Path] = []
    bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    for i in range(26):
        if bitmask & (1 << i):
            letter = chr(ord("A") + i)
            p = Path(f"{letter}:/")
            # 仅扫描本地固定磁盘 (DRIVE_FIXED == 3)
            dtype = ctypes.windll.kernel32.GetDriveTypeW(f"{letter}:\\")
            if dtype == 3:
                drives.append(p)
    return drives


def _discover_software_dirs(env_cfg: dict[str, str]) -> dict[str, list[Path]]:
    yjk_dirs: list[Path] = []
    pkpm_dirs: list[Path] = []
    yjk_agent_dirs: list[Path] = []

    def add_unique(bucket: list[Path], cand: Path) -> None:
        try:
            resolved = cand.resolve()
        except OSError:
            resolved = cand
        if resolved.is_dir() and resolved not in bucket:
            bucket.append(resolved)

    for key, bucket in (
        ("YJK_HOME", yjk_dirs),
        ("PKPM_HOME", pkpm_dirs),
        ("YJK_AGENT_HOME", yjk_agent_dirs),
    ):
        val = os.environ.get(key) or env_cfg.get(key)
        if val:
            add_unique(bucket, Path(val))

    for drv in _list_windows_drives():
        for root_cand in (drv, drv / "Program Files", drv / "Program Files (x86)"):
            if not root_cand.is_dir():
                continue
            try:
                children = list(root_cand.iterdir())
            except OSError:
                continue
            for ch in children:
                if not ch.is_dir():
                    continue
                low = ch.name.lower()
                if "yjks" in low or low.startswith("yjk"):
                    if (ch / "YJKS.exe").is_file():
                        add_unique(yjk_dirs, ch)
                    try:
                        for sub in ch.iterdir():
                            if sub.is_dir() and (sub / "YJKS.exe").is_file():
                                add_unique(yjk_dirs, sub)
                    except OSError:
                        pass
                if "yjkagent" in low or "y-agent" in low:
                    add_unique(yjk_agent_dirs, ch)
                if "pkpm" in low:
                    add_unique(pkpm_dirs, ch)
                    try:
                        for sub in ch.iterdir():
                            if sub.is_dir() and ((sub / "Ribbon").is_dir() or (sub / "CFGPKPM").is_dir() or "202" in sub.name):
                                add_unique(pkpm_dirs, sub)
                    except OSError:
                        pass

    return {
        "yjk_dirs": yjk_dirs,
        "pkpm_dirs": pkpm_dirs,
        "yjk_agent_dirs": yjk_agent_dirs,
    }


def _inspect_yjk_install(yjk_dir: Path) -> dict[str, Any]:
    name = yjk_dir.name
    is_v9_plus = any(tag in name for tag in ("_9_", "9.0", "9_0", "V9", "v9", "_10_"))
    pipe_dll = yjk_dir / "iADesignTools" / "YjkStructureToolsPipe.dll"
    py_sdk_dir = yjk_dir / "PyYJKS"
    embedded_py = list(yjk_dir.glob("Python*/python.exe"))
    if not is_v9_plus and pipe_dll.is_file():
        is_v9_plus = True
    return {
        "path": str(yjk_dir),
        "name": name,
        "is_v9_plus": is_v9_plus,
        "has_yjks_exe": (yjk_dir / "YJKS.exe").is_file(),
        "has_pipe_dll": pipe_dll.is_file(),
        "pipe_dll_size": pipe_dll.stat().st_size if pipe_dll.is_file() else None,
        "has_py_yjks_sdk": py_sdk_dir.is_dir(),
        "embedded_python": [str(p) for p in embedded_py],
    }


def _find_bounded(root: Path, rel_patterns: list[tuple[str, ...]], max_depth: int = 3) -> list[Path]:
    """Bounded-depth file search preventing multi-minute hangs on large install directories."""
    hits: list[Path] = []
    if not root.is_dir():
        return hits

    def _walk(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        for parts in rel_patterns:
            cand = cur.joinpath(*parts)
            if cand.is_file():
                hits.append(cand)
        if depth == max_depth:
            return
        try:
            for ch in cur.iterdir():
                if ch.is_dir() and not ch.name.startswith("."):
                    _walk(ch, depth + 1)
        except OSError:
            pass

    _walk(root, 0)
    return hits


def _inspect_pkpm_install(pkpm_dir: Path) -> dict[str, Any]:
    base_py_cands = _find_bounded(pkpm_dir, [("PKPMMCP", "Base.py")], max_depth=3)
    api_py_cands = _find_bounded(pkpm_dir, [("APIPyInterface.py",), ("APIPyInterface.pyd",)], max_depth=3)
    if not api_py_cands:
        # 匹配带 Python 版本后缀的 APIPyInterface*.pyd（限 3 层）
        for depth_pat in ("APIPyInterface*.pyd", "*/APIPyInterface*.pyd", "*/*/APIPyInterface*.pyd"):
            api_py_cands.extend(pkpm_dir.glob(depth_pat))
            if api_py_cands:
                break
    jwscycle_cands = _find_bounded(pkpm_dir, [("JWSCYCLE.exe",)], max_depth=3)
    return {
        "path": str(pkpm_dir),
        "name": pkpm_dir.name,
        "has_pkpm_mcp_base_py": len(base_py_cands) > 0,
        "pkpm_mcp_base_py": str(base_py_cands[0]) if base_py_cands else None,
        "has_api_py_interface": len(api_py_cands) > 0,
        "api_py_interface": str(api_py_cands[0]) if api_py_cands else None,
        "has_jwscycle": len(jwscycle_cands) > 0,
    }


def _check_python312_and_yjk_api(env_cfg: dict[str, str]) -> dict[str, Any]:
    explicit_py = os.environ.get("YJK_PYTHON312_EXE") or env_cfg.get("YJK_PYTHON312_EXE")
    py312_exe: str | None = None
    if explicit_py and Path(explicit_py).is_file():
        py312_exe = explicit_py
    elif sys.version_info[:2] == (3, 12):
        py312_exe = sys.executable
    else:
        for cmd in (["py", "-3.12", "-c", "import sys; print(sys.executable)"], ["uv", "python", "find", "3.12"]):
            try:
                res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
                if res.returncode == 0 and res.stdout.strip():
                    cand = res.stdout.strip().splitlines()[-1].strip()
                    if Path(cand).is_file():
                        py312_exe = cand
                        break
            except Exception:
                pass

    yjk_api_installed = False
    config_alias_ok = False
    if py312_exe:
        probe_code = (
            "import json, pathlib, yjk_api; "
            "cfg_p = pathlib.Path(yjk_api.__file__).parent / 'config.json'; "
            "cfg = json.loads(cfg_p.read_text(encoding='utf-8')) if cfg_p.is_file() else {}; "
            "pipes = cfg.get('pipes', cfg); "
            "print(json.dumps({'installed': True, 'has_yjk_structure_key': 'yjk-structure' in str(pipes)}))"
        )
        try:
            res = subprocess.run([py312_exe, "-c", probe_code], capture_output=True, text=True, timeout=5)
            if res.returncode == 0 and res.stdout.strip():
                info = json.loads(res.stdout.strip().splitlines()[-1])
                yjk_api_installed = bool(info.get("installed"))
                config_alias_ok = bool(info.get("has_yjk_structure_key"))
        except Exception:
            pass

    return {
        "current_python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "python312_exe": py312_exe,
        "yjk_api_installed": yjk_api_installed,
        "yjk_api_config_alias_ready": config_alias_ok,
    }


def _check_running_processes() -> dict[str, bool]:
    if os.name != "nt":
        return {"yjks_running": False, "yjk_agent_running": False, "pkpm_running": False}
    try:
        res = subprocess.run(["tasklist", "/NH"], capture_output=True, text=True, errors="ignore", timeout=5)
        txt = res.stdout.lower()
        return {
            "yjks_running": "yjks.exe" in txt,
            "yjk_agent_running": "yjkagent" in txt or "y-agent" in txt,
            "pkpm_running": "pkpm" in txt or "pmsap" in txt,
        }
    except Exception:
        return {"yjks_running": False, "yjk_agent_running": False, "pkpm_running": False}


def dump_pkpm_base_py_signatures(base_py_path: Path) -> dict[str, Any]:
    """只读 AST 解析 PKPM 2027R1+ 内置 PKPMMCP/Base.py 的真实类与方法签名。"""
    raw_bytes = base_py_path.read_bytes()
    src = None
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            src = raw_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if src is None:
        src = raw_bytes.decode("utf-8", errors="ignore")
    tree = ast.parse(src, filename=str(base_py_path))
    classes: list[dict[str, Any]] = []
    functions: list[dict[str, Any]] = []

    def fmt_args(a: ast.arguments) -> list[str]:
        names = [arg.arg for arg in a.args]
        if a.vararg:
            names.append(f"*{a.vararg.arg}")
        for kw in a.kwonlyargs:
            names.append(f"{kw.arg}=")
        if a.kwarg:
            names.append(f"**{a.kwarg.arg}")
        return names

    for node in tree.body:
        if isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            methods = []
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and not item.name.startswith("_"):
                    methods.append({
                        "name": item.name,
                        "args": fmt_args(item.args),
                        "is_async": isinstance(item, ast.AsyncFunctionDef),
                        "doc": (ast.get_docstring(item) or "")[:200],
                    })
            classes.append({"class": node.name, "methods": methods})
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("_"):
            functions.append({
                "name": node.name,
                "args": fmt_args(node.args),
                "is_async": isinstance(node, ast.AsyncFunctionDef),
                "doc": (ast.get_docstring(node) or "")[:200],
            })

    return {
        "source_file": str(base_py_path),
        "class_count": len(classes),
        "function_count": len(functions),
        "classes": classes,
        "functions": functions,
    }


def probe_environment() -> dict[str, Any]:
    env_cfg = _load_dotenv(REPO_ROOT / ".env")
    sw = _discover_software_dirs(env_cfg)
    yjk_list = [_inspect_yjk_install(p) for p in sw["yjk_dirs"]]
    pkpm_list = [_inspect_pkpm_install(p) for p in sw["pkpm_dirs"]]
    py_info = _check_python312_and_yjk_api(env_cfg)
    procs = _check_running_processes()

    zlib_tpl = REPO_ROOT / ".agents" / "skills" / "yjk-database" / "assets" / "mini.ydb.zlib"
    local_tpl = REPO_ROOT / "data" / "ydb_refs" / "mini.ydb"
    route1_ready = zlib_tpl.is_file() or local_tpl.is_file()

    has_yjk9 = any(item["is_v9_plus"] for item in yjk_list)
    has_pkpm_sdk = any(item["has_api_py_interface"] for item in pkpm_list)
    has_pkpm_mcp = any(item["has_pkpm_mcp_base_py"] for item in pkpm_list)

    routes = {
        "route_1_ydb_offline": {
            "ready": route1_ready,
            "summary": "就绪（零外部软件依赖，离线生成 .ydb + 0mm 偏心反演硬校验，YJK 各版本与 PKPM 均可导入）"
            if route1_ready else "缺少 mini.ydb 基准模板",
        },
        "route_2_direct_mcp_or_sdk": {
            "ready_yjk9_mcp": bool(has_yjk9 and py_info["python312_exe"] and py_info["yjk_api_installed"]),
            "ready_pkpm_sdk": has_pkpm_sdk,
            "pipe_conflict_warning": bool(procs["yjks_running"] and procs["yjk_agent_running"]),
            "summary": (
                "YJK 9.0 外部直连需：YJK 9.0+ 已启动并打开空工程、关闭 YJK Agent 面板防管道抢占、CPython 3.12 安装 yjk_api；"
                "PKPM 外部直连需：本机安装含 APIPyInterface 的 PKPM。"
            ),
        },
        "route_3_pkpm_agent": {
            "ready": has_pkpm_mcp,
            "summary": "已检测到 PKPM 2027R1+ PKPMMCP/Base.py，可提取真实函数表并生成 PKPM Agent 插件"
            if has_pkpm_mcp else "当前机器未检测到 PKPM 2027R1.0-64+ 的 PKPMMCP/Base.py（可在目标测试机运行 --dump-pkpm-api 提取）",
        },
        "route_4_yjk_agent": {
            "ready_script_gen": True,
            "ready_live_exec": has_yjk9,
            "summary": "可随时由 yjk_api_driver.py 导出 YJK Agent 内部 bridge 模式一键建模脚本（需在 YJK 9.0 + Y-Agent 内执行）",
        },
    }

    return {
        "python_and_yjk_api": py_info,
        "running_processes": procs,
        "yjk_installations": yjk_list,
        "pkpm_installations": pkpm_list,
        "routes_readiness": routes,
    }


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="探测四条三维建模路线的本机软件与 SDK 就绪状态")
    parser.add_argument("--json", action="store_true", help="输出完整 JSON 探测报告")
    parser.add_argument("--dump-pkpm-api", type=str, default=None, help="若检测到 PKPMMCP/Base.py，将其公开 API 签名导出至指定 JSON")
    args = parser.parse_args()

    report = probe_environment()

    if args.dump_pkpm_api:
        base_paths = [p["pkpm_mcp_base_py"] for p in report["pkpm_installations"] if p.get("pkpm_mcp_base_py")]
        if not base_paths:
            print("[WARN] 当前机器未检测到 PKPM 2027R1+ 的 PKPMMCP/Base.py，无法导出签名。", file=sys.stderr)
            sys.exit(2)
        sig_data = dump_pkpm_base_py_signatures(Path(base_paths[0]))
        out_p = Path(args.dump_pkpm_api)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(sig_data, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 已提取 PKPMMCP/Base.py 真实接口签名 -> {out_p}（共 {sig_data['class_count']} 个类，{sig_data['function_count']} 个顶层函数）")
        return

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return

    print("# 四路线三维结构建模环境探测报告\n")
    py = report["python_and_yjk_api"]
    print(f"- 当前 Python：`{py['current_python']}` | CPython 3.12 路径：`{py['python312_exe'] or '未检出'}`")
    print(f"- `yjk_api` (9.0) 已安装：`{py['yjk_api_installed']}` | `config.json` 管道别名就绪：`{py['yjk_api_config_alias_ready']}`")
    print(f"- 检出 YJK 安装数：`{len(report['yjk_installations'])}`（含 9.0+：`{any(x['is_v9_plus'] for x in report['yjk_installations'])}`）")
    print(f"- 检出 PKPM 安装数：`{len(report['pkpm_installations'])}`（含 2027R1+ PKPMMCP：`{any(x['has_pkpm_mcp_base_py'] for x in report['pkpm_installations'])}`）\n")
    for r_key, r_info in report["routes_readiness"].items():
        print(f"- **{r_key}**：{r_info['summary']}")


if __name__ == "__main__":
    main()
