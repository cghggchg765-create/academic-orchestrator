#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""figure-pipeline 单入口调度器。

把一个请求变成可审计的运行包（run bundle）：

* 从 ``registry.json`` 的 ``routes`` 选路；
* 写出 ``handoff.json``、``runbook.md``、``state.json``；
* ``--stage audit`` 只执行只读、确定性的审计脚本（spec 校验、几何、排版、
  视觉密度、学术逻辑），不碰论文正文；
* 不改子技能、不覆盖论文、不代签人工门。

典型用法（论文框架图路线）::

    python scripts/dispatch.py --project "F:/.../项目" \
        --intent "论文框架图 AI 到 drawio" --stage preflight

    python scripts/dispatch.py --project "..." --intent "论文框架图 AI 到 drawio" \
        --stage audit

第二条只跑只读审计，结果写入 ``paper/figures/replica/runs/<timestamp>/``。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIPELINE_ROOT = HERE.parent
REGISTRY = PIPELINE_ROOT / "registry.json"
sys.path.insert(0, str(HERE))
try:
    from _roots import resolve_entry  # noqa: E402
except ImportError:  # 单独拷贝脚本时降级
    def resolve_entry(raw):
        p = Path(str(raw or "")).expanduser()
        return p if p.exists() else None


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def load_registry(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def score(route: dict, intent: str) -> int:
    text = intent.lower()
    hits = 0
    for keyword in route.get("keywords", []):
        if keyword and keyword.lower() in text:
            hits += 2
    if route.get("intent", "") and route["intent"].lower() in text:
        hits += 3
    return hits


def select_route(reg: dict, intent: str, route_id: str = "") -> tuple[dict, list[dict]]:
    routes = reg.get("routes", [])
    if route_id:
        selected = next((r for r in routes if r["id"] == route_id), None)
        if selected is None:
            raise SystemExit(f"route not found: {route_id}")
        return selected, []
    if not intent:
        raise SystemExit("pass --intent or --route")
    ranked = sorted(((score(r, intent), r) for r in routes), key=lambda x: (-x[0], x[1]["id"]))
    if not ranked or ranked[0][0] <= 0:
        raise SystemExit("no route matched; report a capability gap instead of inventing a flow")
    best = ranked[0][0]
    tied = [r for s, r in ranked if s == best]
    return tied[0], tied[1:]


def resolve_project(raw: str) -> Path:
    path = Path(raw).expanduser().resolve()
    if not path.is_dir():
        raise SystemExit(f"project does not exist: {path}")
    return path


def skill_entry(item: dict) -> tuple[Path, Path] | None:
    """把 registry 的一条技能解析成 (技能目录, SKILL.md)；解析不到返回 None。"""
    path = resolve_entry(item.get("path")) or resolve_entry(f"$SKILLS_ROOT/{item.get('name')}")
    entry = resolve_entry(item.get("entry")) if item.get("entry") else None
    if entry is None and path is not None:
        entry = path / "SKILL.md"
    if path is None or entry is None or not entry.exists():
        return None
    return entry.parent, entry


def discover(project: Path) -> dict:
    figures = project / "paper" / "figures"
    replica = figures / "replica"
    drawio_candidates = sorted(figures.glob("*.drawio"), key=lambda p: p.stat().st_mtime, reverse=True) \
        if figures.is_dir() else []
    drawio = None
    for name in ("framework_replica.drawio", "framework.drawio"):
        candidate = figures / name
        if candidate.exists():
            drawio = candidate
            break
    if drawio is None and drawio_candidates:
        drawio = drawio_candidates[0]
    spec = replica / "reconstruction-spec.json"
    preview = figures / "framework_replica_preview.png"
    if not preview.exists() and drawio is not None:
        preview = figures / f"{drawio.stem}_preview.png"
    return {
        "project": project,
        "paper": project / "paper",
        "figures": figures,
        "replica": replica,
        "drawio": drawio,
        "spec": spec if spec.exists() else None,
        "logic_map": (replica / "academic-logic-map.json")
        if (replica / "academic-logic-map.json").exists() else None,
        "preview": preview if preview.exists() else None,
        "acceptance": replica / "acceptance-record.md",
        "tokens": replica / "figure.tokens.json",
    }


def file_state(path: Path | None) -> dict:
    if path is None:
        return {"path": None, "exists": False}
    exists = path.exists()
    return {
        "path": str(path),
        "exists": exists,
        "size": path.stat().st_size if exists and path.is_file() else None,
        "sha256": sha256(path) if exists and path.is_file() else None,
    }


def stage_plan(primary: dict, files: dict, run_dir: Path) -> list[dict]:
    return [
        {"id": "S3R-0", "name": "立项与契约", "mode": "human+agent", "status": "pending",
         "outputs": ["source-pack.md", "qa-plan.json", "figure-contract.md", "figure.tokens.json"]},
        {"id": "S3R-1", "name": "AI 视觉探索", "mode": "human-gated", "status": "pending",
         "outputs": ["visual-exploration-log.md", "候选 PNG"]},
        {"id": "S3R-2", "name": "人工定稿", "mode": "human-gate", "status": "pending",
         "outputs": ["visual-direction.md"]},
        {"id": "S3R-3", "name": "分层 IR", "mode": "agent+script", "status": "pending",
         "outputs": ["reconstruction-spec.json", "academic-logic-map.json"]},
        {"id": "S3R-4", "name": "draw.io 复刻", "mode": "agent+script", "status": "pending",
         "outputs": ["framework_replica.drawio", "framework_replica_preview.png"]},
        {"id": "S3R-5", "name": "六审（结构/几何/排版/视觉/语义/学术逻辑）",
         "mode": "script+human", "status": "pending",
         "outputs": ["audit-structure.md", "audit-geometry.json", "audit-typography.json",
                     "audit-visual.json", "audit-semantic.md", "audit-academic-logic.md",
                     "scorecard.md"]},
        {"id": "S3R-6", "name": "人工分区验收", "mode": "human-gate", "status": "pending",
         "outputs": ["acceptance-record.md"]},
        {"id": "S3R-7", "name": "导出与论文同步", "mode": "human-gated", "status": "pending",
         "outputs": ["framework.pdf", "caption.tex", "main.pdf"]},
        {"id": "S3R-8", "name": "provenance 与清理", "mode": "agent+script", "status": "pending",
         "outputs": ["manifest.json"]},
        {"id": "S3R-9", "name": "复盘与 skill 回灌", "mode": "agent", "status": "pending",
         "outputs": ["skill 更新记录"]},
    ]


def audit_commands(primary_name: str, scripts: Path, files: dict, run_dir: Path) -> list[dict]:
    """只读审计命令；缺输入就跳过对应项，不伪装成已跑。"""
    if primary_name != "framework-figure-ai-to-drawio":
        return []
    py = sys.executable
    commands: list[dict] = []
    spec = files.get("spec")
    drawio = files.get("drawio")
    preview = files.get("preview")
    logic_map = files.get("logic_map")
    if spec:
        commands.append({
            "stage": "S3R-3/5", "purpose": "schema + evidence reference validation",
            "argv": [py, str(scripts / "validate_spec.py"), str(spec), "--strict-evidence",
                     "--report", str(run_dir / "audit-spec.json")]})
    if drawio:
        commands.append({
            "stage": "S3R-5", "purpose": "geometry audit",
            "argv": [py, str(scripts / "audit_geometry.py"), str(drawio), "--json",
                     "--report", str(run_dir / "audit-geometry.json")]})
        commands.append({
            "stage": "S3R-5", "purpose": "typography audit",
            "argv": [py, str(scripts / "audit_typography.py"), str(drawio), "--json",
                     "--report", str(run_dir / "audit-typography.json"),
                     "--target-width-mm", "160", "--min-body-pt", "7.2"]})
    if preview:
        commands.append({
            "stage": "S3R-5", "purpose": "visual density audit",
            "argv": [py, str(scripts / "audit_visual.py"), str(preview), "--json",
                     "--report", str(run_dir / "audit-visual.json"), "--min-density", "0.65",
                     "--max-density", "0.85", "--max-blank-run", "0.10"]})
    if spec and logic_map:
        commands.append({
            "stage": "S3R-5",
            "purpose": "academic logic audit (problem/claim/mechanism/construct/evidence/"
                       "inference/conclusion/boundary)",
            "argv": [py, str(scripts / "audit_academic_logic.py"),
                     "--spec", str(spec), "--logic-map", str(logic_map),
                     "--project", str(files["project"]),
                     "--out", str(run_dir / "audit-academic-logic.json"),
                     "--report", str(run_dir / "audit-academic-logic.md")]})
    return [c for c in commands if Path(c["argv"][1]).exists()]


def write_runbook(run_dir: Path, route: dict, primary: dict, aux: list[dict], files: dict,
                  stages: list[dict], commands: list[dict], warnings: list[str],
                  skill_dir: Path | None) -> str:
    aux_ids = ", ".join("`" + str(item["id"]) + "`" for item in aux) or "none"
    refs: list[str] = []
    if primary.get("name") == "framework-figure-ai-to-drawio" and skill_dir is not None:
        refs = [
            "references/source-pack-and-qa.md",
            "references/ai-visual-exploration.md",
            "references/layered-ir.md",
            "references/geometry-and-typography.md",
            "references/drawio-reproduction.md",
            "references/audit-and-acceptance.md",
            "references/academic-logic-review.md",
            "references/token-and-accessibility.md",
            "references/provenance-and-ai-policy.md",
        ]
    lines = [
        "# figure-pipeline runbook",
        "",
        f"- generated: {datetime.now().isoformat(timespec='seconds')}",
        f"- route: `{route['id']}` — {route['intent']}",
        f"- primary: `{primary['id']}` {primary['name']}",
        f"- aux: {aux_ids}",
        "",
        "## Read order (must read in full)",
        "",
        f"1. `{PIPELINE_ROOT / 'SKILL.md'}`",
    ]
    entry = resolve_entry(primary.get("entry")) or (
        (skill_dir / "SKILL.md") if skill_dir else None)
    lines.append(f"2. `{entry}`" if entry else "2. （primary 入口未解析到——先跑 doctor.py）")
    n = 3
    for ref in refs:
        path = skill_dir / ref if skill_dir else None
        if path is not None and path.exists():
            lines.append(f"{n}. `{path}`")
            n += 1
    lines += [
        f"{n}. The primary skill's other referenced files for the current stage; "
        "do not guess script arguments.",
        "",
        "## Project inputs",
        "",
    ]
    for label, key in (("paper", "paper"), ("figures", "figures"), ("replica", "replica"),
                       ("drawio", "drawio"), ("spec", "spec"), ("logic-map", "logic_map"),
                       ("preview", "preview")):
        value = files.get(key)
        lines.append(f"- {label}: `{value if value else None}`")
    lines += ["", "## S3R stage ledger", ""]
    for stage in stages:
        lines.append(f"- [ ] {stage['id']} {stage['name']} ({stage['mode']}) -> "
                     f"{', '.join(stage['outputs'])}")
    lines += ["", "## Safe commands", ""]
    if commands:
        for command in commands:
            argv = " ".join(f'"{a}"' if " " in a else a for a in command["argv"])
            lines.append(f"- {command['stage']}: {command['purpose']}")
            lines.append(f"  `{argv}`")
    else:
        lines.append("- No deterministic S3R commands were discovered; "
                     "read the primary skill before acting.")
    lines += [
        "",
        "## Human gates",
        "",
        "- Gate 1 (visual direction) and Gate 2 (section acceptance) are **not** "
        "signed by this runbook.",
        "- A green script audit is not a substitute for academic-logic review or "
        "human acceptance.",
        "",
        "## Warnings",
        "",
    ]
    lines += [f"- {w}" for w in warnings] if warnings else ["- none"]
    text = "\n".join(lines) + "\n"
    (run_dir / "runbook.md").write_text(text, encoding="utf-8")
    return text


def run_command(argv: list[str], cwd: Path, log: Path) -> dict:
    result = subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                            shell=False, timeout=600)
    log.write_text(
        f"$ {' '.join(argv)}\n\n[exit {result.returncode}]\n\nSTDOUT\n{result.stdout}\n\n"
        f"STDERR\n{result.stderr}\n",
        encoding="utf-8",
    )
    return {"argv": argv, "exit_code": result.returncode, "log": str(log)}


