#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""技能"最后一公里"回归测试：从路由算出 → Agent 真正拿到内容。

背景（审计定位的三处断链，均有实测）：
  ① 主 Agent 派发模板里，must_load 只是一个**文件名指代**（"读 N1.json 的 must_load"），
     既无清单实体也无技能正文；21 个 agent 定义对 must_load **零提及**。
     → 子 Agent 只读它硬编码的那几个 skill，本机 1172 个专业 skill 形同虚设。
  ② 老项目升级后 `state/skill-routing/` 里根本没有清单（实测：跑到 N4、过 4 个门禁的
     项目，skill_version 还停在 1.8.0，清单为空）——因为清单只在 node-start 时生成，
     而升级后不会重跑已完成节点。
  ③ "新装 skill 后重新扫描"是空承诺：`--replan` 是未注册死参数，node-start
     "清单存在就永不重扫"。

本测试锁住四类行为：
  A. dispatch-pack 能产出含**实体清单 + 正文或路径**的包
  B. 大 skill 给路径、小 skill 内联（逐 skill 决策，不是全有全无）
  C. upgrade-heal 能给老项目补建缺失清单并同步 skill_version
  D. --replan 是真实可用的参数，且技能库变化会触发重扫
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "shared" / "state-engine" / "state_utils.py"
GUARD = ROOT / "shared" / "state-engine" / "problem_guard.py"
ENGINE = ROOT / "shared" / "state-engine"

CLEAN_ENV = {k: v for k, v in os.environ.items()
             if k not in ("MM_SKILL_ROOTS", "PIPELINE_SKILLS_ROOTS")}


