#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文表达纪律检查的回归测试。

对应真实反馈：
  · 摘要要严格一页（800 字必然溢页）
  · 图表标题太长、标题与图注/表注没分开
  · 假设太长太多（应 3-4 条核心）
  · 公式太少、推论部分太薄
  · 正文过长过详
  · 第 30 页 Conclusion 溢出页面
  · 表格要与正文齐框（不得超出、也不得缩在中间）

每条判据都要有「合格样本不报 + 违规样本必报」两个方向，防止检查本身失效。
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LINT = ROOT / "scripts" / "paper_discipline_lint.py"


class DisciplineLintTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_paper_"))
        self.project = self.tmp / "P"
        self.tex = self.project / "ReportPaper" / "LaTeX" / "sections"
        self.tex.mkdir(parents=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -------------------------------------------------- helpers

    def _write(self, name: str, body: str) -> Path:
        p = self.tex / name
        p.write_text(body, encoding="utf-8")
        return p

    def _run(self, *extra) -> tuple[int, dict]:
        r = subprocess.run([sys.executable, str(LINT), "--root", str(self.project),
                            "--json", *extra],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return r.returncode, json.loads(r.stdout)

    def _kinds(self, *extra) -> list[str]:
        _, rep = self._run(*extra)
        return [f["kind"] for f in rep["findings"]]

    # -------------------------------------------------- A/B：标题长度与三层分工

    def test_short_caption_passes(self):
        self._write("res.tex",
                    "\\begin{figure}\n\\includegraphics{a.png}\n"
                    "\\caption{覆盖宽度随距离变化}\n\\end{figure}\n")
        self.assertNotIn("caption_too_long", self._kinds("--only", "caption"))

    def test_long_caption_flagged(self):
        """标题过长必须报——折行会把图表下挤造成版面漂移。"""
        self._write("res.tex",
                    "\\begin{figure}\n\\includegraphics{a.png}\n"
                    "\\caption{基于改进粒子群算法的多目标优化模型在三种不同测线方向上的覆盖宽度对比结果展示}\n"
                    "\\end{figure}\n")
        self.assertIn("caption_too_long", self._kinds("--only", "caption"))

    def test_caption_with_data_source_flagged(self):
        """标题塞数据来源 = 三层没分开。"""
        self._write("res.tex",
                    "\\caption{覆盖宽度对比（数据来源：Code/output/fig1.csv）}\n")
        self.assertIn("caption_scope_violation", self._kinds("--only", "caption"))

    def test_caption_with_conclusion_flagged(self):
        """标题里写结论 = 越界（结论属于正文）。"""
        self._write("res.tex", "\\caption{三种算法对比表明 A 显著优于 B}\n")
        self.assertIn("caption_scope_violation", self._kinds("--only", "caption"))

    def test_note_too_long_flagged(self):
        self._write("res.tex",
                    "{\\footnotesize 注：本表数据由本文模型在 32 核服务器上运行 5 次重复实验取均值，"
                    "误差棒为 95% 置信区间，完整代码与逐条明细见提交包独立附件，不在本文重复。}\n")
        self.assertIn("note_too_long", self._kinds("--only", "note"))

    # -------------------------------------------------- C：假设条数

    def test_three_assumptions_pass(self):
        self._write("model.tex",
                    "\\section{模型假设}\n"
                    "假设1：忽略风阻。\n理由：速度低。\n作用：简化动力学方程。\n\n"
                    "假设2：材料均匀。\n理由：工艺稳定。\n作用：密度视为常数。\n\n"
                    "假设3：忽略热损失。\n理由：时长短。\n作用：能量守恒简化。\n")
        self.assertNotIn("too_many_assumptions", self._kinds("--only", "assumption"))

    def test_eight_assumptions_flagged(self):
        """8 条假设必须报（旧规则本身允许 ≤8，正是要改的）。"""
        body = "\\section{模型假设}\n" + "\n".join(
            f"假设{i}：内容{i}。\n理由：r{i}。\n作用：a{i}。\n" for i in range(1, 9))
        self._write("model.tex", body)
        kinds = self._kinds("--only", "assumption")
        self.assertIn("too_many_assumptions", kinds)

    # -------------------------------------------------- D：公式密度

    def test_low_formula_density_flagged(self):
        self._write("model.tex", "\\section{模型建立}\n只有文字，没有任何公式。\n")
        self.assertIn("formula_density_low", self._kinds("--only", "formula"))

    def test_enough_formulas_pass(self):
        body = "\\section{模型建立}\n" + "".join(
            f"\\begin{{equation}}\nf_{i}(x) = x + {i}\n\\end{{equation}}\n" for i in range(1, 14))
        self._write("model.tex", body)
        self.assertNotIn("formula_density_low", self._kinds("--only", "formula"))

    # -------------------------------------------------- E：表格齐框

    def test_resizebox_table_flagged(self):
        """用 resizebox 缩字号塞入 = 禁止（同篇字号会不一致）。"""
        self._write("res.tex",
                    "\\begin{table}\n\\centering\n\\caption{对比}\n"
                    "\\resizebox{\\textwidth}{!}{\\begin{tabular}{lcc}a&b&c\\end{tabular}}\n"
                    "\\end{table}\n")
        self.assertIn("table_resizebox", self._kinds("--only", "table"))

    def test_table_without_textwidth_flagged(self):
        """固定列宽表格未声明与正文同宽 → 报。"""
        self._write("res.tex",
                    "\\begin{table}\n\\centering\n\\caption{对比}\n"
                    "\\begin{tabular}{lcc}a&b&c\\end{tabular}\n\\end{table}\n")
        self.assertIn("table_not_full_width", self._kinds("--only", "table"))

    def test_tabularx_textwidth_passes(self):
        self._write("res.tex",
                    "\\begin{table}\n\\centering\n\\caption{对比}\n"
                    "\\begin{tabularx}{\\textwidth}{lXX}a&b&c\\end{tabularx}\n\\end{table}\n")
        kinds = self._kinds("--only", "table")
        self.assertNotIn("table_not_full_width", kinds)
        self.assertNotIn("table_resizebox", kinds)

    # -------------------------------------------------- F：摘要

    def test_overlong_abstract_flagged(self):
        """摘要 700+ 字必须报（国赛版式下必然溢页）。"""
        long_text = "本文研究了一个非常重要的问题。" * 60  # ~900 汉字
        self._write("abstract.tex", f"\\section*{{摘要}}\n{long_text}\n")
        self.assertIn("abstract_too_long", self._kinds("--only", "abstract"))

    def test_abstract_with_formula_flagged(self):
        self._write("abstract.tex",
                    "\\section*{摘要}\n" + "本文建立了模型并求解得到结果。" * 20 +
                    "\n\\begin{equation}\nf(x)=x\n\\end{equation}\n")
        self.assertIn("abstract_has_float_or_formula", self._kinds("--only", "abstract"))

    def test_reasonable_abstract_passes(self):
        body = "本文针对三个子问题分别建立了优化模型并求解。" * 30  # ~600 汉字
        self._write("abstract.tex", f"\\section*{{摘要}}\n{body}\n")
        kinds = self._kinds("--only", "abstract")
        self.assertNotIn("abstract_too_long", kinds)
        self.assertNotIn("abstract_has_float_or_formula", kinds)

    # -------------------------------------------------- G：冗长

    def test_process_narration_flagged(self):
        self._write("model.tex", "我们首先分析了数据，然后发现了规律，最后建立了模型。\n")
        self.assertIn("verbose_text", self._kinds("--only", "verbose"))

    def test_internal_process_language_flagged(self):
        self._write("model.tex", "经过 5 轮迭代后模型精度提升；与上一版本相比有明显改善。\n")
        self.assertIn("verbose_text", self._kinds("--only", "verbose"))

    def test_clean_text_passes(self):
        self._write("model.tex", "目标函数如式(1)所示，约束条件由式(2)给出。\n")
        self.assertNotIn("verbose_text", self._kinds("--only", "verbose"))

    # -------------------------------------------------- 整体

    def test_clean_project_passes_strict(self):
        """全部合规时 --strict 退出码必须为 0（防检查器恒报）。"""
        self._write("model.tex",
                    "\\section{模型假设}\n"
                    "假设1：忽略风阻。\n理由：速度低。\n作用：简化方程。\n\n"
                    "假设2：材料均匀。\n理由：工艺稳定。\n作用：密度常数。\n\n"
                    "假设3：边界绝热。\n理由：时长短。\n作用：省去热传导项。\n\n"
                    "\\section{模型建立}\n"
                    + "".join(f"\\begin{{equation}}\nf_{i}=x\n\\end{{equation}}\n" for i in range(13)))
        r = subprocess.run([sys.executable, str(LINT), "--root", str(self.project), "--strict"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, f"合规项目不应 FAIL:\n{r.stdout[:600]}")

    def test_too_few_assumptions_is_advisory(self):
        """假设少于 3 条应为 P1 提醒（不阻断）——短文/简报可能确实只需 1-2 条。"""
        self._write("model.tex",
                    "\\section{模型假设}\n"
                    "假设1：忽略风阻。\n理由：速度低。\n作用：简化方程。\n\n"
                    "\\section{模型建立}\n"
                    + "".join(f"\\begin{{equation}}\nf_{i}=x\n\\end{{equation}}\n" for i in range(13)))
        _, rep = self._run("--only", "assumption")
        few = [f for f in rep["findings"] if f["kind"] == "too_few_assumptions"]
        self.assertTrue(few, "假设少于 3 条应给出 too_few_assumptions")
        self.assertEqual(few[0].get("severity"), "P1", "下限检查必须是 P1（不阻断）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