def default_run_dir(files: dict, project: Path) -> Path:
    base = files["replica"] if files["replica"].is_dir() else project
    return base / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")


def prepare(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    route, tied = select_route(reg, args.intent, args.route)
    by_id = {s["id"]: s for s in reg["skills"]}
    primary = by_id[route["primary"]]
    aux = [by_id[x] for x in route.get("aux", []) if x in by_id]
    project = resolve_project(args.project)
    files = discover(project)
    warnings: list[str] = []
    resolved = skill_entry(primary)
    if resolved is None:
        raise SystemExit(f"primary entry missing: {primary.get('entry')}（先跑 doctor.py）")
    skill_dir, entry = resolved
    for key in ("drawio", "spec", "preview"):
        if files.get(key) is None:
            warnings.append(f"{key} not found; later stages may be blocked")
    run_dir = Path(args.out) if args.out else default_run_dir(files, project)
    run_dir.mkdir(parents=True, exist_ok=True)
    stages = stage_plan(primary, files, run_dir)
    commands = audit_commands(primary.get("name", ""), skill_dir / "scripts", files, run_dir)
    write_runbook(run_dir, route, primary, aux, files, stages, commands, warnings, skill_dir)
    handoff = {
        "schema_version": "1.0",
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "user_intent": args.intent,
        "project": str(project),
        "route": route,
        "primary": primary,
        "primary_entry": str(entry),
        "aux": aux,
        "tied_routes": [r["id"] for r in tied],
        "files": {k: file_state(v) for k, v in files.items()
                  if k in ("drawio", "spec", "logic_map", "preview", "acceptance", "tokens")},
        "stages": stages,
        "commands": commands,
        "warnings": warnings,
        "human_gates": {"gate1": "pending", "gate2": "pending"},
    }
    (run_dir / "handoff.json").write_text(
        json.dumps(handoff, ensure_ascii=False, indent=2), encoding="utf-8")
    state = {
        "schema_version": "1.0",
        "run_dir": str(run_dir),
        "route": route["id"],
        "primary": primary["id"],
        "stages": {s["id"]: s["status"] for s in stages},
        "audit": {},
        "updated_at": datetime.now().isoformat(timespec="seconds"),
    }
    (run_dir / "state.json").write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps({"run_dir": str(run_dir), "route": route["id"],
                          "primary": primary["id"], "warnings": warnings,
                          "runbook": str(run_dir / "runbook.md")},
                         ensure_ascii=False, indent=2))
    else:
        print(f"prepared {run_dir}")
        print(f"route={route['id']} primary={primary['id']} {primary['name']}")
        print(f"runbook={run_dir / 'runbook.md'}")
        for warning in warnings:
            print(f"warning: {warning}")
    return 0


