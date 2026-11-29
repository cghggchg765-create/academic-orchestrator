#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""result.json 契约别名兼容的回归测试。

背景
----
`spec/result.schema.json` 要求 agent_id/node_id/run_id/payload/timestamps 等 10 个字段，
但 21 个 agent 文档给的示例是 `{agent, node, round}`。照文档写的结果会被
`result-ingest` 直接拒绝，连带 corrections_ack 回执通道也不可达。

用户决策：schema 加别名兼容（而非强制迁移），历史文件继续可用。
本测试锁住归一化的每条判据，防止哪天又被"收紧"回只认权威字段。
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
STATE = ROOT / "shared" / "state-engine" / "state_utils.py"
GUARD = ROOT / "shared" / "state-engine" / "problem_guard.py"
ENGINE = ROOT / "shared" / "state-engine"


def run(*args):
    r = subprocess.run([sys.executable, str(STATE), *map(str, args)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


class NormalizeUnitTest(unittest.TestCase):
    """归一化函数本身的判据（不跑 CLI，直接调）。"""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(ENGINE))
        from state_audit import _normalize_result
        cls.norm = staticmethod(_normalize_result)

    def test_doc_style_aliases_mapped(self):
        """agent 文档写法 {agent,node,round} → 权威字段。"""
        out = self.norm({"agent": "coder", "node": "N4", "round": 2, "status": "completed"})
        self.assertEqual(out["agent_id"], "coder")
        self.assertEqual(out["node_id"], "N4")
        self.assertEqual(out["payload"]["round"], 2)

    def test_schema_version_filled(self):
        out = self.norm({"agent": "x", "node": "N1"})
        self.assertEqual(out["schema_version"], "1.0")

    def test_run_id_derived_when_missing(self):
        out = self.norm({"agent": "x", "node": "N4", "round": 3})
        self.assertEqual(out["run_id"], "N4-r3")

    def test_run_id_uses_fallback(self):
        out = self.norm({"agent": "x", "node": "N4"}, fallback_run="run-abc")
        self.assertEqual(out["run_id"], "run-abc")

    def test_missing_containers_filled(self):
        out = self.norm({"agent": "x", "node": "N1"})
        for key in ("artifacts", "checks", "feedback"):
            self.assertEqual(out[key], [], key)
        self.assertIsInstance(out["timestamps"], dict)
        self.assertIsInstance(out["payload"], dict)

    def test_authoritative_fields_not_overwritten(self):
        """显式给的权威值不得被别名覆盖。"""
        out = self.norm({"agent_id": "real", "agent": "fake", "node_id": "N4", "node": "N1"})
        self.assertEqual(out["agent_id"], "real")
        self.assertEqual(out["node_id"], "N4")

    def test_agentId_camel_alias(self):
        out = self.norm({"agentId": "tuner", "nodeId": "N5"})
        self.assertEqual(out["agent_id"], "tuner")
        self.assertEqual(out["node_id"], "N5")


class IngestAliasTest(unittest.TestCase):
    """端到端：文档旧格式的 result.json 必须能被 result-ingest 接受。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mm_result_"))
        self.project = self.tmp / "P"
        rc, out = run("init", "--name", "T", "--dir", self.project)
        self.assertEqual(rc, 0, out)
        src = self.tmp / "p.md"
        src.write_text("# 题\n目标\n", encoding="utf-8")
        subprocess.run([sys.executable, str(GUARD), "create",
                        "--project", str(self.project), "--source", str(src),
                        "--figure-mode", "none", "--objectives", '["o"]',
                        "--constraints", '["c"]', "--preconditions", '["p"]',
                        "--data-requirements", '["d"]', "--evaluation-metrics", '["m"]'],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _write_result(self, data, name="result.json") -> Path:
        path = self.project / "state" / "agents" / "selector" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return path

    def _artifact(self) -> Path:
        p = self.project / "ProblemInfo" / "ProblemNotes.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# 拆解\n目标/约束/数据/题型\n", encoding="utf-8")
        return p

    def test_doc_style_result_accepted(self):
        """核心判据：按 agent 文档写的 {agent,node,round} 必须被接受。"""
        self._artifact()
        path = self._write_result({
            "agent": "selector",
            "node": "N1",
            "round": 1,
            "status": "completed",
            "artifacts": [{"path": "ProblemInfo/ProblemNotes.md"}],
            "checks": [],
            "feedback": [],
            "summary": "拆解完成",
        })
        rc, out = run("result-validate", str(path), "--dir", self.project)
        self.assertEqual(rc, 0, f"文档格式应被接受，实际: {out[:400]}")
        self.assertIn("N1", out)

    def test_authoritative_result_still_accepted(self):
        """权威格式当然也要继续可用（回归保护）。"""
        self._artifact()
        path = self._write_result({
            "schema_version": "1.0",
            "agent_id": "selector",
            "node_id": "N1",
            "run_id": "run-x",
            "status": "completed",
            "artifacts": [{"path": "ProblemInfo/ProblemNotes.md"}],
            "checks": [],
            "feedback": [],
            "timestamps": {"started_at": "t", "finished_at": "t"},
            "payload": {},
        })
        rc, out = run("result-validate", str(path), "--dir", self.project)
        self.assertEqual(rc, 0, out[:400])

    def test_missing_identity_still_rejected(self):
        """归一化不能把"没有 agent/node"也放过——那是真的不合规。"""
        path = self._write_result({"status": "completed"})
        rc, out = run("result-validate", str(path), "--dir", self.project)
        self.assertNotEqual(rc, 0, "缺 agent_id/node_id 必须拒绝")
        self.assertIn("agent_id", out, "错误信息应指出缺失的权威字段")

    def test_error_message_shows_alias_mapping(self):
        """缺字段时错误信息要给出"文档字段 vs schema 字段"对照，否则用户无从修。"""
        path = self._write_result({"status": "completed"})
        rc, out = run("result-validate", str(path), "--dir", self.project)
        self.assertNotEqual(rc, 0)
        self.assertIn("agent→agent_id", out, "应给出别名对照")


if __name__ == "__main__":
    unittest.main(verbosity=2)
