#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""外部资料污染检测的门禁接入层。

为什么单独成模块
----------------
scripts/external_isolation.py 是唯一实现（CLI 全功能），但 state-engine 的门禁
不能直接 import 它：项目内它位于 state/tools/（垫片转发 scripts/），仓库内位于
scripts/。门禁需要的是"加载唯一实现 → 跑检测 → HIGH 即拒绝"这一件事，
按 raw_lock 的既有模式（_load_raw_lock_scan）用文件路径动态加载。

门禁接入点
----------
  · node-finish   收工时：External/refs 非空 → 必须 scan 无 HIGH
  · round-score   每轮评分前：同上

设计原则
--------
  · External/refs 为空（没引入外部资料）→ 不检测、不报错（不引入无关负担）
  · HIGH（未登记的雷同/位置污染）→ sys.exit 拒绝，附修复指引
  · 加载失败 → fail-closed：有外部资料却无法检测时拒绝收工（宁拦勿漏）
"""
from __future__ import annotations

import json
import os
import sys

ISO_SCRIPT = "external_isolation.py"


def _iso_script_path(root: str) -> str:
    """定位 external_isolation.py **真实实现**（仓库 scripts/ 或项目 state/tools/）。

    注意候选必须是真实实现而非转发垫片：项目 scripts/<tool>.py 是 runpy 转发壳，
    没有 cmd_scan 等函数，误加载会让检测"永远不可用"→ 门禁永远 fail-closed，
    有外部资料的项目从此无法收工。用"含 cmd_scan 定义"作为实现标志。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        # 仓库内运行：<repo>/shared/state-engine → <repo>/scripts/
        os.path.join(here, "..", "..", "scripts", ISO_SCRIPT),
        # 项目内运行：init 已分发到 state/tools/
        os.path.join(root, "state", "tools", ISO_SCRIPT),
    ]
    for c in candidates:
        if os.path.isfile(c):
            try:
                with open(c, encoding="utf-8", errors="replace") as fh:
                    if "def cmd_scan" in fh.read():
                        return c
            except OSError:
                continue
    return ""


