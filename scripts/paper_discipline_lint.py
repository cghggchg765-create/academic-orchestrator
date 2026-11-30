#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""论文表达纪律检查（摘要/标题/假设/公式/表格宽度）——把写作规范变成可跑的命令。

为什么要脚本
------------
"摘要别超一页""图表标题别太长""假设 3-4 条就够""公式别太少""表格要和正文齐框"
这些要求写了很久，但它们只存在于 SKILL.md 的散文里，**编译前无人能自动发现**。
结果是每次都要人工读一遍 PDF 才发现——已发生过"第 30 页 Conclusion 溢出页面"
和"图表标题长到折行把图挤下去"的真实事故。

本脚本把可静态判定的部分提前到编译前（版面类的留给 PDF 量化检查）：
  A. 图表标题过长        → `\\caption{}` 超过字数上限或含禁用内容
  B. 标题/注/正文越界    → caption 里塞数据来源/方法名/内部路径
  C. 假设条数超限        → 模型假设节条目数 > 5
  D. 公式密度不足        → 每个子问题编号公式 < 3 或全篇 < 12
  E. 表格未齐框          → 表格用固定列宽或 resizebox 缩字号
  F. 摘要超篇幅          → 摘要字数超上限或含公式/表格
  G. 正文冗长信号        → 过程叙事/方法论教科书短语密度

设计原则：只报**可客观判定**的问题。风格偏好不报（那属于审阅判断）。
所有阈值集中在下方常量，改阈值改一处。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------- 阈值（单一来源）

CAPTION_MAX_HANZI = 20          # 图表标题汉字上限
CAPTION_MAX_WORDS_EN = 12       # 英文标题词数上限
NOTE_MAX_CHARS = 60             # 图注/表注单行字数上限
ASSUMPTION_MAX = 5              # 核心假设硬上限（推荐 3-4）
ASSUMPTION_RECOMMENDED = 4
ASSUMPTION_MIN = 3              # 核心假设下限：少于 3 条通常没交代关键简化
FORMULA_MIN_PER_SUBQ = 3        # 每个子问题编号公式下限
FORMULA_MIN_TOTAL = 12          # 全篇编号公式下限
ABSTRACT_MAX_HANZI = 650        # 摘要汉字上限
ABSTRACT_MIN_HANZI = 350        # 摘要汉字下限（低于此通常没写清结果）

# 标题里不该出现的：数据来源、方法名、内部路径、结论判断
CAPTION_FORBIDDEN = (
    (re.compile(r"数据来源|数据源|来源[:：]"), "数据来源（应放注或正文）"),
    (re.compile(r"Code/|output/|ModelDocs/|ResultFigures/|\.txt|\.xlsx|\.log"), "内部路径"),
    (re.compile(r"完整代码|见附件|详见|不在本文"), "内务话术"),
    (re.compile(r"表明|说明|可见|因此|优于|显著"), "结论判断（应放正文）"),
    (re.compile(r"由图|由表|如下"), "正文指引"),
)

# 正文冗长信号
VERBOSE_PATTERNS = (
    (re.compile(r"我们首先.{0,40}?然后.{0,40}?(最后|接着)"), "过程叙事（我们首先…然后…最后）"),
    (re.compile(r"(众所周知|不言而喻|毋庸置疑|值得一提的是)"), "套话"),
    (re.compile(r"什么是\s*\S+\s*[?？]|所谓\S+是指"), "方法论教科书式解释"),
    (re.compile(r"经过\s*\d+\s*轮迭代|与上一版(本)?相比|修改前后"), "内部过程语言"),
)

CJK = re.compile(r"[\u4e00-\u9fff]")
CAPTION_RE = re.compile(r"\\caption\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", re.S)
NOTE_RE = re.compile(r"\{\\footnotesize\s*注[：:]([^{}]*)\}", re.S)
EQUATION_RE = re.compile(r"\\begin\{(equation|align|gather|multline)\*?\}")
SUBSECTION_RE = re.compile(r"\\(?:sub)?section\s*\{([^}]*)\}")
ASSUMPTION_RE = re.compile(r"^\s*(?:\\item\s*)?(?:假设\s*\d+|\\textbf\{假设\s*\d+)", re.M)


