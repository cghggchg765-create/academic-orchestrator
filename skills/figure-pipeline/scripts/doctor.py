#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure-pipeline 自检：registry 契约、入口、宿主可达性、依赖与环境。

用法：
    python doctor.py            # 常规检查
    python doctor.py --deep     # 额外探测 Graphviz / drawio / image2ppt / 后端
    python doctor.py --json     # 机器可读
    python doctor.py --strict   # WARN 也返回非零
退出码：0 = 无 FAIL；1 = 有 FAIL（--strict 时含 WARN）。

schema 2.0：skills[] 带 id/slot/stage/name/path/entry/role/best_at/...，
routes[] 把意图映射到 primary/aux/next。path/entry 支持 $SKILLS_ROOT/<name>
占位，由 _roots.resolve_entry 在多根下运行时解析，registry 不写死本机路径。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import winreg  # Windows 专用；非 Windows 时 Visio 检测直接判否
except ImportError:  # pragma: no cover - 平台分支
    winreg = None  # type: ignore[assignment]

SKILL_DIR = Path(__file__).resolve().parents[1]
REGISTRY = SKILL_DIR / "registry.json"

# 可移植路径解析：不硬编码本机绝对路径，改为在多根下运行时解析。
sys.path.insert(0, str(SKILL_DIR / "scripts"))
try:
    from _roots import (in_host_roots,  # noqa: E402
                        resolve_entry, skill_roots as _skill_roots)
except ImportError:  # 单独拷贝脚本时降级
    def resolve_entry(raw):
        p = Path(os.path.expanduser(os.path.expandvars(str(raw or ""))))
        return p if p.exists() else None

    def _skill_roots():
        return [Path.home() / ".zcode" / "skills", Path.home() / ".agents" / "skills"]

    def in_host_roots(path):
        p = Path(os.path.expanduser(str(path))).resolve()
        for root in _skill_roots():
            r = Path(root).resolve()
            if p == r or r in p.parents:
                return True
        return False

STAGE_ORDER = ["S0", "S1", "S2", "S2b", "S3", "S4"]
# S3R / S5 是复合生产/候选生产扩展位：被 routes 直接选中，不作为流水线阶段，
# 但 stage 字段仍须落在 STAGE_ORDER 内（它们的产出属于 S3 阶段）。
ROLES = {"decide", "produce", "audit", "convert", "structure", "rebuild"}
SKILL_FIELDS = ["id", "slot", "stage", "name", "path", "entry", "role",
                "best_at", "inputs", "outputs", "not_for", "done_when", "fallback"]
ROUTE_FIELDS = ["id", "intent", "keywords", "primary"]

DEP_MAP = {
    "scipilot-figure-skill": ["matplotlib", "seaborn", "plotly", "pandas", "scipy", "PIL"],
    "scientific-figure-making": ["matplotlib", "numpy", "pandas"],
    "nature-figure": ["fitz"],
    "nature-image2ppt": ["pypdfium2", "PIL", "yaml", "openai"],
    "drawio-skill": [],
    "visio-image-rebuilder": [],
}
# 模块名 → pip 包名。find_spec 看 import 名，pip 装的是分发名，两者不一致时
# 直接照模块名装必然失败——子 Agent 报"缺 plotly/fitz"却无法修复，根因在此。
MODULE_TO_PIP = {
    "PIL": "Pillow",
    "fitz": "PyMuPDF",
    "yaml": "PyYAML",
    "sklearn": "scikit-learn",
    "cv2": "opencv-python",
}


def add(rows: list[dict], level: str, item: str, detail: str) -> None:
    rows.append({"level": level, "item": item, "detail": detail})


def exe_path(candidate: str | None) -> Path | None:
    """把可执行文件候选解析成绝对路径下的普通文件；否则返回 None。

    只接受绝对路径，避免 subprocess 通过当前目录解析裸文件名（CWD 劫持）。
    """
    if not candidate:
        return None
    path = Path(candidate)
    if not path.is_absolute():
        return None
    try:
        return path if path.is_file() else None
    except OSError:
        return None


def run(args: list[str], cwd: Path | None = None, timeout: int = 120,
        env_path: Path | None = None) -> subprocess.CompletedProcess:
    """统一的外部命令入口：参数列表 + shell=False，不做字符串拼接。"""
    env = None
    if env_path:
        env = os.environ.copy()
        env["PATH"] = str(env_path) + ";" + env.get("PATH", "")
    return subprocess.run(
        args, cwd=str(cwd) if cwd else None, capture_output=True, env=env,
        text=True, encoding="utf-8", errors="replace", timeout=timeout, shell=False,
    )


