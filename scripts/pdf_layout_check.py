#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PDF 版面量化检查（末页溢版 / 表格齐框 / 图表标题折行）。

为什么需要
----------
`skills/mm-pdf-vision/references/quantified-layout-checks.md` 的第 7/8/9 项
写了判据、写了算法、写了阈值——但**没有任何脚本实现**，长期只能人工逐页看。
真实事故："第 30 页 Conclusion 直接超出 PDF 页面"就是靠人眼发现的。

本脚本把这三项做成可跑命令（其余 6 项已有独立脚本）。

三个检查
--------
7. 末页溢版：
   - 正文最后一页最末文本块的底边是否越过版心下沿
   - 是否多出（近乎）空白页
   判据：越界即 FAIL。

8. 表格与正文齐框：
   - 表格（按"含 | 或连续短行"的块识别）左右边界 vs 正文段落的左右边界
   - 容差 3pt；窄于正文 = P1，超出右边界 = FAIL
   注意：这是**启发式**——PDF 里表格没有语义标记，只能靠几何 + 文本特征猜。
   宁可漏报也不要把普通段落误判成表格（否则每篇论文恒报）。

9. 图表标题折行：
   - 以"图 N"/"表 N"/"Figure N"/"Table N" 开头的文本块，按 y 聚类算行数
   - ≥2 行 = FAIL（标题折行会把图表下挤，加剧版面漂移与末页溢出）

依赖：PyMuPDF（fitz）。缺失时打印安装提示并非零退出（与同目录其他脚本一致）。

用法
----
    python scripts/pdf_layout_check.py main.pdf
    python scripts/pdf_layout_check.py main.pdf --json
    python scripts/pdf_layout_check.py main.pdf --strict     # 有 FAIL 时退出码 1
    python scripts/pdf_layout_check.py main.pdf --body-start 4   # 正文从第 4 页起（CUMCM）
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

# ---------------------------------------------------------------- 阈值
EDGE_TOLERANCE_PT = 3.0      # 表格与正文边界对齐容差
BOTTOM_MARGIN_RATIO = 0.94   # 版心下沿估计：页高 * 该比例（超出视为溢版）
BLANK_PAGE_RATIO = 0.01      # 文本面积占比低于此视为空白页
CAPTION_LINE_MAX = 1         # 标题允许行数
TABLE_ROW_HINT = 3           # 连续 ≥3 个短行且 y 间距均匀 → 判为表格块

CAPTION_RE = re.compile(
    r"^\s*(图|表|Figure|Table|Fig\.)\s*[0-9]+([-.]?[0-9]+)?\s*[：:.、 ]",
    re.IGNORECASE)

# 正文里引用图表的常见句式——这些**不是标题**，是叙述句。
# 判据：编号后面紧跟谓语动词/代词（"Fig. 8 shows ..."、"图 3 表明 ..."）。
# 标题是名词短语（"图 3 覆盖宽度随距离变化"），不会有谓语。
CAPTION_SENTENCE_RE = re.compile(
    r"^\s*(图|表|Figure|Table|Fig\.)\s*[0-9]+([-.]?[0-9]+)?\s*[：:.、 ]?\s*"
    r"(shows?|illustrates?|depicts?|demonstrates?|answers?|indicates?|reveals?|"
    r"suggests?|compares?|presents?|reports?|gives?|plots?|displays?|"
    r"表明|展示|显示|说明|给出|描述|呈现|对比|揭示|反映|绘制)",
    re.IGNORECASE)


def _is_caption(text: str) -> bool:
    """是否真的是图表标题（而非正文里引用图表的叙述句）。"""
    if not CAPTION_RE.match(text):
        return False
    if CAPTION_SENTENCE_RE.match(text):
        return False   # "Fig. 8 shows why..." 是正文
    return True


def _require_fitz():
    try:
        import fitz  # noqa: F401
        return fitz
    except ImportError:
        print("需要 PyMuPDF：pip install pymupdf", file=sys.stderr)
        print("（项目 venv 常未安装；用装了它的解释器，或先装再跑）", file=sys.stderr)
        sys.exit(2)


def _blocks(page):
    """返回该页文本块 [(x0, y0, x1, y1, text)]，过滤空块。"""
    out = []
    for b in page.get_text("blocks"):
        if len(b) < 5:
            continue
        x0, y0, x1, y1, text = b[0], b[1], b[2], b[3], b[4]
        if str(text).strip():
            out.append((float(x0), float(y0), float(x1), float(y1), str(text)))
    return out


def _body_x_range(pages):
    """全篇正文段落的左右边界（取出现最多的 x0/x1，抗表格干扰）。"""
    from collections import Counter
    x0s, x1s = Counter(), Counter()
    for page in pages:
        for x0, _y0, x1, _y1, text in _blocks(page):
            # 只统计"像正文段落"的块：够长、不是标题
            if len(text.strip()) < 40:
                continue
            if _is_caption(text):
                continue
            x0s[round(x0, 1)] += 1
            x1s[round(x1, 1)] += 1
    if not x0s or not x1s:
        return None, None
    return x0s.most_common(1)[0][0], x1s.most_common(1)[0][0]


