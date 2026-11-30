"""技能编排 CLI 命令（skill-plan / skill-list / skill-audit）。

这是"协调层 → 专业 skill"的接线点：
1. `skill-plan`  为某节点/某任务生成本次派发必须加载的专业 skill 清单，
                 落盘 `state/skill-routing/<node>.json`（runtime manifest）。
2. `skill-list`  列出本机发现到的 skill 与其来源（排障用，也可人工核对匹配结果）。
3. `skill-audit` 校验"节点声明的 skill 是否真的被加载"（硬门禁调用）。

设计要点：
- manifest 只记录**本次实际匹配结果**（含打分依据与来源路径），不写死任何 skill 名。
- manifest 落盘后 node-start / node-finish 才有据可查；专业 skill 升级后重跑
  `skill-plan` 即刷新，无需改动本插件代码。
"""
from __future__ import annotations

import json
import os
import sys

from state_defs import (
    NODES, STATE_DIR, load_state, now_iso, save_json_atomic, save_state,
    save_text_atomic, skill_basename, normalized_skill_set,
)

ROUTING_DIR = os.path.join(STATE_DIR, "skill-routing")


def _routing_dir(root: str) -> str:
    return os.path.join(root, ROUTING_DIR)


def _manifest_path(root: str, node: str) -> str:
    return os.path.join(_routing_dir(root), f"{node}.json")