def read_frontmatter_name(skill_md: Path) -> str:
    try:
        text = skill_md.read_text(encoding="utf-8")
    except Exception:
        return ""
    match = re.match(r"---\s*\n(.*?)\n---", text, re.S)
    if not match:
        return ""
    for line in match.group(1).splitlines():
        if line.strip().startswith("name:"):
            return line.split(":", 1)[1].strip().strip("\"'")
    return ""


def has_visio_registration() -> bool:
    if winreg is None:
        return False
    try:
        winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, r"Visio.Application")
        return True
    except OSError:
        return False


def summarize_deep(raw: str) -> str:
    try:
        data = json.loads(raw)
    except Exception:
        return raw.strip()[:200]
    keep: dict[str, object] = {}
    if "ok" in data:
        keep["ok"] = data["ok"]
    for key in ("python", "drawio", "graphviz", "ocr", "renderer", "powerpoint", "local_cli"):
        value = data.get(key)
        if isinstance(value, dict):
            keep[key] = value.get("status") or value.get("ok") or "present"
        elif value is not None:
            keep[key] = value if isinstance(value, (str, int, bool)) else "present"
    return json.dumps(keep, ensure_ascii=False) if keep else "ok"


def check_registry_schema(registry: dict, rows: list[dict]) -> bool:
    ok = True
    if registry.get("schema_version") not in (None, "1.0", "2.0"):
        add(rows, "FAIL", "schema", f"schema_version={registry.get('schema_version')!r} 不受支持")
        ok = False
    stage_order = registry.get("stage_order")
    if not isinstance(stage_order, list):
        add(rows, "FAIL", "schema", "缺少 stage_order")
        ok = False
    elif stage_order != STAGE_ORDER:
        add(rows, "FAIL", "schema", f"stage_order={stage_order}，应为 {STAGE_ORDER}")
        ok = False
    skills = registry.get("skills", [])
    if not isinstance(skills, list) or not skills:
        add(rows, "FAIL", "schema", "skills 为空")
        return False

    ids: set[str] = set()
    names: set[str] = set()
    slots: set[str] = set()
    for item in skills:
        for field in SKILL_FIELDS:
            if field not in item:
                add(rows, "FAIL", "schema", f"{item.get('name', '?')} 缺少字段 {field}")
                ok = False
        sid = str(item.get("id") or "")
        name = str(item.get("name") or "")
        if not sid:
            add(rows, "FAIL", "schema", f"{name or '?'} 缺少 id")
            ok = False
        elif sid in ids:
            add(rows, "FAIL", "schema", f"技能 id 重复: {sid}")
            ok = False
        ids.add(sid)
        if not name:
            add(rows, "FAIL", "schema", f"{sid or '?'} 缺少 name")
            ok = False
        elif name in names:
            add(rows, "FAIL", "schema", f"技能名重复: {name}")
            ok = False
        names.add(name)
        if item.get("stage") not in STAGE_ORDER:
            add(rows, "FAIL", "schema", f"{name} stage={item.get('stage')} 不在允许值 {STAGE_ORDER}")
            ok = False
        if item.get("role") not in ROLES:
            add(rows, "FAIL", "schema", f"{name} role={item.get('role')!r} 不在 {sorted(ROLES)}")
            ok = False
        if not item.get("best_at"):
            add(rows, "FAIL", "schema", f"{name} best_at 为空")
            ok = False
        if item.get("slot") != item.get("id"):
            add(rows, "WARN", "schema", f"{name} slot={item.get('slot')} 与 id={item.get('id')} 不一致")
        slot = str(item.get("slot") or "")
        if slot in slots:
            add(rows, "FAIL", "schema", f"slot 重复: {slot}")
            ok = False
        slots.add(slot)

    routes = registry.get("routes", [])
    if not isinstance(routes, list) or not routes:
        add(rows, "FAIL", "schema", "routes 为空（单入口路由不可用）")
        ok = False
    else:
        route_ids: set[str] = set()
        for route in routes:
            rid = str(route.get("id") or "")
            for field in ROUTE_FIELDS:
                if not route.get(field):
                    add(rows, "FAIL", "schema", f"route {rid or '?'} 缺少字段 {field}")
                    ok = False
            if rid in route_ids:
                add(rows, "FAIL", "schema", f"route id 重复: {rid}")
                ok = False
            route_ids.add(rid)
            primary = route.get("primary")
            if primary not in ids:
                add(rows, "FAIL", "schema", f"route {rid}: primary {primary} 未在 skills 登记")
                ok = False
            for aux in list(route.get("aux", [])) + list(route.get("next", [])):
                if aux not in ids:
                    add(rows, "FAIL", "schema", f"route {rid}: 引用 {aux} 未在 skills 登记")
                    ok = False
    if ok:
        count = len(routes) if isinstance(routes, list) else 0
        add(rows, "PASS", "schema", f"{len(skills)} 个技能、{count} 条路由，字段齐全")
    return ok