def _is_furniture(text: str) -> bool:
    """页眉/页脚/页码等版面固定件——不算"实质内容"。"""
    t = text.strip()
    if not t:
        return True
    if len(t) <= 12 and re.fullmatch(r"[-–—\s]*\d+[-–—\s]*", t):
        return True   # 纯页码
    if re.fullmatch(r"[·.\s\-–—0-9]{1,20}", t):
        return True   # 点线/页码装饰
    return False


def check_last_page_overflow(pages, page_height):
    """7. 末页溢版。

    "末页"= 最后一个**有实质内容**的页（跳过只有页码/页眉/空白的页）。
    原实现只看物理最后一页：若末页恰好只有页码，真正的溢版页会被漏掉。
    """
    findings = []
    if not pages:
        return findings
    bottom_limit = page_height * BOTTOM_MARGIN_RATIO
    last_idx = None
    for i in range(len(pages) - 1, -1, -1):
        content = [b for b in _blocks(pages[i]) if not _is_furniture(b[4])]
        if content:
            last_idx = i
            break
    if last_idx is None:
        return findings
    blocks = [b for b in _blocks(pages[last_idx]) if not _is_furniture(b[4])]
    if not blocks:
        return findings
    max_y1 = max(b[3] for b in blocks)
    if max_y1 > bottom_limit:
        findings.append({
            "kind": "last_page_overflow",
            "check": 7,
            "page": last_idx + 1,
            "detail": (f"末页文本底边 {max_y1:.1f}pt 超过版心下沿估计 {bottom_limit:.1f}pt"
                       f"（页高 {page_height:.0f}）——内容可能溢出页面被裁切。"
                       f"修法：结论节页底仅剩 1-2 行时用 \\needspace{{5\\baselineskip}} 或 \\newpage 主动分页"),
        })
    # 末尾空白页
    for j in range(last_idx + 1, len(pages)):
        if len(_blocks(pages[j])) == 0:
            findings.append({
                "kind": "trailing_blank_page",
                "check": 7,
                "page": j + 1,
                "detail": f"第 {j + 1} 页无任何文本（多余空白页）——检查 \\clearpage 或 \\newpage 是否重复",
            })
    return findings


def _looks_like_table(blocks):
    """启发式识别表格块：连续 ≥3 个"短行、等宽、行距均匀"的块。"""
    rows = [b for b in blocks if len(b[4].strip()) <= 60]
    if len(rows) < TABLE_ROW_HINT:
        return False
    ys = sorted(b[1] for b in rows)
    gaps = [ys[i + 1] - ys[i] for i in range(len(ys) - 1)]
    if not gaps:
        return False
    avg = sum(gaps) / len(gaps)
    if avg <= 0:
        return False
    # 行距均匀（标准差 < 均值的 25%）
    var = sum((g - avg) ** 2 for g in gaps) / len(gaps)
    return (var ** 0.5) <= avg * 0.25


def check_table_width(pages, body_x0, body_x1):
    """8. 表格与正文齐框（启发式）。"""
    findings = []
    if body_x0 is None or body_x1 is None:
        return findings
    for i, page in enumerate(pages):
        blocks = _blocks(page)
        if not _looks_like_table(blocks):
            continue
        # 取该页最长块的右边界作为表格右界（表格通常最宽）
        cand = [b for b in blocks if len(b[4].strip()) <= 60]
        if not cand:
            continue
        t_x0 = min(b[0] for b in cand)
        t_x1 = max(b[2] for b in cand)
        if t_x1 > body_x1 + EDGE_TOLERANCE_PT:
            findings.append({
                "kind": "table_overflows_right",
                "check": 8,
                "page": i + 1,
                "detail": (f"表格右边界 {t_x1:.1f}pt 超出正文右界 {body_x1:.1f}pt"
                           f"（容差 {EDGE_TOLERANCE_PT}）——表格应与正文齐框，"
                           f"用 tabularx{{\\textwidth}} + X 列，禁 resizebox 缩字号"),
            })
        elif t_x1 < body_x1 - EDGE_TOLERANCE_PT * 3:
            findings.append({
                "kind": "table_narrower_than_body",
                "check": 8,
                "severity": "P1",
                "page": i + 1,
                "detail": (f"表格右边界 {t_x1:.1f}pt 明显窄于正文右界 {body_x1:.1f}pt"
                           f"——视觉上表格缩在中间，与正文不对齐。"
                           f"用 X 列拉宽或补说明列"),
            })
    return findings


