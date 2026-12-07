#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill-sync 三方合并与同步规则测试。

覆盖：
  * 三方合并的四种基本情形（非重叠/同区域/仅我方/仅上游）
  * decide_action 的判定顺序（三方全等必须判 same，不能判 update）
  * CRLF 归一：仅换行差异不算内容漂移
  * overlay 捕获：本地定制被记录，且同步后仍然存在
  * 上游删除我未改的文件 → 跟随删除；我改过的 → 保留
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "shared" / "skill-sync"))

import sync_upstream as su  # noqa: E402


# ---------------------------------------------------------------- 三方合并

def test_merge_non_overlapping_keeps_both():
    out, conflict = su.merge_text(b"a\nb\nc\nd\ne\n", b"A\nb\nc\nd\ne\n", b"a\nb\nc\nd\nE\n")
    assert conflict is False
    assert b"A" in out and b"E" in out
    assert out.count(b"\n") == 5


def test_merge_same_region_conflicts_and_keeps_ours():
    out, conflict = su.merge_text(b"a\nb\nc\n", b"a\nOURS\nc\n", b"a\nTHEIRS\nc\n")
    assert conflict is True
    assert out == b"a\nOURS\nc\n"


def test_merge_ours_only():
    out, conflict = su.merge_text(b"a\nb\n", b"a\nOURS\n", b"a\nb\n")
    assert conflict is False and b"OURS" in out


def test_merge_theirs_only():
    out, conflict = su.merge_text(b"a\nb\n", b"a\nb\n", b"a\nTHEIRS\n")
    assert conflict is False and b"THEIRS" in out


def test_merge_adjacent_lines_not_conflict():
    """相邻但不同行不算冲突——否则任何邻近修改都会被误报。"""
    out, conflict = su.merge_text(b"1\n2\n3\n4\n", b"1\nTWO\n3\n4\n", b"1\n2\n3\nFOUR\n")
    assert conflict is False
    assert b"TWO" in out and b"FOUR" in out


# ---------------------------------------------------------------- 动作判定

def test_all_identical_is_same_not_update():
    """回归：三方全等曾被 ours==base 抢先判成 update，导致每次同步空写。"""
    assert su.decide_action("x", "x", "x") == "same"


def test_ours_unmodified_follows_upstream():
    assert su.decide_action("x", "x", "y") == "update"


def test_theirs_unmodified_keeps_custom():
    assert su.decide_action("x", "z", "x") == "keep_custom"


def test_both_modified_needs_merge():
    assert su.decide_action("x", "z", "w") == "merge"


def test_add_and_delete_cases():
    assert su.decide_action(None, None, "y") == "add"
    assert su.decide_action("x", "x", None) == "keep_deleted_upstream"
    assert su.decide_action(None, "z", None) == "keep_local_only"


# ---------------------------------------------------------------- 换行归一

def test_normalize_crlf():
    assert su.normalize(b"a\r\nb\r\n") == b"a\nb\n"


def test_fingerprint_ignores_line_endings(tmp_path: Path):
    lf = tmp_path / "lf.md"
    crlf = tmp_path / "crlf.md"
    lf.write_bytes(b"line1\nline2\n")
    crlf.write_bytes(b"line1\r\nline2\r\n")
    assert su.fingerprint(lf) == su.fingerprint(crlf)


# ---------------------------------------------------------------- 端到端同步

def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def test_apply_preserves_customization(tmp_path: Path):
    """上游更新全部文件，但我们改过 SKILL.md——它必须被保留并进 overlay。"""
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    _write(local, "SKILL.md", "upstream text\nOUR CUSTOM LINE\n")
    _write(local, "references/a.md", "old a\n")
    # 上游两个文件都改了：SKILL.md 保持原文（我们只加了行），a.md 换成新版
    _write(upstream, "SKILL.md", "upstream text\n")
    _write(upstream, "references/a.md", "new a\n")
    _write(upstream, "scripts/new.py", "print('new')\n")

    syncer = su.SkillSync(tmp_path / "sync")
    # 基线 = 上次同步时的状态（SKILL.md 原文，a.md 旧版）
    _write(syncer.baselines / "demo", "SKILL.md", "upstream text\n")
    _write(syncer.baselines / "demo", "references/a.md", "old a\n")

    plan = syncer.plan("demo", local, upstream)
    assert plan["actions"]["references/a.md"] == "update"
    assert plan["actions"]["scripts/new.py"] == "add"
    # SKILL.md：上游未改（base==theirs），我们改了 → 保留我们的版本
    assert plan["actions"]["SKILL.md"] == "keep_custom"

    result = syncer.apply("demo", local, upstream, plan)
    # 定制保住
    assert "OUR CUSTOM LINE" in (local / "SKILL.md").read_text(encoding="utf-8")
    # 上游更新落地
    assert (local / "references/a.md").read_text(encoding="utf-8") == "new a\n"
    assert (local / "scripts/new.py").exists()
    # overlay 记录定制
    assert (syncer.overlays / "demo" / "SKILL.md").exists()
    manifest = (syncer.overlays / "demo" / "overlay-manifest.json").read_text(encoding="utf-8")
    assert "SKILL.md" in manifest