def check_skill(item: dict, rows: list[dict]) -> None:
    name = str(item.get("name") or "?")
    # 可移植解析：registry 写 $SKILLS_ROOT/<name> 或相对路径，运行时在多根下解析。
    path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{name}")
    entry = resolve_entry(item.get("entry")) if item.get("entry") else None
    # entry 常写成 $SKILLS_ROOT/<name>/SKILL.md：其父目录可能因仓库布局
    # （<repo>/skills/<name>）与 path 解析结果不同，失败时回退到 path/SKILL.md。
    if (entry is None or not entry.exists()) and path is not None:
        entry = path / "SKILL.md"
    if path is None:
        add(rows, "FAIL", name,
            f"未找到技能目录（查找根: {', '.join(str(r) for r in _skill_roots()[:3])}…）")
        return
    if entry is None or not entry.exists():
        add(rows, "FAIL", name, f"entry 不存在: {item.get('entry')}")
        return

    actual = read_frontmatter_name(entry)
    if actual != name:
        add(rows, "FAIL", name, f"entry name={actual!r} 与注册名不一致")
    elif in_host_roots(entry):
        add(rows, "PASS", name, "入口与 name 一致，且在宿主发现根内")
    else:
        # 宿主可达性：入口"存在"不等于"宿主加载得到"。落在宿主发现根之外只报
        # WARN（strict 下失败），让派发前能看到"宿主加载不到"的明确信号。
        add(rows, "WARN", name,
            f"入口存在且 name 一致，但不在宿主发现根内（宿主加载不到）：{entry}")

    # requires_files 相对技能目录（SKILL.md 所在目录），不是仓库根。
    skill_dir = entry.parent
    requires = [rel for rel in item.get("requires_files", []) if rel != "SKILL.md"]
    missing = [rel for rel in requires if not (skill_dir / rel).exists()]
    if missing:
        add(rows, "FAIL", name, "requires_files 缺失: " + ", ".join(missing))
    elif requires:
        add(rows, "PASS", f"{name}:files", f"{len(requires)} 个关键文件齐全")

    for dep in DEP_MAP.get(name, []):
        if importlib.util.find_spec(dep) is None:
            add(rows, "FAIL", f"{name}:dep",
                f"缺少 Python 模块 {dep}（解释器 {sys.executable}）→ "
                f"修复: {sys.executable} -m pip install {MODULE_TO_PIP.get(dep, dep)}")


def check_routes(registry: dict, rows: list[dict]) -> None:
    """每条路由的 primary 必须可解析——否则单入口路由会指向不存在的技能。"""
    by_id = {str(s.get("id")): s for s in registry.get("skills", [])}
    for route in registry.get("routes", []):
        rid = str(route.get("id") or "?")
        primary_id = str(route.get("primary") or "")
        item = by_id.get(primary_id)
        if item is None:
            continue  # schema 检查已报
        path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{item.get('name')}")
        if path is None:
            add(rows, "WARN", f"route:{rid}",
                f"主技能 {primary_id}（{item.get('name')}）当前不可解析，该路由会重路由")
        else:
            add(rows, "PASS", f"route:{rid}", f"primary={primary_id} → {path}")


def check_support(registry: dict, rows: list[dict]) -> None:
    for item in registry.get("support", []):
        name = str(item.get("name") or "?")
        path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{name}")
        entry = resolve_entry(item.get("entry")) if item.get("entry") else (
            (path / "SKILL.md") if path else None)
        if path is None or entry is None or not entry.exists():
            add(rows, "FAIL", name, f"支撑入口缺失: {item.get('path')}")
            continue
        add(rows, "PASS", name, "支撑入口就位")