def check_caption_wrap(pages):
    """9. 图表标题折行。"""
    findings = []
    for i, page in enumerate(pages):
        blocks = _blocks(page)
        # 找出标题块，判断其高度是否相当于多行
        for b in blocks:
            text = b[4].strip()
            if not _is_caption(text):
                continue
            height = b[3] - b[1]
            # 单行高度通常 <16pt；按块高估算行数
            est_lines = max(1, round(height / 14.0))
            if est_lines > CAPTION_LINE_MAX:
                hanzi = len(re.findall(r"[\u4e00-\u9fff]", text))
                findings.append({
                    "kind": "caption_wrapped",
                    "check": 9,
                    "page": i + 1,
                    "detail": (f"图表标题疑似折行（块高 {height:.1f}pt ≈ {est_lines} 行）："
                               f"「{text[:40]}…」{hanzi} 汉字。"
                               f"标题须 ≤20 汉字且一行——过长会折行把图表下挤、加剧版面漂移"),
                })
    return findings


def check_abstract_oneline(pages, body_start_idx):
    """10. 摘要必须落在 1 页内。

    静态检查只能估字数（paper_discipline_lint 的 450-650 字），但字数是代理指标——
    真正的要求是"摘要页之后紧接正文，不溢出到第二页"。这只能从 PDF 看：
    摘要页的最后一个文本块之后，若还有摘要内容延续到下一页，就是溢页。

    判定：摘要页（body_start_idx 之前一页，通常第 3 页）之后的第一页，
    若其首个内容块是摘要的延续（无章节标题特征且紧接摘要页底部满页），判溢页。
    这是启发式，因此记为 P1（提醒）而非 FAIL——避免误伤非标准版式。
    """
    findings = []
    idx = body_start_idx - 1          # 摘要页下标（正文首页 -1）
    if idx < 0 or idx >= len(pages):
        return findings
    abs_page = pages[idx]
    # 摘要页若底部几乎排满（最后一块底边接近页高-下边距），很可能溢到下一页
    blocks = _blocks(abs_page)
    if not blocks:
        return findings
    last = max(blocks, key=lambda b: b[3])
    bottom_gap = abs_page.rect.height - last[3]
    # 下边距通常 60-90pt；若剩余不足 40pt 说明本页已排满，摘要很可能继续
    if bottom_gap < 40:
        nxt = pages[idx + 1] if idx + 1 < len(pages) else None
        if nxt is not None:
            nxt_blocks = _blocks(nxt)
            first_txt = nxt_blocks[0][4].strip() if nxt_blocks else ""
            # 下一页首块若不像章节标题（不以"1 ""2 "或"第X章"开头），视为摘要延续
            looks_like_heading = bool(re.match(r"^(\d+(\.\d+)*\s|第[一二三四五六七八九十]+[章节])", first_txt))
            if not looks_like_heading:
                findings.append({
                    "kind": "abstract_overflow",
                    "check": 10,
                    "page": idx + 1,
                    "severity": "P1",
                    "detail": (f"摘要页底部仅余 {bottom_gap:.0f}pt（已排满），下一页首块不是章节标题"
                               f"（「{first_txt[:30]}」）——摘要可能溢到第二页。"
                               f"要求：摘要（含关键词）完整落在 1 页内，压到 450-650 字"),
                })
    return findings


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="PDF 版面量化检查（末页溢版/表格齐框/标题折行）")
    ap.add_argument("pdf", help="PDF 文件路径")
    ap.add_argument("--body-start", type=int, default=1,
                    help="正文起始页（1-based；CUMCM 从第 4 页起算正文）")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    fitz = _require_fitz()
    path = Path(args.pdf)
    if not path.is_file():
        sys.exit(f"[pdf_layout_check] PDF 不存在: {path}")

    doc = fitz.open(str(path))
    all_pages = [doc[i] for i in range(len(doc))]
    page_height = all_pages[0].rect.height if all_pages else 842.0

    # 只检查正文部分（附录/承诺书不参与版面判定）
    start = max(0, args.body_start - 1)
    pages = all_pages[start:]

    body_x0, body_x1 = _body_x_range(pages)
    findings = []
    findings += check_last_page_overflow(pages, page_height)
    findings += check_table_width(pages, body_x0, body_x1)
    findings += check_caption_wrap(pages)
    # 摘要页在正文首页之前（all_pages 里定位，不是 pages 切片）
    findings += check_abstract_oneline(all_pages, max(0, args.body_start - 1))

    fails = [f for f in findings if f.get("severity") != "P1"]
    status = "FAIL" if fails else ("PASS_WITH_P1" if findings else "PASS")
    report = {
        "pdf": str(path),
        "status": status,
        "pages_checked": len(pages),
        "body_start": args.body_start,
        "body_x_range": [body_x0, body_x1],
        "findings": findings,
    }
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"PDF 版面检查: {path}（{len(pages)} 页，正文起第 {args.body_start} 页）")
        print(f"  正文左右边界: {body_x0} ~ {body_x1}")
        if not findings:
            print("  ✅ 通过（末页不溢版 / 表格齐框 / 标题不折行）")
        for f in findings:
            tag = f"[{f['severity']}]" if f.get("severity") else "[FAIL]"
            print(f"  {tag} 检查{f['check']} 第{f.get('page', '?')}页  {f['detail']}")
        print(f"\n结论: {status}（{len(findings)} 项）")
    return 1 if (args.strict and fails) else 0


if __name__ == "__main__":
    sys.exit(main())