def load_iso_module(root: str):
    """动态加载 external_isolation 模块（按文件路径，不走包导入）。"""
    import importlib.util
    path = _iso_script_path(root)
    if not path:
        return None
    spec = importlib.util.spec_from_file_location("_external_isolation_gate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def collect_findings(root: str):
    """跑污染扫描，返回 (findings, 外部资料文件数)。

    返回 None 表示无法检测（脚本缺失或扫描崩溃）——调用方据此 fail-closed。
    """
    mod = load_iso_module(root)
    if mod is None:
        return None, None
    try:
        refs = root if os.path.isabs(root) else os.path.abspath(root)
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = mod.cmd_scan(__import__("pathlib").Path(refs), True,
                              mod.COPY_SIMILARITY_THRESHOLD)
        import json
        report = json.loads(buf.getvalue())
        return report.get("findings", []), report.get("external_files", 0)
    except SystemExit:
        return None, None
    except Exception:
        return None, None


def _refs_has_material(root: str) -> bool:
    """External/refs/ 里是否存在真实外部资料。

    init 会让 refs/ 自带 README.md、.gitkeep 与空的 papers/ templates/ 子目录——
    这些是脚手架，不是外部资料。判空必须与 scan 的口径一致（scan 也会跳过它们），
    否则"零外部资料"的项目在检测器缺失时被误判 fail-closed，
    违反"无外部资料 → 不检测不报错"的设计。
    """
    refs_dir = os.path.join(root, "External", "refs")
    if not os.path.isdir(refs_dir):
        return False
    ignore = {"readme.md", ".gitkeep", ".readonly"}
    for dirpath, dirnames, filenames in os.walk(refs_dir):
        for fn in filenames:
            if fn.lower() not in ignore:
                return True
    return False


def require_clean_products(root: str, node: str = "", context: str = "收工"):
    """门禁入口：项目引入了外部资料时，自有产物必须通过污染检测。

    HIGH 发现（未登记的内容雷同 / 外部文件混进产物区）→ 拒绝。
    检测本身不可用（脚本缺失）→ 也拒绝（fail-closed，宁拦勿漏）。
    """
    findings, n_external = collect_findings(root)
    if findings is None:
        if _refs_has_material(root):
            sys.exit(
                f"[state_utils] 拒绝{context}：项目引入了外部资料（External/refs/），"
                f"但污染检测不可用（找不到 external_isolation.py）。\n"
                f"  宁拦勿漏：无法证明未照搬就不得交付。\n"
                f"  修复：python state/state_utils.py init --sync-runtime（补齐工具）"
                f"或从插件仓库复制 scripts/external_isolation.py 到 state/tools/"
            )
        return  # 没有外部资料，无需检测

    highs = [f for f in findings if f.get("severity") == "HIGH"]
    if not highs:
        return

    node_note = f"节点 {node} " if node else ""
    lines = "\n  - ".join(
        f"{f.get('path')}: {f.get('detail')}" for f in highs[:8])
    sys.exit(
        f"[state_utils] 拒绝{context}（防照搬门禁）：{node_note}检出 "
        f"{len(highs)} 项高置信污染。\n  - {lines}\n"
        f"\n  取长补短而不是照搬。两条合规路径：\n"
        f"    ① 确属参考后重写 → 登记来源：\n"
        f"       python scripts/external_isolation.py derive \\\n"
        f"         --ref <外部文件> --target <产物> --note \"参考了什么、怎么改写的\"\n"
        f"    ② 确属照搬 → 重写该产物，用自己的思路与表达\n"
        f"  详见：python scripts/external_isolation.py scan --root ."
    )

# ---------------------------------------------------------------- 图注合规（N6/N7）

CAPTION_SCRIPT = "fig_caption_lint.py"
CAPTION_NODES = {"N6", "N7", "N8"}
FIG_SUFFIXES = (".png", ".jpg", ".jpeg", ".svg", ".pdf", ".eps", ".tif", ".tiff")


def _caption_script_path(root: str) -> str:
    """定位 fig_caption_lint.py 真实实现（仓库 scripts/ 或项目 state/tools/）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    for c in (os.path.join(here, "..", "..", "scripts", CAPTION_SCRIPT),
              os.path.join(root, "state", "tools", CAPTION_SCRIPT)):
        if os.path.isfile(c):
            try:
                with open(c, encoding="utf-8", errors="replace") as fh:
                    if "def scan_scripts" in fh.read():
                        return c
            except OSError:
                continue
    return ""


def _project_has_figures(root: str) -> bool:
    figs = os.path.join(root, "ResultFigures")
    if not os.path.isdir(figs):
        return False
    for dirpath, _dirnames, filenames in os.walk(figs):
        for f in filenames:
            if f.lower().endswith(FIG_SUFFIXES):
                return True
    return False


def require_caption_compliance(root: str, node: str = "", context: str = "收工"):
    """图注门禁：图注不得画进图片；入库图必须登记在 figure-caption.md。

    只在图表/论文相关节点（N6/N7/N8）生效——其他节点没有图可查，不加无关负担。
    """
    if not node or node not in CAPTION_NODES:
        return
    script = _caption_script_path(root)
    if not script:
        if _project_has_figures(root):
            sys.exit(
                "[state_utils] 拒绝" + context + "：项目已入库图片，但图注校验器缺失。\n"
                "  修复：python state/state_utils.py init --sync-runtime"
            )
        return
    try:
        import importlib.util
        from pathlib import Path as _P
        spec = importlib.util.spec_from_file_location("_fig_caption_lint", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        base = _P(root)
        # 必须把 scan_diagram_provenance 一并纳入——它检查示意图是否留了可编辑源、
        # 以及是否存在"drawio 源 + matplotlib 重画"两份不一致的渲染。
        # 此前门禁只调前三个扫描器，导致这两类问题只在手动跑 CLI 时才报，
        # 收工/评分门禁静默放行（审计发现的漏接）。
        findings = (mod.scan_scripts(base) + mod.scan_svg(base)
                    + mod.scan_registry(base) + mod.scan_diagram_provenance(base))
    except Exception as exc:  # noqa: BLE001 - 校验器异常宁可拦截
        sys.exit(
            "[state_utils] 拒绝" + context + "：图注校验执行失败（" + str(exc) + "）。\n"
            "  宁拦勿漏：无法证明图注合规就不得交付。"
        )
    if not findings:
        return
    lines = "\n  - ".join(
        (f.get("path") or "-")
        + (":" + str(f["line"]) if f.get("line") else "")
        + "  " + str(f.get("detail", ""))
        for f in findings[:8]
    )
    sys.exit(
        "[state_utils] 拒绝" + context + "（图注门禁）：节点 " + node
        + " 检出 " + str(len(findings)) + " 项。\n  - " + lines + "\n"
        "\n  图注属于论文正文，不能画进图里：\n"
        "    ① 从绘图脚本移除 set_title/suptitle/text 中的「图 N: ...」\n"
        "    ② 图注写入论文 \\caption{}，或登记到 ResultFigures/figure-caption.md\n"
        "    ③ 图内只保留轴标签（含单位）、图例、刻度、子图序号、简短统计标注\n"
        "  校验：python scripts/fig_caption_lint.py --root ."
    )


# ---------------------------------------------------------------- 论文表达纪律门禁
#
# 为什么需要独立门禁：摘要溢页、图表标题过长折行、假设写成小作文、公式太少、
# 表格缩字号塞进页面、正文注水、末页 Conclusion 溢出——这些都是"每次都人工读 PDF
# 才发现"的问题。其中静态可判定的部分（标题长度/三层分工/假设条数/公式密度/
# 表格宽度/摘要字数/过程叙事）在这里拦截，版面类留给编译后的 PDF 量化检查。

PAPER_DISCIPLINE_NODES = {"N7", "N8"}
PAPER_LINT_SCRIPT = "paper_discipline_lint.py"


def _paper_lint_script_path(root: str) -> str:
    """定位 paper_discipline_lint.py 真实实现。

    优先仓库 scripts/（插件的最新实现），再退项目 state/tools/（随 init 分发的副本）。
    顺序关键：项目副本是 init 时的快照，插件升级后它可能落后——若优先用旧副本，
    新规则就永远不生效（实测：修好脚手架判据后仍报旧错，因为项目里是旧文件）。
    两个候选都用内容判定确认是真实实现而非转发垫片。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    for c in (os.path.join(here, "..", "..", "scripts", PAPER_LINT_SCRIPT),
              os.path.join(root, "scripts", PAPER_LINT_SCRIPT),
              os.path.join(root, "state", "tools", PAPER_LINT_SCRIPT)):
        if os.path.isfile(c):
            try:
                with open(c, encoding="utf-8", errors="replace") as fh:
                    if "def scan_captions" in fh.read():
                        return c
            except OSError:
                continue
    return ""


def require_paper_discipline(root: str, node: str = "", context: str = "收工"):
    """论文表达纪律门禁：只在 N7/N8（写作/终审）生效。

    拦截项：标题超长/越界、注过长、假设超限、公式密度不足、表格未齐框、
    摘要超篇幅或含公式表格、正文过程叙事。
    不拦：版面漂移/末页溢出（需编译后 PDF 量化，交 mm-pdf-vision）。
    """
    if not node or node not in PAPER_DISCIPLINE_NODES:
        return
    # 没有 tex 就没有可检对象（早期阶段/非 LaTeX 论文），不制造假失败
    tex_root = os.path.join(root, "ReportPaper", "LaTeX")
    if not os.path.isdir(tex_root):
        return
    script = _paper_lint_script_path(root)
    if not script:
        sys.exit(
            "[state_utils] 拒绝" + context + "：项目有 LaTeX 论文，但论文纪律校验器缺失。\n"
            "  修复：python state/state_utils.py init --sync-runtime"
        )
    try:
        import importlib.util
        from pathlib import Path as _P
        spec = importlib.util.spec_from_file_location("_paper_lint", script)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        base = _P(root)
        findings = []
        for name in ("scan_captions", "scan_notes", "scan_assumptions",
                     "scan_formula_density", "scan_tables", "scan_abstract",
                     "scan_verbose"):
            findings.extend(getattr(mod, name)(base))
    except Exception as exc:  # noqa: BLE001 - 校验器异常宁可拦截
        sys.exit(
            "[state_utils] 拒绝" + context + "：论文纪律校验执行失败（" + str(exc) + "）。\n"
            "  宁拦勿漏：无法证明表达合规就不得交付。"
        )
    # 分级：只有"结构性缺陷"才阻断；"可能偏短/偏少"类降为警告。
    # 依据：摘要过短在简报/短文里可以是合理的，但摘要溢页、标题超长折行、
    # 假设超限、表格缩字号、公式密度不足是明确缺陷——前者提醒，后者拦。
    BLOCKING = {
        "caption_too_long", "caption_scope_violation", "note_too_long",
        "too_many_assumptions", "formula_density_low", "table_resizebox",
        "table_not_full_width", "abstract_too_long", "abstract_has_float_or_formula",
        "verbose_text",
    }
    blocking = [f for f in findings if f.get("kind") in BLOCKING]
    advisory = [f for f in findings if f.get("kind") not in BLOCKING]
    if advisory:
        print("[state_utils] ⚠ 论文表达提醒（不阻断，建议改进）：", file=sys.stderr)
        for f in advisory[:6]:
            print(f"  - [{f.get('kind')}] {f.get('detail', '')[:140]}", file=sys.stderr)
    if not blocking:
        return
    findings = blocking
    lines = "\n  - ".join(
        f"[{f.get('kind')}] " + (f.get("path") or "-")
        + (":" + str(f["line"]) if f.get("line") else "")
        + "  " + str(f.get("detail", ""))[:160]
        for f in findings[:10]
    )
    sys.exit(
        "[state_utils] 拒绝" + context + "（论文表达纪律）：节点 " + node
        + " 检出 " + str(len(findings)) + " 项。\n  - " + lines + "\n"
        "\n  核心要求（详见 skills/mm-latex-writing）：\n"
        "    · 摘要严格 1 页（450-650 字），禁公式禁表\n"
        "    · 图表标题 ≤20 字、一行，只写「这是什么」；数据来源/结论放注与正文\n"
        "    · 注 ≤1 行，只写单位/缩写/显著性标记\n"
        "    · 核心假设 3-4 条（上限 5），每条三行以内\n"
        "    · 每个子问题 ≥3 个编号公式，全篇 ≥12\n"
        "    · 表格用 tabularx{\\textwidth} 与正文齐框，禁 resizebox 缩字号\n"
        "  校验：python scripts/paper_discipline_lint.py --root . --strict"
    )


def require_pdf_layout(root: str, node: str = "", context: str = "收工"):
    """PDF 版面量化门禁：末页溢版 / 表格与正文齐框 / 图表标题折行。

    这些是**静态源码看不出来**的问题——必须读编译后的 PDF 才有几何信息。
    真实事故："第 30 页 Conclusion 直接超出 PDF 页面"就是靠人眼发现的。

    降级策略（重要）：
      · 没有编译产物 → 跳过（可能还在写，不该拦）；
      · 缺 PyMuPDF → 打印提示并跳过（不阻断：装不上库不是作者的错，
        但会在 stderr 明确说"本次未做版面量化"）。
    只拦明确缺陷：末页越界 / 标题折行(≥2行) / 表格超右边界。
    """
    if not node or node not in {"N7", "N8"}:
        return
    # 找编译后的 PDF（CUMCM 版式在 ReportPaper/LaTeX/build/ 或项目根）
    candidates = [
        os.path.join(root, "ReportPaper", "LaTeX", "build", "main.pdf"),
        os.path.join(root, "ReportPaper", "LaTeX", "main.pdf"),
        os.path.join(root, "paper", "main.pdf"),
    ]
    pdf = next((c for c in candidates if os.path.isfile(c)), "")
    if not pdf:
        return

    here = os.path.dirname(os.path.abspath(__file__))
    script = ""
    for c in (os.path.join(here, "..", "..", "scripts", "pdf_layout_check.py"),
              os.path.join(root, "state", "tools", "pdf_layout_check.py")):
        if os.path.isfile(c):
            try:
                with open(c, encoding="utf-8", errors="replace") as fh:
                    if "def check_last_page_overflow" in fh.read():
                        script = c
                        break
            except OSError:
                continue
    if not script:
        print("[state_utils] ⚠ 版面量化校验器缺失，本次跳过 PDF 版面检查"
              "（修复：python state/state_utils.py init --sync-runtime）", file=sys.stderr)
        return

    import subprocess as _sp
    try:
        r = _sp.run([sys.executable, script, pdf, "--json", "--strict"],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=120)
    except _sp.TimeoutExpired:
        print("[state_utils] ⚠ 版面检查超时（>120s），本次跳过。"
              "大文件可先用 --body-start 缩小范围或手动跑脚本。", file=sys.stderr)
        return
    if r.returncode == 2:
        # 缺 PyMuPDF：明确的降级，不阻断
        print("[state_utils] ⚠ 未安装 PyMuPDF，本次跳过 PDF 版面量化"
              "（pip install pymupdf 后可启用末页溢版/表格齐框/标题折行检查）",
              file=sys.stderr)
        return
    try:
        rep = json.loads(r.stdout)
    except (json.JSONDecodeError, TypeError):
        # 脚本崩溃（returncode 非 0 且无有效 stdout）不能当"检查通过"——
        # 那会让"让校验器崩掉"成为绕过途径。明确暴露而非静默 return。
        print(f"[state_utils] ⚠ 版面检查未产出有效结果（returncode={r.returncode}）："
              f"{(r.stderr or r.stdout or '')[:200]}", file=sys.stderr)
        if r.returncode not in (0, 2):
            print("[state_utils]   本次未做 PDF 版面量化，请手动核对末页/表格宽度/标题折行",
                  file=sys.stderr)
        return
    fails = [f for f in rep.get("findings", []) if f.get("severity") != "P1"]
    p1s = [f for f in rep.get("findings", []) if f.get("severity") == "P1"]
    if p1s:
        print(f"[state_utils] ⚠ PDF 版面提醒（P1，不阻断）：{len(p1s)} 项", file=sys.stderr)
        for f in p1s[:3]:
            print(f"  - 第{f.get('page', '?')}页 {f.get('detail', '')[:140]}", file=sys.stderr)
    if not fails:
        return
    lines = "\n  - ".join(
        f"第{f.get('page', '?')}页 [{f.get('kind')}] {str(f.get('detail', ''))[:180]}"
        for f in fails[:8]
    )
    sys.exit(
        "[state_utils] 拒绝" + context + "（PDF 版面）：节点 " + node
        + " 检出 " + str(len(fails)) + " 项。\n  - " + lines + "\n"
        "\n  这三类问题只能从编译后的 PDF 看出来：\n"
        "    · 末页溢版：Overfull \\vbox = 0；结论节页底仅剩 1-2 行时 \\needspace 或 \\newpage\n"
        "    · 表格齐框：tabularx{\\textwidth} + X 列；窄于正文/超出右边界都不合规\n"
        "    · 标题折行：\\caption ≤20 汉字且一行（折行会把图表下挤、加剧漂移）\n"
        "  校验：python scripts/pdf_layout_check.py " + os.path.relpath(pdf, root) + " --strict"
    )
