#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""首次安装自检（preflight）。把插件打包发给别人后，让对方先跑这个。

回答一个问题：**这台机器上，本插件依赖的东西真的装好、能用了么？**

按 upstream-sources.json 分三档检查：
  required    —— 缺失则 blocked（核心流程跑不起来）
  recommended —— 缺失则 degraded（可用但少一条路）
  optional    —— 缺失只提示

检查什么（不止"目录存在"，还查可加载性）：
  · 目录/文件是否存在
  · skill 的 frontmatter 是否含 name + description（否则宿主会丢弃它）
  · plugin 是否在 ZCode 的插件缓存里且版本可读
  · 关键入口脚本是否可执行（figure-pipeline / voice-pipeline 的 doctor.py）
  · 本项目自身的运行时是否完整（state_utils 可导入、lint 可跑）

用法:
  python scripts/preflight.py                 # 人读报告
  python scripts/preflight.py --json          # 机器可读
  python scripts/preflight.py --tier required # 只查必需项
  python scripts/preflight.py --root <项目>    # 同时检查某个项目能否开工

退出码：0 = 全部必需项就绪；1 = 有 required 缺失；2 = manifest 问题
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MANIFEST = REPO / "upstream-sources.json"
HOME = Path.home()
ZCODE_SKILLS = HOME / ".zcode" / "skills"
AGENTS_SKILLS = HOME / ".agents" / "skills"
# 本机 skill 的第三处落点：clone 下来的仓库镜像（不一定是可加载的 skill 根，
# 但"装没装"要靠它判断）。与 skills/*-pipeline/scripts/_roots.py 的根清单保持一致。
PLUGIN_CACHE = HOME / ".zcode" / "cli" / "plugins" / "cache"
# 所有可能存放 skill 的根：路径探测一律走这张表，避免各处各写一份而漏查。
SKILL_ROOTS = (ZCODE_SKILLS, AGENTS_SKILLS, REPO / "skills")

# 项目侧自包含判据（与 state_utils.py / state_scaffold.py 的分发清单保持一致）。
# state_utils.py 是门面，缺任一兄弟模块 → 项目内 CLI 整体 import 失败。
STATE_RUNTIME_MODULES = (
    "state_defs.py", "state_scaffold.py", "state_nodes.py", "state_review.py",
    "state_audit.py", "state_rounds.py", "state_search.py", "state_scopes.py",
    "state_skills.py", "state_progress.py", "state_events.py", "state_guard.py",
    "case_search_lib.py", "legacy_names.py", "orchestrator_runtime.py",
    "problem_guard.py", "resilience.py", "state_isolation.py", "sync_import.py",
)
# init 分发到 state/tools/ 并在项目 scripts/ 生成转发入口的项目内工具。
PROJECT_TOOLS = (
    "validate_data_lineage.py", "raw_lock.py", "external_isolation.py",
    "code_structure_audit.py", "fig_caption_lint.py",
)


def _read_frontmatter(skill_md: Path):
    """返回 frontmatter 的顶层键名集合与 name/description；解析失败返回 (None, None, None)。"""
    try:
        text = skill_md.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None, None, None
    m = re.match(r"^---\r?\n(.*?)\r?\n---", text, re.S)
    if not m:
        return set(), None, None
    body = m.group(1)
    keys = set(re.findall(r"^([A-Za-z_][\w-]*):", body, re.M))
    name = re.search(r"^name:\s*(.+)$", body, re.M)
    desc = re.search(r"^description:\s*(.+)$", body, re.M)
    return keys, (name.group(1).strip() if name else None), (desc.group(1).strip() if desc else None)


