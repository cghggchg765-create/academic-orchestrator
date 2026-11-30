#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""技能路由回归测试：漏配 / 错配双向保护。

背景（真实缺陷，全部实测复现过）：
  1. `plan_for_task` 对**任何**任务都返回空。
     原因：写成 `_count_hits(keywords, "", text)` 后判 `if name_hits:`，
     而 name_hits 统计的是第一个参数（空字符串），恒为 0。→ 17/17 全 0。
  2. `N4`（代码节点）的 `stage_capabilities` 是空数组 → 代码任务无路由。
  3. `paper.revision` 命中 `nocobase-revision`（数据库版本 ≠ 论文修订）。
  4. `nature-experiment-log` 完全不可见：只命中 1 个精准词，
     desc 权重 1.0 + log2(2)=1.0 = 2.0 < min_score 3.0 被过滤。
  5. 加特异性加权后反转出噪声：dynamodb 命中 table、adobe 命中 highlights。

本测试锁住四类行为：
  A. 自然语言任务 → 正确能力（漏配）
  B. 跨域 skill → 不得进不相干能力（错配）
  C. 精准单一词 skill → 必须可见（min_score + 特异性加权不要互斥）
  D. 每个阶段都必须能拿到 primary（不能有空阶段）
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTING = ROOT / "shared" / "skill-routing"
TAXONOMY = ROUTING / "capability_taxonomy.json"


def _load():
    sys.path.insert(0, str(ROUTING))
    import skill_discovery
    import skill_matcher
    tax = json.loads(TAXONOMY.read_text(encoding="utf-8"))
    skills = skill_discovery.discover()
    return tax, skills, skill_matcher


class TaskRoutingTest(unittest.TestCase):
    """A：自然语言任务必须能识别出能力（原全 0）。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def _caps(self, text):
        plan = self.matcher.plan_for_task(text, self.tax, self.skills)
        return [c["capability"] for c in plan.get("capabilities", [])]

    def test_task_routing_never_returns_empty(self):
        """核心回归：任何像样的任务描述都必须至少识别出一个能力。

        这条如果失败，说明 plan_for_task 又退化成恒空（原 bug）。
        """
        for text in ("画论文配图", "写论文的方法章节", "清理数据", "统计检验",
                     "检索文献", "把论文编译成 PDF", "实现遗传算法"):
            with self.subTest(text=text):
                self.assertTrue(self._caps(text), f"{text!r} 未识别出任何能力")

    def test_expected_capability_matched(self):
        cases = [
            ("画论文配图，多面板", "figure.data"),
            ("用 drawio 画技术路线图", "figure.diagram"),
            ("统计检验，报告置信区间和 p 值", "stats.analysis"),
            ("清理数据，处理缺失值和异常值", "data.prep"),
            ("检索文献，构建文献矩阵", "literature.search"),
            ("写论文的方法章节", "paper.writing"),
            ("回应审稿意见", "paper.revision"),
            ("核查引用是否真实存在", "citation.audit"),
            ("检查论文是否过度声明", "integrity.audit"),
            ("生成三线表", "table.build"),
            ("写一段 Python 求解优化模型", "code.dev"),
            ("把这篇英文论文翻译成中文", "paper.translation"),
        ]
        for text, expect in cases:
            with self.subTest(text=text):
                self.assertIn(expect, self._caps(text),
                              f"{text!r} 应命中 {expect}，实际 {self._caps(text)}")


class MisroutingTest(unittest.TestCase):
    """B：跨域 skill 不得挤进不相干能力。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def _ids(self, cap_id):
        return [r["skill_id"] for r in
                self.matcher.match_capability(cap_id, self.tax, self.skills)]

    def test_nocobase_not_in_paper_revision(self):
        """nocobase-revision 是数据库迁移，不是论文修订。"""
        self.assertNotIn("nocobase-revision", self._ids("paper.revision"))

    def test_no_infra_skills_in_table_build(self):
        for bad in ("dynamodb", "bigquery-graph-query", "creating-data-lake-table"):
            with self.subTest(skill=bad):
                self.assertNotIn(bad, self._ids("table.build"))

    def test_no_media_skills_in_submission_package(self):
        for bad in ("adobe-edit-quick-cut", "amazon-opensearch-service"):
            with self.subTest(skill=bad):
                self.assertNotIn(bad, self._ids("submission.package"))

    def test_academic_integrity_outranks_market_research(self):
        """integrity.audit 的首选必须是学术诚信类，不能是市场调研。

        判据放宽的理由：market-research-full-workflow 确实也做"证据台账/事实核查"
        （行业报告同样需要），所以它出现在候选里不算错配。真正要守的是**排序**——
        问到学术诚信问题时，排第一的必须是 integrity-forensics / nature-data 这类，
        而不是行业研究报告工具。
        """
        ids = self._ids("integrity.audit")
        self.assertTrue(ids, "integrity.audit 不应无候选")
        top = ids[0]
        self.assertNotEqual(top, "market-research-full-workflow",
                            f"首选被市场调研工具占据: {ids[:5]}")
        self.assertIn(top, {"integrity-forensics", "nature-data", "academic-pipeline",
                            "ara-rigor-reviewer", "peer-review"},
                      f"首选 {top} 不像学术诚信类工具（候选: {ids[:5]}）")