def test_apply_follows_upstream_delete_for_unmodified(tmp_path: Path):
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    _write(local, "gone.md", "same\n")
    _write(upstream, "keep.md", "same\n")
    syncer = su.SkillSync(tmp_path / "sync")
    _write(syncer.baselines / "demo", "gone.md", "same\n")
    _write(syncer.baselines / "demo", "keep.md", "same\n")

    plan = syncer.plan("demo", local, upstream)
    assert plan["actions"]["gone.md"] == "keep_deleted_upstream"
    syncer.apply("demo", local, upstream, plan)
    assert not (local / "gone.md").exists()


def test_overlay_records_locally_deleted_files(tmp_path: Path):
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    _write(local, "keep.md", "x\n")
    _write(local, "removed_by_us.md", "y\n")   # 先装上，再"我们删掉"
    _write(upstream, "keep.md", "x\n")
    _write(upstream, "removed_by_us.md", "y\n")
    syncer = su.SkillSync(tmp_path / "sync")
    _write(syncer.baselines / "demo", "keep.md", "x\n")
    _write(syncer.baselines / "demo", "removed_by_us.md", "y\n")
    (local / "removed_by_us.md").unlink()

    plan = syncer.plan("demo", local, upstream)
    result = syncer.apply("demo", local, upstream, plan)
    manifest = su.json.loads(
        (syncer.overlays / "demo" / "overlay-manifest.json").read_text(encoding="utf-8"))
    assert "removed_by_us.md" in manifest["deleted"]
    # 本地主动删除的项进 custom_kept（保留删除意图），不进 deleted（deleted 专指跟随上游删除）
    assert "removed_by_us.md" in result["custom_kept"]


def test_bundle_expansion_splits_subskills():
    """nature-skills 这类 bundle 必须展开成逐技能任务，否则整仓比对会错位。"""
    bundle = {"name": "nature-skills", "repo": "Yuan1z0825/nature-skills",
              "kind": "skill_bundle", "provides": ["nature-figure", "nature-writing"]}
    out = su.expand_bundle(bundle)
    assert [x["name"] for x in out] == ["nature-figure", "nature-writing"]
    assert all(x["member"].startswith("skills/") for x in out)


def test_archive_url_rejects_ssrf():
    """repo/ref 被篡改时不能构造出指向内网的 URL。"""
    for bad in ("../etc/passwd", "a b/c", "http://127.0.0.1/x", ""):
        with pytest.raises(ValueError):
            su.build_archive_url(bad, "main")
    with pytest.raises(ValueError):
        su.build_archive_url("ok/repo", "../../etc")


# ---------------------------------------------------------------- 安全护栏

def test_no_baseline_never_plans_deletion(tmp_path: Path):
    """回归：基线丢失时曾把"上游没有的文件"误判成"上游已删除"，删掉 4160 个文件。

    没有可用基线 → 无法区分"上游删除"与"基线错位"，必须保留本地文件。
    """
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    for i in range(50):
        _write(local, f"f{i}.md", "x\n")
    _write(upstream, "only.md", "x\n")
    syncer = su.SkillSync(tmp_path / "sync")

    plan = syncer.plan("demo", local, upstream)
    assert plan["base_ready"] is False
    assert "keep_deleted_upstream" not in plan["actions"].values()


def test_apply_refuses_mass_deletion(tmp_path: Path):
    """删除比例超过 30% 时必须整体中止，而不是把技能删空。"""
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    for i in range(40):
        _write(local, f"f{i}.md", "x\n")
    _write(local, "SKILL.md", "skill\n")
    _write(upstream, "SKILL.md", "skill\n")
    syncer = su.SkillSync(tmp_path / "sync")
    # 基线里 40 个文件都在，上游只剩 1 个 —— 危险场景
    for i in range(40):
        _write(syncer.baselines / "demo", f"f{i}.md", "x\n")
    _write(syncer.baselines / "demo", "SKILL.md", "skill\n")

    plan = syncer.plan("demo", local, upstream)
    assert plan["counts"].get("keep_deleted_upstream", 0) == 40
    with pytest.raises(RuntimeError, match="拒绝执行"):
        syncer.apply("demo", local, upstream, plan)
    assert len(list(local.glob("f*.md"))) == 40


def test_apply_refuses_to_delete_skill_md(tmp_path: Path):
    """技能入口不得被同步删除。"""
    local = tmp_path / "installed"
    upstream = tmp_path / "upstream"
    _write(local, "SKILL.md", "old\n")
    _write(local, "a.md", "x\n")
    _write(upstream, "a.md", "x\n")
    syncer = su.SkillSync(tmp_path / "sync")
    _write(syncer.baselines / "demo", "SKILL.md", "old\n")
    _write(syncer.baselines / "demo", "a.md", "x\n")

    plan = syncer.plan("demo", local, upstream)
    assert plan["actions"]["SKILL.md"] == "keep_deleted_upstream"
    with pytest.raises(RuntimeError, match="SKILL.md"):
        syncer.apply("demo", local, upstream, plan)
    assert (local / "SKILL.md").exists()
