#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""跨 Agent 请求单（request ticket）——解决「信息孤岛」的机器通道。

为什么必须是"请求单"而不是"消息队列"
--------------------------------------
宿主运行时的硬约束（已实证）：

  · 子 Agent 的工具表被强制剔除 `Agent`/`Task` → 子 Agent 无法再派发，
    也就无法直接对话兄弟 Agent；
  · 没有官方消息总线 / 任务队列 / 共享内存；
  · `SendMessage`（主→子）与 `RespondToCoordinator`（子→主）存在，但插件
    **读不到** `RespondToCoordinator` 的投递结果；
  · hooks 的 `async` 是空操作、且没有 `SubagentStop` 事件 → hooks 不能做编排。

因此唯一可靠的跨 Agent 载体是**磁盘文件 + 主 Agent 中转**。

原实现只有散文约定：子 Agent 在返回文本里写 `[PREREQ-REQUEST]`，靠主 Agent
"读到并记得转派"。漏读即孤岛，且无从审计。本模块把它变成工单：

  子 Agent ──request-open──> requests.jsonl（哈希链，status=open）
                                    │
                       主 Agent ──request-list（扫描待处理）
                                    │
               ┌──request-answer──> request-answers.jsonl（status=answered）
               └──request-close───> 显式关闭（closed_unanswerable + 理由）

**阻断语义**（用户决策）：节点存在 blocking=true 且 status=open 的请求时，
`require_requests_resolved` 让该节点无法完成（与 CORRECTION_UNACKED 同口径）。
这是"请求单"优于"自由文本"的根本点：可查、可计数、可阻断。

落盘
----
  state/reports/requests.jsonl         请求事件流（append-only + prev_hash/event_hash）
  state/reports/request-answers.jsonl  答复事件流（同构哈希链）