def check_unregistered(registry: dict, rows: list[dict]) -> None:
    """只在同仓分发布局下检查兄妹技能（<repo>/skills/<name>）。

    平铺安装（所有技能直接躺在 ~/.zcode/skills 下）时，父目录不是某仓库的
    skills/ 目录，逐个扫会把整机技能都当成"未注册"——噪声大到失去意义。
    判据：技能目录的祖父目录必须是 git 仓库，才算同仓兄弟。
    """
    keywords = ("figure", "image", "diagram", "plot", "chart", "visio", "drawio")
    registered = {str(s.get("name")) for s in registry.get("skills", [])}
    for item in registry.get("skills", []):
        if item.get("name") != "nature-figure":
            continue
        resolved = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{item['name']}")
        if resolved is None:
            continue  # 未安装则无从检查同仓兄弟技能
        try:
            skill_dir = resolved.resolve()
        except OSError:
            continue
        repo_root = skill_dir.parent.parent
        if not (repo_root / ".git").exists():
            continue  # 平铺安装，不是同仓布局
        repo_skills = skill_dir.parent
        if not repo_skills.is_dir():
            continue
        for child in sorted(repo_skills.iterdir()):
            if not (child / "SKILL.md").exists():
                continue
            child_name = read_frontmatter_name(child / "SKILL.md")
            if not child_name or child_name in registered or child_name == "nature-shared":
                continue
            if any(k in child_name.lower() for k in keywords):
                add(rows, "WARN", "unregistered", f"仓库内绘图相关新技能未注册: {child_name} ({child})")


