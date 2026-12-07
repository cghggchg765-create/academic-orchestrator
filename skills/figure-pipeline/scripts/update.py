#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure-pipeline 更新入口。

同步统一由 ``shared/skill-sync/sync_upstream.py`` 承担（上游快照 +
overlay 定制层 + 三方合并）。本脚本只做两件事：

* 转发到 sync 引擎（``--status`` / ``--sync`` / ``--pull``）；
* 对 clone 布局保留 ``--pull-git`` 这条后路。

旧 ``~/.zcode/skill-sources`` 布局已废弃并删除：那套"缓存里再套一层仓库"
制造了第二份真相源，且无法区分"上游更新"与"我们的定制"。

用法：
    python scripts/update.py --status                # 看各技能漂移
    python scripts/update.py --sync --all            # 拉取 + 三方合并（dry-run）
    python scripts/update.py --sync --all --apply    # 真正写入（保留定制）
    python scripts/update.py --pull-git --deep       # clone 布局走 git pull
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL_ROOT = HERE.parent
REGISTRY = SKILL_ROOT / "registry.json"
SOURCES_FILE = SKILL_ROOT / "upstream-sources.json"
DOCTOR = HERE / "doctor.py"
SYNC_ENGINE = SKILL_ROOT.parents[1] / "shared" / "skill-sync" / "sync_upstream.py"

sys.path.insert(0, str(HERE))
try:
    from _roots import resolve_entry  # noqa: E402
except ImportError:  # 单独拷贝脚本时降级
    def resolve_entry(raw):
        p = Path(str(raw or "")).expanduser()
        return p if p.exists() else None


def run(args: list[str], cwd: Path | None = None, timeout: int = 180) -> subprocess.CompletedProcess:
    return subprocess.run(args, cwd=str(cwd) if cwd else None, capture_output=True,
                          text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, shell=False)


# ---------------------------------------------------------------- 转发到 sync 引擎

def delegate_sync(args: argparse.Namespace) -> int:
    """把同步请求转给 sync 引擎，保证合并逻辑只有一处实现。"""
    if not SYNC_ENGINE.exists():
        print(f"sync 引擎缺失: {SYNC_ENGINE}", file=sys.stderr)
        print("请确认插件完整安装（shared/skill-sync/ 随插件分发）", file=sys.stderr)
        return 2
    argv = [sys.executable, str(SYNC_ENGINE),
            "--sources", str(args.sources),
            "--install-root", str(Path.home() / ".zcode" / "skills")]
    if args.all:
        argv.append("--all")
    for name in args.name:
        argv += ["--name", name]
    if args.status:
        argv.append("--status")
    elif args.sync:
        argv.append("--sync")
    elif args.pull:
        argv.append("--pull")
    if args.apply:
        argv.append("--apply")
    if args.json:
        argv.append("--json")
    argv += ["--timeout", str(args.timeout)]
    proc = run(argv, timeout=1800)
    if proc.stdout:
        print(proc.stdout, end="")
    if proc.stderr:
        print(proc.stderr, end="", file=sys.stderr)
    return proc.returncode


# ---------------------------------------------------------------- clone 布局：git pull

def repo_root(path: Path | None) -> Path | None:
    if path is None:
        return None
    out = run(["git", "-C", str(path), "rev-parse", "--show-toplevel"], timeout=30)
    if out.returncode == 0 and out.stdout.strip():
        return Path(out.stdout.strip())
    return None


def git_head(path: Path) -> str:
    out = run(["git", "-C", str(path), "log", "-1", "--format=%h %ad", "--date=short"], timeout=30)
    return out.stdout.strip() if out.returncode == 0 else "not-a-git-repo"


def git_mode(args: argparse.Namespace) -> int:
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    seen: dict[Path, str] = {}
    for item in reg.get("skills", []):
        path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{item.get('name')}")
        root = repo_root(path)
        if root is not None and root not in seen:
            seen[root] = str(item.get("name"))
    if not seen:
        print("没有可更新的 git 仓库（当前为平铺安装，请改用 --sync）")
        return 0
    failures = 0
    for root, name in seen.items():
        before = git_head(root)
        if args.dry_run:
            print(f"[dry-run] {name}: {root} @ {before}")
            continue
        # 清除本机可能存在的失效代理配置，否则 pull 必然失败。
        proc = run(["git", "-c", "http.proxy=", "-c", "https.proxy=", "-C", str(root),
                    "pull", "--ff-only"], timeout=args.timeout)
        after = git_head(root)
        if proc.returncode != 0:
            failures += 1
            print(f"[FAIL] {name}: {root}\n  {proc.stderr.strip()[:300]}")
        else:
            changed = "（无变化）" if before == after else f"{before} → {after}"
            print(f"[OK] {name}: {changed}")
    if args.check_only:
        return 0
    return run_doctor(args.deep) or (1 if failures else 0)


def run_doctor(deep: bool) -> int:
    if not DOCTOR.exists():
        print(f"doctor.py 缺失: {DOCTOR}", file=sys.stderr)
        return 1
    argv = [sys.executable, str(DOCTOR)] + (["--deep"] if deep else [])
    return run(argv, timeout=300).returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", type=Path, default=SOURCES_FILE)
    ap.add_argument("--name", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--status", action="store_true", help="只看漂移，不拉取")
    ap.add_argument("--sync", action="store_true", help="拉取 + 三方合并")
    ap.add_argument("--pull", action="store_true", help="只拉快照")
    ap.add_argument("--apply", action="store_true", help="真正写入（默认 dry-run）")
    ap.add_argument("--pull-git", action="store_true", dest="pull_git")
    ap.add_argument("--check-only", action="store_true", dest="check_only")
    ap.add_argument("--dry-run", action="store_true", dest="dry_run")
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    if args.pull_git or args.dry_run:
        return git_mode(args)
    if args.status or args.sync or args.pull:
        return delegate_sync(args)
    # 无子命令：默认比对一次（只读），再跑自检。
    args.status = True
    return delegate_sync(args) or run_doctor(args.deep)


if __name__ == "__main__":
    raise SystemExit(main())