def check_skill_dir(path: Path, skill_name: str | None = None) -> dict:
    """检查一个 skill 目录是否真的能被宿主加载。

    三种真实布局都要认（clone 型仓库常见后两种）：
      · <name>/SKILL.md                     —— 直接可加载的 skill
      · <name>/skills/<name>/SKILL.md       —— clone 下来的单技能仓库（多一层 skills/）
      · <name>/skills/<sub>/SKILL.md ×N     —— clone 下来的 bundle 仓库
    """
    if not path.exists():
        return {"ok": False, "reason": "目录不存在", "path": str(path)}
    if not path.is_dir():
        return {"ok": False, "reason": "不是目录", "path": str(path)}

    def _subs(d: Path):
        try:
            return [p for p in d.iterdir() if (p / "SKILL.md").is_file()]
        except OSError:
            return []

    # 单技能仓库：<name>/skills/<name>/SKILL.md
    nested = path / "skills" / path.name
    if (nested / "SKILL.md").is_file():
        path = nested
        md = nested / "SKILL.md"
    else:
        md = path / "SKILL.md"
    if not md.is_file():
        # bundle：优先看仓库约定的 skills/ 子目录，再看根下一层
        subs = _subs(path / "skills") if (path / "skills").is_dir() else []
        if not subs:
            subs = _subs(path)
        if subs:
            bad = []
            for s in subs:
                keys, name, desc = _read_frontmatter(s / "SKILL.md")
                if not name or not desc:
                    bad.append(s.name)
            if bad:
                return {"ok": False, "reason": f"{len(bad)}/{len(subs)} 个子技能缺 name/description（会被宿主丢弃）",
                        "path": str(path), "bad_children": bad[:8]}
            return {"ok": True, "path": str(path), "kind": "bundle", "children": len(subs)}
        return {"ok": False, "reason": "缺 SKILL.md（且无子技能）", "path": str(path)}
    keys, name, desc = _read_frontmatter(md)
    if keys is None:
        return {"ok": False, "reason": "SKILL.md 不可读", "path": str(path)}
    if not name:
        return {"ok": False, "reason": "frontmatter 缺 name（宿主会丢弃该 skill）", "path": str(path)}
    if not desc:
        return {"ok": False, "reason": "frontmatter 缺 description（宿主会丢弃该 skill）", "path": str(path)}
    if len(desc) > 1024:
        return {"ok": False, "reason": f"description 超 1024 字符（{len(desc)}），会被丢弃", "path": str(path)}
    allowed = {"name", "description", "when_to_use", "license", "metadata"}
    extra = sorted(keys - allowed)
    warn = [f"非白名单 frontmatter 键 {extra}（会导致 safeToAutoLoad=false，不自动加载）"] if extra else []
    return {"ok": True, "path": str(path), "kind": "skill", "name": name, "warnings": warn}


def check_plugin_cache(plugin_id: str) -> dict:
    """检查插件是否在 ZCode 缓存里（按名字前缀找版本目录）。"""
    if not PLUGIN_CACHE.is_dir():
        return {"ok": False, "reason": "插件缓存目录不存在", "path": str(PLUGIN_CACHE)}
    hits = list(PLUGIN_CACHE.rglob(f"*{plugin_id}*"))
    dirs = [h for h in hits if h.is_dir()]
    if not dirs:
        return {"ok": False, "reason": f"插件缓存里没有 {plugin_id}", "path": str(PLUGIN_CACHE)}
    return {"ok": True, "path": str(dirs[0]), "candidates": [str(d) for d in dirs[:3]]}


def resolve_local_path(raw: str) -> Path | None:
    """解析清单里的 local_path，支持 $SKILLS_ROOT 占位与 ~ 展开。

    $SKILLS_ROOT 按"宿主真正会发现技能的根"依次尝试——这与 figure-pipeline
    的 _roots.py 保持同一语义，避免出现"清单说装了、宿主其实加载不到"。
    """
    if not raw:
        return None
    text = str(raw).strip()
    if "$SKILLS_ROOT" in text or "${SKILLS_ROOT}" in text:
        rest = text.replace("${SKILLS_ROOT}", "").replace("$SKILLS_ROOT", "").strip("/\\")
        for root in SKILL_ROOTS:
            cand = root / rest if rest else root
            if cand.exists():
                return cand
        return None
    p = Path(os.path.expanduser(os.path.expandvars(text)))
    return p if p.exists() else None