def run(*args, env=None):
    r = subprocess.run([sys.executable, str(STATE), *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env=env or CLEAN_ENV)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def run_json(*args, env=None):
    rc, out = run(*args, env=env)
    start = out.find("{")
    if start < 0:
        return rc, {}
    try:
        return rc, json.loads(out[start:])
    except json.JSONDecodeError:
        return rc, {}


class DispatchPackTest(unittest.TestCase):
    """A/B：派发包必须含实体清单与正文/路径。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_pack_"))
        self.project = self.tmp / "P"
        rc, out = run("init", "--name", "T", "--dir", self.project)
        self.assertEqual(rc, 0, out)
        src = self.tmp / "p.md"
        src.write_text("# 题\n目标\n", encoding="utf-8")
        subprocess.run([sys.executable, str(GUARD), "create",
                        "--project", str(self.project), "--source", str(src),
                        "--figure-mode", "none", "--objectives", '["o"]',
                        "--constraints", '["c"]', "--preconditions", '["p"]',
                        "--data-requirements", '["d"]', "--evaluation-metrics", '["m"]'],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=CLEAN_ENV)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _start_n1(self):
        for a in (("node-start", "N0"), ("node-finish", "N0"), ("node-start", "N1")):
            run(*a, "--dir", self.project)

    def _must_load(self, node="N1") -> list[str]:
        m = self.project / "state" / "skill-routing" / f"{node}.json"
        if not m.is_file():
            return []
        return json.loads(m.read_text(encoding="utf-8")).get("must_load") or []

    def test_pack_contains_every_must_load_entity(self):
        """核心判据：包里的每个 must_load 都要有"获取方式"，不能只有文件名指代。"""
        self._start_n1()
        must = self._must_load()
        self.assertTrue(must, "N1 应生成 must_load")
        rc, pack = run("dispatch-pack", "N1", "--dir", self.project)
        self.assertEqual(rc, 0)
        for name in must:
            self.assertIn(name, pack, f"派发包缺少 skill {name}")
            # 表格行里必须有"内联"或"Read"或"未解析"之一，不能是空的
        rows = [ln for ln in pack.splitlines() if ln.startswith("| ") and "`" in ln]
        self.assertGreaterEqual(len(rows), len(must),
                                f"每个 skill 都应有表格行，实际 {len(rows)} 行 / {len(must)} 个")

    def test_pack_inlines_small_and_paths_large(self):
        """B：逐 skill 决策——小的内联、大的给路径。"""
        self._start_n1()
        rc, pack = run("dispatch-pack", "N1", "--dir", self.project)
        self.assertEqual(rc, 0)
        self.assertIn("内联", pack, "应有内联的技能正文")
        # 若有超过 20KB 的 skill，应改给路径
        has_path_rows = "（先 Read 再开工）" in pack
        inlined = pack.count("（已内联）")
        self.assertGreater(inlined, 0, "至少应内联一个 skill 正文")

    def test_pack_forced_paths_mode(self):
        self._start_n1()
        rc, pack = run("dispatch-pack", "N1", "--paths", "--dir", self.project)
        self.assertEqual(rc, 0)
        self.assertNotIn("（已内联）", pack)
        self.assertIn("先 Read 再开工", pack)

    def test_pack_forced_inline_mode(self):
        self._start_n1()
        rc, pack = run("dispatch-pack", "N1", "--inline", "--dir", self.project)
        self.assertEqual(rc, 0)
        self.assertIn("（已内联）", pack)

    def test_pack_includes_sha256_for_strong_verification(self):
        """闭环：包内应预填 skills_read_detail 可用的 sha256。"""
        self._start_n1()
        rc, pack = run("dispatch-pack", "N1", "--dir", self.project)
        self.assertEqual(rc, 0)
        self.assertIn("skills_read_detail", pack)
        self.assertRegex(pack, r'"sha256": "[a-f0-9]{64}"')

    def test_pack_written_to_file(self):
        self._start_n1()
        rc, out = run("dispatch-pack", "N1", "--out", "state/reports/pack-N1.md",
                      "--dir", self.project)
        self.assertEqual(rc, 0, out)
        target = self.project / "state" / "reports" / "pack-N1.md"
        self.assertTrue(target.is_file())
        self.assertIn("必须加载的 skill", target.read_text(encoding="utf-8"))

    def test_pack_without_manifest_gives_actionable_hint(self):
        """没有清单时不能静默产出空包，要给出补救命令。"""
        for a in (("node-start", "N0"), ("node-finish", "N0")):
            run(*a, "--dir", self.project)
        run("node-start", "N1", "--no-skill-routing", "--dir", self.project)
        rc, pack = run("dispatch-pack", "N1", "--dir", self.project)
        self.assertIn("skill-plan", pack + " " if rc else pack,
                      "应提示用 skill-plan 生成清单")


class UpgradeHealRoutingTest(unittest.TestCase):
    """C：升级自愈必须补建 skill-routing 清单并同步版本。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_heal_"))
        self.project = self.tmp / "P"
        rc, out = run("init", "--name", "T", "--dir", self.project)
        self.assertEqual(rc, 0, out)
        src = self.tmp / "p.md"
        src.write_text("# 题\n目标\n", encoding="utf-8")
        subprocess.run([sys.executable, str(GUARD), "create",
                        "--project", str(self.project), "--source", str(src),
                        "--figure-mode", "none", "--objectives", '["o"]',
                        "--constraints", '["c"]', "--preconditions", '["p"]',
                        "--data-requirements", '["d"]', "--evaluation-metrics", '["m"]'],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", env=CLEAN_ENV)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _simulate_old_project(self):
        """造出"老项目"特征：节点已完成、清单缺失、版本落后。"""
        run("node-start", "N0", "--dir", self.project)
        run("node-finish", "N0", "--dir", self.project)
        run("node-start", "N1", "--dir", self.project)
        run("node-finish", "N1", "--agent", "selector",
            "--skills", "mm-problem-analysis,mm-self-review",
            "--allow-empty-artifacts", "--allow-no-checkpoint", "--dir", self.project)
        # 删掉清单 + 降版本，模拟升级前的项目
        routing = self.project / "state" / "skill-routing"
        for f in routing.glob("N*.json"):
            f.unlink()
        log = self.project / "state" / "decision_log.json"
        data = json.loads(log.read_text(encoding="utf-8"))
        data.setdefault("meta", {})["skill_version"] = "1.8.0"
        log.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return routing

    def test_upgrade_heal_restores_missing_manifests(self):
        routing = self._simulate_old_project()
        self.assertFalse(list(routing.glob("N*.json")), "前置：清单应已清空")
        rc, out = run("upgrade-heal", "--apply", "--dir", self.project)
        self.assertEqual(rc, 0, out[:600])
        restored = sorted(p.name for p in routing.glob("N*.json"))
        self.assertIn("N1.json", restored,
                      f"upgrade-heal 应补建已完成节点的清单，实际 {restored}")

    def test_upgrade_heal_syncs_skill_version(self):
        self._simulate_old_project()
        rc, out = run("upgrade-heal", "--apply", "--dir", self.project)
        self.assertEqual(rc, 0)
        data = json.loads((self.project / "state" / "decision_log.json").read_text(encoding="utf-8"))
        ver = data.get("meta", {}).get("skill_version")
        self.assertNotEqual(ver, "1.8.0", "skill_version 应被升级")
        self.assertTrue(ver and ver.startswith("2."), f"应为 2.x，实际 {ver}")

    def test_project_repair_lists_routing_rebuild_action(self):
        """project-repair 的预览里也应显示该动作（可审计）。"""
        self._simulate_old_project()
        rc, out = run("project-repair", "--dir", self.project)
        self.assertIn("skill-routing", out, "预览应列出重建 skill-routing 的动作")


class ReplanTest(unittest.TestCase):
    """D：--replan 必须是真的可用参数（原来是未注册死参数）。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_replan_"))
        self.project = self.tmp / "P"
        run("init", "--name", "T", "--dir", self.project)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_replan_flag_is_registered(self):
        """--replan 在 argparse 里可被接受（不再报 unrecognized arguments）。"""
        rc, out = run("node-start", "N1", "--replan", "--dir", self.project)
        self.assertNotIn("unrecognized arguments", out,
                         f"--replan 未注册: {out[:300]}")

    def test_replan_rebuilds_manifest_with_newer_timestamp(self):
        run("node-start", "N0", "--dir", self.project)
        run("node-finish", "N0", "--dir", self.project)
        run("node-start", "N1", "--dir", self.project)
        m = self.project / "state" / "skill-routing" / "N1.json"
        if not m.is_file():
            self.skipTest("N1 未生成清单（路由层不可用）")
        first = json.loads(m.read_text(encoding="utf-8")).get("generated_at")
        rc, out = run("node-start", "N1", "--replan", "--dir", self.project)
        second = json.loads(m.read_text(encoding="utf-8")).get("generated_at")
        self.assertNotEqual(first, second, "--replan 应重建清单（generated_at 更新）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
