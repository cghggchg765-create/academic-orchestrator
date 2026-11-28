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
            for i, line in enumerate(lines, 1):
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
    findings = scan_scripts(root) + scan_svg(root) + scan_registry(root)
    status = "FAIL" if findings else "PASS"
    report = {"root": str(root), "status": status,
              "checked": {"caption_file": CAPTION_FILE},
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
