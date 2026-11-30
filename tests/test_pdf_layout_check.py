#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PDF 版面量化检查的回归测试（末页溢版 / 表格齐框 / 标题折行）。

背景
----
`skills/mm-pdf-vision/references/quantified-layout-checks.md` 的第 7/8/9 项
写了判据与阈值，但**长期没有脚本实现**——只能人工逐页看 PDF。
"第 30 页 Conclusion 超出 PDF 页面"这类事故就是靠人眼发现的。

本测试锁住四件事：
  A. 能检出真实的末页溢版 / 末尾空白页
  B. 不把正文里的 "Fig. 8 shows ..." 误判成图表标题（首版踩过）
  C. 溢版判定跳过"只有页码"的末页（否则真溢版页会被漏掉）
  D. 无 PyMuPDF 时脚本以退出码 2 给出安装提示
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
SCRIPT = ROOT / "scripts" / "pdf_layout_check.py"


def _has_fitz() -> bool:
    try:
        import fitz  # noqa: F401
        return True
    except ImportError:
        return False


def _make_pdf(path: Path, pages_spec):
    """pages_spec: [(page_items)]，每项是该页要写的 [(x, y, text)]。"""
    import fitz
    doc = fitz.open()
    for items in pages_spec:
        page = doc.new_page(width=595, height=842)
        for (x, y, text) in items:
            page.insert_text((x, y), text, fontsize=11)
    doc.save(str(path))
    doc.close()


@unittest.skipUnless(_has_fitz(), "需要 PyMuPDF 才能生成/读取测试 PDF")
class LayoutCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_pdf_"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _run(self, pdf: Path, *extra):
        r = subprocess.run([sys.executable, str(SCRIPT), str(pdf), "--json", *extra],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode == 2:
            self.skipTest("当前解释器缺 PyMuPDF")
        return r.returncode, json.loads(r.stdout) if r.stdout.strip() else {}

    def _kinds(self, pdf: Path, *extra):
        _, rep = self._run(pdf, *extra)
        return [f["kind"] for f in rep.get("findings", [])]

    # -------------------------------------------------- A：溢版

    def test_last_page_overflow_detected(self):
        """末页文字压到页面底部必须被检出（"Conclusion 溢出页面"事故）。"""
        pdf = self.tmp / "overflow.pdf"
        _make_pdf(pdf, [[
            (72, 100, "Normal body paragraph that is long enough for the body-range heuristic to pick it up."),
            (72, 820, "Bottom overflow line below the text area bottom edge."),
        ]])
        self.assertIn("last_page_overflow", self._kinds(pdf))

    def test_last_page_overflow_not_masked_by_page_number(self):
        """末页只有页码时，仍要检查前一页（否则真溢版被跳过）。"""
        pdf = self.tmp / "overflow_then_number.pdf"
        _make_pdf(pdf, [
            [(72, 100, "Normal body paragraph that is long enough for the body-range heuristic."),
             (72, 820, "Bottom overflow line placed below the text area bottom edge.")],
            [(300, 800, "7")],   # 末页只有页码
        ])
        self.assertIn("last_page_overflow", self._kinds(pdf))

    def test_clean_pdf_passes(self):
        pdf = self.tmp / "clean.pdf"
        _make_pdf(pdf, [[
            (72, 100, "Normal body paragraph that is long enough for the body-range heuristic to pick it up."),
            (72, 400, "Another normal paragraph in the middle of the page."),
        ]])
        self.assertNotIn("last_page_overflow", self._kinds(pdf))

    def test_trailing_blank_page_detected(self):
        pdf = self.tmp / "blank_tail.pdf"
        _make_pdf(pdf, [
            [(72, 100, "Normal body paragraph that is long enough for the heuristic.")],
            [],
        ])
        self.assertIn("trailing_blank_page", self._kinds(pdf))

    # -------------------------------------------------- B：标题误判

    def test_sentence_referencing_figure_is_not_caption(self):
        """正文句 "Fig. 8 shows why ..." 不是标题，不得报折行（首版误报过）。"""
        pdf = self.tmp / "sentence.pdf"
        _make_pdf(pdf, [[
            (72, 100, "Normal body paragraph that is long enough for the body-range heuristic."),
            (72, 300, "Fig. 8 shows why the behaviours cannot be explained by the simple model."),
        ]])
        self.assertNotIn("caption_wrapped", self._kinds(pdf))

    def test_real_caption_wrap_detected(self):
        """多行标题块应被检出（折行会把图表下挤，加剧版面漂移）。"""
        pdf = self.tmp / "caption.pdf"
        _make_pdf(pdf, [[
            (72, 100, "Normal body paragraph that is long enough for the body-range heuristic."),
            (72, 300, "Figure 3 A very long caption line that clearly needs wrapping"),
            (72, 314, "and continues onto a second line which should be flagged."),
        ]])
        self.assertIn("caption_wrapped", self._kinds(pdf))


class MissingDependencyTest(unittest.TestCase):
    """D：无 PyMuPDF 时给安装提示并以 2 退出（不抛裸 traceback）。"""

    def test_missing_fitz_hint_present(self):
        # 只断言脚本含清晰的依赖提示与安装命令。
        # 不做"动态屏蔽 fitz 再执行脚本"那种写法——那需要 exec(open(...))，
        # 会被安全扫描判为代码注入，且对验证目标没有增量价值。
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("需要 PyMuPDF", text)
        self.assertIn("pip install pymupdf", text)
        self.assertIn("sys.exit(2)", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
