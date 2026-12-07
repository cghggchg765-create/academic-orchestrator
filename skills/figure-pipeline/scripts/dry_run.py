#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Dry-run figure-pipeline routing without executing any child skill.

只做路由判定与交接清单打印，不读写项目、不跑审计脚本。用于在真正派发前
确认"这个意图会落到哪个主技能、要带哪些约束"。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REGISTRY = HERE.parent / "registry.json"
sys.path.insert(0, str(HERE))
try:
    from _roots import resolve_entry  # noqa: E402
except ImportError:  # 单独拷贝脚本时降级
    def resolve_entry(raw):
        p = Path(str(raw or "")).expanduser()
        return p if p.exists() else None


def score(route: dict, intent: str) -> int:
    text = intent.lower()
    hits = 0
    for keyword in route.get("keywords", []):
        if keyword and keyword.lower() in text:
            hits += 2
    if route.get("intent", "") and route["intent"].lower() in text:
        hits += 3
    return hits


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--intent", default="")
    ap.add_argument("--route", default="")
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    reg = json.loads(args.registry.read_text(encoding="utf-8"))
    by_id = {s["id"]: s for s in reg["skills"]}
    routes = reg.get("routes", [])

    if args.route:
        selected = next((r for r in routes if r["id"] == args.route), None)
        if not selected:
            print(f"route not found: {args.route}", file=sys.stderr)
            return 2
        candidates = [selected]
    elif args.intent:
        ranked = sorted(((score(r, args.intent), r) for r in routes),
                        key=lambda x: (-x[0], x[1]["id"]))
        if not ranked or ranked[0][0] == 0:
            print("no route matched; report capability gap instead of inventing one", file=sys.stderr)
            return 3
        candidates = [ranked[0][1]]
        for s, r in ranked[1:]:
            if s == ranked[0][0]:
                candidates.append(r)
    else:
        print("pass --intent or --route", file=sys.stderr)
        return 2

    plans = []
    for route in candidates:
        primary = by_id[route["primary"]]
        entry = resolve_entry(primary.get("entry")) or (
            (resolve_entry(primary.get("path")) or Path()) / "SKILL.md")
        plans.append({
            "route": route["id"],
            "intent": route["intent"],
            "primary": primary,
            "primary_entry_resolved": str(entry) if Path(entry).exists() else None,
            "aux": [by_id[x] for x in route.get("aux", []) if x in by_id],
            "next": [by_id[x] for x in route.get("next", []) if x in by_id],
            "handoff": {
                "must_read": primary.get("entry"),
                "must_pass": ["用户原话/目标", "硬约束", "输入绝对路径", "已确认决策",
                              "期望产物", "验收要求"],
                "ask_child_to_run_own_qa": True,
            },
        })

    result = {"input": args.intent or args.route, "plans": plans}
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        for plan in plans:
            print(f"route={plan['route']} primary={plan['primary']['id']} "
                  f"{plan['primary']['name']}")
            print(f"  resolved={plan['primary_entry_resolved']}")
            print(f"  aux={[x['id'] for x in plan['aux']]} "
                  f"next={[x['id'] for x in plan['next']]}")
            print(f"  read={plan['handoff']['must_read']}")
            print(f"  pass={', '.join(plan['handoff']['must_pass'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