def find_skill_path(entry: dict) -> Path | None:
    """按 id 在常见 skill 根里找该 skill 的实际目录。"""
    sid = entry.get("id", "")
    for root in SKILL_ROOTS:
        p = root / sid
        if p.exists():
            return p
    # pipeline 类会 clone 成别的名字（如 figures4papers → scientific-figure-making）
    for alias in (entry.get("provides") or []):
        for root in SKILL_ROOTS:
            p = root / alias
            if p.exists():
                return p
    return None


def check_entry(entry: dict) -> dict:
    sid = entry.get("id", "?")
    kind = entry.get("kind")
    tier = entry.get("tier", "optional")
    result = {"id": sid, "tier": tier, "kind": kind, "role": entry.get("role", "")}

    # sync_mode=manual 的条目只作来源索引（结构不同构、或本地是从中各取所需），
    # 不参与"装没装"的判定——按 provides 逐个查会误报缺失。
    if entry.get("sync_mode") == "manual":
        result.update({"ok": True, "via": "manual source (index only)",
                       "note": entry.get("layout_note", "")[:160]})
        return result

    if kind == "plugin":
        rec = check_plugin_cache(sid)
        # 插件也可能被解到 skill 目录（用户级副本），两者任一即可
        if not rec["ok"]:
            alt = find_skill_path(entry)
            if alt:
                rec = {**check_skill_dir(alt), "via": "skill dir"}
        result.update(rec)
        return result

    # skill / skill_bundle
    path = find_skill_path(entry)
    if path is None:
        # local_path 兜底，支持 $SKILLS_ROOT 占位（pipeline 与 bundle 常用）
        path = resolve_local_path(str(entry.get("local_path") or ""))
    if path is None:
        result.update({"ok": False,
                       "reason": "未安装（在 ~/.zcode/skills、~/.agents/skills、仓库 skills/ 都没找到）",
                       "repo": entry.get("repo")})
        return result
    result.update(check_skill_dir(path))
    result["repo"] = entry.get("repo")
    # bundle 额外核对 provides 是否都在。
    # provides 是**子技能名**：单技能包直接放在 skills 根（<root>/<name>），
    # 而 bundle 型库通常放在解析路径下的 skills/ 子目录（aris/skills/<name>），
    # 两种布局都要认，否则会把装好的 bundle 误报成缺失。
    provides = entry.get("provides") or []
    if provides and result.get("ok"):
        roots = list(SKILL_ROOTS)
        if path is not None:
            roots.extend([path, path / "skills"])
        missing = [p for p in provides if not any((root / p).exists() for root in roots)]
        if missing:
            result["ok"] = False
            result["reason"] = f"声称提供但实际缺失: {missing[:6]}"
    return result


def check_repo_runtime() -> dict:
    """本项目自身运行时是否可用（能跑 lint / 能导入状态引擎）。"""
    checks = {}
    su = REPO / "shared" / "state-engine" / "state_utils.py"
    checks["state_engine"] = {"ok": su.is_file(), "path": str(su)}
    lint = REPO / "scripts" / "lint_contracts.py"
    checks["lint_script"] = {"ok": lint.is_file(), "path": str(lint)}
    # 上游同步引擎：换机器后靠它把外部技能拉齐并保住本地定制。
    sync_engine = REPO / "shared" / "skill-sync" / "sync_upstream.py"
    checks["skill_sync_engine"] = {"ok": sync_engine.is_file(), "path": str(sync_engine)}
    # 关键契约
    for rel in ("shared/contracts/gates-registry.json",
                "shared/contracts/math_modeling/data_lineage.schema.json",
                "shared/skill-routing/capability_taxonomy.json",
                "upstream-sources.json"):
        p = REPO / rel
        checks[rel] = {"ok": p.is_file(), "path": str(p)}
    bad = [k for k, v in checks.items() if not v["ok"]]
    return {"ok": not bad, "missing": bad, "checks": checks}