复用 state_events 的 `_append_chained` / `_verify_chain_file`，与 corrections
完全同构——同一套防篡改语义，审计侧只需照抄一处范式。
"""
from __future__ import annotations

import json
import os
import re
import sys

from state_defs import NODES, STATE_DIR, now_iso, require_single_line

REQUESTS = os.path.join(STATE_DIR, "reports", "requests.jsonl")
REQUEST_ANSWERS = os.path.join(STATE_DIR, "reports", "request-answers.jsonl")

# 请求种类：决定主 Agent 该找谁
#   prereq        缺前置产物/假设 → 找上游节点 Agent 或用户
#   clarification 需求歧义        → 找主 Agent / 用户
#   conflict      与兄弟分支冲突  → 主 Agent 裁决
#   defect        发现上游产物有错 → 主 Agent 判是否 cascade-invalidate
REQUEST_KINDS = {
    "prereq": "缺少前置产物或假设",
    "clarification": "需求/口径歧义，需要明确",
    "conflict": "与兄弟分支或既有产物冲突，需要裁决",
    "defect": "发现上游产物有错，需要修正",
}

STATUS_OPEN = "open"
STATUS_ANSWERED = "answered"
STATUS_CLOSED = "closed_unanswerable"

# 超过多久未处理算"被遗忘"（供 project-audit 报 stale，不阻断）
STALE_HOURS = 24

# 子 Agent 返回文本里的旧式信号（保留兼容：人读兜底 + result-ingest 自动开单）
SIGNAL_PATTERNS = {
    "prereq": re.compile(r"\[PREREQ-REQUEST\]", re.IGNORECASE),
    "clarification": re.compile(r"\[REVIEW-REQUEST\]", re.IGNORECASE),
    "defect": re.compile(r"\[ESCALATE\]", re.IGNORECASE),
}


# ---------------------------------------------------------------- 底层读写

def _ledger(root, rel):
    return os.path.join(os.path.abspath(root), rel)


def _read_events(root, rel):
    """读事件流；损坏行跳过（不静默重置，调用方按条数自行判断）。"""
    path = _ledger(root, rel)
    if not os.path.isfile(path):
        return []
    out = []
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if not line.strip():
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(obj, dict):
                    out.append(obj)
    except OSError:
        return []
    return out


def _append(root, rel, record):
    """追加一条哈希链事件（复用 state_events 的实现，保证与 corrections 同构）。"""
    from state_events import _append_chained
    return _append_chained(_ledger(root, rel), record)


# ---------------------------------------------------------------- 请求单状态机

def _validate_kind(kind):
    if kind not in REQUEST_KINDS:
        sys.exit(f"[state_utils] 非法请求种类: {kind!r}；合法值: "
                 f"{', '.join(REQUEST_KINDS)}（{'; '.join(f'{k}={v}' for k, v in REQUEST_KINDS.items())}）")
    return kind


def _request_id(payload):
    """request_id 由内容派生（幂等：同 agent 同问题不重复开单）。"""
    import hashlib
    material = "|".join([
        str(payload.get("from_agent") or ""),
        str(payload.get("node") or ""),
        str(payload.get("kind") or ""),
        str(payload.get("target") or ""),
        str(payload.get("question") or ""),
    ])
    return "req_" + hashlib.sha256(material.encode("utf-8")).hexdigest()[:12]


def latest_requests(root, node=None):
    """按 request_id 折叠事件流，返回当前态请求列表（含 status/answer）。"""
    events = _read_events(root, REQUESTS)
    answers = _read_events(root, REQUEST_ANSWERS)

    merged: dict[str, dict] = {}
    for ev in events:
        rid = ev.get("request_id")
        if not rid:
            continue
        merged[rid] = dict(ev)  # 后来的事件覆盖前者（reopen 等）

    for ans in answers:
        rid = ans.get("request_id")
        if rid not in merged:
            continue
        target = merged[rid]
        status = ans.get("status") or STATUS_ANSWERED
        target["status"] = status
        target["answered_at"] = ans.get("ts")
        target["answered_by"] = ans.get("by")
        target["answer"] = ans.get("answer") or ""
        target["answer_evidence"] = ans.get("evidence") or ""
        if status == STATUS_CLOSED:
            target["closed_reason"] = ans.get("reason") or ""

    items = list(merged.values())
    if node:
        items = [i for i in items if i.get("node") == node]
    items.sort(key=lambda i: (i.get("ts") or "", i.get("request_id") or ""))
    return items


def open_requests(root, node=None, blocking_only=False):
    items = [i for i in latest_requests(root, node=node)
             if (i.get("status") or STATUS_OPEN) == STATUS_OPEN]
    if blocking_only:
        items = [i for i in items if i.get("blocking")]
    return items


def summarize_requests(root, node=None):
    """汇总（供 project-audit / request-list 展示）。"""
    items = latest_requests(root, node=node)
    out = {"total": len(items), "open": 0, "open_blocking": 0,
           "answered": 0, "closed": 0, "stale": 0, "stale_hours": STALE_HOURS,
           "by_kind": {}, "by_node": {}}
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    for it in items:
        status = it.get("status") or STATUS_OPEN
        if status == STATUS_OPEN:
            out["open"] += 1
            if it.get("blocking"):
                out["open_blocking"] += 1
            # stale：开单太久没人管（提示主 Agent 遗忘，不阻断）
            ts = _parse_ts(it.get("ts"))
            if ts is not None:
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if (now - ts).total_seconds() > STALE_HOURS * 3600:
                    out["stale"] += 1
        elif status == STATUS_ANSWERED:
            out["answered"] += 1
        else:
            out["closed"] += 1
        kind = it.get("kind") or "-"
        out["by_kind"][kind] = out["by_kind"].get(kind, 0) + 1
        nd = it.get("node") or "-"
        out["by_node"][nd] = out["by_node"].get(nd, 0) + 1
    return out


def _parse_ts(text):
    from datetime import datetime
    if not text:
        return None
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- 阻断校验

def require_requests_resolved(root, node):
    """节点完成前必须处理掉自己开出的 blocking 请求。

    与 `require_correction_closure`（CORRECTION_UNACKED）同口径：这是**门禁判据**，
    不是前置条件，因此不随 `--skip-prereq` 放宽。

    为什么必须阻断：请求单的全部价值在于"主 Agent 不能视而不见"。若不阻断，
    子 Agent 会学到"开单也没用，不如自己猜"，孤岛问题原样回归。

    只查本节点：别的节点的未决请求与本节点能否完成无关（跨节点协调由
    project-audit 的 stale 提示兜底）。
    """
    pending = open_requests(root, node=node, blocking_only=True)
    if not pending:
        return
    lines = [f"[state_utils] 拒绝完成 {node}：有 {len(pending)} 条 blocking 请求未处理。"]
    for it in pending:
        lines.append(
            f"  · {it.get('request_id')} [{it.get('kind')}] from={it.get('from_agent')} "
            f"target={it.get('target')} @ {it.get('ts')}")
        lines.append(f"    问题: {str(it.get('question') or '')[:200]}")
    lines.append("")
    lines.append("  修法（二选一，都必须落盘）：")
    lines.append("    python state/state_utils.py request-answer <request_id> --by <agent> "
                 "--answer \"<答复>\"")
    lines.append("    python state/state_utils.py request-close <request_id> "
                 "--reason \"<为何无法/无需回答>\"")
    lines.append("  说明：request-close 视为显式裁决（留痕可审计），不是忽略。")
    sys.exit("\n".join(lines))


# ---------------------------------------------------------------- 信号解析（旧式文本 → 结构化）

def parse_signals(text, *, from_agent="", node="", target="main"):
    """从子 Agent 的返回文本识别 `[PREREQ-REQUEST]` 等信号，转成待开单记录。

    存在理由：存量文档与 21 个 agent 都还在写这三种文本信号。完全废弃会打断
    现有行为；只留文本又回到"靠主 Agent 记性"。折中：文本信号继续有效，
    但 `result-ingest` 会自动把它转成请求单（机器路径），文本只作人读兜底。

    返回 [{"kind","blocking","target","question"}]；同一信号块内多行合并为一个问题。
    """
    if not isinstance(text, str) or not text.strip():
        return []
    found = []
    lines = text.splitlines()
    for idx, line in enumerate(lines):
        matched = None
        for kind, pattern in SIGNAL_PATTERNS.items():
            if pattern.search(line):
                matched = kind
                break
        if not matched:
            continue
        # 取该信号行 + 后续缩进/普通行，直到空行或下一个信号
        body = [line.strip()]
        for follow in lines[idx + 1: idx + 8]:
            if not follow.strip():
                break
            if any(p.search(follow) for p in SIGNAL_PATTERNS.values()):
                break
            body.append(follow.strip())
        question = " / ".join(s for s in body if s)
        found.append({
            "kind": matched,
            # ESCALATE 默认 blocking（连续失败需要人介入）；其余默认不阻断，
            # 由调用方按上下文决定是否升级——避免把普通询问全变成硬拦。
            "blocking": matched == "defect",
            "target": target,
            "question": question[:800],
        })
    return found


# ---------------------------------------------------------------- CLI 命令

def cmd_request_open(args):
    root = os.path.abspath(args.dir)
    node = args.node
    if node not in NODES:
        sys.exit(f"[state_utils] 非法节点: {node}")
    kind = _validate_kind(args.kind)
    from_agent = str(args.from_agent or "").strip()
    if not from_agent:
        sys.exit("[state_utils] request-open 必须提供 --from <agent>（谁在请求）")
    target = str(args.target or "main").strip() or "main"
    question = require_single_line(args.question or "", "request-open 的 --question", 800)
    if not question.strip():
        sys.exit("[state_utils] request-open 必须提供 --question（具体到可回答）")

    payload = {
        "ts": now_iso(),
        "request_id": "",  # 下面回填
        "from_agent": from_agent,
        "node": node,
        "round": getattr(args, "round", None),
        "scope_id": getattr(args, "scope_id", None),
        "kind": kind,
        "blocking": bool(getattr(args, "blocking", False)),
        "target": target,
        "question": question,
        "evidence": str(getattr(args, "evidence", "") or ""),
        "status": STATUS_OPEN,
    }
    # 缺前置类请求：自动附上缺失前置链，主 Agent 不必自己推导该找谁。
    # 复用 orchestrator_runtime.prerequisite_chain（原 request_prerequisite，
    # 曾是零调用方死接口）——这里把它接进真实消费路径。
    if getattr(args, "suggest_prereq", False) or kind == "prereq":
        try:
            import os as _os
            import sys as _sys
            _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
            from orchestrator_runtime import prerequisite_chain
            chain = prerequisite_chain(root, node)
            if chain.get("chain"):
                payload["prereq_chain"] = chain["chain"]
                if not payload.get("evidence"):
                    payload["evidence"] = "缺失前置链: " + " → ".join(chain["chain"])
        except Exception:  # noqa: BLE001 - 建议信息拿不到不该阻断开单
            pass
    payload["request_id"] = _request_id(payload)

    # 幂等：同 request_id 已存在且仍 open → 不重复开单
    existing = {i.get("request_id"): i for i in latest_requests(root)}
    prior = existing.get(payload["request_id"])
    if prior and (prior.get("status") or STATUS_OPEN) == STATUS_OPEN:
        print(json.dumps({
            "request_id": payload["request_id"],
            "status": STATUS_OPEN,
            "duplicate": True,
            "hint": "同内容的请求单已存在且未处理，未重复开单",
        }, ensure_ascii=False, indent=2))
        return

    _append(root, REQUESTS, payload)
    print(json.dumps({
        "request_id": payload["request_id"],
        "status": STATUS_OPEN,
        "kind": kind,
        "blocking": payload["blocking"],
        "node": node,
        "target": target,
        "path": REQUESTS.replace("\\", "/"),
        "hint": ("blocking=true：本节点完成前必须 request-answer 或 request-close，"
                 "否则 node-finish / result-ingest 会被拒绝") if payload["blocking"] else
                "非阻断：主 Agent 应处理，但不阻止本节点完成",
    }, ensure_ascii=False, indent=2))


def cmd_request_list(args):
    root = os.path.abspath(args.dir)
    node = getattr(args, "node", None) or None
    items = latest_requests(root, node=node)
    if getattr(args, "open", False) or not getattr(args, "all", False):
        items = [i for i in items if (i.get("status") or STATUS_OPEN) == STATUS_OPEN]
    if getattr(args, "blocking", False):
        items = [i for i in items if i.get("blocking")]
    summary = summarize_requests(root, node=node)

    if getattr(args, "json", False):
        print(json.dumps({"node": node, "count": len(items),
                          "requests": items, "summary": summary},
                         ensure_ascii=False, indent=2))
        return

    print(f"# 请求单（{REQUESTS.replace(os.sep, '/')}）"
          + (f" node={node}" if node else " 全项目"))
    if not items:
        print("- 无待处理请求")
    for it in items:
        mark = "🔴 阻断" if it.get("blocking") else "○ 非阻断"
        print(f"- [{it.get('ts')}] {it.get('request_id')} {mark} "
              f"kind={it.get('kind')} from={it.get('from_agent')} "
              f"node={it.get('node')} target={it.get('target')}")
        print(f"    问题: {str(it.get('question') or '')[:240]}")
        if it.get("evidence"):
            print(f"    已查: {str(it.get('evidence'))[:160]}")
    if summary["open_blocking"] or summary["stale"]:
        print(f"\n⚠ open={summary['open']}（其中 blocking={summary['open_blocking']}）、"
              f"stale(>{STALE_HOURS}h)={summary['stale']}。")


def cmd_request_answer(args):
    root = os.path.abspath(args.dir)
    rid = str(args.request_id or "").strip()
    if not rid:
        sys.exit("[state_utils] request-answer 必须提供 request_id")
    known = {i.get("request_id"): i for i in latest_requests(root)}
    target = known.get(rid)
    if not target:
        sys.exit(f"[state_utils] 请求单不存在: {rid}（先 request-list 确认）")
    if (target.get("status") or STATUS_OPEN) != STATUS_OPEN:
        sys.exit(f"[state_utils] 请求单 {rid} 已是 {target.get('status')}，不能重复答复")
    answer = require_single_line(args.answer or "", "request-answer 的 --answer", 2000)
    if not answer.strip():
        sys.exit("[state_utils] request-answer 必须提供 --answer（实际答复内容）")
    by = str(args.by or "main-agent").strip() or "main-agent"
    evidence = str(getattr(args, "evidence", "") or "")

    record = {
        "ts": now_iso(),
        "request_id": rid,
        "status": STATUS_ANSWERED,
        "by": by,
        "answer": answer,
        "evidence": evidence,
        "for_node": target.get("node"),
    }
    _append(root, REQUEST_ANSWERS, record)
    print(json.dumps({
        "request_id": rid,
        "status": STATUS_ANSWERED,
        "answered_by": by,
        "for_node": target.get("node"),
        "hint": "答案已落盘。请求方的 next 步骤应从 request-list --all 读取该条 answer 字段。",
    }, ensure_ascii=False, indent=2))


def cmd_request_close(args):
    root = os.path.abspath(args.dir)
    rid = str(args.request_id or "").strip()
    if not rid:
        sys.exit("[state_utils] request-close 必须提供 request_id")
    known = {i.get("request_id"): i for i in latest_requests(root)}
    target = known.get(rid)
    if not target:
        sys.exit(f"[state_utils] 请求单不存在: {rid}")
    if (target.get("status") or STATUS_OPEN) != STATUS_OPEN:
        sys.exit(f"[state_utils] 请求单 {rid} 已是 {target.get('status')}，不能重复关闭")
    reason = require_single_line(args.reason or "", "request-close 的 --reason", 800)
    if not reason.strip():
        sys.exit("[state_utils] request-close 必须提供 --reason（为何无法/无需回答）")

    record = {
        "ts": now_iso(),
        "request_id": rid,
        "status": STATUS_CLOSED,
        "by": str(args.by or "main-agent").strip() or "main-agent",
        "answer": "",
        "reason": reason,
        "for_node": target.get("node"),
    }
    _append(root, REQUEST_ANSWERS, record)
    print(json.dumps({
        "request_id": rid,
        "status": STATUS_CLOSED,
        "reason": reason,
        "for_node": target.get("node"),
        "hint": "已显式关闭并留痕；请求方应据此调整方案（而非继续等待）。",
    }, ensure_ascii=False, indent=2))


# `from state_requests import *` 只导出对外契约，避免 json/os/re 污染 state_utils 命名空间。
__all__ = [
    "REQUESTS", "REQUEST_ANSWERS", "REQUEST_KINDS", "STATUS_OPEN", "STATUS_ANSWERED",
    "STATUS_CLOSED", "STALE_HOURS", "latest_requests", "open_requests",
    "summarize_requests", "require_requests_resolved", "parse_signals",
    "cmd_request_open", "cmd_request_list", "cmd_request_answer", "cmd_request_close",
]
