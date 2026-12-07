#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描已安装 skill 根目录的结构问题并生成报告。

扫描是只读的：检查 frontmatter、入口、registry 引用、本地链接、JSON 资产与
Python 语法，不修改任何 skill。加 ``--write`` 才把 JSON/Markdown 报告写到
本技能自己的 ``reports/`` 目录。

用法：
    python scripts/scan_skills.py
    python scripts/scan_skills.py --write
    python scripts/scan_skills.py --root <自定义根> --only <技能名>
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import stat
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from _roots import host_skill_roots  # noqa: E402
except ImportError:  # 单独拷贝脚本时降级
    def host_skill_roots():
        home = Path.home()
        return [home / ".zcode" / "skills", home / ".agents" / "skills"]


def read_frontmatter(path: Path) -> tuple[dict, str | None]:
    """解析 YAML frontmatter。

    这里刻意不依赖 PyYAML：宿主对 skill 的判定只看 ``name`` / ``description``
    两个顶层键，用行解析足够，也避免把"缺 yaml 库"变成扫描失败。
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {}, f"read error: {exc}"
    if not text.startswith("---"):
        return {}, "missing frontmatter"
    match = re.match(r"^---\s*\n(.*?)\n---\s*(?:\n|$)", text, re.S)
    if not match:
        return {}, "unterminated frontmatter"
    data: dict[str, str] = {}
    for line in match.group(1).splitlines():
        if not line or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            data[key] = value
    return data, None


HERE = Path(__file__).resolve().parent
PIPELINE_ROOT = HERE.parent

IGNORED_PARTS = {".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache", "reports"}
PATH_TOKEN = re.compile(
    r"(?<![\w/])((?:references|scripts|assets|templates|schemas)/[A-Za-z0-9_./-]+)")


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def count_files(root: Path) -> int:
    total = 0
    for path in root.rglob("*"):
        if path.is_file() and not any(part in IGNORED_PARTS for part in path.parts):
            total += 1
    return total


def is_junction(path: Path) -> bool:
    """True 表示 Windows 目录 junction，False 表示普通目录。"""
    checker = getattr(path, "is_junction", None)
    if callable(checker):
        try:
            return bool(checker())
        except OSError:
            return False
    try:
        attrs = os.lstat(path).st_file_attributes
    except (AttributeError, OSError):
        return False
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return bool(attrs & reparse)


def check_local_links(skill_dir: Path, text: str) -> list[str]:
    missing: set[str] = set()
    for match in PATH_TOKEN.finditer(text):
        token = match.group(1).rstrip(".,;:)]}")
        top = token.split("/", 1)[0]
        # 一个 skill 可能提到别的 skill 的 references/scripts。只有当本 skill
        # 确实有该顶层目录、且 token 指向具体文件时才检查。
        if not (skill_dir / top).is_dir():
            continue
        if not Path(token).suffix:
            continue
        if not (skill_dir / token).exists():
            missing.add(token)
    return sorted(missing)


def scan_one(skill_dir: Path) -> dict:
    entry = skill_dir / "SKILL.md"
    record: dict = {
        "dir": str(skill_dir),
        "name_dir": skill_dir.name,
        "files": count_files(skill_dir),
        "has_entry": entry.exists(),
        "junction": is_junction(skill_dir),
    }
    if not entry.exists():
        record["level"] = "error"
        record["issues"] = [{"level": "error", "code": "missing_entry", "message": "missing SKILL.md"}]
        return record
    data, error = read_frontmatter(entry)
    record["frontmatter"] = {k: data.get(k) for k in ("name", "description") if k in data}
    record["entry_sha256"] = file_hash(entry)
    issues: list[dict] = []
    if error:
        issues.append({"level": "error", "code": "frontmatter", "message": error})
    name = data.get("name")
    if not name:
        issues.append({"level": "error", "code": "missing_name",
                       "message": "frontmatter.name missing（宿主会直接丢弃该 skill）"})
    elif name != skill_dir.name:
        issues.append({"level": "warn", "code": "name_mismatch",
                       "message": f"name={name!r} dir={skill_dir.name!r}"})
    description = data.get("description")
    if not description:
        issues.append({"level": "error", "code": "missing_description",
                       "message": "frontmatter.description missing（宿主会直接丢弃该 skill）"})
    elif len(str(description)) > 1024:
        issues.append({"level": "error", "code": "long_description",
                       "message": f"description length={len(str(description))} > 1024（宿主会丢弃）"})

    text = entry.read_text(encoding="utf-8", errors="replace")
    for token in check_local_links(skill_dir, text):
        issues.append({"level": "warn", "code": "missing_link", "message": token})

    for path in skill_dir.rglob("*.json"):
        if any(part in IGNORED_PARTS for part in path.parts):
            continue
        try:
            # BOM 是合法 UTF-8 前缀（很多 Windows 工具会写），用 utf-8-sig 才不算损坏。
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError as exc:
            issues.append({"level": "error", "code": "bad_json",
                           "message": f"{path.relative_to(skill_dir)}: {exc}"})
            continue
        if not text.strip():
            issues.append({"level": "warn", "code": "empty_json",
                           "message": f"{path.relative_to(skill_dir)}: 空文件"})
            continue
        try:
            json.loads(text)
        except Exception as exc:  # noqa: BLE001
            # 有些上游技能把说明文字存成 *.json（内容其实是 Markdown）。
            # 这是上游资产问题，不影响本流水线运行，降为 warn 并注明成因。
            level = "warn" if text.lstrip()[:1] in {"#", "-", "*", ">"} else "error"
            issues.append({"level": level, "code": "bad_json",
                           "message": f"{path.relative_to(skill_dir)}: {exc}"})

    for path in skill_dir.rglob("*.py"):
        if any(part in IGNORED_PARTS for part in path.parts):
            continue
        try:
            compile(path.read_text(encoding="utf-8", errors="replace"), str(path), "exec")
        except Exception as exc:  # noqa: BLE001
            issues.append({"level": "error", "code": "py_syntax",
                           "message": f"{path.relative_to(skill_dir)}: {exc}"})

    for path in skill_dir.rglob("*.md"):
        if any(part in IGNORED_PARTS for part in path.parts):
            continue
        body = path.read_text(encoding="utf-8", errors="replace")
        if "TODO" in body or "FIXME" in body:
            issues.append({"level": "info", "code": "todo",
                           "message": str(path.relative_to(skill_dir))})

    record["issues"] = issues
    record["level"] = "error" if any(i["level"] == "error" for i in issues) else (
        "warn" if any(i["level"] == "warn" for i in issues) else "ok")
    return record


def check_registry(pipeline_root: Path) -> list[dict]:
    issues: list[dict] = []
    registry_path = pipeline_root / "registry.json"
    if not registry_path.exists():
        return [{"level": "error", "code": "registry_missing", "message": str(registry_path)}]
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return [{"level": "error", "code": "registry_json", "message": str(exc)}]

    sys.path.insert(0, str(pipeline_root / "scripts"))
    try:
        from _roots import resolve_entry  # noqa: E402
    except ImportError:
        def resolve_entry(raw):
            p = Path(str(raw or "")).expanduser()
            return p if p.exists() else None

    seen: set[str] = set()
    for item in registry.get("skills", []):
        sid = item.get("id")
        if sid in seen:
            issues.append({"level": "error", "code": "registry_duplicate", "message": str(sid)})
        seen.add(sid)
        name = str(item.get("name") or "")
        path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{name}")
        if path is None:
            issues.append({"level": "error", "code": "registry_unresolved",
                           "message": f"{sid}/{name}: path 未解析到（{item.get('path')}）"})
            continue
        entry = resolve_entry(item.get("entry")) or (path / "SKILL.md")
        data, error = read_frontmatter(entry)
        if error:
            issues.append({"level": "error", "code": "registry_frontmatter",
                           "message": f"{sid}/{name}: {error}"})
        elif data.get("name") != name:
            issues.append({"level": "warn", "code": "registry_name_mismatch",
                           "message": f"{sid}/{name}: frontmatter={data.get('name')!r}"})
    return issues


def scan_root(root: Path, only: set[str] | None = None) -> dict:
    if not root.exists():
        return {"root": str(root), "exists": False, "skills": []}
    skills = []
    broken = []
    for child in sorted(root.iterdir()):
        try:
            is_dir = child.is_dir()
        except OSError:
            broken.append(str(child))
            continue
        if not is_dir:
            continue
        if only and child.name not in only:
            continue
        if not child.exists():
            broken.append(str(child))
            continue
        if (child / "SKILL.md").exists():
            skills.append(scan_one(child))
        else:
            skills.append({
                "dir": str(child),
                "name_dir": child.name,
                "files": count_files(child),
                "has_entry": False,
                "junction": is_junction(child),
                "level": "info",
                "issues": [{"level": "info", "code": "no_entry",
                            "message": "directory without SKILL.md"}],
            })
    return {"root": str(root), "exists": True, "skills": skills, "broken_links": broken}


def summarize(roots: list[dict], registry_issues: list[dict]) -> dict:
    entries = [s for r in roots for s in r.get("skills", [])]
    errors = [s for s in entries if s.get("level") == "error"]
    warns = [s for s in entries if s.get("level") == "warn"]
    infos = [s for s in entries if s.get("level") == "info"]
    names: dict[str, list[dict]] = {}
    for s in entries:
        name = (s.get("frontmatter") or {}).get("name")
        if name:
            names.setdefault(name, []).append({"dir": s["dir"], "junction": bool(s.get("junction"))})
    duplicate_names: dict[str, list[str]] = {}
    junction_duplicates: dict[str, list[str]] = {}
    for name, items in names.items():
        real = [x["dir"] for x in items if not x["junction"]]
        links = [x["dir"] for x in items if x["junction"]]
        if len(real) > 1:
            duplicate_names[name] = [x["dir"] for x in items]
        elif links and (real or len(links) > 1):
            junction_duplicates[name] = [x["dir"] for x in items]
    return {
        "root_count": len(roots),
        "skill_dir_count": len(entries),
        "skill_with_entry": sum(1 for s in entries if s.get("has_entry")),
        "junction_count": sum(1 for s in entries if s.get("junction")),
        "error_count": len(errors),
        "warn_count": len(warns),
        "info_count": len(infos),
        "duplicate_names": duplicate_names,
        "junction_duplicate_names": junction_duplicates,
        "registry_issues": registry_issues,
        "errors": [{"dir": s["dir"], "issues": s["issues"]} for s in errors],
        "warnings": [{"dir": s["dir"], "issues": s["issues"]} for s in warns],
    }


def to_markdown(payload: dict) -> str:
    s = payload["summary"]
    lines = [
        "# Skill 全量扫描报告",
        "",
        f"- 扫描时间：{payload['generated_at']}",
        f"- 扫描根：{s['root_count']} 个；skill 目录：{s['skill_dir_count']}；"
        f"有入口：{s['skill_with_entry']}；Junction：{s.get('junction_count', 0)}",
        f"- error：{s['error_count']}；warn：{s['warn_count']}；info：{s['info_count']}",
        f"- 真正重名：{len(s.get('duplicate_names', {}))}；"
        f"Junction/链接副本：{len(s.get('junction_duplicate_names', {}))}",
        "",
        "## 根目录",
        "",
    ]
    for root in payload["roots"]:
        lines.append(f"- `{root['root']}`：{'存在' if root.get('exists') else '不存在'}，"
                     f"{len(root.get('skills', []))} 个目录")
    lines += ["", "## Error", ""]
    if s["errors"]:
        for item in s["errors"]:
            lines.append(f"- `{item['dir']}`")
            for issue in item["issues"]:
                lines.append(f"  - [{issue['code']}] {issue['message']}")
    else:
        lines.append("- 无")
    lines += ["", "## Warning", ""]
    if s["warnings"]:
        for item in s["warnings"]:
            lines.append(f"- `{item['dir']}`")
            for issue in item["issues"]:
                lines.append(f"  - [{issue['code']}] {issue['message']}")
    else:
        lines.append("- 无")
    lines += ["", "## 真正重名 Skill", ""]
    if s["duplicate_names"]:
        for name, dirs in s["duplicate_names"].items():
            lines.append(f"- `{name}`：{len(dirs)} 处")
            for d in dirs:
                lines.append(f"  - `{d}`")
    else:
        lines.append("- 无")
    lines += ["", "## Junction / 链接副本（非独立重名）", ""]
    if s.get("junction_duplicate_names"):
        for name, dirs in s["junction_duplicate_names"].items():
            lines.append(f"- `{name}`：{len(dirs)} 处")
            for d in dirs:
                lines.append(f"  - `{d}`")
    else:
        lines.append("- 无")
    lines += ["", "## Registry", ""]
    if s["registry_issues"]:
        for issue in s["registry_issues"]:
            lines.append(f"- [{issue['level']}/{issue['code']}] {issue['message']}")
    else:
        lines.append("- 无")
    lines += ["", "## Broken links", ""]
    broken = [(root["root"], b) for root in payload["roots"] for b in root.get("broken_links", [])]
    if broken:
        for root, b in broken:
            lines.append(f"- `{b}` (under `{root}`)")
    else:
        lines.append("- 无")
    lines += [
        "",
        "## 说明",
        "",
        "- 本扫描只读，不自动修复；错误项先确认归属与上游同步策略，避免覆盖他人仓库。",
        "- `Junction / 链接副本` 不计入独立重名；真正重名才代表同一技能有两份独立安装。",
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", action="append", type=Path, default=[])
    ap.add_argument("--only", action="append", default=[])
    ap.add_argument("--prefix", default="skill-scan-report")
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    roots = args.root or host_skill_roots()
    only = set(args.only) if args.only else None
    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "roots": [scan_root(root, only) for root in roots],
        "summary": {},
    }
    payload["summary"] = summarize(payload["roots"], check_registry(PIPELINE_ROOT))
    if args.write:
        reports = PIPELINE_ROOT / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        (reports / f"{args.prefix}.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        (reports / f"{args.prefix}.md").write_text(to_markdown(payload), encoding="utf-8")
        print(f"wrote {reports / (args.prefix + '.json')}")
        print(f"wrote {reports / (args.prefix + '.md')}")
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        s = payload["summary"]
        print(
            f"roots={s['root_count']} dirs={s['skill_dir_count']} "
            f"entries={s['skill_with_entry']} "
            f"error={s['error_count']} warn={s['warn_count']} info={s['info_count']} "
            f"duplicates={len(s['duplicate_names'])} "
            f"junction_duplicates={len(s.get('junction_duplicate_names', {}))} "
            f"registry_issues={len(s['registry_issues'])}"
        )
    return 0 if payload["summary"]["error_count"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