def audit(args: argparse.Namespace) -> int:
    reg = load_registry(args.registry)
    route, _ = select_route(reg, args.intent, args.route)
    by_id = {s["id"]: s for s in reg["skills"]}
    primary = by_id[route["primary"]]
    if primary.get("name") != "framework-figure-ai-to-drawio":
        raise SystemExit("audit stage currently supports the S3R framework-figure route only")
    resolved = skill_entry(primary)
    if resolved is None:
        raise SystemExit(f"primary entry missing: {primary.get('entry')}（先跑 doctor.py）")
    skill_dir, _ = resolved
    project = resolve_project(args.project)
    files = discover(project)
    if files["drawio"] is None:
        raise SystemExit("drawio not found; complete S3R-4 before audit")
    run_dir = Path(args.out) if args.out else default_run_dir(files, project)
    run_dir.mkdir(parents=True, exist_ok=True)
    scripts = skill_dir / "scripts"
    logs = run_dir / "logs"
    logs.mkdir(exist_ok=True)
    commands = audit_commands(primary.get("name", ""), scripts, files, run_dir)
    results: list[dict] = []
    if not commands:
        raise SystemExit("no runnable audit command; check spec/preview/logic-map presence")
    for command in commands:
        log_name = (command["purpose"].split(" ")[0].replace("/", "-") + ".log")
        results.append(run_command(command["argv"], project, logs / log_name))
    summary = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "run_dir": str(run_dir),
        "results": results,
        "note": "Script audits only; semantic review and the academic-logic judgment "
                "remain human-checked. No paper file was changed.",
    }
    (run_dir / "audit-summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    state_path = run_dir / "state.json"
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
        except Exception:
            state = {}
        state.setdefault("stages", {})["S3R-5"] = "partial"
        state["audit"] = summary
        state["updated_at"] = datetime.now().isoformat(timespec="seconds")
        state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(f"audit written to {run_dir}")
        for result in results:
            print(f"  exit={result['exit_code']} log={result['log']}")
    return 0 if all(r["exit_code"] == 0 for r in results) else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--intent", default="论文框架图 AI 视觉探索到 drawio 1:1 复刻")
    ap.add_argument("--route", default="")
    ap.add_argument("--stage", choices=["preflight", "audit"], default="preflight")
    ap.add_argument("--out", default="")
    ap.add_argument("--registry", type=Path, default=REGISTRY)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    if args.stage == "audit":
        return audit(args)
    return prepare(args)


if __name__ == "__main__":
    raise SystemExit(main())
