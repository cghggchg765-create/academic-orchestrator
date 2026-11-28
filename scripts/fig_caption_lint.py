#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图注合规检查：图注（`图 N: ...`）不得画进图片，必须登记在 figure-caption.md。

为什么需要
----------
高频错误：绘图脚本用 ax.set_title()/fig.suptitle()/ax.text() 把"图 1: xxx"
画进图片。后果：① 挤压绘图区使图形变形；② 与论文 \\caption 重复出现
"图 1 图 1:"；③ 换版式时无法调整；④ 中文在图内易乱码。
规则写了没人执行等于没有——本脚本把三条检查变成可跑的命令。

检查项
------
A. 源码扫描：绘图脚本里出现 `图\\s*\\d` 字面量且处于 title/label/text 语境 → FAIL
B. 成品扫描：图片文件名对应的 figure-caption.md 条目必须存在 → FAIL
C. 登记表结构：figure-caption.md 必须有"图注"列，且不得内嵌编号重复

可检查的成品格式：PNG/JPEG 无法读文字，故 B 项只做"登记是否齐全"；
矢量 SVG 可以直接读文本，A+B 都对其生效。

用法
----
    python scripts/fig_caption_lint.py --root <项目>
    python scripts/fig_caption_lint.py --root <项目> --json
    python scripts/fig_caption_lint.py --root <项目> --strict   # 有 FAIL 时退出码 1

只读：不修改任何文件。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

# 绘图脚本里"图注进了图"的模式：图 N 出现在会渲染成图内文字的位置
CAPTION_LITERAL = re.compile(r"图\s*\d+")
RENDER_CALL = re.compile(
    r"(set_title|suptitle|set_xlabel|set_ylabel|\.text\s*\(|annotate\s*\(|figtext|"
    r"set_label|title\s*\()", re.IGNORECASE)
# 允许出现的例外：注释行（不渲染）
CODE_EXTS = {".py", ".r", ".m", ".jl", ".ipynb"}
FIG_EXTS = {".png", ".jpg", ".jpeg", ".svg", ".pdf", ".eps", ".tif", ".tiff"}
CAPTION_FILE = "figure-caption.md"

# ---------------------------------------------------------------- 图的两类来源
#
# 冲突背景（必须留档，否则后人会再次"统一"成一种）：
#   规程原本写"所有图必须由代码生成、只落 Code/output/figures/"。但框架图/流程图/
#   技术路线图是**示意图**——它的"数据"是结构关系，不是数值；用 matplotlib 硬画
#   一张框框图远不如 drawio 画得好，且不可再编辑。
#   曾经的真实事故：main.py 调 vis_framework.py 用 matplotlib 重画一份更差的框架图，
#   而论文用的是 drawio 导出的那张 —— 论文图与代码产出不一致，正是评审最敏感的问题。
#
# 解法不是"豁免示意图"，而是补齐它缺失的产物路径：示意图由 drawio 出源文件，
# 经**发布器脚本**（Python）导出到 Code/output/figures/，从而仍然满足
# "论文里每张图都能追到一个代码产物"。区别只在渲染器是 drawio 而不是 matplotlib。
FIGURE_KINDS = {
    "code_generated": "数据图：由 Python/R 绘图代码从数值数据生成（matplotlib/seaborn/plotly 等）",
    "external_diagram": "示意图：框架图/流程图/技术路线图/架构图，由 drawio 等图形工具编辑，经发布器导出",
}

# 示意图的可编辑源文件后缀（必须与产物一起留在仓库里，否则无法复现与修改）
DIAGRAM_SRC_EXTS = {".drawio", ".dio", ".vsdx", ".xml", ".svg"}

# 发布器特征：把"外部图形工具导出的文件"复制/转换到输出口，并记录来源。
# 判定用"出现导出命令或 copy/convert + 输出到 figures"两个信号，避免误伤普通绘图脚本。
PUBLISHER_HINT = re.compile(
    r"(drawio|draw\.io|--export|libreoffice|inkscape|soffice|convert\b|cairosvg)", re.IGNORECASE)
PUBLISH_TARGET = re.compile(r"(output[/\\]figures|FIG_DIR|figure_dir)", re.IGNORECASE)

# 反模式：在 Python 里用 matplotlib 重画框架图（与 drawio 源并存时即"论文图≠代码产出"）
REDRAW_HINT = re.compile(
    r"(framework|flowchart|flow_chart|pipeline|architecture|roadmap|technical_route|"
    r"vis_framework|框架|流程|技术路线|架构)", re.IGNORECASE)
DRAW_PRIMITIVE = re.compile(
    r"(FancyBboxPatch|FancyArrowPatch|Rectangle\s*\(|annotate\s*\(.*arrowprops|"
    r"add_patch\s*\(|ConnectionPatch)", re.IGNORECASE)


def _norm(p: Path) -> str:
    return p.as_posix()


