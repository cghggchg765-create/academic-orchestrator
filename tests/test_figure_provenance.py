#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图来源二分法（数据图 / 示意图）与"论文图 ≠ 代码产出"检测的回归测试。

背景
----
规程原本要求"所有图必须由代码生成，只落 Code/output/figures/"。但框架图/流程图
是示意图——它的"数据"是结构关系而非数值，用 matplotlib 硬画既丑又不可再编辑。
真实事故：main.py 调 vis_framework.py 用 matplotlib 重画一份更差的框架图，而论文
用的是 drawio 导出的那张 → 论文图与代码产出不一致（评审最敏感的问题）。

本测试锁住三条判据：
  E. external_diagram 必须登记可编辑源，且源文件真实存在
  F. drawio 源与 matplotlib 重画脚本并存 = FAIL（避免两份不一致的框架图）
  G. 普通数据图脚本不误报（只命中结构图语义 + 绘图元语 + 写 figures 三者同时成立）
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
STATE = ROOT / "shared" / "state-engine" / "state_utils.py"
LINT = ROOT / "scripts" / "fig_caption_lint.py"

LIST_HEADER = ("| 编号 | 文件名 | 分类目录 | 用途 | 对应论文章节 | data_class "
               "| figure_source | source_file |\n"
               "|---|---|---|---|---|---|---|---|\n")


class DiagramProvenanceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_diag_"))
        self.project = self.tmp / "P"
        r = subprocess.run([sys.executable, str(STATE), "init", "--name", "T",
                            "--dir", str(self.project)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.rf = self.project / "ResultFigures"
        self.rf.mkdir(exist_ok=True)
        self.code = self.project / "Code"
        self.code.mkdir(exist_ok=True)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -------------------------------------------------- helpers

    def _list(self, row: str) -> None:
        (self.rf / "figure-list.md").write_text(LIST_HEADER + row + "\n", encoding="utf-8")

    def _findings(self) -> list[dict]:
        r = subprocess.run([sys.executable, str(LINT), "--root", str(self.project), "--json"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return json.loads(r.stdout)["findings"]

    def _kinds(self) -> list[str]:
        return [f["kind"] for f in self._findings()]

    def _write(self, rel: str, text: str) -> Path:
        p = self.project / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
        return p

    # -------------------------------------------------- E：源文件登记

    def test_diagram_without_source_file_fails(self):
        self._list("| 图1 | fig1_framework.png | framework | 框架图 | 3 "
                   "| model_simulation | external_diagram | - |")
        self.assertIn("diagram_source_not_declared", self._kinds())

    def test_diagram_with_missing_source_fails(self):
        self._list("| 图1 | fig1_framework.png | framework | 框架图 | 3 "
                   "| model_simulation | external_diagram "
                   "| ResultFigures/framework/fig1.drawio |")
        self.assertIn("diagram_source_missing", self._kinds())

    def test_diagram_with_existing_source_passes(self):
        self._write("ResultFigures/framework/fig1.drawio", "<mxGraphModel/>")
        self._write("Code/visualization/publish_framework.py",
                    "import shutil\n"
                    "def publish():\n"
                    "    shutil.copy('ResultFigures/framework/fig1.drawio.png',\n"
                    "                'output/figures/fig1_framework.png')\n")
        self._list("| 图1 | fig1_framework.png | framework | 框架图 | 3 "
                   "| model_simulation | external_diagram "
                   "| ResultFigures/framework/fig1.drawio |")
        kinds = self._kinds()
        self.assertNotIn("diagram_source_not_declared", kinds)
        self.assertNotIn("diagram_source_missing", kinds)

    def test_code_generated_figure_needs_no_source(self):
        """数据图（code_generated）不要求源文件——它的源就是绘图脚本。"""
        self._list("| 图2 | fig2_line.png | results | 趋势 | 4 "
                   "| model_simulation | code_generated | - |")
        self.assertNotIn("diagram_source_not_declared", self._kinds())

    # -------------------------------------------------- F：两份渲染并存

    def test_matplotlib_redraw_alongside_drawio_fails(self):
        self._write("ResultFigures/framework/fig1.drawio", "<mxGraphModel/>")
        self._write("Code/vis_framework.py",
                    "import matplotlib.pyplot as plt\n"
                    "from matplotlib.patches import FancyBboxPatch\n"
                    "def draw():\n"
                    "    fig, ax = plt.subplots()\n"
                    "    ax.add_patch(FancyBboxPatch((0, 0), 1, 1))\n"
                    "    fig.savefig('output/figures/fig1_framework.png')\n")
        self.assertIn("diagram_redrawn_in_matplotlib", self._kinds())

    def test_plain_data_plot_not_flagged(self):
        """普通数据图脚本：无结构图语义，不得误报。"""
        self._write("ResultFigures/framework/fig1.drawio", "<mxGraphModel/>")
        self._write("Code/plot_results.py",
                    "import matplotlib.pyplot as plt\n"
                    "fig, ax = plt.subplots()\n"
                    "ax.plot([1, 2], [3, 4])\n"
                    "fig.savefig('output/figures/fig2_line.png')\n")
        self.assertNotIn("diagram_redrawn_in_matplotlib", self._kinds())

    def test_structure_script_without_write_target_not_flagged(self):
        """只画不落 output/figures 的探索脚本不构成"论文图与代码产出不一致"。"""
        self._write("ResultFigures/framework/fig1.drawio", "<mxGraphModel/>")
        self._write("Code/scratch_framework.py",
                    "import matplotlib.pyplot as plt\n"
                    "from matplotlib.patches import FancyBboxPatch\n"
                    "fig, ax = plt.subplots()\n"
                    "ax.add_patch(FancyBboxPatch((0, 0), 1, 1))\n"
                    "plt.show()\n")
        self.assertNotIn("diagram_redrawn_in_matplotlib", self._kinds())

    # -------------------------------------------------- 既有检查不回归

    def test_caption_inside_image_still_detected(self):
        self._write("Code/visualization/vis.py",
                    "import matplotlib.pyplot as plt\n"
                    "fig, ax = plt.subplots()\n"
                    "ax.set_title('图 1: 趋势')\n"
                    "fig.savefig('output/figures/fig1.png')\n")
        self.assertIn("caption_in_image", self._kinds())

    def test_docstring_mention_not_flagged(self):
        """文档里举例"禁止 ax.set_title('图 1')"不应被判违规（实际踩过）。"""
        self._write("Code/visualization/vis.py",
                    '"""规范：禁止 ax.set_title("图 1: xxx") 把图注画进图里。"""\n'
                    "import matplotlib.pyplot as plt\n"
                    "fig, ax = plt.subplots()\n"
                    "fig.savefig('output/figures/fig1.png')\n")
        self.assertNotIn("caption_in_image", self._kinds())


if __name__ == "__main__":
    unittest.main(verbosity=2)