def check_env(registry: dict, rows: list[dict], deep: bool) -> None:
    dot = shutil.which("dot")
    known_dot = Path(r"C:\Program Files\Graphviz\bin\dot.exe")
    if dot:
        add(rows, "PASS", "graphviz", dot)
        if deep:
            out = run(["dot", "-V"], timeout=30)
            add(rows, "PASS" if out.returncode == 0 else "FAIL", "graphviz:deep",
                (out.stderr or out.stdout).strip())
    elif known_dot.exists():
        add(rows, "PASS", "graphviz", f"{known_dot}（当前进程 PATH 未继承，重启后生效）")
        if deep:
            out = run([str(known_dot), "-V"], timeout=30)
            add(rows, "PASS" if out.returncode == 0 else "FAIL", "graphviz:deep",
                (out.stderr or out.stdout).strip())
    else:
        add(rows, "WARN", "graphviz", "dot 不在 PATH；重启继承或手工布局")

    # drawio 导出 CLI：必须区分"真 draw.io 桌面版"与"npm 同名无关包"。
    # npm 上的 `drawio` 是 "Plot serial chart data" 图表库，与桌面版的
    # `drawio -x -f png` 导出语法无关——只判 which 会给假 PASS。
    KNOWN_DRAWIO = [
        Path(os.path.expanduser("~/AppData/Local/Programs/drawio-desktop/draw.io.exe")),
        Path(r"C:\Program Files\draw.io\draw.io.exe"),
        Path(r"C:\Program Files (x86)\draw.io\draw.io.exe"),
    ]
    native = next((p for p in KNOWN_DRAWIO if p.is_file()), None)
    if native is not None:
        # 已知安装位置的桌面版：GUI 程序不响应 --version/--help，探测只会超时，
        # 直接按"支持 -x 导出"处理（这三个路径本身就是 draw.io 桌面版的安装位置）。
        add(rows, "PASS", "drawio-cli", f"{native}（桌面版，支持 -x 导出）")
    else:
        drawio_exe = exe_path(shutil.which("drawio")) or exe_path(shutil.which("drawio.cmd")) \
            or exe_path(shutil.which("draw.io.exe"))
        if drawio_exe is None:
            add(rows, "WARN", "drawio-cli",
                "未找到 draw.io 桌面版 CLI；.drawio 源文件可正常生成，PNG/SVG/PDF 导出不可用。"
                "装: https://github.com/jgraph/drawio-desktop/releases（或 winget install JGraph.Draw）")
        else:
            # PATH 上的同名程序可能是 npm 的图表库，必须探测 -x 导出能力。
            help_text = ""
            version_text = ""
            try:
                version_text = (run([str(drawio_exe), "--version"], timeout=20).stdout or "").strip()
                help_probe = run([str(drawio_exe), "--help"], timeout=20)
                help_text = (help_probe.stdout or "") + (help_probe.stderr or "")
            except (OSError, subprocess.SubprocessError) as exc:
                add(rows, "WARN", "drawio-cli", f"探测失败: {exc}")
            if "-x" in help_text or "export" in help_text.lower():
                add(rows, "PASS", "drawio-cli", f"{drawio_exe}（桌面版，支持 -x 导出）")
            else:
                add(rows, "WARN", "drawio-cli",
                    f"{drawio_exe} 不是 draw.io 桌面版（{version_text[:40] or '无版本输出'}），"
                    f"`drawio -x -f png` 导出会失败。装桌面版: "
                    f"https://github.com/jgraph/drawio-desktop/releases")

    if has_visio_registration():
        add(rows, "PASS", "visio", "Visio.Application 已注册")
    else:
        add(rows, "WARN", "visio", "未检测到 Visio.Application（S4 不可用）")

    image2ppt = next((s for s in registry.get("skills", [])
                      if s.get("name") == "nature-image2ppt"), None)
    if image2ppt:
        resolved = resolve_entry(image2ppt.get("path"))
        if resolved is not None:
            config = resolved / "config.yaml"
            if not config.exists():
                add(rows, "WARN", "image2ppt:config", "config.yaml 缺失")
            else:
                data: dict[str, object] = {}
                try:
                    import yaml  # type: ignore
                    loaded = yaml.safe_load(config.read_text(encoding="utf-8")) or {}
                    data = loaded if isinstance(loaded, dict) else {}
                except Exception:
                    text = config.read_text(encoding="utf-8", errors="replace")
                    for key in ("PADDLE_OCR_TOKEN", "OPENAI_API_KEY", "OPENAI_BASE_URL",
                                "IMAGE2PPT_IMAGE_MODEL", "IMAGE2PPT_IMAGE_BACKEND"):
                        line = next((ln for ln in text.splitlines() if ln.strip().startswith(key)), "")
                        data[key] = line.split(":", 1)[1].strip() if ":" in line else ""
                api_key = str(data.get("OPENAI_API_KEY") or "").strip()
                base_url = str(data.get("OPENAI_BASE_URL") or "").strip()
                model = str(data.get("IMAGE2PPT_IMAGE_MODEL") or "").strip()
                backend = str(data.get("IMAGE2PPT_IMAGE_BACKEND") or "").strip()
                if api_key and base_url and model and backend == "openai-compatible-api":
                    add(rows, "PASS", "image2ppt:image-api", f"{model} @ {base_url} ({backend})")
                else:
                    missing = [k for k, v in {
                        "OPENAI_API_KEY": api_key, "OPENAI_BASE_URL": base_url,
                        "IMAGE2PPT_IMAGE_MODEL": model,
                        "backend=openai-compatible-api": backend,
                    }.items()
                        if not v or (k == "backend=openai-compatible-api"
                                     and v != "openai-compatible-api")]
                    add(rows, "WARN", "image2ppt:image-api", "未完整配置: " + ", ".join(missing))
                if str(data.get("PADDLE_OCR_TOKEN") or "").strip():
                    add(rows, "PASS", "image2ppt:ocr", "PADDLE_OCR_TOKEN 已配置")
                else:
                    add(rows, "WARN", "image2ppt:ocr", "PADDLE_OCR_TOKEN 未配；使用本地 builtin-ink")
                if deep:
                    cli = resolved / "cli" / "image2ppt" / "cli.py"
                    if cli.exists():
                        out = run([sys.executable, str(cli), "doctor", "--json"],
                                  cwd=resolved, timeout=90)
                        add(rows, "PASS" if out.returncode == 0 else "WARN",
                            "image2ppt:deep", summarize_deep(out.stdout or out.stderr))

    drawio_skill = next((s for s in registry.get("skills", [])
                         if s.get("name") == "drawio-skill"), None)
    if drawio_skill:
        resolved = resolve_entry(drawio_skill.get("path"))
        if resolved is not None:
            skill_md = resolved / "SKILL.md"
            head = skill_md.read_text(encoding="utf-8", errors="replace")[:1200] if skill_md.exists() else ""
            if re.search(r"disable-model-invocation:\s*true", head):
                add(rows, "WARN", "drawio:invoke",
                    "frontmatter 带 disable-model-invocation: true；不自动触发时需点名")
            if deep:
                cli = resolved / "scripts" / "diagramctl.py"
                if cli.exists():
                    out = run([sys.executable, str(cli), "doctor"], cwd=resolved, timeout=120,
                              env_path=known_dot.parent if known_dot.exists() else None)
                    add(rows, "PASS" if out.returncode == 0 else "WARN",
                        "drawio:deep", summarize_deep(out.stdout or out.stderr))

    nature = next((s for s in registry.get("skills", []) if s.get("name") == "nature-figure"), None)
    if nature and deep:
        resolved = resolve_entry(nature.get("path"))
        if resolved is not None:
            script = resolved / "scripts" / "nature_figure_backend.py"
            if script.exists():
                out = run([sys.executable, str(script), "get"], cwd=resolved, timeout=30)
                if out.returncode == 0 and out.stdout.strip():
                    add(rows, "PASS", "nature:backend", f"默认后端 {out.stdout.strip()}")
                else:
                    add(rows, "INFO", "nature:backend", "未设默认后端；首次绘图会问一次 Python/R")

    add(rows, "INFO", "python", f"{sys.version.split()[0]} ({sys.executable})")
    # 依赖检查用本进程解释器（find_spec 只能看见自己）。在项目 .venv 里跑 doctor
    # 会把"venv 没装绘图库"误报成技能不可用——技能实际运行在宿主解释器上。
    if (Path(sys.prefix) / "pyvenv.cfg").is_file():
        add(rows, "WARN", "python:venv",
            f"当前解释器是虚拟环境 {sys.prefix}；:dep 结果反映的是该 venv，"
            f"不代表宿主 Python。判断技能可用性请用宿主解释器重跑本 doctor。")
        add(rows, "INFO", "dep:install-scope",
            "绘图依赖请装到任务项目的 .venv（`.venv/Scripts/python -m pip install ...`），"
            "不要装进插件/工具自身的 venv。")