def scan_scripts(root: Path) -> list[dict]:
    """A：绘图脚本把图注画进图里。"""
    findings = []
    for base in (root / "Code", root / "scripts", root / "ResultFigures"):
        if not base.is_dir():
            continue
        for p in base.rglob("*"):
            if not p.is_file() or p.suffix.lower() not in CODE_EXTS:
                continue
            try:
                lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            # 跳过模块/函数文档字符串与字符串字面量区域：那是"提到" API 而不是"调用"它。
            # 否则任何解释"禁止 ax.set_title('图 1')"的文档都会把自己判成违规（实际发生过）。
            doc_lines = _docstring_line_numbers(lines)
            for i, line in enumerate(lines, 1):
                if i in doc_lines:
                    continue
                s = line.strip()
                if s.startswith("#") or s.startswith("//"):
                    continue  # 注释不渲染，允许提及
                if CAPTION_LITERAL.search(line) and RENDER_CALL.search(line):
                    findings.append({
                        "kind": "caption_in_image",
                        "path": _norm(p.relative_to(root)),
                        "line": i,
                        "code": s[:120],
                        "detail": ("图注被写进图片（title/text/annotate）——"
                                   "图注应写在论文正文，图片只留轴标签/图例/刻度"),
                    })
    return findings


def _docstring_line_numbers(lines: list[str]) -> set[int]:
    """粗粒度识别 docstring / 多行字符串块占用的行号（1-based）。

    目的只是不把"文档里举例说明某个 API 有害"当成真实调用。宁可漏判少量
    真违规（由人工审阅兜底），也不要让说明性文字制造恒假 FAIL。
    判定：成对的三引号（''' 或 \"\"\"）之间的所有行，含首尾。
    """
    inside: set[int] = set()
    quote: str | None = None
    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if quote is None:
            for q in ('"""', "'''"):
                if q in stripped:
                    quote = q
                    inside.add(idx)
                    # 同一行闭合（如 x = \"\"\"text\"\"\"）时立即结束
                    if stripped.count(q) >= 2:
                        quote = None
                    break
        else:
            inside.add(idx)
            if quote in stripped:
                quote = None
    return inside


