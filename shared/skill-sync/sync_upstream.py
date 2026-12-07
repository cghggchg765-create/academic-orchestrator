#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-sync：上游快照 + 本地定制层（overlay）+ 三方合并的同步引擎。

## 为什么需要它

外部技能（nature-*、drawio、aris 等）在本机**不是 git 仓库**，只是一份复制
快照。直接 ``cp`` 上游会覆盖掉我们对它们的适配（路径改写、门禁接线、
bug 修复），不覆盖又永远收不到上游更新。旧做法是"只比对不覆盖"，于是
本地慢慢腐化；``~/.zcode/skill-sources`` 那种"缓存里再套一层仓库"的布局
又制造了第二份真相源。

本模块把三者分开，各存一份、各司其职：

::

    <sync_root>/
      snapshots/<name>/       上游当前快照（可随时整体重建，不参与推理）
      baselines/<name>/       上次同步时的"我们装的那一版"（三方合并的 base）
      overlays/<name>/        我们自己的改动层（只存差异，永远优先）
      reports/                每次同步的差异与冲突报告

## 三方合并规则（每文件独立判定）

记 base=上次基线、ours=当前安装、theirs=上游新快照：

=== ====== ====== ============================================
#   ours   theirs 动作
=== ====== ====== ============================================
1   未改    任意   直接用 theirs 覆盖（这就是"自动更新"）
2   改了    同 ours 保留 ours（上游也没动，无冲突）
3   改了    不同    ours 与 theirs 都对 base 改过 → 尝试逐行合并；
                 仍冲突则写 ours，并把 theirs 落到 ``.theirs`` 副本 + 记报告
4   新增    -      上游新增文件直接落地
5   删除    -      上游已删的文件，本地未改则删除
=== ====== ====== ============================================

overlay 目录保存的是"我们相对 base 的改动"，因此：

* 上游更新不会冲掉定制：合并时 ours 优先，overlay 也随之更新；
* 需要重建安装时，先铺 theirs 再叠 overlay 就能还原我们的版本；
* 想审计"我们到底改了什么"，直接 diff baselines 与 overlays 即可。

## 用法

::

    python sync_upstream.py status                     # 各技能漂移概览
    python sync_upstream.py pull --all                 # 拉全部上游快照
    python sync_upstream.py sync --all --apply         # 拉取并自动覆盖（保留定制）
    python sync_upstream.py sync --name drawio-skill   # 只同步一个
    python sync_upstream.py overlay --name drawio-skill  # 把本地改动捕获进 overlay

