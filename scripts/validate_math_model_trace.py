#!/usr/bin/env python3
"""数学建模可追溯链路校验（Figure Trace + 六类 math_modeling 契约的结构校验）。

审计背景
--------
本脚本原本只校验 figure-trace 的路径/哈希/claim locator，既没有用
`shared/contracts/math_modeling/` 下的 7 类 schema 做结构校验，也没有
volume 之外的入口。文档（`能力盘点.md`、`docs/writing-quality/README.md`）
声称它"校验 Source Data → Transformation → Figure → Manuscript Claim 链路"
且覆盖 Problem Brief / Model Card / Experiment Manifest / Result Ledger /
Verification Matrix / Figure Trace —— 那些 schema 因此在仓库里**零消费者**
（契约空转：有 schema 文件但没有任何代码读它）。

现在补齐两端：
  1. `--kind <type>` 对任意一类 math_modeling 契约做 JSON Schema 结构校验；
  2. 不传 `--kind` 时按 `$id`/文件名自动识别（auto）；
  3. Figure Trace 另加链路语义校验（文件存在 + sha256 一致 + claim locator）。

用法
----
  python scripts/validate_math_model_trace.py figure-trace.json --root .
  python scripts/validate_math_model_trace.py model-card.json --kind model_card --root .
  python scripts/validate_math_model_trace.py --list-kinds

退出码：0 = PASS；1 = FAIL；2 = 输入/用法错误。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

CONTRACTS_DIR = Path(__file__).resolve().parent.parent / "shared" / "contracts" / "math_modeling"

# 契约种类 → schema 文件名。键即 --kind 的合法取值。
KIND_SCHEMAS = {
    "problem_brief": "problem_brief.schema.json",
    "model_card": "model_card.schema.json",
    "experiment_manifest": "experiment_manifest.schema.json",
    "result_ledger": "result_ledger.schema.json",
    "verification_matrix": "verification_matrix.schema.json",
    "figure_trace": "figure_trace.schema.json",
    "review_handoff": "review_handoff.schema.json",
}


def _hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _schema_path(kind: str, root: Path) -> Path | None:
    """按插件仓库 / 项目内副本两处定位 schema（项目自包含场景两者都可能存在）。"""
    name = KIND_SCHEMAS[kind]
    for cand in (CONTRACTS_DIR / name,
                 root / "shared" / "contracts" / "math_modeling" / name,
                 root / "state" / "contracts" / "math_modeling" / name):
        if cand.is_file():
            return cand
    return None


def detect_kind(payload: dict, path: Path) -> str | None:
    """按 $id / title / 文件名推断契约种类（--kind 省略时的兜底）。"""
    blob = " ".join(str(payload.get(k, "")) for k in ("$id", "title", "schema_version"))
    blob = f"{blob} {path.name}".lower()
    for kind, needle in (
        ("problem_brief", "problem-brief"), ("model_card", "model-card"),
        ("experiment_manifest", "experiment-manifest"), ("result_ledger", "result-ledger"),
        ("verification_matrix", "verification-matrix"), ("figure_trace", "figure-trace"),
        ("review_handoff", "review-handoff"),
    ):
        if needle in blob or kind in blob:
            return kind
    if "traces" in payload:
        return "figure_trace"
    if "checks" in payload and "verification" in blob:
        return "verification_matrix"
    if "results" in payload and "results" not in ("", None):
        return "result_ledger"
    return None


def validate_schema(payload: dict, kind: str, root: Path) -> list[str]:
    """用该类的 JSON Schema 做结构校验（jsonschema 缺失时如实报错，不静默降级）。"""
    schema_path = _schema_path(kind, root)
    if schema_path is None:
        return [f"找不到 {kind} 的 schema（期望 shared/contracts/math_modeling/"
                f"{KIND_SCHEMAS[kind]}；项目内缺 schema 请跑 init --sync-runtime）"]
    try:
        import jsonschema
    except ImportError:
        return ["jsonschema 未安装，无法做结构校验：pip install 'jsonschema>=4.0'"
                "（本脚本不静默跳过结构校验，否则 required/enum/pattern 全部失效）"]
    try:
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"schema 读取/解析失败（{schema_path}）：{exc}"]
    validator = jsonschema.Draft202012Validator(schema)
    errors = []
    for exc in sorted(validator.iter_errors(payload), key=lambda e: list(e.absolute_path)):
        loc = "/".join(str(p) for p in exc.absolute_path) or "(root)"
        errors.append(f"结构不符 {loc}: {exc.message[:200]}")
    return errors


def validate(payload: dict, root: Path) -> list[str]:
    """Figure Trace 链路语义校验：源数据/输出/脚本存在，哈希一致，claim 有 locator。"""
    errors: list[str] = []
    for trace in payload.get("traces", []):
        tid = trace.get("trace_id", "?")
        for source in trace.get("source_data", []):
            if not (root / source.get("path", "")).exists():
                errors.append(f"{tid}: missing source {source.get('path')}")
        output = trace.get("output", {})
        output_path = root / output.get("path", "")
        if not output.get("path") or not output_path.exists():
            errors.append(f"{tid}: missing output {output.get('path')}")
        elif output.get("hash") and output["hash"] != _hash(output_path):
            errors.append(f"{tid}: output hash mismatch")
        transformation = trace.get("transformation", {})
        script_path = root / transformation.get("script", "")
        if not transformation.get("script") or not script_path.exists():
            errors.append(f"{tid}: missing transformation {transformation.get('script')}")
        elif transformation.get("script_hash") and transformation["script_hash"] != _hash(script_path):
            errors.append(f"{tid}: transformation hash mismatch")
        if not trace.get("manuscript_claim", {}).get("locator"):
            errors.append(f"{tid}: manuscript claim locator missing")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(
        description="数学建模可追溯链路校验（7 类 math_modeling 契约结构 + Figure Trace 语义）")
    parser.add_argument("trace", nargs="?", type=Path, help="待校验的 JSON 文件")
    parser.add_argument("--root", type=Path, default=Path("."),
                        help="项目根目录（解析产物相对路径与项目内 schema 副本，默认 .）")
    parser.add_argument("--kind", choices=sorted(KIND_SCHEMAS),
                        help="契约种类；省略时按 $id/title/文件名自动识别")
    parser.add_argument("--list-kinds", action="store_true", help="列出支持的契约种类后退出")
    args = parser.parse_args()

    if args.list_kinds:
        print(json.dumps({"kinds": sorted(KIND_SCHEMAS)}, ensure_ascii=False, indent=2))
        return 0
    if args.trace is None:
        parser.error("需要一个待校验的 JSON 文件（或 --list-kinds）")
    if not args.trace.is_file():
        print(f"文件不存在: {args.trace}", file=sys.stderr)
        return 2
    try:
        payload = json.loads(args.trace.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"JSON 无效: {exc}", file=sys.stderr)
        return 2
    if not isinstance(payload, dict):
        print("顶层必须是 JSON 对象", file=sys.stderr)
        return 2

    kind = args.kind or detect_kind(payload, args.trace)
    errors: list[str] = []
    if kind is None:
        errors.append("无法识别契约种类：请显式传 --kind（--list-kinds 查看合法值）")
    else:
        errors.extend(validate_schema(payload, kind, args.root))
        if kind == "figure_trace":
            errors.extend(validate(payload, args.root))
    report = {"status": "PASS" if not errors else "FAIL", "kind": kind, "errors": errors}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