class SingleKeywordVisibilityTest(unittest.TestCase):
    """C：只用一个精准长词描述自己的 skill 必须可见（原被 min_score 过滤）。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def _ids(self, cap_id):
        return [r["skill_id"] for r in
                self.matcher.match_capability(cap_id, self.tax, self.skills)]

    def test_experiment_log_visible(self):
        self.assertIn("nature-experiment-log", self._ids("experiment.log"))

    def test_figure_stats_visible(self):
        self.assertIn("nature-statistics", self._ids("figure.stats"))

    def test_nature_family_reachable(self):
        """23 个 nature-* 至少要能通过某条路径被选中（primary 或 supporting）。"""
        reachable = set()
        for stage in ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8", "GENERAL"):
            plan = self.matcher.plan_for_stage(stage, self.tax, self.skills)
            reachable.update(plan["primary_skills"])
            reachable.update(plan["supporting_skills"])
        nature = {s for s in reachable if s.startswith("nature-")}
        # 已确认可达 16/23；剩下 7 个是特定场景专用（专利/PPT/降重/共享包），
        # 不该每轮加载。下限设 12 防止回退。
        self.assertGreaterEqual(len(nature), 12,
                                f"nature 家族可达数回退到 {len(nature)}: {sorted(nature)}")


class StageCoverageTest(unittest.TestCase):
    """D：每个阶段都必须能拿到 primary（原 N4 为空）。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def test_every_stage_has_primary(self):
        for stage in ("N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8"):
            with self.subTest(stage=stage):
                plan = self.matcher.plan_for_stage(stage, self.tax, self.skills)
                self.assertTrue(plan["primary_skills"],
                                f"{stage} 没有拿到任何 primary skill")

    def test_code_node_has_code_capability(self):
        """N4 是代码节点，必须挂上 code.dev（原来 stage_capabilities 是空数组）。"""
        cap_ids = self.tax["stage_capabilities"].get("N4") or []
        self.assertIn("code.dev", cap_ids)

    def test_every_capability_has_at_least_one_skill(self):
        """31 个能力都不该是"定义了但没人做"的空壳。"""
        for cap in self.tax["capabilities"]:
            with self.subTest(capability=cap["id"]):
                matched = self.matcher.match_capability(cap["id"], self.tax, self.skills)
                self.assertTrue(matched,
                                f"能力 {cap['id']} 没有任何匹配 skill（空壳能力）")

    def test_stage_capabilities_are_defined(self):
        """阶段里引用的能力必须在 capabilities 里定义（防拼错）。"""
        defined = {c["id"] for c in self.tax["capabilities"]}
        for stage, caps in self.tax["stage_capabilities"].items():
            if stage.startswith("_"):
                continue
            for cap in caps:
                with self.subTest(stage=stage, capability=cap):
                    self.assertIn(cap, defined,
                                  f"{stage} 引用了未定义的能力 {cap}")


class AutonomousResearchTest(unittest.TestCase):
    """E：autoresearch 必须能被路由选中（原来靠偶然匹配排第 8，永远进不了 primary）。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def test_autoresearch_is_primary_for_autonomous_capability(self):
        r = self.matcher.match_capability("research.autonomous", self.tax, self.skills)
        self.assertTrue(r, "research.autonomous 应有候选")
        self.assertEqual(r[0]["skill_id"], "autoresearch",
                         f"autoresearch 应为该能力的首选，实际 {[x['skill_id'] for x in r[:3]]}")

    def test_autonomous_capability_defined_with_keywords(self):
        cap = next((c for c in self.tax["capabilities"]
                    if c["id"] == "research.autonomous"), None)
        self.assertIsNotNone(cap, "应定义 research.autonomous 能力")
        self.assertTrue(cap.get("keywords"), "该能力必须有关键词")

    def test_mounted_on_stages(self):
        for stage in ("N4", "N5", "GENERAL"):
            with self.subTest(stage=stage):
                self.assertIn("research.autonomous",
                              self.tax["stage_capabilities"].get(stage) or [])


class AntiKeywordTest(unittest.TestCase):
    """anti_keywords 机制本身的行为。"""

    @classmethod
    def setUpClass(cls):
        cls.tax, cls.skills, cls.matcher = _load()

    def test_anti_keyword_blocks_skill_side(self):
        """能力声明了 anti_keywords 时，命中这些词的 skill 不得入选。"""
        cap = next(c for c in self.tax["capabilities"] if c["id"] == "paper.revision")
        anti = cap.get("anti_keywords") or []
        if not anti:
            self.skipTest("paper.revision 未配置 anti_keywords")
        ids = [r["skill_id"] for r in
               self.matcher.match_capability("paper.revision", self.tax, self.skills)]
        for bad in ("nocobase-revision",):
            self.assertNotIn(bad, ids)

    def test_anti_keyword_blocks_task_side(self):
        """任务文本命中 anti_keyword 时该能力不应被识别。"""
        caps = [c["capability"] for c in self.matcher.plan_for_task(
            "nocobase database migration schema rollback", self.tax, self.skills
        ).get("capabilities", [])]
        self.assertNotIn("paper.revision", caps)


if __name__ == "__main__":
    unittest.main(verbosity=2)