默认 ``--dry-run``：只报告将做什么，不写安装目录。真正落地必须显式 ``--apply``。
"""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

DEFAULT_SYNC_ROOT = Path.home() / ".zcode" / "skill-sync"
DEFAULT_INSTALL_ROOT = Path.home() / ".zcode" / "skills"

ALLOWED_SCHEME = "https"
ALLOWED_HOST = "codeload.github.com"
REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")
REF_NAME = re.compile(r"^[A-Za-z0-9._/-]{1,120}$")

IGNORED_DIRS = {".git", "__pycache__", "node_modules", ".pytest_cache", ".mypy_cache",
                ".venv", "venv", ".idea", ".vscode"}
IGNORED_SUFFIXES = {".pyc", ".pyo"}


# ---------------------------------------------------------------- 基础工具

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_texty(path: Path) -> bool:
    return path.suffix.lower() in {
        ".md", ".py", ".json", ".yaml", ".yml", ".txt", ".xml", ".drawio", ".tex",
        ".csv", ".html", ".css", ".js", ".ts", ".sh", ".ps1", ".toml", ".cfg", ".ini",
    }


def normalize(data: bytes) -> bytes:
    """把 CRLF 统一成 LF，用于"仅换行差异"的判定与合并。"""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def walk_files(root: Path) -> dict[str, Path]:
    """返回 root 下所有"参与同步"的文件，键为 POSIX 相对路径。"""
    out: dict[str, Path] = {}
    if not root.is_dir():
        return out
    for dirpath, dirnames, filenames in os.walk(root, topdown=True):
        dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix in IGNORED_SUFFIXES or name == ".DS_Store":
                continue
            try:
                rel = path.relative_to(root).as_posix()
            except ValueError:
                continue
            out[rel] = path
    return out


def read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except OSError:
        return b""


def fingerprint(path: Path) -> str:
    """内容指纹：文本走归一化换行后的 hash，二进制走原样 hash。"""
    data = read_bytes(path)
    if is_texty(path):
        return sha256_bytes(normalize(data))
    return sha256_bytes(data)


def index_tree(root: Path) -> dict[str, str]:
    return {rel: fingerprint(p) for rel, p in walk_files(root).items()}


# ---------------------------------------------------------------- 下载与解压（加固）

def is_public_ip(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError):
        return False
    if not infos:
        return False
    for info in infos:
        try:
            ip = ipaddress.ip_address(info[4][0])
        except ValueError:
            return False
        if (ip.is_private or ip.is_loopback or ip.is_link_local
                or ip.is_reserved or ip.is_multicast or ip.is_unspecified):
            return False
    return True


def build_archive_url(repo: str, ref: str) -> str:
    if not REPO_NAME.match(repo or ""):
        raise ValueError(f"repo 不合规: {repo!r}")
    if not REF_NAME.match(ref or "") or ".." in (ref or ""):
        raise ValueError(f"ref 不合规: {ref!r}")
    url = f"{ALLOWED_SCHEME}://{ALLOWED_HOST}/{repo}/zip/refs/heads/{ref}"
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != ALLOWED_SCHEME or parsed.hostname != ALLOWED_HOST:
        raise ValueError(f"URL 不在白名单: {url}")
    if not is_public_ip(parsed.hostname or ""):
        raise ValueError(f"主机解析到非公网地址: {parsed.hostname}")
    return url


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != ALLOWED_SCHEME or parsed.hostname != ALLOWED_HOST:
            raise ValueError(f"拒绝重定向到: {newurl}")
        if not is_public_ip(parsed.hostname or ""):
            raise ValueError(f"重定向主机解析到非公网地址: {parsed.hostname}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url: str, destination: Path, timeout: int = 120, attempts: int = 3) -> None:
    """下载归档，带重试。

    大仓库（nature-skills / scanpy 等 200MB+）常出现 IncompleteRead 或连接重置，
    单次失败就放弃会让整轮同步半途而废；这里重试并在每次重试前清空残文件。
    """
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        opener = urllib.request.build_opener(_SafeRedirect)
        request = urllib.request.Request(url, headers={"User-Agent": "skill-sync/1.0"})
        try:
            with opener.open(request, timeout=timeout) as response:
                destination.write_bytes(response.read())
            return
        except Exception as exc:  # noqa: BLE001 - 网络类错误统一重试
            last = exc
            destination.unlink(missing_ok=True)
            if attempt == attempts:
                break
            time.sleep(min(2 * attempt, 6))
    raise RuntimeError(f"下载失败（重试 {attempts} 次）: {type(last).__name__}: {last}")


def safe_extract(zip_path: Path, destination: Path) -> None:
    """逐成员校验后再写入，不用 extractall。"""
    destination.mkdir(parents=True, exist_ok=True)
    root = destination.resolve()
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            name = member.filename
            if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name):
                raise RuntimeError(f"unsafe zip member (absolute): {name}")
            if ".." in Path(name).parts:
                raise RuntimeError(f"unsafe zip member (traversal): {name}")
            mode = (member.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise RuntimeError(f"unsafe zip member (symlink): {name}")
            target = (destination / name).resolve()
            if target != root and root not in target.parents:
                raise RuntimeError(f"unsafe zip member (escape): {name}")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(member) as src, target.open("wb") as dst:
                shutil.copyfileobj(src, dst)


# ---------------------------------------------------------------- 三方合并

def merge_text(base: bytes, ours: bytes, theirs: bytes) -> tuple[bytes, bool]:
    """对单个文本文件做三方合并。

    做法：以 base 为基准求"我们改了哪些行"和"上游改了哪些行"。只在两者都改
    同一区域时才冲突。无 ``difflib`` 之外依赖，行为可预测、可复查。

    返回 ``(内容, 是否冲突)``。冲突时内容为 ours（本地优先），上游版本另存。
    """
    import difflib

    base_l = normalize(base).decode("utf-8", "surrogateescape").splitlines(keepends=True)
    ours_l = normalize(ours).decode("utf-8", "surrogateescape").splitlines(keepends=True)
    theirs_l = normalize(theirs).decode("utf-8", "surrogateescape").splitlines(keepends=True)

    ours_ops = difflib.SequenceMatcher(None, base_l, ours_l).get_opcodes()
    theirs_ops = difflib.SequenceMatcher(None, base_l, theirs_l).get_opcodes()

    # 把"谁改了 base 的哪段"整理成 (start, end, replacement, source)
    def changed_spans(ops, lines, tag_self):
        spans = []
        for tag, i1, i2, j1, j2 in ops:
            if tag == "equal":
                continue
            spans.append((i1, i2, lines[j1:j2], tag_self))
        return spans

    ours_spans = changed_spans(ours_ops, ours_l, "ours")
    theirs_spans = changed_spans(theirs_ops, theirs_l, "theirs")

    def overlaps(a, b):
        # 插入点(零长度)与相邻区间视为重叠，保守处理
        a1, a2 = a[0], a[1]
        b1, b2 = b[0], b[1]
        if a1 == a2 or b1 == b2:
            return a1 <= b2 and b1 <= a2
        return max(a1, b1) < min(a2, b2)

    conflicts = [(o, t) for o in ours_spans for t in theirs_spans if overlaps(o, t)]
    if conflicts:
        return normalize(ours), True

    # 无冲突：把两边的改动都应用到 base 上（按起点排序，从后往前替换）
    merged = list(base_l)
    edits = sorted(ours_spans + theirs_spans, key=lambda s: (s[0], s[1]), reverse=True)
    for start, end, repl, _src in edits:
        merged[start:end] = repl
    return "".join(merged).encode("utf-8", "surrogateescape"), False


def decide_action(base_fp: str | None, ours_fp: str | None, theirs_fp: str | None) -> str:
    """判定单文件应执行的动作。

    顺序要紧：先判"完全相同"，再判"谁没改过"。否则 base==ours==theirs 时会
    被 ``ours==base`` 抢先命中当成 ``update``，导致每次同步都空写一遍。
    """
    if ours_fp is None:
        if theirs_fp is None:
            return "skip"
        # base 有、ours 无 = 我们主动删了：保留删除意图（上游即使还在也不恢复）
        # base 无、ours 无 = 上游新增：正常落地
        return "keep_local_deleted" if base_fp is not None else "add"
    if theirs_fp is None:
        return "keep_deleted_upstream" if base_fp is not None else "keep_local_only"
    if base_fp is None:
        return "add_conflict_local_only" if ours_fp != theirs_fp else "add"
    if ours_fp == theirs_fp:
        return "same"            # 三方或两方已一致，无需动作
    if ours_fp == base_fp:
        return "update"          # 我们没改，直接跟随上游
    if theirs_fp == base_fp:
        return "keep_custom"     # 上游没动，保留我们的版本
    return "merge"               # 双方都改，需要逐行合并


# ---------------------------------------------------------------- 技能清单

def load_registry(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def iter_sources(registry: dict):
    """统一读取所有上游来源清单。

    支持三种形态：
      * figure-pipeline ``upstream-sources.json`` 的 ``sources[]``（含 member/member_glob）
      * 仓库根 ``upstream-sources.json`` 的 ``sources[]``（含 tier/kind/provides）
      * registry 里的 ``skills[].repo``（退化为"整仓 = 技能"）
    """
    seen: set[str] = set()

    def emit(item: dict) -> dict | None:
        repo = str(item.get("repo") or "").strip()
        if not repo or repo in {"LOCAL_ONLY", "doubao builtin"} or item.get("reference_only"):
            return None
        repo = repo.replace("https://github.com/", "").replace("http://github.com/", "")
        repo = repo.removesuffix(".git").strip("/")
        name = str(item.get("name") or item.get("id") or "")
        if not repo or not name:
            return None
        return {
            "id": item.get("id") or name,
            "name": name,
            "repo": repo,
            "ref": item.get("ref", "main"),
            "member": item.get("member", ""),
            "member_glob": item.get("member_glob", ""),
            "nested_zip": bool(item.get("nested_zip")),
            "member_prefix": item.get("member_prefix"),
            "cache_name": item.get("cache_name", name),
            "local_entry": item.get("local_entry") or "",
            "tier": item.get("tier", ""),
            "kind": item.get("kind", ""),
            "provides": list(item.get("provides") or []),
            "sync_mode": item.get("sync_mode", "auto"),
            "layout_note": item.get("layout_note", ""),
            "local_alias": item.get("local_alias", ""),
        }

    for src in registry.get("sources", []):
        got = emit(src)
        if got and got["name"] not in seen:
            seen.add(got["name"])
            yield got
    for item in registry.get("skills", []):
        name = str(item.get("name") or "")
        if name in seen:
            continue
        got = emit(item)
        if got:
            seen.add(name)
            yield got


def expand_bundle(source: dict) -> list[dict]:
    """把"一个仓库含多个技能"的 bundle 展开成逐技能同步任务。

    例：nature-skills 仓库里有 23 个 nature-*；aris 有 87 个子技能。
    这些技能的安装位置是 ``~/.zcode/skills/<子技能名>``，而上游路径是
    ``<repo>/skills/<子技能名>``。bundle 未经展开时只能整仓比对，会把
    仓库里其它内容误当成"技能文件"。
    """
    provides = [p for p in source.get("provides", []) if p]
    if not provides or source.get("member"):
        return [source]
    # member_prefix 为空或 None 都表示"子技能直接在仓库根"（AI-Research-SKILLs 布局）；
    # 未指定时默认 skills/（nature-skills / aris 布局）。
    prefix = source.get("member_prefix", "skills")
    out = []
    for sub in provides:
        out.append({**source,
                    "id": sub,                 # 子技能各自独立，不能共用父 bundle 的 id
                    "bundle_id": source.get("id") or source.get("name"),
                    "name": sub,
                    "cache_name": source.get("cache_name") or source["name"],
                    "member": f"{prefix}/{sub}" if prefix else sub,
                    "local_entry": f"$SKILLS_ROOT/{sub}"})
    return out


def resolve_local(sync_root: Path, name: str, local_entry: str,
                  local_alias: str = "") -> Path | None:
    """定位已安装目录：优先用 registry 给的入口，其次常见根。

    ``local_alias`` 处理"上游仓库名 ≠ 本地技能目录名"（如 figures4papers 仓库
    装成 scientific-figure-making），否则会误报"本地未安装"。
    """
    if local_entry and "$SKILLS_ROOT" not in local_entry:
        p = Path(local_entry).expanduser()
        if p.is_dir():
            return p
    candidates = [name] + ([local_alias] if local_alias else [])
    for root in (DEFAULT_INSTALL_ROOT, Path.home() / ".agents" / "skills"):
        for cand_name in candidates:
            cand = root / cand_name
            if cand.is_dir():
                return cand
    return None


# ---------------------------------------------------------------- 主流程

def latest_member(root: Path, pattern: str) -> Path | None:
    """在上游仓库根目录下按通配找最新的发行 zip（只允许单层模式）。"""
    if "/" in pattern or "\\" in pattern or ".." in pattern:
        return None
    matches = [p for p in root.glob(pattern) if p.is_file() and p.parent == root]
    if not matches:
        return None

    def version_key(path: Path) -> tuple:
        m = re.search(r"v?(\d+)\.(\d+)\.(\d+)([a-z]?)", path.name, re.I)
        if not m:
            return (0, 0, 0, "")
        major, minor, patch, suffix = m.groups()
        return (int(major), int(minor), int(patch), suffix.lower())

    return max(matches, key=version_key)


def extract_member(snapshot_root: Path, archive: Path) -> Path:
    """把发行 zip 解到快照内并返回真正的技能根目录。

    有些上游仓库把技能打包成 zip 放在仓库根（根目录其余内容是演示图），
    例如 paper-framework-figure-studio-pro。此时"仓库快照"不等于"技能本体"。
    """
    stem = re.sub(r"[^A-Za-z0-9._-]", "_", archive.stem)[:80] or "member"
    nested = snapshot_root / "_nested" / stem
    if nested.exists():
        shutil.rmtree(nested)
    safe_extract(archive, nested)
    tops = [p for p in nested.iterdir() if p.is_dir()]
    if len(tops) == 1:
        return tops[0]
    if tops:
        return nested
    raise RuntimeError(f"发行 zip 内没有目录: {archive.name}")


class SkillSync:
    def __init__(self, sync_root: Path, install_root: Path | None = None):
        self.sync_root = sync_root
        self.install_root = install_root or DEFAULT_INSTALL_ROOT
        self.snapshots = sync_root / "snapshots"
        self.baselines = sync_root / "baselines"
        self.overlays = sync_root / "overlays"
        self.reports = sync_root / "reports"
        for d in (self.snapshots, self.baselines, self.overlays, self.reports):
            d.mkdir(parents=True, exist_ok=True)

    # ---- 快照

    def pull(self, source: dict, timeout: int = 120) -> dict:
        name = str(source.get("id") or source["name"])
        dest = self.snapshots / name
        repo_key = str(source["repo"])
        # 同一仓库被多个技能共享时（nature-skills / aris 等 bundle），
        # 只下一次归档，其余从本次运行的仓库缓存里复制对应 member。
        # 缓存放系统临时目录：它只是运行期周转，不该长期占盘（曾占 669MB）。
        cache_root = Path(os.environ.get("SKILL_SYNC_REPO_CACHE")
                          or Path(tempfile.gettempdir()) / "skill-sync-repos")
        repo_cache = cache_root / re.sub(r"[^A-Za-z0-9_.-]", "_", repo_key)
        if repo_cache.is_dir() and source.get("_repo_cached"):
            repo_root = repo_cache
            member = str(source.get("member") or "")
            if member:
                if ".." in Path(member).parts:
                    raise RuntimeError(f"member 含 ..: {member}")
                repo_root = repo_root / member
            if not repo_root.is_dir():
                raise RuntimeError(f"member 不存在: {member}")
            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(repo_root, dest)
            return {"name": name, "repo": repo_key, "ref": source.get("ref", "main"),
                    "files": len(walk_files(dest)), "snapshot": str(dest),
                    "reused_repo_cache": True}

        url = build_archive_url(repo_key, str(source.get("ref", "main")))
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "upstream.zip"
            download(url, archive, timeout=timeout)
            raw = Path(tmp) / "raw"
            safe_extract(archive, raw)
            tops = [p for p in raw.iterdir() if p.is_dir()]
            if len(tops) != 1:
                raise RuntimeError(f"归档顶层目录不唯一: {[p.name for p in tops]}")
            repo_root = tops[0]

            # 整仓缓存一份，供同仓库其它技能复用
            if repo_cache.exists():
                shutil.rmtree(repo_cache)
            repo_cache.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(repo_root, repo_cache)

            # 技能本体可能不在仓库根：member 指定子目录，member_glob 指定打包 zip。
            member = str(source.get("member") or "")
            member_glob = str(source.get("member_glob") or "")
            if member:
                if ".." in Path(member).parts:
                    raise RuntimeError(f"member 含 ..: {member}")
                repo_root = repo_root / member
                if not repo_root.is_dir():
                    raise RuntimeError(f"member 不存在: {member}")
            elif member_glob:
                bundle = latest_member(repo_root, member_glob)
                if bundle is None:
                    raise RuntimeError(f"未找到发行包: {member_glob}")
                repo_root = extract_member(raw, bundle)

            if dest.exists():
                shutil.rmtree(dest)
            shutil.copytree(repo_root, dest)
        return {"name": name, "repo": repo_key, "ref": source.get("ref", "main"),
                "files": len(walk_files(dest)), "snapshot": str(dest)}

    def cleanup_repo_cache(self) -> None:
        """清掉整仓缓存（只在一次同步运行期间需要，不必长期占盘）。"""
        cache_root = Path(os.environ.get("SKILL_SYNC_REPO_CACHE")
                          or Path(tempfile.gettempdir()) / "skill-sync-repos")
        if cache_root.is_dir():
            shutil.rmtree(cache_root, ignore_errors=True)
        legacy = self.snapshots / "_repos"
        if legacy.is_dir():
            shutil.rmtree(legacy, ignore_errors=True)

    def plan(self, name: str, local: Path, upstream: Path) -> dict:
        if not upstream.is_dir() or not walk_files(upstream):
            # 快照缺失/为空时必须硬失败：空快照会被当成"上游删光了所有文件"，
            # 静默算出 keep_deleted_upstream 就会真的把安装目录删空。
            raise RuntimeError(
                f"上游快照缺失或为空: {upstream}（先跑 --pull；若刚清理过缓存请重建）")
        if not local.is_dir():
            raise RuntimeError(f"本地安装目录不存在: {local}")
        base_dir = self.baselines / name
        base_ready = base_dir.is_dir() and bool(walk_files(base_dir))
        base = index_tree(base_dir)
        ours = index_tree(local)
        theirs = index_tree(upstream)

        actions: dict[str, str] = {}
        for rel in sorted(set(base) | set(ours) | set(theirs)):
            act = decide_action(base.get(rel), ours.get(rel), theirs.get(rel))
            # 没有可用基线时，"上游没有这个文件"不能解释成"上游删除了它"——
            # 那只说明基线丢了。此时一律保留本地文件，绝不批量删除。
            if not base_ready and act == "keep_deleted_upstream":
                act = "keep_local_only"
            actions[rel] = act

        counts: dict[str, int] = {}
        for act in actions.values():
            counts[act] = counts.get(act, 0) + 1
        return {"name": name, "local": str(local), "upstream": str(upstream),
                "actions": actions, "counts": counts,
                "base_ready": base_ready}

    def apply(self, name: str, local: Path, upstream: Path, plan: dict) -> dict:
        """按三方规则写回安装目录，并把我们的改动固化进 overlay。

        安全护栏（防止一次误判毁掉整个技能）：

        1. **删除比例闸门**：若要删除的文件超过上游文件总数的 30%（且绝对数 >10），
           整个 apply 中止，改为报告冲突。历史上曾因基线错位把"上游没有的文件"
           误判成"上游已删除"，一次性删掉 4160 个文件。
        2. **SKILL.md 保护**：任何情况下都不删除安装目录里的 SKILL.md；
           若上游确实没有了 SKILL.md，说明该来源不是技能，应改清单而不是删文件。
        """
        base_dir = self.baselines / name
        overlay_dir = self.overlays / name
        base = index_tree(base_dir)
        ours_files = walk_files(local)
        theirs_files = walk_files(upstream)

        # ---- 删除闸门（apply 前先算，命中就整体拒绝）
        delete_plan = [rel for rel, act in plan["actions"].items()
                       if act == "keep_deleted_upstream"]
        upstream_count = max(len(theirs_files), 1)
        if len(delete_plan) > 10 and len(delete_plan) / upstream_count > 0.3:
            raise RuntimeError(
                f"拒绝执行：计划删除 {len(delete_plan)} 个文件，"
                f"占上游文件总数 {upstream_count} 的 "
                f"{len(delete_plan) / upstream_count:.0%}（阈值 30%）。"
                f"这通常意味着基线错位或快照取自错误层级——请先核对 baselines/{name}"
                f" 与 snapshots/{name} 是否为同一个技能根，再重试。")
        if "SKILL.md" in delete_plan:
            raise RuntimeError(
                f"拒绝执行：计划删除 {name}/SKILL.md。技能入口不得被同步删除；"
                f"若上游确实已无该文件，请修改 upstream-sources.json 的来源定义。")

        written, deleted, conflicts, custom_kept = [], [], [], []
        for rel, act in plan["actions"].items():
            ours_path = ours_files.get(rel)
            theirs_path = theirs_files.get(rel)
            target = local / rel

            if act == "update":
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(theirs_path, target)
                written.append(rel)
            elif act == "add":
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(theirs_path, target)
                written.append(rel)
            elif act == "same":
                pass
            elif act in ("keep_custom", "add_conflict_local_only", "keep_local_only",
                         "keep_local_deleted"):
                custom_kept.append(rel)
            elif act == "keep_deleted_upstream":
                # 上游删了、我们没改过 → 跟随删除
                if target.exists():
                    target.unlink()
                    deleted.append(rel)
            elif act == "merge":
                base_bytes = read_bytes(base_dir / rel) if (base_dir / rel).exists() else b""
                merged, conflicted = merge_text(base_bytes, read_bytes(ours_path),
                                                read_bytes(theirs_path))
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(merged)
                if conflicted:
                    conflicts.append(rel)
                    side = target.with_suffix(target.suffix + ".theirs")
                    side.write_bytes(normalize(read_bytes(theirs_path)))
                else:
                    written.append(rel)

        # 固化 overlay：以"上游本次给了什么"为参照，记录我们相对上游的净差异。
        # 参照系必须是 theirs（上游快照），不是刚被同步过的 local——否则
        # 同步后 local == base，overlay 会被误判为空，定制就丢了。
        if overlay_dir.exists():
            shutil.rmtree(overlay_dir)
        overlay_dir.mkdir(parents=True, exist_ok=True)
        theirs_index = index_tree(upstream)
        overlay_files: list[str] = []
        overlay_deleted: list[str] = []
        for rel, path in walk_files(local).items():
            theirs_path = upstream / rel
            if theirs_path.exists() and fingerprint(theirs_path) == fingerprint(path):
                continue
            dest = overlay_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
            overlay_files.append(rel)
        # 上游有、本地没有的文件 = 我们主动删掉了。
        for rel in theirs_index:
            if not (local / rel).exists():
                overlay_deleted.append(rel)
        (overlay_dir / "overlay-manifest.json").write_text(
            json.dumps({
                "skill": name,
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "upstream_ref": str(upstream),
                "files": overlay_files,
                "deleted": overlay_deleted,
                "note": "customized files relative to upstream; deleted = upstream files removed locally",
            }, ensure_ascii=False, indent=2), encoding="utf-8")

        # 本次同步后的安装状态成为下一次的基线
        if base_dir.exists():
            shutil.rmtree(base_dir)
        shutil.copytree(local, base_dir,
                        ignore=shutil.ignore_patterns(*IGNORED_DIRS, *IGNORED_SUFFIXES))

        return {"name": name, "written": written, "deleted": deleted,
                "conflicts": conflicts, "custom_kept": custom_kept,
                "overlay_files": overlay_files}


def render_report(results: list[dict], mode: str) -> str:
    lines = [
        "# skill-sync 报告",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 模式：`{mode}`",
        "",
        "| 技能 | 更新 | 新增 | 保留定制 | 合并冲突 | 删除 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        c = r.get("counts", {})
        lines.append(
            f"| {r['name']} | {c.get('update', 0)} | {c.get('add', 0)} | "
            f"{c.get('keep_custom', 0) + c.get('keep_local_only', 0) + c.get('add_conflict_local_only', 0)} | "
            f"{c.get('merge', 0)} | {c.get('keep_deleted_upstream', 0)} |")
    lines += ["", "## 明细", ""]
    for r in results:
        if "error" in r:
            lines.append(f"- **{r['name']}**：ERROR {r['error']}")
            continue
        detail = r.get("applied") or {}
        lines.append(f"- **{r['name']}**：写 {len(detail.get('written', []))}、"
                     f"删 {len(detail.get('deleted', []))}、"
                     f"冲突 {len(detail.get('conflicts', []))}、"
                     f"overlay {len(detail.get('overlay_files', []))} 个文件")
        for rel in detail.get("conflicts", [])[:10]:
            lines.append(f"  - 冲突：`{rel}`（已保留本地版，上游版见 `{rel}.theirs`）")
    return "\n".join(lines) + "\n"


def merge_source_lists(repo_root: Path) -> dict:
    """合并"仓库根全库清单"与"figure-pipeline 技能级清单"。

    仓库根 ``upstream-sources.json`` 覆盖全部上游，但只记来源、不记"技能在仓库
    里的哪一层"；``member``/``member_glob``/``nested_zip``/``member_prefix`` 这些
    打包细节只有 figure-pipeline 的清单写全。两者合并后才是可执行的真实来源表。

    合并规则：同名（或同 id）条目的打包字段以 figure 清单为准；figure 独有的
    来源直接补进来。
    """
    full_path = repo_root / "upstream-sources.json"
    figure_path = repo_root / "skills" / "figure-pipeline" / "upstream-sources.json"
    full = load_registry(full_path) if full_path.exists() else {}
    figure = load_registry(figure_path) if figure_path.exists() else {}

    PACK_FIELDS = ("member", "member_glob", "nested_zip", "member_prefix",
                   "cache_name", "ref", "local_entry", "name")
    detail: dict[str, dict] = {}
    for src in figure.get("sources", []):
        if src.get("name"):
            detail[str(src["name"])] = src
        if src.get("id"):
            detail[str(src["id"])] = src

    merged: list[dict] = []
    for src in full.get("sources", []):
        extra = detail.get(str(src.get("name") or "")) or detail.get(str(src.get("id") or ""))
        if extra:
            merged.append({**src, **{k: v for k, v in extra.items() if k in PACK_FIELDS}})
        else:
            merged.append(src)

    known = {str(s.get("name") or s.get("id")) for s in merged}
    for src in figure.get("sources", []):
        if str(src.get("name")) not in known:
            merged.append(src)
    return {"sources": merged}


def main() -> int:
    ap = argparse.ArgumentParser(description="上游快照 + overlay 定制层同步")
    ap.add_argument("--sync-root", type=Path,
                    default=Path(os.environ.get("SKILL_SYNC_ROOT", str(DEFAULT_SYNC_ROOT))))
    ap.add_argument("--install-root", type=Path, default=DEFAULT_INSTALL_ROOT)
    ap.add_argument("--sources", type=Path,
                    help="registry/upstream-sources JSON；默认读 figure-pipeline 的")
    ap.add_argument("--name", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--pull", action="store_true", help="只拉快照")
    ap.add_argument("--sync", action="store_true", help="拉快照并三方合并")
    ap.add_argument("--apply", action="store_true", help="真正写入安装目录（默认 dry-run）")
    ap.add_argument("--overlay", action="store_true", help="只把当前本地差异捕获进 overlay")
    ap.add_argument("--status", action="store_true", help="只报告漂移")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--timeout", type=int, default=120)
    args = ap.parse_args()

    repo_root = Path(__file__).resolve().parents[2]
    if args.sources:
        registry = load_registry(args.sources)
    else:
        registry = merge_source_lists(repo_root)

    raw_sources = list(iter_sources(registry))
    sources: list[dict] = []
    for src in raw_sources:
        sources.extend(expand_bundle(src))
    if args.name:
        wanted = {n.casefold() for n in args.name}
        sources = [s for s in sources if str(s["name"]).casefold() in wanted]
    if not sources:
        print("没有匹配的上游来源；用 --sources 指定清单", file=sys.stderr)
        return 2

    syncer = SkillSync(args.sync_root, args.install_root)
    results: list[dict] = []
    pulled_repos: set[str] = set()

    for idx, source in enumerate(sources, 1):
        name = str(source["name"])
        sync_key = str(source.get("id") or name)
        record: dict = {"name": name, "repo": source["repo"]}
        if not args.json:
            print(f"[{idx}/{len(sources)}] {name} …", file=sys.stderr, flush=True)
        # 同仓库的第二个及后续技能直接复用仓库缓存，不再重复下载。
        source = dict(source)
        source["_repo_cached"] = source["repo"] in pulled_repos
        try:
            if source.get("sync_mode") == "manual":
                # 结构不同构的来源（整仓 clone + 技能铺平）不参与自动合并：
                # 三方比对会把整仓内容误当技能文件，只会制造噪声与误删风险。
                record["skipped"] = "sync_mode=manual"
                if source.get("layout_note") and not args.json:
                    print(f"    跳过自动合并：{source['layout_note'][:80]}…", file=sys.stderr)
                results.append(record)
                continue
            if args.status:
                local = resolve_local(syncer.sync_root, name, source.get("local_entry", ""),
                                        source.get("local_alias", ""))
                snap = syncer.snapshots / sync_key
                if local is None:
                    record["error"] = "本地未安装"
                elif not snap.is_dir():
                    record["error"] = "无快照（先 --pull）"
                else:
                    record.update(syncer.plan(sync_key, local, snap))
            else:
                if args.pull or args.sync:
                    record["pull"] = syncer.pull(source, timeout=args.timeout)
                    pulled_repos.add(source["repo"])
                local = resolve_local(syncer.sync_root, name, source.get("local_entry", ""),
                                        source.get("local_alias", ""))
                snap = syncer.snapshots / sync_key
                if local is None:
                    record["error"] = "本地未安装，跳过合并"
                elif not snap.is_dir():
                    record["error"] = "无快照，跳过合并"
                else:
                    plan = syncer.plan(sync_key, local, snap)
                    record.update(plan)
                    if (args.sync or args.overlay) and args.apply:
                        record["applied"] = syncer.apply(sync_key, local, snap, plan)
        except Exception as exc:  # noqa: BLE001 - 单个来源失败不连坐
            record["error"] = f"{type(exc).__name__}: {exc}"
        results.append(record)

    mode = "apply" if args.apply else "dry-run"
    syncer.cleanup_repo_cache()
    report_path = syncer.reports / f"sync-{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"
    report_path.write_text(render_report(results, mode), encoding="utf-8")

    if args.json:
        print(json.dumps({"mode": mode, "report": str(report_path), "results": results},
                         ensure_ascii=False, indent=2))
    else:
        for r in results:
            if "error" in r:
                print(f"[ERROR] {r['name']}: {r['error']}")
                continue
            c = r.get("counts", {})
            print(f"[{r['name']}] " + " ".join(f"{k}={v}" for k, v in sorted(c.items())))
            detail = r.get("applied")
            if detail:
                print(f"  写={len(detail['written'])} 删={len(detail['deleted'])} "
                      f"冲突={len(detail['conflicts'])} overlay={len(detail['overlay_files'])}")
                for rel in detail["conflicts"][:5]:
                    print(f"    冲突 {rel} → 保留本地，上游版 {rel}.theirs")
        print(f"\nreport: {report_path}")

    errors = [r for r in results if "error" in r]
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