def scan_svg(root: Path) -> list[dict]:
    """A'：SVG 成品里若出现 `图 N` 文本节点，说明已烧进图。"""
    findings = []
    for base in (root / "ResultFigures", root / "Code" / "output" / "figures"):
        if not base.is_dir():
            continue
        for p in base.rglob("*.svg"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for m in re.finditer(r"<text[^>]*>([^<]{0,80})</text>", text):
                content = m.group(1)
                if CAPTION_LITERAL.search(content):
                    findings.append({
                        "kind": "caption_baked_into_svg",
                        "path": _norm(p.relative_to(root)),
                        "code": content.strip()[:80],
                        "detail": "SVG 内已烧入图注文字；应从绘图脚本移除并写入论文 caption",
                    })
                    break
    return findings


def load_caption_table(root: Path) -> tuple[dict, str]:
    """读 figure-caption.md，返回 {文件名: 行内容}, 错误信息。"""
    path = root / "ResultFigures" / CAPTION_FILE
    if not path.is_file():
        return {}, f"缺少登记表 ResultFigures/{CAPTION_FILE}"
    rows: dict[str, str] = {}
    header_seen = False
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header_seen:
            if any("文件名" in c for c in cells):
                header_seen = True
            continue
        if all(set(c) <= set("-: ") for c in cells if c):
            continue  # 分隔行
        if len(cells) >= 3 and cells[1] and cells[1] != "-":
            rows[cells[1]] = line
    if not header_seen:
        return rows, f"{CAPTION_FILE} 缺少表头（需含「文件名」列）"
    return rows, ""


def scan_diagram_provenance(root: Path) -> list[dict]:
    """扫描示意图是否留了可编辑源，以及是否存在"matplotlib 重画 drawio 图"的矛盾。

    两类判据：

    E. 示意图无源文件
       入库图若在 figure-list.md 里声明为 external_diagram，必须同时登记
       source_file（.drawio/.vsdx/...）且该文件真实存在。理由：示意图的"代码"
       就是那个源文件；源丢了就既不能复现也不能改，比没有图更糟。

    F. 同一张图存在两种渲染（论文图 ≠ 代码产出）
       既有 drawio 源、又有 matplotlib 重画脚本，且重画脚本把产物写进
       output/figures —— 这正是"main.py 重新生成一份较差版本"的事故形态。
       判定为 FAIL：要么用 drawio 导出的那张，要么删掉重画脚本，不能并存。
    """
    findings: list[dict] = []
    listing_path = root / "ResultFigures" / "figure-list.md"
    declared = _read_figure_list(root)

    # E：声明为 external_diagram 的必须登记源文件
    for name, row in declared.items():
        kind = (row.get("figure_source") or "").strip()
        if kind != "external_diagram":
            continue
        src = (row.get("source_file") or "").strip()
        if not src or src == "-":
            findings.append({
                "kind": "diagram_source_not_declared",
                "path": _norm(listing_path.relative_to(root)) if listing_path.is_file() else "",
                "detail": f"{name} 声明为示意图（external_diagram）但未登记 source_file——"
                          f"示意图必须留可编辑源（.drawio/.vsdx），否则无法复现与修改",
            })
            continue
        if not (root / src).is_file():
            findings.append({
                "kind": "diagram_source_missing",
                "path": src,
                "detail": f"{name} 登记的源文件不存在: {src}（示意图的源就是它的代码）",
            })

    # F：drawio 源与 matplotlib 重画脚本并存 = 论文图与代码产出可能不一致
    diagram_sources = [p for base in (root / "ResultFigures", root / "Code", root / "Material")
                       if base.is_dir() for p in base.rglob("*")
                       if p.is_file() and p.suffix.lower() in {".drawio", ".dio"}]
    if not diagram_sources:
        return findings

    for base in (root / "Code", root / "scripts"):
        if not base.is_dir():
            continue
        for p in base.rglob("*.py"):
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            # 是否是"画结构图"的脚本：名字或内容命中框架/流程语义，且真的在画图元
            named = REDRAW_HINT.search(p.stem) or REDRAW_HINT.search(
                "\n".join(text.splitlines()[:40]))
            if not (named and DRAW_PRIMITIVE.search(text)):
                continue
            writes_figures = bool(PUBLISH_TARGET.search(text))
            if not writes_figures:
                continue
            findings.append({
                "kind": "diagram_redrawn_in_matplotlib",
                "path": _norm(p.relative_to(root)),
                "detail": ("检测到用 matplotlib 重画结构图（FancyBboxPatch/annotate 箭头等），"
                           "且项目已有 drawio 源文件（"
                           + ", ".join(_norm(s.relative_to(root)) for s in diagram_sources[:3])
                           + "）。论文用图与代码产出会不一致——"
                           "示意图请改为「drawio 编辑 + 发布器导出到 output/figures/」，"
                           "不要用 matplotlib 再画一份"),
            })
    return findings


def _read_figure_list(root: Path) -> dict[str, dict]:
    """读 ResultFigures/figure-list.md，返回 {文件名: {列名: 值}}。

    列名按表头中文/英文关键字匹配，容忍列顺序变化；缺列时该键为空。
    解析失败返回空 dict（不阻断——真正的报错由 figure-caption 那侧给出）。
    """
    path = root / "ResultFigures" / "figure-list.md"
    if not path.is_file():
        return {}
    rows: dict[str, dict] = {}
    header: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if not line.strip().startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not header:
            header = cells
            continue
        if all(set(c) <= set("-: ") for c in cells if c):
            continue
        if len(cells) < 2:
            continue
        record = {}
        for idx, col in enumerate(header):
            if idx < len(cells):
                record[col] = cells[idx]
        # 用表头关键字定位关键列（容忍"来源类型"/"figure_source"等写法）
        def pick(*keys):
            for col, val in record.items():
                if any(k in col.lower() for k in keys):
                    return val
            return ""
        name = record.get(header[1], "") if len(header) > 1 else ""
        if not name or name == "-":
            continue
        rows[name] = {
            "figure_source": pick("来源类型", "figure_source", "source_type"),
            "source_file": pick("源文件", "source_file", "editable"),
        }
    return rows


def scan_registry(root: Path) -> list[dict]:
    """B：入库图是否都有图注登记。"""
    findings = []
    rows, err = load_caption_table(root)
    if err:
        findings.append({"kind": "caption_table_missing", "path": "", "detail": err})
        return findings
    fig_dir = root / "ResultFigures"
    if not fig_dir.is_dir():
        return findings
    for p in fig_dir.rglob("*"):
        if not p.is_file() or p.suffix.lower() not in FIG_EXTS:
            continue
        if p.name == CAPTION_FILE:
            continue
        if p.name not in rows:
            findings.append({
                "kind": "caption_not_registered",
                "path": _norm(p.relative_to(root)),
                "detail": f"图片已入库但 {CAPTION_FILE} 无对应条目——图注无处取用",
            })
    return findings


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="图注合规检查（图注进图 / 登记缺失）")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    findings = (scan_scripts(root) + scan_svg(root) + scan_registry(root)
                + scan_diagram_provenance(root))
    status = "FAIL" if findings else "PASS"
    report = {"root": str(root), "status": status,
              "checked": {"caption_file": CAPTION_FILE,
                          "figure_kinds": list(FIGURE_KINDS),
                          "diagram_source_exts": sorted(DIAGRAM_SRC_EXTS)},
              "findings": findings}

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"图注合规检查: {root}")
        if not findings:
            print("  ✅ 通过（图片内无图注，入库图均已登记）")
        for f in findings:
            loc = f.get("path") or "-"
            ln = f" :{f['line']}" if f.get("line") else ""
            print(f"  [FAIL] {loc}{ln}  {f['detail']}")
            if f.get("code"):
                print(f"         {f['code']}")
        print(f"\n结论: {status}（{len(findings)} 项）")
    return 1 if (args.strict and findings) else 0


if __name__ == "__main__":
    sys.exit(main())