def _norm(path: Path) -> str:
    return path.as_posix()


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _hanzi_count(text: str) -> int:
    return len(CJK.findall(text))


def _caption_word_count(text: str) -> int:
    """英文标题按词计；含中文时按汉字计（两者取较大者的判据）。"""
    words = len(re.findall(r"[A-Za-z][A-Za-z-]*", text))
    return words


def find_tex_files(root: Path) -> list[Path]:
    """论文正文 tex（排除模板/配置，以及**未被替换的脚手架模板**）。

    两类必须排除：
      1. preamble/config/ref —— 纯配置，没有正文；
      2. **脚手架预建的未修改模板** —— init 会在 ReportPaper/LaTeX/ 下生成
         main.tex / sections/abstract.tex 等占位文件。若把它们当正文检查，
         任何刚 init 的项目都会因"0 个公式 / 摘要 20 字"被判违规（实测踩过）。
         判据：文件内容含脚手架占位标记（见 SCAFFOLD_MARKERS）。

    不排除 main.tex：它常是单文件论文（正文全在里面），排除会让检查对
    单文件项目完全失效。
    """
    skip = {"preamble.tex", "config.tex"}
    out = []
    for base in (root / "ReportPaper" / "LaTeX", root / "paper", root / "manuscript"):
        if not base.is_dir():
            continue
        for p in base.rglob("*.tex"):
            if p.name.lower() in skip:
                continue
            try:
                head = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if _looks_like_scaffold_placeholder(head, p):
                continue
            out.append(p)
    return sorted(out)


# 脚手架模板的占位特征（state_scaffold 里生成的 main.tex/sections 骨架）
SCAFFOLD_MARKERS = (
    "待填写",
    "占位",
    "TODO",
    "% 本节内容待撰写",
    "请在此处撰写",
    "\\section{问题重述}\n\\label{sec:restate}\n\n",  # 空节
)


def _looks_like_scaffold_placeholder(text: str, path: Path | None = None) -> bool:
    """判断 tex 是否仍是 init 生成的未修改模板，或只是 \\input 编排文件。

    三种情况都跳过（否则刚 init 的项目会因"0 个公式 / 摘要 20 字"被判违规）：
      1. 空文件；
      2. 含占位标记且正文规模极小（<30 行非空）；
      3. **只做 \\input/\\include 编排、没有实际正文**（脚手架 main.tex 就是这样：
         它只把 sections/*.tex 串起来，真正的正文在那些子文件里，会被单独扫描）。
    """
    stripped = text.strip()
    if not stripped:
        return True

    body_lines = [ln for ln in text.splitlines()
                  if ln.strip() and not ln.strip().startswith("%")]
    if len(body_lines) >= 30:
        return False
    if any(marker in text for marker in SCAFFOLD_MARKERS):
        return True

    # 编排文件判定：必须**真的以 \input/\include 为主体**才算编排。
    # 反例：测试里的几行 \caption 样本、或极短但确有正文的小节文件——
    # 它们 "substantive 行数少" 但并没有 \input，不能被当成编排跳过
    # （否则检查对短文件全部失效，实测踩过）。
    input_lines = sum(1 for ln in body_lines
                      if re.match(r"^\\(input|include)\b", ln.strip()))
    if input_lines == 0:
        return False
    substantive = []
    for ln in body_lines:
        s = ln.strip()
        if re.match(r"^\\(documentclass|usepackage|input|include|begin|end)\b", s):
            continue
        if re.match(r"^\\(thispagestyle|pagenumbering|setcounter|clearpage|newpage|IfFileExists)\b", s):
            continue
        if s in {"}", "{", ""}:
            continue
        substantive.append(s)
    # 只有"编排占比压倒性"（实质内容 ≤3 行且 input ≥2 行）才判为纯编排
    return len(substantive) <= 3 and input_lines >= 2