def finish(rows: list[dict], as_json: bool, strict: bool) -> int:
    fails = [r for r in rows if r["level"] == "FAIL"]
    warns = [r for r in rows if r["level"] == "WARN"]
    if as_json:
        print(json.dumps({"rows": rows, "fail": len(fails), "warn": len(warns)},
                         ensure_ascii=False, indent=2))
    else:
        width = max((len(r["item"]) for r in rows), default=10) + 2
        for r in rows:
            print(f"[{r['level']}] {r['item']:<{width}} {r['detail']}")
        print(f"\nSUMMARY: PASS={sum(1 for r in rows if r['level'] == 'PASS')} "
              f"WARN={len(warns)} FAIL={len(fails)} "
              f"INFO={sum(1 for r in rows if r['level'] == 'INFO')}")
    if fails:
        # 依赖缺失汇总修复：一次性给出可复制命令，避免子 Agent 逐个试错。
        dep_fails = [r for r in fails if r["item"].endswith(":dep")]
        if dep_fails:
            mods = sorted({r["item"].split(":", 1)[0] for r in dep_fails})
            pkgs = " ".join(sorted({MODULE_TO_PIP.get(m, m) for m in mods}))
            print(f"\n依赖缺失汇总修复（当前解释器 {sys.executable}）:\n"
                  f"  {sys.executable} -m pip install {pkgs}")
    if fails or (strict and warns):
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--registry", type=Path, default=REGISTRY)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--deep", action="store_true")
    parser.add_argument("--strict", action="store_true")
    args = parser.parse_args()

    rows: list[dict] = []
    if not args.registry.exists():
        add(rows, "FAIL", "registry", f"registry.json 缺失: {args.registry}")
        return finish(rows, args.json, args.strict)
    try:
        registry = json.loads(args.registry.read_text(encoding="utf-8"))
    except Exception as exc:
        add(rows, "FAIL", "registry", f"JSON 解析失败: {exc}")
        return finish(rows, args.json, args.strict)

    check_registry_schema(registry, rows)
    for item in registry.get("skills", []):
        check_skill(item, rows)
    check_routes(registry, rows)
    check_support(registry, rows)
    check_unregistered(registry, rows)

    for item in registry.get("fallbacks", []):
        if isinstance(item, dict) and not item.get("installed"):
            add(rows, "INFO", "fallback", f"{item.get('use')} 未安装（备选）")

    check_env(registry, rows, args.deep)
    return finish(rows, args.json, args.strict)


if __name__ == "__main__":
    sys.exit(main())