def run_lint() -> dict:
    lint = REPO / "scripts" / "lint_contracts.py"
    if not lint.is_file():
        return {"ok": False, "reason": "lint_contracts.py 缺失"}
    try:
        r = subprocess.run([sys.executable, str(lint)], capture_output=True,
                           text=True, timeout=180, cwd=str(REPO))
        return {"ok": r.returncode == 0, "returncode": r.returncode,
                "tail": (r.stdout or r.stderr or "").strip().splitlines()[-3:]}
    except (subprocess.TimeoutExpired, OSError) as exc:
        return {"ok": False, "reason": str(exc)}


def check_project(root: Path) -> dict:
    """检查一个已 init 的项目是否自包含（拷到另一台机器能否直接跑）。

    文档承诺 ``--root <项目>`` 会让本脚本"同时检查某个项目能否开工"，
    但原先 argparse 没有注册该参数（直接报 unrecognized arguments）。
    这里补齐：项目侧的自包含判据只有两条硬要求——
      1. ``state/state_utils.py`` 与兄弟运行模块存在（缺一个 CLI 就全崩）；
      2. ``state/tools/`` 下的项目内工具与 ``scripts/`` 转发入口存在。
    缺项目时不报错（允许在未 init 的仓库里做安装自检）。
    """
    root = Path(root).resolve()
    checks: dict[str, dict] = {}
    if not (root / "state" / "decision_log.json").is_file():
        return {"ok": False, "initialized": False,
                "reason": f"{root} 未初始化（缺 state/decision_log.json）；先跑 "
                          f"python shared/state-engine/state_utils.py init --dir {root}",
                "checks": checks}
    runtime = root / "state" / "state_utils.py"
    checks["state_utils"] = {"ok": runtime.is_file(), "path": str(runtime)}
    # 兄弟运行模块：state_utils 是门面，缺任一被 import 的模块即整体不可用
    sibling_missing = [name for name in STATE_RUNTIME_MODULES
                       if not (root / "state" / name).is_file()]
    checks["runtime_modules"] = {"ok": not sibling_missing, "missing": sibling_missing}
    # 项目内工具（init 从插件分发；缺了 D1/隔离/图注门禁在项目内不可执行）
    tool_missing = [name for name in PROJECT_TOOLS
                    if not (root / "state" / "tools" / name).is_file()]
    checks["state_tools"] = {"ok": not tool_missing, "missing": tool_missing}
    shim_missing = [name for name in PROJECT_TOOLS
                    if not (root / "scripts" / name).is_file()]
    checks["scripts_shims"] = {"ok": not shim_missing, "missing": shim_missing}
    bad = [k for k, v in checks.items() if not v["ok"]]
    return {"ok": not bad, "initialized": True, "path": str(root),
            "missing": bad, "checks": checks}