def _import_router():
    """按需导入路由模块（shared/skill-routing 不在 sys.path 时临时补入）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "..", "skill-routing"),
        os.path.join(here, "..", "..", "shared", "skill-routing"),
        os.path.join(here, "skill-routing"),
    ]
    for cand in candidates:
        cand = os.path.abspath(cand)
        if os.path.isfile(os.path.join(cand, "skill_matcher.py")):
            if cand not in sys.path:
                sys.path.insert(0, cand)
            import skill_discovery
            import skill_matcher
            return skill_discovery, skill_matcher
    raise RuntimeError(
        "未找到 skill-routing 模块（期望 shared/skill-routing/{skill_discovery,skill_matcher}.py）。"
        "请确认插件完整安装，或在项目 state/ 中重跑 init --sync-runtime。"
    )


def _plugin_taxonomy_path(here: str) -> str:
    """定位**插件仓库**自带的能力词表（用于与项目内副本比对版本）。

    两种运行环境路径不同，都要覆盖：
      · 仓库内直接跑：<repo>/shared/state-engine/ → <repo>/shared/skill-routing/
      · 项目内副本跑：<proj>/state/              → 项目内没有仓库词表，
        此时插件词表在**插件缓存**里（`$ZCODE_PLUGIN_ROOT` 或插件缓存目录）。
    """
    candidates = [
        os.path.abspath(os.path.join(here, "..", "skill-routing", "capability_taxonomy.json")),
        os.path.abspath(os.path.join(here, "..", "..", "shared", "skill-routing",
                                     "capability_taxonomy.json")),
    ]
    plugin_root = os.environ.get("ZCODE_PLUGIN_ROOT")
    if plugin_root:
        candidates.append(os.path.join(plugin_root, "shared", "skill-routing",
                                       "capability_taxonomy.json"))
    # 插件缓存：<cache>/<marketplace>/<plugin>/<version>/shared/skill-routing/
    cache = os.path.join(os.path.expanduser("~"), ".zcode", "cli", "plugins", "cache")
    if os.path.isdir(cache):
        try:
            markets = sorted(os.listdir(cache))
        except OSError:
            markets = []
        for market in markets:
            if "academic-orchestrator" not in market and "math-modeling" not in market:
                continue
            mdir = os.path.join(cache, market)
            if not os.path.isdir(mdir):
                continue
            for plugin in sorted(os.listdir(mdir)):
                pdir = os.path.join(mdir, plugin)
                if not os.path.isdir(pdir):
                    continue
                for ver in sorted(os.listdir(pdir), reverse=True):
                    cand = os.path.join(pdir, ver, "shared", "skill-routing",
                                        "capability_taxonomy.json")
                    if os.path.isfile(cand):
                        candidates.append(cand)
                        break
    for c in candidates:
        if os.path.isfile(c):
            return c
    return ""


def _stale_taxonomy_warning(matcher, root: str) -> str:
    """检测项目内词表是否落后于插件版本。

    为什么需要：`_import_router` 从项目 `state/skill-routing/` 加载词表副本，
    插件升级后老项目仍用旧副本——改了词表/能力项却不生效，且**没有任何提示**。
    这正是"装了 nature 系列却从不被选中"的隐形原因之一。
    """
    try:
        project_tax = matcher.load_taxonomy()
    except (OSError, ValueError):
        return ""
    here = os.path.dirname(os.path.abspath(__file__))
    repo_tax_path = _plugin_taxonomy_path(here)
    if not repo_tax_path:
        return ""
    # 项目副本与插件词表是同一份文件时无需比较（仓库内直接跑）
    if os.path.abspath(matcher.TAXONOMY_PATH) == os.path.abspath(repo_tax_path):
        return ""
    try:
        with open(repo_tax_path, encoding="utf-8") as fh:
            repo_tax = json.load(fh)
    except (OSError, ValueError):
        return ""
    p_ver, r_ver = project_tax.get("version", "?"), repo_tax.get("version", "?")
    if p_ver == r_ver:
        return ""
    p_kw = sum(len(c.get("keywords") or []) for c in project_tax.get("capabilities", []))
    r_kw = sum(len(c.get("keywords") or []) for c in repo_tax.get("capabilities", []))
    return (f"项目内能力词表版本 {p_ver} 落后于插件 {r_ver}"
            f"（关键词 {p_kw} → {r_kw} 个）。本次匹配用的是**旧词表**，"
            f"可能导致新装的 skill 不被选中。\n"
            f"  刷新：python state/state_utils.py init --sync-runtime --dir {root}")


def build_manifest(root: str, node: str, task: str = "", extra_capabilities: list[str] | None = None,
                   extra_roots: list[str] | None = None) -> dict:
    """生成一个节点的 skill 派发清单（含能力→skill 的匹配依据）。"""
    discovery, matcher = _import_router()
    taxonomy = matcher.load_taxonomy()
    stale = _stale_taxonomy_warning(matcher, root)
    if stale:
        print(f"[state_utils] ⚠ {stale}", file=sys.stderr)
    skills = discovery.discover(root, extra=extra_roots)

    if task:
        plan = matcher.plan_for_task(task, taxonomy, skills)
        plan["stage"] = node
        plan["mode"] = "task"
    else:
        plan = matcher.plan_for_stage(node, taxonomy, skills,
                                      extra_capabilities=extra_capabilities)
        plan["mode"] = "stage"

    # 节点固有 required_skills 始终是硬要求，与动态匹配结果合并
    required = [skill_basename(s) for s in NODES.get(node, {}).get("skills", [])]
    dynamic = [s for s in plan["primary_skills"] if s not in required]

    manifest = {
        "schema_version": "1.0",
        "node": node,
        "node_name": NODES.get(node, {}).get("name", node),
        "generated_at": now_iso(),
        "mode": plan["mode"],
        "task": task or "",
        "required_skills": required,
        "dynamic_skills": dynamic,
        "supporting_skills": [s for s in plan["supporting_skills"] if s not in required and s not in dynamic],
        "capabilities": plan["capabilities"],
        "unresolved": plan["unresolved"],
        "policy": plan.get("policy", {}),
        "skill_index_size": len(skills),
        "taxonomy_version": taxonomy.get("version", ""),
    }
    manifest["must_load"] = sorted(set(required) | set(dynamic))
    return manifest


def cmd_skill_plan(args):
    root = os.path.abspath(args.dir)
    node = args.node
    if node not in NODES:
        sys.exit(f"[state_utils] 未知节点: {node}（可选: {', '.join(NODES)}）")
    extra_caps = [c.strip() for c in (args.capability or "").split(",") if c.strip()]
    extra_roots = [r for r in (args.skill_root or []) if r]
    manifest = build_manifest(root, node, task=args.task, extra_capabilities=extra_caps,
                             extra_roots=extra_roots)
    if args.apply:
        os.makedirs(_routing_dir(root), exist_ok=True)
        save_json_atomic(_manifest_path(root, node), manifest)
        print(f"[state_utils] skill 派发清单已落盘: {os.path.relpath(_manifest_path(root, node), root)}")
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    if manifest["unresolved"] and not args.allow_unresolved:
        print("[state_utils] ⚠ 存在未解决的能力需求（本机无匹配 skill）："
              + "；".join(manifest["unresolved"]), file=sys.stderr)


def cmd_skill_list(args):
    discovery, matcher = _import_router()
    root = os.path.abspath(args.dir)
    skills = discovery.discover(root)
    if args.capability:
        taxonomy = matcher.load_taxonomy()
        ranked = matcher.match_capability(args.capability, taxonomy, skills)
        payload = {"capability": args.capability, "candidates": ranked}
    else:
        rows = [{
            "skill_id": s["skill_id"],
            "scope": s.get("scope", ""),
            "plugin": s.get("plugin", ""),
            "disabled": bool(s.get("disabled")),
            "description": s["description"][:160],
            "path": s["path"],
        } for s in skills]
        if args.scope:
            rows = [r for r in rows if r["scope"] == args.scope]
        payload = {"total": len(rows), "skills": rows}
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def cmd_skill_audit(args):
    """硬门禁：节点声明的 --skills 必须覆盖 manifest 的 must_load。"""
    root = os.path.abspath(args.dir)
    node = args.node
    path = _manifest_path(root, node)
    if not os.path.isfile(path):
        if args.require_manifest:
            sys.exit(f"[state_utils] 节点 {node} 缺少 skill 派发清单（先运行 skill-plan {node} --apply）")
        print(json.dumps({"node": node, "manifest": "missing", "ok": True,
                          "note": "未启用 skill 路由（缺少 manifest，按未启用处理）"}, ensure_ascii=False))
        return
    with open(path, encoding="utf-8") as fh:
        manifest = json.load(fh)
    declared = normalized_skill_set((args.skills or "").split(","))
    must = normalized_skill_set(manifest.get("must_load", []))
    missing = must - declared
    extra = declared - must
    result = {
        "node": node,
        "manifest": "present",
        "generated_at": manifest.get("generated_at"),
        "must_load": sorted(must),
        "declared": sorted(declared),
        "missing": sorted(missing),
        "extra": sorted(extra),
        "ok": not missing,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if missing:
        sys.exit(f"[state_utils] 节点 {node} 未加载派发清单要求的专业 skill: {', '.join(sorted(missing))}")


def require_skill_manifest(root: str, node: str) -> dict | None:
    """node-start 用：返回 manifest（存在时），供门禁检查与派发提示。"""
    path = _manifest_path(root, node)
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------- 派发包生成
#
# 为什么需要这个命令（三份审计的共同结论）：
#   技能的"最后一公里"是断的——路由能算出 must_load，但主 Agent 派发子 Agent 时，
#   prompt 模板里只有一句"skill=... 读 state/skill-routing/N1.json 的 must_load 全部"
#   （一个文件名指代），既没有清单实体、也没有技能正文；而 21 个 agent 定义里
#   对 must_load 零提及。于是子 Agent 只读它自己硬编码的那几个 skill，
#   专业 skill 库（本机 1172 个）形同虚设。
#
#   约束：N7 的 primary 技能正文合计 112 KB，不能整包塞进 prompt；
#   实测 85% 的 skill 正文 ≤20KB。所以按体积自动选"注入正文"还是"给路径"。

PACK_INLINE_LIMIT_BYTES = 20_480   # 单 skill 正文 ≤20KB 视为"可注入"（供文档说明）
PACK_TOTAL_LIMIT_BYTES = 60_000    # 整包注入上限，超出则全部降级为路径


def _resolve_skill_path(name: str, root: str) -> str:
    """解析 skill 的 SKILL.md 路径。

    不复用 `skill_context.resolve` 的 import——它在 state_utils 的子进程里
    可能因 sys.path 与循环导入失败（实测 `mm-problem-analysis` 因此被判"未解析到"）。
    这里直接内联同一套搜索顺序，只依赖 os.path。
    """
    bare = name.split(":")[-1]
    roots: list[str] = []
    env_roots = os.environ.get("MM_SKILL_ROOTS") or os.environ.get("PIPELINE_SKILLS_ROOTS")
    if env_roots:
        roots.extend(p for p in env_roots.split(os.pathsep) if p.strip())
    home = os.path.expanduser("~")
    roots.extend([os.path.join(home, ".zcode", "skills"),
                  os.path.join(home, ".agents", "skills")])
    plugin_root = os.environ.get("ZCODE_PLUGIN_ROOT")
    if plugin_root:
        roots.append(os.path.join(plugin_root, "skills"))
    roots.extend([os.path.join(root, ".zcode", "skills"),
                  os.path.join(root, ".agents", "skills")])
    # 插件缓存根（含本插件与所有已装插件）
    cache = os.path.join(home, ".zcode", "cli", "plugins", "cache")
    if os.path.isdir(cache):
        for market in os.listdir(cache):
            mdir = os.path.join(cache, market)
            if not os.path.isdir(mdir):
                continue
            for pkg in os.listdir(mdir):
                pdir = os.path.join(mdir, pkg)
                if not os.path.isdir(pdir):
                    continue
                try:
                    versions = [v for v in os.listdir(pdir) if os.path.isdir(os.path.join(pdir, v))]
                except OSError:
                    continue
                for v in versions:
                    for sub in ("skills", ""):
                        cand = os.path.join(pdir, v, sub) if sub else os.path.join(pdir, v)
                        if os.path.isdir(cand):
                            roots.append(cand)

    for base in roots:
        if not os.path.isdir(base):
            continue
        # 三种真实布局：<root>/<name>/SKILL.md、<root>/skills/<name>/SKILL.md、<root>/<name>.md
        for cand in (os.path.join(base, bare, "SKILL.md"),
                     os.path.join(base, "skills", bare, "SKILL.md")):
            if os.path.isfile(cand):
                return cand
    return ""


def _strip_frontmatter(text: str) -> str:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[end + 4:].lstrip("\n")
    return text


def build_dispatch_pack(root: str, node: str, *, inline: bool | None = None,
                        max_bytes: int = PACK_TOTAL_LIMIT_BYTES) -> str:
    """生成可直接粘进派发 prompt 的技能包（Markdown）。"""
    manifest = require_skill_manifest(root, node)
    info = NODES.get(node, {})
    if manifest is None:
        return (
            f"# 技能派发包 — {node}\n\n"
            f"⚠ 本节点没有 skill 派发清单（state/skill-routing/{node}.json）。\n"
            f"  先生成：python state/state_utils.py skill-plan {node} --apply\n"
            f"  （node-start 在清单缺失时也会自动补建）\n"
        )

    must = manifest.get("must_load") or []
    resolved = []
    for name in must:
        path = _resolve_skill_path(name, root)
        body = ""
        if path:
            try:
                with open(path, encoding="utf-8", errors="replace") as fh:
                    body = _strip_frontmatter(fh.read())
            except OSError:
                path = ""
        resolved.append((name, path, body))

    total = sum(len(b.encode("utf-8")) for _n, _p, b in resolved if b)
    # 逐 skill 决策而不是全有全无：大 skill（如 latex-guard 63KB）给路径，
    # 小 skill 内联。全部降级会让子 Agent 要多 Read 七八次；
    # 全部内联又会把 prompt 撑爆（N7 primary 合计 112KB）。
    inline_flags: list[bool] = []
    budget = max_bytes
    for name, path, body in resolved:
        size = len(body.encode("utf-8")) if body else 0
        if inline is True:
            inline_flags.append(bool(path))
        elif inline is False:
            inline_flags.append(False)
        elif path and size and size <= PACK_INLINE_LIMIT_BYTES and size <= budget:
            inline_flags.append(True)
            budget -= size
        else:
            inline_flags.append(False)
    inlined_count = sum(1 for f in inline_flags if f)
    inlined_bytes = sum(len(b.encode("utf-8")) for (n, p, b), f in zip(resolved, inline_flags) if f)

    lines = [
        f"# 技能派发包 — {node} {info.get('name', '')}",
        "",
        f"- 执行 Agent：`{info.get('executor', '?')}`（必须用它，不得用 general-purpose 代做）",
        f"- 配对审阅：`{info.get('reviewer') or '-'}`",
        f"- 门禁：{', '.join(info.get('gates') or []) or '-'}",
        f"- 清单：`state/skill-routing/{node}.json`（must_load 共 {len(must)} 个，"
        f"生成于 {manifest.get('generated_at')}）",
        "",
        "## 必须加载的 skill（must_load）",
        "",
        "| # | skill | 获取方式 |",
        "|---|-------|---------|",
    ]
    for i, ((name, path, body), flag) in enumerate(zip(resolved, inline_flags), 1):
        if not path:
            how = "⚠ 未解析到文件（按公开口径等价执行并声明）"
        elif flag:
            how = f"正文见 §{i}（已内联）"
        else:
            how = f"`{path}`（先 Read 再开工）"
        lines.append(f"| {i} | `{name}` | {how} |")

    lines.append("")
    lines.append(f"> 内联 {inlined_count}/{len(resolved)} 个正文（合计 "
                 f"{inlined_bytes // 1024} KB）；其余给路径，**每个都必须先 Read 再开工**，"
                 f"不得只凭记忆执行。")
    lines.append("")
    for i, ((name, path, body), flag) in enumerate(zip(resolved, inline_flags), 1):
        if flag and body:
            lines.append(f"## §{i} {name}")
            lines.append("")
            lines.append(body.strip())
            lines.append("")
        elif path:
            lines.append(f"§{i} `{name}` → `{path}`")
    if any(not f and p for (n, p, b), f in zip(resolved, inline_flags)):
        lines.append("")

    supporting = manifest.get("supporting_skills") or []
    if supporting:
        lines.append("## 建议参考（supporting，非必须）")
        lines.append("")
        lines.append("遇到相关场景时按需 Read：" + "、".join(f"`{s}`" for s in supporting[:8]))
        lines.append("")

    lines.extend([
        "## 加载纪律（不遵守视为无效交付）",
        "",
        "1. 上表每个 skill **必须真的读取**，不得只在 `--skills` 里写名字。",
        "2. 完成后在 `result.json` 回填 `skills_read`（数组），并在产出开头声明"
        "`已加载：<skill 列表>`。",
        "3. 确实解析不到 → 按该 skill 公开口径等价执行，并声明"
        "`Skill 不可用；已按 <名> 的公开口径等价执行`，**不得假装加载**。",
        "4. 本节点开出的 blocking 请求未处理前，`node-finish` 会被拒绝。",
        "",
        "### 可选：提交读取证据（强校验）",
        "",
        "在 `result.json` 增加 `skills_read_detail` 可让门禁验证你读的确实是当前磁盘上那份：",
        "",
        "```json",
        '"skills_read_detail": [',
    ])
    for name, path, _body in resolved:
        digest = ""
        if path:
            try:
                import hashlib
                with open(path, "rb") as fh:
                    digest = hashlib.sha256(fh.read()).hexdigest()
            except OSError:
                digest = ""
        lines.append(f'  {{"name": "{name}", "sha256": "{digest}"}},')
    lines.extend([
        "]",
        "```",
        "",
        "（哈希已按当前磁盘内容预填；若你改过 skill 文件，哈希会不匹配并被拒绝。）",
        "",
        f"<!-- 生成命令: python state/state_utils.py dispatch-pack {node} -->",
    ])
    return "\n".join(lines) + "\n"


def cmd_dispatch_pack(args):
    root = os.path.abspath(args.dir)
    node = args.node
    if node not in NODES:
        sys.exit(f"[state_utils] 未知节点: {node}")
    inline: bool | None = None
    if getattr(args, "inline", False):
        inline = True
    elif getattr(args, "paths", False):
        inline = False
    pack = build_dispatch_pack(root, node, inline=inline,
                               max_bytes=int(getattr(args, "max_bytes", PACK_TOTAL_LIMIT_BYTES)
                                             or PACK_TOTAL_LIMIT_BYTES))
    out = getattr(args, "out", "")
    if out:
        out_path = out if os.path.isabs(out) else os.path.join(root, out)
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        save_text_atomic(out_path, pack)
        print(f"[state_utils] 派发包已写入: {os.path.relpath(out_path, root)}"
              f"（{len(pack.encode('utf-8')) // 1024} KB）")
    else:
        sys.stdout.write(pack)