# ---------------------------------------------------------------- A/B：标题

def scan_captions(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        for m in CAPTION_RE.finditer(text):
            raw = m.group(1).strip()
            # 去掉 LaTeX 命令后计字
            plain = re.sub(r"\\[A-Za-z]+\*?(\[[^\]]*\])?(\{[^{}]*\})?", "", raw)
            plain = re.sub(r"[{}$\\]", "", plain).strip()
            if not plain:
                continue
            hanzi = _hanzi_count(plain)
            words = _caption_word_count(plain)
            line = text[:m.start()].count("\n") + 1
            if hanzi > CAPTION_MAX_HANZI or (hanzi == 0 and words > CAPTION_MAX_WORDS_EN):
                findings.append({
                    "kind": "caption_too_long",
                    "path": _norm(p.relative_to(root)),
                    "line": line,
                    "caption": plain[:60],
                    "detail": (f"图表标题过长（{hanzi} 汉字 / {words} 词；上限 "
                               f"{CAPTION_MAX_HANZI} 汉字 / {CAPTION_MAX_WORDS_EN} 词）。"
                               f"过长会折行并把图表下挤，造成版面漂移与末页溢出。"
                               f"压法：删修饰词、删方法名、删结论（结论放正文）"),
                })
            for pattern, reason in CAPTION_FORBIDDEN:
                if pattern.search(plain):
                    findings.append({
                        "kind": "caption_scope_violation",
                        "path": _norm(p.relative_to(root)),
                        "line": line,
                        "caption": plain[:60],
                        "detail": (f"标题含{reason}——标题只写「这是什么」，"
                                   f"数据来源/方法/结论应分别放注与正文"),
                    })
                    break
    return findings


def scan_notes(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        for m in NOTE_RE.finditer(text):
            body = re.sub(r"\s+", " ", m.group(1)).strip()
            line = text[:m.start()].count("\n") + 1
            if len(body) > NOTE_MAX_CHARS:
                findings.append({
                    "kind": "note_too_long",
                    "path": _norm(p.relative_to(root)),
                    "line": line,
                    "detail": (f"图注/表注过长（{len(body)} 字 > {NOTE_MAX_CHARS}）——"
                               f"注只写单位/缩写/显著性标记等读图必需信息，结论放正文"),
                })
    return findings


# ---------------------------------------------------------------- C：假设

def scan_assumptions(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        # 定位模型假设章节
        section_start = None
        for m in re.finditer(r"\\(?:sub)?section\s*\{\s*(?:模型)?假设", text):
            section_start = m.end()
            break
        if section_start is None:
            continue
        rest = text[section_start:]
        # 截到下一个 section
        nxt = re.search(r"\\(?:sub)?section\s*\{", rest)
        block = rest[:nxt.start()] if nxt else rest
        count = len(ASSUMPTION_RE.findall(block))
        # 也统计 \item 数（enumerate 写法）
        if count == 0:
            count = len(re.findall(r"^\s*\\item\b", block, re.M))
        line = text[:section_start].count("\n") + 1
        if count > ASSUMPTION_MAX:
            findings.append({
                "kind": "too_many_assumptions",
                "path": _norm(p.relative_to(root)),
                "line": line,
                "count": count,
                "detail": (f"模型假设 {count} 条，超过硬上限 {ASSUMPTION_MAX}"
                           f"（推荐 {ASSUMPTION_RECOMMENDED} 条）。假设越多越像给结论打补丁；"
                           f"合并次要简化、把参数取值移出假设、删万能假设"),
            })
        elif 0 < count < ASSUMPTION_MIN:
            # 下限检查是 P1（不阻断）：短文/简报可能确实只需 1-2 条简化；
            # 但建模论文少于 3 条通常意味着"关键简化没交代"，值得提醒。
            findings.append({
                "kind": "too_few_assumptions",
                "path": _norm(p.relative_to(root)),
                "line": line,
                "count": count,
                "severity": "P1",
                "detail": (f"模型假设仅 {count} 条（推荐 {ASSUMPTION_MIN}-"
                           f"{ASSUMPTION_RECOMMENDED} 条）。少于 {ASSUMPTION_MIN} 条通常说明"
                           f"关键简化未交代（数据可信性/机理简化/边界界定/随机性处理）"),
            })
    return findings


# ---------------------------------------------------------------- D：公式密度

def scan_formula_density(root: Path) -> list[dict]:
    findings = []
    files = find_tex_files(root)
    # 没有任何正文 tex 时不判公式密度：项目还没写论文（或只有脚手架模板），
    # 报"0 个公式"是把"尚未开始"误报成"写得太少"（实测踩过：刚 init 的项目
    # 在 round-score 阶段被拦，而那时论文根本还没写）。
    if not files:
        return findings
    total = 0
    per_file = {}
    for p in files:
        text = _read(p)
        n = len(EQUATION_RE.findall(text))
        per_file[p] = n
        total += n

    # 子问题数：按 subsection 里含"问题|问"的标题估，退化为 1
    subq = 1
    for p, n in per_file.items():
        text = _read(p)
        hits = [s for s in SUBSECTION_RE.findall(text) if re.search(r"问题\s*[一二三四1234]|Q[1-4]", s)]
        if hits:
            subq = max(subq, len(hits))

    need_total = max(FORMULA_MIN_TOTAL, subq * FORMULA_MIN_PER_SUBQ)
    if total < need_total:
        findings.append({
            "kind": "formula_density_low",
            "path": "ReportPaper/LaTeX",
            "total": total,
            "detail": (f"全篇编号公式仅 {total} 个（要求 ≥{need_total}："
                       f"{subq} 个子问题 × {FORMULA_MIN_PER_SUBQ} + 全篇下限 {FORMULA_MIN_TOTAL}）。"
                       f"公式太少通常说明用文字描述代替了建模——补齐目标函数/约束/关键变换"),
        })
    return findings


# ---------------------------------------------------------------- E：表格宽度

def scan_tables(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        for m in re.finditer(r"\\begin\{table\*?\}(.*?)\\end\{table\*?\}", text, re.S):
            body = m.group(1)
            line = text[:m.start()].count("\n") + 1
            if re.search(r"\\resizebox", body):
                findings.append({
                    "kind": "table_resizebox",
                    "path": _norm(p.relative_to(root)),
                    "line": line,
                    "detail": ("表格用 \\resizebox 缩字号塞进页面——会造成同篇表格字号不一致"
                               "（实测常 6.5pt vs 9pt，打印不可读）。"
                               "改用 tabularx + X 列、长列 p{} 定宽、缩写列名或拆表"),
                })
            # 表格环境里若无 tabularx{\textwidth} / \textwidth / \linewidth，则可能未齐框
            has_width = bool(re.search(
                r"tabularx\s*\{[^}]*\\textwidth|\\begin\{tabular\}\s*\{[^}]*\\textwidth"
                r"|\\linewidth|\\begin\{tabular\}\s*\{(?:p\{[^}]*textwidth)", body))
            if not has_width and re.search(r"\\begin\{tabular\}", body):
                findings.append({
                    "kind": "table_not_full_width",
                    "path": _norm(p.relative_to(root)),
                    "line": line,
                    "detail": ("表格未声明与正文同宽（未见 tabularx{\\textwidth} 或 p{...\\textwidth}）。"
                               "表格应与正文齐框：用 tabularx{\\textwidth} + X 列；"
                               "窄表视觉上缩在中间，与正文不对齐"),
                })
    return findings


# ---------------------------------------------------------------- F：摘要

def scan_abstract(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        if "摘要" not in text and "abstract" not in text.lower():
            continue
        m = re.search(r"(?:\\begin\{abstract\}|\\section\*?\{\s*摘要\s*\})(.*?)(?:\\end\{abstract\}|\\section|\\clearpage|\\newpage|$)",
                      text, re.S)
        if not m:
            continue
        body = m.group(1)
        plain = re.sub(r"\\[A-Za-z]+\*?(\[[^\]]*\])?(\{[^{}]*\})?", "", body)
        plain = re.sub(r"[{}$\\]", "", plain)
        hanzi = _hanzi_count(plain)
        line = text[:m.start()].count("\n") + 1
        if hanzi > ABSTRACT_MAX_HANZI:
            findings.append({
                "kind": "abstract_too_long",
                "path": _norm(p.relative_to(root)),
                "line": line,
                "hanzi": hanzi,
                "detail": (f"摘要 {hanzi} 字，超上限 {ABSTRACT_MAX_HANZI}"
                           f"（国赛版式下必然溢到第二页）。压到 450-650 字"),
            })
        if hanzi and hanzi < ABSTRACT_MIN_HANZI:
            findings.append({
                "kind": "abstract_too_short",
                "path": _norm(p.relative_to(root)),
                "line": line,
                "hanzi": hanzi,
                "detail": (f"摘要 {hanzi} 字，低于 {ABSTRACT_MIN_HANZI}——"
                           f"通常说明没写清每问的数值结果"),
            })
        if re.search(r"\\begin\{(table|tabular|equation|align)\}", body):
            findings.append({
                "kind": "abstract_has_float_or_formula",
                "path": _norm(p.relative_to(root)),
                "line": line,
                "detail": "摘要内出现表格或编号公式——摘要禁公式禁表，一律移入正文",
            })
    return findings


# ---------------------------------------------------------------- G：正文冗长

def scan_verbose(root: Path) -> list[dict]:
    findings = []
    for p in find_tex_files(root):
        text = _read(p)
        for pattern, reason in VERBOSE_PATTERNS:
            for m in pattern.finditer(text):
                line = text[:m.start()].count("\n") + 1
                findings.append({
                    "kind": "verbose_text",
                    "path": _norm(p.relative_to(root)),
                    "line": line,
                    "snippet": m.group(0)[:40],
                    "detail": f"正文含{reason}——删掉这段结论是否仍成立？成立即删",
                })
    return findings


# ---------------------------------------------------------------- CLI

CHECKS = {
    "caption": scan_captions,
    "note": scan_notes,
    "assumption": scan_assumptions,
    "formula": scan_formula_density,
    "table": scan_tables,
    "abstract": scan_abstract,
    "verbose": scan_verbose,
}


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(
        description="论文表达纪律检查（摘要/标题/假设/公式/表格宽度/冗长）")
    ap.add_argument("--root", default=".", help="项目根")
    ap.add_argument("--only", choices=sorted(CHECKS), action="append",
                    help="只跑指定检查（可多次）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true", help="有 findings 时退出码 1")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    selected = args.only or list(CHECKS)
    findings: list[dict] = []
    for name in selected:
        findings.extend(CHECKS[name](root))

    status = "FAIL" if findings else "PASS"
    report = {
        "root": str(root),
        "status": status,
        "thresholds": {
            "caption_max_hanzi": CAPTION_MAX_HANZI,
            "caption_max_words_en": CAPTION_MAX_WORDS_EN,
            "note_max_chars": NOTE_MAX_CHARS,
            "assumption_max": ASSUMPTION_MAX,
            "formula_min_total": FORMULA_MIN_TOTAL,
            "abstract_hanzi_range": [ABSTRACT_MIN_HANZI, ABSTRACT_MAX_HANZI],
        },
        "checked": selected,
        "findings": findings,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"论文表达纪律检查: {root}")
        if not findings:
            print("  ✅ 通过（标题长度/三层分工/假设条数/公式密度/表格齐框/摘要/冗长 均合规）")
        for f in findings:
            loc = f.get("path") or "-"
            ln = f" :{f['line']}" if f.get("line") else ""
            print(f"  [{f['kind']}] {loc}{ln}")
            print(f"      {f['detail']}")
            if f.get("snippet"):
                print(f"      片段: {f['snippet']}")
        print(f"\n结论: {status}（{len(findings)} 项）")
    return 1 if (args.strict and findings) else 0


if __name__ == "__main__":
    sys.exit(main())
