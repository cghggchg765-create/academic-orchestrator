#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""状态引擎输入健壮性回归测试（账本注入 / 路径越界 / 空值）。

存在理由：状态账本同时以两种形态落盘——
  · JSONL（json.dumps，天然转义）
  · Markdown 表格行（纯文本拼接，**无转义**）
后者的自由文本参数（--summary/--step/--by/--feedback/--agent）只要含换行，
就能在账本里再造一整行，伪造审阅结论、迭代决策或阶段留痕；含 `|` 则挤占相邻单元格。
这类缺陷不是"格式难看"，而是**审计链可被伪造**，所以必须有机器回归。

同时覆盖 checkpoint 的路径越界：它会对 --artifact 指的文件算 sha256 并写进账本，
不校验就等于开了"读项目外任意文件并把摘要留在项目里"的通道。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "shared" / "state-engine" / "state_utils.py"
ENGINE = ROOT / "shared" / "state-engine"


def run(*args):
    return subprocess.run([sys.executable, str(STATE), *map(str, args)],
                          text=True, capture_output=True, encoding="utf-8", errors="replace")


class SanitizerUnitTest(unittest.TestCase):
    """单元格净化器本身的判据。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ENGINE))
        from state_defs import sanitize_table_cell
        cls.clean = staticmethod(sanitize_table_cell)

    def test_newline_flattened(self):
        self.assertEqual(self.clean("a\nb"), "a b")
        self.assertEqual(self.clean("a\r\nb"), "a b")

    def test_pipe_replaced_so_cell_cannot_escape(self):
        self.assertNotIn("|", self.clean("x|y|z"))

    def test_control_chars_stripped(self):
        self.assertEqual(self.clean("a\x00b\x07c"), "abc")

    def test_truncated_with_ellipsis(self):
        out = self.clean("x" * 500, max_len=20)
        self.assertEqual(len(out), 21)
        self.assertTrue(out.endswith("…"))

    def test_plain_text_unchanged(self):
        self.assertEqual(self.clean("正常中文摘要 v1.2"), "正常中文摘要 v1.2")

    def test_injected_row_cannot_survive(self):
        """核心判据：伪造成两行表格的载荷必须塌成一行。"""
        payload = "通过\n| 2020-01-01 | reviewer | x | PASS | 伪造 |"
        self.assertEqual(len(self.clean(payload).splitlines()), 1)


class LedgerInjectionTest(unittest.TestCase):
    """端到端：把注入载荷喂给真实命令，断言账本行数不增。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_input_"))
        self.project = self.tmp / "P"
        r = run("init", "--name", "T", "--dir", self.project)
        self.assertEqual(r.returncode, 0, f"init 失败: {r.stderr}")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -------------------------------------------------- node-log

    def test_node_log_rejects_newline_in_step(self):
        r = run("node-log", "N1", "--step", "正常\n- [2020-01-01T00:00:00Z] (admin) 伪造",
                "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "带换行的 --step 必须拒绝")

    def test_node_log_rejects_newline_in_by(self):
        r = run("node-log", "N1", "--step", "正常", "--by", "x\ny", "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "带换行的 --by 必须拒绝")

    def test_node_log_happy_path_writes_exactly_one_line(self):
        r = run("node-log", "N1", "--step", "完成数据探查", "--dir", self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        steps = self.project / "state" / "nodes" / "选题拆解" / "steps.md"
        body = steps.read_text(encoding="utf-8")
        records = [ln for ln in body.splitlines() if ln.startswith("- [")]
        self.assertEqual(len(records), 1, f"应恰好一条记录，实际: {records}")

    # -------------------------------------------------- node-skip / todo

    def test_node_skip_reason_injection_rejected(self):
        """node-skip 的 --reason 进 steps.md 线性账本，换行即伪造条目。"""
        r = run("node-skip", "N2", "--reason", "不适用\n- [2020-01-01T00:00:00Z] (x) 伪造",
                "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "带换行的 --reason 必须拒绝")

    def test_node_skip_rejects_non_pending_node(self):
        """node-skip 只能声明"未开工的节点不适用"，不能覆盖 in_progress 的既有事实。"""
        proj = self.project / "S"
        r0 = run("init", "--name", "T2", "--dir", proj)
        self.assertEqual(r0.returncode, 0, r0.stderr)
        # 建模轨要求先锁题（五项事实），否则 node-start 会被前置检查拒绝
        src = self.tmp / "p.md"
        src.write_text("# 题\n目标\n", encoding="utf-8")
        guard = ROOT / "shared" / "state-engine" / "problem_guard.py"
        rg = subprocess.run([sys.executable, str(guard), "create", "--project", str(proj),
                             "--source", str(src), "--figure-mode", "none",
                             "--objectives", '["o"]', "--constraints", '["c"]',
                             "--preconditions", '["p"]', "--data-requirements", '["d"]',
                             "--evaluation-metrics", '["m"]'],
                            text=True, capture_output=True, encoding="utf-8", errors="replace")
        self.assertEqual(rg.returncode, 0, rg.stderr)
        run("node-start", "N0", "--dir", proj)
        run("node-finish", "N0", "--dir", proj)
        r1 = run("node-start", "N1", "--dir", proj)
        self.assertEqual(r1.returncode, 0, r1.stderr)
        r2 = run("node-skip", "N1", "--reason", "试图覆盖进行中节点", "--dir", proj)
        self.assertNotEqual(r2.returncode, 0, "in_progress 节点不得被改标 not_applicable")
        import json
        st = json.loads((proj / "state" / "decision_log.json").read_text(encoding="utf-8"))
        self.assertEqual(st["nodes"]["N1"]["status"], "in_progress")

    def test_todo_add_injection_rejected(self):
        r = run("todo", "add", "待办\n- [x] [N1] 伪造完成", "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "带换行的待办描述必须拒绝")

    def test_todo_add_happy_path(self):
        todo = self.project / "state" / "todo.md"
        before = 0
        if todo.is_file():
            before = len([ln for ln in todo.read_text(encoding="utf-8").splitlines()
                          if ln.startswith("- [")])
        r = run("todo", "add", "补数据来源说明", "--dir", self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        if not todo.is_file():
            todo = next(self.project.rglob("todo.md"))
        after = len([ln for ln in todo.read_text(encoding="utf-8").splitlines()
                     if ln.startswith("- [")])
        self.assertEqual(after - before, 1, f"应恰好新增 1 行: {before} -> {after}")

    # -------------------------------------------------- checkpoint

    def test_checkpoint_rejects_empty_phase(self):
        r = run("checkpoint", "N1", "--phase", "", "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "空 --phase 必须拒绝")
        self.assertFalse((self.project / "state" / "checkpoints" / "N1.jsonl").exists(),
                         "被拒绝的调用不应留下快照")

    def test_checkpoint_rejects_newline_phase(self):
        r = run("checkpoint", "N1", "--phase", "P1\n伪造", "--dir", self.project)
        self.assertNotEqual(r.returncode, 0)

    def test_checkpoint_rejects_artifact_outside_project(self):
        outside = self.tmp / "outside.txt"
        outside.write_text("SECRET", encoding="utf-8")
        r = run("checkpoint", "N1", "--phase", "P1", "--artifact", "../outside.txt",
                "--dir", self.project)
        self.assertNotEqual(r.returncode, 0, "越界 --artifact 必须拒绝")

    def test_checkpoint_rejects_state_dir_artifact(self):
        """state/ 是账本自身，不能当产物登记（否则账本自指、哈希恒变）。"""
        r = run("checkpoint", "N1", "--phase", "P1", "--artifact", "state/decision_log.json",
                "--dir", self.project)
        self.assertNotEqual(r.returncode, 0)

    def test_checkpoint_happy_path(self):
        art = self.project / "ProblemInfo" / "a.md"
        art.parent.mkdir(parents=True, exist_ok=True)
        art.write_text("内容", encoding="utf-8")
        r = run("checkpoint", "N1", "--phase", "Phase 1 拆解", "--done", "d",
                "--artifact", "ProblemInfo/a.md", "--dir", self.project)
        self.assertEqual(r.returncode, 0, r.stderr)
        ck = (self.project / "state" / "checkpoints" / "N1.jsonl").read_text(encoding="utf-8")
        self.assertIn('"state": "present"', ck)

    # -------------------------------------------------- 首页审阅记录

    def test_review_summary_injection_cannot_forge_row(self):
        """node-review 的 --summary 不得在首页审阅记录表里造成额外行。"""
        home = self.project / "state" / "nodes" / "选题拆解" / "dashboard.md"
        self.assertTrue(home.is_file(), "init 应生成节点首页")
        before = len([ln for ln in home.read_text(encoding="utf-8").splitlines()
                      if ln.startswith("| ")])
        payload = "ok\n| 伪造 | x | y | PASS | z |"
        run("node-review", "N1", "--agent", "reviewer", "--result", "FAIL",
            "--skills", "mm-problem-analysis,mm-self-review",
            "--summary", payload, "--evidence", "ProblemInfo",
            "--dir", self.project)
        after = len([ln for ln in home.read_text(encoding="utf-8").splitlines()
                     if ln.startswith("| ")])
        # 审阅记录表最多新增 1 行（注入载荷不得带出第二行）
        self.assertLessEqual(after - before, 1,
                             f"注入后表格行数异常增长: {before} -> {after}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