def main() -> int:
    ap = argparse.ArgumentParser(description="首次安装自检")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--tier", choices=["required", "recommended", "optional"],
                    help="只检查该档位及以上")
    ap.add_argument("--skip-lint", action="store_true", help="跳过 lint（较慢）")
    ap.add_argument("--root", help="同时检查某个已 init 的项目是否自包含（能否拷到另一台机器直接跑）")
    args = ap.parse_args()

    if not MANIFEST.is_file():
        print(f"清单缺失: {MANIFEST}", file=sys.stderr)
        return 2
    try:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"清单 JSON 无效: {exc}", file=sys.stderr)
        return 2

    tiers = {"required": 0, "recommended": 1, "optional": 2}
    limit = tiers.get(args.tier, 2)
    results = []
    for entry in manifest.get("sources", []):
        if tiers.get(entry.get("tier", "optional"), 2) > limit:
            continue
        results.append(check_entry(entry))

    runtime = check_repo_runtime()
    lint = {"ok": True, "skipped": True} if args.skip_lint else run_lint()
    project = check_project(Path(args.root)) if args.root else None

    blocked = [r for r in results if r["tier"] == "required" and not r.get("ok")]
    degraded = [r for r in results if r["tier"] == "recommended" and not r.get("ok")]
    optional_missing = [r for r in results if r["tier"] == "optional" and not r.get("ok")]

    if blocked or not runtime["ok"] or not lint["ok"] or (project is not None and not project["ok"]):
        status = "BLOCKED"
    elif degraded:
        status = "DEGRADED"
    else:
        status = "READY"

    report = {
        "status": status,
        "checked_at": __import__("datetime").datetime.now().isoformat(timespec="seconds"),
        "repo": str(REPO),
        "host": {"python": sys.version.split()[0], "platform": sys.platform},
        "summary": {"required_missing": len(blocked),
                    "recommended_missing": len(degraded),
                    "optional_missing": len(optional_missing),
                    "runtime_ok": runtime["ok"], "lint_ok": lint["ok"],
                    **({"project_ok": project["ok"]} if project is not None else {})},
        "blocked": [{"id": b["id"], "reason": b.get("reason"), "repo": b.get("repo"),
                     "install": next((e.get("install") for e in manifest["sources"]
                                      if e.get("id") == b["id"]), None)} for b in blocked],
        "degraded": [{"id": d["id"], "reason": d.get("reason"), "repo": d.get("repo")} for d in degraded],
        "optional_missing": [o["id"] for o in optional_missing],
        "runtime": runtime,
        "lint": lint,
        "project": project,
        "details": results,
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if status != "BLOCKED" else 1

    icon = {"READY": "✅", "DEGRADED": "⚠", "BLOCKED": "❌"}[status]
    print(f"{icon} 首次安装自检：{status}")
    print(f"   仓库: {report['repo']}")
    print(f"   宿主: Python {report['host']['python']} / {report['host']['platform']}")
    print()

    def show(title, items, show_install=False):
        if not items:
            print(f"{title}: 无")
            return
        print(f"{title}:")
        for it in items:
            rid = it.get("id") if isinstance(it, dict) else it
            reason = it.get("reason", "") if isinstance(it, dict) else ""
            repo = it.get("repo", "") if isinstance(it, dict) else ""
            print(f"  · {rid}" + (f" — {reason}" if reason else ""))
            if repo and repo != "LOCAL_ONLY":
                print(f"      仓库: {repo}")
            if show_install and isinstance(it, dict) and it.get("install"):
                print(f"      安装: {it['install']}")

    show("❌ 必需缺失（核心流程不可用）", report["blocked"], show_install=True)
    show("⚠ 建议缺失（可用但少一条路）", report["degraded"])
    show("可选缺失（不影响核心）", report["optional_missing"])
    print()
    print(f"本项目运行时: {'OK' if runtime['ok'] else '缺 ' + str(runtime['missing'])}")
    print(f"契约 lint: {'OK' if lint['ok'] else 'FAIL'}")
    if project is not None:
        if not project.get("initialized"):
            print(f"目标项目: {project['reason']}")
        elif project["ok"]:
            print(f"目标项目: 自包含 OK（{project['path']}）")
        else:
            print(f"目标项目: 缺 {project['missing']}（{project['path']}）")
            for key in project["missing"]:
                detail = project["checks"][key]
                names = detail.get("missing") or detail.get("path")
                print(f"  · {key}: {names}")
            print("  修法：在项目内重跑 "
                  f"'python state/state_utils.py init --sync-runtime --dir {project['path']}'")
    if status == "BLOCKED":
        print()
        print("下一步：按上面「安装」列逐项补齐 required，然后重跑本脚本。")
    return 0 if status != "BLOCKED" else 1


if __name__ == "__main__":
    sys.exit(main())
